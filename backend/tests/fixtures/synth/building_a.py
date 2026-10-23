"""Building A: a 90' x 54' retail tenant space with a restroom core (used by P1.0A and M1.0).

Model space is feet, origin at the outside face of the north-west building corner,
y pointing south (down on the sheet).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import arch

if TYPE_CHECKING:
    from .context import ViewContext

WIDTH, DEPTH = 90.0, 54.0
EXT = 0.67  # exterior wall thickness (ft)
GRID_X = [("1", 0.0), ("2", 30.0), ("3", 60.0), ("4", 90.0)]
GRID_Y = [("C", 0.0), ("B", 27.0), ("A", 54.0)]

ROOMS = [
    ((8.4, 10.6), "MENS", "128"),
    ((24.6, 10.4), "WOMENS", "127"),
    ((34.7, 8.2), "JANITOR", "136"),
    ((45.6, 7.2), "BREAK", "135"),
    ((56.0, 7.6), "OFFICE", "137"),
    ((76.0, 7.6), "STORAGE", "138"),
    ((14.0, 22.6), "CORRIDOR", "130"),
    ((58.0, 39.0), "SALES FLOOR", "100"),
    ((6.5, 47.5), "LESSONS", "121"),
    ((19.5, 47.5), "LESSONS", "122"),
    ((78.0, 45.5), "RECORDING", "111"),
]


def background(vc: "ViewContext", *, rooms: bool = True, dims: bool = True) -> None:
    """Walls, doors, column grid, dimension strings and room tags of building A."""
    arch.exterior(vc, 0.0, 0.0, WIDTH, DEPTH, EXT)
    W = arch.walls_with_openings
    W(vc, (EXT, 18.0), (50.0, 18.0), [(9.0 - EXT, 12.0 - EXT), (23.4 - EXT, 26.4 - EXT), (44.0 - EXT, 47.0 - EXT)])
    arch.wall(vc, (14.2, EXT), (14.2, 18.0))
    arch.wall(vc, (28.4, EXT), (28.4, 18.0))
    W(vc, (36.4, EXT), (36.4, 18.0), [(3.0 - EXT, 6.0 - EXT)])
    arch.wall(vc, (50.0, EXT), (50.0, 24.5))
    W(vc, (EXT, 24.5), (50.0, 24.5), [(20.0 - EXT, 26.0 - EXT)])
    arch.wall(vc, (62.0, EXT), (62.0, 18.0))
    W(vc, (50.0, 18.0), (WIDTH - EXT, 18.0), [(3.0, 6.0), (20.0, 23.0)])
    W(vc, (EXT, 40.0), (26.0, 40.0), [(4.0 - EXT, 7.0 - EXT), (17.0 - EXT, 20.0 - EXT)])
    arch.wall(vc, (13.0, 40.0), (13.0, DEPTH - EXT))
    arch.wall(vc, (26.0, 40.0), (26.0, DEPTH - EXT))
    arch.wall(vc, (66.0, 36.0), (66.0, DEPTH - EXT))
    W(vc, (66.0, 36.0), (WIDTH - EXT, 36.0), [(4.0, 7.0)])
    # toilet partitions
    for x in (4.7, 8.5, 19.5, 23.3):
        vc.mline((x, EXT), (x, 5.4), "arch", obstacle=0.25)
    # doors: hinge, direction across the opening, swing direction
    arch.door(vc, (9.0, 18.0), (1, 0), (0, -1))  # MENS
    arch.door(vc, (26.4, 18.0), (-1, 0), (0, -1))  # WOMENS
    arch.door(vc, (36.4, 6.0), (0, -1), (1, 0))  # JANITOR -> BREAK
    arch.door(vc, (47.0, 18.0), (-1, 0), (0, -1))  # BREAK
    arch.door(vc, (53.0, 18.0), (1, 0), (0, -1))  # OFFICE
    arch.door(vc, (73.0, 18.0), (-1, 0), (0, -1))  # STORAGE
    arch.door(vc, (4.0, 40.0), (1, 0), (0, 1))  # LESSONS 121
    arch.door(vc, (20.0, 40.0), (-1, 0), (0, 1))  # LESSONS 122
    arch.door(vc, (70.0, 36.0), (1, 0), (0, 1))  # RECORDING
    arch.grid(vc, GRID_X, GRID_Y, (0.0, WIDTH), (0.0, DEPTH))
    if dims and vc.opts.dimensions:
        arch.dim_string(vc, [x for _, x in GRID_X], -2.2, horizontal=True)
        arch.dim_string(vc, [y for _, y in GRID_Y], -2.2, horizontal=False)
    if rooms:
        for at, name, num in ROOMS:
            arch.room_tag(vc, at, name, num)
