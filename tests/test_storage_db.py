import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from storage import db


class StorageMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "aigarden.db"
        os.environ["DB_PATH"] = str(self.db_path)

    def tearDown(self):
        self.tmpdir.cleanup()

    def create_legacy_database(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            """
            CREATE TABLE telemetry (
                id INTEGER PRIMARY KEY,
                recorded_at TEXT,
                soil_moisture_vwc REAL,
                air_temperature_c REAL,
                plant_type TEXT,
                soil_type TEXT,
                zone_area_m2 REAL,
                weather_json TEXT,
                et0_mm_day REAL,
                etc_mm_day REAL,
                available_water_pct REAL,
                water_stress TEXT,
                root_zone_deficit_mm REAL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE decisions (
                id INTEGER PRIMARY KEY,
                telemetry_id INTEGER,
                action TEXT,
                recommended_irrigation_ml REAL,
                applied_irrigation_ml REAL,
                urgency TEXT,
                urgency_score INTEGER,
                rule_summary TEXT,
                llm_reason TEXT,
                llm_conseil TEXT,
                llm_model TEXT,
                llm_prompt TEXT,
                llm_raw_response TEXT,
                manual INTEGER DEFAULT 0,
                created_at TEXT
            )
            """
        )
        conn.execute("INSERT INTO settings(key, value) VALUES ('plant_type', '\"tomates\"')")
        conn.execute("INSERT INTO settings(key, value) VALUES ('soil_type', '\"loam\"')")
        conn.execute("INSERT INTO settings(key, value) VALUES ('zone_area_m2', '0.05')")
        conn.execute("INSERT INTO telemetry(id, recorded_at, soil_moisture_vwc, air_temperature_c, plant_type, soil_type, zone_area_m2, weather_json, et0_mm_day, etc_mm_day, available_water_pct, water_stress, root_zone_deficit_mm) VALUES (1, '2026-03-12T09:00:00+00:00', 12.0, 28.0, 'tomates', 'loam', 0.05, '{}', 4.2, 4.8, 13.3, 'high', 12.0)")
        conn.execute("INSERT INTO decisions(id, telemetry_id, action, recommended_irrigation_ml, applied_irrigation_ml, urgency, urgency_score, rule_summary, llm_reason, llm_conseil, llm_model, llm_prompt, llm_raw_response, manual, created_at) VALUES (1, 1, 'arroser', 400, 300, 'haute', 8, 'legacy', 'reason', 'conseil', 'local', '', '', 0, '2026-03-12T09:00:00+00:00')")
        conn.commit()
        conn.close()

    def test_init_db_migrates_legacy_data_to_zone_001(self):
        self.create_legacy_database()

        db.init_db()

        zone = db.load_zone()
        calibration = db.load_calibration()
        state = db.get_latest_state()

        self.assertEqual(zone["zone_id"], "zone_001")
        self.assertEqual(zone["plant_stage"], "mid")
        self.assertEqual(calibration["sensor_id"], "soil_main")
        self.assertEqual(state["zone_id"], "zone_001")
        self.assertEqual(state["sensor_id"], "soil_main")
        self.assertEqual(state["plant_stage"], "mid")

    def test_save_and_load_calibration(self):
        db.init_db()
        db.save_calibration(
            {
                "zone_id": "zone_001",
                "sensor_id": "soil_main",
                "dry_raw": 915.0,
                "wet_raw": 285.0,
                "vwc_min_pct": 0.0,
                "vwc_max_pct": 45.0,
                "installed_depth_cm": 14.0,
                "installed_at": "2026-03-12",
                "calibration_version": "v2",
                "notes": "field calibrated",
            }
        )
        calibration = db.load_calibration()

        self.assertEqual(calibration["dry_raw"], 915.0)
        self.assertEqual(calibration["wet_raw"], 285.0)
        self.assertEqual(calibration["installed_depth_cm"], 14.0)
        self.assertEqual(calibration["calibration_version"], "v2")


if __name__ == "__main__":
    unittest.main()
