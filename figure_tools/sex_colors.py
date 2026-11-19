#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lab colour scheme (user rule 2026-11-15): one colour per sex, WT and mutant
alike, on every tab and in every export.

    Herm  #BE1E2D      Male  #2E3192

Dwell and Roam use the same colour.  The LDA scatter is NOT part of this
scheme: it keeps its original colours (user, 2026-11-15) — see LDA_CLASS_COLORS
in worm_graph_viewer_v1.py.  lda_color / LDA_TINT below are unused leftovers.

Used by worm_graph_viewer_v1.py (defaults) and figure_arranger.py (recolouring
panels in saved .wfig layouts).
"""

import re

import matplotlib.colors as mcolors

HERM_COLOR = "#BE1E2D"
MALE_COLOR = "#2E3192"

LDA_TINT = {("WT", "Dwell"): 0.0, ("WT", "Roam"): 0.30,
            ("mut", "Dwell"): 0.55, ("mut", "Roam"): 0.75, ("mut", None): 0.55}

_GROUP_RE = re.compile(r"\b(Herm|Male)([A-Za-z0-9\-]*)")


def tint(hex_color: str, f: float) -> str:
    """Mix a colour with white (f = 0 unchanged, 1 = white)."""
    r, g, b = mcolors.to_rgb(hex_color)
    return mcolors.to_hex((r + (1 - r) * f, g + (1 - g) * f, b + (1 - b) * f))


def sex_of(name: str):
    """'Herm' / 'Male' from a group or label ('HermWT', 'Male Dwell'), else None."""
    m = _GROUP_RE.search(str(name))
    return m.group(1) if m else None


def sex_color(name: str, fallback: str = "#888888") -> str:
    sx = sex_of(name)
    return HERM_COLOR if sx == "Herm" else MALE_COLOR if sx == "Male" else fallback


def is_wt(name: str) -> bool:
    """True for WT groups / WT class labels ('HermWT', 'WT Herm Dwell', 'Herm Dwell')."""
    m = _GROUP_RE.search(str(name))
    if m is None:
        return False
    rest = m.group(2)
    return rest in ("", "WT") or "WT" in str(name)


def lda_color(name: str, state=None) -> str:
    """LDA scatter / ellipse colour for a group (or class) and state."""
    base = sex_color(name)
    key = ("WT" if is_wt(name) else "mut", state if state in ("Dwell", "Roam") else None)
    if key == ("WT", None):
        return base
    return tint(base, LDA_TINT.get(key, 0.55))


def class_colors() -> dict:
    """Sex x State colours (LDA WT classes, Turn Angle 'colour by state')."""
    return {"Herm.Dwell": HERM_COLOR, "Herm.Roam": tint(HERM_COLOR, LDA_TINT[("WT", "Roam")]),
            "Male.Dwell": MALE_COLOR, "Male.Roam": tint(MALE_COLOR, LDA_TINT[("WT", "Roam")]),
            "Male.Tail Chase": "#33A02C"}
