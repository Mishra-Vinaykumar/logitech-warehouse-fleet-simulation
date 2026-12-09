import argparse
import json
from pathlib import Path

from .robots import PickerRobot, Robot
from .warehouse import GridLocation, Warehouse


def load_scenario(path: Path) -> dict:
    scenario = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(scenario, dict):
        raise ValueError("A scenario must be a JSON object.")

    for field in ("grid", "robots", "orders"):
        if not isinstance(scenario.get(field), list):
            raise ValueError(f"'{field}' is required and must be a list.")

    return scenario


def load_robots(specs: list, warehouse: Warehouse) -> list[Robot]:
    robots = []
    used_ids = set()

    for index, spec in enumerate(specs):
        if not isinstance(spec, dict):
            raise ValueError(f"Robot entry {index} must be a JSON object.")

        robot_id = spec.get("id")
        if not isinstance(robot_id, str) or not robot_id.strip():
            raise ValueError(f"Robot entry {index} needs a non-empty ID.")
        if robot_id in used_ids:
            raise ValueError(f"Duplicate robot ID: {robot_id}.")
        if spec.get("type") != "picker":
            raise ValueError(f"Robot {robot_id}: unsupported type {spec.get('type')!r}.")

        position = spec.get("position")
        if (
            not isinstance(position, list)
            or len(position) != 2
            or any(type(value) is not int for value in position)
        ):
            raise ValueError(f"Robot {robot_id}: position must be [row, column].")

        battery = spec.get("battery")
        if type(battery) is not int or not 0 <= battery <= 100:
            raise ValueError(f"Robot {robot_id}: battery must be an integer from 0 to 100.")

        robot = PickerRobot(robot_id, GridLocation(*position), battery)
        try:
            cell_type = warehouse.cell_at(robot.position)
        except IndexError as error:
            raise ValueError(f"Robot {robot_id}: {error}") from None

        if not robot.can_enter(cell_type):
            raise ValueError(f"Robot {robot_id} cannot start on a {cell_type.value} cell.")

        used_ids.add(robot_id)
        robots.append(robot)

    return robots


def main() -> None:
    parser = argparse.ArgumentParser(description="LogiTech warehouse simulator")
    parser.add_argument("scenario", type=Path, help="Path to the scenario JSON file")
    parser.add_argument("--seed", type=int, required=True, help="Simulation seed")
    args = parser.parse_args()

    try:
        scenario = load_scenario(args.scenario)
        warehouse = Warehouse(scenario["grid"])
        robots = load_robots(scenario["robots"], warehouse)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Scenario error: {error}\n")

    print("Scenario loaded successfully.")
    print(f"Grid: {warehouse.height} rows x {warehouse.width} columns")
    print(f"Top-left cell: {warehouse.cell_at(GridLocation(0, 0)).value}")
    print(f"Robots: {len(robots)}")
    print(f"Orders: {len(scenario['orders'])}")
    print(f"Seed: {args.seed}")

    for robot in robots:
        position = robot.position
        moves = [(move.row, move.column) for move in robot.available_moves(warehouse)]
        print(f"Robot {robot.robot_id} starts at ({position.row}, {position.column})")
        print(f"Battery: {robot.battery}%")
        print(f"Available moves: {moves}")


if __name__ == "__main__":
    main()