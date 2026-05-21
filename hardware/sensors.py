import os

from domain.models import SensorCalibration, SensorSnapshot, ZoneConfig
from hardware.sensors_gpio import GpioSensorReader
from hardware.sensors_simulated import (
    SimulatedSensorReader,
    apply_cycle_loss as _apply_cycle_loss,
    set_simulation_state as _set_simulation_state,
)


def parse_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no"}


def hardware_mode():
    explicit_mode = os.getenv("HARDWARE_MODE")
    if explicit_mode:
        return explicit_mode.strip().lower()
    return "simulation" if parse_bool(os.getenv("SIMULATION", "true")) else "gpio"


def simulation_enabled():
    return hardware_mode() != "gpio"


def get_sensor_reader(zone_config: ZoneConfig, calibration: SensorCalibration):
    if simulation_enabled():
        return SimulatedSensorReader(zone_config, calibration)
    return GpioSensorReader(zone_config, calibration)


def read_sensor_snapshot(zone_config: ZoneConfig, calibration: SensorCalibration) -> SensorSnapshot:
    return get_sensor_reader(zone_config, calibration).read()


def apply_simulated_cycle_loss(cycle_water_loss_mm: float, root_depth_cm: float):
    if simulation_enabled():
        _apply_cycle_loss(cycle_water_loss_mm, root_depth_cm)


def set_simulation_state(**kwargs):
    _set_simulation_state(**kwargs)
