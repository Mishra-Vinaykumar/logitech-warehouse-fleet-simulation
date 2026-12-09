# LogiTech Warehouse Fleet Simulation Engine

A terminal-based Python simulator for module 2219. The engine will read a
JSON warehouse scenario, run in discrete ticks, and log robot movements,
order deliveries, charging, and faults.

## Initial class analysis

| Candidate class | Main responsibility |
| --- | --- |
| Warehouse | Store the grid and identify where robots can move or charge. |
| GridLocation | Represent an immutable position in the grid. |
| Robot | Manage shared movement, battery, and assignment behaviour. |
| Order | Represent a package delivery request. |
| MovementCoordinator | Approve movements and manage cell reservations. |