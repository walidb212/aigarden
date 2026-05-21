import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DEFAULT_ZONE_ID = "zone_001"
DEFAULT_SENSOR_ID = "soil_main"

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "storage" / "aigarden.db"

ZONE_DEFAULTS = {
    "zone_id": DEFAULT_ZONE_ID,
    "name": "Zone 001",
    "plant_type": "tomates",
    "plant_stage": "mid",
    "soil_type": "loam",
    "zone_area_m2": 0.05,
    "root_depth_override_cm": None,
    "et0_strategy": "simple",
    "enabled": True,
}

CALIBRATION_DEFAULTS = {
    "sensor_id": DEFAULT_SENSOR_ID,
    "zone_id": DEFAULT_ZONE_ID,
    "dry_raw": 900.0,
    "wet_raw": 300.0,
    "vwc_min_pct": 0.0,
    "vwc_max_pct": 45.0,
    "installed_depth_cm": 10.0,
    "installed_at": "",
    "calibration_version": "v1",
    "notes": "",
}


def get_db_path():
    configured = os.getenv("DB_PATH")
    if configured:
        return Path(configured)
    return DEFAULT_DB_PATH


def ensure_parent_dir(path):
    path.parent.mkdir(parents=True, exist_ok=True)


def get_connection():
    db_path = get_db_path()
    ensure_parent_dir(db_path)
    connection = sqlite3.connect(db_path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def open_connection():
    connection = get_connection()
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def serialize_value(value):
    return json.dumps(value, ensure_ascii=True)


def deserialize_value(value):
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return value


def table_exists(conn, table_name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name = ?",
        (table_name,),
    ).fetchone()
    return bool(row)


def table_columns(conn, table_name):
    if not table_exists(conn, table_name):
        return set()
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def ensure_column(conn, table_name, column_name, definition):
    if column_name in table_columns(conn, table_name):
        return
    conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}")


def ensure_tables(conn):
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS zones (
            zone_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            plant_type TEXT NOT NULL,
            plant_stage TEXT NOT NULL,
            soil_type TEXT NOT NULL,
            zone_area_m2 REAL NOT NULL,
            root_depth_override_cm REAL,
            et0_strategy TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sensor_calibrations (
            sensor_id TEXT NOT NULL,
            zone_id TEXT NOT NULL,
            dry_raw REAL NOT NULL,
            wet_raw REAL NOT NULL,
            vwc_min_pct REAL NOT NULL,
            vwc_max_pct REAL NOT NULL,
            installed_depth_cm REAL,
            installed_at TEXT,
            calibration_version TEXT,
            notes TEXT,
            PRIMARY KEY (sensor_id, zone_id),
            FOREIGN KEY(zone_id) REFERENCES zones(zone_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS calibration_samples (
            id INTEGER PRIMARY KEY,
            zone_id TEXT NOT NULL,
            sensor_id TEXT NOT NULL,
            sample_type TEXT NOT NULL,
            raw_value REAL NOT NULL,
            measured_at TEXT NOT NULL,
            notes TEXT,
            FOREIGN KEY(zone_id) REFERENCES zones(zone_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY,
            zone_id TEXT NOT NULL DEFAULT 'zone_001',
            sensor_id TEXT NOT NULL DEFAULT 'soil_main',
            recorded_at TEXT,
            measured_at TEXT,
            soil_moisture_raw REAL,
            soil_moisture_vwc REAL,
            quality_flag TEXT,
            air_temperature_c REAL,
            air_humidity_pct REAL,
            water_level_pct REAL,
            sensor_status_json TEXT,
            plant_type TEXT,
            plant_stage TEXT,
            soil_type TEXT,
            zone_area_m2 REAL,
            weather_json TEXT,
            temp_ext REAL,
            humidity_ext REAL,
            wind_kmph REAL,
            uv_index REAL,
            et0_mm_day REAL,
            et0_strategy_used TEXT,
            etc_mm_day REAL,
            available_water_pct REAL,
            water_stress TEXT,
            root_zone_deficit_mm REAL,
            FOREIGN KEY(zone_id) REFERENCES zones(zone_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS decisions (
            id INTEGER PRIMARY KEY,
            zone_id TEXT NOT NULL DEFAULT 'zone_001',
            telemetry_id INTEGER,
            action TEXT,
            recommended_action TEXT,
            recommended_irrigation_ml REAL,
            applied_irrigation_ml REAL,
            urgency TEXT,
            urgency_score INTEGER,
            rule_summary TEXT,
            safety_cap_reason TEXT,
            safety_flags_json TEXT,
            llm_reason TEXT,
            llm_conseil TEXT,
            llm_model TEXT,
            llm_prompt TEXT,
            llm_raw_response TEXT,
            decision_source TEXT,
            ai_advice_source TEXT,
            manual INTEGER DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY(telemetry_id) REFERENCES telemetry(id),
            FOREIGN KEY(zone_id) REFERENCES zones(zone_id)
        )
        """
    )

    # Legacy-compatible ALTERs for databases created with the previous schema.
    telemetry_columns = {
        "zone_id": "TEXT NOT NULL DEFAULT 'zone_001'",
        "sensor_id": "TEXT NOT NULL DEFAULT 'soil_main'",
        "measured_at": "TEXT",
        "soil_moisture_raw": "REAL",
        "quality_flag": "TEXT",
        "air_humidity_pct": "REAL",
        "water_level_pct": "REAL",
        "sensor_status_json": "TEXT",
        "plant_stage": "TEXT",
        "et0_strategy_used": "TEXT",
        "temp_ext": "REAL",
        "humidity_ext": "REAL",
        "wind_kmph": "REAL",
        "uv_index": "REAL",
    }
    for column_name, definition in telemetry_columns.items():
        ensure_column(conn, "telemetry", column_name, definition)

    decision_columns = {
        "zone_id": "TEXT NOT NULL DEFAULT 'zone_001'",
        "recommended_action": "TEXT",
        "safety_cap_reason": "TEXT",
        "safety_flags_json": "TEXT",
        "decision_source": "TEXT",
        "ai_advice_source": "TEXT",
    }
    for column_name, definition in decision_columns.items():
        ensure_column(conn, "decisions", column_name, definition)


def ensure_zone(conn, defaults=None):
    defaults = {**ZONE_DEFAULTS, **(defaults or {})}
    row = conn.execute(
        "SELECT zone_id FROM zones WHERE zone_id = ?",
        (defaults["zone_id"],),
    ).fetchone()
    if row:
        return
    conn.execute(
        """
        INSERT INTO zones (
            zone_id,
            name,
            plant_type,
            plant_stage,
            soil_type,
            zone_area_m2,
            root_depth_override_cm,
            et0_strategy,
            enabled
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            defaults["zone_id"],
            defaults["name"],
            defaults["plant_type"],
            defaults["plant_stage"],
            defaults["soil_type"],
            defaults["zone_area_m2"],
            defaults["root_depth_override_cm"],
            defaults["et0_strategy"],
            1 if defaults["enabled"] else 0,
        ),
    )


def ensure_calibration(conn, defaults=None):
    defaults = {**CALIBRATION_DEFAULTS, **(defaults or {})}
    row = conn.execute(
        """
        SELECT sensor_id
        FROM sensor_calibrations
        WHERE zone_id = ? AND sensor_id = ?
        """,
        (defaults["zone_id"], defaults["sensor_id"]),
    ).fetchone()
    if row:
        return
    conn.execute(
        """
        INSERT INTO sensor_calibrations (
            sensor_id,
            zone_id,
            dry_raw,
            wet_raw,
            vwc_min_pct,
            vwc_max_pct,
            installed_depth_cm,
            installed_at,
            calibration_version,
            notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            defaults["sensor_id"],
            defaults["zone_id"],
            defaults["dry_raw"],
            defaults["wet_raw"],
            defaults["vwc_min_pct"],
            defaults["vwc_max_pct"],
            defaults["installed_depth_cm"],
            defaults["installed_at"],
            defaults["calibration_version"],
            defaults["notes"],
        ),
    )


def migrate_legacy_data(conn):
    settings_rows = conn.execute("SELECT key, value FROM settings").fetchall()
    settings = {row["key"]: deserialize_value(row["value"]) for row in settings_rows}
    zone_defaults = {
        "zone_id": DEFAULT_ZONE_ID,
        "name": settings.get("zone_name", "Zone 001"),
        "plant_type": settings.get("plant_type", ZONE_DEFAULTS["plant_type"]),
        "plant_stage": settings.get("plant_stage", ZONE_DEFAULTS["plant_stage"]),
        "soil_type": settings.get("soil_type", ZONE_DEFAULTS["soil_type"]),
        "zone_area_m2": settings.get("zone_area_m2", ZONE_DEFAULTS["zone_area_m2"]),
        "root_depth_override_cm": settings.get("root_depth_override_cm"),
        "et0_strategy": settings.get("et0_strategy", ZONE_DEFAULTS["et0_strategy"]),
        "enabled": settings.get("zone_enabled", True),
    }
    ensure_zone(conn, zone_defaults)
    ensure_calibration(conn, {"zone_id": DEFAULT_ZONE_ID, "sensor_id": DEFAULT_SENSOR_ID})

    if "active_zone_id" not in settings:
        conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            ("active_zone_id", serialize_value(DEFAULT_ZONE_ID)),
        )

    if table_exists(conn, "telemetry"):
        conn.execute(
            """
            UPDATE telemetry
            SET zone_id = COALESCE(zone_id, ?),
                sensor_id = COALESCE(sensor_id, ?),
                plant_stage = COALESCE(plant_stage, ?),
                quality_flag = COALESCE(quality_flag, 'ok'),
                sensor_status_json = COALESCE(sensor_status_json, '{}'),
                et0_strategy_used = COALESCE(et0_strategy_used, ?),
                measured_at = COALESCE(measured_at, recorded_at)
            """,
            (DEFAULT_ZONE_ID, DEFAULT_SENSOR_ID, zone_defaults["plant_stage"], zone_defaults["et0_strategy"]),
        )

    if table_exists(conn, "decisions"):
        conn.execute(
            """
            UPDATE decisions
            SET zone_id = COALESCE(zone_id, ?),
                recommended_action = COALESCE(recommended_action, action),
                safety_flags_json = COALESCE(safety_flags_json, '[]'),
                decision_source = COALESCE(decision_source, CASE WHEN manual = 1 THEN 'manual' ELSE 'rules' END),
                ai_advice_source = COALESCE(
                    ai_advice_source,
                    CASE WHEN llm_model IS NOT NULL AND llm_model != '' AND llm_model != 'local' THEN 'ai' ELSE 'local' END
                )
            """,
            (DEFAULT_ZONE_ID,),
        )


def init_db(default_zone=None, default_calibration=None):
    with open_connection() as conn:
        ensure_tables(conn)
        migrate_legacy_data(conn)
        ensure_zone(conn, default_zone)
        ensure_calibration(conn, default_calibration)


def load_settings(defaults):
    init_db()
    resolved = dict(defaults)
    with open_connection() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        stored = {row["key"]: deserialize_value(row["value"]) for row in rows}
        resolved.update(stored)

        missing = {key: value for key, value in defaults.items() if key not in stored}
        for key, value in missing.items():
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                (key, serialize_value(value)),
            )
    return resolved


def save_settings(settings):
    init_db()
    with open_connection() as conn:
        for key, value in settings.items():
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
                (key, serialize_value(value)),
            )


def load_zone(zone_id=DEFAULT_ZONE_ID, defaults=None):
    init_db(default_zone={**(defaults or {}), "zone_id": zone_id})
    resolved = {**ZONE_DEFAULTS, **(defaults or {}), "zone_id": zone_id}
    with open_connection() as conn:
        row = conn.execute(
            "SELECT * FROM zones WHERE zone_id = ?",
            (zone_id,),
        ).fetchone()
        if not row:
            ensure_zone(conn, resolved)
            row = conn.execute(
                "SELECT * FROM zones WHERE zone_id = ?",
                (zone_id,),
            ).fetchone()

    if not row:
        return resolved

    return {
        "zone_id": row["zone_id"],
        "name": row["name"],
        "plant_type": row["plant_type"],
        "plant_stage": row["plant_stage"],
        "soil_type": row["soil_type"],
        "zone_area_m2": row["zone_area_m2"],
        "root_depth_override_cm": row["root_depth_override_cm"],
        "et0_strategy": row["et0_strategy"],
        "enabled": bool(row["enabled"]),
    }


def save_zone(zone_config):
    payload = {**ZONE_DEFAULTS, **zone_config}
    init_db(default_zone=payload)
    with open_connection() as conn:
        conn.execute(
            """
            INSERT INTO zones (
                zone_id,
                name,
                plant_type,
                plant_stage,
                soil_type,
                zone_area_m2,
                root_depth_override_cm,
                et0_strategy,
                enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(zone_id) DO UPDATE SET
                name = excluded.name,
                plant_type = excluded.plant_type,
                plant_stage = excluded.plant_stage,
                soil_type = excluded.soil_type,
                zone_area_m2 = excluded.zone_area_m2,
                root_depth_override_cm = excluded.root_depth_override_cm,
                et0_strategy = excluded.et0_strategy,
                enabled = excluded.enabled
            """,
            (
                payload["zone_id"],
                payload["name"],
                payload["plant_type"],
                payload["plant_stage"],
                payload["soil_type"],
                payload["zone_area_m2"],
                payload["root_depth_override_cm"],
                payload["et0_strategy"],
                1 if payload["enabled"] else 0,
            ),
        )
    return load_zone(payload["zone_id"], payload)


def load_calibration(zone_id=DEFAULT_ZONE_ID, sensor_id=DEFAULT_SENSOR_ID, defaults=None):
    payload = {**CALIBRATION_DEFAULTS, **(defaults or {}), "zone_id": zone_id, "sensor_id": sensor_id}
    init_db(default_calibration=payload)
    with open_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM sensor_calibrations
            WHERE zone_id = ? AND sensor_id = ?
            """,
            (zone_id, sensor_id),
        ).fetchone()

    if not row:
        return payload

    return {
        "sensor_id": row["sensor_id"],
        "zone_id": row["zone_id"],
        "dry_raw": row["dry_raw"],
        "wet_raw": row["wet_raw"],
        "vwc_min_pct": row["vwc_min_pct"],
        "vwc_max_pct": row["vwc_max_pct"],
        "installed_depth_cm": row["installed_depth_cm"],
        "installed_at": row["installed_at"],
        "calibration_version": row["calibration_version"],
        "notes": row["notes"] or "",
    }


def save_calibration(calibration):
    payload = {**CALIBRATION_DEFAULTS, **calibration}
    init_db(default_calibration=payload)
    with open_connection() as conn:
        conn.execute(
            """
            INSERT INTO sensor_calibrations (
                sensor_id,
                zone_id,
                dry_raw,
                wet_raw,
                vwc_min_pct,
                vwc_max_pct,
                installed_depth_cm,
                installed_at,
                calibration_version,
                notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sensor_id, zone_id) DO UPDATE SET
                dry_raw = excluded.dry_raw,
                wet_raw = excluded.wet_raw,
                vwc_min_pct = excluded.vwc_min_pct,
                vwc_max_pct = excluded.vwc_max_pct,
                installed_depth_cm = excluded.installed_depth_cm,
                installed_at = excluded.installed_at,
                calibration_version = excluded.calibration_version,
                notes = excluded.notes
            """,
            (
                payload["sensor_id"],
                payload["zone_id"],
                payload["dry_raw"],
                payload["wet_raw"],
                payload["vwc_min_pct"],
                payload["vwc_max_pct"],
                payload["installed_depth_cm"],
                payload["installed_at"],
                payload["calibration_version"],
                payload["notes"],
            ),
    )
    return load_calibration(payload["zone_id"], payload["sensor_id"], payload)


def insert_calibration_sample(zone_id, sensor_id, sample_type, raw_value, measured_at, notes=""):
    init_db()
    with open_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO calibration_samples (
                zone_id,
                sensor_id,
                sample_type,
                raw_value,
                measured_at,
                notes
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                zone_id,
                sensor_id,
                sample_type,
                raw_value,
                measured_at,
                notes,
            ),
        )
        return cursor.lastrowid


def get_latest_calibration_sample(zone_id=DEFAULT_ZONE_ID, sensor_id=DEFAULT_SENSOR_ID, sample_type=None):
    init_db()
    query = """
        SELECT *
        FROM calibration_samples
        WHERE zone_id = ? AND sensor_id = ?
    """
    params = [zone_id, sensor_id]
    if sample_type:
        query += " AND sample_type = ?"
        params.append(sample_type)
    query += " ORDER BY id DESC LIMIT 1"
    with open_connection() as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    if not row:
        return None
    return {
        "sample_id": row["id"],
        "zone_id": row["zone_id"],
        "sensor_id": row["sensor_id"],
        "sample_type": row["sample_type"],
        "raw_value": row["raw_value"],
        "measured_at": row["measured_at"],
        "notes": row["notes"] or "",
    }


def insert_telemetry(entry):
    init_db()
    payload = {
        "zone_id": DEFAULT_ZONE_ID,
        "sensor_id": DEFAULT_SENSOR_ID,
        "recorded_at": entry.get("recorded_at"),
        "measured_at": entry.get("measured_at") or entry.get("recorded_at"),
        "soil_moisture_raw": entry.get("soil_moisture_raw"),
        "soil_moisture_vwc": entry.get("soil_moisture_vwc"),
        "quality_flag": entry.get("quality_flag", "ok"),
        "air_temperature_c": entry.get("air_temperature_c"),
        "air_humidity_pct": entry.get("air_humidity_pct"),
        "water_level_pct": entry.get("water_level_pct"),
        "sensor_status": entry.get("sensor_status", {}),
        "plant_type": entry.get("plant_type"),
        "plant_stage": entry.get("plant_stage", "mid"),
        "soil_type": entry.get("soil_type"),
        "zone_area_m2": entry.get("zone_area_m2"),
        "weather": entry.get("weather", {}),
        "temp_ext": entry.get("temp_ext"),
        "humidity_ext": entry.get("humidity_ext"),
        "wind_kmph": entry.get("wind_kmph"),
        "uv_index": entry.get("uv_index"),
        "et0_mm_day": entry.get("et0_mm_day"),
        "et0_strategy_used": entry.get("et0_strategy_used", "simple"),
        "etc_mm_day": entry.get("etc_mm_day"),
        "available_water_pct": entry.get("available_water_pct"),
        "water_stress": entry.get("water_stress"),
        "root_zone_deficit_mm": entry.get("root_zone_deficit_mm"),
    }
    with open_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO telemetry (
                zone_id,
                sensor_id,
                recorded_at,
                measured_at,
                soil_moisture_raw,
                soil_moisture_vwc,
                quality_flag,
                air_temperature_c,
                air_humidity_pct,
                water_level_pct,
                sensor_status_json,
                plant_type,
                plant_stage,
                soil_type,
                zone_area_m2,
                weather_json,
                temp_ext,
                humidity_ext,
                wind_kmph,
                uv_index,
                et0_mm_day,
                et0_strategy_used,
                etc_mm_day,
                available_water_pct,
                water_stress,
                root_zone_deficit_mm
              ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
              """,
            (
                payload["zone_id"],
                payload["sensor_id"],
                payload["recorded_at"],
                payload["measured_at"],
                payload["soil_moisture_raw"],
                payload["soil_moisture_vwc"],
                payload["quality_flag"],
                payload["air_temperature_c"],
                payload["air_humidity_pct"],
                payload["water_level_pct"],
                json.dumps(payload["sensor_status"], ensure_ascii=True),
                payload["plant_type"],
                payload["plant_stage"],
                payload["soil_type"],
                payload["zone_area_m2"],
                json.dumps(payload["weather"], ensure_ascii=True),
                payload["temp_ext"],
                payload["humidity_ext"],
                payload["wind_kmph"],
                payload["uv_index"],
                payload["et0_mm_day"],
                payload["et0_strategy_used"],
                payload["etc_mm_day"],
                payload["available_water_pct"],
                payload["water_stress"],
                payload["root_zone_deficit_mm"],
            ),
        )
        return cursor.lastrowid


def insert_decision(entry):
    init_db()
    payload = {
        "zone_id": entry.get("zone_id", DEFAULT_ZONE_ID),
        "telemetry_id": entry.get("telemetry_id"),
        "action": entry.get("action", "rien"),
        "recommended_action": entry.get("recommended_action") or entry.get("action", "rien"),
        "recommended_irrigation_ml": entry.get("recommended_irrigation_ml", 0.0),
        "applied_irrigation_ml": entry.get("applied_irrigation_ml", 0.0),
        "urgency": entry.get("urgency", "basse"),
        "urgency_score": entry.get("urgency_score", 0),
        "rule_summary": entry.get("rule_summary", ""),
        "safety_cap_reason": entry.get("safety_cap_reason"),
        "safety_flags": entry.get("safety_flags", []),
        "raison": entry.get("raison", ""),
        "conseil": entry.get("conseil", ""),
        "llm_model": entry.get("llm_model", ""),
        "llm_prompt": entry.get("llm_prompt", ""),
        "raw_llm_response": entry.get("raw_llm_response", ""),
        "decision_source": entry.get("decision_source", "rules"),
        "ai_advice_source": entry.get("ai_advice_source", "local"),
        "manual": bool(entry.get("manual")),
        "recorded_at": entry.get("recorded_at") or datetime.now().astimezone().isoformat(),
    }
    with open_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO decisions (
                zone_id,
                telemetry_id,
                action,
                recommended_action,
                recommended_irrigation_ml,
                applied_irrigation_ml,
                urgency,
                urgency_score,
                rule_summary,
                safety_cap_reason,
                safety_flags_json,
                llm_reason,
                llm_conseil,
                llm_model,
                llm_prompt,
                llm_raw_response,
                decision_source,
                ai_advice_source,
                manual,
                created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["zone_id"],
                payload["telemetry_id"],
                payload["action"],
                payload["recommended_action"],
                payload["recommended_irrigation_ml"],
                payload["applied_irrigation_ml"],
                payload["urgency"],
                payload["urgency_score"],
                payload["rule_summary"],
                payload["safety_cap_reason"],
                json.dumps(payload["safety_flags"], ensure_ascii=True),
                payload["raison"],
                payload["conseil"],
                payload["llm_model"],
                payload["llm_prompt"],
                payload["raw_llm_response"],
                payload["decision_source"],
                payload["ai_advice_source"],
                1 if payload["manual"] else 0,
                payload["recorded_at"],
            ),
        )
        return cursor.lastrowid


def load_recent_raw_values(zone_id=DEFAULT_ZONE_ID, sensor_id=DEFAULT_SENSOR_ID, limit=8):
    init_db()
    with open_connection() as conn:
        rows = conn.execute(
            """
            SELECT soil_moisture_raw
            FROM telemetry
            WHERE zone_id = ? AND sensor_id = ? AND soil_moisture_raw IS NOT NULL
            ORDER BY id DESC
            LIMIT ?
            """,
            (zone_id, sensor_id, limit),
        ).fetchall()
    return [row["soil_moisture_raw"] for row in reversed(rows)]


def hydrate_history_row(row):
    try:
        weather = json.loads(row["weather_json"] or "{}")
    except json.JSONDecodeError:
        weather = {}

    try:
        sensor_status = json.loads(row["sensor_status_json"] or "{}")
    except json.JSONDecodeError:
        sensor_status = {}

    try:
        safety_flags = json.loads(row["safety_flags_json"] or "[]")
    except json.JSONDecodeError:
        safety_flags = []

    recorded_at = row["recorded_at"]
    timestamp = recorded_at
    if recorded_at:
        try:
            timestamp = datetime.fromisoformat(recorded_at).strftime("%H:%M:%S")
        except ValueError:
            timestamp = recorded_at

    prochain_check = 60
    if row["action"] == "arroser":
        prochain_check = 15 if row["urgency"] == "haute" else 30
    elif row["water_stress"] == "medium":
        prochain_check = 30

    return {
        "decision_id": row["decision_id"],
        "telemetry_id": row["telemetry_id"],
        "zone_id": row["zone_id"],
        "sensor_id": row["sensor_id"],
        "timestamp": timestamp,
        "recorded_at": recorded_at,
        "measured_at": row["measured_at"],
        "soil_moisture_raw": row["soil_moisture_raw"],
        "soil_moisture_vwc": row["soil_moisture_vwc"],
        "quality_flag": row["quality_flag"] or "ok",
        "air_temperature_c": row["air_temperature_c"],
        "air_temp_c": row["air_temperature_c"],
        "air_humidity_pct": row["air_humidity_pct"],
        "water_level_pct": row["water_level_pct"],
        "sensor_status": sensor_status,
        "plant_type": row["plant_type"],
        "plant_stage": row["plant_stage"] or "mid",
        "soil_type": row["soil_type"],
        "zone_area_m2": row["zone_area_m2"],
        "weather": weather,
        "temp_ext": row["temp_ext"],
        "humidity_ext": row["humidity_ext"],
        "wind_kmph": row["wind_kmph"],
        "uv_index": row["uv_index"],
        "et0_mm_day": row["et0_mm_day"],
        "et0_strategy_used": row["et0_strategy_used"] or "simple",
        "etc_mm_day": row["etc_mm_day"],
        "available_water_pct": row["available_water_pct"],
        "water_stress": row["water_stress"],
        "root_zone_deficit_mm": row["root_zone_deficit_mm"],
        "action": row["action"],
        "recommended_action": row["recommended_action"] or row["action"],
        "recommended_irrigation_ml": row["recommended_irrigation_ml"],
        "applied_irrigation_ml": row["applied_irrigation_ml"],
        "quantite_ml": row["applied_irrigation_ml"],
        "urgency": row["urgency"],
        "urgence": row["urgency"],
        "urgency_score": row["urgency_score"],
        "prochain_check": prochain_check,
        "rule_summary": row["rule_summary"],
        "safety_cap_reason": row["safety_cap_reason"],
        "safety_flags": safety_flags,
        "raison": row["llm_reason"],
        "conseil": row["llm_conseil"],
        "llm_model": row["llm_model"],
        "model": row["llm_model"],
        "llm_prompt": row["llm_prompt"],
        "raw_llm_response": row["llm_raw_response"],
        "ai_advice_source": row["ai_advice_source"] or "local",
        "decision_source": row["decision_source"] or ("manual" if row["manual"] else "rules"),
        "manual": bool(row["manual"]),
    }


def get_recent_history(limit=50, zone_id=DEFAULT_ZONE_ID):
    init_db()
    with open_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                decisions.id AS decision_id,
                telemetry.id AS telemetry_id,
                telemetry.zone_id AS zone_id,
                telemetry.sensor_id AS sensor_id,
                telemetry.recorded_at AS recorded_at,
                telemetry.measured_at AS measured_at,
                telemetry.soil_moisture_raw,
                telemetry.soil_moisture_vwc,
                telemetry.quality_flag,
                telemetry.air_temperature_c,
                telemetry.air_humidity_pct,
                telemetry.water_level_pct,
                telemetry.sensor_status_json,
                telemetry.plant_type,
                telemetry.plant_stage,
                telemetry.soil_type,
                telemetry.zone_area_m2,
                telemetry.weather_json,
                telemetry.temp_ext,
                telemetry.humidity_ext,
                telemetry.wind_kmph,
                telemetry.uv_index,
                telemetry.et0_mm_day,
                telemetry.et0_strategy_used,
                telemetry.etc_mm_day,
                telemetry.available_water_pct,
                telemetry.water_stress,
                telemetry.root_zone_deficit_mm,
                decisions.action,
                decisions.recommended_action,
                decisions.recommended_irrigation_ml,
                decisions.applied_irrigation_ml,
                decisions.urgency,
                decisions.urgency_score,
                decisions.rule_summary,
                decisions.safety_cap_reason,
                decisions.safety_flags_json,
                decisions.llm_reason,
                decisions.llm_conseil,
                decisions.llm_model,
                decisions.llm_prompt,
                decisions.llm_raw_response,
                decisions.ai_advice_source,
                decisions.decision_source,
                decisions.manual
            FROM decisions
            JOIN telemetry ON telemetry.id = decisions.telemetry_id
            WHERE decisions.zone_id = ?
            ORDER BY decisions.id DESC
            LIMIT ?
            """,
            (zone_id, limit),
        ).fetchall()
    return [hydrate_history_row(row) for row in reversed(rows)]


def get_latest_state(zone_id=DEFAULT_ZONE_ID):
    history = get_recent_history(limit=1, zone_id=zone_id)
    return history[-1] if history else None


def count_decisions(zone_id=None):
    init_db()
    with open_connection() as conn:
        if zone_id:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM decisions WHERE zone_id = ?",
                (zone_id,),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) AS count FROM decisions").fetchone()
    return row["count"] if row else 0


def build_time_filters(column_name, start=None, end=None):
    clauses = []
    params = []
    if start:
        clauses.append(f"{column_name} >= ?")
        params.append(start)
    if end:
        clauses.append(f"{column_name} <= ?")
        params.append(end)
    return clauses, params


def get_telemetry_export_rows(zone_id=DEFAULT_ZONE_ID, start=None, end=None):
    init_db()
    clauses = ["zone_id = ?"]
    params = [zone_id]
    time_clauses, time_params = build_time_filters("recorded_at", start=start, end=end)
    clauses.extend(time_clauses)
    params.extend(time_params)
    query = f"""
        SELECT
            id,
            zone_id,
            sensor_id,
            recorded_at,
            measured_at,
            soil_moisture_raw,
            soil_moisture_vwc,
            quality_flag,
            air_temperature_c,
            air_humidity_pct,
            water_level_pct,
            sensor_status_json,
            plant_type,
            plant_stage,
            soil_type,
            zone_area_m2,
            temp_ext,
            humidity_ext,
            wind_kmph,
            uv_index,
            et0_mm_day,
            et0_strategy_used,
            etc_mm_day,
            available_water_pct,
            water_stress,
            root_zone_deficit_mm
        FROM telemetry
        WHERE {" AND ".join(clauses)}
        ORDER BY id ASC
    """
    with open_connection() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [dict(row) for row in rows]


def get_decision_export_rows(zone_id=DEFAULT_ZONE_ID, start=None, end=None):
    init_db()
    clauses = ["decisions.zone_id = ?"]
    params = [zone_id]
    time_clauses, time_params = build_time_filters("decisions.created_at", start=start, end=end)
    clauses.extend(time_clauses)
    params.extend(time_params)
    query = f"""
        SELECT
            decisions.id,
            decisions.zone_id,
            decisions.telemetry_id,
            decisions.created_at,
            decisions.action,
            decisions.recommended_action,
            decisions.recommended_irrigation_ml,
            decisions.applied_irrigation_ml,
            decisions.urgency,
            decisions.urgency_score,
            decisions.rule_summary,
            decisions.safety_cap_reason,
            decisions.safety_flags_json,
            decisions.llm_reason,
            decisions.llm_conseil,
            decisions.llm_model,
            decisions.decision_source,
            decisions.ai_advice_source,
            decisions.manual,
            telemetry.recorded_at,
            telemetry.plant_type,
            telemetry.plant_stage,
            telemetry.soil_type,
            telemetry.soil_moisture_raw,
            telemetry.soil_moisture_vwc,
            telemetry.quality_flag,
            telemetry.et0_mm_day,
            telemetry.et0_strategy_used,
            telemetry.etc_mm_day,
            telemetry.available_water_pct,
            telemetry.water_stress
        FROM decisions
        JOIN telemetry ON telemetry.id = decisions.telemetry_id
        WHERE {" AND ".join(clauses)}
        ORDER BY decisions.id ASC
    """
    with open_connection() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["safety_flags_json"] = json.loads(item["safety_flags_json"] or "[]")
        except json.JSONDecodeError:
            item["safety_flags_json"] = []
        result.append(item)
    return result
