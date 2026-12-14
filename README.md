# SWT Worm Suite — Local (conda)

Unified analysis suite for C. elegans tracking, food encounter analysis, and optogenetics experiments.
Runs natively on Windows, Mac, and Linux using an isolated conda environment — no Docker, no browser, full access to all drives and USB storage.

---

## Quick Start

### Clone (first time)

> **macOS only:** `git` on macOS is part of Xcode Command Line Tools. On a fresh Mac or after an OS upgrade, you may need to install CLT and accept the license before `git clone` works:
> ```bash
> xcode-select --install
> sudo xcodebuild -license accept
> ```
> If CLT are already installed but you still see a license error, just run the `xcodebuild` line.

```
git clone --recurse-submodules https://github.com/cbainbri/SWT_worm_suite_conda.git
```

### Install (first time only)

The suite folder has one Setup file per OS. Each just runs the real setup scripts in `setup/`:

| OS | Run |
|---|---|
| Windows | double-click `Setup.bat` |
| Mac | double-click `Setup.command` (or `./Setup.command` in a terminal) |
| Linux | `./Setup.sh` in a terminal (or `bash Setup.sh`) |

When setup succeeds it puts **one launcher for your OS** in the suite folder (`Windows_launcher.bat`, `Mac_launcher.command` or `Linux_launcher.sh`). That's the file you use from then on.

**Windows** — double-click `Setup.bat`

> No prerequisites. If Miniconda is not already installed, setup downloads and installs it automatically (~100 MB, one-time). It then opens the setup wizard to configure your environment.
>
> **Note:** Windows has a known issue where typing `python` in a plain Command Prompt opens the Microsoft Store instead of running Python. The `.bat` launchers in this project bypass that problem entirely — you never need to type `python` in a terminal on Windows.

**Mac / Linux prerequisites**

> **AMD GPU (ROCm) — Linux only — install before running setup**
>
> ROCm must be on your system before setup runs, otherwise the AMD GPU option won't work. Skip this if you have NVIDIA, Apple Silicon, or no GPU.
>
> **Ubuntu / Debian:**
> ```bash
> sudo apt update
> wget https://repo.radeon.com/amdgpu-install/latest/ubuntu/jammy/amdgpu-install_6.2.60200-1_all.deb
> sudo apt install ./amdgpu-install_6.2.60200-1_all.deb
> sudo amdgpu-install --usecase=rocm
> sudo usermod -a -G render,video $USER
> # Log out and back in, then verify:
> rocm-smi
> ```
>
> **Fedora / RHEL:**
> ```bash
> sudo dnf install https://repo.radeon.com/amdgpu-install/latest/rhel/9.4/amdgpu-install-6.2.60200-1.el9.noarch.rpm
> sudo amdgpu-install --usecase=rocm
> sudo usermod -a -G render,video $USER
> # Log out and back in, then verify:
> rocm-smi
> ```
>
> For current ROCm install instructions see: https://rocm.docs.amd.com/en/latest/deploy/linux/

**Mac** — double-click `Setup.command`. **Linux** — run in a terminal:
```
./Setup.sh
```
Detects your GPU and installs micromamba, creates the isolated `worm_suite` environment, and downloads the SAM model weights (~1.2 GB). Takes 10–20 minutes on first run.

> **macOS:** No Python download needed — the `python3` that comes with Xcode Command Line Tools (installed in the Clone step above) is all setup needs. The suite itself runs on the newer Python inside the `worm_suite` environment that setup creates.
>
> Because Apple's built-in Python ships an outdated Tk that can't draw windows on recent macOS, setup runs as a terminal prompt on a Mac: pick your GPU by number, or press Enter to accept the detected one. You may see a `DEPRECATION WARNING: The system version of Tk is deprecated` message first — it's harmless.

Opens a GUI window if a working Tkinter is available; otherwise falls back to an interactive terminal prompt — no prerequisites either way. To force the terminal prompt on any system, add `--cli` (e.g. `./Setup.sh --cli`).

### Every launch after that

| OS | Run |
|---|---|
| Windows | double-click `Windows_launcher.bat` |
| Mac | double-click `Mac_launcher.command` |
| Linux | `./Linux_launcher.sh` |

These files are created by setup (and ignored by git). They only call the real launcher, `setup/launcher.py`, so updates reach them automatically. You can also run `python3 setup/launcher.py` directly — any `python3` works, including the built-in macOS one, because the launcher switches itself into the `worm_suite` environment before opening its window.

**Launcher missing?** (e.g. after pulling this layout onto an existing install, or if you deleted it) — recreate it without reinstalling anything:

| OS | Run |
|---|---|
| Windows | `Setup.bat --launcher-only` |
| Mac | `./Setup.command --launcher-only` |
| Linux | `./Setup.sh --launcher-only` |

---

## Tools

### Tracking Pipeline
| Script | Purpose |
|---|---|
| `track_preview.py` | Tune tracking parameters on a single directory before batch runs |
| `batch_tracking_food.py` | Batch track food encounter experiments |
| `batch_tracking_gpu_accel_food.py` | Experimental GPU version for benchmarking; writes `tracks_debug.csv` instead of `tracks.csv` |
| `batch_tracking_opto.py` | Batch track optogenetics experiments |
| `track_editor_food.py` | Manually correct food encounter tracks |
| `track_editor_opto.py` | Manually correct opto tracks |

### Analysis Prep
| Script | Purpose |
|---|---|
| `automatic_mask_borders.py` | Food encounter only: draw or auto-generate the food mask using SAM (do this before merging) |
| `prep_track_data.py` | Collect each experiment folder's finished track file into one folder as `PC#_<folder name>.csv` |
| `merge_files.py` | Convert wide-format CSVs (food or opto) to the long-format `composite.csv` |

### Food Encounter Analysis
| Script | Purpose |
|---|---|
| `bootstrap_food_vectorized.py` | Curve fitting with bootstrap bagging (the launcher's **Bootstrap** button) |
| `bootstrap_food.py` | Legacy, not in the launcher: older non-vectorized version, kept only to reproduce old runs. Its random draws are unreliable on Linux |
| `permutation_food.py` | Permutation testing on bootstrap results |
| `graph_viewer_food.py` | Visualize fits, traces, and violin plots |

### Opto Analysis
| Script | Purpose |
|---|---|
| `bootstrap_opto_vectorized.py` | Decay-recovery curve fitting with bootstrap bagging, median across animals (the launcher's **Bootstrap** button) |
| `bootstrap_opto.py` | Legacy, not in the launcher: older version that averages animals with the mean (gives different `A_rec`/`tau_rec`), kept only to reproduce old runs. Its random draws are unreliable on Linux |
| `permutation_opto.py` | Permutation testing on bootstrap results |
| `graph_viewer_opto.py` | Visualize bootstrap results |

---

## Updating the analysis scripts

The `tracking/`, `food_analysis/`, and `opto_analysis/` directories are git submodules pointing to their own source repos. To pull the latest scripts from all three at once, run:

```
python3 setup/update.py
```
(Windows: double-click `setup\windows_update.bat`.)

Or run the git command directly:

```
git submodule update --remote
git commit -m "update submodules"
```

---

## Why a conda environment?

All scripts run through the isolated `worm_suite` conda environment — never your system Python.
- No dependency conflicts with anything else on your machine
- Full native access to all drives and USB storage (plug in, browse to it — done)
- GPU acceleration works directly with your installed drivers
- Works on Windows, Mac (Intel + Apple Silicon), and Linux

**Windows** uses Miniconda (installed by `Setup.bat`) to manage the environment.
**Mac/Linux** uses micromamba (installed automatically by setup).
Both produce the same isolated `worm_suite` environment.

## GPU

Selected during setup. To switch GPU type later, just run setup again — it reinstalls torch without recreating the full environment.

### NVIDIA (CUDA)
Drivers installed normally via your OS or nvidia.com. Setup handles the rest.

### Apple Silicon (MPS)
No extra steps — Metal is built into macOS.

### AMD (ROCm) — Linux only
Install ROCm before running setup — see the [AMD GPU prerequisite block](#install-first-time-only) in the Install section above. After ROCm is installed, run `./Setup.sh` and select **AMD GPU (ROCm)**. PyTorch exposes ROCm through the same CUDA API — `torch.cuda.is_available()` returns `True` on a working ROCm system.

> ROCm is not part of Mesa. Mesa handles display/rendering and is already on your system. ROCm is a separate compute stack.

AMD GPU is **not supported on macOS** — select CPU instead.
