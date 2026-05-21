from typing import Protocol

from domain.models import PumpResult, SensorSnapshot


class SensorReader(Protocol):
    def read(self) -> SensorSnapshot:
        ...


class PumpController(Protocol):
    def apply_irrigation_ml(self, amount_ml: float) -> PumpResult:
        ...
