#!/usr/bin/env python3
"""
SWT Worm Suite — Unified Launcher
Run: python3 setup/launcher.py   (or the <OS>_launcher file setup puts in the suite folder)
"""
from __future__ import annotations
import os
import sys
import subprocess
from pathlib import Path

# Self-re-exec into the worm_suite conda environment if not already there.
# os.execvp replaces this process in-place — no double window.
if os.environ.get("CONDA_DEFAULT_ENV") != "worm_suite":
    import platform as _platform
    import shutil as _shutil

    def _find_conda_tool():
        for _t in ("micromamba", "mamba", "conda"):
            _p = _shutil.which(_t)
            if _p:
                return _p
        _home = Path.home()
        _sys  = _platform.system()
        _local = Path(os.environ.get("LOCALAPPDATA", _home / "AppData" / "Local"))
        _candidates = {
            "Windows": [
                _local / "micromamba" / "micromamba.exe",
                _home  / "micromamba" / "micromamba.exe",
                _home  / "mambaforge" / "Scripts" / "mamba.exe",
                _home  / "miniforge3" / "Scripts" / "mamba.exe",
                _home  / "miniconda3" / "Scripts" / "conda.exe",
                _home  / "anaconda3"  / "Scripts" / "conda.exe",
                _home  / "Miniconda3" / "Scripts" / "conda.exe",
                _home  / "Anaconda3"  / "Scripts" / "conda.exe",
            ],
            "Darwin": [
                _home / ".local" / "bin" / "micromamba",
                _home / "micromamba" / "bin" / "micromamba",
                _home / "mambaforge" / "bin" / "mamba",
                _home / "miniforge3"  / "bin" / "mamba",
                Path("/opt/homebrew/bin/mamba"),
                Path("/usr/local/bin/mamba"),
                _home / "miniconda3"  / "bin" / "conda",
                _home / "anaconda3"   / "bin" / "conda",
                _home / "miniforge3"  / "bin" / "conda",
                Path("/opt/anaconda3/bin/conda"),
                Path("/opt/miniconda3/bin/conda"),
            ],
            "Linux": [
                _home / ".local" / "bin" / "micromamba",
                _home / "micromamba" / "bin" / "micromamba",
                _home / "mambaforge" / "bin" / "mamba",
                _home / "miniforge3"  / "bin" / "mamba",
                Path("/usr/bin/mamba"),
                _home / "miniconda3"  / "bin" / "conda",
                _home / "anaconda3"   / "bin" / "conda",
                _home / "miniforge3"  / "bin" / "conda",
                Path("/usr/bin/conda"),
            ],
        }.get(_sys, [])
        for _p in _candidates:
            if Path(_p).exists():
                return str(_p)
        return None

    def _show_error(msg):
        import tkinter as _tk
        from tkinter import messagebox as _mb
        _r = _tk.Tk(); _r.withdraw()
        _mb.showerror("Setup Required", msg)
        _r.destroy()

    _tool = _find_conda_tool()
    if not _tool:
        _show_error(
            "No conda tool found (micromamba, mamba, or conda).\n\n"
            "Run Setup first (Setup.bat / Setup.command / Setup.sh in the suite folder)\n"
            "to set up the worm_suite environment.")
        sys.exit(1)

    if "worm_suite" not in subprocess.run(
            [_tool, "env", "list"], capture_output=True, text=True).stdout:
        _show_error(
            "The worm_suite environment has not been created yet.\n\n"
            "Run Setup first (Setup.bat / Setup.command / Setup.sh in the suite folder).")
        sys.exit(1)

    os.execvp(_tool, [_tool, "run", "-n", "worm_suite", "python"] + sys.argv)

# This file lives in <suite>/setup/; the suite root is one level up.
_GPU_CACHE = Path(__file__).resolve().parent.parent / '.gpu_config'
# GFX versions compiled into PyTorch ROCm wheels, newest first
_GFX_CANDIDATES = ['11.0.2', '11.0.0', '10.3.0', '9.4.0', '9.0.10', '9.0.6']
_GPU_PROBE = (
    'import torch; t=torch.zeros(1,device="cuda"); '
    'assert (t+1).item()==1.0'
)

def _probe_gfx(ver: str | None) -> bool:
    """Run _GPU_PROBE in a subprocess with HSA_OVERRIDE_GFX_VERSION=ver."""
    env = os.environ.copy()
    if ver:
        env['HSA_OVERRIDE_GFX_VERSION'] = ver
    else:
        env.pop('HSA_OVERRIDE_GFX_VERSION', None)
    r = subprocess.run([sys.executable, '-c', _GPU_PROBE],
                       env=env, capture_output=True, timeout=20)
    return r.returncode == 0

def _set_hsa_override():
    """Detect the HSA_OVERRIDE_GFX_VERSION needed for this GPU and set it in
    os.environ so every child process inherits it with a fresh HSA context.
    Result is cached in .gpu_config; probe only runs when cache is missing."""
    if 'HSA_OVERRIDE_GFX_VERSION' in os.environ:
        return

    # Read cache
    cached = None
    if _GPU_CACHE.exists():
        cached = _GPU_CACHE.read_text().strip()
        if cached == 'none':
            return  # previously confirmed: no override needed
        os.environ['HSA_OVERRIDE_GFX_VERSION'] = cached
        return

    # No cache — probe (runs once, takes a few seconds).
    # Do NOT check torch.cuda.is_available() here: AMD RDNA3 (gfx1102) and
    # other GFX versions not natively in the ROCm PyTorch wheel report
    # is_available()=False until HSA_OVERRIDE_GFX_VERSION is set, so checking
    # first causes a premature bail-out and the override is never applied.

    # Try without override first (works for NVIDIA and natively-supported AMD)
    if _probe_gfx(None):
        _GPU_CACHE.write_text('none')
        return

    # Try each GFX version until one works (needed for RDNA3 etc.)
    for ver in _GFX_CANDIDATES:
        if _probe_gfx(ver):
            os.environ['HSA_OVERRIDE_GFX_VERSION'] = ver
            _GPU_CACHE.write_text(ver)
            return

_set_hsa_override()

import tkinter as tk
from tkinter import ttk, messagebox

SUITE_DIR = Path(__file__).resolve().parent.parent  # <suite>/setup/launcher.py -> <suite>

CATEGORIES = [
    ("Tracking Pipeline", [
        ("Track Preview  (tune params on single directory)", SUITE_DIR / "tracking" / "track_preview.py"),
        ("Batch Tracking — Food",                            SUITE_DIR / "tracking" / "batch_tracking_food.py"),
        ("Batch Tracking — Food (GPU, experimental)",       SUITE_DIR / "tracking" / "batch_tracking_gpu_accel_food.py"),
        ("Batch Tracking — Opto",                           SUITE_DIR / "tracking" / "batch_tracking_opto.py"),
        ("Track Editor — Food",                             SUITE_DIR / "tracking" / "track_editor_food.py"),
        ("Track Editor — Opto",                             SUITE_DIR / "tracking" / "track_editor_opto.py"),
    ]),
    ("Analysis Prep", [
        ("Mask Border — Food Encounter",                    SUITE_DIR / "food_analysis" / "automatic_mask_borders.py"),
        ("Prep Track Data  (collect finished tracks, add PC#)", SUITE_DIR / "tracking" / "prep_track_data.py"),
        ("Merge Files  (wide → long composite.csv)",        SUITE_DIR / "tracking" / "merge_files.py"),
    ]),
    ("Food Encounter Analysis", [
        ("Bootstrap",                   SUITE_DIR / "food_analysis" / "bootstrap_food_vectorized.py"),
        ("Permutation Testing",         SUITE_DIR / "food_analysis" / "permutation_food.py"),
        ("Graph Viewer",                SUITE_DIR / "food_analysis" / "graph_viewer_food.py"),
    ]),
    ("Opto Analysis", [
        ("Bootstrap",                SUITE_DIR / "opto_analysis" / "bootstrap_opto_vectorized.py"),
        ("Permutation Testing",      SUITE_DIR / "opto_analysis" / "permutation_opto.py"),
        ("Graph Viewer",             SUITE_DIR / "opto_analysis" / "graph_viewer_opto.py"),
    ]),
]

def launch(script: Path):
    if not script.exists():
        messagebox.showerror("Not found", f"Script not found:\n{script}")
        return
    # setup/icon_hook makes every window the tool opens use the worm icon;
    # children of the tool inherit it through PYTHONPATH too.
    env = os.environ.copy()
    hook = str(SUITE_DIR / "setup" / "icon_hook")
    env["PYTHONPATH"] = os.pathsep.join(p for p in (hook, env.get("PYTHONPATH")) if p)
    subprocess.Popen([sys.executable, str(script)], cwd=str(script.parent), env=env)


class AccordionSection(ttk.Frame):
    def __init__(self, parent, title: str, tools: list, **kwargs):
        super().__init__(parent, **kwargs)
        self.expanded = tk.BooleanVar(value=True)

        # Header button
        self.header = tk.Button(
            self,
            text=f"  ▼  {title}",
            anchor="w",
            font=("TkDefaultFont", 10, "bold"),
            bg="#2b2b2b",
            fg="#ffffff",
            activebackground="#3c3c3c",
            activeforeground="#ffffff",
            bd=0,
            padx=8,
            pady=6,
            cursor="hand2",
            command=self.toggle,
        )
        self.header.pack(fill="x")

        # Script buttons container
        self.body = ttk.Frame(self)
        self.body.pack(fill="x")

        for label, script in tools:
            btn = tk.Button(
                self.body,
                text=f"      {label}",
                anchor="w",
                font=("TkDefaultFont", 9),
                bg="#f5f5f5",
                fg="#222222",
                activebackground="#ddeeff",
                activeforeground="#000000",
                bd=0,
                padx=8,
                pady=5,
                cursor="hand2",
                command=lambda s=script: launch(s),
            )
            btn.pack(fill="x", pady=1)

    def toggle(self):
        if self.expanded.get():
            self.body.pack_forget()
            self.header.config(text=self.header.cget("text").replace("▼", "▶"))
            self.expanded.set(False)
        else:
            self.body.pack(fill="x")
            self.header.config(text=self.header.cget("text").replace("▶", "▼"))
            self.expanded.set(True)


class Launcher(tk.Tk):
    def __init__(self):
        # Fixed window class so Linux docks can match it to SWT_Worm_Suite.desktop
        super().__init__(className="SWTWormSuite")
        self.title("SWT Worm Suite")
        self._set_icon()
        self.resizable(False, False)
        self.configure(bg="#1e1e1e")

        ttk.Style(self).theme_use("clam")

        # Title bar
        title_frm = tk.Frame(self, bg="#1e1e1e")
        title_frm.pack(fill="x", padx=16, pady=(16, 10))
        tk.Label(
            title_frm,
            text="SWT Worm Suite",
            font=("TkDefaultFont", 15, "bold"),
            bg="#1e1e1e",
            fg="#ffffff",
        ).pack(anchor="w")
        tk.Label(
            title_frm,
            text="Select a tool to launch",
            font=("TkDefaultFont", 9),
            bg="#1e1e1e",
            fg="#888888",
        ).pack(anchor="w")

        # Accordion sections
        for title, tools in CATEGORIES:
            section = AccordionSection(self, title, tools, style="TFrame")
            section.pack(fill="x", padx=12, pady=4)

        # Footer
        tk.Label(
            self,
            text="Each tool opens in its own window",
            font=("TkDefaultFont", 8),
            bg="#1e1e1e",
            fg="#555555",
        ).pack(pady=(8, 12))


    def _set_icon(self):
        """Worm icon for the window / taskbar / Dock (cosmetic: never fatal)."""
        try:
            self._icon = tk.PhotoImage(file=str(SUITE_DIR / "setup" / "icon" / "worm.png"))
            self.iconphoto(True, self._icon)
        except Exception:
            pass


def main():
    if sys.platform == "win32":
        # Own taskbar identity, so Windows shows the worm, not python.exe's icon
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SWT.WormSuite")
        except Exception:
            pass
    app = Launcher()
    app.mainloop()


if __name__ == "__main__":
    main()
