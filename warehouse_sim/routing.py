"""Shortest paths for an orthogonal grid with unit-cost steps."""

from collections import deque
from collections.abc import Collection

from .robots import Robot
from .warehouse import GridLocation, Warehouse


def adjacent_pickup_cells(
    warehouse: Warehouse, robot: Robot, shelf: GridLocation
) -> frozenset[GridLocation]:
    return frozenset(robot.enterable_neighbours(warehouse, shelf))


def _expand(
    warehouse: Warehouse,
    robot: Robot,
    current: GridLocation,
    frontier: deque[GridLocation],
    parents: dict[GridLocation, GridLocation | None],
    blocked: Collection[GridLocation],
) -> None:
    for neighbour in robot.enterable_neighbours(warehouse, current):
        if neighbour not in parents and neighbour not in blocked:
            parents[neighbour] = current
            frontier.append(neighbour)


def _reconstruct(
    position: GridLocation, parents: dict[GridLocation, GridLocation | None]
) -> tuple[GridLocation, ...]:
    path = []
    current: GridLocation | None = position
    while current is not None:
        path.append(current)
        current = parents[current]
    return tuple(reversed(path))


def shortest_route(
    warehouse: Warehouse,
    robot: Robot,
    goals: Collection[GridLocation],
    *,
    start: GridLocation | None = None,
    blocked: Collection[GridLocation] = (),
) -> tuple[GridLocation, ...] | None:
    """Return a shortest path including its start, or None if no goal is reachable."""
    if not goals:
        return None

    origin = robot.position if start is None else start
    frontier = deque([origin])
    parents: dict[GridLocation, GridLocation | None] = {origin: None}
    while frontier:
        current = frontier.popleft()
        if current in goals:
            return _reconstruct(current, parents)
        _expand(warehouse, robot, current, frontier, parents, blocked)
    return None


def recursive_route(
    warehouse: Warehouse,
    robot: Robot,
    goals: Collection[GridLocation],
    *,
    blocked: Collection[GridLocation] = (),
) -> tuple[GridLocation, ...] | None:
    """Run the same breadth-first traversal with one call per expanded cell."""
    if not goals:
        return None

    frontier = deque([robot.position])
    parents: dict[GridLocation, GridLocation | None] = {robot.position: None}

    def visit_next() -> tuple[GridLocation, ...] | None:
        if not frontier:
            return None
        current = frontier.popleft()
        if current in goals:
            return _reconstruct(current, parents)
        _expand(warehouse, robot, current, frontier, parents, blocked)
        return visit_next()

    return visit_next()
