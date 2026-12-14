"""MAP-Elites (quality-diversity) over NxM Mindustry grids.

Compares against run_ea.py (NSGA-II) under an equal evaluation budget.
    python run_map_elites.py --pop 120 --gens 80 --workers 4 --out out_me
    python run_map_elites.py --budget 9720 --workers 4 --out out_me

Equal budget with NSGA-II: NSGA-II evaluates pop*(gens+1) grids.
"""
import argparse, csv, json, os, random, sys, time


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
from config import *
from fitness import evaluate
from operators import crossover, point_mutation, shift_mutation
from seeding import random_layout
from msch_io import grid_to_msch, grid_to_msch_bytes
from preview import draw


class Elite:
    __slots__ = ("grid", "fit", "info")

    def __init__(self, grid, fit, info):
        self.grid = grid
        self.fit = fit
        self.info = info


def _eval(grid):
    return evaluate(grid)


def _pen(info):
    return info["P1"] + 0.1 * info["P2"] + 0.5 * info["P3"]


def _quality(info):
    return info["out"] - 0.5 * _pen(info)


def _bin(info, na, nc, max_area, max_cost):
    ba = min(na - 1, max(0, int(info["area"] / max_area * na)))
    bc = min(nc - 1, max(0, int(info["cost"] / max_cost * nc)))
    return ba, bc


def _better(new, cur):
    qn, qc = _quality(new.info), _quality(cur.info)
    if qn != qc:
        return qn > qc
    return (new.info["cost"], new.info["area"]) < (cur.info["cost"], cur.info["area"])


def _dominates(a, b):
    return all(a.fit[k] <= b.fit[k] for k in range(3)) and any(a.fit[k] < b.fit[k] for k in range(3))


def _non_dominated(inds):
    return [x for x in inds if not any(_dominates(y, x) for y in inds if y is not x)]


def _children(elites, n, rng, p_cx, p_pm, p_shift):
    out = []
    for _ in range(n):
        p = elites[rng.randrange(len(elites))]
        child = p.grid.copy()
        if len(elites) > 1 and rng.random() < p_cx:
            q = elites[rng.randrange(len(elites))]
            child = crossover(child, q.grid, rng)[0]
        if rng.random() < p_pm:
            child = point_mutation(child, rng)
        if rng.random() < p_shift:
            child = shift_mutation(child, rng)
        out.append(child)
    return out


def _save(out, members, meta, picks):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "pareto_front.json"), "w", encoding="utf-8") as f:
        json.dump([dict(info=m.info, grid=m.grid.tolist(), msch=grid_to_msch(m.grid)) for m in members], f)
    with open(os.path.join(out, "run_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    for name, ind in picks.items():
        with open(os.path.join(out, f"{name}.msch"), "wb") as f:
            f.write(grid_to_msch_bytes(ind.grid, f"EvoSchematic {name}"))
        with open(os.path.join(out, f"{name}.txt"), "w", encoding="utf-8") as f:
            f.write(grid_to_msch(ind.grid, f"EvoSchematic {name}"))
    for name, ind in picks.items():
        try:
            draw(ind.grid, os.path.join(out, f"{name}.png"),
                 f"{name}: {ind.info['out']} Si/{T_TICKS} ticks, cost {ind.info['cost']}, area {ind.info['area']}")
        except OSError as e:
            print(f"warning: could not save preview {name}.png ({e}); the .msch/.txt files are fine")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pop", type=int, default=120, help="batch size (matches NSGA-II pop)")
    ap.add_argument("--gens", type=int, default=80, help="used only to derive an equal budget")
    ap.add_argument("--budget", type=int, default=0, help="max evaluate() calls; overrides --pop/--gens")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="out_me")
    ap.add_argument("--conveyor", choices=["basic", "titanium", "armored", "plastanium"], default=CONVEYOR_TYPE)
    ap.add_argument("--rows", type=int, default=N_ROWS)
    ap.add_argument("--cols", type=int, default=N_COLS)
    ap.add_argument("--sand-src", type=int, default=N_SAND_SRC)
    ap.add_argument("--coal-src", type=int, default=N_COAL_SRC)
    ap.add_argument("--sinks", type=int, default=N_SINKS)
    ap.add_argument("--smelter-size", type=int, default=SMELTER_SIZE)
    ap.add_argument("--ticks", type=int, default=T_TICKS)
    ap.add_argument("--max-seed-smelters", type=int, default=MAX_SEED_SMELTERS)
    ap.add_argument("--seed-tap-prob", type=float, default=SEED_TAP_PROB)
    ap.add_argument("--cx", type=float, default=0.7)
    ap.add_argument("--pm", type=float, default=0.9)
    ap.add_argument("--shift", type=float, default=0.3)
    ap.add_argument("--area-bins", type=int, default=20)
    ap.add_argument("--cost-bins", type=int, default=25)
    a = ap.parse_args(argv)

    budget = a.budget if a.budget > 0 else a.pop * (a.gens + 1)
    assert budget >= a.pop and a.workers >= 1, "budget must be >= pop and workers >= 1"
    os.makedirs(a.out, exist_ok=True)
    rng = random.Random(a.seed)
    evaluate(fixed_grid())                       # trigger numba compile before spawning workers
    pool = mp.Pool(a.workers) if a.workers > 1 else None
    pmap = (lambda f, xs: pool.map(f, xs, chunksize=8)) if pool else (lambda f, xs: list(map(f, xs)))

    max_area = max(1, N_ROWS * N_COLS)
    max_cost = max(1, 12 * max_area)
    na, nc = a.area_bins, a.cost_bins
    archive = {}
    evals = 0
    records = []
    t0 = time.time()

    def consider(grids, results):
        nonlocal evals
        for grid, (fit, ok, info) in zip(grids, results):
            evals += 1
            if not ok:
                continue
            b = _bin(info, na, nc, max_area, max_cost)
            cur = archive.get(b)
            cand = Elite(grid, fit, info)
            if cur is None or _better(cand, cur):
                archive[b] = cand

    seed_grids = []
    attempts = 0
    while len(seed_grids) < min(a.pop, budget) and attempts < a.pop * 4:
        attempts += 1
        try:
            seed_grids.append(random_layout(rng))
        except RuntimeError:
            pass
    if not seed_grids:
        raise SystemExit("could not seed a feasible layout")
    consider(seed_grids, pmap(_eval, seed_grids))
    records.append((evals, max(e.info["out"] for e in archive.values()), len(archive)))

    try:
        while evals < budget:
            n = min(a.pop, budget - evals)
            grids = _children(list(archive.values()), n, rng, a.cx, a.pm, a.shift)
            consider(grids, pmap(_eval, grids))
            best = max(e.info["out"] for e in archive.values())
            records.append((evals, best, len(archive)))
            print(f"eval {evals:6d} | archive {len(archive):3d} | best out {best:3d} | {time.time() - t0:.0f}s", flush=True)
    finally:
        if pool:
            pool.close()
            pool.join()

    members = sorted(_non_dominated(list(archive.values())), key=lambda e: (-e.info["out"], e.info["cost"]))
    picks = {"max_throughput": members[0],
             "min_cost": min(members, key=lambda e: (e.info["cost"], -e.info["out"])),
             "min_footprint": min(members, key=lambda e: (e.info["area"], -e.info["out"]))}
    elapsed = time.time() - t0
    meta = dict(
        rows=N_ROWS, cols=N_COLS, smelter_size=SMELTER_SIZE, conveyor=CONVEYOR_TYPE, ticks=T_TICKS,
        algorithm="map_elites", budget=budget, pop=a.pop, gens=a.gens, workers=a.workers, seed=a.seed,
        cx=a.cx, pm=a.pm, shift=a.shift, area_bins=na, cost_bins=nc,
        sand_src=N_SAND_SRC, coal_src=N_COAL_SRC, sinks=N_SINKS,
        max_seed_smelters=MAX_SEED_SMELTERS, seed_tap_prob=SEED_TAP_PROB,
        evals=evals, elapsed_s=round(elapsed, 3), timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    _save(a.out, members, meta, picks)
    with open(os.path.join(a.out, "convergence.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["evals", "best_out", "archive"])
        w.writerows(records)
    print(f"\nPareto front: {len(members)} layouts -> {a.out}/", flush=True)


if __name__ == "__main__":
    main()
