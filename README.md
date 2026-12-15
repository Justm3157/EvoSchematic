# EvoSchematic

**Evolutionary blueprint generator for Mindustry silicon-smelter factories.**

EvoSchematic evolves 10×10 (configurable) Mindustry factory layouts that route sand and coal
into silicon smelters and carry the silicon to a void sink. Candidate layouts are evaluated by
a fast Numba tick simulator and optimized with **NSGA-II** (DEAP) or **MAP-Elites**
(quality-diversity). The best layouts are exported as real Mindustry schematics (`.msch` /
base64 `.txt`) plus PNG previews.

![Example layout - basic conveyor](t10_basic/max_throughput.png)

## What it does

- Encodes a factory grid (belts, routers, junctions, power nodes, smelters, sources, sinks).
- Compiles the grid to a flat directed graph (straight belt runs are collapsed into delay lines).
- Simulates item flow for 2000 ticks per candidate with a Numba `@njit` tick loop.
- Scores each layout on three objectives (all minimised):
  - `f1 = 1 / (1 + throughput) + 0.05 · penalty`
  - `f2 = footprint area + 3 · penalty`
  - `f3 = material cost + 10 · penalty`
  where `penalty = P1 + 0.1·P2 + 0.5·P3` penalises leaked items, dead-end belts and invalid smelter placements.
- Optimizes the population with either **NSGA-II** (Pareto-based) or **MAP-Elites** (quality-diversity).
- Exports the Pareto front and three presets: `max_throughput`, `min_cost`, `min_footprint`.

## Algorithms

| | NSGA-II (`run_ea.py`) | MAP-Elites (`run_map_elites.py`) |
|---|---|---|
| Population | Fixed-size population | Archive of elites over an `(area, cost)` behavior grid (20×25) |
| Selection | Non-dominated sorting + crowding distance (`selNSGA2`), crowded tournament (`selTournamentDCD`) | Uniform parent sampling; best elite per niche |
| Optimizes | All three objectives jointly | Raw throughput per niche, Pareto-filtered at the end |
| Strength | Well-spread Pareto front | Preserves stepping stones across factory sizes / costs |

Both drivers share the same encoding, compiler, simulator, fitness function, operators and
exporters, and are compared at an equal evaluation budget (`pop × (gens + 1)`).

## Example outputs

| NSGA-II – max throughput (basic conveyor) | MAP-Elites – max throughput (basic conveyor) |
|---|---|
| ![NSGA-II output](t10_basic/max_throughput.png) | ![MAP-Elites output](bench/10x10_basic/map_elites_s0/max_throughput.png) |
| ![Titanium conveyor example](t10_titanium/max_throughput.png) | |

Each run also writes `.msch`, `.txt` (clipboard) and `.png` files for `max_throughput`,
`min_cost` and `min_footprint`, plus `pareto_front.json` and `run_meta.json`.

## Installation

```bash
pip install -r requirements.txt
```

Requires Python with `numpy`, `numba`, `deap`, `matplotlib` (`moocore` is used by `benchmark.py`).

## Usage

### Desktop GUI

Run the desktop app:

```bash
python EvoSchematic.pyw
```

Or launch the packaged executable `evoschematic.exe`. The app has four tabs:

1. **NSGA-II** – configure and run the Pareto-based optimizer.
2. **MAP-Elites** – configure and run the quality-diversity optimizer.
3. **Benchmark** – run NSGA-II vs MAP-Elites at an equal evaluation budget across seeds and
   scenarios, with a live log and a summary table loaded from `summary.csv`.
4. **Blueprints** – browse the Pareto front of any run folder, inspect the grid, copy the
   Mindustry clipboard code, or save `.msch`/`.png` files.

### Command line

```bash
python tests.py                                              # sanity tests + evaluation speed
python run_ea.py --pop 120 --gens 80 --workers 4 --out out   # NSGA-II
python run_map_elites.py --pop 120 --gens 80 --workers 4 --out out_me  # MAP-Elites
python benchmark.py --pop 120 --gens 80 --seeds 0 1 2 3 4    # equal-budget comparison
```

Common options: `--rows`, `--cols`, `--conveyor {basic,titanium,armored,plastanium}`,
`--sand-src`, `--coal-src`, `--sinks`, `--smelter-size`, `--ticks`, `--seed`,
`--cx`, `--pm`, `--shift`. MAP-Elites additionally accepts `--area-bins`, `--cost-bins`
and `--budget`.

## Project structure

```
config.py            encoding, Mindustry constants, boundary tiles, conveyor types, costs
compiler.py          grid -> flat graph, belt-run collapse
simulator.py         @njit tick loop (struct-of-arrays)
fitness.py           evaluate(grid) -> (f1, f2, f3), feasibility, info
operators.py         2D crossover, point mutation, shift mutation
seeding.py           constructive valid starting layouts
msch_io.py           Mindustry .msch / base64 export + decode
preview.py           PNG blueprint preview
run_ea.py            NSGA-II driver
run_map_elites.py    MAP-Elites driver
benchmark.py         NSGA-II vs MAP-Elites equal-budget benchmark
tests.py             sanity tests
EvoSchematic.pyw     desktop GUI (NSGA-II + MAP-Elites + Benchmark + Blueprints tabs)
evoschematic.spec    PyInstaller build spec
```

## Outputs and Mindustry import

- `NAME.msch` — binary schematic file (Mindustry: **Schematics → Import from file**).
- `NAME.txt` — base64 text (Mindustry: **Import from clipboard**).
- `NAME.png` — visual preview of the layout.
- `pareto_front.json` — all non-dominated layouts with their stats and grids.

## Benchmark

`benchmark.py` runs both algorithms with the same evaluation budget and reports hypervolume,
best output, Pareto-front size and wall-clock time. See `bench/summary.md` for the latest results.
