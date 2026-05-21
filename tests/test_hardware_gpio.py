import os
import unittest
from unittest.mock import patch

from domain.models import SensorCalibration, ZoneConfig
from hardware import pump
from hardware.sensors_gpio import GpioSensorReader


def build_zone():
    return ZoneConfig(
        zone_id="zone_001",
        name="Zone 001",
        plant_type="tomates",
        plant_stage="mid",
        soil_type="loam",
        zone_area_m2=0.05,
        et0_strategy="simple_fallback",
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


class HardwareGpioTests(unittest.TestCase):
    def test_gpio_validation_stub_returns_structured_read_error(self):
        with patch.dict(os.environ, {"GPIO_VALIDATE_STUB": "true"}, clear=False):
            snapshot = GpioSensorReader(build_zone(), build_calibration()).read()

        self.assertEqual(snapshot.quality_flag, "read_error")
        self.assertEqual(snapshot.sensor_status["hardware_mode"], "gpio")
        self.assertEqual(snapshot.sensor_status["soil"], "read_error")

    def test_read_only_mode_blocks_pump_command(self):
        with patch.dict(os.environ, {"HARDWARE_MODE": "gpio", "READ_ONLY_MODE": "true"}, clear=False):
            result = pump.apply_irrigation(120, zone_config=build_zone(), root_depth_cm=40)

        self.assertEqual(result.applied_irrigation_ml, 0.0)
        self.assertEqual(result.command_status, "read_only_mode")


if __name__ == "__main__":
    unittest.main()
