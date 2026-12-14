"""Central configuration: encoding, boundary tiles, Mindustry constants."""
import math
import os
import numpy as np

# ---- grid encoding ---------------------------------------------------------
AIR, BELT_N, BELT_E, BELT_S, BELT_W, ROUTER, JUNCTION, POWER_NODE, SMELTER = range(9)
SRC_SAND, SRC_COAL, SINK = 9, 10, 11            # fixed boundary tiles (not mutable)
N_ROWS = int(os.environ.get('EVO_ROWS', 10))
N_COLS = int(os.environ.get('EVO_COLS', 10))
DIR_VEC = {BELT_N: (-1, 0), BELT_E: (0, 1), BELT_S: (1, 0), BELT_W: (0, -1)}  # (drow, dcol)

# Boundary conditions: inputs on the LEFT edge, outputs on the RIGHT edge.
# THROUGHPUT LIMIT: one smelter needs 3 sand/s + 1.5 coal/s but one basic belt carries only ~4.3 items/s,
# so every smelter line needs its own input belt. Each source/sink tile offers at most 3 free neighbour
# cells (= 3 belts), so the number of useful smelters is capped by how many source/sink tiles you place.
# Raise these three numbers (and N_ROWS/N_COLS) to allow more smelters:
N_SAND_SRC = int(os.environ.get('EVO_SAND_SRC', 1))
N_COAL_SRC = int(os.environ.get('EVO_COAL_SRC', 1))
N_SINKS = int(os.environ.get('EVO_SINKS', 1))


def auto_fixed_tiles():
    """sand sources in the upper half of the left edge, coal in the lower half, sinks spread on the right edge.
    (1,1,1) on 10x10 gives sand (2,0), coal (7,0), sink (5,9) -- the original layout."""
    t = {}
    for i in range(N_SAND_SRC):
        t[(int((i + 0.5) * (N_ROWS / 2) / N_SAND_SRC), 0)] = SRC_SAND
    for i in range(N_COAL_SRC):
        t[(int(N_ROWS / 2 + (i + 0.5) * (N_ROWS / 2) / N_COAL_SRC), 0)] = SRC_COAL
    for i in range(N_SINKS):
        t[(int((i + 0.5) * N_ROWS / N_SINKS), N_COLS - 1)] = SINK
    return t


FIXED_TILES = auto_fixed_tiles()      # or write your own dict: {(row, col): SRC_SAND / SRC_COAL / SINK}

# Seeder cap (initial population only; evolution itself has no cap). NOTE the real ceiling is geometry:
# every independent smelter line needs its own free cell next to a sand source, a coal source AND a sink,
# and each boundary tile has only 3 free neighbours -> max 3 parallel lines with one tile each.
# More lines: add more source/sink tiles to FIXED_TILES (e.g. a second sand source at (1,0)).
MAX_SEED_SMELTERS = int(os.environ.get('EVO_MAX_SEED_SMELTERS', 6))

def fixed_grid():
    g = np.zeros((N_ROWS, N_COLS), np.int8)
    for (r, c), v in FIXED_TILES.items():
        g[r, c] = v
    return g

def fixed_mask():
    m = np.zeros((N_ROWS, N_COLS), bool)
    for (r, c) in FIXED_TILES:
        m[r, c] = True
    return m

# ---- smelter footprint (CHANGE SMELTER_SIZE HERE; everything else follows) ----
SMELTER_SIZE = int(os.environ.get('EVO_SMELTER_SIZE', 2))                                  # real Mindustry Silicon Smelter is 3x3
_lo = -((SMELTER_SIZE - 1) // 2)                  # Mindustry origin offset (even sizes extend up/right)
_hi = _lo + SMELTER_SIZE - 1
FOOT_DC = tuple(range(_lo, _hi + 1))              # column offsets from the anchor tile
FOOT_DR = tuple(range(-_hi, -_lo + 1))            # row offsets (grid rows run downward, Mindustry y runs up)

def foot_cells(r, c):
    """all grid cells covered by a smelter anchored (value 8) at (r, c)"""
    return [(r + dr, c + dc) for dr in FOOT_DR for dc in FOOT_DC]

# ---- simulation ------------------------------------------------------------
T_TICKS = int(os.environ.get('EVO_TICKS', 2000))                                   # horizon (60 ticks = 1 s)
I_SAND, I_COAL, I_SIL = 0, 1, 2                  # item ids inside the simulator
T_SRC, T_PROC, T_ROUTER, T_SINK, T_DELAY = 1, 2, 3, 4, 5   # node types

# Mindustry numbers (v7 source): basic conveyor speed 0.03 tile/tick, item spacing 0.4,
# capacity 3 items/tile  ->  ~33 ticks per tile, ~4.2 items/s max throughput.
# Conveyor type: switch with  EVO_CONVEYOR=titanium  (PowerShell: $env:EVO_CONVEYOR="titanium")  or  run_ea.py --conveyor titanium
#   cap  = items per tile            rate = max throughput in items/s     tiles_per_tick = travel speed
#   cost = unit sum of the real build cost (copper+lead+titanium etc.), NOT weighted by how rare the material is
#   rule = input rule: 'any' = accepts from back and sides
#          'armored' = only accepts from other conveyors, or from any block directly behind it
#          'stack'   = plastanium: only the first tile of a run accepts input (back or sides); later tiles only from behind
#          (stack batches are approximated as a fast, high-capacity belt; one-item-type-per-batch is NOT modelled)
CONVEYOR_TYPES = {
    'basic':      dict(name='conveyor',            tiles_per_tick=0.03,     cap=3,  rate=4.2, cost=1, rule='any'),
    'titanium':   dict(name='titanium-conveyor',   tiles_per_tick=0.08,     cap=3,  rate=10,  cost=3, rule='any'),
    'armored':    dict(name='armored-conveyor',    tiles_per_tick=0.08,     cap=3,  rate=10,  cost=3, rule='armored'),
    'plastanium': dict(name='plastanium-conveyor', tiles_per_tick=4.0 / 60, cap=10, rate=40,  cost=3, rule='stack'),
}
CONVEYOR_TYPE = os.environ.get('EVO_CONVEYOR', 'basic')
_cv = CONVEYOR_TYPES[CONVEYOR_TYPE]
CONVEYOR_NAME, CONVEYOR_RULE = _cv['name'], _cv['rule']
BELT_TICKS_PER_TILE = 1.0 / _cv['tiles_per_tick']
SEED_TAP_PROB = float(os.environ.get('EVO_SEED_TAP_PROB', 0.5))        # chance an extra smelter taps an existing belt with a router instead of using its own belts
BELT_CAP_PER_TILE = _cv['cap']
BELT_MIN_GAP = max(1, round(60.0 / _cv['rate']))       # ticks between item entries (ints: 40/s plastanium -> 2 ticks = 30/s)
JUNCTION_DELAY, JUNCTION_CAP, JUNCTION_GAP = 26, 6, 4
ROUTER_DELAY = 8
# Silicon Smelter: 1 coal + 2 sand -> 1 silicon / 40 ticks, 3x3, item capacity 10, power infinite
SMELTER_CRAFT_TICKS = 40
SMELTER_NEED_SAND, SMELTER_NEED_COAL = 2, 1
PROC_CAP = 10
PROC_DUMP_INTERVAL = 5
SOURCE_INTERVAL = 4                              # item-source emits faster than a belt can carry

# material cost (copper+lead): conveyor 1, junction 2, router 3, power node 1+3, smelter 30+25
COST = np.array([0, _cv['cost'], _cv['cost'], _cv['cost'], _cv['cost'], 3, 2, 4, 55, 0, 0, 0], np.int32)
