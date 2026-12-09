"""Read JSON scenarios and validate inputs before any simulation state is changed."""

import json
from dataclasses import dataclass, fields
from pathlib import Path

from .orders import LoadSize, Order
from .robots import ForkliftRobot, GroundRobot, PickerRobot, Robot, ScannerDrone
from .warehouse import CellType, GridLocation, Warehouse


ROBOT_TYPES: dict[str, type[Robot]] = {
    model.type_name: model for model in (PickerRobot, ForkliftRobot, ScannerDrone)
}


@dataclass(frozen=True, slots=True)
class RobotSpec:
    robot_id: str
    kind: str
    position: GridLocation
    battery: int

    def build(self) -> Robot:
        return ROBOT_TYPES[self.kind](self.robot_id, self.position, self.battery)


@dataclass(frozen=True, slots=True)
class Settings:
    max_ticks: int = 250
    charge_threshold: int = 20
    charge_rate: int = 25
    fault_probability: float = 0.0
    fault_recovery_ticks: int = 2


@dataclass(frozen=True, slots=True)
class Fault:
    tick: int
    robot_id: str


@dataclass(frozen=True, slots=True)
class Scenario:
    warehouse: Warehouse
    robots: tuple[RobotSpec, ...]
    orders: tuple[Order, ...]
    settings: Settings
    faults: tuple[Fault, ...]


def _object(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _array(value: object, label: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a JSON array.")
    return value


def _integer(value: object, label: str, low: int, high: int | None = None) -> int:
    if type(value) is not int or value < low or (high is not None and value > high):
        detail = f"between {low} and {high}" if high is not None else f"at least {low}"
        raise ValueError(f"{label} must be an integer {detail}.")
    return value


def _identifier(value: object, label: str, used: set[str]) -> str:
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ValueError(f"{label} must be a non-empty string without surrounding spaces.")
    if not value.isprintable():
        raise ValueError(f"{label} must contain only printable characters.")
    if value in used:
        raise ValueError(f"Duplicate {label.split()[0]} ID: {value!r}.")
    used.add(value)
    return value


def _position(value: object, label: str, warehouse: Warehouse) -> GridLocation:
    if not isinstance(value, list) or len(value) != 2 or any(type(item) is not int for item in value):
        raise ValueError(f"{label} must be two integers in [row, column] order.")
    position = GridLocation(*value)
    if not warehouse.contains(position):
        raise ValueError(f"{label} is outside the warehouse: {value}.")
    return position


def _robots(data: list, warehouse: Warehouse) -> tuple[RobotSpec, ...]:
    robots = []
    used_ids: set[str] = set()
    occupancy = set()
    for index, value in enumerate(data):
        record = _object(value, f"robots[{index}]")
        robot_id = _identifier(record.get("id"), "robot ID", used_ids)
        kind = record.get("type")
        if not isinstance(kind, str) or kind not in ROBOT_TYPES:
            raise ValueError(f"Robot {robot_id} has an unknown type: {kind!r}.")
        position = _position(record.get("position"), f"Robot {robot_id} position", warehouse)
        battery = _integer(record.get("battery"), f"Robot {robot_id} battery", 0, Robot.max_battery)
        spec = RobotSpec(robot_id, kind, position, battery)
        robot = spec.build()
        cell = warehouse.cell_at(position)
        if not robot.can_enter(cell):
            raise ValueError(f"Robot {robot_id} cannot start on a {cell.value} cell.")
        key = robot.layer, position
        if key in occupancy:
            raise ValueError(f"Robot {robot_id} starts in an occupied {robot.layer.value} cell: {position}.")
        occupancy.add(key)
        robots.append(spec)
    return tuple(robots)


def _orders(data: list, warehouse: Warehouse) -> tuple[Order, ...]:
    orders = []
    used_ids: set[str] = set()
    for index, value in enumerate(data):
        record = _object(value, f"orders[{index}]")
        order_id = _identifier(record.get("id"), "order ID", used_ids)
        try:
            size = LoadSize(record.get("size"))
        except ValueError:
            raise ValueError(f"Order {order_id} size must be 'small' or 'large'.") from None
        pickup = _position(record.get("pickup"), f"Order {order_id} pickup", warehouse)
        dropoff = _position(record.get("dropoff"), f"Order {order_id} drop-off", warehouse)
        if warehouse.cell_at(pickup) is not CellType.SHELF:
            raise ValueError(f"Order {order_id} pickup must be a shelf.")
        if warehouse.cell_at(dropoff) not in GroundRobot.passable_cells:
            raise ValueError(f"Order {order_id} drop-off must be a traversable ground cell.")
        orders.append(Order(order_id, size, pickup, dropoff))
    return tuple(orders)


def _settings(data: object) -> Settings:
    supplied = _object(data, "settings")
    allowed = {field.name for field in fields(Settings)}
    unknown = sorted(supplied.keys() - allowed)
    if unknown:
        raise ValueError(f"Unknown simulation setting: {unknown[0]!r}.")

    defaults = Settings()
    probability = supplied.get("fault_probability", defaults.fault_probability)
    if type(probability) not in {int, float} or not 0 <= probability <= 1:
        raise ValueError("fault_probability must be a number between 0 and 1.")
    return Settings(
        max_ticks=_integer(supplied.get("max_ticks", defaults.max_ticks), "max_ticks", 1),
        charge_threshold=_integer(
            supplied.get("charge_threshold", defaults.charge_threshold), "charge_threshold", 1, 99
        ),
        charge_rate=_integer(supplied.get("charge_rate", defaults.charge_rate), "charge_rate", 1, 100),
        fault_probability=float(probability),
        fault_recovery_ticks=_integer(
            supplied.get("fault_recovery_ticks", defaults.fault_recovery_ticks),
            "fault_recovery_ticks", 1,
        ),
    )


def _faults(data: list, robots: tuple[RobotSpec, ...], settings: Settings) -> tuple[Fault, ...]:
    known_ids = {spec.robot_id for spec in robots}
    used = set()
    for index, value in enumerate(data):
        record = _object(value, f"faults[{index}]")
        robot_id = record.get("robot_id")
        tick = _integer(record.get("tick"), "Fault tick", 1, settings.max_ticks)
        if not isinstance(robot_id, str) or robot_id not in known_ids:
            raise ValueError(f"Fault at tick {tick} identifies an unknown robot: {robot_id!r}.")
        event = Fault(tick, robot_id)
        if event in used:
            raise ValueError(f"Duplicate fault for {robot_id} at tick {tick}.")
        used.add(event)
    return tuple(sorted(used, key=lambda event: (event.tick, event.robot_id)))


def read_scenario(path: Path) -> Scenario:
    data = _object(json.loads(path.read_text(encoding="utf-8-sig")), "Scenario")
    warehouse = Warehouse(_array(data.get("grid"), "grid"))
    robots = _robots(_array(data.get("robots"), "robots"), warehouse)
    orders = _orders(_array(data.get("orders"), "orders"), warehouse)
    settings = _settings(data.get("settings", {}))
    faults = _faults(_array(data.get("faults", []), "faults"), robots, settings)
    return Scenario(warehouse, robots, orders, settings, faults)
