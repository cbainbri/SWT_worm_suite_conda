#!/usr/bin/env python3
"""
Draw the SWT Worm Suite icon and write it in every format the launchers use:
  setup/icon/worm.png   (1024 px; Tk window/Dock icon, Linux .desktop, Mac file icon)
  setup/icon/worm.ico   (Windows shortcut icon)
  setup/icon/worm.icns  (Mac, only when run on a Mac -- needs iconutil)

The outputs are committed, so this only needs re-running to change the design:
  micromamba run -n worm_suite python setup/make_icon.py
"""
from __future__ import annotations
import math
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent / "icon"
SS = 4                      # supersample factor for smooth edges
SIZE = 1024
BG = (30, 30, 30, 255)      # matches the launcher window (#1e1e1e)
BODY = (232, 196, 160)      # pale worm
BODY_DARK = (186, 140, 104) # shading along the lower edge
GUT = (150, 108, 80)


def draw(size: int = SIZE) -> Image.Image:
    S = size * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded-square tile (macOS-style margin so it sits right in the Dock)
    m = int(S * 0.09)
    d.rounded_rectangle([m, m, S - m, S - m], radius=int(S * 0.19), fill=BG)

    # Worm body: a sine wave, fat in the middle, tapered at both ends
    n = 400
    length, amp, waves = S * 0.62, S * 0.085, 1.5
    max_r = S * 0.046
    tilt = math.radians(-28)            # rises toward the head (upper right)
    cos_t, sin_t = math.cos(tilt), math.sin(tilt)
    pts = []
    for i in range(n + 1):
        t = i / n
        u = length * (t - 0.5)
        v = amp * math.sin(2 * math.pi * waves * t)
        x = S * 0.5 + u * cos_t - v * sin_t
        y = S * 0.5 + u * sin_t + v * cos_t
        taper = math.sin(math.pi * t) ** 0.5
        r = max_r * (0.28 + 0.72 * taper)
        pts.append((x, y, r))

    # Shadow, dark edge, then body (offset up) for a little depth
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for x, y, r in pts:
        sd.ellipse([x - r, y - r + S * 0.02, x + r, y + r + S * 0.02], fill=(0, 0, 0, 110))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(S * 0.012)))
    d = ImageDraw.Draw(img)
    for x, y, r in pts:
        d.ellipse([x - r, y - r, x + r, y + r], fill=BODY_DARK)
    for x, y, r in pts:
        rr = r * 0.86
        d.ellipse([x - rr, y - rr - r * 0.12, x + rr, y + rr - r * 0.12], fill=BODY)

    # Gut line down the middle of the body (skips the head and tail tips)
    gut = [(x, y - r * 0.12) for x, y, r in pts[int(n * 0.16):int(n * 0.90)]]
    d.line(gut, fill=GUT, width=int(S * 0.012), joint="curve")

    # Pharynx bulb + head on the right end
    hx, hy, hr = pts[int(n * 0.93)]
    br = hr * 0.42
    d.ellipse([hx - br, hy - br - hr * 0.12, hx + br, hy + br - hr * 0.12], fill=GUT)

    return img.resize((size, size), Image.LANCZOS)


def main():
    OUT.mkdir(exist_ok=True)
    big = draw(SIZE)
    big.save(OUT / "worm.png")
    big.save(OUT / "worm.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    print("wrote", OUT / "worm.png")
    print("wrote", OUT / "worm.ico")

    if platform.system() == "Darwin" and shutil.which("iconutil"):
        with tempfile.TemporaryDirectory() as tmp:
            iconset = Path(tmp) / "worm.iconset"
            iconset.mkdir()
            for s in (16, 32, 128, 256, 512):
                big.resize((s, s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
                big.resize((2 * s, 2 * s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")
            subprocess.run(["iconutil", "-c", "icns", str(iconset),
                            "-o", str(OUT / "worm.icns")], check=True)
        print("wrote", OUT / "worm.icns")


if __name__ == "__main__":
    main()
