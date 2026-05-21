from datetime import datetime, timedelta

from domain.models import SensorCalibration, SensorSnapshot, ZoneConfig
from hardware.calibration import calibration_range


def parse_recorded_at(entry, now):
    recorded_at = entry.get("recorded_at")
    if recorded_at:
        try:
            parsed = datetime.fromisoformat(recorded_at)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=now.tzinfo)
            return parsed.astimezone(now.tzinfo)
        except ValueError:
            return None
    return None


def recent_zone_history(history, zone_id):
    return [entry for entry in history or [] if entry.get("zone_id", "zone_001") == zone_id]


def applied_last_24h(history, now):
    total = 0.0
    for entry in history:
        recorded_at = parse_recorded_at(entry, now)
        if not recorded_at or now - recorded_at > timedelta(hours=24):
            continue
        total += float(entry.get("applied_irrigation_ml") or entry.get("quantite_ml") or 0)
    return round(total, 2)


def close_watering_count(history, now):
    count = 0
    for entry in history:
        recorded_at = parse_recorded_at(entry, now)
        if not recorded_at or now - recorded_at > timedelta(hours=6):
            continue
        if (entry.get("action") or "").lower() == "arroser" and float(entry.get("applied_irrigation_ml") or entry.get("quantite_ml") or 0) > 0:
            count += 1
    return count


def recent_raw_values(history, now):
    values = []
    for entry in history:
        raw_value = entry.get("soil_moisture_raw")
        if raw_value is None:
            continue
        recorded_at = parse_recorded_at(entry, now)
        if not recorded_at or now - recorded_at > timedelta(hours=24):
            continue
        values.append(float(raw_value))
    return values[-8:]


def apply_safety_rules(recommendation, snapshot: SensorSnapshot, recent_history, zone_config: ZoneConfig, current_time=None):
    now = current_time or datetime.now().astimezone()
    zone_history = recent_zone_history(recent_history, zone_config.zone_id)
    safety_flags = list(recommendation.get("safety_flags", []))
    safety_cap_reason = ""
    recommended_irrigation_ml = round(max(float(recommendation.get("recommended_irrigation_ml") or 0.0), 0.0), 2)
    recommended_action = recommendation.get("recommended_action") or recommendation.get("action", "rien")
    applied_irrigation_ml = recommended_irrigation_ml if recommended_action == "arroser" else 0.0
    interval_seconds = max(int(recommendation.get("interval_seconds") or 900), 1)
    calibration: SensorCalibration | None = recommendation.get("calibration")
    water_stress = recommendation["water_stress"]

    if snapshot.quality_flag and snapshot.quality_flag != "ok":
        safety_flags.append(snapshot.quality_flag)

    if snapshot.soil_moisture_raw is None or snapshot.soil_moisture_vwc is None:
        safety_flags.append("missing")

    if snapshot.measured_at < now - timedelta(seconds=2 * interval_seconds):
        safety_flags.append("stale_reading")

    if calibration and snapshot.soil_moisture_raw is not None:
        low, high = calibration_range(calibration, margin_ratio=0.1)
        if not (low <= snapshot.soil_moisture_raw <= high):
            safety_flags.append("out_of_range")

    if snapshot.water_level_pct is not None and snapshot.water_level_pct <= 5:
        safety_flags.append("reservoir_empty")

    raw_values = recent_raw_values(zone_history, now)
    if len(raw_values) >= 8 and max(raw_values) - min(raw_values) < 0.1:
        safety_flags.append("flatline")

    if close_watering_count(zone_history, now) >= 3 and water_stress != "high":
        safety_flags.append("too_many_close_waters")

    max_cycle_ml = zone_config.zone_area_m2 * 6000
    max_daily_ml = zone_config.zone_area_m2 * 12000
    if applied_irrigation_ml > max_cycle_ml:
        applied_irrigation_ml = round(max_cycle_ml, 2)
        safety_cap_reason = "max_cycle_limit"

    remaining_daily = max_daily_ml - applied_last_24h(zone_history, now)
    if remaining_daily <= 0:
        applied_irrigation_ml = 0.0
        safety_cap_reason = "max_daily_limit"
    elif applied_irrigation_ml > remaining_daily:
        applied_irrigation_ml = round(remaining_daily, 2)
        safety_cap_reason = "max_daily_limit"

    blocking_flags = {
        "reservoir_empty",
        "stale_reading",
        "out_of_range",
        "missing",
        "flatline",
        "read_error",
        "too_many_close_waters",
    }
    if any(flag in blocking_flags for flag in safety_flags):
        applied_irrigation_ml = 0.0
        if not safety_cap_reason:
            safety_cap_reason = next(flag for flag in safety_flags if flag in blocking_flags)

    action = "arroser" if applied_irrigation_ml > 0 else "rien"
    recommendation["recommended_action"] = recommended_action
    recommendation["action"] = action
    recommendation["applied_irrigation_ml"] = round(applied_irrigation_ml, 2)
    recommendation["quantite_ml"] = round(applied_irrigation_ml, 2)
    recommendation["safety_cap_reason"] = safety_cap_reason
    recommendation["safety_flags"] = sorted(set(safety_flags))
    if recommendation["safety_flags"] and recommendation.get("quality_flag") == "ok":
        recommendation["quality_flag"] = recommendation["safety_flags"][0]
    return recommendation
