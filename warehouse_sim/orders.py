"""Immutable order data and the pickup location of requeued work."""

from dataclasses import dataclass
from enum import StrEnum

from .warehouse import GridLocation


class LoadSize(StrEnum):
    SMALL = "small"
    LARGE = "large"


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    size: LoadSize
    pickup: GridLocation
    dropoff: GridLocation


@dataclass(frozen=True, slots=True)
class WorkOrder:
    order: Order
    recovery_location: GridLocation | None = None
