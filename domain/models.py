from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from typing import Any


def utc_now():
    return datetime.now(timezone.utc)


def serialize_model(value):
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, dict):
        return {key: serialize_model(item) for key, item in value.items()}
    if isinstance(value, list):
        return [serialize_model(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


@dataclass
class WeatherSnapshot:
    city: str
    available: bool = True
    desc: str = "indisponible"
    temp_ext: float | None = None
    temp_min_c: float | None = None
    temp_max_c: float | None = None
    humidity_ext: float | None = None
    wind_kmph: float | None = None
    uv_index: float | None = None
    solar_radiation_mj: float | None = None
    elevation_m: float | None = None
    rain_soon: bool = False
    forecast_slots: list[dict[str, Any]] = field(default_factory=list)
    et0_strategy_used: str | None = None
    error: str | None = None


@dataclass
class SensorCalibration:
    sensor_id: str
    zone_id: str
    dry_raw: float
    wet_raw: float
    vwc_min_pct: float
    vwc_max_pct: float
    installed_depth_cm: float
    installed_at: str
    calibration_version: str
    notes: str = ""


@dataclass
class SensorSnapshot:
    zone_id: str
    sensor_id: str
    soil_moisture_raw: float | None
    soil_moisture_vwc: float | None
    air_temp_c: float | None
    air_humidity_pct: float | None
    water_level_pct: float | None
    quality_flag: str
    sensor_status: dict[str, str]
    measured_at: datetime = field(default_factory=utc_now)


@dataclass
class ZoneConfig:
    zone_id: str
    name: str
    plant_type: str
    plant_stage: str
    soil_type: str
    zone_area_m2: float
    root_depth_override_cm: float | None = None
    et0_strategy: str = "simple"
    enabled: bool = True


@dataclass
class HardwareConfig:
    hardware_mode: str = "simulation"
    read_only_mode: bool = True
    spi_channel: int = 0
    dht_enabled: bool = True
    dht_gpio_pin: int = 4
    pump_gpio_pin: int = 17
    pump_active_low: bool = True


@dataclass
class DecisionResult:
    zone_id: str
    sensor_id: str
    plant_type: str
    plant_stage: str
    soil_type: str
    action: str
    recommended_action: str
    recommended_irrigation_ml: float
    applied_irrigation_ml: float
    safety_cap_reason: str
    safety_flags: list[str]
    decision_source: str
    ai_advice_source: str
    urgency: str
    urgency_score: int
    water_stress: str
    available_water_pct: float
    root_zone_deficit_mm: float
    et0_mm_day: float
    et0_strategy_used: str
    etc_mm_day: float
    cycle_water_loss_mm: float
    rule_summary: str
    soil_moisture_raw: float | None
    soil_moisture_vwc: float | None
    air_temp_c: float | None
    air_humidity_pct: float | None
    water_level_pct: float | None
    quality_flag: str
    sensor_status: dict[str, str]
    measured_at: datetime
    zone_area_m2: float
    prochain_check: int
    raison: str = ""
    conseil: str = ""
    llm_model: str = "local"
    llm_prompt: str = ""
    raw_llm_response: str = ""
    manual: bool = False
    model: str = "local"
    source: str = "rules"
    quantite_ml: float = 0.0
    urgence: str = ""
    timestamp: str = ""
    recorded_at: str = ""


@dataclass
class PumpResult:
    requested_irrigation_ml: float
    applied_irrigation_ml: float
    command_status: str
    details: dict[str, Any] = field(default_factory=dict)
