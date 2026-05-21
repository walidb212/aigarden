import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from domain.models import WeatherSnapshot


FIXED_WEATHER = WeatherSnapshot(
    city="Paris",
    available=True,
    desc="sec et chaud",
    temp_ext=30,
    temp_min_c=19,
    temp_max_c=31,
    humidity_ext=30,
    wind_kmph=14,
    uv_index=7,
    rain_soon=False,
)


class DashboardIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "aigarden.db")
        self.log_dir = Path(self.tmpdir.name) / "logs"
        os.environ["DB_PATH"] = self.db_path
        os.environ["ZONE_AREA_M2"] = "0.05"
        os.environ["DEFAULT_SOIL_TYPE"] = "loam"
        os.environ["HARDWARE_MODE"] = "simulation"
        os.environ["READ_ONLY_MODE"] = "true"
        self.dashboard = self.load_dashboard()
        self.dashboard.app.config["TESTING"] = True
        self.dashboard.LOG_DIR = self.log_dir
        self.dashboard.LOG_FILE = self.log_dir / "aigarden.log"
        self.dashboard.ensure_storage()
        self.dashboard.refresh_runtime()
        self.dashboard.sensors.set_simulation_state(soil_moisture_vwc=12.0, air_temp_c=28.0, air_humidity_pct=35.0)
        self.client = self.dashboard.app.test_client()

    def tearDown(self):
        self.tmpdir.cleanup()
        for module_name in ["dashboard", "ai_engine"]:
            if module_name in sys.modules:
                del sys.modules[module_name]

    def load_dashboard(self):
        if "ai_engine" in sys.modules:
            importlib.reload(sys.modules["ai_engine"])
        if "dashboard" in sys.modules:
            return importlib.reload(sys.modules["dashboard"])
        return importlib.import_module("dashboard")

    def test_cycle_persists_to_sqlite_and_api_reads_from_db(self):
        with patch("dashboard.get_weather", return_value=FIXED_WEATHER):
            entry = self.dashboard.run_ai_cycle()

        self.assertEqual(entry["zone_id"], "zone_001")
        self.assertIn(entry["action"], {"arroser", "rien"})
        history_response = self.client.get("/api/history")
        state_response = self.client.get("/api/state")

        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(state_response.status_code, 200)
        history = history_response.get_json()
        state = state_response.get_json()
        self.assertGreaterEqual(len(history), 1)
        self.assertEqual(state["decision_id"], history[-1]["decision_id"])
        self.assertEqual(state["zone_id"], "zone_001")
        self.assertIn("soil_moisture_raw", state)
        self.assertIn("quality_flag", state)

    def test_config_changes_and_calibration_survive_reload(self):
        self.client.post("/api/config/plant", json={"plant_type": "salade"})
        self.client.post("/api/config/stage", json={"plant_stage": "late"})
        self.client.post("/api/config/soil", json={"soil_type": "clay"})
        self.client.post("/api/config/zone", json={"zone_area_m2": 0.08})
        self.client.post("/api/config/hardware", json={"hardware_mode": "gpio", "read_only_mode": True, "spi_channel": 1, "dht_gpio_pin": 5, "pump_gpio_pin": 23})
        calibration_response = self.client.post("/api/calibration", json={"dry_raw": 910, "wet_raw": 290})
        self.assertEqual(calibration_response.status_code, 200)

        reloaded = self.load_dashboard()
        reloaded.app.config["TESTING"] = True
        reloaded.LOG_DIR = self.log_dir
        reloaded.LOG_FILE = self.log_dir / "aigarden.log"
        reloaded.ensure_storage()
        reloaded.refresh_runtime()

        zone_state = reloaded.current_settings()
        calibration_state = reloaded.current_calibration()

        self.assertEqual(zone_state["plant_type"], "salade")
        self.assertEqual(zone_state["plant_stage"], "late")
        self.assertEqual(zone_state["soil_type"], "clay")
        self.assertEqual(zone_state["zone_area_m2"], 0.08)
        self.assertEqual(reloaded.current_app_settings()["hardware_mode"], "gpio")
        self.assertTrue(reloaded.current_app_settings()["read_only_mode"])
        self.assertEqual(reloaded.current_app_settings()["pump_gpio_pin"], 23)
        self.assertEqual(calibration_state["dry_raw"], 910)
        self.assertEqual(calibration_state["wet_raw"], 290)

    def test_manual_watering_is_stored_with_manual_flag(self):
        with patch("dashboard.get_weather", return_value=FIXED_WEATHER):
            entry = self.dashboard.trigger_manual_watering(30)

        self.assertTrue(entry["manual"])
        state = self.client.get("/api/state").get_json()
        self.assertTrue(state["manual"])
        self.assertEqual(state["decision_source"], "manual")

    def test_calibration_endpoint_reads_and_writes(self):
        get_response = self.client.get("/api/calibration")
        self.assertEqual(get_response.status_code, 200)
        before = get_response.get_json()
        self.assertEqual(before["sensor_id"], "soil_main")
        self.assertIn("samples", before)

        post_response = self.client.post(
            "/api/calibration",
            json={"dry_raw": 920, "wet_raw": 280, "installed_depth_cm": 12},
        )
        self.assertEqual(post_response.status_code, 200)
        after = self.client.get("/api/calibration").get_json()
        self.assertEqual(after["dry_raw"], 920)
        self.assertEqual(after["wet_raw"], 280)
        self.assertEqual(after["installed_depth_cm"], 12)

    def test_calibration_warning_is_returned_for_reversed_polarity(self):
        response = self.client.post("/api/calibration", json={"dry_raw": 280, "wet_raw": 920})
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIn("dry_raw_lower_than_wet_raw", payload["warnings"])

    def test_calibration_rejects_equal_samples(self):
        response = self.client.post("/api/calibration", json={"dry_raw": 500, "wet_raw": 500})
        self.assertEqual(response.status_code, 400)

    def test_calibration_wizard_captures_and_applies_samples(self):
        dry_response = self.client.post("/api/calibration/capture-dry")
        wet_response = self.client.post("/api/calibration/capture-wet")
        apply_response = self.client.post("/api/calibration/apply")

        self.assertEqual(dry_response.status_code, 201)
        self.assertEqual(wet_response.status_code, 201)
        self.assertEqual(apply_response.status_code, 200)
        payload = apply_response.get_json()
        self.assertIsNotNone(payload["samples"]["dry"])
        self.assertIsNotNone(payload["samples"]["wet"])

    def test_manual_watering_returns_409_in_gpio_read_only(self):
        self.client.post("/api/config/hardware", json={"hardware_mode": "gpio", "read_only_mode": True})
        response = self.client.post("/api/manual-water", json={"quantite_ml": 30})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"], "read_only_mode")
        health = self.client.get("/health").get_json()
        self.assertEqual(health["pump_status"], "read_only_mode")

    def test_export_and_health_endpoints(self):
        with patch("dashboard.get_weather", return_value=FIXED_WEATHER):
            self.dashboard.run_ai_cycle()

        telemetry_export = self.client.get("/api/export/telemetry.csv")
        decisions_export = self.client.get("/api/export/decisions.csv")
        health = self.client.get("/health")

        self.assertEqual(telemetry_export.status_code, 200)
        self.assertEqual(decisions_export.status_code, 200)
        self.assertIn("soil_moisture_raw", telemetry_export.get_data(as_text=True))
        self.assertIn("recommended_irrigation_ml", decisions_export.get_data(as_text=True))
        self.assertEqual(health.status_code, 200)
        self.assertIn("hardware_mode", health.get_json())
        self.assertIn("pump_status", health.get_json())
        self.assertIn("last_hardware_error", health.get_json())

    def test_health_reports_validation_stub_driver_status(self):
        self.client.post("/api/config/hardware", json={"hardware_mode": "gpio", "read_only_mode": True})
        with patch.dict(os.environ, {"GPIO_VALIDATE_STUB": "true"}, clear=False):
            with patch("dashboard.get_weather", return_value=FIXED_WEATHER):
                self.dashboard.run_ai_cycle()

        health = self.client.get("/health").get_json()
        self.assertEqual(health["driver_status"]["soil"], "read_error")
        self.assertEqual(health["pump_status"], "not_tested")
        self.assertEqual(health["last_hardware_error"], "validation_stub")


if __name__ == "__main__":
    unittest.main()
