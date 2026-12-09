import sys
import unittest
from dataclasses import FrozenInstanceError

from warehouse_sim.movement import MoveIntent, MovementCoordinator
from warehouse_sim.orders import LoadSize
from warehouse_sim.robots import (
    ForkliftRobot, Layer, PersonalisedRobot, PickerRobot, RobotState, ScannerDrone,
    TieBreak, VariantProfile,
)
from warehouse_sim.routing import recursive_route, shortest_route
from warehouse_sim.warehouse import CellType, GridLocation, Warehouse


class GridTests(unittest.TestCase):
    def test_grid_copies_input_and_coordinates_are_immutable(self):
        rows = [list(CellType)]
        warehouse = Warehouse(rows)
        location = GridLocation(0, 0)
        rows[0][0] = CellType.BLOCKED
        self.assertIs(warehouse.cell_at(location), CellType.FLOOR)
        self.assertEqual(warehouse.locations(CellType.SHELF), (GridLocation(0, 1),))
        self.assertEqual(len(warehouse.locations()), 5)
        self.assertEqual(repr(warehouse), "Warehouse(height=1, width=5)")
        with self.assertRaises(FrozenInstanceError):
            location.row = 1
        with self.assertRaises(IndexError):
            warehouse.cell_at(GridLocation(-1, 0))

    def test_invalid_grids(self):
        for data in ([], [None], [[]], [["floor"], ["floor", "floor"]], [["unknown"]]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                Warehouse(data)


class RobotTests(unittest.TestCase):
    def test_robot_types_restrict_cells_and_loads(self):
        start = GridLocation(0, 0)
        picker = PickerRobot("P", start, 100)
        forklift = ForkliftRobot("F", start, 100)
        drone = ScannerDrone("D", start, 100)
        profile = VariantProfile(load_size="both", allow_narrow=False, move_cost=5)
        variant = PersonalisedRobot("V", start, 100, profile)
        self.assertTrue(picker.can_enter(CellType.NARROW_AISLE))
        self.assertFalse(picker.can_enter(CellType.SHELF))
        self.assertEqual([picker.can_carry(size) for size in LoadSize], [True, False])
        self.assertFalse(forklift.can_enter(CellType.NARROW_AISLE))
        self.assertEqual([forklift.can_carry(size) for size in LoadSize], [False, True])
        self.assertIs(drone.layer, Layer.AIR)
        self.assertTrue(drone.can_enter(CellType.BLOCKED))
        self.assertFalse(any(drone.can_carry(size) for size in LoadSize))
        self.assertFalse(variant.can_enter(CellType.NARROW_AISLE))
        self.assertTrue(variant.can_enter(CellType.FLOOR))
        self.assertTrue(all(variant.can_carry(size) for size in LoadSize))
        self.assertEqual(variant.move_cost, 5)
        self.assertIn("id='V'", repr(variant))

    def test_battery_and_state_guards(self):
        start, destination = GridLocation(0, 0), GridLocation(0, 1)
        warehouse = Warehouse([["floor", "charging_dock"]])
        robot = PickerRobot("P", start, 1)
        with self.assertRaisesRegex(ValueError, "Cannot change"):
            robot.start_delivery()
        with self.assertRaisesRegex(ValueError, "Charging requires"):
            robot.charge(1)
        with self.assertRaisesRegex(ValueError, "cannot move to"):
            robot.execute_move(warehouse, GridLocation(0, 2))
        robot.execute_move(warehouse, destination)
        self.assertEqual((robot.position, robot.battery), (destination, 0))
        self.assertEqual(robot.available_moves(warehouse), [])
        robot.seek_charge()
        robot.start_charging()
        with self.assertRaisesRegex(ValueError, "while charging"):
            robot.execute_move(warehouse, start)
        with self.assertRaisesRegex(ValueError, "positive"):
            robot.charge(0)
        robot.charge(200)
        robot.finish_activity()
        self.assertEqual((robot.battery, robot.state), (100, RobotState.IDLE))
        robot.stop_for_fault()
        with self.assertRaisesRegex(ValueError, "already faulted"):
            robot.stop_for_fault()
        robot.finish_activity()

    def test_tie_break_fallback_and_preference(self):
        position = GridLocation(0, 0)
        picker = PickerRobot("A", position, 90)
        variant = PersonalisedRobot("Z", position, 30, VariantProfile())
        candidates = [variant, picker]
        for rule, expected in (
            (TieBreak.HIGHEST_BATTERY, picker),
            (TieBreak.LOWEST_BATTERY, variant),
            (TieBreak.LOWEST_ID, picker),
            (TieBreak.HIGHEST_ID, variant),
            (TieBreak.VARIANT_FIRST, variant),
        ):
            with self.subTest(rule=rule):
                self.assertIs(rule.choose(candidates), expected)


class RoutingTests(unittest.TestCase):
    def test_equal_shortest_routes_around_an_obstacle(self):
        warehouse = Warehouse([["floor", "blocked", "floor"], ["floor", "floor", "floor"]])
        robot = PickerRobot("P", GridLocation(0, 0), 100)
        goal = GridLocation(0, 2)
        expected = tuple(GridLocation(*pair) for pair in ((0, 0), (1, 0), (1, 1), (1, 2), (0, 2)))
        for planner in (shortest_route, recursive_route):
            with self.subTest(planner=planner):
                self.assertEqual(planner(warehouse, robot, {goal}), expected)
                self.assertIsNone(planner(warehouse, robot, {goal}, blocked={GridLocation(1, 1)}))
                self.assertIsNone(planner(warehouse, robot, set()))
                self.assertEqual(planner(warehouse, robot, {robot.position}), (robot.position,))

    def test_iterative_route_exceeds_the_recursive_call_limit(self):
        width = sys.getrecursionlimit() + 5
        warehouse = Warehouse([["floor"] * width])
        robot = PickerRobot("P", GridLocation(0, 0), 100)
        goals = {GridLocation(0, width - 1)}
        self.assertEqual(len(shortest_route(warehouse, robot, goals)), width)
        with self.assertRaises(RecursionError):
            recursive_route(warehouse, robot, goals)


class ReservationTests(unittest.TestCase):
    def test_conflicting_ground_claims_and_independent_air_claim(self):
        warehouse = Warehouse([["floor"] * 3])
        centre = GridLocation(0, 1)
        left = PickerRobot("A", GridLocation(0, 0), 100)
        right = PickerRobot("B", GridLocation(0, 2), 100)
        drone = ScannerDrone("D", GridLocation(0, 0), 100)
        robots = (right, left, drone)
        intents = tuple(MoveIntent(robot, (robot.position, centre), frozenset({centre})) for robot in robots)
        result = MovementCoordinator(warehouse).resolve(robots, intents, lambda robot, target: True)
        self.assertEqual([move.robot.robot_id for move in result.approved], ["A", "D"])
        self.assertTrue(any("already reserved" in event for event in result.events))

    def test_unresolvable_head_on_swap_is_never_approved(self):
        warehouse = Warehouse([["floor"] * 2])
        left = PickerRobot("A", GridLocation(0, 0), 100)
        right = PickerRobot("B", GridLocation(0, 1), 100)
        robots = (left, right)
        intents = tuple(
            MoveIntent(robot, (robot.position, other.position), frozenset({other.position}))
            for robot, other in ((left, right), (right, left))
        )
        result = MovementCoordinator(warehouse).resolve(robots, intents, lambda robot, target: True)
        self.assertFalse(result.approved)
        self.assertEqual(result.deadlocks_resolved, 0)
        self.assertTrue(any("Deadlock still blocked" in event for event in result.events))

    def test_detour_continues_around_a_persistent_obstacle(self):
        warehouse = Warehouse([["floor"] * 4, ["floor"] * 4])
        carrier = PickerRobot("A", GridLocation(1, 3), 100)
        obstacle = PickerRobot("B", GridLocation(1, 2), 100)
        carrier.start_pickup()
        obstacle.stop_for_fault()
        coordinator = MovementCoordinator(warehouse)
        goals = frozenset({GridLocation(1, 0)})

        preferred = coordinator.route_for(carrier, goals)
        self.assertEqual(preferred[1], obstacle.position)
        choice = coordinator.resolve(
            (carrier, obstacle), (MoveIntent(carrier, preferred, goals),),
            lambda robot, target: True,
        )
        self.assertEqual(choice.approved[0].target, GridLocation(0, 3))
        carrier.execute_move(warehouse, choice.approved[0].target)
        detour = coordinator.route_for(carrier, goals)
        self.assertEqual(detour[1], GridLocation(0, 2))
        changed_goal = frozenset({GridLocation(1, 3)})
        self.assertEqual(coordinator.route_for(carrier, changed_goal)[1], GridLocation(1, 3))

    def test_idle_robot_moves_aside_to_clear_a_delivery(self):
        warehouse = Warehouse([["floor"] * 3])
        carrier = PickerRobot("A", GridLocation(0, 0), 100)
        idle = PickerRobot("B", GridLocation(0, 1), 100)
        carrier.start_pickup()
        goal = idle.position
        intents = (MoveIntent(carrier, (carrier.position, goal), frozenset({goal})),)
        result = MovementCoordinator(warehouse).resolve(
            (carrier, idle), intents, lambda robot, target: True
        )
        self.assertEqual([(move.robot.robot_id, move.target) for move in result.approved],
                         [("B", GridLocation(0, 2))])
