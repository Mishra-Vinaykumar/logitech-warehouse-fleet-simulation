from abc import ABC, abstractmethod

from .warehouse import CellType, GridLocation, Warehouse


class Robot(ABC):
    def __init__(self, robot_id: str, position: GridLocation, battery: int) -> None:
        self._robot_id = robot_id
        self._position = position
        self._battery = battery

    @property
    def robot_id(self) -> str:
        return self._robot_id

    @property
    def position(self) -> GridLocation:
        return self._position

    @property
    def battery(self) -> int:
        return self._battery

    @abstractmethod
    def can_enter(self, cell_type: CellType) -> bool:
        """Return whether this robot can occupy the given cell type."""

    def available_moves(self, warehouse: Warehouse) -> list[GridLocation]:
        if self.battery == 0:
            return []
        return self.enterable_neighbours(warehouse, self.position)

    def enterable_neighbours(
        self, warehouse: Warehouse, position: GridLocation
    ) -> list[GridLocation]:
        moves = []
        for row_offset, column_offset in ((-1, 0), (0, 1), (1, 0), (0, -1)):
            target = GridLocation(
                position.row + row_offset,
                position.column + column_offset,
            )
            try:
                cell_type = warehouse.cell_at(target)
            except IndexError:
                continue

            if self.can_enter(cell_type):
                moves.append(target)

        return moves


class PickerRobot(Robot):
    def can_enter(self, cell_type: CellType) -> bool:
        return cell_type in {CellType.FLOOR, CellType.CHARGING_DOCK, CellType.NARROW_AISLE}