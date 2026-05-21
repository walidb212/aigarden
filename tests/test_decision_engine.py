import unittest
from datetime import datetime, timedelta, timezone

from core.agronomy_model import get_soil_profile, get_zone_plant_profile
from core.decision_engine import analyze_irrigation_state, make_rule_based_decision
from core.safety_rules import apply_safety_rules
from domain.models import SensorCalibration, SensorSnapshot, WeatherSnapshot, ZoneConfig


def build_zone(stage="mid", zone_area_m2=0.05, soil_type="loam"):
    return ZoneConfig(
        zone_id="zone_001",
        name="Zone 001",
        plant_type="tomates",
        plant_stage=stage,
        soil_type=soil_type,
        zone_area_m2=zone_area_m2,
        et0_strategy="simple",
        enabled=True,
    )


def build_calibration():
    return SensorCalibration(
        sensor_id="soil_main",
        zone_id="zone_001",
        dry_raw=900.0,
        wet_raw=300.0,
        vwc_min_pct=0.0,
        vwc_max_pct=45.0,
        installed_depth_cm=10.0,
        installed_at="",
        calibration_version="v1",
        notes="",
    )


def build_snapshot(vwc, raw, measured_at, water_level_pct=60.0):
    return SensorSnapshot(
        zone_id="zone_001",
        sensor_id="soil_main",
        soil_moisture_raw=raw,
        soil_moisture_vwc=vwc,
        air_temp_c=29.0,
        air_humidity_pct=40.0,
        water_level_pct=water_level_pct,
        quality_flag="ok",
        sensor_status={"reader": "test"},
        measured_at=measured_at,
    )


def build_weather(rain_soon=False):
    return WeatherSnapshot(
        city="Paris",
        available=True,
        desc="sec",
        temp_ext=31,
        temp_min_c=18,
        temp_max_c=31,
        humidity_ext=30,
        wind_kmph=14,
        uv_index=7,
        rain_soon=rain_soon,
    )


class DecisionEngineScenarioTests(unittest.TestCase):
    def run_decision(self, zone_config, snapshot, weather, history=None):
        calibration = build_calibration()
        _, _, plant_profile = get_zone_plant_profile(zone_config)
        _, soil_profile = get_soil_profile(zone_config.soil_type)
        analysis = analyze_irrigation_state(
            snapshot=snapshot,
            weather=weather,
            history=history or [],
            zone_config=zone_config,
            plant_profile=plant_profile,
            soil_profile=soil_profile,
            interval_seconds=900,
            calibration=calibration,
            current_time=snapshot.measured_at,
        )
        recommendation = make_rule_based_decision(analysis)
        recommendation["calibration"] = calibration
        recommendation["interval_seconds"] = 900
        return apply_safety_rules(
            recommendation,
            snapshot=snapshot,
            recent_history=history or [],
            zone_config=zone_config,
            current_time=snapshot.measured_at,
        )

    def test_same_plant_same_weather_but_stage_changes_decision(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        snapshot = build_snapshot(vwc=17.5, raw=650.0, measured_at=now)
        weather = build_weather(rain_soon=False)

        initial_decision = self.run_decision(build_zone(stage="initial"), snapshot, weather)
        mid_decision = self.run_decision(build_zone(stage="mid"), snapshot, weather)

        self.assertEqual(initial_decision["water_stress"], "high")
        self.assertEqual(initial_decision["action"], "arroser")
        self.assertEqual(mid_decision["water_stress"], "medium")
        self.assertEqual(mid_decision["action"], "rien")

    def test_tomatoes_loam_low_vwc_high_et_irrigates(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        decision = self.run_decision(build_zone(), build_snapshot(13.0, 730.0, now), build_weather())
        self.assertEqual(decision["action"], "arroser")

    def test_tomatoes_loam_rain_soon_medium_stress_waits(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        decision = self.run_decision(build_zone(), build_snapshot(18.5, 640.0, now), build_weather(rain_soon=True))
        self.assertEqual(decision["water_stress"], "medium")
        self.assertEqual(decision["action"], "rien")

    def test_high_stress_overrides_hot_window(self):
        now = datetime(2026, 3, 12, 12, 0, tzinfo=timezone.utc)
        decision = self.run_decision(build_zone(), build_snapshot(14.0, 720.0, now), build_weather())
        self.assertEqual(decision["time_window"], "hot")
        self.assertEqual(decision["water_stress"], "high")
        self.assertEqual(decision["action"], "arroser")

    def test_max_cycle_limit_caps_applied_volume(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        decision = self.run_decision(build_zone(stage="initial"), build_snapshot(10.0, 780.0, now), build_weather())

        self.assertGreater(decision["recommended_irrigation_ml"], decision["applied_irrigation_ml"])
        self.assertEqual(decision["safety_cap_reason"], "max_cycle_limit")
        self.assertEqual(decision["applied_irrigation_ml"], 300.0)

    def test_out_of_range_reading_blocks_command(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        decision = self.run_decision(build_zone(), build_snapshot(12.0, 1200.0, now), build_weather())

        self.assertEqual(decision["action"], "rien")
        self.assertIn("out_of_range", decision["safety_flags"])
        self.assertEqual(decision["applied_irrigation_ml"], 0.0)

    def test_reservoir_empty_blocks_command(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        decision = self.run_decision(build_zone(), build_snapshot(12.0, 740.0, now, water_level_pct=4.0), build_weather())

        self.assertEqual(decision["action"], "rien")
        self.assertIn("reservoir_empty", decision["safety_flags"])

    def test_flatline_blocks_command(self):
        now = datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc)
        history = []
        for offset in range(8):
            history.append(
                {
                    "zone_id": "zone_001",
                    "recorded_at": (now - timedelta(minutes=15 * (8 - offset))).isoformat(),
                    "soil_moisture_raw": 701.0,
                    "action": "rien",
                    "applied_irrigation_ml": 0,
                }
            )
        decision = self.run_decision(build_zone(), build_snapshot(12.0, 701.0, now), build_weather(), history=history)

        self.assertEqual(decision["action"], "rien")
        self.assertIn("flatline", decision["safety_flags"])


if __name__ == "__main__":
    unittest.main()
