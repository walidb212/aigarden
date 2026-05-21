import os
import time

from domain.models import PumpResult, ZoneConfig
from hardware.logging_utils import log_hardware_event


class GpioPumpController:
    def __init__(self, zone_config: ZoneConfig, root_depth_cm: float):
        self.zone_config = zone_config
        self.root_depth_cm = root_depth_cm
        self.pump_gpio_pin = int(os.getenv("PUMP_GPIO_PIN", "17"))
        self.pump_active_low = str(os.getenv("PUMP_ACTIVE_LOW", "true")).strip().lower() not in {"0", "false", "no"}
        self.flow_ml_per_second = float(os.getenv("PUMP_FLOW_ML_PER_SECOND", "100"))
        self.validation_stub = str(os.getenv("GPIO_VALIDATE_STUB", "false")).strip().lower() not in {"0", "false", "no"}
        self.device = None
        self.driver_error = None
        self._setup_driver()

    def _setup_driver(self):
        if self.validation_stub:
            self.driver_error = "validation_stub"
            log_hardware_event("PUMP", "GPIO pump init validation stub", dedupe_key="pump_init", gpio_pin=self.pump_gpio_pin)
            return
        try:
            from gpiozero import OutputDevice

            self.device = OutputDevice(self.pump_gpio_pin, active_high=not self.pump_active_low, initial_value=False)
            log_hardware_event("PUMP", "GPIO pump init OK", dedupe_key="pump_init", gpio_pin=self.pump_gpio_pin, active_low=self.pump_active_low)
        except Exception as exc:
            self.driver_error = str(exc)
            log_hardware_event("PUMP", "GPIO pump init error", dedupe_key="pump_init", gpio_pin=self.pump_gpio_pin, error=self.driver_error)

    def apply_irrigation_ml(self, amount_ml: float) -> PumpResult:
        requested = round(max(float(amount_ml), 0.0), 2)
        if requested <= 0:
            return PumpResult(requested_irrigation_ml=0.0, applied_irrigation_ml=0.0, command_status="idle", details={})

        if self.device is None or self.flow_ml_per_second <= 0:
            log_hardware_event("PUMP", "driver_error", status="not_available", reason=self.driver_error or "gpio_driver_missing")
            return PumpResult(
                requested_irrigation_ml=requested,
                applied_irrigation_ml=0.0,
                command_status="not_available",
                details={"reason": self.driver_error or "gpio_driver_missing"},
            )

        duration_seconds = round(requested / self.flow_ml_per_second, 3)
        try:
            self.device.on()
            time.sleep(duration_seconds)
            self.device.off()
            log_hardware_event("PUMP", "gpio_pulse", requested_ml=requested, duration_seconds=duration_seconds, gpio_pin=self.pump_gpio_pin)
            return PumpResult(
                requested_irrigation_ml=requested,
                applied_irrigation_ml=requested,
                command_status="gpio_pulse",
                details={"duration_seconds": duration_seconds, "gpio_pin": self.pump_gpio_pin},
            )
        except Exception as exc:
            try:
                self.device.off()
            except Exception:
                pass
            log_hardware_event("PUMP", "driver_error", status="driver_error", reason=str(exc))
            return PumpResult(
                requested_irrigation_ml=requested,
                applied_irrigation_ml=0.0,
                command_status="driver_error",
                details={"reason": str(exc)},
            )
