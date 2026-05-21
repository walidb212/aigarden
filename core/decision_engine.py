from datetime import datetime, timedelta

from core.agronomy_model import (
    compute_available_water_mm,
    compute_available_water_pct,
    compute_target_deficit_mm,
    compute_water_stress,
)
from core.water_balance_model import estimate_cycle_water_loss_mm, estimate_et0, estimate_etc, mm_to_ml
from domain.models import SensorCalibration, SensorSnapshot, ZoneConfig


def safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def weather_attr(weather, key, default=None):
    if isinstance(weather, dict):
        return weather.get(key, default)
    return getattr(weather, key, default)


def parse_entry_datetime(entry, now=None):
    now = now or datetime.now().astimezone()
    recorded_at = entry.get("recorded_at")
    if recorded_at:
        try:
            parsed = datetime.fromisoformat(recorded_at)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=now.tzinfo)
            return parsed.astimezone(now.tzinfo)
        except ValueError:
            pass

    timestamp = entry.get("timestamp")
    if not timestamp:
        return None

    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(timestamp, fmt).time()
            candidate = now.replace(hour=parsed.hour, minute=parsed.minute, second=parsed.second, microsecond=0)
            if candidate > now + timedelta(minutes=5):
                candidate -= timedelta(days=1)
            return candidate
        except ValueError:
            continue
    return None


def analyze_watering_history(history, now=None, zone_id="zone_001"):
    now = now or datetime.now().astimezone()
    watering_events = []

    for item in history or []:
        if item.get("zone_id", zone_id) != zone_id:
            continue
        if (item.get("action") or "").lower() != "arroser":
            continue

        event_time = parse_entry_datetime(item, now=now)
        watering_events.append(
            {
                "recorded_at": event_time,
                "applied_irrigation_ml": float(
                    item.get("applied_irrigation_ml")
                    or item.get("quantite_ml")
                    or item.get("recommended_irrigation_ml")
                    or 0
                ),
            }
        )

    watering_events.sort(key=lambda item: item["recorded_at"] or now)
    last_event = watering_events[-1] if watering_events else None
    last_24h = [
        item
        for item in watering_events
        if item["recorded_at"] and now - item["recorded_at"] <= timedelta(hours=24)
    ]

    too_recent = False
    minutes_since_last = None
    if last_event and last_event["recorded_at"]:
        minutes_since_last = int((now - last_event["recorded_at"]).total_seconds() // 60)
        too_recent = minutes_since_last < 120

    return {
        "too_recent": too_recent,
        "minutes_since_last": minutes_since_last,
        "count_24h": len(last_24h),
        "volume_24h_ml": round(sum(item["applied_irrigation_ml"] for item in last_24h), 2),
    }


def build_time_context(now=None):
    now = now or datetime.now().astimezone()
    hour = now.hour

    if 6 <= hour < 10:
        return {"time": now.strftime("%H:%M"), "window": "ideal", "watering_score": 10}
    if 10 <= hour < 17:
        return {"time": now.strftime("%H:%M"), "window": "hot", "watering_score": 2}
    if 17 <= hour < 21:
        return {"time": now.strftime("%H:%M"), "window": "good", "watering_score": 8}
    return {"time": now.strftime("%H:%M"), "window": "night", "watering_score": 3}


def compute_urgency(analysis):
    water_stress = analysis["water_stress"]
    score = 2

    if water_stress == "high":
        score = 8
    elif water_stress == "medium":
        score = 5

    if analysis["etc_mm_day"] >= 5:
        score += 1
    if analysis["time_context"]["window"] in {"ideal", "good"} and analysis["recommended_irrigation_ml"] > 0:
        score += 1
    if weather_attr(analysis["weather"], "rain_soon", False) and water_stress != "high":
        score -= 2
    if analysis["watering_history"]["too_recent"] and water_stress != "high":
        score -= 2

    score = max(0, min(safe_int(score), 10))
    if score >= 7:
        return score, "haute"
    if score >= 4:
        return score, "moyenne"
    return score, "basse"


def analyze_irrigation_state(
    snapshot: SensorSnapshot,
    weather,
    history,
    zone_config: ZoneConfig,
    plant_profile,
    soil_profile,
    interval_seconds=900,
    calibration: SensorCalibration | None = None,
    current_time=None,
):
    now = current_time or snapshot.measured_at
    soil_moisture_vwc = float(snapshot.soil_moisture_vwc or 0.0)
    time_context = build_time_context(now)
    watering_history = analyze_watering_history(history, now=now, zone_id=zone_config.zone_id)

    available_water_pct = compute_available_water_pct(soil_moisture_vwc, soil_profile)
    total_available_water_mm = compute_available_water_mm(plant_profile, soil_profile)
    water_stress = compute_water_stress(available_water_pct, plant_profile)
    target_deficit_mm = compute_target_deficit_mm(available_water_pct, plant_profile, soil_profile)
    et0_result = estimate_et0(weather, strategy=zone_config.et0_strategy)
    et0_mm_day = et0_result["et0_mm_day"]
    etc_mm_day = estimate_etc(et0_mm_day, plant_profile["crop_coefficient"])
    interval_seconds = safe_int(interval_seconds, 900)
    cycle_water_loss_mm = estimate_cycle_water_loss_mm(etc_mm_day, interval_seconds)
    recommended_irrigation_ml = mm_to_ml(target_deficit_mm + cycle_water_loss_mm, zone_config.zone_area_m2)

    return {
        "zone_id": zone_config.zone_id,
        "sensor_id": snapshot.sensor_id,
        "now": now,
        "weather": weather,
        "zone_config": zone_config,
        "plant_profile": plant_profile,
        "soil_profile": soil_profile,
        "calibration": calibration,
        "snapshot": snapshot,
        "time_context": time_context,
        "watering_history": watering_history,
        "available_water_pct": available_water_pct,
        "total_available_water_mm": total_available_water_mm,
        "water_stress": water_stress,
        "root_zone_deficit_mm": target_deficit_mm,
        "et0_mm_day": et0_mm_day,
        "et0_strategy_used": et0_result["strategy_used"],
        "etc_mm_day": etc_mm_day,
        "cycle_water_loss_mm": cycle_water_loss_mm,
        "recommended_irrigation_ml": round(recommended_irrigation_ml, 2),
        "interval_seconds": interval_seconds,
    }


def make_rule_based_decision(analysis):
    water_stress = analysis["water_stress"]
    weather = analysis["weather"]
    time_context = analysis["time_context"]
    watering_history = analysis["watering_history"]

    rule_summary = []
    recommended_action = "rien"

    if water_stress == "high":
        recommended_action = "arroser"
        rule_summary.append("stress hydrique eleve")
    elif weather_attr(weather, "rain_soon", False):
        rule_summary.append("pluie proche, irrigation differee")
    elif watering_history["too_recent"]:
        rule_summary.append("arrosage recent, laisser repondre le sol")
    elif water_stress == "medium":
        rule_summary.append("zone de surveillance, pas encore sous le seuil de stress")
    else:
        rule_summary.append("reserve hydrique suffisante")

    if time_context["window"] == "hot" and water_stress != "high":
        rule_summary.append("fenetre chaude, eviter d'arroser")
    elif time_context["window"] == "night" and water_stress != "high":
        rule_summary.append("controle de nuit, reevaluation prochaine")

    if recommended_action == "arroser":
        rule_summary.append("volume calcule sur deficit racinaire et perte ET")

    urgency_score, urgency = compute_urgency(analysis)

    if recommended_action == "arroser":
        next_check = 15 if urgency == "haute" else 30
    elif water_stress == "medium":
        next_check = 30
    else:
        next_check = 60

    snapshot = analysis["snapshot"]
    return {
        "zone_id": analysis["zone_id"],
        "sensor_id": snapshot.sensor_id,
        "plant_type": analysis["zone_config"].plant_type,
        "plant_stage": analysis["zone_config"].plant_stage,
        "soil_type": analysis["zone_config"].soil_type,
        "action": recommended_action,
        "recommended_action": recommended_action,
        "recommended_irrigation_ml": analysis["recommended_irrigation_ml"],
        "applied_irrigation_ml": analysis["recommended_irrigation_ml"] if recommended_action == "arroser" else 0.0,
        "safety_cap_reason": "",
        "safety_flags": [],
        "decision_source": "rules",
        "source": "rules",
        "ai_advice_source": "local",
        "urgency": urgency,
        "urgence": urgency,
        "urgency_score": urgency_score,
        "water_stress": water_stress,
        "available_water_pct": analysis["available_water_pct"],
        "root_zone_deficit_mm": analysis["root_zone_deficit_mm"],
        "et0_mm_day": analysis["et0_mm_day"],
        "et0_strategy_used": analysis["et0_strategy_used"],
        "etc_mm_day": analysis["etc_mm_day"],
        "cycle_water_loss_mm": analysis["cycle_water_loss_mm"],
        "rule_summary": "; ".join(rule_summary),
        "soil_moisture_raw": snapshot.soil_moisture_raw,
        "soil_moisture_vwc": snapshot.soil_moisture_vwc,
        "air_temp_c": snapshot.air_temp_c,
        "air_temperature_c": snapshot.air_temp_c,
        "air_humidity_pct": snapshot.air_humidity_pct,
        "water_level_pct": snapshot.water_level_pct,
        "quality_flag": snapshot.quality_flag,
        "sensor_status": snapshot.sensor_status,
        "measured_at": snapshot.measured_at,
        "zone_area_m2": analysis["zone_config"].zone_area_m2,
        "prochain_check": next_check,
        "watering_recent": analysis["watering_history"]["too_recent"],
        "rain_soon": weather_attr(weather, "rain_soon", False),
        "time_window": time_context["window"],
    }
