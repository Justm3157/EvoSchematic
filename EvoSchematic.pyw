"""EvoSchematic Desktop UI (.pyw / .exe) — Run evolution and inspect blueprints without terminal."""
import base64
import csv
import json
import multiprocessing as mp
import os
import queue
import re
import subprocess
import sys
import threading
import time


def _get_app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = _get_app_dir()

# Tile constants matching config.py (kept local so GUI startup stays instant without numba/matplotlib)
AIR, BELT_N, BELT_E, BELT_S, BELT_W, ROUTER, JUNCTION, POWER_NODE, SMELTER = range(9)
SRC_SAND, SRC_COAL, SINK = 9, 10, 11
DIR_VEC = {BELT_N: (-1, 0), BELT_E: (0, 1), BELT_S: (1, 0), BELT_W: (0, -1)}
DIR_NAME = {BELT_N: "North (Up)", BELT_E: "East (Right)", BELT_S: "South (Down)", BELT_W: "West (Left)"}

TILE_NAMES = {
    AIR: "Empty",
    BELT_N: "Conveyor (North)",
    BELT_E: "Conveyor (East)",
    BELT_S: "Conveyor (South)",
    BELT_W: "Conveyor (West)",
    ROUTER: "Router",
    JUNCTION: "Junction",
    POWER_NODE: "Power Node",
    SMELTER: "Silicon Smelter",
    SRC_SAND: "Sand Source",
    SRC_COAL: "Coal Source",
    SINK: "Void Sink",
}

CONVEYOR_COLORS = {
    "basic": ("#9aa3ad", "#1c222b"),
    "titanium": ("#63a4d8", "#0e2238"),
    "armored": ("#6e7a8a", "#141921"),
    "plastanium": ("#6ac984", "#102819"),
}

# NSGA-II per-generation log line (run_ea.py)
GEN_RE = re.compile(
    r"gen\s+(\d+)\s*\|\s*feasible\s+(\d+)/(\d+)\s*\|\s*best out\s+(\d+)\s*\|\s*min cost\s+(\d+)\s*\|\s*min area\s+(\d+)\s*\|\s*front\s+(\d+)\s*\|\s*(\d+)s"
)
# MAP-Elites per-batch log line (run_map_elites.py)
ME_RE = re.compile(r"eval\s+(\d+)\s*\|\s*archive\s+(\d+)\s*\|\s*best out\s+(\d+)\s*\|\s*(\d+)s")
# Benchmark per-run start line (benchmark.py)
BENCH_START_RE = re.compile(r"^\[(.+?)\]\s+(\S+)\s+seed=(\d+)")

ALGO_TITLES = {"nsga2": "NSGA-II", "map_elites": "MAP-Elites", "benchmark": "Benchmark"}


def foot_origin(r, c, smelter_size):
    lo = -((smelter_size - 1) // 2)
    hi = lo + smelter_size - 1
    return r - hi, c + lo


def default_params():
    return {
        "workers": str(os.cpu_count() or 1),
        "pop": "120",
        "gens": "80",
        "rows": "10",
        "cols": "10",
        "seed": "0",
        "out": "out",
        "conveyor": "basic",
        "smelter_size": "2",
        "sand_src": "1",
        "coal_src": "1",
        "sinks": "1",
        "ticks": "2000",
        "cx": "0.7",
        "pm": "0.9",
        "shift": "0.3",
        "max_seed_smelters": "6",
        "seed_tap_prob": "0.5",
        "area_bins": "20",
        "cost_bins": "25",
    }


def launch_gui(smoke_test=False):
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    class RunPanel(ttk.Frame):
        """A complete run workspace (config + progress + log) for one algorithm."""

        def __init__(self, master, app, algorithm):
            super().__init__(master, padding=10)
            self.app = app
            self.algorithm = algorithm  # "nsga2" or "map_elites"

            self.vars = {k: tk.StringVar(value=v) for k, v in default_params().items()}
            if algorithm == "map_elites":
                self.vars["out"].set("out_me")

            self.proc = None
            self.stop_requested = False
            self.log_queue = queue.Queue()
            self.total_units = 80
            self.last_run_out = None
            self.kpi_vars = {}

            self._build()
            self.after(100, self._poll_queue)

        # ---- UI construction ------------------------------------------
        def _build(self):
            self.columnconfigure(0, weight=0)
            self.columnconfigure(1, weight=1)
            self.rowconfigure(0, weight=1)

            # Left panel: configuration inputs
            left = ttk.Frame(self)
            left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

            # Group 1: Execution & Evolution
            grp1 = ttk.LabelFrame(left, text="Execution & Population", style="Section.TLabelframe", padding=10)
            grp1.pack(fill="x", pady=(0, 8))
            self._add_field(grp1, 0, 0, "Workers", "workers", "Parallel worker processes")
            pop_label = "Population (×4)" if self.algorithm == "nsga2" else "Population (batch)"
            self._add_field(grp1, 0, 2, pop_label, "pop",
                            "Must be a multiple of 4" if self.algorithm == "nsga2" else "Offspring batch size")
            self._add_field(grp1, 1, 0, "Generations", "gens", "Budget = pop x (gens + 1)")
            self._add_field(grp1, 1, 2, "Random Seed", "seed", "RNG seed")

            ttk.Label(grp1, text="Output Folder", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=(6, 0), padx=(0, 6))
            out_row = ttk.Frame(grp1, style="Card.TFrame")
            out_row.grid(row=2, column=1, columnspan=3, sticky="ew", pady=(6, 0))
            out_row.columnconfigure(0, weight=1)
            ttk.Entry(out_row, textvariable=self.vars["out"], width=22).grid(row=0, column=0, sticky="ew")
            ttk.Button(out_row, text="Browse", command=self._browse_out).grid(row=0, column=1, padx=(6, 0))

            # Group 2: Grid & Factory
            grp2 = ttk.LabelFrame(left, text="Grid & Factory Layout", style="Section.TLabelframe", padding=10)
            grp2.pack(fill="x", pady=(0, 8))
            self._add_field(grp2, 0, 0, "Grid Rows", "rows", "Grid height (min 5)")
            self._add_field(grp2, 0, 2, "Grid Cols", "cols", "Grid width (min 5)")

            ttk.Label(grp2, text="Conveyor Type", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 6))
            conv_cb = ttk.Combobox(
                grp2, textvariable=self.vars["conveyor"],
                values=["basic", "titanium", "armored", "plastanium"], state="readonly", width=13
            )
            conv_cb.grid(row=1, column=1, sticky="ew", pady=4, padx=(0, 12))
            self._add_field(grp2, 1, 2, "Smelter Size", "smelter_size", "2 (2x2) or 3 (3x3)")

            self._add_field(grp2, 2, 0, "Sand Sources", "sand_src", "Left-top sources")
            self._add_field(grp2, 2, 2, "Coal Sources", "coal_src", "Left-bottom sources")
            self._add_field(grp2, 3, 0, "Void Sinks", "sinks", "Right-edge sinks")
            self._add_field(grp2, 3, 2, "Sim Ticks", "ticks", "60 ticks = 1 sec")

            # Group 3: Operators & Seeding
            grp3 = ttk.LabelFrame(left, text="Operators & Seeding", style="Section.TLabelframe", padding=10)
            grp3.pack(fill="x", pady=(0, 10))
            self._add_field(grp3, 0, 0, "Crossover (cx)", "cx", "0.0 - 1.0")
            self._add_field(grp3, 0, 2, "Point Mut (pm)", "pm", "0.0 - 1.0")
            self._add_field(grp3, 1, 0, "Shift Mut", "shift", "0.0 - 1.0")
            self._add_field(grp3, 1, 2, "Max Seed Smelters", "max_seed_smelters", "Initial layout cap")
            self._add_field(grp3, 2, 0, "Seed Tap Prob", "seed_tap_prob", "0.0 - 1.0")
            if self.algorithm == "map_elites":
                self._add_field(grp3, 2, 2, "Area Bins", "area_bins", "Behavior grid rows")
                self._add_field(grp3, 3, 0, "Cost Bins", "cost_bins", "Behavior grid columns")

            # Action buttons
            btns = ttk.Frame(left)
            btns.pack(fill="x", pady=(2, 0))
            run_label = "▶  Run MAP-Elites" if self.algorithm == "map_elites" else "▶  Run NSGA-II"
            self.btn_run = ttk.Button(btns, text=run_label, style="Primary.TButton", command=self.start_run)
            self.btn_run.pack(side="left", fill="x", expand=True)
            self.btn_stop = ttk.Button(btns, text="■  Stop", style="Danger.TButton", command=self.stop_run, state="disabled")
            self.btn_stop.pack(side="left", padx=(8, 0))
            self.btn_reset = ttk.Button(btns, text="Reset", command=self.reset_defaults)
            self.btn_reset.pack(side="left", padx=(8, 0))

            # Right panel: Progress, Live Metrics, Log Console
            right = ttk.Frame(self)
            right.grid(row=0, column=1, sticky="nsew")
            right.rowconfigure(2, weight=1)
            right.columnconfigure(0, weight=1)

            prog_card = ttk.LabelFrame(right, text="Run Progress", style="Section.TLabelframe", padding=12)
            prog_card.grid(row=0, column=0, sticky="ew", pady=(0, 8))
            prog_card.columnconfigure(0, weight=1)

            self.prog_text_var = tk.StringVar(
                value="Ready to run. Adjust parameters on the left and click the Run button."
            )
            ttk.Label(prog_card, textvariable=self.prog_text_var, style="Card.TLabel").grid(row=0, column=0, sticky="w")
            self.btn_view_bp = ttk.Button(prog_card, text="View Blueprints →", command=self._open_blueprints, state="disabled")
            self.btn_view_bp.grid(row=0, column=1, sticky="e", padx=(8, 0))

            self.progress_bar = ttk.Progressbar(prog_card, mode="determinate", maximum=100)
            self.progress_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))

            # Live KPIs
            kpi_frame = ttk.Frame(right)
            kpi_frame.grid(row=1, column=0, sticky="ew", pady=(0, 8))
            self.kpi_vars = {}
            if self.algorithm == "map_elites":
                kpi_spec = [
                    ("gen", "Evaluations"),
                    ("feas", "Archive"),
                    ("out", "Best Output"),
                    ("cost", "Min Cost"),
                    ("area", "Min Area"),
                    ("front", "Pareto Front"),
                ]
            else:
                kpi_spec = [
                    ("gen", "Generation"),
                    ("feas", "Feasible"),
                    ("out", "Best Output"),
                    ("cost", "Min Cost"),
                    ("area", "Min Area"),
                    ("front", "Pareto Front"),
                ]
            for idx, (key, title) in enumerate(kpi_spec):
                kpi_frame.columnconfigure(idx, weight=1)
                box = tk.Frame(kpi_frame, bg=self.app.colors["card"], highlightbackground=self.app.colors["border"], highlightthickness=1, padx=10, pady=8)
                box.grid(row=0, column=idx, sticky="ew", padx=(0 if idx == 0 else 6, 0))
                tk.Label(box, text=title, bg=self.app.colors["card"], fg=self.app.colors["muted"], font=("Segoe UI", 8)).pack(anchor="w")
                v = tk.StringVar(value="—")
                self.kpi_vars[key] = v
                tk.Label(box, textvariable=v, bg=self.app.colors["card"], fg=self.app.colors["fg"], font=("Segoe UI", 12, "bold")).pack(anchor="w")

            # Live Log Console
            log_card = ttk.LabelFrame(right, text="Live Log", style="Section.TLabelframe", padding=8)
            log_card.grid(row=2, column=0, sticky="nsew")
            log_card.rowconfigure(0, weight=1)
            log_card.columnconfigure(0, weight=1)

            self.log_text = tk.Text(
                log_card, bg=self.app.colors["input_bg"], fg="#cbd5e1", insertbackground=self.app.colors["fg"],
                font=("Consolas", 9), wrap="word", relief="flat", state="disabled", padx=8, pady=8
            )
            self.log_text.grid(row=0, column=0, sticky="nsew")
            log_sb = ttk.Scrollbar(log_card, orient="vertical", command=self.log_text.yview)
            log_sb.grid(row=0, column=1, sticky="ns")
            self.log_text.configure(yscrollcommand=log_sb.set)

        def _add_field(self, parent, row, col, label, key, hint=""):
            ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=col, sticky="w", pady=4, padx=(0, 6))
            ent = ttk.Entry(parent, textvariable=self.vars[key], width=14)
            ent.grid(row=row, column=col + 1, sticky="ew", pady=4, padx=(0, 12 if col == 0 else 0))
            if hint:
                ent.bind("<FocusIn>", lambda _e, h=hint, l=label: self._hint(f"{l}: {h}"))

        def _hint(self, text):
            if self.proc is None:
                self.prog_text_var.set(text)

        # ---- Run logic ------------------------------------------------
        def _browse_out(self):
            d = filedialog.askdirectory(initialdir=APP_DIR, title="Select Output Folder")
            if d:
                self.vars["out"].set(d)

        def reset_defaults(self):
            for k, v in default_params().items():
                if k in self.vars:
                    self.vars[k].set(v)
            if self.algorithm == "map_elites":
                self.vars["out"].set("out_me")
            self.prog_text_var.set("Defaults restored.")

        def _validate_params(self):
            def get_int(k, lo, hi=None):
                try:
                    v = int(self.vars[k].get().strip())
                except ValueError:
                    raise ValueError(f"{k} must be an integer.")
                if v < lo or (hi is not None and v > hi):
                    raise ValueError(f"{k} must be between {lo} and {hi if hi is not None else '∞'}.")
                return v

            def get_float(k, lo, hi):
                try:
                    v = float(self.vars[k].get().strip())
                except ValueError:
                    raise ValueError(f"{k} must be a number.")
                if v < lo or v > hi:
                    raise ValueError(f"{k} must be between {lo} and {hi}.")
                return v

            workers = get_int("workers", 1, 128)
            pop = get_int("pop", 4, 5000)
            if self.algorithm == "nsga2" and pop % 4 != 0:
                raise ValueError("Population must be a multiple of 4 (tournament selection).")
            gens = get_int("gens", 1, 10000)
            rows = get_int("rows", 5, 60)
            cols = get_int("cols", 5, 60)
            seed = get_int("seed", -999999999, 999999999)
            smelter_size = get_int("smelter_size", 2, 5)
            if rows < smelter_size + 2 or cols < smelter_size + 2:
                raise ValueError(f"Grid ({rows}x{cols}) is too small for smelter size {smelter_size}.")
            sand_src = get_int("sand_src", 1, max(1, rows // 2))
            coal_src = get_int("coal_src", 1, max(1, rows - rows // 2))
            sinks = get_int("sinks", 1, rows)
            ticks = get_int("ticks", 100, 100000)
            max_seed_smelters = get_int("max_seed_smelters", 1, 50)
            cx = get_float("cx", 0.0, 1.0)
            pm = get_float("pm", 0.0, 1.0)
            shift = get_float("shift", 0.0, 1.0)
            seed_tap_prob = get_float("seed_tap_prob", 0.0, 1.0)
            conveyor = self.vars["conveyor"].get().strip()
            if conveyor not in CONVEYOR_COLORS:
                raise ValueError("Invalid conveyor type.")
            out = self.vars["out"].get().strip()
            if not out:
                raise ValueError("Output folder cannot be empty.")
            out_abs = out if os.path.isabs(out) else os.path.join(APP_DIR, out)

            params = {
                "workers": workers, "pop": pop, "gens": gens, "rows": rows, "cols": cols,
                "seed": seed, "out": out_abs, "out_display": out, "conveyor": conveyor,
                "smelter_size": smelter_size, "sand_src": sand_src, "coal_src": coal_src,
                "sinks": sinks, "ticks": ticks, "cx": cx, "pm": pm, "shift": shift,
                "max_seed_smelters": max_seed_smelters, "seed_tap_prob": seed_tap_prob,
            }
            if self.algorithm == "map_elites":
                params["area_bins"] = get_int("area_bins", 1, 200)
                params["cost_bins"] = get_int("cost_bins", 1, 200)
            return params

        def start_run(self):
            if self.proc is not None:
                return
            if self.app.active_panel is not None and self.app.active_panel is not self:
                messagebox.showwarning(
                    "Run in Progress",
                    f"A {ALGO_TITLES[self.app.active_panel.algorithm]} run is already in progress. Stop it first.",
                    parent=self,
                )
                return
            try:
                p = self._validate_params()
            except ValueError as e:
                messagebox.showerror("Invalid Parameters", str(e), parent=self)
                return

            if self.algorithm == "map_elites":
                self.total_units = p["pop"] * (p["gens"] + 1)
            else:
                self.total_units = p["gens"]

            self.app.active_panel = self
            self.stop_requested = False
            self.last_run_out = p["out"]
            self.progress_bar.configure(maximum=self.total_units, value=0)
            self.prog_text_var.set(
                f"Starting {ALGO_TITLES[self.algorithm]} ({p['rows']}x{p['cols']}, {p['conveyor']}, "
                f"pop={p['pop']}, workers={p['workers']})..."
            )
            self.app._set_status("Running", "#f59e0b", "#11141a")
            self.btn_run.configure(state="disabled")
            self.btn_stop.configure(state="normal")
            self.btn_view_bp.configure(state="disabled")
            for k, v in self.kpi_vars.items():
                v.set("0" if k == "gen" else "—")
            self._clear_log()

            args = [
                "--workers", str(p["workers"]),
                "--pop", str(p["pop"]),
                "--gens", str(p["gens"]),
                "--rows", str(p["rows"]),
                "--cols", str(p["cols"]),
                "--seed", str(p["seed"]),
                "--out", p["out"],
                "--conveyor", p["conveyor"],
                "--smelter-size", str(p["smelter_size"]),
                "--sand-src", str(p["sand_src"]),
                "--coal-src", str(p["coal_src"]),
                "--sinks", str(p["sinks"]),
                "--ticks", str(p["ticks"]),
                "--cx", str(p["cx"]),
                "--pm", str(p["pm"]),
                "--shift", str(p["shift"]),
                "--max-seed-smelters", str(p["max_seed_smelters"]),
                "--seed-tap-prob", str(p["seed_tap_prob"]),
            ]
            if self.algorithm == "map_elites":
                args += ["--area-bins", str(p["area_bins"]), "--cost-bins", str(p["cost_bins"])]
                script, flag = "run_map_elites.py", "--run-me"
            else:
                script, flag = "run_ea.py", "--run-ea"

            if getattr(sys, "frozen", False):
                cmd = [sys.executable, flag] + args
            else:
                cmd = [sys.executable, "-u", os.path.join(APP_DIR, script)] + args

            self._append_log(f"Running: {' '.join(cmd)}\n")
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            kwargs = {
                "cwd": APP_DIR,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "bufsize": 1,
                "env": env,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            try:
                self.proc = subprocess.Popen(cmd, **kwargs)
            except Exception as e:
                self.proc = None
                self.app.active_panel = None
                self.app._set_status("Failed", "#7f1d1d", "#fecaca")
                self.btn_run.configure(state="normal")
                self.btn_stop.configure(state="disabled")
                messagebox.showerror("Launch Failed", str(e), parent=self)
                return

            threading.Thread(target=self._reader_thread, args=(self.proc,), daemon=True).start()

        def _reader_thread(self, proc):
            try:
                for line in proc.stdout:
                    self.log_queue.put(("line", line))
            except Exception as e:
                self.log_queue.put(("line", f"[reader error] {e}\n"))
            rc = proc.wait()
            self.log_queue.put(("done", rc))

        def _poll_queue(self):
            try:
                while True:
                    kind, payload = self.log_queue.get_nowait()
                    if kind == "line":
                        self._append_log(payload)
                        if self.algorithm == "map_elites":
                            m = ME_RE.search(payload)
                            if m:
                                evals, archive, out, sec = m.groups()
                                e = int(evals)
                                self.progress_bar.configure(value=min(e, self.total_units))
                                self.prog_text_var.set(
                                    f"Eval {e} / {self.total_units}  (archive {archive} niches, {sec}s elapsed)"
                                )
                                self.app._set_status(f"Running {e}/{self.total_units}", "#f59e0b", "#11141a")
                                self.kpi_vars["gen"].set(f"{e}/{self.total_units}")
                                self.kpi_vars["feas"].set(archive)
                                self.kpi_vars["out"].set(f"{out} Si")
                        else:
                            m = GEN_RE.search(payload)
                            if m:
                                gen, feas, pop, out, cost, area, front, sec = m.groups()
                                g_num = int(gen)
                                self.progress_bar.configure(value=min(g_num, self.total_units))
                                self.prog_text_var.set(f"Generation {g_num} / {self.total_units}  ({sec}s elapsed)")
                                self.app._set_status(f"Running {g_num}/{self.total_units}", "#f59e0b", "#11141a")
                                self.kpi_vars["gen"].set(f"{g_num}/{self.total_units}")
                                self.kpi_vars["feas"].set(f"{feas}/{pop}")
                                self.kpi_vars["out"].set(f"{out} Si")
                                self.kpi_vars["cost"].set(cost)
                                self.kpi_vars["area"].set(area)
                                self.kpi_vars["front"].set(front)
                    elif kind == "done":
                        self._on_run_finished(payload)
            except queue.Empty:
                pass
            try:
                self.after(100, self._poll_queue)
            except tk.TclError:
                pass

        def _on_run_finished(self, rc):
            self.proc = None
            self.app.active_panel = None
            self.btn_run.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            if self.stop_requested:
                self.app._set_status("Stopped", "#475569", "#e2e8f0")
                self.prog_text_var.set("Run stopped by user.")
                self._append_log("\n--- Run stopped by user ---\n")
            elif rc == 0:
                self.progress_bar.configure(value=self.total_units)
                self.app._set_status("Completed", "#065f46", "#a7f3d0")
                self.prog_text_var.set(f"Done! Blueprints saved to {self.last_run_out}")
                self.btn_view_bp.configure(state="normal")
                self.app.refresh_folders(select_folder=self.last_run_out)
            else:
                self.app._set_status(f"Failed ({rc})", "#7f1d1d", "#fecaca")
                self.prog_text_var.set(f"Run exited with code {rc}. Check the log below.")

        def stop_run(self):
            if self.proc is None:
                return
            self.stop_requested = True
            self.btn_stop.configure(state="disabled")
            self.prog_text_var.set("Stopping evolution...")
            try:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    self.proc.terminate()
            except Exception:
                pass

        def _open_blueprints(self):
            self.app._open_blueprints(self.last_run_out)

        def _clear_log(self):
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

        def _append_log(self, s):
            self.log_text.configure(state="normal")
            self.log_text.insert("end", s)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

    class BenchmarkPanel(ttk.Frame):
        """Run benchmark.py (NSGA-II vs MAP-Elites) and show the summary table."""

        def __init__(self, master, app):
            super().__init__(master, padding=10)
            self.app = app
            self.algorithm = "benchmark"
            self.proc = None
            self.stop_requested = False
            self.log_queue = queue.Queue()
            self.total_runs = 1
            self.runs_started = 0
            self.last_out = None
            self.vars = {
                k: tk.StringVar(value=v)
                for k, v in {
                    "workers": str(os.cpu_count() or 1),
                    "pop": "40",
                    "gens": "20",
                    "seeds": "0 1 2 3",
                    "conveyors": "basic titanium",
                    "rows": "10",
                    "cols": "10",
                    "sand_src": "1",
                    "coal_src": "1",
                    "sinks": "1",
                    "smelter_size": "2",
                    "ticks": "2000",
                    "out": "bench",
                }.items()
            }
            self.algo_vars = {
                "nsga2": tk.BooleanVar(value=True),
                "map_elites": tk.BooleanVar(value=True),
            }
            self._build()
            self.after(100, self._poll_queue)

        def _build(self):
            self.columnconfigure(0, weight=0)
            self.columnconfigure(1, weight=1)
            self.rowconfigure(0, weight=1)

            left = ttk.Frame(self)
            left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

            grp1 = ttk.LabelFrame(left, text="Benchmark Scope", style="Section.TLabelframe", padding=10)
            grp1.pack(fill="x", pady=(0, 8))
            self._add_field(grp1, 0, 0, "Workers", "workers", "Parallel worker processes")
            self._add_field(grp1, 0, 2, "Population", "pop", "Population / batch size")
            self._add_field(grp1, 1, 0, "Generations", "gens", "Budget = pop x (gens + 1)")
            ttk.Label(grp1, text="Seeds", style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 6))
            ttk.Entry(grp1, textvariable=self.vars["seeds"], width=20).grid(row=2, column=1, columnspan=3, sticky="ew", pady=4)
            ttk.Label(grp1, text="Conveyors", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 6))
            ttk.Entry(grp1, textvariable=self.vars["conveyors"], width=20).grid(row=3, column=1, columnspan=3, sticky="ew", pady=4)
            ttk.Label(grp1, text="space-separated: basic titanium armored plastanium", style="Card.TLabel", font=("Segoe UI", 8)).grid(row=4, column=0, columnspan=4, sticky="w")

            grp_alg = ttk.LabelFrame(left, text="Algorithms", style="Section.TLabelframe", padding=10)
            grp_alg.pack(fill="x", pady=(0, 8))
            for key, label in (("nsga2", "NSGA-II"), ("map_elites", "MAP-Elites")):
                tk.Checkbutton(
                    grp_alg, text=label, variable=self.algo_vars[key],
                    bg=self.app.colors["card"], fg=self.app.colors["fg"],
                    selectcolor=self.app.colors["input_bg"],
                    activebackground=self.app.colors["card"], activeforeground=self.app.colors["fg"],
                ).pack(side="left", padx=(0, 18))

            grp2 = ttk.LabelFrame(left, text="Grid & Factory", style="Section.TLabelframe", padding=10)
            grp2.pack(fill="x", pady=(0, 8))
            self._add_field(grp2, 0, 0, "Grid Rows", "rows")
            self._add_field(grp2, 0, 2, "Grid Cols", "cols")
            self._add_field(grp2, 1, 0, "Smelter Size", "smelter_size")
            self._add_field(grp2, 1, 2, "Sim Ticks", "ticks")
            self._add_field(grp2, 2, 0, "Sand Sources", "sand_src")
            self._add_field(grp2, 2, 2, "Coal Sources", "coal_src")
            self._add_field(grp2, 3, 0, "Void Sinks", "sinks")

            ttk.Label(left, text="Output Folder", style="Card.TLabel").pack(anchor="w", pady=(4, 0))
            out_row = ttk.Frame(left)
            out_row.pack(fill="x", pady=(2, 8))
            out_row.columnconfigure(0, weight=1)
            ttk.Entry(out_row, textvariable=self.vars["out"], width=22).grid(row=0, column=0, sticky="ew")
            ttk.Button(out_row, text="Browse", command=self._browse_out).grid(row=0, column=1, padx=(6, 0))

            btns = ttk.Frame(left)
            btns.pack(fill="x", pady=(2, 0))
            self.btn_run = ttk.Button(btns, text="▶  Run Benchmark", style="Primary.TButton", command=self.start_run)
            self.btn_run.pack(side="left", fill="x", expand=True)
            self.btn_stop = ttk.Button(btns, text="■  Stop", style="Danger.TButton", command=self.stop_run, state="disabled")
            self.btn_stop.pack(side="left", padx=(8, 0))
            self.btn_reset = ttk.Button(btns, text="Reset", command=self.reset_defaults)
            self.btn_reset.pack(side="left", padx=(8, 0))

            right = ttk.Frame(self)
            right.grid(row=0, column=1, sticky="nsew")
            right.rowconfigure(1, weight=1)
            right.rowconfigure(2, weight=1)
            right.columnconfigure(0, weight=1)

            prog_card = ttk.LabelFrame(right, text="Benchmark Progress", style="Section.TLabelframe", padding=12)
            prog_card.grid(row=0, column=0, sticky="ew", pady=(0, 8))
            prog_card.columnconfigure(0, weight=1)
            self.prog_text_var = tk.StringVar(value="Ready to run. Configure the benchmark on the left and click Run Benchmark.")
            ttk.Label(prog_card, textvariable=self.prog_text_var, style="Card.TLabel").grid(row=0, column=0, sticky="w")
            self.progress_bar = ttk.Progressbar(prog_card, mode="determinate", maximum=1)
            self.progress_bar.grid(row=1, column=0, sticky="ew", pady=(8, 0))

            res_card = ttk.LabelFrame(right, text="Summary (summary.csv)", style="Section.TLabelframe", padding=8)
            res_card.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
            res_card.rowconfigure(0, weight=1)
            res_card.columnconfigure(0, weight=1)
            cols = ("scenario", "algorithm", "seed", "hv", "best_out", "front", "elapsed")
            self.res_tree = ttk.Treeview(res_card, columns=cols, show="headings", selectmode="browse")
            for cid, cname, w in [
                ("scenario", "Scenario", 140),
                ("algorithm", "Algorithm", 95),
                ("seed", "Seed", 50),
                ("hv", "HV", 80),
                ("best_out", "Best Out", 75),
                ("front", "Front", 60),
                ("elapsed", "Time (s)", 75),
            ]:
                self.res_tree.heading(cid, text=cname)
                self.res_tree.column(cid, width=w, anchor="center" if cid not in ("scenario", "algorithm") else "w")
            self.res_tree.grid(row=0, column=0, sticky="nsew")
            res_sb = ttk.Scrollbar(res_card, orient="vertical", command=self.res_tree.yview)
            res_sb.grid(row=0, column=1, sticky="ns")
            self.res_tree.configure(yscrollcommand=res_sb.set)

            log_card = ttk.LabelFrame(right, text="Live Log", style="Section.TLabelframe", padding=8)
            log_card.grid(row=2, column=0, sticky="nsew")
            log_card.rowconfigure(0, weight=1)
            log_card.columnconfigure(0, weight=1)
            self.log_text = tk.Text(
                log_card, bg=self.app.colors["input_bg"], fg="#cbd5e1", insertbackground=self.app.colors["fg"],
                font=("Consolas", 9), wrap="word", relief="flat", state="disabled", padx=8, pady=8
            )
            self.log_text.grid(row=0, column=0, sticky="nsew")
            log_sb = ttk.Scrollbar(log_card, orient="vertical", command=self.log_text.yview)
            log_sb.grid(row=0, column=1, sticky="ns")
            self.log_text.configure(yscrollcommand=log_sb.set)

        def _add_field(self, parent, row, col, label, key, hint=""):
            ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=col, sticky="w", pady=4, padx=(0, 6))
            ent = ttk.Entry(parent, textvariable=self.vars[key], width=14)
            ent.grid(row=row, column=col + 1, sticky="ew", pady=4, padx=(0, 12 if col == 0 else 0))
            if hint:
                ent.bind("<FocusIn>", lambda _e, h=hint, l=label: self._hint(f"{l}: {h}"))

        def _hint(self, text):
            if self.proc is None:
                self.prog_text_var.set(text)

        def _browse_out(self):
            d = filedialog.askdirectory(initialdir=APP_DIR, title="Select Benchmark Output Folder")
            if d:
                self.vars["out"].set(d)

        def reset_defaults(self):
            self.vars["pop"].set("40")
            self.vars["gens"].set("20")
            self.vars["seeds"].set("0 1 2 3")
            self.vars["conveyors"].set("basic titanium")
            self.vars["rows"].set("10")
            self.vars["cols"].set("10")
            self.vars["sand_src"].set("1")
            self.vars["coal_src"].set("1")
            self.vars["sinks"].set("1")
            self.vars["smelter_size"].set("2")
            self.vars["ticks"].set("2000")
            self.vars["out"].set("bench")
            self.vars["workers"].set(str(os.cpu_count() or 1))
            self.algo_vars["nsga2"].set(True)
            self.algo_vars["map_elites"].set(True)
            self.prog_text_var.set("Defaults restored.")

        def _validate_params(self):
            def get_int(k, lo, hi=None):
                try:
                    v = int(self.vars[k].get().strip())
                except ValueError:
                    raise ValueError(f"{k} must be an integer.")
                if v < lo or (hi is not None and v > hi):
                    raise ValueError(f"{k} must be between {lo} and {hi if hi is not None else '∞'}.")
                return v

            def get_list(k, cast, lo=None, hi=None):
                raw = self.vars[k].get().replace(",", " ").split()
                if not raw:
                    raise ValueError(f"{k} cannot be empty.")
                out = []
                for tok in raw:
                    try:
                        v = cast(tok)
                    except ValueError:
                        raise ValueError(f"{k}: '{tok}' is not a valid value.")
                    if lo is not None and (v < lo or (hi is not None and v > hi)):
                        raise ValueError(f"{k}: '{tok}' must be between {lo} and {hi}.")
                    out.append(v)
                return out

            workers = get_int("workers", 1, 128)
            pop = get_int("pop", 4, 5000)
            gens = get_int("gens", 1, 10000)
            seeds = get_list("seeds", int, -999999999, 999999999)
            conveyors = get_list("conveyors", str)
            for c in conveyors:
                if c not in CONVEYOR_COLORS:
                    raise ValueError(f"Invalid conveyor type: {c}")
            algorithms = [a for a in ("nsga2", "map_elites") if self.algo_vars[a].get()]
            if not algorithms:
                raise ValueError("Select at least one algorithm.")
            rows = get_int("rows", 5, 60)
            cols = get_int("cols", 5, 60)
            smelter_size = get_int("smelter_size", 2, 5)
            if rows < smelter_size + 2 or cols < smelter_size + 2:
                raise ValueError(f"Grid ({rows}x{cols}) is too small for smelter size {smelter_size}.")
            sand_src = get_int("sand_src", 1, max(1, rows // 2))
            coal_src = get_int("coal_src", 1, max(1, rows - rows // 2))
            sinks = get_int("sinks", 1, rows)
            ticks = get_int("ticks", 100, 100000)
            out = self.vars["out"].get().strip()
            if not out:
                raise ValueError("Output folder cannot be empty.")
            out_abs = out if os.path.isabs(out) else os.path.join(APP_DIR, out)
            return {
                "workers": workers, "pop": pop, "gens": gens, "seeds": seeds, "conveyors": conveyors,
                "algorithms": algorithms, "rows": rows, "cols": cols, "smelter_size": smelter_size,
                "sand_src": sand_src, "coal_src": coal_src, "sinks": sinks, "ticks": ticks,
                "out": out_abs, "out_display": out,
            }

        def start_run(self):
            if self.proc is not None:
                return
            if self.app.active_panel is not None and self.app.active_panel is not self:
                messagebox.showwarning(
                    "Run in Progress",
                    f"A {ALGO_TITLES[self.app.active_panel.algorithm]} run is already in progress. Stop it first.",
                    parent=self,
                )
                return
            try:
                p = self._validate_params()
            except ValueError as e:
                messagebox.showerror("Invalid Parameters", str(e), parent=self)
                return

            self.total_runs = len(p["seeds"]) * len(p["conveyors"]) * len(p["algorithms"])
            self.runs_started = 0
            self.app.active_panel = self
            self.stop_requested = False
            self.last_out = p["out"]
            self.progress_bar.configure(maximum=max(1, self.total_runs), value=0)
            self.prog_text_var.set(
                f"Starting benchmark: {self.total_runs} run(s), budget {p['pop'] * (p['gens'] + 1)} evals each..."
            )
            self.app._set_status("Running benchmark", "#f59e0b", "#11141a")
            self.btn_run.configure(state="disabled")
            self.btn_stop.configure(state="normal")
            self._clear_log()
            for iid in self.res_tree.get_children():
                self.res_tree.delete(iid)

            args = [
                "--workers", str(p["workers"]),
                "--pop", str(p["pop"]),
                "--gens", str(p["gens"]),
                "--seeds", *[str(s) for s in p["seeds"]],
                "--conveyors", *p["conveyors"],
                "--algorithms", *p["algorithms"],
                "--rows", str(p["rows"]),
                "--cols", str(p["cols"]),
                "--sand-src", str(p["sand_src"]),
                "--coal-src", str(p["coal_src"]),
                "--sinks", str(p["sinks"]),
                "--smelter-size", str(p["smelter_size"]),
                "--ticks", str(p["ticks"]),
                "--out", p["out"],
            ]
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, "--run-benchmark"] + args
            else:
                cmd = [sys.executable, "-u", os.path.join(APP_DIR, "benchmark.py")] + args

            self._append_log(f"Running: {' '.join(cmd)}\n")
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            kwargs = {
                "cwd": APP_DIR,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "text": True,
                "bufsize": 1,
                "env": env,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

            try:
                self.proc = subprocess.Popen(cmd, **kwargs)
            except Exception as e:
                self.proc = None
                self.app.active_panel = None
                self.app._set_status("Failed", "#7f1d1d", "#fecaca")
                self.btn_run.configure(state="normal")
                self.btn_stop.configure(state="disabled")
                messagebox.showerror("Launch Failed", str(e), parent=self)
                return

            threading.Thread(target=self._reader_thread, args=(self.proc,), daemon=True).start()

        def _reader_thread(self, proc):
            try:
                for line in proc.stdout:
                    self.log_queue.put(("line", line))
            except Exception as e:
                self.log_queue.put(("line", f"[reader error] {e}\n"))
            rc = proc.wait()
            self.log_queue.put(("done", rc))

        def _poll_queue(self):
            try:
                while True:
                    kind, payload = self.log_queue.get_nowait()
                    if kind == "line":
                        self._append_log(payload)
                        m = BENCH_START_RE.search(payload)
                        if m:
                            scenario, algo, seed = m.groups()
                            self.runs_started += 1
                            self.progress_bar.configure(value=min(self.runs_started, self.total_runs))
                            self.prog_text_var.set(
                                f"Run {self.runs_started}/{self.total_runs}: {scenario} {algo} seed={seed}"
                            )
                            self.app._set_status(
                                f"Benchmark {self.runs_started}/{self.total_runs}", "#f59e0b", "#11141a"
                            )
                    elif kind == "done":
                        self._on_run_finished(payload)
            except queue.Empty:
                pass
            try:
                self.after(100, self._poll_queue)
            except tk.TclError:
                pass

        def _on_run_finished(self, rc):
            self.proc = None
            self.app.active_panel = None
            self.btn_run.configure(state="normal")
            self.btn_stop.configure(state="disabled")
            if self.stop_requested:
                self.app._set_status("Stopped", "#475569", "#e2e8f0")
                self.prog_text_var.set("Benchmark stopped by user.")
                self._append_log("\n--- Benchmark stopped by user ---\n")
            elif rc == 0:
                self.progress_bar.configure(value=self.total_runs)
                self.app._set_status("Completed", "#065f46", "#a7f3d0")
                self.prog_text_var.set(f"Done! Summary saved in {self.last_out}")
                self._load_summary(self.last_out)
            else:
                self.app._set_status(f"Failed ({rc})", "#7f1d1d", "#fecaca")
                self.prog_text_var.set(f"Benchmark exited with code {rc}. Check the log below.")

        def _load_summary(self, out_dir):
            for iid in self.res_tree.get_children():
                self.res_tree.delete(iid)
            path = os.path.join(out_dir, "summary.csv")
            if not os.path.isfile(path):
                return
            try:
                with open(path, "r", encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        try:
                            hv = f"{float(row.get('hv', 0)):.4f}"
                        except ValueError:
                            hv = row.get("hv", "")
                        try:
                            elapsed = f"{float(row.get('elapsed_s', 0)):.2f}"
                        except ValueError:
                            elapsed = row.get("elapsed_s", "")
                        self.res_tree.insert("", "end", values=(
                            row.get("scenario", ""), row.get("algorithm", ""), row.get("seed", ""),
                            hv, row.get("best_out", ""), row.get("front", ""), elapsed,
                        ))
            except Exception as e:
                self._append_log(f"\n[summary load error] {e}\n")

        def stop_run(self):
            if self.proc is None:
                return
            self.stop_requested = True
            self.btn_stop.configure(state="disabled")
            self.prog_text_var.set("Stopping benchmark...")
            try:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    self.proc.terminate()
            except Exception:
                pass

        def _clear_log(self):
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

        def _append_log(self, s):
            self.log_text.configure(state="normal")
            self.log_text.insert("end", s)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

    class EvoSchematicApp(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("EvoSchematic — Mindustry Factory Evolver")
            self.geometry("1180x780")
            self.minsize(960, 660)

            self.active_panel = None
            self.panels = []

            self.bp_members = []
            self.bp_meta = {}
            self.bp_preset_indices = {}
            self.bp_current_idx = None
            self.bp_current_folder = None
            self.bp_cell_map = {}
            self.bp_grid_dims = (10, 10)
            self.bp_canvas_geom = None

            self._init_style()
            self._build_ui()
            self.refresh_folders()
            self.protocol("WM_DELETE_WINDOW", self._on_close)

        def _init_style(self):
            self.colors = {
                "bg": "#12161f",
                "card": "#1b212e",
                "card2": "#222938",
                "border": "#303a4f",
                "fg": "#e6edf3",
                "muted": "#9aa6b8",
                "accent": "#f59e0b",
                "accent_fg": "#11141a",
                "blue": "#38bdf8",
                "green": "#34d399",
                "red": "#f87171",
                "input_bg": "#10141c",
            }
            self.configure(bg=self.colors["bg"])
            style = ttk.Style(self)
            style.theme_use("clam")

            style.configure(".", background=self.colors["bg"], foreground=self.colors["fg"], font=("Segoe UI", 10))
            style.configure("TFrame", background=self.colors["bg"])
            style.configure("Card.TFrame", background=self.colors["card"])
            style.configure("TLabel", background=self.colors["bg"], foreground=self.colors["fg"])
            style.configure("Card.TLabel", background=self.colors["card"], foreground=self.colors["fg"])
            style.configure("Muted.TLabel", background=self.colors["card"], foreground=self.colors["muted"], font=("Segoe UI", 9))
            style.configure("Title.TLabel", background=self.colors["bg"], foreground=self.colors["fg"], font=("Segoe UI", 15, "bold"))
            style.configure("Sub.TLabel", background=self.colors["bg"], foreground=self.colors["muted"], font=("Segoe UI", 9))
            style.configure("Section.TLabelframe", background=self.colors["card"], foreground=self.colors["blue"], bordercolor=self.colors["border"], relief="solid")
            style.configure("Section.TLabelframe.Label", background=self.colors["card"], foreground=self.colors["blue"], font=("Segoe UI", 10, "bold"))

            style.configure("TEntry", fieldbackground=self.colors["input_bg"], foreground=self.colors["fg"], insertcolor=self.colors["fg"], bordercolor=self.colors["border"], padding=5)
            style.configure("TSpinbox", fieldbackground=self.colors["input_bg"], foreground=self.colors["fg"], bordercolor=self.colors["border"], arrowcolor=self.colors["fg"], padding=4)
            style.configure("TCombobox", fieldbackground=self.colors["input_bg"], foreground=self.colors["fg"], background=self.colors["card2"], bordercolor=self.colors["border"], arrowcolor=self.colors["fg"], padding=4)
            style.map("TCombobox", fieldbackground=[("readonly", self.colors["input_bg"])], foreground=[("readonly", self.colors["fg"])])

            style.configure("TButton", background=self.colors["card2"], foreground=self.colors["fg"], bordercolor=self.colors["border"], padding=(12, 6), font=("Segoe UI", 9, "bold"))
            style.map("TButton", background=[("active", "#2e374b"), ("disabled", "#181d28")], foreground=[("disabled", "#5c6678")])

            style.configure("Primary.TButton", background=self.colors["accent"], foreground=self.colors["accent_fg"], bordercolor=self.colors["accent"], padding=(16, 7), font=("Segoe UI", 10, "bold"))
            style.map("Primary.TButton", background=[("active", "#fbbf24"), ("disabled", "#5c4a26")], foreground=[("disabled", "#9ea5b0")])

            style.configure("Danger.TButton", background="#7f1d1d", foreground="#fecaca", bordercolor="#991b1b", padding=(12, 7), font=("Segoe UI", 10, "bold"))
            style.map("Danger.TButton", background=[("active", "#991b1b"), ("disabled", "#2a1b1e")], foreground=[("disabled", "#6b555a")])

            style.configure("TNotebook", background=self.colors["bg"], borderwidth=0, tabmargins=[0, 4, 0, 0])
            style.configure("TNotebook.Tab", background=self.colors["card2"], foreground=self.colors["muted"], padding=(18, 8), font=("Segoe UI", 10, "bold"))
            style.map("TNotebook.Tab", background=[("selected", self.colors["card"])], foreground=[("selected", self.colors["accent"])])

            style.configure("Horizontal.TProgressbar", troughcolor=self.colors["input_bg"], background=self.colors["accent"], bordercolor=self.colors["border"], thickness=14)

            style.configure("Treeview", background=self.colors["input_bg"], fieldbackground=self.colors["input_bg"], foreground=self.colors["fg"], bordercolor=self.colors["border"], rowheight=26)
            style.configure("Treeview.Heading", background=self.colors["card2"], foreground=self.colors["fg"], font=("Segoe UI", 9, "bold"))
            style.map("Treeview", background=[("selected", "#2b4263")], foreground=[("selected", "#ffffff")])

        def _build_ui(self):
            # Header
            hdr = ttk.Frame(self, padding=(16, 12, 16, 6))
            hdr.pack(fill="x")
            left_hdr = ttk.Frame(hdr)
            left_hdr.pack(side="left", fill="x", expand=True)
            ttk.Label(left_hdr, text="EvoSchematic", style="Title.TLabel").pack(side="left")
            ttk.Label(left_hdr, text="  NSGA-II & MAP-Elites Mindustry Silicon-Smelter Evolver", style="Sub.TLabel").pack(side="left", pady=(4, 0))

            self.status_var = tk.StringVar(value="Idle")
            self.status_badge = tk.Label(
                hdr, textvariable=self.status_var, bg="#222938", fg="#9aa6b8",
                font=("Segoe UI", 9, "bold"), padx=12, pady=4, bd=1, relief="solid"
            )
            self.status_badge.pack(side="right")

            # Notebook (NSGA-II / MAP-Elites / Blueprints)
            self.nb = ttk.Notebook(self)
            self.nb.pack(fill="both", expand=True, padx=14, pady=(2, 14))

            self.tab_nsga = ttk.Frame(self.nb)
            self.tab_me = ttk.Frame(self.nb)
            self.tab_bench = ttk.Frame(self.nb)
            self.tab_bp = ttk.Frame(self.nb, padding=10)
            self.nb.add(self.tab_nsga, text="  1. NSGA-II  ")
            self.nb.add(self.tab_me, text="  2. MAP-Elites  ")
            self.nb.add(self.tab_bench, text="  3. Benchmark  ")
            self.nb.add(self.tab_bp, text="  4. Blueprints  ")

            self.nsga_panel = RunPanel(self.tab_nsga, self, "nsga2")
            self.nsga_panel.pack(fill="both", expand=True)
            self.me_panel = RunPanel(self.tab_me, self, "map_elites")
            self.me_panel.pack(fill="both", expand=True)
            self.bench_panel = BenchmarkPanel(self.tab_bench, self)
            self.bench_panel.pack(fill="both", expand=True)
            self.panels = [self.nsga_panel, self.me_panel, self.bench_panel]

            self._build_blueprints_tab()

        def _build_blueprints_tab(self):
            self.tab_bp.rowconfigure(1, weight=1)
            self.tab_bp.columnconfigure(0, weight=1)

            # Top selector bar
            top = tk.Frame(self.tab_bp, bg=self.colors["card"], highlightbackground=self.colors["border"], highlightthickness=1, padx=10, pady=8)
            top.grid(row=0, column=0, sticky="ew", pady=(0, 10))
            top.columnconfigure(1, weight=1)

            tk.Label(top, text="Run Folder:", bg=self.colors["card"], fg=self.colors["fg"], font=("Segoe UI", 9, "bold")).grid(row=0, column=0, padx=(0, 8))
            self.folder_var = tk.StringVar()
            self.folder_cb = ttk.Combobox(top, textvariable=self.folder_var, state="readonly")
            self.folder_cb.grid(row=0, column=1, sticky="ew", padx=(0, 8))
            self.folder_cb.bind("<<ComboboxSelected>>", lambda _e: self.load_folder(self.folder_var.get()))

            ttk.Button(top, text="Browse...", command=self._browse_bp_folder).grid(row=0, column=2, padx=(0, 6))
            ttk.Button(top, text="Refresh", command=self.refresh_folders).grid(row=0, column=3, padx=(0, 12))

            self.preset_btns = {}
            for i, (pkey, plabel) in enumerate([
                ("max_throughput", "Max Throughput"),
                ("min_cost", "Min Cost"),
                ("min_footprint", "Min Footprint"),
            ]):
                b = ttk.Button(top, text=plabel, command=lambda k=pkey: self._select_preset(k), state="disabled")
                b.grid(row=0, column=4 + i, padx=(4, 0))
                self.preset_btns[pkey] = b

            # Main split: Canvas (left) + Details/Pareto Table (right)
            split = ttk.PanedWindow(self.tab_bp, orient="horizontal")
            split.grid(row=1, column=0, sticky="nsew")

            # Left: Blueprint Grid Canvas
            left_bp = ttk.Frame(split)
            left_bp.rowconfigure(0, weight=1)
            left_bp.columnconfigure(0, weight=1)

            canvas_card = ttk.LabelFrame(left_bp, text="Blueprint Preview", style="Section.TLabelframe", padding=8)
            canvas_card.grid(row=0, column=0, sticky="nsew")
            canvas_card.rowconfigure(0, weight=1)
            canvas_card.columnconfigure(0, weight=1)

            self.bp_canvas = tk.Canvas(canvas_card, bg="#0d1117", highlightthickness=0)
            self.bp_canvas.grid(row=0, column=0, sticky="nsew")
            self.bp_canvas.bind("<Configure>", lambda _e: self._draw_blueprint())
            self.bp_canvas.bind("<Motion>", self._on_canvas_hover)
            self.bp_canvas.bind("<Leave>", lambda _e: self.hover_var.set("Hover a tile on the grid to inspect it."))

            self.hover_var = tk.StringVar(value="Select a blueprint to view it directly here.")
            tk.Label(canvas_card, textvariable=self.hover_var, bg=self.colors["card"], fg=self.colors["blue"], font=("Segoe UI", 9), anchor="w").grid(row=1, column=0, sticky="ew", pady=(6, 2))

            # Legend
            legend = tk.Frame(canvas_card, bg=self.colors["card"])
            legend.grid(row=2, column=0, sticky="ew", pady=(4, 0))
            for color, label in [
                ("#d06050", "Si Smelter"),
                ("#d8c070", "Sand"),
                ("#303030", "Coal"),
                ("#40b060", "Out/Void"),
                ("#9aa3ad", "Belt"),
                ("#f0a030", "Router"),
                ("#9a70d0", "Junction"),
                ("#e06090", "Power"),
            ]:
                item = tk.Frame(legend, bg=self.colors["card"])
                item.pack(side="left", padx=(0, 10))
                tk.Canvas(item, width=12, height=12, bg=color, highlightthickness=1, highlightbackground="#555").pack(side="left", padx=(0, 4))
                tk.Label(item, text=label, bg=self.colors["card"], fg=self.colors["muted"], font=("Segoe UI", 8)).pack(side="left")

            split.add(left_bp, weight=3)

            # Right: Stats, Actions, Pareto Front List
            right_bp = ttk.Frame(split, padding=(10, 0, 0, 0))
            right_bp.rowconfigure(2, weight=1)
            right_bp.columnconfigure(0, weight=1)

            # Selected Blueprint Info
            info_card = ttk.LabelFrame(right_bp, text="Selected Blueprint", style="Section.TLabelframe", padding=10)
            info_card.grid(row=0, column=0, sticky="ew", pady=(0, 8))
            info_card.columnconfigure(0, weight=1)

            self.bp_summary_var = tk.StringVar(value="No blueprint loaded")
            tk.Label(info_card, textvariable=self.bp_summary_var, bg=self.colors["card"], fg=self.colors["fg"], font=("Segoe UI", 10, "bold"), justify="left", anchor="w").grid(row=0, column=0, sticky="ew")
            self.bp_detail_var = tk.StringVar(value="")
            tk.Label(info_card, textvariable=self.bp_detail_var, bg=self.colors["card"], fg=self.colors["muted"], font=("Segoe UI", 9), justify="left", anchor="w").grid(row=1, column=0, sticky="ew", pady=(4, 8))

            btn_row1 = ttk.Frame(info_card, style="Card.TFrame")
            btn_row1.grid(row=2, column=0, sticky="ew")
            self.btn_copy_msch = ttk.Button(btn_row1, text="Copy Schematic Code", style="Primary.TButton", command=self._copy_msch, state="disabled")
            self.btn_copy_msch.pack(side="left", fill="x", expand=True)
            self.btn_save_msch = ttk.Button(btn_row1, text="Save .msch", command=self._save_msch, state="disabled")
            self.btn_save_msch.pack(side="left", padx=(6, 0))
            self.btn_save_png = ttk.Button(btn_row1, text="Save PNG", command=self._save_png, state="disabled")
            self.btn_save_png.pack(side="left", padx=(6, 0))
            self.btn_open_dir = ttk.Button(btn_row1, text="Open Folder", command=self._open_bp_folder, state="disabled")
            self.btn_open_dir.pack(side="left", padx=(6, 0))

            # Clipboard string preview
            code_card = ttk.LabelFrame(right_bp, text="Mindustry Clipboard Code (.txt / base64)", style="Section.TLabelframe", padding=8)
            code_card.grid(row=1, column=0, sticky="ew", pady=(0, 8))
            code_card.columnconfigure(0, weight=1)
            self.msch_text = tk.Text(code_card, height=3, bg=self.colors["input_bg"], fg="#93c5fd", font=("Consolas", 8), wrap="char", relief="flat", padx=6, pady=6)
            self.msch_text.grid(row=0, column=0, sticky="ew")
            self.msch_text.configure(state="disabled")

            # Pareto Front List
            list_card = ttk.LabelFrame(right_bp, text="Pareto Front Layouts", style="Section.TLabelframe", padding=8)
            list_card.grid(row=2, column=0, sticky="nsew")
            list_card.rowconfigure(0, weight=1)
            list_card.columnconfigure(0, weight=1)

            cols = ("idx", "out", "rate", "cost", "area", "crafts", "tag")
            self.bp_tree = ttk.Treeview(list_card, columns=cols, show="headings", selectmode="browse")
            for cid, cname, w in [
                ("idx", "#", 36),
                ("out", "Out", 55),
                ("rate", "Si/s", 55),
                ("cost", "Cost", 55),
                ("area", "Area", 55),
                ("crafts", "Crafts", 58),
                ("tag", "Preset", 110),
            ]:
                self.bp_tree.heading(cid, text=cname)
                self.bp_tree.column(cid, width=w, anchor="center" if cid != "tag" else "w")
            self.bp_tree.grid(row=0, column=0, sticky="nsew")
            tree_sb = ttk.Scrollbar(list_card, orient="vertical", command=self.bp_tree.yview)
            tree_sb.grid(row=0, column=1, sticky="ns")
            self.bp_tree.configure(yscrollcommand=tree_sb.set)
            self.bp_tree.bind("<<TreeviewSelect>>", self._on_tree_select)

            split.add(right_bp, weight=2)

        def _set_status(self, text, bg, fg):
            self.status_var.set(text)
            self.status_badge.configure(bg=bg, fg=fg)

        def _open_blueprints(self, folder=None):
            if folder:
                self.refresh_folders(select_folder=folder)
            self.nb.select(self.tab_bp)

        # ---- Blueprints Tab Logic -----------------------------------------
        def _discover_folders(self):
            found = []
            try:
                for entry in sorted(os.scandir(APP_DIR), key=lambda e: e.name.lower()):
                    if entry.is_dir() and os.path.isfile(os.path.join(entry.path, "pareto_front.json")):
                        found.append(entry.name)
            except OSError:
                pass
            return found

        def refresh_folders(self, select_folder=None):
            folders = self._discover_folders()
            extra = None
            if select_folder:
                rel = os.path.relpath(select_folder, APP_DIR) if os.path.isabs(select_folder) else select_folder
                target = rel if not rel.startswith("..") and os.path.dirname(rel) == "" else os.path.abspath(select_folder)
                if target not in folders and os.path.isfile(os.path.join(select_folder, "pareto_front.json")):
                    folders.insert(0, target)
                extra = target

            self.folder_cb["values"] = folders
            if extra and extra in folders:
                self.folder_var.set(extra)
                self.load_folder(extra)
            elif self.folder_var.get() in folders:
                self.load_folder(self.folder_var.get())
            elif folders:
                self.folder_var.set(folders[0])
                self.load_folder(folders[0])

        def _browse_bp_folder(self):
            d = filedialog.askdirectory(initialdir=APP_DIR, title="Select Blueprint Output Folder")
            if not d:
                return
            if not os.path.isfile(os.path.join(d, "pareto_front.json")):
                messagebox.showwarning("No Blueprints Found", "Selected folder does not contain pareto_front.json.", parent=self)
                return
            self.refresh_folders(select_folder=d)

        def load_folder(self, folder_spec):
            if not folder_spec:
                return
            folder_path = folder_spec if os.path.isabs(folder_spec) else os.path.join(APP_DIR, folder_spec)
            pf_path = os.path.join(folder_path, "pareto_front.json")
            if not os.path.isfile(pf_path):
                return
            try:
                with open(pf_path, "r", encoding="utf-8") as f:
                    members = json.load(f)
            except Exception as e:
                messagebox.showerror("Load Error", f"Failed to read pareto_front.json:\n{e}", parent=self)
                return

            meta = {}
            meta_path = os.path.join(folder_path, "run_meta.json")
            if os.path.isfile(meta_path):
                try:
                    with open(meta_path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                except Exception:
                    meta = {}

            if "conveyor" not in meta:
                low = os.path.basename(folder_path).lower()
                for c in ("titanium", "armored", "plastanium"):
                    if c in low:
                        meta["conveyor"] = c
                        break
                else:
                    meta["conveyor"] = "basic"
            meta.setdefault("smelter_size", 2)
            meta.setdefault("ticks", 2000)

            self.bp_current_folder = folder_path
            self.bp_members = members
            self.bp_meta = meta
            self.btn_open_dir.configure(state="normal")

            # Compute presets matching run_ea.py picks
            self.bp_preset_indices = {}
            if members:
                self.bp_preset_indices["max_throughput"] = 0
                self.bp_preset_indices["min_cost"] = min(range(len(members)), key=lambda i: (members[i]["info"]["cost"], -members[i]["info"]["out"]))
                self.bp_preset_indices["min_footprint"] = min(range(len(members)), key=lambda i: (members[i]["info"]["area"], -members[i]["info"]["out"]))

            for k, btn in self.preset_btns.items():
                btn.configure(state="normal" if k in self.bp_preset_indices else "disabled")

            # Populate Treeview
            for iid in self.bp_tree.get_children():
                self.bp_tree.delete(iid)
            ticks = max(1, int(meta.get("ticks", 2000)))
            for idx, m in enumerate(members):
                info = m["info"]
                tags = []
                if idx == self.bp_preset_indices.get("max_throughput"):
                    tags.append("Max Out")
                if idx == self.bp_preset_indices.get("min_cost"):
                    tags.append("Min Cost")
                if idx == self.bp_preset_indices.get("min_footprint"):
                    tags.append("Min Area")
                rate = info["out"] / (ticks / 60.0)
                self.bp_tree.insert(
                    "", "end", iid=str(idx),
                    values=(idx + 1, info["out"], f"{rate:.2f}", info["cost"], info["area"], info.get("crafts", "—"), ", ".join(tags))
                )

            if members:
                self._select_index(0)

        def _select_preset(self, key):
            idx = self.bp_preset_indices.get(key)
            if idx is not None:
                self._select_index(idx)

        def _select_index(self, idx):
            if not (0 <= idx < len(self.bp_members)):
                return
            self.bp_current_idx = idx
            iid = str(idx)
            if self.bp_tree.exists(iid):
                self.bp_tree.selection_set(iid)
                self.bp_tree.see(iid)

            m = self.bp_members[idx]
            info = m["info"]
            grid = m["grid"]
            rows, cols = len(grid), len(grid[0]) if grid else 0
            ticks = int(self.bp_meta.get("ticks", 2000))
            rate = info["out"] / (max(1, ticks) / 60.0)
            conveyor = self.bp_meta.get("conveyor", "basic")
            smelter_sz = int(self.bp_meta.get("smelter_size", 2))

            self.bp_summary_var.set(
                f"Layout #{idx + 1}  •  {info['out']} Si / {ticks} ticks ({rate:.2f} Si/s)"
            )
            self.bp_detail_var.set(
                f"Grid: {rows}×{cols}  |  Cost: {info['cost']}  |  Area: {info['area']}  |  Crafts: {info.get('crafts', '—')}\n"
                f"Conveyor: {conveyor}  |  Smelter: {smelter_sz}×{smelter_sz}  |  Penalties P1={info.get('P1', 0):.2f}, P2={info.get('P2', 0)}, P3={info.get('P3', 0)}"
            )

            self.msch_text.configure(state="normal")
            self.msch_text.delete("1.0", "end")
            self.msch_text.insert("1.0", m.get("msch", ""))
            self.msch_text.configure(state="disabled")

            self.btn_copy_msch.configure(state="normal")
            self.btn_save_msch.configure(state="normal")
            self.btn_save_png.configure(state="normal")
            self._draw_blueprint()

        def _on_tree_select(self, _e):
            sel = self.bp_tree.selection()
            if sel:
                idx = int(sel[0])
                if idx != self.bp_current_idx:
                    self._select_index(idx)

        def _draw_blueprint(self):
            c = self.bp_canvas
            c.delete("all")
            self.bp_cell_map = {}
            if self.bp_current_idx is None or not self.bp_members:
                w, h = c.winfo_width(), c.winfo_height()
                c.create_text(max(100, w // 2), max(80, h // 2), text="No blueprint loaded", fill="#64748b", font=("Segoe UI", 12))
                return

            grid = self.bp_members[self.bp_current_idx]["grid"]
            R, C = len(grid), len(grid[0])
            self.bp_grid_dims = (R, C)
            cw, ch = max(200, c.winfo_width()), max(200, c.winfo_height())
            pad = 28
            cell = max(12, min((cw - 2 * pad) / C, (ch - 2 * pad) / R))
            ox = (cw - cell * C) / 2
            oy = (ch - cell * R) / 2
            self.bp_canvas_geom = (ox, oy, cell, R, C)

            smelter_sz = int(self.bp_meta.get("smelter_size", 2))
            conveyor = self.bp_meta.get("conveyor", "basic")
            belt_fill, belt_arrow = CONVEYOR_COLORS.get(conveyor, ("#9aa3ad", "#1c222b"))

            # Background grid
            for r in range(R):
                for r_idx in (r,):
                    y0 = oy + r_idx * cell
                    c.create_text(ox - 12, y0 + cell / 2, text=str(r_idx), fill="#64748b", font=("Segoe UI", 8))
            for col in range(C):
                x0 = ox + col * cell
                c.create_text(x0 + cell / 2, oy - 12, text=str(col), fill="#64748b", font=("Segoe UI", 8))

            for r in range(R):
                for col in range(C):
                    x0, y0 = ox + col * cell, oy + r * cell
                    c.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill="#161b22", outline="#263041", width=1)

            single_colors = {
                ROUTER: ("#f0a030", "R", "#111"),
                JUNCTION: ("#9a70d0", "J", "#fff"),
                POWER_NODE: ("#e06090", "P", "#fff"),
                SRC_SAND: ("#d8c070", "sand", "#111"),
                SRC_COAL: ("#303030", "coal", "#fff"),
                SINK: ("#40b060", "out", "#fff"),
            }

            # Draw non-smelter tiles first
            font_sz = max(7, int(cell * 0.28))
            for r in range(R):
                for col in range(C):
                    v = int(grid[r][col])
                    if v == AIR or v == SMELTER:
                        continue
                    self.bp_cell_map[(r, col)] = TILE_NAMES.get(v, f"Block {v}")
                    x0, y0 = ox + col * cell, oy + r * cell
                    x1, y1 = x0 + cell, y0 + cell
                    if v in single_colors:
                        fc, lab, tc = single_colors[v]
                        c.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y1 - 1, fill=fc, outline="#0b0e14", width=1)
                        c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=lab, fill=tc, font=("Segoe UI", font_sz, "bold"))
                    elif v in DIR_VEC:
                        dr, dc = DIR_VEC[v]
                        cx_m, cy_m = (x0 + x1) / 2, (y0 + y1) / 2
                        c.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y1 - 1, fill=belt_fill, outline="#4b5563", width=1)
                        # Directional arrow polygon
                        s = cell * 0.30
                        tip = (cx_m + dc * s, cy_m + dr * s)
                        back_l = (cx_m - dc * s * 0.7 - dr * s * 0.65, cy_m - dr * s * 0.7 + dc * s * 0.65)
                        back_r = (cx_m - dc * s * 0.7 + dr * s * 0.65, cy_m - dr * s * 0.7 - dc * s * 0.65)
                        c.create_polygon(*tip, *back_l, *back_r, fill=belt_arrow)

            # Draw smelters on top spanning full footprint
            for r in range(R):
                for col in range(C):
                    if int(grid[r][col]) == SMELTER:
                        r0, c0 = foot_origin(r, col, smelter_sz)
                        x0 = ox + c0 * cell + 1
                        y0 = oy + r0 * cell + 1
                        x1 = ox + (c0 + smelter_sz) * cell - 1
                        y1 = oy + (r0 + smelter_sz) * cell - 1
                        c.create_rectangle(x0, y0, x1, y1, fill="#d06050", outline="#fca5a5", width=2)
                        c.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="Si\nsmelter", fill="#ffffff", font=("Segoe UI", max(8, int(cell * 0.30)), "bold"), justify="center")
                        for dr in range(smelter_sz):
                            for dc in range(smelter_sz):
                                self.bp_cell_map[(r0 + dr, c0 + dc)] = f"Silicon Smelter ({smelter_sz}×{smelter_sz}, anchor {r},{col})"

        def _on_canvas_hover(self, event):
            if not self.bp_canvas_geom:
                return
            ox, oy, cell, R, C = self.bp_canvas_geom
            col = int((event.x - ox) // cell)
            row = int((event.y - oy) // cell)
            if 0 <= row < R and 0 <= col < C:
                name = self.bp_cell_map.get((row, col), "Empty")
                self.hover_var.set(f"Tile ({row}, {col}): {name}")
            else:
                self.hover_var.set("Hover a tile on the grid to inspect it.")

        def _copy_msch(self):
            if self.bp_current_idx is None:
                return
            code = self.bp_members[self.bp_current_idx].get("msch", "")
            self.clipboard_clear()
            self.clipboard_append(code)
            self.update_idletasks()
            self.hover_var.set("Copied Mindustry schematic code to clipboard! Paste with Import from clipboard.")

        def _save_msch(self):
            if self.bp_current_idx is None:
                return
            m = self.bp_members[self.bp_current_idx]
            path = filedialog.asksaveasfilename(
                initialdir=self.bp_current_folder or APP_DIR,
                initialfile=f"blueprint_{self.bp_current_idx + 1}.msch",
                defaultextension=".msch",
                filetypes=[("Mindustry Schematic", "*.msch"), ("All Files", "*.*")],
                parent=self,
            )
            if not path:
                return
            try:
                raw = base64.b64decode(m["msch"])
                with open(path, "wb") as f:
                    f.write(raw)
                self.hover_var.set(f"Saved {os.path.basename(path)}")
            except Exception as e:
                messagebox.showerror("Save Error", str(e), parent=self)

        def _save_png(self):
            if self.bp_current_idx is None:
                return
            m = self.bp_members[self.bp_current_idx]
            path = filedialog.asksaveasfilename(
                initialdir=self.bp_current_folder or APP_DIR,
                initialfile=f"blueprint_{self.bp_current_idx + 1}.png",
                defaultextension=".png",
                filetypes=[("PNG Image", "*.png"), ("All Files", "*.*")],
                parent=self,
            )
            if not path:
                return
            try:
                import numpy as np
                os.environ["EVO_SMELTER_SIZE"] = str(self.bp_meta.get("smelter_size", 2))
                os.environ["EVO_CONVEYOR"] = str(self.bp_meta.get("conveyor", "basic"))
                from preview import draw
                info = m["info"]
                ticks = self.bp_meta.get("ticks", 2000)
                draw(np.array(m["grid"], dtype=np.int8), path,
                     f"out={info['out']} Si/{ticks} ticks, cost={info['cost']}, area={info['area']}")
                self.hover_var.set(f"Saved {os.path.basename(path)}")
            except Exception as e:
                messagebox.showerror("Save Error", str(e), parent=self)

        def _open_bp_folder(self):
            if self.bp_current_folder and os.path.isdir(self.bp_current_folder):
                if sys.platform == "win32":
                    os.startfile(self.bp_current_folder)

        def _on_close(self):
            running = [p for p in self.panels if p.proc is not None]
            if running:
                if not messagebox.askyesno("Evolution Running", "Stop the running evolution and exit?", parent=self):
                    return
                for p in running:
                    p.stop_run()
            self.destroy()

    app = EvoSchematicApp()
    if smoke_test:
        def _verify():
            app.update_idletasks()
            app.nb.select(app.tab_bp)
            app.update()
            n_items = len(app.bp_canvas.find_all())
            print(f"SMOKE_TEST_OK folders={list(app.folder_cb['values'])} canvas_items={n_items}")
            app.destroy()
        app.after(300, _verify)
    app.mainloop()


if __name__ == "__main__":
    mp.freeze_support()
    if "--run-ea" in sys.argv:
        idx = sys.argv.index("--run-ea")
        ea_argv = sys.argv[idx + 1:]
        sys.argv = ["run_ea.py"] + ea_argv
        import run_ea
        run_ea.main(ea_argv)
        sys.exit(0)
    if "--run-me" in sys.argv:
        idx = sys.argv.index("--run-me")
        me_argv = sys.argv[idx + 1:]
        sys.argv = ["run_map_elites.py"] + me_argv
        import run_map_elites
        run_map_elites.main(me_argv)
        sys.exit(0)
    if "--run-benchmark" in sys.argv:
        idx = sys.argv.index("--run-benchmark")
        bench_argv = sys.argv[idx + 1:]
        sys.argv = ["benchmark.py"] + bench_argv
        import benchmark
        benchmark.main(bench_argv)
        sys.exit(0)
    launch_gui(smoke_test="--smoke-test" in sys.argv)
