import csv
import io
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request
from flask_socketio import SocketIO

from ai_engine import build_context, decide_irrigation, get_weather
from core.agronomy_model import DEFAULT_PLANT_STAGE, get_plant_profile, get_soil_profile, get_zone_plant_profile, list_plant_stages, list_plant_types, list_soil_types
from core.safety_rules import apply_safety_rules
from core.water_balance_model import estimate_cycle_water_loss_mm, estimate_et0, estimate_etc
from domain.models import HardwareConfig, SensorCalibration, ZoneConfig, serialize_model
from hardware import pump, sensors
from hardware.logging_utils import log_hardware_event
from storage.db import (
    DEFAULT_SENSOR_ID,
    DEFAULT_ZONE_ID,
    count_decisions,
    get_decision_export_rows,
    get_latest_calibration_sample,
    get_latest_state,
    get_recent_history,
    get_telemetry_export_rows,
    init_db,
    insert_calibration_sample,
    insert_decision,
    insert_telemetry,
    load_calibration,
    load_settings,
    load_zone,
    save_calibration,
    save_settings,
    save_zone,
)

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "aigarden.log"
HISTORY_LIMIT = int(os.getenv("HISTORY_LIMIT", "100"))
AI_LOOP_INTERVAL_SECONDS = int(os.getenv("AI_LOOP_INTERVAL_SECONDS", "900"))

app = Flask(__name__, template_folder="templates")
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "ai-garden-dev")
socketio = SocketIO(app, cors_allowed_origins="*")

runtime_lock = threading.Lock()
loop_started = False
loop_start_lock = threading.Lock()
runtime_diagnostics = {
    "pump_status": "not_tested",
    "last_hardware_error": "",
    "driver_status": {},
    "last_sensor_read_at": None,
    "soil_quality_flag": None,
}


def parse_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no"}


def default_hardware_mode():
    explicit = os.getenv("HARDWARE_MODE")
    if explicit:
        return explicit.strip().lower()
    return "simulation" if parse_bool(os.getenv("SIMULATION", "true")) else "gpio"


def default_app_settings():
    hardware_mode = default_hardware_mode()
    return {
        "city": os.getenv("CITY", "Paris"),
        "simulation": hardware_mode != "gpio",
        "active_zone_id": DEFAULT_ZONE_ID,
        "hardware_mode": hardware_mode,
        "read_only_mode": parse_bool(os.getenv("READ_ONLY_MODE", "true")),
        "spi_channel": int(os.getenv("SPI_CHANNEL", "0")),
        "dht_enabled": parse_bool(os.getenv("DHT_ENABLED", "true")),
        "dht_gpio_pin": int(os.getenv("DHT_GPIO_PIN", "4")),
        "pump_gpio_pin": int(os.getenv("PUMP_GPIO_PIN", "17")),
        "pump_active_low": parse_bool(os.getenv("PUMP_ACTIVE_LOW", "true")),
    }


def default_zone_settings():
    plant_type, plant_stage, _ = get_plant_profile(os.getenv("PLANT_TYPE", "tomates"), os.getenv("PLANT_STAGE", DEFAULT_PLANT_STAGE))
    soil_type, _ = get_soil_profile(os.getenv("DEFAULT_SOIL_TYPE", "loam"))
    return {
        "zone_id": DEFAULT_ZONE_ID,
        "name": "Zone 001",
        "plant_type": plant_type,
        "plant_stage": plant_stage,
        "soil_type": soil_type,
        "zone_area_m2": float(os.getenv("ZONE_AREA_M2", "0.05")),
        "root_depth_override_cm": None,
        "et0_strategy": os.getenv("ET0_STRATEGY", "simple_fallback"),
        "enabled": True,
    }


def default_calibration_settings():
    return {
        "zone_id": DEFAULT_ZONE_ID,
        "sensor_id": DEFAULT_SENSOR_ID,
        "dry_raw": float(os.getenv("SOIL_SENSOR_DRY_RAW", "900")),
        "wet_raw": float(os.getenv("SOIL_SENSOR_WET_RAW", "300")),
        "vwc_min_pct": float(os.getenv("SOIL_SENSOR_VWC_MIN", "0")),
        "vwc_max_pct": float(os.getenv("SOIL_SENSOR_VWC_MAX", "45")),
        "installed_depth_cm": float(os.getenv("SOIL_SENSOR_DEPTH_CM", "10")),
        "installed_at": os.getenv("SOIL_SENSOR_INSTALLED_AT", ""),
        "calibration_version": os.getenv("SOIL_SENSOR_CALIBRATION_VERSION", "v1"),
        "notes": os.getenv("SOIL_SENSOR_CALIBRATION_NOTES", ""),
    }


def sync_runtime_env(app_state):
    os.environ["HARDWARE_MODE"] = app_state["hardware_mode"]
    os.environ["SIMULATION"] = "true" if app_state["hardware_mode"] != "gpio" else "false"
    os.environ["READ_ONLY_MODE"] = "true" if parse_bool(app_state["read_only_mode"]) else "false"
    os.environ["SPI_CHANNEL"] = str(app_state["spi_channel"])
    os.environ["DHT_ENABLED"] = "true" if parse_bool(app_state["dht_enabled"]) else "false"
    os.environ["DHT_GPIO_PIN"] = str(app_state["dht_gpio_pin"])
    os.environ["PUMP_GPIO_PIN"] = str(app_state["pump_gpio_pin"])
    os.environ["PUMP_ACTIVE_LOW"] = "true" if parse_bool(app_state["pump_active_low"]) else "false"


def ensure_storage():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["AIGARDEN_LOG_FILE"] = str(LOG_FILE)
    init_db(default_zone=default_zone_settings(), default_calibration=default_calibration_settings())


ensure_storage()
app_settings = load_settings(default_app_settings())
zone_settings = load_zone(app_settings["active_zone_id"], default_zone_settings())
calibration_settings = load_calibration(zone_settings["zone_id"], DEFAULT_SENSOR_ID, default_calibration_settings())
sync_runtime_env(app_settings)


def runtime_snapshot():
    with runtime_lock:
        return dict(app_settings), dict(zone_settings), dict(calibration_settings)


def current_app_settings():
    app_state, _, _ = runtime_snapshot()
    return app_state


def current_settings():
    _, zone_state, _ = runtime_snapshot()
    return zone_state


def current_calibration():
    _, _, calibration_state = runtime_snapshot()
    return calibration_state


def refresh_runtime():
    global app_settings, zone_settings, calibration_settings, runtime_diagnostics
    ensure_storage()
    with runtime_lock:
        app_settings = load_settings(default_app_settings())
        zone_settings = load_zone(app_settings["active_zone_id"], default_zone_settings())
        calibration_settings = load_calibration(zone_settings["zone_id"], DEFAULT_SENSOR_ID, default_calibration_settings())
        runtime_diagnostics = {
            "pump_status": "not_tested",
            "last_hardware_error": "",
            "driver_status": {},
            "last_sensor_read_at": None,
            "soil_quality_flag": None,
        }
        sync_runtime_env(app_settings)
    return runtime_snapshot()


def refresh_settings():
    return refresh_runtime()


def zone_dataclass(zone_dict):
    return ZoneConfig(**zone_dict)


def calibration_dataclass(calibration_dict):
    return SensorCalibration(**calibration_dict)


def hardware_dataclass(app_state):
    return HardwareConfig(
        hardware_mode=app_state["hardware_mode"],
        read_only_mode=parse_bool(app_state["read_only_mode"]),
        spi_channel=int(app_state["spi_channel"]),
        dht_enabled=parse_bool(app_state["dht_enabled"]),
        dht_gpio_pin=int(app_state["dht_gpio_pin"]),
        pump_gpio_pin=int(app_state["pump_gpio_pin"]),
        pump_active_low=parse_bool(app_state["pump_active_low"]),
    )


def hardware_summary(app_state):
    return serialize_model(hardware_dataclass(app_state))


def current_runtime_diagnostics():
    with runtime_lock:
        return dict(runtime_diagnostics)


def log_health_state():
    app_state = current_app_settings()
    diagnostics = current_runtime_diagnostics()
    driver_status = diagnostics.get("driver_status") or {}
    log_hardware_event(
        "HEALTH",
        "hardware state changed",
        dedupe_key="health_state",
        hardware_mode=app_state["hardware_mode"],
        read_only_mode=parse_bool(app_state["read_only_mode"]),
        soil_status=driver_status.get("soil"),
        air_status=driver_status.get("air"),
        pump_status=diagnostics.get("pump_status"),
        last_error=diagnostics.get("last_hardware_error"),
    )


def update_runtime_diagnostics(**patch):
    global runtime_diagnostics
    with runtime_lock:
        for key, value in patch.items():
            if key == "last_hardware_error" and value in (None, ""):
                continue
            runtime_diagnostics[key] = value
    log_health_state()
    return current_runtime_diagnostics()


def extract_snapshot_error(snapshot):
    sensor_status = snapshot.sensor_status or {}
    if sensor_status.get("soil_driver_error"):
        return sensor_status["soil_driver_error"]
    if sensor_status.get("air_driver_error"):
        return sensor_status["air_driver_error"]
    if snapshot.quality_flag not in {"ok", "disabled"}:
        return snapshot.quality_flag
    return ""


def register_sensor_snapshot(snapshot):
    update_runtime_diagnostics(
        driver_status=snapshot.sensor_status or {},
        last_sensor_read_at=snapshot.measured_at.isoformat(),
        soil_quality_flag=snapshot.quality_flag,
        last_hardware_error=extract_snapshot_error(snapshot),
    )


def register_pump_result(pump_result):
    error = ""
    if pump_result.command_status in {"driver_error", "not_available"}:
        error = pump_result.details.get("reason", pump_result.command_status)
    update_runtime_diagnostics(pump_status=pump_result.command_status, last_hardware_error=error)


def calibration_warnings(dry_raw, wet_raw):
    warnings = []
    if dry_raw < wet_raw:
        warnings.append("dry_raw_lower_than_wet_raw")
    return warnings


def log_calibration_warning(warning_code, dry_raw, wet_raw, sensor_id):
    if warning_code == "dry_raw_lower_than_wet_raw":
        log_hardware_event("CAL", "calibration polarity warning", dry_raw=dry_raw, wet_raw=wet_raw, sensor_id=sensor_id)


def log_safety_event(decision):
    safety_flags = decision.get("safety_flags") or []
    safety_cap_reason = decision.get("safety_cap_reason")
    if not safety_flags and not safety_cap_reason:
        return
    if decision.get("recommended_irrigation_ml", 0) <= decision.get("applied_irrigation_ml", 0) and decision.get("recommended_action") == decision.get("action"):
        return
    log_hardware_event(
        "SAFETY",
        "irrigation denied",
        safety_cap_reason=safety_cap_reason or "safety_rule",
        safety_flags=",".join(safety_flags),
        quality_flag=decision.get("quality_flag"),
        raw_value=decision.get("soil_moisture_raw"),
    )


def get_calibration_samples(zone_id=DEFAULT_ZONE_ID, sensor_id=DEFAULT_SENSOR_ID):
    return {
        "dry": get_latest_calibration_sample(zone_id, sensor_id, "dry"),
        "wet": get_latest_calibration_sample(zone_id, sensor_id, "wet"),
    }


def update_app_settings(patch):
    global app_settings
    with runtime_lock:
        app_settings.update(patch)
        if "hardware_mode" in patch:
            app_settings["simulation"] = patch["hardware_mode"] != "gpio"
        save_settings(app_settings)
        sync_runtime_env(app_settings)
        updated = dict(app_settings)
    log_health_state()
    return updated


def update_zone_settings(patch):
    global zone_settings
    with runtime_lock:
        zone_settings.update(patch)
        zone_settings = save_zone(zone_settings)
        return dict(zone_settings)


def update_calibration_settings(patch):
    global calibration_settings
    with runtime_lock:
        calibration_settings.update(patch)
        calibration_settings = save_calibration(calibration_settings)
        return dict(calibration_settings)


def write_log(entry):
    log_line = (
        f"{entry['recorded_at']} | Zone: {entry['zone_id']} | Plant: {entry['plant_type']} ({entry['plant_stage']}) | "
        f"Soil: {entry['soil_type']} | Raw: {entry.get('soil_moisture_raw')} | VWC: {entry['soil_moisture_vwc']}% | "
        f"Temp: {entry['air_temperature_c']}C | AW: {entry['available_water_pct']}% | Stress: {entry['water_stress']} | "
        f"Action: {entry['action']} | Recommended: {entry['recommended_irrigation_ml']}ml | Applied: {entry['applied_irrigation_ml']}ml | "
        f"Quality: {entry.get('quality_flag')} | Safety: {entry.get('safety_cap_reason') or 'none'} | "
        f"Hardware: {entry.get('sensor_status', {}).get('hardware_mode', 'n/a')} | Reason: {entry['raison']}\n"
    )
    with LOG_FILE.open("a", encoding="utf-8") as handle:
        handle.write(log_line)


def persist_cycle(recorded_at, snapshot, weather, zone_config, decision, manual=False):
    telemetry_id = insert_telemetry(
        {
            "zone_id": zone_config.zone_id,
            "sensor_id": snapshot.sensor_id,
            "recorded_at": recorded_at,
            "measured_at": snapshot.measured_at.isoformat(),
            "soil_moisture_raw": snapshot.soil_moisture_raw,
            "soil_moisture_vwc": snapshot.soil_moisture_vwc,
            "quality_flag": decision.get("quality_flag", snapshot.quality_flag),
            "air_temperature_c": snapshot.air_temp_c,
            "air_humidity_pct": snapshot.air_humidity_pct,
            "water_level_pct": snapshot.water_level_pct,
            "sensor_status": snapshot.sensor_status,
            "plant_type": zone_config.plant_type,
            "plant_stage": zone_config.plant_stage,
            "soil_type": zone_config.soil_type,
            "zone_area_m2": zone_config.zone_area_m2,
            "weather": serialize_model(weather),
            "temp_ext": getattr(weather, "temp_ext", None),
            "humidity_ext": getattr(weather, "humidity_ext", None),
            "wind_kmph": getattr(weather, "wind_kmph", None),
            "uv_index": getattr(weather, "uv_index", None),
            "et0_mm_day": decision.get("et0_mm_day"),
            "et0_strategy_used": decision.get("et0_strategy_used"),
            "etc_mm_day": decision.get("etc_mm_day"),
            "available_water_pct": decision.get("available_water_pct"),
            "water_stress": decision.get("water_stress"),
            "root_zone_deficit_mm": decision.get("root_zone_deficit_mm"),
        }
    )
    insert_decision(
        {
            "zone_id": zone_config.zone_id,
            "telemetry_id": telemetry_id,
            "action": decision["action"],
            "recommended_action": decision.get("recommended_action", decision["action"]),
            "recommended_irrigation_ml": decision["recommended_irrigation_ml"],
            "applied_irrigation_ml": decision["applied_irrigation_ml"],
            "urgency": decision["urgency"],
            "urgency_score": decision["urgency_score"],
            "rule_summary": decision["rule_summary"],
            "safety_cap_reason": decision.get("safety_cap_reason"),
            "safety_flags": decision.get("safety_flags", []),
            "raison": decision.get("raison", ""),
            "conseil": decision.get("conseil", ""),
            "llm_model": decision.get("llm_model", "local"),
            "llm_prompt": decision.get("llm_prompt", ""),
            "raw_llm_response": decision.get("raw_llm_response", ""),
            "decision_source": decision.get("decision_source", "rules"),
            "ai_advice_source": decision.get("ai_advice_source", "local"),
            "manual": manual,
            "recorded_at": recorded_at,
        }
    )
    entry = get_latest_state(zone_config.zone_id)
    if entry:
        write_log(entry)
        socketio.emit("update", entry)
    return entry


def is_gpio_read_only(app_state=None):
    app_state = app_state or current_app_settings()
    return app_state.get("hardware_mode") == "gpio" and parse_bool(app_state.get("read_only_mode", True))


def apply_simulated_loss(weather, zone_config, app_state):
    if app_state.get("hardware_mode") == "gpio":
        return
    _, _, plant_profile = get_zone_plant_profile(zone_config)
    et0_result = estimate_et0(weather, strategy=zone_config.et0_strategy)
    etc_mm_day = estimate_etc(et0_result["et0_mm_day"], plant_profile["crop_coefficient"])
    cycle_water_loss_mm = estimate_cycle_water_loss_mm(etc_mm_day, AI_LOOP_INTERVAL_SECONDS)
    sensors.apply_simulated_cycle_loss(cycle_water_loss_mm, plant_profile["root_depth_cm"])


def finalize_pump_result(decision, pump_result):
    register_pump_result(pump_result)
    decision["applied_irrigation_ml"] = pump_result.applied_irrigation_ml
    decision["quantite_ml"] = pump_result.applied_irrigation_ml
    if pump_result.applied_irrigation_ml <= 0:
        decision["action"] = "rien"
        decision["safety_cap_reason"] = decision.get("safety_cap_reason") or pump_result.command_status
        decision["safety_flags"] = sorted(set((decision.get("safety_flags") or []) + [pump_result.command_status]))
    return decision


def run_ai_cycle():
    app_state, zone_state, calibration_state = runtime_snapshot()
    zone_config = zone_dataclass(zone_state)
    calibration = calibration_dataclass(calibration_state)
    weather = get_weather(city=app_state["city"])
    apply_simulated_loss(weather, zone_config, app_state)
    snapshot = sensors.read_sensor_snapshot(zone_config, calibration)
    register_sensor_snapshot(snapshot)
    history = get_recent_history(limit=HISTORY_LIMIT, zone_id=zone_config.zone_id)
    decision = decide_irrigation(
        snapshot=snapshot,
        zone_config=zone_config,
        calibration=calibration,
        history=history,
        interval_seconds=AI_LOOP_INTERVAL_SECONDS,
        city=app_state["city"],
        weather=weather,
    )
    _, _, plant_profile = get_zone_plant_profile(zone_config)
    requested_ml = float(decision.get("applied_irrigation_ml") or 0.0)
    if requested_ml > 0:
        pump_result = pump.apply_irrigation(requested_ml, zone_config=zone_config, root_depth_cm=plant_profile["root_depth_cm"])
        decision = finalize_pump_result(decision, pump_result)
    log_safety_event(decision)
    recorded_at = datetime.now().astimezone().isoformat()
    return persist_cycle(recorded_at, snapshot, weather, zone_config, decision, manual=False)


def ai_loop():
    while True:
        run_ai_cycle()
        time.sleep(AI_LOOP_INTERVAL_SECONDS)


def build_manual_decision(amount_ml):
    app_state, zone_state, calibration_state = runtime_snapshot()
    zone_config = zone_dataclass(zone_state)
    calibration = calibration_dataclass(calibration_state)
    weather = get_weather(city=app_state["city"])
    snapshot = sensors.read_sensor_snapshot(zone_config, calibration)
    register_sensor_snapshot(snapshot)
    history = get_recent_history(limit=HISTORY_LIMIT, zone_id=zone_config.zone_id)
    context = build_context(
        snapshot=snapshot,
        zone_config=zone_config,
        calibration=calibration,
        history=history,
        interval_seconds=AI_LOOP_INTERVAL_SECONDS,
        city=app_state["city"],
        weather=weather,
    )
    manual_decision = dict(context["decision"])
    manual_decision.update(
        {
            "action": "arroser",
            "recommended_action": "arroser",
            "recommended_irrigation_ml": round(float(amount_ml), 2),
            "applied_irrigation_ml": round(float(amount_ml), 2),
            "quantite_ml": round(float(amount_ml), 2),
            "rule_summary": "arrosage manuel force depuis le dashboard",
            "decision_source": "manual",
            "source": "manual",
            "safety_flags": [],
            "safety_cap_reason": "",
        }
    )
    manual_decision = apply_safety_rules(manual_decision, snapshot=snapshot, recent_history=history, zone_config=zone_config, current_time=snapshot.measured_at)
    manual_decision.update({"decision_source": "manual", "source": "manual", "ai_advice_source": "local", "llm_model": "local", "model": "local", "llm_prompt": "", "raw_llm_response": ""})
    if manual_decision["action"] == "arroser" and manual_decision["applied_irrigation_ml"] > 0:
        _, _, plant_profile = get_zone_plant_profile(zone_config)
        pump_result = pump.apply_irrigation(manual_decision["applied_irrigation_ml"], zone_config=zone_config, root_depth_cm=plant_profile["root_depth_cm"])
        manual_decision = finalize_pump_result(manual_decision, pump_result)
    log_safety_event(manual_decision)
    if manual_decision["applied_irrigation_ml"] > 0:
        manual_decision["raison"] = "Arrosage manuel applique depuis le dashboard apres verification des regles de securite."
        manual_decision["conseil"] = "Observer la reponse du sol avant tout nouvel apport manuel."
    else:
        reason_suffix = manual_decision.get("safety_cap_reason") or "regle de securite"
        manual_decision["raison"] = f"Arrosage manuel demande mais bloque par {reason_suffix}."
        manual_decision["conseil"] = "Verifier le capteur, le reservoir et l'historique avant de forcer un nouvel arrosage."
    return weather, snapshot, zone_config, manual_decision


def trigger_manual_watering(amount_ml):
    weather, snapshot, zone_config, decision = build_manual_decision(amount_ml)
    recorded_at = datetime.now().astimezone().isoformat()
    return persist_cycle(recorded_at, snapshot, weather, zone_config, decision, manual=True)


def capture_calibration_sample(sample_type):
    _, zone_state, calibration_state = runtime_snapshot()
    zone_config = zone_dataclass(zone_state)
    calibration = calibration_dataclass(calibration_state)
    snapshot = sensors.read_sensor_snapshot(zone_config, calibration)
    register_sensor_snapshot(snapshot)
    if snapshot.soil_moisture_raw is None:
        return None
    insert_calibration_sample(zone_config.zone_id, snapshot.sensor_id, sample_type, snapshot.soil_moisture_raw, snapshot.measured_at.isoformat())
    log_hardware_event("CAL", f"capture {sample_type}", sensor_id=snapshot.sensor_id, raw_value=snapshot.soil_moisture_raw)
    return snapshot


def calibration_payload():
    app_state, zone_state, calibration_state = runtime_snapshot()
    return {**calibration_state, "hardware": hardware_summary(app_state), "samples": get_calibration_samples(zone_state["zone_id"], calibration_state["sensor_id"])}


def csv_response(filename, fieldnames, rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return Response(buffer.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def start_background_loop():
    global loop_started
    with loop_start_lock:
        if loop_started or app.testing:
            return
        thread = threading.Thread(target=ai_loop, daemon=True)
        thread.start()
        loop_started = True


@app.before_request
def ensure_loop_started():
    if not app.testing:
        start_background_loop()


@app.route("/")
def index():
    app_state, zone_state, calibration_state = runtime_snapshot()
    samples = get_calibration_samples(zone_state["zone_id"], calibration_state["sensor_id"])
    return render_template(
        "index.html",
        plant_types=list_plant_types(),
        soil_types=list_soil_types(),
        plant_stages=list_plant_stages(zone_state["plant_type"]),
        current_plant_type=zone_state["plant_type"],
        current_plant_stage=zone_state["plant_stage"],
        current_soil_type=zone_state["soil_type"],
        current_zone_area_m2=zone_state["zone_area_m2"],
        current_zone_id=zone_state["zone_id"],
        current_dry_raw=calibration_state["dry_raw"],
        current_wet_raw=calibration_state["wet_raw"],
        current_spi_channel=app_state["spi_channel"],
        current_hardware_mode=app_state["hardware_mode"],
        current_read_only_mode=parse_bool(app_state["read_only_mode"]),
        current_dht_enabled=parse_bool(app_state["dht_enabled"]),
        current_dht_gpio_pin=app_state["dht_gpio_pin"],
        current_pump_gpio_pin=app_state["pump_gpio_pin"],
        current_pump_active_low=parse_bool(app_state["pump_active_low"]),
        latest_dry_sample=samples["dry"],
        latest_wet_sample=samples["wet"],
        interval_seconds=AI_LOOP_INTERVAL_SECONDS,
        plant_stage_map={plant: list_plant_stages(plant) for plant in list_plant_types()},
    )


@app.route("/api/history")
def api_history():
    return jsonify(get_recent_history(limit=HISTORY_LIMIT, zone_id=current_settings()["zone_id"]))


@app.route("/api/state")
def api_state():
    return jsonify(get_latest_state(current_settings()["zone_id"]) or {})


@app.route("/api/config")
def api_config():
    app_state, zone_state, calibration_state = runtime_snapshot()
    return jsonify(
        {
            "zone_id": zone_state["zone_id"],
            "plant_type": zone_state["plant_type"],
            "plant_stage": zone_state["plant_stage"],
            "soil_type": zone_state["soil_type"],
            "zone_area_m2": zone_state["zone_area_m2"],
            "city": app_state["city"],
            "simulation": parse_bool(app_state["simulation"]),
            "et0_strategy": zone_state["et0_strategy"],
            "hardware_mode": app_state["hardware_mode"],
            "read_only_mode": parse_bool(app_state["read_only_mode"]),
            "hardware": hardware_summary(app_state),
            "available_plant_types": list_plant_types(),
            "available_soil_types": list_soil_types(),
            "available_plant_stages": list_plant_stages(zone_state["plant_type"]),
            "interval_seconds": AI_LOOP_INTERVAL_SECONDS,
            "calibration_summary": {
                "sensor_id": calibration_state["sensor_id"],
                "dry_raw": calibration_state["dry_raw"],
                "wet_raw": calibration_state["wet_raw"],
                "vwc_min_pct": calibration_state["vwc_min_pct"],
                "vwc_max_pct": calibration_state["vwc_max_pct"],
                "installed_depth_cm": calibration_state["installed_depth_cm"],
                "calibration_version": calibration_state["calibration_version"],
            },
        }
    )


@app.route("/api/config/plant", methods=["POST"])
def api_set_plant_type():
    payload = request.get_json(silent=True) or {}
    requested = (payload.get("plant_type") or "").strip().lower()
    zone_state = current_settings()
    plant_type, plant_stage, _ = get_plant_profile(requested, zone_state["plant_stage"])
    if plant_type != requested:
        return jsonify({"error": "plant_type invalide"}), 400
    updated = update_zone_settings({"plant_type": plant_type, "plant_stage": plant_stage})
    socketio.emit("config", {"plant_type": updated["plant_type"], "plant_stage": updated["plant_stage"]})
    return jsonify({"plant_type": updated["plant_type"], "plant_stage": updated["plant_stage"], "message": "Type de plante mis a jour."})


@app.route("/api/config/stage", methods=["POST"])
def api_set_plant_stage():
    payload = request.get_json(silent=True) or {}
    requested = (payload.get("plant_stage") or "").strip().lower()
    zone_state = current_settings()
    plant_type, plant_stage, _ = get_plant_profile(zone_state["plant_type"], requested)
    if plant_stage != requested or plant_type != zone_state["plant_type"]:
        return jsonify({"error": "plant_stage invalide"}), 400
    updated = update_zone_settings({"plant_stage": plant_stage})
    socketio.emit("config", {"plant_stage": updated["plant_stage"]})
    return jsonify({"plant_stage": updated["plant_stage"], "message": "Stade de la plante mis a jour."})


@app.route("/api/config/soil", methods=["POST"])
def api_set_soil_type():
    payload = request.get_json(silent=True) or {}
    requested = (payload.get("soil_type") or "").strip().lower()
    soil_type, _ = get_soil_profile(requested)
    if soil_type != requested:
        return jsonify({"error": "soil_type invalide"}), 400
    updated = update_zone_settings({"soil_type": soil_type})
    socketio.emit("config", {"soil_type": updated["soil_type"]})
    return jsonify({"soil_type": updated["soil_type"], "message": "Type de sol mis a jour."})


@app.route("/api/config/zone", methods=["POST"])
def api_set_zone_area():
    payload = request.get_json(silent=True) or {}
    try:
        zone_area_m2 = float(payload.get("zone_area_m2"))
    except (TypeError, ValueError):
        return jsonify({"error": "zone_area_m2 invalide"}), 400
    if zone_area_m2 <= 0:
        return jsonify({"error": "zone_area_m2 doit etre positif"}), 400
    updated = update_zone_settings({"zone_area_m2": round(zone_area_m2, 4)})
    socketio.emit("config", {"zone_area_m2": updated["zone_area_m2"]})
    return jsonify({"zone_area_m2": updated["zone_area_m2"], "message": "Surface de zone mise a jour."})


@app.route("/api/config/hardware", methods=["POST"])
def api_set_hardware_config():
    payload = request.get_json(silent=True) or {}
    app_state = current_app_settings()
    hardware_mode = (payload.get("hardware_mode") or app_state["hardware_mode"]).strip().lower()
    if hardware_mode not in {"simulation", "gpio"}:
        return jsonify({"error": "hardware_mode invalide"}), 400
    try:
        spi_channel = int(payload.get("spi_channel", app_state["spi_channel"]))
        dht_gpio_pin = int(payload.get("dht_gpio_pin", app_state["dht_gpio_pin"]))
        pump_gpio_pin = int(payload.get("pump_gpio_pin", app_state["pump_gpio_pin"]))
    except (TypeError, ValueError):
        return jsonify({"error": "configuration hardware invalide"}), 400
    updated = update_app_settings(
        {
            "hardware_mode": hardware_mode,
            "read_only_mode": parse_bool(payload.get("read_only_mode", app_state["read_only_mode"])),
            "spi_channel": spi_channel,
            "dht_enabled": parse_bool(payload.get("dht_enabled", app_state["dht_enabled"])),
            "dht_gpio_pin": dht_gpio_pin,
            "pump_gpio_pin": pump_gpio_pin,
            "pump_active_low": parse_bool(payload.get("pump_active_low", app_state["pump_active_low"])),
        }
    )
    socketio.emit("config", {"hardware": hardware_summary(updated), "hardware_mode": updated["hardware_mode"], "read_only_mode": updated["read_only_mode"]})
    return jsonify({"hardware": hardware_summary(updated), "message": "Configuration hardware mise a jour."})


@app.route("/api/calibration")
def api_get_calibration():
    return jsonify(calibration_payload())


@app.route("/api/calibration", methods=["POST"])
def api_set_calibration():
    payload = request.get_json(silent=True) or {}
    calibration_state = current_calibration()
    try:
        dry_raw = float(payload.get("dry_raw"))
        wet_raw = float(payload.get("wet_raw"))
        vwc_min_pct = float(payload.get("vwc_min_pct", calibration_state["vwc_min_pct"]))
        vwc_max_pct = float(payload.get("vwc_max_pct", calibration_state["vwc_max_pct"]))
        installed_depth_cm = float(payload.get("installed_depth_cm", calibration_state["installed_depth_cm"]))
    except (TypeError, ValueError):
        return jsonify({"error": "calibration invalide"}), 400
    if dry_raw == wet_raw:
        return jsonify({"error": "dry_raw et wet_raw doivent etre differents"}), 400
    warnings = calibration_warnings(dry_raw, wet_raw)
    update_calibration_settings(
        {
            "dry_raw": dry_raw,
            "wet_raw": wet_raw,
            "vwc_min_pct": vwc_min_pct,
            "vwc_max_pct": vwc_max_pct,
            "installed_depth_cm": installed_depth_cm,
            "installed_at": payload.get("installed_at", calibration_state.get("installed_at", "")),
            "calibration_version": payload.get("calibration_version", calibration_state.get("calibration_version", "v1")),
            "notes": payload.get("notes", calibration_state.get("notes", "")),
        }
    )
    for warning in warnings:
        log_calibration_warning(warning, dry_raw, wet_raw, calibration_state["sensor_id"])
    log_hardware_event("CAL", "calibration applied", dry_raw=dry_raw, wet_raw=wet_raw, sensor_id=calibration_state["sensor_id"])
    socketio.emit("config", {"calibration_summary": current_calibration()})
    response = calibration_payload()
    response["warnings"] = warnings
    return jsonify(response)


@app.route("/api/calibration/capture-dry", methods=["POST"])
def api_capture_calibration_dry():
    if capture_calibration_sample("dry") is None:
        return jsonify({"error": "lecture brute indisponible"}), 400
    return jsonify(calibration_payload()), 201


@app.route("/api/calibration/capture-wet", methods=["POST"])
def api_capture_calibration_wet():
    if capture_calibration_sample("wet") is None:
        return jsonify({"error": "lecture brute indisponible"}), 400
    return jsonify(calibration_payload()), 201


@app.route("/api/calibration/apply", methods=["POST"])
def api_apply_calibration():
    payload = request.get_json(silent=True) or {}
    calibration_state = current_calibration()
    samples = get_calibration_samples(current_settings()["zone_id"], calibration_state["sensor_id"])
    dry_raw = payload.get("dry_raw", samples["dry"]["raw_value"] if samples["dry"] else None)
    wet_raw = payload.get("wet_raw", samples["wet"]["raw_value"] if samples["wet"] else None)
    if dry_raw is None or wet_raw is None:
        return jsonify({"error": "samples de calibration manquants"}), 400
    try:
        dry_raw = float(dry_raw)
        wet_raw = float(wet_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "samples de calibration invalides"}), 400
    if dry_raw == wet_raw:
        return jsonify({"error": "dry_raw et wet_raw doivent etre differents"}), 400
    warnings = calibration_warnings(dry_raw, wet_raw)
    update_calibration_settings(
        {
            "dry_raw": dry_raw,
            "wet_raw": wet_raw,
            "installed_at": datetime.now().astimezone().isoformat(),
            "calibration_version": payload.get("calibration_version", calibration_state.get("calibration_version", "v1")),
            "notes": payload.get("notes", calibration_state.get("notes", "")),
        }
    )
    for warning in warnings:
        log_calibration_warning(warning, dry_raw, wet_raw, calibration_state["sensor_id"])
    log_hardware_event("CAL", "calibration applied from wizard", dry_raw=dry_raw, wet_raw=wet_raw, sensor_id=calibration_state["sensor_id"])
    socketio.emit("config", {"calibration_summary": current_calibration()})
    response = calibration_payload()
    response["warnings"] = warnings
    return jsonify(response)


@app.route("/api/export/telemetry.csv")
def api_export_telemetry():
    rows = get_telemetry_export_rows(zone_id=request.args.get("zone_id") or current_settings()["zone_id"], start=request.args.get("start"), end=request.args.get("end"))
    fields = ["id", "zone_id", "sensor_id", "recorded_at", "measured_at", "soil_moisture_raw", "soil_moisture_vwc", "quality_flag", "air_temperature_c", "air_humidity_pct", "water_level_pct", "sensor_status_json", "plant_type", "plant_stage", "soil_type", "zone_area_m2", "temp_ext", "humidity_ext", "wind_kmph", "uv_index", "et0_mm_day", "et0_strategy_used", "etc_mm_day", "available_water_pct", "water_stress", "root_zone_deficit_mm"]
    return csv_response("telemetry.csv", fields, rows)


@app.route("/api/export/decisions.csv")
def api_export_decisions():
    rows = get_decision_export_rows(zone_id=request.args.get("zone_id") or current_settings()["zone_id"], start=request.args.get("start"), end=request.args.get("end"))
    for row in rows:
        row["safety_flags_json"] = "|".join(row["safety_flags_json"])
    fields = ["id", "zone_id", "telemetry_id", "created_at", "action", "recommended_action", "recommended_irrigation_ml", "applied_irrigation_ml", "urgency", "urgency_score", "rule_summary", "safety_cap_reason", "safety_flags_json", "llm_reason", "llm_conseil", "llm_model", "decision_source", "ai_advice_source", "manual", "recorded_at", "plant_type", "plant_stage", "soil_type", "soil_moisture_raw", "soil_moisture_vwc", "quality_flag", "et0_mm_day", "et0_strategy_used", "etc_mm_day", "available_water_pct", "water_stress"]
    return csv_response("decisions.csv", fields, rows)


@app.route("/api/manual-water", methods=["POST"])
def api_manual_water():
    payload = request.get_json(silent=True) or {}
    try:
        amount_ml = float(payload.get("quantite_ml", 30))
    except (TypeError, ValueError):
        amount_ml = 30
    if amount_ml <= 0:
        return jsonify({"error": "quantite_ml invalide"}), 400
    if is_gpio_read_only():
        update_runtime_diagnostics(pump_status="read_only_mode")
        log_hardware_event("PUMP", "blocked by read_only_mode", requested_ml=amount_ml, zone_id=current_settings()["zone_id"])
        return jsonify({"error": "read_only_mode", "message": "Le mode GPIO reel est actuellement en lecture seule."}), 409
    return jsonify(trigger_manual_watering(amount_ml)), 201


@app.route("/health")
def health():
    app_state, zone_state, _ = runtime_snapshot()
    last_state = get_latest_state(zone_state["zone_id"]) or {}
    diagnostics = current_runtime_diagnostics()
    try:
        count_decisions(zone_state["zone_id"])
        db_status = "ok"
    except Exception as exc:
        db_status = f"error:{exc}"
    return jsonify(
        {
            "status": "ok",
            "history_size": count_decisions(zone_state["zone_id"]),
            "zone_id": zone_state["zone_id"],
            "hardware_mode": app_state["hardware_mode"],
            "read_only_mode": parse_bool(app_state["read_only_mode"]),
            "last_sensor_read_at": diagnostics.get("last_sensor_read_at") or last_state.get("measured_at"),
            "soil_quality_flag": diagnostics.get("soil_quality_flag") or last_state.get("quality_flag"),
            "driver_status": diagnostics.get("driver_status") or last_state.get("sensor_status") or {},
            "pump_status": diagnostics.get("pump_status", "not_tested"),
            "last_hardware_error": diagnostics.get("last_hardware_error", ""),
            "db_status": db_status,
        }
    )


def run():
    refresh_runtime()
    start_background_loop()
    socketio.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "5000")), debug=False)


if __name__ == "__main__":
    run()
