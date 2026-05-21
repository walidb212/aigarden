import math


def clamp(value, low, high):
    return max(low, min(value, high))


def safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def weather_value(weather, key, default=0.0):
    if isinstance(weather, dict):
        return safe_float(weather.get(key), default)
    return safe_float(getattr(weather, key, default), default)


def estimate_et0_simple(weather):
    temp_ext = weather_value(weather, "temp_ext")
    wind_kmph = weather_value(weather, "wind_kmph")
    uv_index = weather_value(weather, "uv_index")
    humidity_ext = weather_value(weather, "humidity_ext")

    et0 = 1.0 + (0.10 * temp_ext) + (0.03 * wind_kmph) + (0.15 * uv_index) - (0.02 * humidity_ext)
    return round(clamp(et0, 0.5, 8.0), 2)


def has_fao56_inputs(weather):
    required = ("temp_min_c", "temp_max_c", "humidity_ext", "wind_kmph", "solar_radiation_mj", "elevation_m")
    return all(weather_value(weather, field, None) is not None for field in required)


def saturation_vapor_pressure(temp_c):
    return 0.6108 * math.exp((17.27 * temp_c) / (temp_c + 237.3))


def estimate_et0_fao56(weather):
    temp_min_c = weather_value(weather, "temp_min_c")
    temp_max_c = weather_value(weather, "temp_max_c")
    humidity_ext = weather_value(weather, "humidity_ext")
    wind_kmph = weather_value(weather, "wind_kmph")
    solar_radiation_mj = weather_value(weather, "solar_radiation_mj")
    elevation_m = weather_value(weather, "elevation_m")

    mean_temp = (temp_min_c + temp_max_c) / 2
    delta = 4098 * (0.6108 * math.exp((17.27 * mean_temp) / (mean_temp + 237.3))) / ((mean_temp + 237.3) ** 2)
    pressure = 101.3 * (((293 - (0.0065 * elevation_m)) / 293) ** 5.26)
    gamma = 0.000665 * pressure
    es = (saturation_vapor_pressure(temp_max_c) + saturation_vapor_pressure(temp_min_c)) / 2
    ea = es * (humidity_ext / 100)
    net_radiation = 0.77 * solar_radiation_mj
    wind_ms = wind_kmph / 3.6

    numerator = (0.408 * delta * net_radiation) + (gamma * (900 / (mean_temp + 273)) * wind_ms * (es - ea))
    denominator = delta + gamma * (1 + (0.34 * wind_ms))
    if denominator == 0:
        return 0.5
    return round(clamp(numerator / denominator, 0.5, 8.0), 2)


def estimate_et0(weather, strategy="simple"):
    requested_strategy = (strategy or "simple").strip().lower()
    if requested_strategy == "fao56" and has_fao56_inputs(weather):
        return {"et0_mm_day": estimate_et0_fao56(weather), "strategy_used": "fao56"}
    if requested_strategy == "fao56":
        return {"et0_mm_day": estimate_et0_simple(weather), "strategy_used": "simple_fallback"}
    return {"et0_mm_day": estimate_et0_simple(weather), "strategy_used": "simple"}


def estimate_etc(et0_mm_day, crop_coefficient):
    return round(max(et0_mm_day, 0.0) * max(crop_coefficient, 0.0), 2)


def estimate_cycle_water_loss_mm(etc_mm_day, interval_seconds):
    if interval_seconds <= 0:
        return 0.0
    return round(max(etc_mm_day, 0.0) * (interval_seconds / 86400), 4)


def mm_to_ml(mm_value, zone_area_m2):
    if zone_area_m2 <= 0:
        return 0.0
    return round(max(mm_value, 0.0) * zone_area_m2 * 1000, 2)


def ml_to_mm(ml_value, zone_area_m2):
    if zone_area_m2 <= 0:
        return 0.0
    return round(max(ml_value, 0.0) / (zone_area_m2 * 1000), 4)


def mm_to_delta_vwc_pct(mm_value, root_depth_cm):
    root_depth_mm = max(root_depth_cm, 0.0) * 10
    if root_depth_mm <= 0:
        return 0.0
    return round((max(mm_value, 0.0) / root_depth_mm) * 100, 4)
