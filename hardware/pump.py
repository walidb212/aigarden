import os

from domain.models import PumpResult, ZoneConfig
from hardware.logging_utils import log_hardware_event
from hardware.pump_gpio import GpioPumpController
from hardware.pump_simulated import SimulatedPumpController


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


def read_only_mode():
    return hardware_mode() == "gpio" and parse_bool(os.getenv("READ_ONLY_MODE", "true"))


def get_pump_controller(zone_config: ZoneConfig, root_depth_cm: float):
    if simulation_enabled():
        return SimulatedPumpController(zone_config, root_depth_cm)
    return GpioPumpController(zone_config, root_depth_cm)


def apply_irrigation(amount_ml: float, zone_config: ZoneConfig, root_depth_cm: float) -> PumpResult:
    requested = round(max(float(amount_ml), 0.0), 2)
    if read_only_mode():
        log_hardware_event("PUMP", "blocked by read_only_mode", requested_ml=requested, zone_id=zone_config.zone_id)
        return PumpResult(
            requested_irrigation_ml=requested,
            applied_irrigation_ml=0.0,
            command_status="read_only_mode",
            details={"reason": "hardware_mode gpio is read-only"},
        )
    controller = get_pump_controller(zone_config, root_depth_cm)
    return controller.apply_irrigation_ml(requested)
