from collections import deque

from .robots import Robot
from .warehouse import CellType, GridLocation, Warehouse


def shortest_route(
    warehouse: Warehouse,
    robot: Robot,
    goals: set[GridLocation],
) -> list[GridLocation] | None:
    if not goals:
        return None

    start = robot.position
    frontier = deque([start])
    parents: dict[GridLocation, GridLocation | None] = {start: None}

    while frontier:
        current = frontier.popleft()

        if current in goals:
            route = []
            step: GridLocation | None = current
            while step is not None:
                route.append(step)
                step = parents[step]
            route.reverse()
            return route

        for neighbour in robot.enterable_neighbours(warehouse, current):
            if neighbour not in parents:
                parents[neighbour] = current
                frontier.append(neighbour)

    return None


def route_to_shelf(
    warehouse: Warehouse,
    robot: Robot,
    shelf: GridLocation,
) -> list[GridLocation] | None:
    try:
        cell_type = warehouse.cell_at(shelf)
    except IndexError:
        raise ValueError(f"Pickup location is outside the warehouse: {shelf}") from None

    if cell_type is not CellType.SHELF:
        raise ValueError(f"Pickup location must be a shelf: {shelf}")

    access_cells = set(robot.enterable_neighbours(warehouse, shelf))
    return shortest_route(warehouse, robot, access_cells)