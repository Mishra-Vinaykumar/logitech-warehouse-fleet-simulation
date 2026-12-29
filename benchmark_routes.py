"""Task 4.2 benchmarks for the iterative and recursive route planners.

Run from the project root with::

    python benchmark_routes.py

The benchmark uses only the Python standard library and writes its complete output
to ``benchmark_results.txt`` beside this file.
"""

from __future__ import annotations

import gc
import platform
import statistics
import sys
import time
import tracemalloc
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from warehouse_sim.robots import PickerRobot
from warehouse_sim.routing import recursive_route, shortest_route
from warehouse_sim.warehouse import GridLocation, Warehouse


RUNS = 5
GRID_SIZES = (10, 20, 30)
Planner = Callable[
    [Warehouse, PickerRobot, set[GridLocation]],
    tuple[GridLocation, ...] | None,
]


def open_grid(size: int) -> tuple[Warehouse, PickerRobot, set[GridLocation]]:
    """Create an open square grid routed from its top-left to bottom-right."""
    warehouse = Warehouse([["floor"] * size for _ in range(size)])
    robot = PickerRobot("BENCH", GridLocation(0, 0), 100)
    goals = {GridLocation(size - 1, size - 1)}
    return warehouse, robot, goals


def corridor(length: int) -> tuple[Warehouse, PickerRobot, set[GridLocation]]:
    """Create a one-cell-wide corridor with the goal at its far end."""
    warehouse = Warehouse([["floor"] * length])
    robot = PickerRobot("BENCH", GridLocation(0, 0), 100)
    goals = {GridLocation(0, length - 1)}
    return warehouse, robot, goals


def validate_route(
    route: tuple[GridLocation, ...] | None,
    start: GridLocation,
    goal: GridLocation,
    expected_length: int,
) -> None:
    """Check endpoints, length, and orthogonal adjacency of a returned route."""
    if route is None:
        raise AssertionError("Expected a route, but the planner returned None.")
    if route[0] != start or route[-1] != goal:
        raise AssertionError("The route endpoints are incorrect.")
    if len(route) != expected_length:
        raise AssertionError(
            f"Expected {expected_length} cells in route, received {len(route)}."
        )
    for left, right in zip(route, route[1:]):
        distance = abs(left.row - right.row) + abs(left.column - right.column)
        if distance != 1:
            raise AssertionError(f"Non-adjacent route step: {left} -> {right}")


def compare_correctness() -> list[str]:
    """Compare both planners on representative and benchmark cases."""
    passed: list[str] = []

    obstacle_warehouse = Warehouse(
        [["floor", "blocked", "floor"], ["floor", "floor", "floor"]]
    )
    obstacle_robot = PickerRobot("CHECK", GridLocation(0, 0), 100)
    obstacle_goals = {GridLocation(0, 2)}
    expected_detour = tuple(
        GridLocation(row, column)
        for row, column in ((0, 0), (1, 0), (1, 1), (1, 2), (0, 2))
    )
    iterative = shortest_route(obstacle_warehouse, obstacle_robot, obstacle_goals)
    recursive = recursive_route(obstacle_warehouse, obstacle_robot, obstacle_goals)
    if iterative != recursive or iterative != expected_detour:
        raise AssertionError("The planners disagree on the obstacle detour.")
    passed.append("obstacle detour (same expected shortest path)")

    blocked = {GridLocation(1, 1)}
    iterative = shortest_route(
        obstacle_warehouse, obstacle_robot, obstacle_goals, blocked=blocked
    )
    recursive = recursive_route(
        obstacle_warehouse, obstacle_robot, obstacle_goals, blocked=blocked
    )
    if iterative is not None or recursive is not None:
        raise AssertionError("An unreachable goal unexpectedly produced a route.")
    passed.append("unreachable goal (both return None)")

    for name, goals, expected in (
        ("empty goal set", set(), None),
        ("start is goal", {obstacle_robot.position}, (obstacle_robot.position,)),
    ):
        iterative = shortest_route(obstacle_warehouse, obstacle_robot, goals)
        recursive = recursive_route(obstacle_warehouse, obstacle_robot, goals)
        if iterative != recursive or iterative != expected:
            raise AssertionError(f"The planners disagree when {name}.")
        passed.append(f"{name} (same result)")

    for size in GRID_SIZES:
        warehouse, robot, goals = open_grid(size)
        goal = next(iter(goals))
        iterative = shortest_route(warehouse, robot, goals)
        recursive = recursive_route(warehouse, robot, goals)
        if iterative != recursive:
            raise AssertionError(f"The planners disagree on the {size}x{size} grid.")
        validate_route(iterative, robot.position, goal, 2 * size - 1)
        passed.append(f"{size}x{size} open grid (same valid shortest path)")

    return passed


def median_runtime_ns(
    planner: Planner,
    warehouse: Warehouse,
    robot: PickerRobot,
    goals: set[GridLocation],
) -> tuple[int, list[int]]:
    """Return the median and all five planner-only execution times."""
    warmup = planner(warehouse, robot, goals)
    if warmup is None:
        raise AssertionError("Warm-up unexpectedly found no route.")
    del warmup

    samples: list[int] = []
    for _ in range(RUNS):
        gc.collect()
        started = time.perf_counter_ns()
        route = planner(warehouse, robot, goals)
        samples.append(time.perf_counter_ns() - started)
        if route is None:
            raise AssertionError("Timed run unexpectedly found no route.")
        del route
    return int(statistics.median(samples)), samples


def peak_python_memory(
    planner: Planner,
    warehouse: Warehouse,
    robot: PickerRobot,
    goals: set[GridLocation],
) -> int:
    """Measure peak traced allocations for one planner invocation."""
    gc.collect()
    tracemalloc.start()
    try:
        route = planner(warehouse, robot, goals)
        if route is None:
            raise AssertionError("Memory run unexpectedly found no route.")
        _, peak = tracemalloc.get_traced_memory()
        del route
        return peak
    finally:
        tracemalloc.stop()


def benchmark_grids() -> list[dict[str, object]]:
    """Collect timing and peak-memory results for both planners."""
    results: list[dict[str, object]] = []
    for size in GRID_SIZES:
        warehouse, robot, goals = open_grid(size)
        for name, planner in (
            ("iterative", shortest_route),
            ("recursive", recursive_route),
        ):
            median_ns, samples_ns = median_runtime_ns(
                planner, warehouse, robot, goals
            )
            peak_bytes = peak_python_memory(planner, warehouse, robot, goals)
            results.append(
                {
                    "size": size,
                    "algorithm": name,
                    "median_ns": median_ns,
                    "samples_ns": samples_ns,
                    "peak_bytes": peak_bytes,
                    "path_cells": 2 * size - 1,
                }
            )
    return results


def recursive_corridor_succeeds(length: int) -> bool:
    """Return whether the recursive planner completes a corridor of this length."""
    warehouse, robot, goals = corridor(length)
    try:
        route = recursive_route(warehouse, robot, goals)
    except RecursionError:
        return False
    if route is None or len(route) != length:
        raise AssertionError("The recursive corridor returned an invalid route.")
    return True


def find_recursion_boundary() -> tuple[int, int]:
    """Find adjacent success/failure corridor lengths without altering the limit."""
    largest_success = 1
    first_failure = 2
    while recursive_corridor_succeeds(first_failure):
        largest_success = first_failure
        first_failure *= 2

    while first_failure - largest_success > 1:
        candidate = (largest_success + first_failure) // 2
        if recursive_corridor_succeeds(candidate):
            largest_success = candidate
        else:
            first_failure = candidate

    # Recheck the adjacent boundary so the reported values are direct observations.
    if not recursive_corridor_succeeds(largest_success):
        raise AssertionError("The recursive success boundary was not reproducible.")
    if recursive_corridor_succeeds(first_failure):
        raise AssertionError("The recursive failure boundary was not reproducible.")
    return largest_success, first_failure


def format_results(
    correctness: list[str],
    grid_results: list[dict[str, object]],
    largest_success: int,
    first_failure: int,
    iterative_corridor_length: int,
    iterative_path_length: int,
) -> str:
    """Render a plain-text, reproducible benchmark report."""
    lines = [
        "LogiTech Warehouse Fleet Simulation Engine",
        "Task 4.2 Route Benchmark Results",
        "=" * 47,
        f"Generated (UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"Python: {platform.python_implementation()} {platform.python_version()}",
        f"Platform: {platform.platform()}",
        f"Recursion limit: {sys.getrecursionlimit()} (unchanged)",
        "",
        "Methodology",
        "-----------",
        f"Timing: median of {RUNS} runs using time.perf_counter_ns(); setup and gc.collect() excluded.",
        "Memory: peak Python allocations for one planner call using tracemalloc; setup excluded.",
        "Each timed planner received the same pre-built warehouse, robot, and goal set.",
        "",
        f"Correctness: {len(correctness)}/{len(correctness)} comparisons passed",
        "------------------------------------------------",
    ]
    lines.extend(f"PASS  {case}" for case in correctness)
    lines.extend(
        [
            "",
            "Performance and peak traced Python memory",
            "-----------------------------------------",
            "Grid   Algorithm   Path cells   Median (ms)   Peak bytes   Peak KiB",
        ]
    )
    for result in grid_results:
        median_ms = int(result["median_ns"]) / 1_000_000
        peak_bytes = int(result["peak_bytes"])
        lines.append(
            f"{result['size']:>2}x{result['size']:<2}  "
            f"{result['algorithm']:<10}  "
            f"{result['path_cells']:>10}   "
            f"{median_ms:>11.3f}   "
            f"{peak_bytes:>10}   "
            f"{peak_bytes / 1024:>8.2f}"
        )
    lines.extend(["", "Five timing samples per row (ms)", "--------------------------------"])
    for result in grid_results:
        samples = ", ".join(
            f"{sample / 1_000_000:.3f}" for sample in result["samples_ns"]
        )
        lines.append(
            f"{result['size']}x{result['size']} {result['algorithm']}: [{samples}]"
        )
    lines.extend(
        [
            "",
            "Recursion corridor boundary",
            "-----------------------------",
            f"Largest successful recursive corridor: {largest_success} cells",
            f"First corridor producing RecursionError: {first_failure} cells",
            f"Boundary is adjacent: {first_failure == largest_success + 1}",
            f"Iterative corridor tested beyond failure: {iterative_corridor_length} cells",
            f"Iterative route returned: {iterative_path_length} cells (success)",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    correctness = compare_correctness()
    grid_results = benchmark_grids()
    largest_success, first_failure = find_recursion_boundary()

    iterative_corridor_length = first_failure + 100
    warehouse, robot, goals = corridor(iterative_corridor_length)
    iterative_route = shortest_route(warehouse, robot, goals)
    validate_route(
        iterative_route,
        robot.position,
        next(iter(goals)),
        iterative_corridor_length,
    )
    if iterative_route is None:  # Narrow the type for static checkers.
        raise AssertionError("The iterative corridor unexpectedly failed.")

    report = format_results(
        correctness,
        grid_results,
        largest_success,
        first_failure,
        iterative_corridor_length,
        len(iterative_route),
    )
    output_path = Path(__file__).with_name("benchmark_results.txt")
    output_path.write_text(report, encoding="utf-8")
    print(report, end="")
    print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()
