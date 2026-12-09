"""Run the simulation from the command line."""

import argparse
from pathlib import Path

from .scenario import read_scenario
from .simulation import Simulation


def main() -> int:
    parser = argparse.ArgumentParser(description="LogiTech warehouse fleet simulation")
    parser.add_argument("scenario", type=Path, help="Path to the scenario JSON file")
    parser.add_argument("--seed", type=int, required=True, help="Integer seed for the run")
    parser.add_argument("--log", type=Path, help="Optional output file for the tick log")
    args = parser.parse_args()

    try:
        if args.log is not None and args.log.resolve() == args.scenario.resolve():
            raise ValueError("The log file must be different from the scenario file.")
        scenario = read_scenario(args.scenario)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Scenario error: {error}\n")

    result = Simulation(scenario, args.seed).run()
    try:
        if args.log is not None:
            args.log.write_text(result.log, encoding="utf-8", newline="\n")
        print(result.log, end="")
    except OSError as error:
        parser.exit(2, f"Log error: {error}\n")
    return 0 if result.completed else 1


if __name__ == "__main__":
    raise SystemExit(main())
