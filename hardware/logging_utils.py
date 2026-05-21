import os
import threading
from datetime import datetime
from pathlib import Path


_LOG_LOCK = threading.Lock()
_LAST_SIGNATURES = {}


def _clean_fields(fields):
    return {key: value for key, value in fields.items() if value not in (None, "")}


def _log_path() -> Path:
    configured = os.getenv("AIGARDEN_LOG_FILE")
    if configured:
        return Path(configured)
    return Path.cwd() / "logs" / "aigarden.log"


def format_hardware_log(tag: str, message: str, **fields) -> str:
    clean_tag = str(tag).upper().strip("[]") or "LOG"
    timestamp = datetime.now().astimezone().isoformat()
    cleaned = _clean_fields(fields)
    suffix = ""
    if cleaned:
        suffix = " | " + " | ".join(f"{key}={value}" for key, value in cleaned.items())
    return f"{timestamp} | [{clean_tag}] {message}{suffix}\n"


def log_hardware_event(tag: str, message: str, dedupe_key: str | None = None, **fields) -> bool:
    cleaned = _clean_fields(fields)
    signature = (str(tag).upper().strip("[]"), message, tuple(cleaned.items()))
    with _LOG_LOCK:
        if dedupe_key and _LAST_SIGNATURES.get(dedupe_key) == signature:
            return False
        if dedupe_key:
            _LAST_SIGNATURES[dedupe_key] = signature
        log_path = _log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(format_hardware_log(tag, message, **cleaned))
    return True


def reset_hardware_log_state():
    with _LOG_LOCK:
        _LAST_SIGNATURES.clear()
