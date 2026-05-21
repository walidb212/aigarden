import random

from core.water_balance_model import clamp, mm_to_delta_vwc_pct
from domain.models import SensorCalibration, SensorSnapshot, ZoneConfig, utc_now
from hardware.calibration import raw_to_vwc, vwc_to_raw

simulation_state = {
    "soil_moisture_vwc": 22.0,
    "air_temp_c": 24.0,
    "air_humidity_pct": 55.0,
    "water_level_pct": 100.0,
}


def set_simulation_state(
    soil_moisture_vwc=None,
    air_temp_c=None,
    air_temperature_c=None,
    air_humidity_pct=None,
    water_level_pct=None,
):
    if soil_moisture_vwc is not None:
        simulation_state["soil_moisture_vwc"] = clamp(float(soil_moisture_vwc), 5.0, 45.0)
    if air_temp_c is None and air_temperature_c is not None:
        air_temp_c = air_temperature_c
    if air_temp_c is not None:
        simulation_state["air_temp_c"] = clamp(float(air_temp_c), 10.0, 40.0)
    if air_humidity_pct is not None:
        simulation_state["air_humidity_pct"] = clamp(float(air_humidity_pct), 10.0, 95.0)
    if water_level_pct is not None:
        simulation_state["water_level_pct"] = clamp(float(water_level_pct), 0.0, 100.0)


def apply_cycle_loss(cycle_water_loss_mm, root_depth_cm):
    delta_vwc = mm_to_delta_vwc_pct(cycle_water_loss_mm, root_depth_cm)
    simulation_state["soil_moisture_vwc"] = clamp(
        simulation_state["soil_moisture_vwc"] - delta_vwc - random.uniform(0.05, 0.25),
        5.0,
        45.0,
    )
    simulation_state["air_temp_c"] = clamp(
        simulation_state["air_temp_c"] + random.uniform(-1.0, 1.0),
        10.0,
        40.0,
    )
    simulation_state["air_humidity_pct"] = clamp(
        simulation_state["air_humidity_pct"] + random.uniform(-3.0, 3.0),
        10.0,
        95.0,
    )


def apply_irrigation_effect(applied_irrigation_ml, zone_area_m2, root_depth_cm):
    irrigation_mm = applied_irrigation_ml / (zone_area_m2 * 1000) if zone_area_m2 > 0 else 0.0
    delta_vwc = mm_to_delta_vwc_pct(irrigation_mm, root_depth_cm)
    simulation_state["soil_moisture_vwc"] = clamp(
        simulation_state["soil_moisture_vwc"] + delta_vwc,
        5.0,
        45.0,
    )
    simulation_state["water_level_pct"] = clamp(
        simulation_state["water_level_pct"] - (applied_irrigation_ml / 200.0),
        0.0,
        100.0,
    )


class SimulatedSensorReader:
    def __init__(self, zone_config: ZoneConfig, calibration: SensorCalibration):
        self.zone_config = zone_config
        self.calibration = calibration

    def read(self) -> SensorSnapshot:
        raw_value = vwc_to_raw(simulation_state["soil_moisture_vwc"], self.calibration)
        raw_value += random.uniform(-2.5, 2.5)
        soil_moisture_vwc = raw_to_vwc(raw_value, self.calibration)

        return SensorSnapshot(
            zone_id=self.zone_config.zone_id,
            sensor_id=self.calibration.sensor_id,
            soil_moisture_raw=round(raw_value, 2),
            soil_moisture_vwc=soil_moisture_vwc,
            air_temp_c=round(simulation_state["air_temp_c"], 2),
            air_humidity_pct=round(simulation_state["air_humidity_pct"], 2),
            water_level_pct=round(simulation_state["water_level_pct"], 2),
            quality_flag="ok",
            sensor_status={"hardware_mode": "simulation", "soil": "ok", "air": "ok", "water_level": "ok"},
            measured_at=utc_now(),
        )
