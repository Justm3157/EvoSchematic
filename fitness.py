"""Objectives (all minimised) + penalties. Zero-output layouts are hard-rejected."""
import numpy as np
from config import *
from compiler import compile_grid
from simulator import simulate, ST_OUT, ST_LEAK, ST_EMIT, ST_CRAFT, ST_SAND_IN, ST_COAL_IN

_FIXED = fixed_mask()
REJECT_BASE = 1000.0


def footprint_area(grid):
    m = (grid != AIR) & ~_FIXED
    for r, c in zip(*np.nonzero(grid == SMELTER)):
        for x, y in foot_cells(int(r), int(c)):
            if 0 <= x < m.shape[0] and 0 <= y < m.shape[1]:
                m[x, y] = True
    if not m.any():
        return 0
    rows, cols = np.nonzero(m)
    return int((rows.max() - rows.min() + 1) * (cols.max() - cols.min() + 1))


def material_cost(grid):
    return int(COST[np.clip(grid, 0, len(COST) - 1)].sum())


def evaluate(grid):
    """returns (fitness_tuple, feasible, info)"""
    g = compile_grid(grid)
    st = simulate(g)
    out = int(st[ST_OUT])
    area, cost = footprint_area(grid), material_cost(grid)
    P1 = st[ST_LEAK] / max(1, st[ST_EMIT])           # raw items wasted into the sink
    P2, P3 = g['p2'], g['p3']                         # dead-end belt tiles, invalid placements
    pen = P1 + 0.1 * P2 + 0.5 * P3
    info = dict(out=out, area=area, cost=cost, P1=float(P1), P2=P2, P3=P3, crafts=int(st[ST_CRAFT]))
    if out == 0:                                      # hard reject, graded so evolution can climb
        prog = min(1.0, (min(st[ST_SAND_IN] / 2.0, st[ST_COAL_IN]) + 5 * st[ST_CRAFT]) / 30.0)
        return (2.0 - prog, REJECT_BASE + area, REJECT_BASE + cost), False, info
    f1 = 1.0 / (1.0 + out) + 0.05 * pen
    return (f1, area + 3.0 * pen, cost + 10.0 * pen), True, info
