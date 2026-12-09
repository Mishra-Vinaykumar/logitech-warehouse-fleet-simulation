import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from warehouse_sim.__main__ import main
from warehouse_sim.scenario import read_scenario
from warehouse_sim.simulation import Simulation


ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "scenarios"


def load_fixture(name):
    return json.loads((SCENARIOS / name).read_text(encoding="utf-8"))


class SimulationTests(unittest.TestCase):
    def run_fixture(self, name, seed=42):
        return Simulation(read_scenario(SCENARIOS / name), seed).run()

    def custom_run(self, data, seed=42):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenario.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return Simulation(read_scenario(path), seed).run()

    def test_starter_executes_five_moves_and_one_delivery(self):
        result = self.run_fixture("starter.json")
        self.assertTrue(result.completed)
        self.assertEqual([(d.order_id, d.elapsed_ticks) for d in result.deliveries], [("O1", 5)])
        self.assertEqual(sum("P1 moved" in line for line in result.lines), 5)
        self.assertIn("battery 95%.", result.log)
        self.assertIn("Average delivery time (picker): 5.00 ticks", result.log)

    def test_all_four_robot_types_in_one_run(self):
        result = self.run_fixture("fleet.json")
        self.assertTrue(result.completed)
        self.assertEqual({d.robot_type for d in result.deliveries}, {"picker", "forklift", "variant"})
        self.assertIn("D1 scanned shelf", result.log)
        self.assertIn("Average delivery time (drone): N/A", result.log)

    def test_requeue_on_low_battery_and_fault_delivers_exactly_once(self):
        result = self.run_fixture("charging_and_fault.json")
        self.assertTrue(result.completed)
        self.assertEqual(result.faults, 1)
        self.assertIn("battery 20%", result.log)
        self.assertIn("[tick 0003] Order S1 returned to the queue by P1 (low battery)", result.log)
        self.assertIn("reserved charging dock (3, 0)", result.log)
        self.assertIn("returned to the queue by P2 (fault)", result.log)
        self.assertIn("finished charging", result.log)
        self.assertIn("recovered from its fault", result.log)
        self.assertEqual([d.order_id for d in result.deliveries], ["S1"])

    def test_fault_after_pickup_restarts_at_the_package_position(self):
        data = load_fixture("starter.json")
        data["faults"] = [{"tick": 2, "robot_id": "P1"}, {"tick": 3, "robot_id": "P1"}]
        result = self.custom_run(data)
        self.assertTrue(result.completed)
        self.assertEqual(result.faults, 1)
        self.assertIn("recovery already in progress", result.log)
        self.assertIn("[tick 0004] Order O1 assigned to P1 at distance 0", result.log)
        self.assertEqual([d.order_id for d in result.deliveries], ["O1"])

    def test_deadlock_resolves_and_both_orders_are_delivered(self):
        result = self.run_fixture("deadlock.json")
        self.assertTrue(result.completed)
        self.assertEqual(result.deadlocks_resolved, 1)
        self.assertIn("Move refused for F1", result.log)
        self.assertIn("Alternative move", result.log)
        self.assertEqual({d.order_id for d in result.deliveries}, {"L1", "S1"})

    def test_equal_distance_uses_variant_tie_break_and_closer_still_wins(self):
        data = {
            "grid": [["floor", "shelf", "floor"], ["floor", "floor", "floor"]],
            "robots": [
                {"id": "P1", "type": "picker", "position": [0, 0], "battery": 95},
                {"id": "V1", "type": "variant", "position": [0, 2], "battery": 80},
            ],
            "orders": [{"id": "S1", "size": "small", "pickup": [0, 1], "dropoff": [1, 1]}],
            "variant": {"tie_break": "variant_first"},
        }
        self.assertIn("Order S1 assigned to V1 at distance 0", self.custom_run(data).log)
        data["variant"]["tie_break"] = "highest_battery"
        self.assertIn("Order S1 assigned to P1 at distance 0", self.custom_run(data).log)
        data["robots"][1]["battery"] = 100
        data["robots"][1]["position"] = [1, 2]
        self.assertIn("Order S1 assigned to P1 at distance 0", self.custom_run(data).log)

    def test_zero_battery_on_a_dock_charges_without_orders(self):
        data = {
            "grid": [["charging_dock"]],
            "robots": [{"id": "P1", "type": "picker", "position": [0, 0], "battery": 0}],
            "orders": [],
        }
        result = self.custom_run(data)
        self.assertTrue(result.completed)
        self.assertIn("started charging at (0, 0)", result.log)
        self.assertIn("battery 100%", result.log)

    def test_unreachable_orders_and_unavailable_charging_are_bounded(self):
        data = load_fixture("starter.json")
        data["orders"][0]["size"] = "large"
        data["settings"] = {"max_ticks": 3}
        result = self.custom_run(data)
        self.assertFalse(result.completed)
        self.assertIn("[tick 0003] Orders outstanding: 1", result.log)
        data["robots"][0]["battery"] = 0
        self.assertIn("waiting for a reachable charging dock", self.custom_run(data).log)

    def test_charging_reserve_prevents_a_robot_from_getting_stranded(self):
        data = {
            "grid": [["charging_dock", "floor", "floor", "floor", "shelf"]],
            "robots": [{"id": "P1", "type": "picker", "position": [0, 0], "battery": 4}],
            "orders": [{"id": "S1", "size": "small", "pickup": [0, 4], "dropoff": [0, 1]}],
            "settings": {"charge_threshold": 1},
        }
        result = self.custom_run(data)
        self.assertTrue(result.completed)
        self.assertIn("reserve needed to reach a dock", result.log)
        self.assertEqual(len(result.deliveries), 1)

    def test_robots_claim_different_available_docks(self):
        data = {
            "grid": [
                ["charging_dock", "floor", "floor", "floor"],
                ["floor", "floor", "floor", "charging_dock"],
            ],
            "robots": [
                {"id": "A", "type": "picker", "position": [0, 1], "battery": 8},
                {"id": "B", "type": "picker", "position": [1, 1], "battery": 8},
            ],
            "orders": [],
        }
        result = self.custom_run(data)
        self.assertTrue(result.completed)
        self.assertIn("A reserved charging dock (0, 0)", result.log)
        self.assertIn("B reserved charging dock (1, 3)", result.log)

    def test_disconnected_shelf_and_forklift_drop_off_remain_unassigned(self):
        data = {
            "grid": [["floor", "blocked", "floor", "shelf"]],
            "robots": [{"id": "P1", "type": "picker", "position": [0, 0], "battery": 100}],
            "orders": [{"id": "S1", "size": "small", "pickup": [0, 3], "dropoff": [0, 2]}],
            "settings": {"max_ticks": 2},
        }
        unreachable = self.custom_run(data)
        self.assertFalse(unreachable.completed)
        self.assertNotIn("assigned to", unreachable.log)
        data["grid"] = [["floor", "floor", "shelf"], ["floor", "narrow_aisle", "floor"]]
        data["robots"][0]["type"] = "forklift"
        data["orders"][0].update(size="large", pickup=[0, 2], dropoff=[1, 1])
        unsafe = self.custom_run(data)
        self.assertFalse(unsafe.completed)
        self.assertNotIn("assigned to", unsafe.log)

    def test_seeded_faults_and_simulation_rerun(self):
        data = load_fixture("starter.json")
        data["settings"] = {"max_ticks": 3, "fault_probability": 1, "fault_recovery_ticks": 1}
        self.assertIn("Fault on P1 (seeded)", self.custom_run(data).log)
        scenario = read_scenario(SCENARIOS / "fleet.json")
        simulation = Simulation(scenario, 42)
        first = simulation.run()
        self.assertIs(first, simulation.run())
        self.assertEqual(first.log, Simulation(scenario, 42).run().log)
        second = Simulation(scenario, 0).run()
        self.assertNotEqual(
            [event for event in first.lines if "scanned shelf" in event],
            [event for event in second.lines if "scanned shelf" in event],
        )


class ValidationTests(unittest.TestCase):
    def assert_invalid(self, data, message):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenario.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, message):
                read_scenario(path)

    def test_scenario_sections_and_identifiers_are_validated(self):
        self.assert_invalid([], "Scenario must be a JSON object")
        for field in ("grid", "robots", "orders"):
            data = load_fixture("starter.json")
            del data[field]
            self.assert_invalid(data, field)

        for field, value, message in (
            ("id", " ", "non-empty"),
            ("id", "bad\nid", "printable"),
            ("type", "unknown", "unknown type"),
            ("position", [0, True], "two integers"),
            ("position", [0, 8], "outside"),
            ("position", [0, 2], "cannot start"),
            ("battery", True, "must be an integer"),
        ):
            with self.subTest(field=field, value=value):
                data = load_fixture("starter.json")
                data["robots"][0][field] = value
                self.assert_invalid(data, message)

        for robot_id, message in (("P1", "Duplicate robot ID"), ("P2", "occupied ground cell")):
            data = load_fixture("starter.json")
            data["robots"].append({**data["robots"][0], "id": robot_id})
            self.assert_invalid(data, message)

    def test_order_geometry_and_settings_validation(self):
        for field, value, message in (
            ("size", "medium", "size must be"),
            ("pickup", [0, 0], "pickup must be a shelf"),
            ("dropoff", [99, 99], "drop-off is outside"),
            ("dropoff", [1, 3], "traversable ground"),
        ):
            with self.subTest(field=field, value=value):
                data = load_fixture("starter.json")
                data["orders"][0][field] = value
                self.assert_invalid(data, message)
        for section, value, message in (
            ("settings", {"charge_treshold": 5}, "Unknown simulation setting"),
            ("settings", {"charge_rate": 0}, "charge_rate"),
            ("settings", {"fault_probability": 2}, "probability"),
            ("settings", {"max_ticks": -1}, "max_ticks"),
            ("variant", {"unknown": 0}, "Unknown variant setting"),
            ("variant", {"load_size": "medium"}, "load_size"),
            ("variant", {"allow_narrow": 0}, "allow_narrow"),
            ("variant", {"move_cost": 0}, "move_cost"),
            ("variant", {"tie_break": "unknown"}, "tie_break"),
            ("faults", [{"tick": 1, "robot_id": "X"}], "unknown robot"),
            ("faults", [{"tick": 1, "robot_id": "P1"}] * 2, "Duplicate fault"),
        ):
            with self.subTest(section=section, value=value):
                data = load_fixture("starter.json")
                data[section] = value
                self.assert_invalid(data, message)


class CommandLineTests(unittest.TestCase):
    def test_cli_log_files_match_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as directory:
            logs = [Path(directory) / f"run-{index}.log" for index in range(2)]
            for log in logs:
                run = subprocess.run(
                    [sys.executable, "-m", "warehouse_sim", "scenarios/fleet.json", "--seed", "42",
                     "--log", str(log)], cwd=ROOT, capture_output=True, check=True, timeout=15
                )
                self.assertIn(b"Orders delivered: 3", run.stdout)
            self.assertEqual(logs[0].read_bytes(), logs[1].read_bytes())

    def test_main_success_writes_log_and_returns_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "run.log"
            args = ["warehouse_sim", str(SCENARIOS / "starter.json"), "--seed", "42", "--log", str(log)]
            with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(), 0)
            self.assertEqual(output.getvalue().encode("utf-8"), log.read_bytes())

    def test_main_error_messages_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "scenario.json"
            source.write_text("{oops", encoding="utf-8")
            arguments = ["warehouse_sim", str(source), "--seed", "42"]
            with patch.object(sys, "argv", arguments), redirect_stderr(io.StringIO()) as errors:
                with self.assertRaises(SystemExit) as raised:
                    main()
            self.assertEqual(raised.exception.code, 2)
            self.assertIn("Scenario error:", errors.getvalue())

            data = load_fixture("starter.json")
            data["settings"] = {"max_ticks": 1}
            source.write_text(json.dumps(data), encoding="utf-8")
            with patch.object(sys, "argv", arguments), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(), 1)
            self.assertIn("Tick limit reached", output.getvalue())

            for destination, message in (
                (source, "different from the scenario"),
                (root, "Log error:"),
            ):
                with patch.object(sys, "argv", arguments + ["--log", str(destination)]):
                    with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as raised:
                        main()
                self.assertEqual(raised.exception.code, 2)
                self.assertIn(message, errors.getvalue())


if __name__ == "__main__":
    unittest.main()
