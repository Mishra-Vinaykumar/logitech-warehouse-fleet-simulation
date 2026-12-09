# LogiTech Warehouse Fleet Simulation Engine

A terminal-based warehouse simulator for module 2219. The engine loads a JSON scenario, runs in discrete ticks and records deliveries, charging, faults, scans and traffic decisions.

## Requirements and commands

Use Python **3.11 or newer**. The engine and tests use the standard library. Open PowerShell in the project folder, where `README.md` and the `warehouse_sim` directory are located.

```powershell
py -m warehouse_sim scenarios/starter.json --seed 42
py -m warehouse_sim scenarios/fleet.json --seed 42 --log fleet-run.log
py -m unittest discover -s tests -v
```

On a system with the interpreter available as `python`, use `python` in place of `py`. The CLI exits with 0 when the run completes, 1 when the tick limit leaves work outstanding, and 2 for command, scenario or log-file errors.

| Scenario | What to look for with seed 42 |
| --- | --- |
| `scenarios/starter.json` | A picker makes one delivery in five ticks and consumes five battery points. |
| `scenarios/fleet.json` | All four robot types run. Three orders are delivered and the drone scans a shelf. |
| `scenarios/charging_and_fault.json` | An order is requeued after a low battery and again after a scheduled fault. It is delivered once. |
| `scenarios/deadlock.json` | Two opposing moves are refused. A detour clears the deadlock and both orders are delivered. |

The included `sample_execution.log` was produced by:

```powershell
py -m warehouse_sim scenarios/deadlock.json --seed 42 --log sample_execution.log
```

## Scenario format

Coordinates use zero-based `[row, column]` pairs. Use a rectangular `grid` containing `floor`, `shelf`, `charging_dock`, `narrow_aisle` and `blocked` cells. Shelves and docks are identified by their grid cells. The `robots` and `orders` arrays are required and may be empty.

- Robot entries have a unique `id`, a `type` of `picker`, `forklift`, `drone` or `variant`, a `position` and an integer `battery` from 0 to 100.
- Order entries have a unique `id`, a `size` of `small` or `large`, a shelf `pickup` and a traversable ground `dropoff`.
- Optional `settings` defaults are `max_ticks: 250`, `charge_threshold: 20`, `charge_rate: 25`, `fault_probability: 0.0` and `fault_recovery_ticks: 2`. The probability applies to active robots on each eligible tick.
- Optional `faults` lists scheduled events, for example `[{"tick": 6, "robot_id": "P2"}]`. These can make a recovery case easy to reproduce.

### Personalised robot

The fourth robot uses a scenario-level profile. The demonstration values in `fleet.json` are:

```json
{
  "variant": {
    "load_size": "small",
    "allow_narrow": true,
    "move_cost": 2,
    "tie_break": "highest_battery"
  }
}
```

The profile accepts `small`, `large` or `both` for `load_size`, a Boolean for `allow_narrow`, and an integer from 1 to 100 for `move_cost`. The tie-break can be `highest_battery`, `lowest_battery`, `lowest_id`, `highest_id` or `variant_first`. Battery-based rules and `variant_first` use ascending robot ID for a final tie. The profile rule applies after robots tie on route distance. Update these demonstration values using the personalised instructions issued for your assessment.

## How the engine works

| Component | Responsibility |
| --- | --- |
| `warehouse.py` and `orders.py` | Immutable coordinates and order data, plus validated grid storage. |
| `robots.py` | Shared robot state and behaviour, with distinct movement and load rules for each type. |
| `routing.py` | Iterative and recursive breadth-first search over the same movement rules. The engine uses the iterative planner to avoid the recursion limit. |
| `scenario.py` | Validates the input and builds a fresh fleet for each simulation. |
| `movement.py` | Starts each tick from the occupancy snapshot, reserves destinations by layer, refuses conflicts and tries detours or backing out when traffic blocks a route. |
| `simulation.py` | Owns the order queue, assigns work, schedules faults and charging, processes ticks and computes metrics. |

The picker carries small packages, and the forklift carries large packages and stays out of narrow aisles. Ground robots pick up from a traversable cell beside a shelf. The drone scans one seeded shelf on the air layer and can fly over ground obstacles. Charging docks have one claim at a time across both layers.

The dispatcher considers pending orders in queue order. It chooses the available robot with the shortest valid route to a pickup position, subject to load compatibility and drop-off reachability. Unassignable orders keep their relative queue order. When a fault or charging interrupts a carrying robot, the package remains at that robot's last position and the same order ID is queued for recovery. Charging begins below the threshold, or earlier if a move would leave insufficient charge to get back to a dock.

A robot makes at most one physical move in a tick. Start-of-tick occupancy prevents swapping and entry into a cell vacated during that tick. Deadlock recovery uses local detours and available space. A congested or disconnected layout can leave work outstanding at the tick limit. All initial orders enter the queue at tick 0, so mean delivery time includes waiting and recovery time. Types with zero deliveries show `N/A`.

## Verify determinism and coverage

```powershell
py -m warehouse_sim scenarios/fleet.json --seed 42 --log run-a.log
py -m warehouse_sim scenarios/fleet.json --seed 42 --log run-b.log
(Get-FileHash .\run-a.log).Hash -eq (Get-FileHash .\run-b.log).Hash
py -m warehouse_sim scenarios/fleet.json --seed 0
```

The matching seed comparison should return `True`. Seeds 42 and 0 select different scan targets in the fleet example. A scenario without a random decision can deliver the same orders at the same ticks for different seeds.

The verification run executed 28 tests. A CPython 3.12 interpreter audit observed 441 of 490 conditional and loop outcomes (90.0%). To measure source-level branch coverage in your Python environment, install the optional Coverage.py test tool and run:

```powershell
py -m coverage run --branch --source=warehouse_sim -m unittest discover -s tests
py -m coverage report -m
```

The tests compare the recursive and iterative planners on the same blocked-grid route. They also use a one-row grid wider than the current interpreter recursion limit and verify that the iterative version finishes while the recursive version raises `RecursionError`.

The included `project_history.bundle` contains the implementation checkpoints from the imported starter onwards. The checkpoint for the three base robots precedes the personalised variant. The variant changed scenario loading and the simulator's tie-break selection, along with adding its own robot class. The three base robot classes kept their implementations.
