"""Tick-based dispatch, charging, recovery and execution logging."""

from collections import deque
from dataclasses import dataclass
from random import Random

from .movement import MoveIntent, MovementCoordinator, coordinates
from .orders import WorkOrder
from .robots import Layer, Robot, RobotState
from .routing import adjacent_pickup_cells, shortest_route
from .scenario import Scenario
from .warehouse import CellType, GridLocation


@dataclass(frozen=True, slots=True)
class Delivery:
    order_id: str
    robot_type: str
    elapsed_ticks: int


@dataclass(frozen=True, slots=True)
class SimulationResult:
    completed: bool
    lines: tuple[str, ...]
    deliveries: tuple[Delivery, ...]
    faults: int
    deadlocks_resolved: int

    @property
    def log(self) -> str:
        return "\n".join(self.lines) + "\n"


class Simulation:
    def __init__(self, scenario: Scenario, seed: int) -> None:
        self._warehouse = scenario.warehouse
        self._settings = scenario.settings
        self._tie_break = scenario.variant.tie_break
        self._robots = tuple(spec.build() for spec in sorted(
            scenario.robots, key=lambda spec: spec.robot_id
        ))
        self._coordinator = MovementCoordinator(self._warehouse)
        self._docks = self._warehouse.locations(CellType.CHARGING_DOCK)
        self._queue = deque(WorkOrder(order) for order in scenario.orders)
        self._jobs: dict[str, WorkOrder] = {}
        self._claims: dict[str, GridLocation] = {}
        self._recovery: dict[str, int] = {}
        self._deliveries: list[Delivery] = []
        self._rng = Random(seed)
        self._scheduled_faults = {(fault.tick, fault.robot_id) for fault in scenario.faults}
        self._last_scheduled_fault = max((fault.tick for fault in scenario.faults), default=0)
        shelves = self._warehouse.locations(CellType.SHELF)
        self._scans = {
            robot.robot_id: self._rng.choice(shelves)
            for robot in self._robots if robot.layer is Layer.AIR and shelves
        }
        self._faults = 0
        self._deadlocks = 0
        self._tick = 0
        self._log: list[str] = []
        self._record(
            f"Scenario loaded. Grid {self._warehouse.height} x {self._warehouse.width}, "
            f"{len(self._robots)} robots, {len(self._queue)} orders, seed {seed}."
        )
        self._result: SimulationResult | None = None

    def run(self) -> SimulationResult:
        if self._result is not None:
            return self._result

        while not self._done() and self._tick < self._settings.max_ticks:
            self._tick += 1
            self._apply_faults()
            self._maintain_batteries()
            self._assign_orders()
            self._start_scans()
            self._move_fleet()

        completed = self._done()
        if not completed:
            self._record("Tick limit reached. Some work could not complete.")
        self._record(f"Orders delivered: {len(self._deliveries)}")
        self._record(f"Orders outstanding: {len(self._queue) + len(self._jobs)}")
        self._record(f"Faults: {self._faults}")
        self._record(f"Deadlocks resolved: {self._deadlocks}")
        for type_name in sorted({robot.type_name for robot in self._robots}):
            times = [
                delivery.elapsed_ticks for delivery in self._deliveries
                if delivery.robot_type == type_name
            ]
            average = f"{sum(times) / len(times):.2f} ticks" if times else "N/A"
            self._record(f"Average delivery time ({type_name}): {average}")

        self._result = SimulationResult(
            completed, tuple(self._log), tuple(self._deliveries), self._faults, self._deadlocks
        )
        return self._result

    def _done(self) -> bool:
        return (
            self._tick >= self._last_scheduled_fault
            and not (self._queue or self._jobs or self._scans or self._recovery)
            and all(
                robot.state is RobotState.IDLE and robot.battery >= self._settings.charge_threshold
                for robot in self._robots
            )
        )

    def _record(self, event: str) -> None:
        self._log.append(f"[tick {self._tick:04d}] {event}")

    def _assign_orders(self) -> None:
        for _ in range(len(self._queue)):
            work = self._queue.popleft()
            candidates = []
            for robot in self._robots:
                if robot.state is not RobotState.IDLE or not robot.can_carry(work.order.size):
                    continue
                targets = self._pickup_cells(robot, work)
                pickup_route = shortest_route(self._warehouse, robot, targets)
                if pickup_route is None:
                    continue
                delivery_route = shortest_route(
                    self._warehouse, robot, (work.order.dropoff,), start=pickup_route[-1]
                )
                if delivery_route is not None:
                    candidates.append((len(pickup_route) - 1, robot))

            if not candidates:
                self._queue.append(work)
                continue

            distance = min(distance for distance, _ in candidates)
            robot = self._tie_break.choose([robot for length, robot in candidates if length == distance])
            robot.start_pickup()
            self._jobs[robot.robot_id] = work
            self._record(f"Order {work.order.order_id} assigned to {robot.robot_id} at distance {distance}.")

    def _pickup_cells(self, robot: Robot, work: WorkOrder) -> frozenset[GridLocation]:
        if work.recovery_location is not None:
            return frozenset({work.recovery_location})
        return adjacent_pickup_cells(self._warehouse, robot, work.order.pickup)

    def _requeue(self, robot: Robot, reason: str) -> None:
        work = self._jobs.pop(robot.robot_id, None)
        if work is None:
            return
        if robot.state is RobotState.TO_DROPOFF:
            work = WorkOrder(work.order, robot.position)
        self._queue.append(work)
        self._record(f"Order {work.order.order_id} returned to the queue by {robot.robot_id} ({reason}).")

    def _start_scans(self) -> None:
        for robot in self._robots:
            if robot.state is RobotState.IDLE and robot.robot_id in self._scans:
                robot.start_scan()

    def _targets(self, robot: Robot) -> frozenset[GridLocation]:
        robot_id = robot.robot_id
        if robot.state is RobotState.TO_PICKUP:
            return self._pickup_cells(robot, self._jobs[robot_id])
        if robot.state is RobotState.TO_DROPOFF:
            return frozenset({self._jobs[robot_id].order.dropoff})
        if robot.state is RobotState.TO_CHARGE and robot_id in self._claims:
            return frozenset({self._claims[robot_id]})
        if robot.state is RobotState.SCANNING:
            return frozenset({self._scans[robot_id]})
        return frozenset()

    def _arrive(self, robot: Robot) -> None:
        if robot.position not in self._targets(robot):
            return

        robot_id = robot.robot_id
        if robot.state is RobotState.TO_PICKUP:
            robot.start_delivery()
            self._record(f"{robot_id} picked up order {self._jobs[robot_id].order.order_id}.")
        elif robot.state is RobotState.TO_DROPOFF:
            work = self._jobs.pop(robot_id)
            robot.finish_activity()
            self._deliveries.append(Delivery(work.order.order_id, robot.type_name, self._tick))
            self._record(f"{robot_id} delivered order {work.order.order_id}.")
        elif robot.state is RobotState.TO_CHARGE:
            robot.start_charging()
            self._record(f"{robot_id} started charging at {coordinates(robot.position)}.")
        elif robot.state is RobotState.SCANNING:
            del self._scans[robot_id]
            robot.finish_activity()
            self._record(f"{robot_id} scanned shelf {coordinates(robot.position)} on the air layer.")

    def _move_fleet(self) -> None:
        intents = []
        for robot in self._robots:
            self._arrive(robot)
            goals = self._targets(robot)
            route = shortest_route(self._warehouse, robot, goals)
            if route is not None and len(route) > 1 and not self._safe_move(robot, route[1]):
                if robot.state is not RobotState.TO_CHARGE:
                    self._seek_charge(robot, "reserve needed to reach a dock")
                    self._arrive(robot)
                    goals = self._targets(robot)
                    route = shortest_route(self._warehouse, robot, goals)

            if route is not None and len(route) > 1:
                intents.append(MoveIntent(robot, route, goals))

        result = self._coordinator.resolve(self._robots, tuple(intents), self._safe_move)
        self._deadlocks += result.deadlocks_resolved
        for event in result.events:
            self._record(event)
        for move in result.approved:
            robot = move.robot
            origin = coordinates(robot.position)
            robot.execute_move(self._warehouse, move.target)
            self._record(
                f"{robot.robot_id} moved {origin} -> {coordinates(move.target)} "
                f"on {robot.layer.value}, battery {robot.battery}%."
            )
            self._arrive(robot)
            if robot.battery < self._settings.charge_threshold and robot.state not in {
                RobotState.TO_CHARGE, RobotState.CHARGING
            }:
                self._seek_charge(robot, "low battery")
                self._arrive(robot)

    def _apply_faults(self) -> None:
        for robot in self._robots:
            robot_id = robot.robot_id
            forced = (self._tick, robot_id) in self._scheduled_faults
            if robot.state is RobotState.FAULTED:
                if self._tick < self._recovery[robot_id]:
                    if forced:
                        self._record(f"Scheduled fault ignored for {robot_id}; recovery already in progress.")
                    continue
                robot.finish_activity()
                del self._recovery[robot_id]
                self._record(f"{robot_id} recovered from its fault.")
                if not forced:
                    continue

            active = robot.state is not RobotState.IDLE
            probability = self._settings.fault_probability
            random_fault = active and probability > 0 and self._rng.random() < probability
            if forced or random_fault:
                self._record(f"Fault on {robot_id} ({'scheduled' if forced else 'seeded'}).")
                self._requeue(robot, "fault")
                self._claims.pop(robot_id, None)
                robot.stop_for_fault()
                self._recovery[robot_id] = self._tick + self._settings.fault_recovery_ticks
                self._faults += 1

    def _maintain_batteries(self) -> None:
        for robot in self._robots:
            if robot.state is RobotState.FAULTED:
                continue

            if robot.state is RobotState.CHARGING:
                robot.charge(self._settings.charge_rate)
                self._record(f"{robot.robot_id} charging, battery {robot.battery}%.")
                if robot.battery == robot.max_battery:
                    del self._claims[robot.robot_id]
                    robot.finish_activity()
                    self._record(f"{robot.robot_id} finished charging.")
            elif robot.state is RobotState.TO_CHARGE and robot.robot_id not in self._claims:
                self._reserve_dock(robot)
            elif robot.state is not RobotState.TO_CHARGE and robot.battery < self._settings.charge_threshold:
                self._seek_charge(robot, "low battery")

    def _seek_charge(self, robot: Robot, reason: str) -> None:
        self._requeue(robot, reason)
        robot.seek_charge()
        if not self._reserve_dock(robot):
            self._record(f"{robot.robot_id} waiting for a reachable charging dock ({reason}).")

    def _reserve_dock(self, robot: Robot) -> bool:
        claimed = set(self._claims.values())
        occupied = {
            other.position for other in self._robots
            if other is not robot and other.layer is robot.layer and other.state is not RobotState.IDLE
        }
        goals = tuple(dock for dock in self._docks if dock not in claimed and dock not in occupied)
        route = shortest_route(self._warehouse, robot, goals)
        if route is None or (len(route) - 1) * robot.move_cost > robot.battery:
            return False

        dock = route[-1]
        self._claims[robot.robot_id] = dock
        self._record(f"{robot.robot_id} reserved charging dock {coordinates(dock)}.")
        return True

    def _safe_move(self, robot: Robot, target: GridLocation) -> bool:
        remaining = robot.battery - robot.move_cost
        if remaining < 0:
            return False
        if robot.state is RobotState.TO_CHARGE:
            dock = self._claims.get(robot.robot_id)
            goals = (dock,) if dock is not None else ()
            route = shortest_route(self._warehouse, robot, goals, start=target)
            return route is not None and (len(route) - 1) * robot.move_cost <= remaining
        if not self._docks:
            return True
        route = shortest_route(self._warehouse, robot, self._docks, start=target)
        return route is None or (len(route) - 1) * robot.move_cost <= remaining
