#!/usr/bin/env python3
"""
SWT Worm Suite (conda) — Setup
Finds or installs a conda tool (micromamba / mamba / conda), creates the
worm_suite environment, and downloads SAM weights.
Run once, via the Setup file for your OS in the suite folder:
    Windows: Setup.bat      Mac: Setup.command      Linux: ./Setup.sh
(or directly: python3 setup/setup.py)

On success it writes a launcher for this OS into the suite folder
(Windows_launcher.bat / Mac_launcher.command / Linux_launcher.sh).

Options:
    --cli            terminal prompts instead of the GUI window
    --launcher-only  only (re)create that launcher; skip the install
"""
from __future__ import annotations
import io
import os
import platform
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
try:
    import tkinter as tk
    from tkinter import messagebox, ttk
    _HAS_TK = True
except ModuleNotFoundError:
    _HAS_TK = False

# Apple's system Python ships Tk 8.5, which often shows a blank/no window on
# modern macOS — use the terminal flow there (or whenever --cli is passed).
_OLD_MAC_TK = (_HAS_TK and platform.system() == "Darwin"
               and float(tk.TkVersion) < 8.6)
_USE_GUI = _HAS_TK and not _OLD_MAC_TK and "--cli" not in sys.argv

SUITE_DIR = Path(__file__).resolve().parent.parent  # <suite>/setup/setup.py -> <suite>
ENV_NAME  = "worm_suite"

# ─── Conda tool detection ─────────────────────────────────────────────────────

def find_conda_tool() -> tuple[Path, str] | tuple[None, None]:
    """
    Find the best available conda-compatible tool.
    Returns (path, tool_name) or (None, None).
    Priority: micromamba > mamba > conda
    """
    system = platform.system()

    # 1. Check PATH first (covers activated base envs, Homebrew, etc.)
    which = "where" if system == "Windows" else "which"
    for tool in ("micromamba", "mamba", "conda"):
        try:
            r = subprocess.run([which, tool], capture_output=True, text=True)
            if r.returncode == 0:
                p = Path(r.stdout.strip().splitlines()[0])
                if p.exists():
                    return p, tool
        except FileNotFoundError:
            pass

    # 2. Check common install locations
    home = Path.home()
    if system == "Windows":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        candidates = [
            (local / "micromamba" / "micromamba.exe",        "micromamba"),
            (home  / "micromamba" / "micromamba.exe",         "micromamba"),
            (home  / "mambaforge" / "Scripts" / "mamba.exe",  "mamba"),
            (home  / "miniforge3" / "Scripts" / "mamba.exe",  "mamba"),
            (home  / "miniconda3" / "Scripts" / "conda.exe",  "conda"),
            (home  / "anaconda3"  / "Scripts" / "conda.exe",  "conda"),
            (home  / "Miniconda3" / "Scripts" / "conda.exe",  "conda"),
            (home  / "Anaconda3"  / "Scripts" / "conda.exe",  "conda"),
        ]
    elif system == "Darwin":
        candidates = [
            (home / ".local" / "bin" / "micromamba",      "micromamba"),
            (home / "micromamba" / "bin" / "micromamba",  "micromamba"),
            (home / "mambaforge" / "bin" / "mamba",       "mamba"),
            (home / "miniforge3" / "bin" / "mamba",       "mamba"),
            (Path("/opt/homebrew/bin/mamba"),              "mamba"),
            (Path("/usr/local/bin/mamba"),                 "mamba"),
            (home / "miniconda3" / "bin" / "conda",       "conda"),
            (home / "anaconda3"  / "bin" / "conda",       "conda"),
            (home / "miniforge3" / "bin" / "conda",       "conda"),
            (Path("/opt/anaconda3/bin/conda"),             "conda"),
            (Path("/opt/miniconda3/bin/conda"),            "conda"),
        ]
    else:  # Linux
        candidates = [
            (home / ".local" / "bin" / "micromamba",      "micromamba"),
            (home / "micromamba" / "bin" / "micromamba",  "micromamba"),
            (home / "mambaforge" / "bin" / "mamba",       "mamba"),
            (home / "miniforge3" / "bin" / "mamba",       "mamba"),
            (Path("/usr/bin/mamba"),                       "mamba"),
            (home / "miniconda3" / "bin" / "conda",       "conda"),
            (home / "anaconda3"  / "bin" / "conda",       "conda"),
            (home / "miniforge3" / "bin" / "conda",       "conda"),
            (Path("/usr/bin/conda"),                       "conda"),
        ]

    for path, tool in candidates:
        if path.exists():
            return path, tool

    return None, None


# ─── Micromamba fallback install ──────────────────────────────────────────────

MICROMAMBA_URLS = {
    ("Windows", "AMD64"):   "https://micro.mamba.pm/api/micromamba/win-64/latest",
    ("Windows", "x86_64"):  "https://micro.mamba.pm/api/micromamba/win-64/latest",
    ("Darwin",  "arm64"):   "https://micro.mamba.pm/api/micromamba/osx-arm64/latest",
    ("Darwin",  "x86_64"):  "https://micro.mamba.pm/api/micromamba/osx-64/latest",
    ("Linux",   "x86_64"):  "https://micro.mamba.pm/api/micromamba/linux-64/latest",
    ("Linux",   "aarch64"): "https://micro.mamba.pm/api/micromamba/linux-aarch64/latest",
}

def micromamba_install_path() -> Path:
    if platform.system() == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "micromamba" / "micromamba.exe"
    return Path.home() / ".local" / "bin" / "micromamba"

def install_micromamba() -> Path:
    key = (platform.system(), platform.machine())
    url = MICROMAMBA_URLS.get(key)
    if not url:
        raise RuntimeError(f"No micromamba binary available for {key}")
    print("Downloading micromamba...")
    with urllib.request.urlopen(url) as resp:
        data = resp.read()
    dest = micromamba_install_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2") as tar:
        member = tar.getmember(
            "Library/bin/micromamba.exe" if platform.system() == "Windows"
            else "bin/micromamba"
        )
        dest.write_bytes(tar.extractfile(member).read())
    if platform.system() != "Windows":
        os.chmod(dest, 0o755)
    print(f"micromamba installed at {dest}")
    return dest


def env_exists(tool_path: Path) -> bool:
    r = subprocess.run([str(tool_path), "env", "list"], capture_output=True, text=True)
    return ENV_NAME in r.stdout


# ─── GPU Detection ────────────────────────────────────────────────────────────

def detect_gpu() -> str:
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        return "mps"
    try:
        if subprocess.run(["nvidia-smi"], capture_output=True, timeout=5).returncode == 0:
            return "cuda"
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    try:
        if subprocess.run(["rocm-smi"], capture_output=True, timeout=5).returncode == 0:
            return "rocm"
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return "cpu"

TORCH_URLS = {
    "cpu":  "https://download.pytorch.org/whl/cpu",
    "cuda": "https://download.pytorch.org/whl/cu121",
    "rocm": "https://download.pytorch.org/whl/rocm6.2",
    "mps":  None,
}

GPU_OPTIONS = [
    ("cpu",  "CPU only  (works on all machines)"),
    ("cuda", "NVIDIA GPU  (CUDA)"),
    ("rocm", "AMD GPU  (ROCm)"),
    ("mps",  "Apple Silicon  (MPS — M1/M2/M3)"),
]
GPU_LABELS = {k: v for k, v in GPU_OPTIONS}

# ─── UI ───────────────────────────────────────────────────────────────────────

_TkBase = tk.Tk if _HAS_TK else object

class SetupApp(_TkBase):
    def __init__(self, detected_gpu: str, found_tool: str | None, tool_path: Path | None):
        super().__init__()
        self.title("SWT Worm Suite — Local Setup")
        self.resizable(False, False)
        self.configure(bg="#1e1e1e")
        self.gpu_var = tk.StringVar(value=detected_gpu)

        pad = {"padx": 20, "pady": 6}

        tk.Label(self, text="SWT Worm Suite — Local Setup",
                 font=("TkDefaultFont", 14, "bold"),
                 bg="#1e1e1e", fg="#ffffff").pack(pady=(20, 4))

        if found_tool:
            subtitle = f"Using {found_tool} to create the isolated worm_suite environment."
        else:
            subtitle = "No conda tool found — will install micromamba automatically."
        tk.Label(self, text=subtitle,
                 font=("TkDefaultFont", 9), bg="#1e1e1e", fg="#888888").pack()

        ttk.Separator(self, orient="horizontal").pack(fill="x", padx=20, pady=14)

        # Tool detection status
        tool_frame = tk.Frame(self, bg="#2b2b2b")
        tool_frame.pack(fill="x", padx=20, pady=(0, 6))
        if found_tool:
            tool_text = f"  {found_tool}  —  {tool_path}"
            tool_color = "#88cc88"
        else:
            tool_text = "  No conda tool found — micromamba will be installed"
            tool_color = "#ccaa44"
        tk.Label(tool_frame, text=tool_text,
                 font=("TkDefaultFont", 9, "italic"),
                 bg="#2b2b2b", fg=tool_color, anchor="w").pack(fill="x", padx=10, pady=8)

        # GPU detection status
        gpu_frame = tk.Frame(self, bg="#2b2b2b")
        gpu_frame.pack(fill="x", padx=20, pady=(0, 10))
        gpu_status = "Detected" if detected_gpu != "cpu" else "No GPU detected — defaulting to"
        tk.Label(gpu_frame,
                 text=f"  {gpu_status}: {GPU_LABELS.get(detected_gpu, detected_gpu)}",
                 font=("TkDefaultFont", 9, "italic"),
                 bg="#2b2b2b", fg="#aaaaaa", anchor="w").pack(fill="x", padx=10, pady=8)

        tk.Label(self, text="Select GPU type:",
                 font=("TkDefaultFont", 10, "bold"),
                 bg="#1e1e1e", fg="#cccccc", anchor="w").pack(fill="x", **pad)

        for value, label in GPU_OPTIONS:
            tk.Radiobutton(self, text=label, variable=self.gpu_var, value=value,
                           font=("TkDefaultFont", 9),
                           bg="#1e1e1e", fg="#dddddd", selectcolor="#333333",
                           activebackground="#1e1e1e", activeforeground="#ffffff",
                           anchor="w").pack(fill="x", padx=30, pady=2)

        ttk.Separator(self, orient="horizontal").pack(fill="x", padx=20, pady=14)

        tk.Label(self,
                 text="All scripts run inside the isolated worm_suite environment\n— never touches your system Python.",
                 font=("TkDefaultFont", 8), bg="#1e1e1e", fg="#555555",
                 justify="left", wraplength=360).pack(fill="x", padx=20, pady=(0, 10))

        btn_frame = tk.Frame(self, bg="#1e1e1e")
        btn_frame.pack(fill="x", padx=20, pady=(4, 20))

        tk.Button(btn_frame, text="Cancel", width=12, command=self.destroy,
                  bg="#333333", fg="#cccccc", relief="flat",
                  cursor="hand2").pack(side="right", padx=(6, 0))

        tk.Button(btn_frame, text="Install", width=18, command=self.proceed,
                  bg="#0066cc", fg="#ffffff", activebackground="#0055aa",
                  relief="flat", cursor="hand2",
                  font=("TkDefaultFont", 9, "bold")).pack(side="right")

    def proceed(self):
        gpu = self.gpu_var.get()
        self.destroy()
        run_install(gpu)

# ─── Root launcher ────────────────────────────────────────────────────────────
# Setup writes ONE small launcher for the current OS into the suite folder.
# It only calls the real launcher in setup/, so it never goes stale when the
# code is updated. These file names are listed in .gitignore.

ROOT_LAUNCHERS = {
    "Windows": ("Windows_launcher.bat",
        "@echo off\n"
        ":: Created by Setup. Double-click to launch the SWT Worm Suite.\n"
        ":: The real launcher lives in setup\\ -- this file just calls it.\n"
        'call "%~dp0setup\\windows_launch.bat" %*\n'),
    "Darwin": ("Mac_launcher.command",
        "#!/bin/bash\n"
        "# Created by Setup. Double-click to launch the SWT Worm Suite.\n"
        "# The real launcher lives in setup/ -- this file just calls it.\n"
        'exec /bin/bash "$(dirname "$0")/setup/mac_launch.command" "$@"\n'),
    "Linux": ("Linux_launcher.sh",
        "#!/usr/bin/env bash\n"
        "# Created by Setup. Run ./Linux_launcher.sh to launch the SWT Worm Suite.\n"
        "# The real launcher lives in setup/ -- this file just calls it.\n"
        'cd "$(dirname "$0")" || exit 1\n'
        'exec python3 setup/launcher.py "$@"\n'),
}


def root_launcher_name() -> str:
    return ROOT_LAUNCHERS.get(platform.system(), ROOT_LAUNCHERS["Linux"])[0]


def write_root_launcher() -> Path:
    """Write this OS's launcher into the suite folder (executable on Mac/Linux)."""
    name, body = ROOT_LAUNCHERS.get(platform.system(), ROOT_LAUNCHERS["Linux"])
    dest = SUITE_DIR / name
    with open(dest, "w", newline="\r\n" if name.endswith(".bat") else "\n") as fh:
        fh.write(body)
    if not name.endswith(".bat"):
        os.chmod(dest, 0o755)
    print(f"\nLauncher created: {dest}")
    try:
        add_worm_icon(dest)
    except Exception as exc:          # cosmetic only: never fail setup over it
        print(f"(Could not add the worm icon: {exc})")
    return dest


# ─── Worm icon ────────────────────────────────────────────────────────────────
# Icons live in setup/icon/ (made by setup/make_icon.py). A file's own icon is
# not something git can carry, so Setup puts it on here:
#   Mac:     custom Finder icon on Mac_launcher.command
#   Windows: a "SWT Worm Suite" shortcut (.lnk) with the icon, next to the .bat
#            (.bat files themselves cannot have an icon)
#   Linux:   a SWT_Worm_Suite.desktop file with the icon

ICON_DIR = SUITE_DIR / "setup" / "icon"


def add_worm_icon(launcher: Path) -> None:
    system = platform.system()
    if system == "Darwin":
        png = ICON_DIR / "worm.png"
        js = ('ObjC.import("AppKit");'
              f'var img = $.NSImage.alloc.initWithContentsOfFile({str(png)!r});'
              f'$.NSWorkspace.sharedWorkspace.setIconForFileOptions(img, {str(launcher)!r}, 0);')
        subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                       check=True, capture_output=True)
        print("Worm icon added to the launcher.")
    elif system == "Windows":
        lnk = SUITE_DIR / "SWT Worm Suite.lnk"
        q = lambda p: str(p).replace("'", "''")   # quote for a PowerShell '...' string
        ps = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
              "$s.TargetPath = '{target}';"
              "$s.WorkingDirectory = '{wd}';"
              "$s.IconLocation = '{ico},0';"
              "$s.WindowStyle = 7;"
              "$s.Save()").format(lnk=q(lnk), target=q(launcher), wd=q(SUITE_DIR),
                                  ico=q(ICON_DIR / "worm.ico"))
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       check=True, capture_output=True)
        print(f"Shortcut with worm icon created: {lnk}")
    else:
        desktop = SUITE_DIR / "SWT_Worm_Suite.desktop"
        body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=SWT Worm Suite\n"
            f"Exec=\"{launcher}\"\n"
            f"Path={SUITE_DIR}\n"
            f"Icon={ICON_DIR / 'worm.png'}\n"
            "Terminal=false\n"
            "StartupWMClass=Swtwormsuite\n"  # Tk recases the className

            "Categories=Science;\n")
        desktop.write_text(body)
        os.chmod(desktop, 0o755)
        print(f"Desktop entry with worm icon created: {desktop}")
        # Also put it in the app menu, where it works without "Allow Launching"
        apps = Path.home() / ".local" / "share" / "applications"
        apps.mkdir(parents=True, exist_ok=True)
        (apps / "swt-worm-suite.desktop").write_text(body)
        print("Added SWT Worm Suite to the applications menu.")


def launch_hint() -> str:
    name = root_launcher_name()
    if name.endswith(".sh"):
        return f"run  ./{name}  in the suite folder"
    return f"double-click  {name}  in the suite folder"


# ─── Install ──────────────────────────────────────────────────────────────────

def run_install(gpu: str):
    print(f"\nGPU selected: {gpu}")
    print("=" * 50)

    tool_path, tool_name = find_conda_tool()

    if tool_path:
        print(f"Using {tool_name}: {tool_path}")
    else:
        print("No conda tool found — installing micromamba...")
        tool_path = install_micromamba()
        tool_name = "micromamba"

    if env_exists(tool_path):
        print(f"\nEnvironment '{ENV_NAME}' already exists — skipping create.")
    else:
        print(f"\nCreating environment '{ENV_NAME}' using {tool_name} ...")
        print("This takes 5–15 minutes on first run.\n")
        result = subprocess.run(
            [str(tool_path), "env", "create",
             "-f", str(SUITE_DIR / "environment.yml"), "-y"],
            cwd=str(SUITE_DIR)
        )
        if result.returncode != 0:
            print("\nEnvironment creation failed — check output above.")
            if _USE_GUI:
                _root = tk.Tk(); _root.withdraw()
                messagebox.showerror("Setup Failed", "Environment creation failed.\nCheck the terminal for details.")
                _root.destroy()
            sys.exit(1)

    print(f"\nInstalling PyTorch ({gpu}) ...")
    torch_url = TORCH_URLS.get(gpu)
    if sys.platform == "darwin":
        # macOS: use conda-forge PyTorch. The pip wheel bundles its own
        # libomp.dylib, which clashes with conda-forge's llvm-openmp (used by
        # numpy/scikit-learn) and aborts with "OMP: Error #15 ... libomp.dylib
        # already initialized". The conda-forge build shares the env's copy.
        cmd = [str(tool_path), "install", "-n", ENV_NAME, "-c", "conda-forge",
               "-y", "pytorch>=2.5", "torchvision"]
    elif torch_url:
        cmd = [str(tool_path), "run", "-n", ENV_NAME,
               "pip", "install", "torch", "torchvision",
               "--index-url", torch_url]
    else:
        cmd = [str(tool_path), "run", "-n", ENV_NAME,
               "pip", "install", "torch", "torchvision"]
    subprocess.run(cmd, check=True)

    download_script = SUITE_DIR / "food_analysis" / "download_models.py"
    if not download_script.exists():
        print("\nInitializing submodules ...")
        subprocess.run(
            ["git", "submodule", "update", "--init", "--recursive"],
            cwd=str(SUITE_DIR), check=True
        )

    print("\nDownloading SAM model weights (~1.2 GB) ...")
    subprocess.run(
        [str(tool_path), "run", "-n", ENV_NAME,
         "python", str(download_script)],
        cwd=str(SUITE_DIR / "food_analysis"), check=True
    )

    write_root_launcher()

    print("\n" + "=" * 50)
    print(f"Setup complete! (used: {tool_name})")
    print(f"\nTo launch: {launch_hint()}")

    if _USE_GUI:
        _root = tk.Tk()
        _root.withdraw()
        messagebox.showinfo(
            "Setup Complete — SWT Worm Suite",
            "Installation successful!\n\n"
            f"To launch the suite: {launch_hint()}"
        )
        _root.destroy()


def cli_main(detected_gpu: str, tool_name: str | None, tool_path):
    print("\nSWT Worm Suite — Local Setup")
    print("=" * 50)
    if tool_name:
        print(f"Conda tool : {tool_name}  ({tool_path})")
    else:
        print("Conda tool : none found — micromamba will be installed automatically")
    print(f"Detected   : {GPU_LABELS.get(detected_gpu, detected_gpu)}")
    print()
    for i, (value, label) in enumerate(GPU_OPTIONS, 1):
        marker = " *" if value == detected_gpu else ""
        print(f"  {i}. {label}{marker}")
    print()
    while True:
        raw = input(f"Select GPU [1-{len(GPU_OPTIONS)}, default={detected_gpu}]: ").strip()
        if raw == "":
            gpu = detected_gpu
            break
        if raw.isdigit() and 1 <= int(raw) <= len(GPU_OPTIONS):
            gpu = GPU_OPTIONS[int(raw) - 1][0]
            break
        print("  Invalid choice, try again.")
    print()
    run_install(gpu)


def main():
    if "--launcher-only" in sys.argv:
        # Recreate the root launcher without touching the environment.
        write_root_launcher()
        print(f"To launch: {launch_hint()}")
        return
    detected_gpu = detect_gpu()
    tool_path, tool_name = find_conda_tool()
    if _USE_GUI:
        app = SetupApp(detected_gpu, tool_name, tool_path)
        app.mainloop()
    else:
        cli_main(detected_gpu, tool_name, tool_path)


if __name__ == "__main__":
    main()
