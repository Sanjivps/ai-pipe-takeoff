"""Building B: a 200' x 120' retail/warehouse shell (P1.0B) whose restroom group is
detailed on P1.1 as an enlarged plan.

``ENLARGED_ORIGIN`` is where the enlarged plan's local (0, 0) sits in building B; the
pipes that leave the enlarged area continue on P1.0B at exactly the matching points
(``SAN_EXIT`` / ``CW_ENTRY``), so the set never double counts.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import arch

if TYPE_CHECKING:
    from .context import ViewContext

WIDTH, DEPTH = 200.0, 120.0
EXT = 1.0
GRID_X = [(str(i + 1), 25.0 * i) for i in range(9)]
GRID_Y = [("E", 0.0), ("D", 30.0), ("C", 60.0), ("B", 90.0), ("A", 120.0)]

ENLARGED_ORIGIN = (10.0, 10.0)
ENLARGED_SIZE = (30.0, 22.0)
SAN_EXIT_LOCAL = (14.0, 22.0)  # 4"S leaves the enlarged area here (enlarged-plan coords)
CW_ENTRY_LOCAL = (30.0, 19.4)  # 1 1/2"CW enters the enlarged area here


def to_b(p_local: tuple[float, float]) -> tuple[float, float]:
    return (ENLARGED_ORIGIN[0] + p_local[0], ENLARGED_ORIGIN[1] + p_local[1])


def restroom_walls(vc: "ViewContext", offset: tuple[float, float] = (0.0, 0.0), *, doors: bool = True) -> None:
    """Walls of the restroom group in enlarged-plan coordinates (+ offset)."""
    ox, oy = offset

    def P(x: float, y: float) -> tuple[float, float]:
        return (ox + x, oy + y)

    t = 0.4
    arch.wall(vc, P(0.5, 0.8), P(29.5, 0.8), t)
    arch.wall(vc, P(0.5, 0.8), P(0.5, 21.6), t)
    arch.wall(vc, P(29.5, 0.8), P(29.5, 21.6), t)
    arch.wall(vc, P(12.8, 0.8), P(12.8, 15.0), t)
    arch.wall(vc, P(15.2, 0.8), P(15.2, 15.0), t)
    arch.walls_with_openings(vc, P(0.5, 15.0), P(12.8, 15.0), [(2.5, 5.5)], t)
    arch.walls_with_openings(vc, P(15.2, 15.0), P(29.5, 15.0), [(8.5, 11.5)], t)
    arch.walls_with_openings(vc, P(0.5, 21.6), P(29.5, 21.6), [(4.0, 10.0)], t)
    arch.wall(vc, P(20.0, 15.0), P(20.0, 21.6), t)
    if doors:
        arch.door(vc, P(3.0, 15.0), (1, 0), (0, -1), 3.0)
        arch.door(vc, P(26.7, 15.0), (-1, 0), (0, -1), 3.0)


def background(vc: "ViewContext") -> None:
    arch.exterior(vc, 0.0, 0.0, WIDTH, DEPTH, EXT)
    arch.walls_with_openings(vc, (100.0, EXT), (100.0, DEPTH - EXT), [(39.0, 51.0)], 0.6)
    arch.walls_with_openings(vc, (40.0, 34.0), (100.0, 34.0), [(4.0, 7.0), (24.0, 27.0), (44.0, 47.0)], 0.4)
    arch.wall(vc, (60.0, EXT), (60.0, 34.0))
    arch.wall(vc, (80.0, EXT), (80.0, 34.0))
    arch.wall(vc, (40.0, EXT), (40.0, 34.0))
    arch.walls_with_openings(vc, (150.0, 90.0), (WIDTH - EXT, 90.0), [(10.0, 22.0)], 0.6)
    arch.wall(vc, (150.0, 90.0), (150.0, DEPTH - EXT), 0.6)
    arch.door(vc, (44.0, 34.0), (1, 0), (0, -1), 3.0)
    arch.door(vc, (67.0, 34.0), (-1, 0), (0, -1), 3.0)
    arch.door(vc, (84.0, 34.0), (1, 0), (0, -1), 3.0)
    arch.grid(vc, GRID_X, GRID_Y, (0.0, WIDTH), (0.0, DEPTH), over=8.0)
    if vc.opts.dimensions:
        arch.dim_string(vc, [x for _, x in GRID_X], -4.5, horizontal=True)
        arch.dim_string(vc, [y for _, y in GRID_Y], -4.5, horizontal=False)
    for at, name, num in [((50.0, 8.0), "OFFICE", "102"), ((70.0, 8.0), "OFFICE", "103"),
                          ((90.0, 8.0), "CONFERENCE", "104"), ((60.0, 84.0), "SALES", "101"),
                          ((128.0, 110.0), "WAREHOUSE", "120"), ((176.0, 112.0), "RECEIVING", "121")]:
        arch.room_tag(vc, at, name, num)
