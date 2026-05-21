import json
import os
import re
from datetime import datetime, timedelta

import pytz
import requests
from dotenv import load_dotenv

from core.agronomy_model import get_soil_profile, get_zone_plant_profile
from core.decision_engine import analyze_irrigation_state, make_rule_based_decision
from core.safety_rules import apply_safety_rules
from domain.models import SensorCalibration, SensorSnapshot, WeatherSnapshot, ZoneConfig, serialize_model

load_dotenv()

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_TIMEZONE = os.getenv("TIMEZONE", "Europe/Paris")
DEFAULT_CITY = os.getenv("CITY", "Paris")
DEFAULT_ZONE_AREA_M2 = float(os.getenv("ZONE_AREA_M2", "0.05"))
REQUEST_TIMEOUT_SECONDS = int(os.getenv("AI_TIMEOUT_SECONDS", "15"))

MODELS = [
    "anthropic/claude-3-5-haiku",
    "meta-llama/llama-3.3-70b-instruct:free",
    "openai/gpt-oss-120b:free",
]


def get_timezone():
    try:
        return pytz.timezone(DEFAULT_TIMEZONE)
    except Exception:
        return pytz.timezone("UTC")


def safe_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def weather_value(weather, key, default=None):
    if isinstance(weather, WeatherSnapshot):
        return getattr(weather, key, default)
    if isinstance(weather, dict):
        return weather.get(key, default)
    return getattr(weather, key, default)


def dict_to_weather(snapshot):
    if isinstance(snapshot, WeatherSnapshot):
        return snapshot
    if isinstance(snapshot, dict):
        return WeatherSnapshot(
            city=snapshot.get("city", DEFAULT_CITY),
            available=bool(snapshot.get("available", True)),
            desc=snapshot.get("desc", "indisponible"),
            temp_ext=snapshot.get("temp_ext"),
            temp_min_c=snapshot.get("temp_min_c"),
            temp_max_c=snapshot.get("temp_max_c"),
            humidity_ext=snapshot.get("humidity_ext"),
            wind_kmph=snapshot.get("wind_kmph"),
            uv_index=snapshot.get("uv_index"),
            solar_radiation_mj=snapshot.get("solar_radiation_mj"),
            elevation_m=snapshot.get("elevation_m"),
            rain_soon=bool(snapshot.get("rain_soon", False)),
            forecast_slots=snapshot.get("forecast_slots", []),
            et0_strategy_used=snapshot.get("et0_strategy_used"),
            error=snapshot.get("error"),
        )
    return WeatherSnapshot(city=DEFAULT_CITY, available=False, error="weather_unavailable")


def dict_to_zone_config(zone_config=None, **overrides):
    if isinstance(zone_config, ZoneConfig):
        return zone_config
    payload = {
        "zone_id": "zone_001",
        "name": "Zone 001",
        "plant_type": "tomates",
        "plant_stage": "mid",
        "soil_type": os.getenv("DEFAULT_SOIL_TYPE", "loam"),
        "zone_area_m2": DEFAULT_ZONE_AREA_M2,
        "root_depth_override_cm": None,
        "et0_strategy": "simple",
        "enabled": True,
    }
    if isinstance(zone_config, dict):
        payload.update(zone_config)
    payload.update({key: value for key, value in overrides.items() if value is not None})
    return ZoneConfig(**payload)


def dict_to_calibration(calibration=None, zone_id="zone_001", sensor_id="soil_main"):
    if isinstance(calibration, SensorCalibration):
        return calibration
    payload = {
        "sensor_id": sensor_id,
        "zone_id": zone_id,
        "dry_raw": 900.0,
        "wet_raw": 300.0,
        "vwc_min_pct": 0.0,
        "vwc_max_pct": 45.0,
        "installed_depth_cm": 10.0,
        "installed_at": "",
        "calibration_version": "v1",
        "notes": "",
    }
    if isinstance(calibration, dict):
        payload.update(calibration)
    return SensorCalibration(**payload)


def dict_to_snapshot(snapshot=None, **legacy_values):
    if isinstance(snapshot, SensorSnapshot):
        return snapshot
    measured_at = legacy_values.get("measured_at")
    if isinstance(snapshot, dict) and "measured_at" in snapshot:
        measured_at = snapshot.get("measured_at")
    if isinstance(measured_at, str):
        try:
            measured_at = datetime.fromisoformat(measured_at)
        except ValueError:
            measured_at = datetime.now().astimezone()
    payload = {
        "zone_id": legacy_values.get("zone_id", "zone_001"),
        "sensor_id": legacy_values.get("sensor_id", "soil_main"),
        "soil_moisture_raw": legacy_values.get("soil_moisture_raw"),
        "soil_moisture_vwc": legacy_values.get("soil_moisture_vwc"),
        "air_temp_c": legacy_values.get("air_temp_c"),
        "air_humidity_pct": legacy_values.get("air_humidity_pct"),
        "water_level_pct": legacy_values.get("water_level_pct"),
        "quality_flag": legacy_values.get("quality_flag", "ok"),
        "sensor_status": legacy_values.get("sensor_status", {}),
        "measured_at": measured_at or datetime.now().astimezone(),
    }
    if isinstance(snapshot, dict):
        payload.update(snapshot)
    return SensorSnapshot(**payload)


def get_weather(city=None):
    city = city or DEFAULT_CITY
    timezone = get_timezone()

    try:
        response = requests.get(f"https://wttr.in/{city}?format=j1", timeout=5)
        response.raise_for_status()
        data = response.json()
        current = data["current_condition"][0]
        first_day = (data.get("weather") or [{}])[0]
        now = datetime.now(timezone)
        rain_soon = False
        forecast_slots = []

        for day in data.get("weather", [])[:2]:
            date_value = day.get("date")
            for slot in day.get("hourly", []):
                hour = safe_int(slot.get("time", 0)) // 100
                try:
                    slot_dt = timezone.localize(datetime.strptime(f"{date_value} {hour:02d}:00", "%Y-%m-%d %H:%M"))
                except ValueError:
                    continue
                if now <= slot_dt <= now + timedelta(hours=6):
                    chance_of_rain = safe_int(slot.get("chanceofrain"))
                    forecast_slots.append(
                        {
                            "time": slot_dt.strftime("%H:%M"),
                            "chance_of_rain": chance_of_rain,
                        }
                    )
                    if chance_of_rain >= 50:
                        rain_soon = True

        return WeatherSnapshot(
            city=city,
            available=True,
            desc=current.get("weatherDesc", [{}])[0].get("value", "indisponible"),
            temp_ext=safe_float(current.get("temp_C"), None),
            temp_min_c=safe_float(first_day.get("mintempC"), None),
            temp_max_c=safe_float(first_day.get("maxtempC"), None),
            humidity_ext=safe_float(current.get("humidity"), None),
            wind_kmph=safe_float(current.get("windspeedKmph"), None),
            uv_index=safe_float(current.get("uvIndex"), None),
            solar_radiation_mj=safe_float(os.getenv("SOLAR_RADIATION_MJ"), None),
            elevation_m=safe_float(os.getenv("ELEVATION_M"), None),
            rain_soon=rain_soon,
            forecast_slots=forecast_slots,
        )
    except Exception as exc:
        return WeatherSnapshot(
            city=city,
            available=False,
            desc="indisponible",
            rain_soon=False,
            error=str(exc),
        )


def extract_json_object(raw_text):
    if isinstance(raw_text, dict):
        return raw_text

    text = (raw_text or "").strip()
    text = re.sub(r"^```json\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^```\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def build_advice_prompt(context, decision):
    weather = context["weather"]
    safety_flags = ", ".join(decision.get("safety_flags") or []) or "aucun"
    safety_cap_reason = decision.get("safety_cap_reason") or "aucune"
    return f"""Tu es AIOS, un assistant agronomique pour un systeme d'irrigation automatise.

La decision ci-dessous est deja prise par un moteur deterministe et ses regles de securite.
Tu ne dois ni changer l'action ni changer le volume.
Ta mission est seulement de fournir:
- une raison courte et claire
- un conseil agronomique utile

ZONE
- Zone: {decision['zone_id']}
- Plante: {decision['plant_type']}
- Stade: {decision['plant_stage']}
- Sol: {decision['soil_type']}
- Surface: {decision['zone_area_m2']} m2

CAPTEURS
- Humidite brute capteur: {decision.get('soil_moisture_raw')}
- VWC calibree: {decision['soil_moisture_vwc']}%
- Temperature air: {decision['air_temp_c']}C
- Humidite air: {decision.get('air_humidity_pct')}
- Niveau reservoir: {decision.get('water_level_pct')}
- Qualite mesure: {decision.get('quality_flag')}

AGRONOMIE
- Eau disponible: {decision['available_water_pct']}%
- Stress hydrique: {decision['water_stress']}
- Deficit racinaire: {decision['root_zone_deficit_mm']} mm
- ET0: {decision['et0_mm_day']} mm/j
- Strategie ET0 utilisee: {decision['et0_strategy_used']}
- ETc: {decision['etc_mm_day']} mm/j

DECISION FINALE
- Action finale: {decision['action']}
- Action recommandee avant securite: {decision['recommended_action']}
- Volume recommande: {decision['recommended_irrigation_ml']} ml
- Volume applique: {decision['applied_irrigation_ml']} ml
- Urgence: {decision['urgency']} ({decision['urgency_score']}/10)
- Resume de regles: {decision['rule_summary']}
- Motif safety cap: {safety_cap_reason}
- Flags safety: {safety_flags}

METEO
- Ville: {weather.city}
- Conditions: {weather.desc}
- Pluie proche: {'oui' if weather.rain_soon else 'non'}

Notes plante:
- {context['plant_profile']['notes']}

Reponds UNIQUEMENT en JSON valide:
{{
  "raison": "1 a 2 phrases courtes",
  "conseil": "conseil agronomique court"
}}"""


def fallback_advice(context, decision):
    if decision["action"] == "arroser":
        raison = (
            f"Le moteur agronomique detecte un stress hydrique {decision['water_stress']} "
            f"et applique {decision['applied_irrigation_ml']} ml apres securite."
        )
    elif decision.get("safety_cap_reason"):
        raison = (
            f"La recommandation n'est pas appliquee a cause de la regle de securite "
            f"{decision['safety_cap_reason']}."
        )
    else:
        raison = (
            f"Aucun apport n'est applique car {decision['rule_summary']} "
            f"avec une reserve hydrique a {decision['available_water_pct']}%."
        )

    return {
        "raison": raison,
        "conseil": context["plant_profile"]["notes"],
        "ai_advice_source": "local",
        "llm_model": "local",
        "raw_llm_response": "",
        "llm_prompt": "",
    }


def request_model_advice(prompt):
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY manquant")

    errors = []
    for model in MODELS:
        try:
            response = requests.post(
                OPENROUTER_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "temperature": 0.2,
                    "messages": [
                        {
                            "role": "system",
                            "content": "Tu es un assistant agronomique. Tu reponds uniquement en JSON valide sans markdown.",
                        },
                        {
                            "role": "user",
                            "content": prompt,
                        },
                    ],
                },
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            payload = response.json()
            raw_text = payload["choices"][0]["message"]["content"]
            parsed = extract_json_object(raw_text)
            return {
                "raison": (parsed.get("raison") or "").strip(),
                "conseil": (parsed.get("conseil") or "").strip(),
                "ai_advice_source": "ai",
                "llm_model": model,
                "raw_llm_response": raw_text,
                "llm_prompt": prompt,
            }
        except Exception as exc:
            errors.append(f"{model}: {exc}")

    raise RuntimeError(" | ".join(errors))


def enrich_with_advice(context, decision):
    prompt = build_advice_prompt(context, decision)
    try:
        advice = request_model_advice(prompt)
    except Exception:
        advice = fallback_advice(context, decision)

    if not advice.get("raison"):
        advice["raison"] = fallback_advice(context, decision)["raison"]
    if not advice.get("conseil"):
        advice["conseil"] = fallback_advice(context, decision)["conseil"]

    decision.update(
        {
            "raison": advice["raison"],
            "conseil": advice["conseil"],
            "ai_advice_source": advice["ai_advice_source"],
            "llm_model": advice["llm_model"],
            "model": advice["llm_model"],
            "raw_llm_response": advice["raw_llm_response"],
            "llm_prompt": advice["llm_prompt"],
        }
    )
    return decision


def build_context(
    snapshot=None,
    zone_config=None,
    calibration=None,
    history=None,
    interval_seconds=900,
    city=None,
    weather=None,
    **legacy_values,
):
    if snapshot is None:
        snapshot = dict_to_snapshot(
            soil_moisture_vwc=legacy_values.get("humidity"),
            air_temp_c=legacy_values.get("temperature"),
            soil_moisture_raw=legacy_values.get("soil_moisture_raw"),
            air_humidity_pct=legacy_values.get("air_humidity_pct"),
            water_level_pct=legacy_values.get("water_level_pct"),
            quality_flag=legacy_values.get("quality_flag", "ok"),
            sensor_status=legacy_values.get("sensor_status", {}),
            zone_id=legacy_values.get("zone_id", "zone_001"),
            sensor_id=legacy_values.get("sensor_id", "soil_main"),
            measured_at=legacy_values.get("measured_at"),
        )
    else:
        snapshot = dict_to_snapshot(snapshot)

    zone_config = dict_to_zone_config(
        zone_config,
        zone_id=legacy_values.get("zone_id", snapshot.zone_id),
        plant_type=legacy_values.get("plant_type"),
        plant_stage=legacy_values.get("plant_stage"),
        soil_type=legacy_values.get("soil_type"),
        zone_area_m2=legacy_values.get("zone_area_m2"),
        et0_strategy=legacy_values.get("et0_strategy"),
        root_depth_override_cm=legacy_values.get("root_depth_override_cm"),
    )
    calibration = dict_to_calibration(calibration, zone_id=zone_config.zone_id, sensor_id=snapshot.sensor_id)
    weather = dict_to_weather(weather or get_weather(city=city))

    _, _, plant_profile = get_zone_plant_profile(zone_config)
    _, soil_profile = get_soil_profile(zone_config.soil_type)
    analysis = analyze_irrigation_state(
        snapshot=snapshot,
        weather=weather,
        history=history or [],
        zone_config=zone_config,
        plant_profile=plant_profile,
        soil_profile=soil_profile,
        interval_seconds=safe_int(interval_seconds, 900),
        calibration=calibration,
    )
    decision = make_rule_based_decision(analysis)
    decision["calibration"] = calibration
    decision["interval_seconds"] = analysis["interval_seconds"]
    decision = apply_safety_rules(
        decision,
        snapshot=snapshot,
        recent_history=history or [],
        zone_config=zone_config,
        current_time=analysis["now"],
    )
    decision.update(
        {
            "decision_source": "rules",
            "source": "rules",
            "ai_advice_source": decision.get("ai_advice_source", "local"),
            "plant_type": zone_config.plant_type,
            "plant_stage": zone_config.plant_stage,
            "soil_type": zone_config.soil_type,
            "zone_area_m2": zone_config.zone_area_m2,
            "air_temperature_c": decision.get("air_temp_c"),
            "weather": serialize_model(weather),
        }
    )
    return {
        "snapshot": snapshot,
        "zone_config": zone_config,
        "calibration": calibration,
        "weather": weather,
        "history": history or [],
        "plant_profile": plant_profile,
        "soil_profile": soil_profile,
        "analysis": analysis,
        "decision": decision,
    }


def decide_irrigation(
    snapshot=None,
    zone_config=None,
    calibration=None,
    history=None,
    interval_seconds=900,
    city=None,
    weather=None,
    apply_ai=True,
    **legacy_values,
):
    context = build_context(
        snapshot=snapshot,
        zone_config=zone_config,
        calibration=calibration,
        history=history,
        interval_seconds=interval_seconds,
        city=city,
        weather=weather,
        **legacy_values,
    )
    decision = dict(context["decision"])
    if apply_ai:
        decision = enrich_with_advice(context, decision)
    else:
        decision.update(fallback_advice(context, decision))
    return decision


def ask_ai(snapshot=None, zone_config=None, calibration=None, history=None, interval_seconds=900, city=None, **legacy_values):
    decision = decide_irrigation(
        snapshot=snapshot,
        zone_config=zone_config,
        calibration=calibration,
        history=history,
        interval_seconds=interval_seconds,
        city=city,
        **legacy_values,
    )
    return json.dumps(serialize_model(decision), ensure_ascii=True)


if __name__ == "__main__":
    sample_snapshot = SensorSnapshot(
        zone_id="zone_001",
        sensor_id="soil_main",
        soil_moisture_raw=720.0,
        soil_moisture_vwc=14.2,
        air_temp_c=28.0,
        air_humidity_pct=42.0,
        water_level_pct=72.0,
        quality_flag="ok",
        sensor_status={"mode": "simulation"},
        measured_at=datetime.now().astimezone(),
    )
    sample_zone = ZoneConfig(
        zone_id="zone_001",
        name="Zone 001",
        plant_type="tomates",
        plant_stage="mid",
        soil_type="loam",
        zone_area_m2=0.05,
        et0_strategy="simple",
        enabled=True,
    )
    sample_decision = decide_irrigation(
        snapshot=sample_snapshot,
        zone_config=sample_zone,
        history=[],
        interval_seconds=900,
    )
    print(json.dumps(serialize_model(sample_decision), indent=2, ensure_ascii=True))
