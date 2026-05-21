import os

from domain.models import SensorCalibration, SensorSnapshot, ZoneConfig, utc_now
from hardware.calibration import raw_to_vwc
from hardware.logging_utils import log_hardware_event


def parse_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"0", "false", "no"}


class GpioSensorReader:
    def __init__(self, zone_config: ZoneConfig, calibration: SensorCalibration):
        self.zone_config = zone_config
        self.calibration = calibration
        self.spi_channel = int(os.getenv("SPI_CHANNEL", "0"))
        self.dht_enabled = parse_bool(os.getenv("DHT_ENABLED", "true"))
        self.dht_gpio_pin = int(os.getenv("DHT_GPIO_PIN", "4"))
        self.validation_stub = parse_bool(os.getenv("GPIO_VALIDATE_STUB", "false"))
        self.soil_driver_error = None
        self.air_driver_error = None
        self.soil_sensor = None
        self.dht_sensor = None
        self._setup_drivers()

    def _setup_drivers(self):
        if self.validation_stub:
            self.soil_driver_error = "validation_stub"
            if self.dht_enabled:
                self.air_driver_error = "validation_stub"
            log_hardware_event("SPI", "MCP3008 init validation stub", dedupe_key="spi_init", channel=self.spi_channel)
            if self.dht_enabled:
                log_hardware_event("DHT", "DHT22 init validation stub", dedupe_key="dht_init", gpio_pin=self.dht_gpio_pin)
            return

        try:
            from gpiozero import MCP3008

            self.soil_sensor = MCP3008(channel=self.spi_channel)
            log_hardware_event("SPI", "MCP3008 init OK", dedupe_key="spi_init", channel=self.spi_channel)
        except Exception as exc:
            self.soil_driver_error = str(exc)
            log_hardware_event("SPI", "MCP3008 init error", dedupe_key="spi_init", channel=self.spi_channel, error=self.soil_driver_error)

        if not self.dht_enabled:
            log_hardware_event("DHT", "DHT22 disabled", dedupe_key="dht_init", gpio_pin=self.dht_gpio_pin)
            return

        try:
            import adafruit_dht
            import board

            pin = getattr(board, f"D{self.dht_gpio_pin}")
            self.dht_sensor = adafruit_dht.DHT22(pin, use_pulseio=False)
            log_hardware_event("DHT", "DHT22 init OK", dedupe_key="dht_init", gpio_pin=self.dht_gpio_pin)
        except Exception as exc:
            self.air_driver_error = str(exc)
            log_hardware_event("DHT", "DHT22 init error", dedupe_key="dht_init", gpio_pin=self.dht_gpio_pin, error=self.air_driver_error)

    def _read_soil(self):
        if self.soil_sensor is None:
            log_hardware_event("SPI", "soil read_error", error=self.soil_driver_error or "driver_missing")
            return None, None, "read_error"

        try:
            raw_value = round(float(self.soil_sensor.value) * 1023, 2)
            soil_moisture_vwc = raw_to_vwc(raw_value, self.calibration)
            status = "ok"
            if raw_value < min(self.calibration.dry_raw, self.calibration.wet_raw) or raw_value > max(self.calibration.dry_raw, self.calibration.wet_raw):
                status = "out_of_range"
                log_hardware_event(
                    "CAL",
                    "VWC clamped from raw outside calibration range",
                    raw_value=raw_value,
                    dry_raw=self.calibration.dry_raw,
                    wet_raw=self.calibration.wet_raw,
                    vwc=soil_moisture_vwc,
                )
            log_hardware_event("SPI", "raw soil read", raw_value=raw_value, vwc=soil_moisture_vwc, quality_flag=status)
            return raw_value, soil_moisture_vwc, status
        except Exception as exc:
            log_hardware_event("SPI", "soil read_error", error=str(exc))
            return None, None, "read_error"

    def _read_air(self):
        if not self.dht_enabled:
            return None, None, "disabled"
        if self.dht_sensor is None:
            log_hardware_event("DHT", "read_error", error=self.air_driver_error or "driver_missing")
            return None, None, "read_error"

        try:
            temperature_c = self.dht_sensor.temperature
            humidity_pct = self.dht_sensor.humidity
            if temperature_c is None or humidity_pct is None:
                log_hardware_event("DHT", "read_error", error="missing_values")
                return None, None, "read_error"
            log_hardware_event("DHT", "read OK", temp_c=round(float(temperature_c), 2), humidity_pct=round(float(humidity_pct), 2))
            return round(float(temperature_c), 2), round(float(humidity_pct), 2), "ok"
        except Exception as exc:
            log_hardware_event("DHT", "read_error", error=str(exc))
            return None, None, "read_error"

    def read(self) -> SensorSnapshot:
        raw_value, soil_moisture_vwc, soil_status = self._read_soil()
        air_temp_c, air_humidity_pct, air_status = self._read_air()
        quality_flag = "ok" if soil_status == "ok" else soil_status

        return SensorSnapshot(
            zone_id=self.zone_config.zone_id,
            sensor_id=self.calibration.sensor_id,
            soil_moisture_raw=raw_value,
            soil_moisture_vwc=soil_moisture_vwc,
            air_temp_c=air_temp_c,
            air_humidity_pct=air_humidity_pct,
            water_level_pct=None,
            quality_flag=quality_flag,
            sensor_status={
                "hardware_mode": "gpio",
                "soil": soil_status,
                "air": air_status,
                "soil_driver_error": self.soil_driver_error or "",
                "air_driver_error": self.air_driver_error or "",
            },
            measured_at=utc_now(),
        )
