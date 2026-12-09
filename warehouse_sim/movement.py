"""Central reservations and recovery from conflicting movement requests."""

from collections.abc import Callable
from dataclasses import dataclass

from .robots import Layer, Robot, RobotState
from .routing import shortest_route
from .warehouse import GridLocation, Warehouse


def coordinates(location: GridLocation) -> str:
    return f"({location.row}, {location.column})"


@dataclass(frozen=True, slots=True)
class MoveIntent:
    robot: Robot
    route: tuple[GridLocation, ...]
    goals: frozenset[GridLocation]


@dataclass(frozen=True, slots=True)
class ApprovedMove:
    robot: Robot
    target: GridLocation


@dataclass(frozen=True, slots=True)
class MoveResolution:
    approved: tuple[ApprovedMove, ...]
    events: tuple[str, ...]
    deadlocks_resolved: int


class MovementCoordinator:
    def __init__(self, warehouse: Warehouse) -> None:
        self._warehouse = warehouse
        self._wait_ticks: dict[str, int] = {}
        self._detours: dict[str, tuple[frozenset[GridLocation], tuple[GridLocation, ...]]] = {}

    def route_for(
        self, robot: Robot, goals: frozenset[GridLocation]
    ) -> tuple[GridLocation, ...] | None:
        stored = self._detours.get(robot.robot_id)
        if stored is not None:
            route_goals, route = stored
            if route_goals == goals and route[0] == robot.position:
                return route
            del self._detours[robot.robot_id]
        return shortest_route(self._warehouse, robot, goals)

    def resolve(
        self,
        robots: tuple[Robot, ...],
        intents: tuple[MoveIntent, ...],
        safe_move: Callable[[Robot, GridLocation], bool],
    ) -> MoveResolution:
        # Start-of-tick occupancy prevents both swaps and entry behind a departing robot.
        occupants = {(robot.layer, robot.position): robot for robot in robots}
        reserved: set[tuple[Layer, GridLocation]] = set()
        approved: dict[str, ApprovedMove] = {}
        rejected: dict[str, MoveIntent] = {}
        blockers: dict[str, Robot] = {}
        events = []

        ordered = sorted(
            intents,
            key=lambda intent: (-self._wait_ticks.get(intent.robot.robot_id, 0), intent.robot.robot_id),
        )
        for intent in ordered:
            robot = intent.robot
            target = intent.route[1]
            key = robot.layer, target
            occupant = occupants.get(key)
            if occupant is not None:
                blockers[robot.robot_id] = occupant
                reason = f"occupied by {occupant.robot_id}"
            elif key in reserved:
                reason = "cell already reserved"
            elif not safe_move(robot, target):
                reason = "insufficient battery or charging reserve"
            else:
                reserved.add(key)
                approved[robot.robot_id] = ApprovedMove(robot, target)
                if robot.robot_id in self._detours:
                    if len(intent.route) > 2:
                        self._detours[robot.robot_id] = intent.goals, intent.route[1:]
                    else:
                        del self._detours[robot.robot_id]
                continue

            rejected[robot.robot_id] = intent
            events.append(f"Move refused for {robot.robot_id} to {coordinates(target)}: {reason}.")

        cycles = self._cycles(rejected, blockers)
        participants = {robot_id for cycle in cycles for robot_id in cycle}
        for robot_id in sorted(rejected, key=lambda item: (item not in participants, item)):
            intent = rejected[robot_id]
            robot = intent.robot
            blocked = {
                position for layer, position in occupants.keys() | reserved
                if layer is robot.layer and position != robot.position
            }
            blocked.update(
                neighbour for neighbour in robot.available_moves(self._warehouse)
                if not safe_move(robot, neighbour)
            )
            path = shortest_route(self._warehouse, robot, intent.goals, blocked=blocked)
            if path is None or len(path) < 2:
                continue
            target = path[1]
            reserved.add((robot.layer, target))
            approved[robot_id] = ApprovedMove(robot, target)
            if len(path) > 2:
                self._detours[robot_id] = intent.goals, path[1:]
            else:
                self._detours.pop(robot_id, None)
            events.append(f"Detour found for {robot_id}. Alternative move to {coordinates(target)} approved.")

        resolved = 0
        for cycle in cycles:
            if not any(robot_id in approved for robot_id in cycle):
                for robot_id in reversed(cycle):
                    intent = rejected[robot_id]
                    target = self._parking_cell(
                        intent.robot, occupants, reserved, safe_move, avoid=intent.goals
                    )
                    if target is not None:
                        reserved.add((intent.robot.layer, target))
                        approved[robot_id] = ApprovedMove(intent.robot, target)
                        events.append(f"{robot_id} backs out to {coordinates(target)} to clear the passage.")
                        break
            if any(robot_id in approved for robot_id in cycle):
                resolved += 1
                events.append(f"Deadlock resolved among {', '.join(cycle)}.")
            else:
                events.append(f"Deadlock still blocked among {', '.join(cycle)}.")

        for robot_id, occupant in blockers.items():
            if robot_id in approved or occupant.robot_id in approved or occupant.state is not RobotState.IDLE:
                continue
            avoid = frozenset(
                position for intent in intents if intent.robot.layer is occupant.layer
                for position in (*intent.goals, intent.route[1])
            )
            target = self._parking_cell(occupant, occupants, reserved, safe_move, avoid=avoid)
            if target is not None:
                reserved.add((occupant.layer, target))
                approved[occupant.robot_id] = ApprovedMove(occupant, target)
                events.append(f"Idle robot {occupant.robot_id} makes room at {coordinates(target)}.")

        self._wait_ticks = {
            robot_id: self._wait_ticks.get(robot_id, 0) + 1
            for robot_id in rejected if robot_id not in approved
        }
        return MoveResolution(tuple(approved.values()), tuple(events), resolved)

    def _parking_cell(
        self,
        robot: Robot,
        occupants: dict[tuple[Layer, GridLocation], Robot],
        reserved: set[tuple[Layer, GridLocation]],
        safe_move: Callable[[Robot, GridLocation], bool],
        avoid: frozenset[GridLocation],
    ) -> GridLocation | None:
        for target in robot.available_moves(self._warehouse):
            key = robot.layer, target
            if target not in avoid and key not in occupants and key not in reserved and safe_move(robot, target):
                return target
        return None

    @staticmethod
    def _cycles(
        rejected: dict[str, MoveIntent], blockers: dict[str, Robot]
    ) -> tuple[tuple[str, ...], ...]:
        visited = set()
        cycles = []
        for start in sorted(rejected):
            path: dict[str, int] = {}
            current = start
            while current in rejected and current in blockers and current not in visited:
                if current in path:
                    cycle = tuple(sorted(list(path)[path[current]:]))
                    cycles.append(cycle)
                    break
                path[current] = len(path)
                current = blockers[current].robot_id
            visited.update(path)
        return tuple(sorted(cycles))
