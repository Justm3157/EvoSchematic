"""NSGA-II (DEAP) over 10x10 Mindustry grids.   python run_ea.py --pop 120 --gens 80 --workers 4"""
import argparse, json, os, random, copy, sys, time


def _apply_env_from_argv():
    """Apply CLI overrides to EVO_* env vars before importing config (and worker spawn)."""
    mapping = {
        "--conveyor": "EVO_CONVEYOR",
        "--rows": "EVO_ROWS",
        "--cols": "EVO_COLS",
        "--sand-src": "EVO_SAND_SRC",
        "--coal-src": "EVO_COAL_SRC",
        "--sinks": "EVO_SINKS",
        "--smelter-size": "EVO_SMELTER_SIZE",
        "--ticks": "EVO_TICKS",
        "--max-seed-smelters": "EVO_MAX_SEED_SMELTERS",
        "--seed-tap-prob": "EVO_SEED_TAP_PROB",
    }
    argv = sys.argv[1:]
    for i, tok in enumerate(argv):
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k in mapping:
                os.environ[mapping[k]] = v
        elif tok in mapping and i + 1 < len(argv):
            os.environ[mapping[tok]] = argv[i + 1]


_apply_env_from_argv()
import multiprocessing as mp
import numpy as np
from deap import base, creator, tools
from config import *
from fitness import evaluate
from operators import crossover, point_mutation, shift_mutation
from seeding import random_layout
from msch_io import grid_to_msch, grid_to_msch_bytes
from preview import draw

if not hasattr(creator, "FitnessMin"):
    creator.create("FitnessMin", base.Fitness, weights=(-1.0, -1.0, -1.0))


class Ind:
    def __init__(self, grid):
        self.grid = grid
        self.fitness = creator.FitnessMin()
        self.feasible, self.info = False, {}


def _eval(grid):
    return evaluate(grid)


def evaluate_pop(pmap, inds):
    todo = [i for i in inds if not i.fitness.valid]
    for ind, (fit, ok, info) in zip(todo, pmap(_eval, [i.grid for i in todo])):
        ind.fitness.values, ind.feasible, ind.info = fit, ok, info


def vary(parents, rng, p_cx, p_pm, p_shift):
    kids = [Ind(p.grid.copy()) for p in parents]
    for a, b in zip(kids[::2], kids[1::2]):
        if rng.random() < p_cx:
            a.grid, b.grid = crossover(a.grid, b.grid, rng)
    for k in kids:
        if rng.random() < p_pm:
            k.grid = point_mutation(k.grid, rng)
        if rng.random() < p_shift:
            k.grid = shift_mutation(k.grid, rng)
    return kids


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pop", type=int, default=120); ap.add_argument("--gens", type=int, default=80)
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="out")
    ap.add_argument("--conveyor", choices=["basic", "titanium", "armored", "plastanium"], default=CONVEYOR_TYPE, help="conveyor type")
    ap.add_argument("--rows", type=int, default=N_ROWS, help="grid rows")
    ap.add_argument("--cols", type=int, default=N_COLS, help="grid columns")
    ap.add_argument("--sand-src", type=int, default=N_SAND_SRC, help="number of sand sources")
    ap.add_argument("--coal-src", type=int, default=N_COAL_SRC, help="number of coal sources")
    ap.add_argument("--sinks", type=int, default=N_SINKS, help="number of void sinks")
    ap.add_argument("--smelter-size", type=int, default=SMELTER_SIZE, help="smelter footprint side length")
    ap.add_argument("--ticks", type=int, default=T_TICKS, help="simulation horizon in ticks")
    ap.add_argument("--max-seed-smelters", type=int, default=MAX_SEED_SMELTERS, help="max smelters in initial seeds")
    ap.add_argument("--seed-tap-prob", type=float, default=SEED_TAP_PROB, help="probability extra seeded smelters tap belts")
    ap.add_argument("--cx", type=float, default=0.7, help="crossover probability per pair")
    ap.add_argument("--pm", type=float, default=0.9, help="point-mutation probability per child")
    ap.add_argument("--shift", type=float, default=0.3, help="shift-mutation probability per child")
    a = ap.parse_args(argv)
    assert a.pop >= 4 and a.pop % 4 == 0, "--pop must be a multiple of 4 (tournament selection)"
    assert a.workers >= 1, "--workers must be >= 1"
    assert N_ROWS >= max(5, SMELTER_SIZE + 2) and N_COLS >= max(5, SMELTER_SIZE + 2), "grid too small for smelter size"
    os.makedirs(a.out, exist_ok=True)
    rng = random.Random(a.seed)
    evaluate(fixed_grid())                                  # trigger numba compile before forking workers
    pool = mp.Pool(a.workers) if a.workers > 1 else None
    pmap = (lambda f, xs: pool.map(f, xs, chunksize=8)) if pool else (lambda f, xs: list(map(f, xs)))

    pop = []
    while len(pop) < a.pop:                                 # seeds must actually produce silicon
        g = random_layout(rng)
        if evaluate(g)[1]:
            pop.append(Ind(g))
    evaluate_pop(pmap, pop)
    pop = tools.selNSGA2(pop, len(pop))
    front = tools.ParetoFront(similar=lambda x, y: np.array_equal(x.grid, y.grid))
    t0 = time.time()
    try:
        for gen in range(1, a.gens + 1):
            parents = tools.selTournamentDCD(pop, len(pop))
            kids = vary(parents, rng, a.cx, a.pm, a.shift)
            evaluate_pop(pmap, kids)
            pop = tools.selNSGA2(pop + kids, a.pop)
            front.update([i for i in pop if i.feasible])
            feas = [i for i in pop if i.feasible]
            if (gen % 5 == 0 or gen == 1 or gen == a.gens) and feas:
                print(f"gen {gen:3d} | feasible {len(feas):3d}/{len(pop)} | best out {max(i.info['out'] for i in feas):3d}"
                      f" | min cost {min(i.info['cost'] for i in feas):3d} | min area {min(i.info['area'] for i in feas):3d}"
                      f" | front {len(front)} | {time.time() - t0:.0f}s", flush=True)
    finally:
        if pool:
            pool.close()
            pool.join()

    members = sorted(front, key=lambda i: (-i.info['out'], i.info['cost']))
    picks = {"max_throughput": members[0],
             "min_cost": min(members, key=lambda i: (i.info['cost'], -i.info['out'])),
             "min_footprint": min(members, key=lambda i: (i.info['area'], -i.info['out']))}
    out = os.path.abspath(a.out)
    with open(os.path.join(out, "pareto_front.json"), "w", encoding="utf-8") as f:
        json.dump([dict(info=m.info, grid=m.grid.tolist(), msch=grid_to_msch(m.grid)) for m in members], f)
    meta = dict(
        rows=N_ROWS, cols=N_COLS, smelter_size=SMELTER_SIZE, conveyor=CONVEYOR_TYPE, ticks=T_TICKS,
        pop=a.pop, gens=a.gens, workers=a.workers, seed=a.seed, cx=a.cx, pm=a.pm, shift=a.shift,
        sand_src=N_SAND_SRC, coal_src=N_COAL_SRC, sinks=N_SINKS,
        max_seed_smelters=MAX_SEED_SMELTERS, seed_tap_prob=SEED_TAP_PROB,
        timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    with open(os.path.join(out, "run_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    for name, ind in picks.items():
        with open(os.path.join(out, f"{name}.msch"), "wb") as f:
            f.write(grid_to_msch_bytes(ind.grid, f"EvoSchematic {name}"))  # Import from file
        with open(os.path.join(out, f"{name}.txt"), "w", encoding="utf-8") as f:
            f.write(grid_to_msch(ind.grid, f"EvoSchematic {name}"))        # Import from clipboard
    for name, ind in picks.items():                          # previews last: optional, must never kill a run
        try:
            draw(ind.grid, os.path.join(out, f"{name}.png"),
                 f"{name}: {ind.info['out']} Si/{T_TICKS} ticks, cost {ind.info['cost']}, area {ind.info['area']}")
        except OSError as e:
            print(f"warning: could not save preview {name}.png ({e}); the .msch/.txt files are fine")
    print(f"\nPareto front: {len(members)} layouts -> {a.out}/", flush=True)


if __name__ == "__main__":
    main()
