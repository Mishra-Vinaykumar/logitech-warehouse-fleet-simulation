"""Fleet types and the state shared by all robots."""

from abc import ABC, abstractmethod
from enum import StrEnum

from .orders import LoadSize
from .warehouse import CellType, GridLocation, Warehouse


class Layer(StrEnum):
    GROUND = "ground"
    AIR = "air"


class RobotState(StrEnum):
    IDLE = "idle"
    TO_PICKUP = "to_pickup"
    TO_DROPOFF = "to_dropoff"
    TO_CHARGE = "to_charge"
    CHARGING = "charging"
    SCANNING = "scanning"
    FAULTED = "faulted"


class Robot(ABC):
    max_battery = 100

    def __init__(self, robot_id: str, position: GridLocation, battery: int) -> None:
        self._robot_id = robot_id
        self._position = position
        self._battery = battery
        self._state = RobotState.IDLE

    @property
    def robot_id(self) -> str:
        return self._robot_id

    @property
    def position(self) -> GridLocation:
        return self._position

    @property
    def battery(self) -> int:
        return self._battery

    @property
    def state(self) -> RobotState:
        return self._state

    @property
    @abstractmethod
    def type_name(self) -> str:
        """Scenario identifier for this robot type."""

    @property
    @abstractmethod
    def layer(self) -> Layer:
        """Layer in which this robot reserves movement cells."""

    @property
    @abstractmethod
    def move_cost(self) -> int:
        """Battery percentage points spent per move."""

    @abstractmethod
    def can_enter(self, cell_type: CellType) -> bool:
        """Return whether this robot can occupy the given cell type."""

    @abstractmethod
    def can_carry(self, size: LoadSize) -> bool:
        """Return whether the robot can transport this size of order."""

    def available_moves(self, warehouse: Warehouse) -> list[GridLocation]:
        if self.battery < self.move_cost:
            return []
        return self.enterable_neighbours(warehouse, self.position)

    def enterable_neighbours(
        self, warehouse: Warehouse, position: GridLocation
    ) -> list[GridLocation]:
        moves = []
        for row_offset, column_offset in ((-1, 0), (0, 1), (1, 0), (0, -1)):
            target = GridLocation(
                position.row + row_offset, position.column + column_offset
            )
            if warehouse.contains(target) and self.can_enter(warehouse.cell_at(target)):
                moves.append(target)
        return moves

    def start_pickup(self) -> None:
        self._transition(RobotState.TO_PICKUP, RobotState.IDLE)

    def start_delivery(self) -> None:
        self._transition(RobotState.TO_DROPOFF, RobotState.TO_PICKUP)

    def start_scan(self) -> None:
        self._transition(RobotState.SCANNING, RobotState.IDLE)

    def seek_charge(self) -> None:
        self._transition(
            RobotState.TO_CHARGE, RobotState.IDLE, RobotState.TO_PICKUP,
            RobotState.TO_DROPOFF, RobotState.SCANNING,
        )

    def start_charging(self) -> None:
        self._transition(RobotState.CHARGING, RobotState.TO_CHARGE)

    def finish_activity(self) -> None:
        self._transition(
            RobotState.IDLE, RobotState.TO_DROPOFF, RobotState.SCANNING,
            RobotState.CHARGING, RobotState.FAULTED,
        )

    def stop_for_fault(self) -> None:
        if self.state is RobotState.FAULTED:
            raise ValueError(f"{self.robot_id} is already faulted.")
        self._state = RobotState.FAULTED

    def charge(self, amount: int) -> None:
        if self.state is not RobotState.CHARGING or amount <= 0:
            raise ValueError("Charging requires a charging robot and a positive amount.")
        self._battery = min(self.max_battery, self.battery + amount)

    def execute_move(self, warehouse: Warehouse, target: GridLocation) -> None:
        if self.state in {RobotState.FAULTED, RobotState.CHARGING}:
            raise ValueError(f"{self.robot_id} cannot move while {self.state.value}.")
        if target not in self.available_moves(warehouse):
            raise ValueError(f"{self.robot_id} cannot move to {target}.")
        self._position = target
        self._battery -= self.move_cost

    def _transition(self, state: RobotState, *allowed: RobotState) -> None:
        if self.state not in allowed:
            raise ValueError(f"Cannot change {self.robot_id} from {self.state.value} to {state.value}.")
        self._state = state

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(id={self.robot_id!r}, position={self.position!r}, "
            f"battery={self.battery}, state={self.state.value!r})"
        )


class GroundRobot(Robot, ABC):
    layer = Layer.GROUND
    passable_cells = frozenset({CellType.FLOOR, CellType.CHARGING_DOCK, CellType.NARROW_AISLE})

    def can_enter(self, cell_type: CellType) -> bool:
        return cell_type in self.passable_cells


class PickerRobot(GroundRobot):
    type_name = "picker"
    move_cost = 1

    def can_carry(self, size: LoadSize) -> bool:
        return size is LoadSize.SMALL


class ForkliftRobot(GroundRobot):
    type_name = "forklift"
    move_cost = 3
    passable_cells = GroundRobot.passable_cells - {CellType.NARROW_AISLE}

    def can_carry(self, size: LoadSize) -> bool:
        return size is LoadSize.LARGE


class ScannerDrone(Robot):
    type_name = "drone"
    layer = Layer.AIR
    move_cost = 2

    def can_enter(self, cell_type: CellType) -> bool:
        return True

    def can_carry(self, size: LoadSize) -> bool:
        return False
