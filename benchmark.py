"""Fair benchmark: NSGA-II (run_ea.py) vs MAP-Elites (run_map_elites.py).

Both algorithms receive the same evaluation budget (pop * (gens + 1)) and the
same grid/factory scenario. Hypervolume is computed on feasible (f1, area, cost)
points, min-max normalised with one shared reference point per scenario.

    python benchmark.py --pop 120 --gens 80 --seeds 0 1 2 3 4
    python benchmark.py --pop 120 --gens 80 --conveyors basic titanium --workers 8
"""
import argparse, csv, json, os, re, statistics as stats, subprocess, sys, time

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
GEN_RE = re.compile(r"gen\s+(\d+)\s*\|.*?best out\s+(\d+)")
EVAL_RE = re.compile(r"eval\s+(\d+)\s*\|\s*archive\s+\d+\s*\|\s*best out\s+(\d+)")
REF = (1.1, 1.1, 1.1)


def _fitness(info):
    pen = info.get("P1", 0.0) + 0.1 * info.get("P2", 0) + 0.5 * info.get("P3", 0)
    out = info["out"]
    if out == 0:
        return (2.0, 1000.0 + info["area"], 1000.0 + info["cost"])
    return (1.0 / (1.0 + out) + 0.05 * pen, info["area"] + 3.0 * pen, info["cost"] + 10.0 * pen)


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _parse_anytime(algo, stdout, pop):
    rows = []
    if algo == "map_elites":
        for evals, out in EVAL_RE.findall(stdout):
            rows.append((int(evals), int(out)))
    else:
        for gen, out in GEN_RE.findall(stdout):
            rows.append((pop * (int(gen) + 1), int(out)))
    return rows


def _run_algo(algo, out_dir, cfg):
    os.makedirs(out_dir, exist_ok=True)
    common = [
        "--rows", str(cfg["rows"]), "--cols", str(cfg["cols"]),
        "--conveyor", cfg["conveyor"], "--sand-src", str(cfg["sand_src"]),
        "--coal-src", str(cfg["coal_src"]), "--sinks", str(cfg["sinks"]),
        "--smelter-size", str(cfg["smelter_size"]), "--ticks", str(cfg["ticks"]),
        "--workers", str(cfg["workers"]), "--seed", str(cfg["seed"]), "--out", out_dir,
    ]
    if algo == "nsga2":
        script = "run_ea.py"
        args = ["--pop", str(cfg["pop"]), "--gens", str(cfg["gens"])] + common
    else:
        script = "run_map_elites.py"
        args = ["--pop", str(cfg["pop"]), "--gens", str(cfg["gens"]),
                "--budget", str(cfg["budget"])] + common
    if getattr(sys, "frozen", False):
        flag = "--run-ea" if algo == "nsga2" else "--run-me"
        cmd = [sys.executable, flag] + args
    else:
        cmd = [sys.executable, "-u", os.path.join(APP_DIR, script)] + args
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=APP_DIR, capture_output=True, text=True)
    wall_s = time.time() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"{algo} failed (exit {proc.returncode}):\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")

    members = _load(os.path.join(out_dir, "pareto_front.json"))
    meta = _load(os.path.join(out_dir, "run_meta.json"))
    feasible = [m for m in members if m["info"]["out"] > 0]
    points = [_fitness(m["info"]) for m in feasible]
    anytime = _parse_anytime(algo, proc.stdout, cfg["pop"])
    with open(os.path.join(out_dir, "anytime.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["evals", "best_out"])
        w.writerows(anytime)
    return dict(
        algorithm=algo, members=members, feasible=len(feasible), points=points,
        best_out=max((m["info"]["out"] for m in feasible), default=0),
        min_cost=min((m["info"]["cost"] for m in feasible), default=0),
        min_area=min((m["info"]["area"] for m in feasible), default=0),
        front=len(feasible), evals=int(meta.get("evals", cfg["budget"])),
        elapsed_s=wall_s,
    )


def _normalise(points, lo, hi):
    span = [max(1e-9, hi[k] - lo[k]) for k in range(3)]
    return [tuple((p[k] - lo[k]) / span[k] for k in range(3)) for p in points]


def _hv(points):
    if not points:
        return 0.0
    from moocore import hypervolume
    import numpy as np
    return float(hypervolume(np.asarray(points), np.asarray(REF), maximise=False))


def _ms(values):
    values = list(values)
    if not values:
        return "0.000"
    m = stats.mean(values)
    s = stats.pstdev(values) if len(values) > 1 else 0.0
    return f"{m:.3f}±{s:.3f}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pop", type=int, default=120)
    ap.add_argument("--gens", type=int, default=80)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2, 3, 4])
    ap.add_argument("--conveyors", nargs="+", default=["basic", "titanium"])
    ap.add_argument("--algorithms", nargs="+", default=["nsga2", "map_elites"], choices=["nsga2", "map_elites"])
    ap.add_argument("--rows", type=int, default=10)
    ap.add_argument("--cols", type=int, default=10)
    ap.add_argument("--sand-src", type=int, default=1)
    ap.add_argument("--coal-src", type=int, default=1)
    ap.add_argument("--sinks", type=int, default=1)
    ap.add_argument("--smelter-size", type=int, default=2)
    ap.add_argument("--ticks", type=int, default=2000)
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--out", default="bench")
    a = ap.parse_args(argv)

    budget = a.pop * (a.gens + 1)
    all_rows, summary = [], {}
    for conveyor in a.conveyors:
        scenario = f"{a.rows}x{a.cols}_{conveyor}"
        runs = []
        for seed in a.seeds:
            for algo in a.algorithms:
                cfg = dict(pop=a.pop, gens=a.gens, budget=budget, workers=a.workers, seed=seed,
                           rows=a.rows, cols=a.cols, conveyor=conveyor, sand_src=a.sand_src,
                           coal_src=a.coal_src, sinks=a.sinks, smelter_size=a.smelter_size, ticks=a.ticks)
                run_dir = os.path.join(a.out, scenario, f"{algo}_s{seed}")
                print(f"[{scenario}] {algo} seed={seed} (budget {budget})", flush=True)
                run = _run_algo(algo, run_dir, cfg)
                run["seed"] = seed
                runs.append(run)
                print(f"    out={run['best_out']} front={run['front']} evals={run['evals']} time={run['elapsed_s']:.1f}s", flush=True)

        all_points = [p for r in runs for p in r["points"]]
        lo = [min((p[k] for p in all_points), default=0.0) for k in range(3)]
        hi = [max((p[k] for p in all_points), default=1.0) for k in range(3)]
        for run in runs:
            run["hv"] = _hv(_normalise(run["points"], lo, hi))
            all_rows.append(dict(
                scenario=scenario, algorithm=run["algorithm"], seed=run["seed"],
                evals=run["evals"], hv=round(run["hv"], 6), best_out=run["best_out"],
                min_cost=run["min_cost"], min_area=run["min_area"], front=run["front"],
                elapsed_s=round(run["elapsed_s"], 3),
                evals_per_s=round(run["evals"] / max(1e-9, run["elapsed_s"]), 2),
            ))
        for algo in a.algorithms:
            group = [r for r in runs if r["algorithm"] == algo]
            summary[(scenario, algo)] = dict(
                hv=_ms(r["hv"] for r in group),
                best_out=_ms(r["best_out"] for r in group),
                front=_ms(r["front"] for r in group),
                elapsed_s=_ms(r["elapsed_s"] for r in group),
            )

    os.makedirs(a.out, exist_ok=True)
    csv_path = os.path.join(a.out, "summary.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
        w.writeheader()
        w.writerows(all_rows)

    md_path = os.path.join(a.out, "summary.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(f"# Benchmark: NSGA-II vs MAP-Elites (budget {budget} evals)\n\n")
        f.write("| Scenario | Algorithm | Hypervolume | Best out | Front size | Time (s) |\n")
        f.write("|---|---|---|---|---|---|\n")
        for (scenario, algo), s in summary.items():
            f.write(f"| {scenario} | {algo} | {s['hv']} | {s['best_out']} | {s['front']} | {s['elapsed_s']} |\n")
    print(f"\nWrote {csv_path} and {md_path}", flush=True)


if __name__ == "__main__":
    main()
