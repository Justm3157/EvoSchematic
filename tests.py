"""Sanity tests + benchmark.  python tests.py"""
import time, random
import numpy as np
from config import *
from compiler import compile_grid
from fitness import evaluate
from msch_io import grid_to_msch, grid_to_msch_bytes, msch_to_grid
from seeding import random_layout
from operators import crossover, point_mutation, shift_mutation


def handmade():
    g = fixed_grid()
    g[5, 5] = SMELTER
    for c in range(1, 5): g[2, c] = BELT_E
    g[2, 5] = BELT_S; g[3, 5] = BELT_S                     # sand -> smelter top
    for c in range(1, 4): g[7, c] = BELT_E
    g[7, 4] = BELT_N                                       # coal -> smelter bottom
    g[5, 7] = BELT_E; g[5, 8] = BELT_E                     # smelter -> sink
    return g


if SMELTER_SIZE != 3:
    print('NOTE: hand-built layout test assumes SMELTER_SIZE = 3 -> skipped')
    g = random_layout(random.Random(0), 1)
else:
    g = handmade()
gr = compile_grid(g)
if SMELTER_SIZE == 3:
    assert gr['n_nodes'] == 9 and gr['p2'] == 0 and gr['p3'] == 0
fit, ok, info = evaluate(g)
print("handmade:", fit, info)
assert ok and info['out'] > 0

assert (msch_to_grid(grid_to_msch(g)) == g).all(), "msch round trip"

assert grid_to_msch_bytes(g)[:4] == b'msch' and (msch_to_grid(grid_to_msch_bytes(g)) == g).all(), 'binary file header'

bad = g.copy(); bad[(bad >= 1) & (bad <= 4)] = AIR         # remove all belts -> nothing can be produced
assert not evaluate(bad)[1], "zero output must be rejected"
ov = g.copy(); cr, cc = [tuple(map(int, x)) for x in zip(*((g == SMELTER).nonzero()))][0]
ov[[x for x in foot_cells(cr, cc) if x != (cr, cc)][0]] = BELT_E   # belt inside smelter footprint
assert compile_grid(ov)['p3'] == 1

rng = random.Random(1)
for _ in range(20):
    s = random_layout(rng); assert evaluate(s)[1]
a, b = random_layout(rng), random_layout(rng)
for op in (lambda: crossover(a, b, rng)[0], lambda: point_mutation(a, rng), lambda: shift_mutation(a, rng)):
    for _ in range(200):
        x = op(); assert x.shape == a.shape and all(x[p] == v for p, v in FIXED_TILES.items())

pop = [random_layout(rng) for _ in range(200)]
t = time.time()
for x in pop: evaluate(x)
print(f"eval speed: {len(pop) / (time.time() - t):.0f} layouts/s (single core)")
print("ALL TESTS PASSED")
