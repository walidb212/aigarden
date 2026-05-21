from domain.models import PumpResult, ZoneConfig
from hardware import sensors_simulated


class SimulatedPumpController:
    def __init__(self, zone_config: ZoneConfig, root_depth_cm: float):
        self.zone_config = zone_config
        self.root_depth_cm = root_depth_cm

    def apply_irrigation_ml(self, amount_ml: float) -> PumpResult:
        applied_irrigation_ml = round(max(float(amount_ml), 0.0), 2)
        if applied_irrigation_ml > 0:
            sensors_simulated.apply_irrigation_effect(
                applied_irrigation_ml,
                zone_area_m2=self.zone_config.zone_area_m2,
                root_depth_cm=self.root_depth_cm,
            )
        return PumpResult(
            requested_irrigation_ml=applied_irrigation_ml,
            applied_irrigation_ml=applied_irrigation_ml,
            command_status="simulated",
            details={"mode": "simulation"},
        )
