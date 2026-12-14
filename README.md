# EvoSchematic
NSGA-II (DEAP) evolves 10x10 Mindustry silicon-smelter factories; Numba tick simulator; exports `.msch` + PNG preview.

    pip install -r requirements.txt
    python tests.py                      # sanity tests + benchmark
    python run_ea.py --pop 120 --gens 80 --workers 4 --out out
    python run_map_elites.py --pop 120 --gens 80 --workers 4 --out out_me   # same eval budget as NSGA-II
    python benchmark.py --pop 120 --gens 80 --seeds 0 1 2 3 4               # NSGA-II vs MAP-Elites

Files: config.py (encoding, Mindustry constants, boundary tiles) | compiler.py (grid -> flat graph, belt-run collapse)
simulator.py (@njit tick loop, struct-of-arrays) | fitness.py (F1/F2/F3 + P1/P2/P3, zero output hard-rejected)
operators.py (2D crossover, point + shift mutation) | seeding.py (valid starting layouts) | msch_io.py | preview.py
run_map_elites.py (MAP-Elites quality-diversity comparison) | benchmark.py (equal-budget HV comparison)
Outputs: `NAME.msch` = binary file (Schematics > Import from file); `NAME.txt` = base64 text (Import from clipboard).
