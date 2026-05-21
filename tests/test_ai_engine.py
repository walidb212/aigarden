import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import ai_engine
from domain.models import SensorCalibration, SensorSnapshot, WeatherSnapshot, ZoneConfig


def build_zone():
    return ZoneConfig(
        zone_id="zone_001",
        name="Zone 001",
        plant_type="tomates",
        plant_stage="mid",
        soil_type="loam",
        zone_area_m2=0.05,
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


def build_snapshot():
    return SensorSnapshot(
        zone_id="zone_001",
        sensor_id="soil_main",
        soil_moisture_raw=720.0,
        soil_moisture_vwc=13.5,
        air_temp_c=28.0,
        air_humidity_pct=38.0,
        water_level_pct=70.0,
        quality_flag="ok",
        sensor_status={"reader": "test"},
        measured_at=datetime(2026, 3, 12, 9, 0, tzinfo=timezone.utc),
    )


FIXED_WEATHER = WeatherSnapshot(
    city="Paris",
    available=True,
    desc="ensoleille",
    temp_ext=29,
    temp_min_c=18,
    temp_max_c=30,
    humidity_ext=35,
    wind_kmph=12,
    uv_index=6,
    rain_soon=False,
)


class AiEngineTests(unittest.TestCase):
    def test_llm_failure_does_not_change_action_or_applied_volume(self):
        kwargs = {
            "snapshot": build_snapshot(),
            "zone_config": build_zone(),
            "calibration": build_calibration(),
            "history": [],
            "interval_seconds": 900,
            "weather": FIXED_WEATHER,
        }

        with patch(
            "ai_engine.request_model_advice",
            return_value={
                "raison": "Stress hydrique eleve.",
                "conseil": "Arroser a la base.",
                "ai_advice_source": "ai",
                "llm_model": "test-model",
                "raw_llm_response": "{\"raison\": \"Stress hydrique eleve.\", \"conseil\": \"Arroser a la base.\"}",
                "llm_prompt": "prompt",
            },
        ):
            with_ai = ai_engine.decide_irrigation(**kwargs)

        with patch("ai_engine.request_model_advice", side_effect=RuntimeError("llm down")):
            without_ai = ai_engine.decide_irrigation(**kwargs)

        self.assertEqual(with_ai["action"], without_ai["action"])
        self.assertEqual(with_ai["applied_irrigation_ml"], without_ai["applied_irrigation_ml"])
        self.assertEqual(with_ai["decision_source"], "rules")
        self.assertEqual(without_ai["decision_source"], "rules")
        self.assertEqual(with_ai["ai_advice_source"], "ai")
        self.assertEqual(without_ai["ai_advice_source"], "local")


if __name__ == "__main__":
    unittest.main()
