import json
from functools import lru_cache
from pathlib import Path

from domain.models import ZoneConfig

BASE_DIR = Path(__file__).resolve().parent.parent
PLANT_PROFILES_PATH = BASE_DIR / "agronomy" / "plant_profiles.json"
SOIL_PROFILES_PATH = BASE_DIR / "agronomy" / "soil_profiles.json"
DEFAULT_PLANT_STAGE = "mid"


def clamp(value, low, high):
    return max(low, min(value, high))


@lru_cache(maxsize=1)
def load_plant_profiles():
    return json.loads(PLANT_PROFILES_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_soil_profiles():
    return json.loads(SOIL_PROFILES_PATH.read_text(encoding="utf-8"))


def list_plant_types():
    return sorted(load_plant_profiles().keys())


def list_soil_types():
    return sorted(load_soil_profiles().keys())


def list_plant_stages(plant_type=None):
    selected, profile = get_plant_catalog(plant_type)
    return sorted(profile["stages"].keys())


def get_plant_catalog(plant_type):
    profiles = load_plant_profiles()
    selected = (plant_type or "tomates").strip().lower()
    if selected not in profiles:
        selected = "tomates"
    return selected, profiles[selected]


def get_soil_profile(soil_type):
    profiles = load_soil_profiles()
    selected = (soil_type or "loam").strip().lower()
    if selected not in profiles:
        selected = "loam"
    return selected, profiles[selected]


def get_plant_profile(plant_type, plant_stage=DEFAULT_PLANT_STAGE, root_depth_override_cm=None):
    selected_plant, catalog = get_plant_catalog(plant_type)
    selected_stage = (plant_stage or DEFAULT_PLANT_STAGE).strip().lower()
    if selected_stage not in catalog["stages"]:
        selected_stage = DEFAULT_PLANT_STAGE

    stage_profile = catalog["stages"][selected_stage]
    return (
        selected_plant,
        selected_stage,
        {
            "root_depth_cm": float(root_depth_override_cm or catalog["root_depth_cm"]),
            "notes": catalog["notes"],
            "crop_coefficient": stage_profile["kc"],
            "optimal_aw_min_pct": stage_profile["optimal_aw_min_pct"],
            "optimal_aw_max_pct": stage_profile["optimal_aw_max_pct"],
            "stress_aw_pct": stage_profile["stress_aw_pct"],
            "target_aw_pct": stage_profile["target_aw_pct"],
        },
    )


def get_zone_plant_profile(zone_config: ZoneConfig):
    return get_plant_profile(
        zone_config.plant_type,
        plant_stage=zone_config.plant_stage,
        root_depth_override_cm=zone_config.root_depth_override_cm,
    )


def compute_available_water_pct(soil_moisture_vwc, soil_profile):
    field_capacity = soil_profile["field_capacity_vwc_pct"]
    wilting_point = soil_profile["wilting_point_vwc_pct"]
    denominator = field_capacity - wilting_point
    if denominator <= 0:
        return 0.0

    available_water_pct = ((soil_moisture_vwc - wilting_point) / denominator) * 100
    return round(clamp(available_water_pct, 0.0, 100.0), 2)


def compute_available_water_mm(plant_profile, soil_profile):
    root_depth_mm = plant_profile["root_depth_cm"] * 10
    available_fraction = (soil_profile["field_capacity_vwc_pct"] - soil_profile["wilting_point_vwc_pct"]) / 100
    return round(max(available_fraction, 0.0) * root_depth_mm, 2)


def compute_water_stress(available_water_pct, plant_profile):
    if available_water_pct < plant_profile["stress_aw_pct"]:
        return "high"
    if available_water_pct < plant_profile["optimal_aw_min_pct"]:
        return "medium"
    return "low"


def compute_target_deficit_mm(available_water_pct, plant_profile, soil_profile):
    total_available_water_mm = compute_available_water_mm(plant_profile, soil_profile)
    target_pct = plant_profile["target_aw_pct"]
    if available_water_pct >= target_pct:
        return 0.0

    deficit_pct = target_pct - available_water_pct
    return round(total_available_water_mm * (deficit_pct / 100), 2)
