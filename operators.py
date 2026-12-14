"""Custom 2D evolutionary operators."""
import numpy as np
from config import *

_FIXED = fixed_mask()
_W = [6, 4, 4, 4, 4, 2, 1.5, 0.5, 0.7]            # sampling weights for values 0..8


def restore_fixed(g):
    for (r, c), v in FIXED_TILES.items():
        g[r, c] = v
    return g


def crossover(a, b, rng):
    """Swap a random sub-matrix (up to 4x4) between two parents."""
    a, b = a.copy(), b.copy()
    h, w = rng.randint(2, 4), rng.randint(2, 4)
    r, c = rng.randint(0, N_ROWS - h), rng.randint(0, N_COLS - w)
    sa, sb = a[r:r + h, c:c + w].copy(), b[r:r + h, c:c + w].copy()
    a[r:r + h, c:c + w], b[r:r + h, c:c + w] = sb, sa
    return restore_fixed(a), restore_fixed(b)


def point_mutation(g, rng, n=None):
    g = g.copy()
    for _ in range(n or rng.randint(1, 3)):
        r, c = rng.randrange(N_ROWS), rng.randrange(N_COLS)
        if _FIXED[r, c]:
            continue
        v = int(g[r, c])
        if 1 <= v <= 4 and rng.random() < 0.5:
            g[r, c] = rng.choice([d for d in (1, 2, 3, 4) if d != v])      # rotate belt
        else:
            g[r, c] = rng.choices(range(9), weights=_W)[0]
    return restore_fixed(g)


def shift_mutation(g, rng, max_size=14):
    """Translate a connected cluster of blocks (smelter footprints included) by one tile."""
    occ = (g != AIR) & ~_FIXED
    for r, c in zip(*np.nonzero(g == SMELTER)):
        for x, y in foot_cells(int(r), int(c)):
            if 0 <= x < N_ROWS and 0 <= y < N_COLS:
                occ[x, y] = True
    cells = list(zip(*np.nonzero(occ)))
    if not cells:
        return g.copy()
    seed = rng.choice(cells)
    cluster, stack = {tuple(map(int, seed))}, [tuple(map(int, seed))]
    while stack and len(cluster) < max_size:
        r, c = stack.pop()
        for a, b in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            q = (r + a, c + b)
            if 0 <= q[0] < N_ROWS and 0 <= q[1] < N_COLS and occ[q] and q not in cluster:
                cluster.add(q); stack.append(q)
    dr, dc = rng.choice([(-1, 0), (1, 0), (0, -1), (0, 1)])
    new = g.copy()
    for q in cluster:
        new[q] = AIR
    for (r, c) in cluster:
        nr, nc = r + dr, c + dc
        if not (0 <= nr < N_ROWS and 0 <= nc < N_COLS) or _FIXED[nr, nc]:
            return g.copy()
        if new[nr, nc] != AIR and (nr, nc) not in cluster:
            return g.copy()
    for (r, c) in cluster:
        new[r + dr, c + dc] = g[r, c]
    return restore_fixed(new)
