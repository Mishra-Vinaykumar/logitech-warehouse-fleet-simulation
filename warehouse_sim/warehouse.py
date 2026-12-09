from dataclasses import dataclass
from enum import StrEnum


class CellType(StrEnum):
    FLOOR = "floor"
    SHELF = "shelf"
    CHARGING_DOCK = "charging_dock"
    NARROW_AISLE = "narrow_aisle"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class GridLocation:
    row: int
    column: int


class Warehouse:
    def __init__(self, rows: list[list[str]]) -> None:
        if not rows or not isinstance(rows[0], list) or not rows[0]:
            raise ValueError("The grid must contain at least one non-empty row.")

        width = len(rows[0])
        grid = []

        for row_index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != width:
                raise ValueError(f"Grid row {row_index} must contain {width} cells.")

            cells = []
            for column_index, value in enumerate(row):
                try:
                    cells.append(CellType(value))
                except ValueError:
                    raise ValueError(
                        f"Unknown cell type {value!r} at [{row_index}, {column_index}]."
                    ) from None
            grid.append(tuple(cells))

        self._grid = tuple(grid)

    @property
    def height(self) -> int:
        return len(self._grid)

    @property
    def width(self) -> int:
        return len(self._grid[0])

    def cell_at(self, location: GridLocation) -> CellType:
        if not self.contains(location):
            raise IndexError(f"Location outside the warehouse: {location}")

        return self._grid[location.row][location.column]
    def contains(self, location: GridLocation) -> bool:
        return 0 <= location.row < self.height and 0 <= location.column < self.width

    def locations(self, cell_type: CellType | None = None) -> tuple[GridLocation, ...]:
        return tuple(
            GridLocation(row, column)
            for row, cells in enumerate(self._grid)
            for column, value in enumerate(cells)
            if cell_type is None or value is cell_type
        )

    def __repr__(self) -> str:
        return f"Warehouse(height={self.height}, width={self.width})"
