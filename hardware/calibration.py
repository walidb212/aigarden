from core.water_balance_model import clamp
from domain.models import SensorCalibration


def raw_to_vwc(raw_value: float, calibration: SensorCalibration) -> float:
    raw_span = calibration.wet_raw - calibration.dry_raw
    if raw_span == 0:
        return round(calibration.vwc_min_pct, 2)

    ratio = (raw_value - calibration.dry_raw) / raw_span
    vwc_value = calibration.vwc_min_pct + ratio * (calibration.vwc_max_pct - calibration.vwc_min_pct)
    return round(clamp(vwc_value, calibration.vwc_min_pct, calibration.vwc_max_pct), 2)


def vwc_to_raw(vwc_value: float, calibration: SensorCalibration) -> float:
    vwc_span = calibration.vwc_max_pct - calibration.vwc_min_pct
    if vwc_span == 0:
        return round(calibration.dry_raw, 2)

    ratio = (vwc_value - calibration.vwc_min_pct) / vwc_span
    raw_value = calibration.dry_raw + ratio * (calibration.wet_raw - calibration.dry_raw)
    low = min(calibration.dry_raw, calibration.wet_raw)
    high = max(calibration.dry_raw, calibration.wet_raw)
    return round(clamp(raw_value, low, high), 2)


def calibration_range(calibration: SensorCalibration, margin_ratio: float = 0.1) -> tuple[float, float]:
    low = min(calibration.dry_raw, calibration.wet_raw)
    high = max(calibration.dry_raw, calibration.wet_raw)
    margin = abs(high - low) * margin_ratio
    return low - margin, high + margin
