#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Figure Arranger tab for the food / opto graph viewers (copied from
worm_graph_viewer_v1 on 2026-11-19 and maintained separately here).

The host viewer (`app`) provides:
  experiment_names() -> list      experiments the template build can pick from
  current_experiment() -> str     pre-selected in that list
  build_figure(recipes, exp, place, done)   redraw each recipe's tab for exp
  export_figure_data(items, base, ext, done) write each panel's plotted data
  export_dpi()                    raster DPI (PNG export, rasterised layers)
  xlsx_ok                         True if .xlsx export is available
  recolor_on_load                 False: keep the viewer's colours (v1: True)
Plots tag their axes with ax._arr_kind = "violin" | "trace" | "scatter" so
panel sizes follow one standard per kind (mm per violin, trace width, ...).

Every graph tab can "send" its current figure here.  Each subplot becomes one
panel, stripped to the axes, tick numbers, axis titles and the data (titles,
suptitles and legends removed).  Colour scales (colorbars) and categorical
legends become separate elements, and an element is added only ONCE for all
panels that share the same scale / legend entries.

Panels are kept as live matplotlib figures (deep copies made with pickle), so
the export is genuinely vector: SVG always, PDF when `pypdf` is installed,
PNG at the sidebar DPI.  Font sizes are set in points, independent of panel
size, so a figure built at 85 / 180 mm journal width has true 6–8 pt text.
"""

import io
import math
import pickle
import os
import json
import re
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Dict, List, Optional, Tuple

import numpy as np
from svg_export import name_artists, save_editable_svg
import sex_colors as _sc
import matplotlib.colors as mcolors
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.contour import ContourSet
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

try:
    from PIL import Image, ImageTk
    PIL_OK = True
except ImportError:          # pragma: no cover
    PIL_OK = False

try:
    from pypdf import PdfReader, PdfWriter, Transformation, PageObject
    PYPDF_OK = True
except ImportError:
    PYPDF_OK = False

MM_PER_IN = 25.4
PT_PER_MM = 72.0 / MM_PER_IN

PAGE_PRESETS = {
    "85 mm (single column)": 85.0,
    "180 mm (double column)": 180.0,
    "Custom": None,
}

# Colorbar labels for tabs whose plot has no colorbar of its own
_CBAR_LABEL_HINTS = {
    "Transition Matrix": "Mean transition probability",
}


# ─────────────────────────────────────────────────────────────────────────────
# Panel model
# ─────────────────────────────────────────────────────────────────────────────
class Panel:
    """One element on the page: a plot, a colorbar or a legend."""

    def __init__(self, pid: int, kind: str, name: str, blob: bytes = b"",
                 spec: Optional[dict] = None, key=None):
        self.id = pid
        self.kind = kind            # "plot" | "colorbar" | "legend"
        self.name = name
        self.blob = blob            # pickled single-axes Figure ("plot")
        self.spec = spec or {}      # colorbar / legend description
        self.key = key              # shared-scale key (colorbar/legend)
        self.cbar_key = None        # plot -> key of its colour scale
        self.legend_key = None      # plot -> key of its legend
        self.x = self.y = 0.0       # mm, page top-left origin
        self.w, self.h = 55.0, 45.0
        # pinned = placed by hand (drag / resize / typed x y w h, or a layout
        # saved before row layout): keeps its box.  Unpinned panels are laid
        # out in rows from their content (see FigureArranger._flow).
        self.pinned = False
        # recipe = where the panel came from (tab + every setting) so a
        # template can rebuild it for another experiment (2026-11-18)
        self.recipe: Optional[dict] = None
        # block = which experiment of a multi-experiment build the panel
        # belongs to; every block starts on a new row and repeats Per row
        self.block: Optional[str] = None
        # runtime caches (not saved)
        self._fig: Optional[Figure] = None
        self._img = None
        self._imgkey = None
        self._mcache: Dict = {}
        self._letter_artist = None

    def state(self) -> dict:
        return {k: getattr(self, k) for k in
                ("id", "kind", "name", "blob", "spec", "key", "cbar_key",
                 "legend_key", "x", "y", "w", "h", "pinned", "recipe", "block")}

    @classmethod
    def from_state(cls, d: dict) -> "Panel":
        p = cls(d["id"], d["kind"], d["name"], d["blob"], d["spec"], d["key"])
        for k in ("cbar_key", "legend_key", "x", "y", "w", "h"):
            setattr(p, k, d[k])
        p.pinned = d.get("pinned", True)      # older layouts: keep exactly as saved
        p.recipe = d.get("recipe")
        p.block = d.get("block")
        return p

    def fig(self) -> Figure:
        if self._fig is None:
            self._fig = pickle.loads(self.blob)
        return self._fig


# ─────────────────────────────────────────────────────────────────────────────
# Extraction: source figure -> panels
# ─────────────────────────────────────────────────────────────────────────────
def _hex(c) -> str:
    try:
        return mcolors.to_hex(c, keep_alpha=False)
    except (ValueError, TypeError):
        return "#000000"


def _cmap_key(cmap, vmin, vmax, label) -> tuple:
    ends = tuple(_hex(cmap(v)) for v in (0.0, 0.5, 1.0))
    return ("cbar", getattr(cmap, "name", ""), ends,
            round(float(vmin), 6), round(float(vmax), 6), label)


def _scalar_mappable(ax):
    """First colour-mapped artist in ax (image, hexbin, density scatter)."""
    for art in list(ax.images) + list(ax.collections):
        if isinstance(art, ContourSet):
            continue            # KDE contours use fixed colours, not a scale
        try:
            arr = art.get_array()
        except AttributeError:
            continue
        if arr is None or getattr(art, "cmap", None) is None:
            continue
        norm = art.norm
        if norm is None or norm.vmin is None or norm.vmax is None:
            continue
        return art
    return None


def _legend_entries(leg) -> List[tuple]:
    out = []
    handles = getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", [])
    for h, t in zip(handles, leg.get_texts()):
        lbl = t.get_text()
        if isinstance(h, Line2D):
            mk = h.get_marker()
            kind = "marker" if (h.get_linestyle() in ("None", "none", "", " ")
                                and mk not in (None, "None", "none", "")) else "line"
            out.append((lbl, kind, _hex(h.get_color()), h.get_linestyle()))
        elif isinstance(h, Patch):
            fc = h.get_facecolor()
            filled = fc is not None and len(fc) == 4 and fc[3] > 0
            out.append((lbl, "patch",
                        _hex(fc) if filled else "none",
                        _hex(h.get_edgecolor()), h.get_linestyle()))
        else:   # PathCollection (scatter) and friends
            try:
                fc = h.get_facecolor()
                col = _hex(fc[0] if len(fc) else h.get_edgecolor()[0])
            except Exception:
                col = "#000000"
            out.append((lbl, "marker", col, "None"))
    return out


def _has_content(ax) -> bool:
    if ax.axison:
        return True
    return bool(ax.images or ax.collections or ax.lines or ax.patches)


def _is_heading(t) -> bool:
    """Block headings inside an axes ("LD2 — Dwelling" over a group of
    violins): treated like a panel title, not like an in-plot label."""
    return getattr(t, "_arr_heading", False) or str(t.get_gid() or "").endswith("· block title")


def _whole_panel(src_fig: Figure, tab_name: str):
    """A figure that is ONE figure panel (the XY Track grid: states x
    genotypes, user Fig 3 draft 2026-11-18): every axes is kept, figure
    titles/texts are dropped, the grid cell of each axes is remembered."""
    f = pickle.loads(pickle.dumps(src_fig))
    sup = getattr(f, "_suptitle", None)
    if sup is not None:
        sup.set_text("")
    for t in list(f.texts):
        t.remove()
    for lg in list(f.legends):
        lg.remove()
    for ax in f.axes:
        for t in ax.texts:
            t.set_in_layout(False)
    try:
        pos = f.axes[0].get_position(original=False)
        fw, fh = f.get_size_inches()
        f._arr_src_mm = (pos.width * fw * MM_PER_IN, pos.height * fh * MM_PER_IN)
    except Exception:
        f._arr_src_mm = None
    f.set_layout_engine(None)
    f._arr_whole = True
    name_artists(f)
    return [(f"{tab_name} \u00b7 grid", pickle.dumps(f), None, None)], {}, {}


def _sub_key(name: str) -> str:
    """Panel name without the experiment-specific part (matches a subplot
    across experiments, e.g. 'Bout Duration · Bout duration — Dwelling')."""
    return re.sub(r"\(n\s*=\s*\d+\)|\u2014\s*[^·]*paired WT|\u2014\s*Pooled WT", "", name).strip()


def extract_panels(src_fig: Figure, tab_name: str):
    """Split a tab's figure into stripped single-axes panels.

    Returns (plots, colorbars, legends):
      plots     list of (name, blob, cbar_key or None, legend_key or None)
      colorbars dict key -> spec
      legends   dict key -> spec
    """
    grid = getattr(src_fig, "_arr_grid", None)
    if getattr(src_fig, "_arr_whole", False) and grid and len(grid) == len(src_fig.axes):
        return _whole_panel(src_fig, tab_name)
    blob = pickle.dumps(src_fig)
    axes = list(src_fig.axes)
    cbar_axes = {i for i, a in enumerate(axes) if hasattr(a, "_colorbar")}

    # Colorbar labels the tab already shows, by scale
    cbar_labels: Dict[tuple, str] = {}
    for i in cbar_axes:
        cb = axes[i]._colorbar
        m = cb.mappable
        lbl = cb.ax.get_ylabel() or cb.ax.get_xlabel()
        if m is not None and m.norm is not None:
            cbar_labels[_cmap_key(m.cmap, m.norm.vmin, m.norm.vmax, "")] = lbl

    data_idx = [i for i, a in enumerate(axes)
                if i not in cbar_axes and _has_content(a)]
    # Shared-axis grids label only the outer row/column; give every panel both
    xl_any = next((a.get_xlabel() for i, a in enumerate(axes)
                   if i in data_idx and a.get_xlabel()), "")
    yl_any = next((a.get_ylabel() for i, a in enumerate(axes)
                   if i in data_idx and a.get_ylabel()), "")

    # One plot + its own colorbar (the Sex-Typical matrix): the colour scale
    # stays INSIDE the panel and the figure title is dropped — user request
    # 2026-11-15 ("needs its color legend in the same panel").
    attach = len(data_idx) == 1 and len(cbar_axes) == 1

    plots, colorbars, legends = [], {}, {}
    for i in data_idx:
        f = pickle.loads(blob)
        ax = f.axes[i]
        keep = {ax}
        if attach:
            keep.add(f.axes[next(iter(cbar_axes))])
        for j, other in enumerate(list(f.axes)):
            if other not in keep:
                other.remove()
        f._arr_attached_cbar = attach
        # heatmaps drawn without tick marks keep them off in the arranger
        f._arr_noticks = all(not t.tick1line.get_visible() or t.tick1line.get_markersize() == 0
                             for t in ax.xaxis.get_major_ticks()[:1] + ax.yaxis.get_major_ticks()[:1])
        # Keep the subplot title: it says what the panel shows (state, sex +
        # genotype, n) — user request 2026-11-12.  Single-axes figures whose
        # only description is the figure title (e.g. the Sex-Typical matrix)
        # get that as the panel title.  Shown/hidden by "Panel titles".
        sup = getattr(f, "_suptitle", None)
        if (len(data_idx) == 1 and not attach and sup is not None and sup.get_text()
                and not any(ax.get_title(loc=l) for l in ("left", "center", "right"))):
            ax.set_title(sup.get_text(), fontweight="bold")
        title = " ".join(ax.get_title(loc=l) for l in ("left", "center", "right")
                         if ax.get_title(loc=l)).replace("\n", " ").strip()
        sup_txt = sup.get_text().replace("\n", " ").strip() if sup is not None else ""
        if sup is not None:
            sup.set_text("")
        for t in list(f.texts):
            t.remove()
        for lg in list(f.legends):
            lg.remove()

        leg_key = None
        leg = ax.get_legend()
        if leg is not None:
            entries = _legend_entries(leg)
            leg.remove()
            if entries:
                leg_key = ("legend", tuple(entries))
                legends[leg_key] = {"entries": entries}

        if xl_any and not ax.get_xlabel():
            ax.set_xlabel(xl_any)
        if yl_any and not ax.get_ylabel():
            ax.set_ylabel(yl_any)
        # Shared-axis grids hide inner tick labels; show them on every panel —
        # but leave axes that put labels on top/right (e.g. the matrix) alone
        if ax.xaxis.get_ticks_position() != "top":
            ax.tick_params(labelbottom=True)
        if ax.yaxis.get_ticks_position() != "right":
            ax.tick_params(labelleft=True)
        # In-plot labels (centroid names, region labels, cell values) may hang
        # past the axes edge; they must not push the axes box around.
        for t in ax.texts:
            t.set_in_layout(_is_heading(t))      # headings keep their room

        cb_key = None
        m = None if attach else _scalar_mappable(ax)
        if m is not None:
            base = _cmap_key(m.cmap, m.norm.vmin, m.norm.vmax, "")
            lbl = cbar_labels.get(base, _CBAR_LABEL_HINTS.get(tab_name, ""))
            cb_key = _cmap_key(m.cmap, m.norm.vmin, m.norm.vmax, lbl)
            colorbars[cb_key] = {"cmap": m.cmap, "vmin": float(m.norm.vmin),
                                 "vmax": float(m.norm.vmax), "label": lbl}

        # Remember the axes box size on the tab (mm) so data marks can be
        # scaled with the panel (see _scale_marks)
        try:
            pos = ax.get_position()
            fw, fh = f.get_size_inches()
            f._arr_src_mm = (pos.width * fw * MM_PER_IN, pos.height * fh * MM_PER_IN)
        except Exception:
            f._arr_src_mm = None
        # Detach from the source grid so layout depends on this axes alone
        try:
            from matplotlib.gridspec import GridSpec
            ax.set_subplotspec(GridSpec(1, 1, figure=f)[0])
        except Exception:
            pass
        f.set_layout_engine(None)

        if attach and not title and sup_txt:
            title = sup_txt            # list name only — not drawn on the panel
        name = f"{tab_name} · {title}" if title else tab_name
        name_artists(f)          # readable layer names travel with the panel
        plots.append((name, pickle.dumps(f), cb_key, leg_key))
    return plots, colorbars, legends


# ─────────────────────────────────────────────────────────────────────────────
# Rendering helpers
# ─────────────────────────────────────────────────────────────────────────────
def _apply_style(fig: Figure, ax, st: dict):
    for t in (ax.title, ax._left_title, ax._right_title):
        t.set_fontsize(st["label"])
        t.set_visible(bool(st.get("titles", True)) and bool(t.get_text()))
    # Pin titles just above the axes: matplotlib's auto placement lifts them
    # over anything poking above the axes (e.g. a rotated y label longer than
    # a small panel is tall), which pushed them off the panel.  Axes with
    # tick labels on top (the Sex-Typical matrix) keep auto placement so the
    # title sits above those labels.
    for t in (ax.title, ax._left_title, ax._right_title):
        t.set_y(1.0)
    ax._autotitlepos = False
    offset = max(1.5, st["label"] * 0.4)
    if ax.xaxis.get_ticks_position() == "top":
        # lift the title over the top tick labels (their line count x size)
        lines = max((lbl.get_text().count("\n") + 1 for lbl in ax.get_xticklabels()),
                    default=1)
        offset += lines * st["tick"] * 1.25 + 3.5
    try:
        ax._set_title_offset_trans(offset)
    except AttributeError:
        pass
    ax.tick_params(labelsize=st["tick"], width=st["lw"],
                   length=0 if getattr(fig, "_arr_noticks", False) else st["ticklen"])
    ax.xaxis.label.set_size(st["label"])
    ax.yaxis.label.set_size(st["label"])
    for sp in ax.spines.values():
        sp.set_linewidth(st["lw"])
    for t in ax.texts:                       # in-axes annotations / cell values
        if _is_heading(t):
            t.set_fontsize(st["label"])
            t.set_visible(bool(st.get("titles", True)))
        else:
            t.set_fontsize(st["tick"])


def _scale_marks(fig: Figure, ax, w_mm: float, h_mm: float, st: dict,
                 kcap: Optional[float] = None) -> None:
    """Scale data marks with the panel (user report 2026-11-12: an LDA sent
    from a 10 x 5 in tab into a 56 mm panel kept full-size dots, 2 pt ellipse
    outlines and label boxes, so it read as a smeared blob).

    Axes, ticks and axis titles are already true points (_apply_style); here
    the *data* marks — lines, ellipses/patches, scatter dots, in-plot labels —
    shrink by the panel/source size ratio, with legibility floors.  Original
    sizes are stored on each artist once, so repeated redraws never compound.
    Panels from layouts saved before this have no source size: unchanged."""
    src = getattr(fig, "_arr_src_mm", None)
    if not src or src[0] <= 0 or src[1] <= 0:
        return
    k = min(w_mm / src[0], h_mm / src[1])
    if kcap is not None:                  # violin spacing set: keep tab dot/violin ratio
        k = min(k, kcap)
    k = max(0.15, min(1.5, k))

    def orig(a, name, getter):
        if not hasattr(a, name):
            setattr(a, name, getter())
        return getattr(a, name)

    for ln in ax.lines:
        ln.set_linewidth(max(0.3, orig(ln, "_arr_lw", ln.get_linewidth) * k))
        ln.set_markersize(max(0.8, orig(ln, "_arr_ms", ln.get_markersize) * k))
    for p in ax.patches:
        lw = orig(p, "_arr_lw", p.get_linewidth)
        if lw:
            p.set_linewidth(max(0.3, lw * k))
    for c in ax.collections:
        # not every collection has sizes (contours, meshes) — scale what exists
        if hasattr(c, "get_sizes") and hasattr(c, "set_sizes"):
            sz = orig(c, "_arr_sz", lambda c=c: np.asarray(c.get_sizes(), float).copy())
            if sz is not None and len(sz):
                c.set_sizes(np.maximum(0.05, sz * k * k))      # sizes are areas
        if hasattr(c, "get_linewidths") and hasattr(c, "set_linewidths"):
            try:
                lws = orig(c, "_arr_lws", lambda c=c: np.atleast_1d(
                    np.asarray(c.get_linewidths(), float)).copy())
                if lws is not None and len(lws) and np.any(lws > 0):
                    c.set_linewidths(np.where(lws > 0, np.maximum(0.2, lws * k), 0))
            except Exception:
                pass
    heat = getattr(fig, "_arr_noticks", False)   # heatmap: cell values
    for t in ax.texts:                       # in-plot labels / cell values
        if _is_heading(t):
            continue
        fs = orig(t, "_arr_fs", t.get_fontsize)
        # heatmap cell values stay at tick size so they read at journal size
        t.set_fontsize(st["tick"] if heat else min(st["tick"], max(4.0, fs * k)))


def _violin_range(ax) -> Optional[float]:
    """x-axis length in group slots if `ax` is a violin / bar plot, else None.
    Food / opto plots say so with ax._arr_kind = "violin" (groups at x = 1..n);
    v1 plots by naming their parts '<state> · <group> · violin|points|bar…'."""
    kind = getattr(ax, "_arr_kind", None)
    if kind == "violin":
        lo, hi = ax.get_xlim()
        return abs(hi - lo) or None
    if kind is not None:
        return None
    for a in list(ax.collections) + list(ax.patches) + list(ax.lines):
        if _VIOLIN_PARTS.search(str(a.get_gid() or "")):
            lo, hi = ax.get_xlim()
            return abs(hi - lo) or None
    return None


def _fit_violin_width(fig: Figure, ax, w_mm: float, st: dict) -> Optional[float]:
    """Violin spacing (user request 2026-11-16: violins came out "chonky"
    because a 2-group plot stretched across a whole 56 mm panel).  Narrow the
    axes to `spacing` mm per group, keeping its LEFT edge, bottom and height,
    so y axes and baselines still line up with the other panels; the spare
    width stays empty on the right.  Returns the mark-scale cap (new / tab
    group spacing) so dots keep their size relative to the violins."""
    sp = st.get("vspace")
    if not sp:
        return None
    rng = _violin_range(ax)
    if rng is None:
        return None
    pos = ax.get_position()
    want = rng * sp
    avail = pos.width * w_mm
    if want < avail:
        # Centre the narrowed plot in its slot (default, user 2026-11-18) or
        # keep the y axis on the left edge so it lines up with the panels
        # above / below.
        x0 = pos.x0 + ((avail - want) / 2 / w_mm if st.get("vcenter", True) else 0.0)
        ax.set_position([x0, pos.y0, want / w_mm, pos.height])
    src = getattr(fig, "_arr_src_mm", None)
    return sp / (src[0] / rng) if src and src[0] > 0 else None


_GRID_GAP_MM = 1.2
_MIN_GAP_MM = 1.0        # rows that are slightly too wide close their gaps down to this


def _layout_grid(fig: Figure, w_mm: float, h_mm: float, st: dict,
                 vbox: Optional[Tuple[float, float]] = None) -> float:
    """Lay out a whole-figure grid panel: square cells, genotype titles on
    top, state labels on the left, all inside w x h mm, centred
    horizontally.  `vbox` = (bottom, top) margins of the plot next to it in
    the same row: the squares then span exactly that plot's axes height
    (user 2026-11-18: "lda and the starbursts should also be the same
    height").  Returns the cell size (mm)."""
    cells = fig._arr_grid
    axes = list(fig.axes)
    nr = max(r for r, _ in cells) + 1
    nc = max(c for _, c in cells) + 1
    canvas = FigureCanvasAgg(fig)
    px_mm = fig.dpi / MM_PER_IN
    pad, L, T, cell = 0.6, 0.0, 0.0, 10.0
    for _ in range(3):
        cw = (w_mm - 2 * pad - L - (nc - 1) * _GRID_GAP_MM) / nc
        if vbox is not None:                     # match the neighbour's axes box
            b_, t_ = vbox
            top0 = max(t_, pad + T)
            ch = (h_mm - b_ - top0 - (nr - 1) * _GRID_GAP_MM) / nr
        else:
            top0 = pad + T
            ch = (h_mm - 2 * pad - T - (nr - 1) * _GRID_GAP_MM) / nr
        cell = max(2.0, min(cw, ch))
        if vbox is not None and cell < ch:       # width-limited: centre vertically
            top0 += (ch - cell) * nr / 2
        # centred horizontally in the panel (user 2026-11-18, as in the Fig 3 draft)
        content = L + nc * cell + (nc - 1) * _GRID_GAP_MM
        off = max(0.0, (w_mm - 2 * pad - content) / 2)
        for ax, (r, c) in zip(axes, cells):
            x = pad + off + L + c * (cell + _GRID_GAP_MM)
            y_top = top0 + r * (cell + _GRID_GAP_MM)
            ax.set_position([x / w_mm, 1 - (y_top + cell) / h_mm, cell / w_mm, cell / h_mm])
        rend = canvas.get_renderer()
        L2 = T2 = 0.0
        for ax, (r, c) in zip(axes, cells):
            tb, wb = ax.get_tightbbox(rend), ax.get_window_extent(rend)
            if c == 0:
                L2 = max(L2, (wb.x0 - tb.x0) / px_mm)
            if r == 0:
                T2 = max(T2, (tb.y1 - wb.y1) / px_mm)
        if abs(L2 - L) < 0.05 and abs(T2 - T) < 0.05:
            break
        L, T = L2, T2
    fig._arr_grid_LT = (L, T, pad)
    return cell


def _grid_shape(fig: Figure) -> Tuple[int, int]:
    cells = fig._arr_grid
    return max(r for r, _ in cells) + 1, max(c for _, c in cells) + 1


def _is_heatmap(ax) -> bool:
    return any("· cell" in str(p.get_gid() or "") for p in ax.patches[:200])


def _main_ax(fig: Figure):
    """The data axes of a panel figure (not an attached colorbar)."""
    return next((a for a in fig.axes if not hasattr(a, "_colorbar")), fig.axes[0])


def _attached_cax(fig: Figure):
    if not getattr(fig, "_arr_attached_cbar", False):
        return None
    return next((a for a in fig.axes if hasattr(a, "_colorbar")), None)


_CBAR_GAP_MM, _CBAR_BAR_MM = 2.0, 2.5


def _style_cax(cax, st: dict):
    cb = cax._colorbar
    cax.tick_params(labelsize=st["tick"], width=st["lw"], length=st["ticklen"])
    cax.yaxis.label.set_size(st["label"])
    cax.xaxis.label.set_size(st["label"])
    cb.outline.set_linewidth(st["lw"])


def _place_cax(fig: Figure, ax, cax):
    """Colorbar: a thin bar just right of the (aspect-adjusted) data box,
    exactly as tall as it."""
    W, H = fig.get_size_inches() * MM_PER_IN
    ax.apply_aspect()
    pos = ax.get_position(original=False)
    cax.set_position([pos.x1 + _CBAR_GAP_MM / W, pos.y0, _CBAR_BAR_MM / W, pos.height])


def _cbar_extra_mm(fig: Figure, ax, cax) -> float:
    """mm the attached colorbar needs right of the data box (gap + bar + its
    tick labels and title)."""
    canvas = FigureCanvasAgg(fig)
    _place_cax(fig, ax, cax)
    r = canvas.get_renderer()
    px_mm = fig.dpi / MM_PER_IN
    tb, wb = cax.get_tightbbox(r), cax.get_window_extent(r)
    return _CBAR_GAP_MM + _CBAR_BAR_MM + max(0.0, tb.x1 - wb.x1) / px_mm


def _measure_margins(fig: Figure, ax, pad_mm: float = 0.6,
                     st: Optional[dict] = None) -> Tuple[float, ...]:
    """mm needed outside the axes box on each side (left, right, bottom, top)."""
    canvas = FigureCanvasAgg(fig)
    W, H = fig.get_size_inches() * fig.dpi
    ax.set_position([0.25, 0.25, 0.5, 0.5])
    marg = (0.0, 0.0, 0.0, 0.0)
    for _ in range(2):
        r = canvas.get_renderer()
        tb = ax.get_tightbbox(r)
        wb = ax.get_window_extent(r)
        px_mm = fig.dpi / MM_PER_IN
        marg = (max(0.0, wb.x0 - tb.x0) / px_mm + pad_mm,
                max(0.0, tb.x1 - wb.x1) / px_mm + pad_mm,
                max(0.0, wb.y0 - tb.y0) / px_mm + pad_mm,
                max(0.0, tb.y1 - wb.y1) / px_mm + pad_mm)
        w_mm, h_mm = W / px_mm, H / px_mm
        _set_box(ax, marg, w_mm, h_mm)
        if st is not None:          # measure group labels at the narrowed width
            _fit_violin_width(fig, ax, w_mm, st)
    cax = _attached_cax(fig)
    fig._arr_cbar_extra = 0.0
    if cax is not None:
        extra = _cbar_extra_mm(fig, ax, cax)
        fig._arr_cbar_extra = extra          # own space: never shared by "Align"
        marg = (marg[0], marg[1] + extra, marg[2], marg[3])
        _set_box(ax, marg, w_mm, h_mm)
    return marg


def _set_box(ax, marg, w_mm, h_mm):
    l, r, b, t = marg
    x0, y0 = l / w_mm, b / h_mm
    ax.set_position([x0, y0, max(0.05, 1 - (l + r) / w_mm),
                     max(0.05, 1 - (b + t) / h_mm)])


def _make_colorbar_fig(spec: dict, w_mm: float, h_mm: float, st: dict) -> Figure:
    import matplotlib.cm as cm
    f = Figure(figsize=(w_mm / MM_PER_IN, h_mm / MM_PER_IN), facecolor="none")
    ax = f.add_axes([0.3, 0.1, 0.2, 0.8])
    sm = cm.ScalarMappable(norm=mcolors.Normalize(spec["vmin"], spec["vmax"]),
                           cmap=spec["cmap"])
    vertical = h_mm >= w_mm
    cb = f.colorbar(sm, cax=ax, orientation="vertical" if vertical else "horizontal")
    # Wrap the label so it never runs longer than the bar
    import textwrap
    along = (h_mm if vertical else w_mm) * 0.85
    char_mm = st["label"] * 0.5 / PT_PER_MM          # ~average glyph width
    width = max(8, int(along / char_mm))
    label = "\n".join(textwrap.wrap(spec.get("label", ""), width))
    cb.set_label(label, fontsize=st["label"])
    cb.ax.tick_params(labelsize=st["tick"], width=st["lw"], length=st["ticklen"])
    cb.outline.set_linewidth(st["lw"])
    # Thin bar: fixed bar thickness, labels take the rest
    marg = list(_measure_margins(f, ax))
    bar = min(3.5, (w_mm if vertical else h_mm) * 0.3)
    if vertical:
        marg[1] = max(marg[1], w_mm - marg[0] - bar)
    else:
        marg[3] = max(marg[3], h_mm - marg[2] - bar)
    _set_box(ax, marg, w_mm, h_mm)
    return f


def _make_legend_fig(spec: dict, w_mm: float, h_mm: float, st: dict) -> Figure:
    f = Figure(figsize=(w_mm / MM_PER_IN, h_mm / MM_PER_IN), facecolor="none")
    handles = []
    for e in spec["entries"]:
        if e[1] == "marker":
            handles.append(Line2D([], [], marker="o", ls="none", color=e[2],
                                  markersize=st["tick"] * 0.7, label=e[0]))
        elif e[1] == "line":
            handles.append(Line2D([], [], color=e[2], ls=e[3] or "-",
                                  lw=st["lw"] * 1.5, label=e[0]))
        else:
            handles.append(Patch(facecolor=e[2], edgecolor=e[3], ls=e[4] or "-",
                                 lw=st["lw"] * 1.5, label=e[0]))
    ncol = max(1, int(spec.get("ncol", 1)))
    f.legend(handles=handles, loc="center", frameon=False, fontsize=st["tick"],
             ncol=ncol, handlelength=1.2, handletextpad=0.4,
             borderaxespad=0.0, columnspacing=0.8, labelspacing=0.3)
    return f


def _legend_size(spec: dict, st: dict, max_h_mm: float) -> Tuple[int, float, float]:
    """(ncol, w_mm, h_mm) for a legend: the fewest columns whose height fits
    max_h_mm (long legends — e.g. 12 groups + 12 fits — were cut off when
    squeezed into one column of plot height)."""
    n = max(1, len(spec.get("entries", ())))
    best = None
    for ncol in range(1, min(n, 8) + 1):
        f = _make_legend_fig(dict(spec, ncol=ncol), 400.0, 400.0, st)
        # measure at high DPI: hinted text is ~7 % wider at 300-600 dpi than
        # at screen DPI, which clipped the last column in PNG / PDF exports
        f.set_dpi(600)
        r = FigureCanvasAgg(f).get_renderer()
        bb = f.legends[0].get_window_extent(r)
        w = bb.width / f.dpi * MM_PER_IN + 1.5
        h = bb.height / f.dpi * MM_PER_IN + 1.5
        best = (ncol, w, h)
        if h <= max_h_mm:
            break
    return best


# ─────────────────────────────────────────────────────────────────────────────
# Lab colour scheme for panels in saved layouts (user rule 2026-11-15)
# ─────────────────────────────────────────────────────────────────────────────
_VIOLIN_PARTS = re.compile(r"·\s*((?:Herm|Male)[A-Za-z0-9\-]*)\s*·\s*"
                           r"(violin|points|mean|SEM|SEM cap|median|IQR|IQR cap|bar)\s*$")


def _saturated(rgba) -> bool:
    r, g, b = rgba[:3]
    return max(r, g, b) - min(r, g, b) > 0.12      # skip black / grey / white


def _scheme_color(text: str, lda: bool):
    """New colour for an element described by `text` (layer name / label /
    panel title), or None if it names no sex."""
    m = _VIOLIN_PARTS.search(text)
    if m:                                    # violin / bar parts: plain sex colour
        return _sc.sex_color(m.group(1))
    if lda or _sc.sex_of(text) is None:
        return None          # LDA scatter keeps its original colours (user, 2026-11-15)
    return _sc.sex_color(text)


def _data_grey(rgba) -> bool:
    """Mid grey (not black / white): the old automatic palette gave some
    groups grey (#555555), which must be recoloured too (user report
    2026-11-15: HermPdfr stayed grey)."""
    r, g, b = rgba[:3]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    return 0.2 < lum < 0.8


def _recolor(rgba_list, new_hex, force_grey: bool = False):
    """Replace saturated colours (and mid greys when `force_grey`), keeping
    each one's alpha."""
    import numpy as _np
    arr = _np.array(mcolors.to_rgba_array(rgba_list), float)
    if not len(arr):
        return None, False
    nr = mcolors.to_rgba(new_hex)
    hit = False
    for k in range(len(arr)):
        if _saturated(arr[k]) or (force_grey and _data_grey(arr[k])):
            arr[k, :3] = nr[:3]
            hit = True
    return arr, hit


def recolor_to_scheme(fig: Figure, panel_name: str) -> int:
    """Recolour every sex-identifiable data element of a panel figure to the
    lab scheme (sex_colors.py).  Heatmap cells, colour-mapped artists,
    colorbars and black/grey/white elements are left alone.  Returns the
    number of elements changed."""
    lda = panel_name.startswith("LDA")   # LD violin parts still match _VIOLIN_PARTS
    n = 0
    for ax in fig.axes:
        if hasattr(ax, "_colorbar"):
            continue
        title = " ".join(ax.get_title(loc=l) for l in ("left", "center", "right"))
        arts = list(ax.lines) + list(ax.collections) + list(ax.patches) + list(ax.texts)
        for a in arts:
            gid = str(a.get_gid() or "")
            if "cell" in gid or "value" in gid:
                continue
            try:
                arr_ = a.get_array()
                if arr_ is not None and len(arr_):
                    continue                 # colour-mapped (density, hexbin)
            except (AttributeError, TypeError):
                pass
            lab = str(a.get_label() or "")
            lab = "" if lab.startswith("_") else lab
            new = (_scheme_color(gid, lda) or _scheme_color(lab, lda)
                   or _scheme_color(title, lda))
            if new is None:
                continue
            # A group's own data marks (violin body, dots, bar, track line)
            # are recoloured even if they were grey; mean / SEM stay black.
            fg = bool(re.search(r"·\s*(violin|points|bar)\s*$", gid)) or (
                gid.endswith("· line") and _sc.sex_of(title) is not None)
            hit = False
            if hasattr(a, "get_facecolors"):             # collections
                for get, put in ((a.get_facecolors, a.set_facecolors),
                                 (a.get_edgecolors, a.set_edgecolors)):
                    try:
                        arr, h = _recolor(get(), new, fg)
                    except (ValueError, TypeError):
                        continue
                    if h:
                        put(arr); hit = True
            elif hasattr(a, "get_facecolor") and hasattr(a, "get_edgecolor") \
                    and not hasattr(a, "get_text"):      # patches
                for get, put in ((a.get_facecolor, a.set_facecolor),
                                 (a.get_edgecolor, a.set_edgecolor)):
                    arr, h = _recolor([get()], new, fg)
                    if h:
                        put(tuple(arr[0])); hit = True
            elif hasattr(a, "get_markerfacecolor"):      # lines
                arr, h = _recolor([a.get_color()], new, fg)
                if h:
                    a.set_color(tuple(arr[0])); hit = True
                for get, put in ((a.get_markerfacecolor, a.set_markerfacecolor),
                                 (a.get_markeredgecolor, a.set_markeredgecolor)):
                    try:
                        arr, h = _recolor([get()], new, fg)
                    except (ValueError, TypeError):
                        continue
                    if h:
                        put(tuple(arr[0])); hit = True
            elif hasattr(a, "get_text"):                 # coloured labels
                arr, h = _recolor([a.get_color()], new)
                if h:
                    a.set_color(tuple(arr[0])); hit = True
            n += hit
    return n


def recolor_legend_spec(spec: dict, name: str) -> int:
    lda = "LDA" in name
    n = 0
    out = []
    for e in spec.get("entries", []):
        e = list(e)
        new = _scheme_color(str(e[0]), lda)
        if new is not None:
            for k in (2, 3):
                if k < len(e) and isinstance(e[k], str) and e[k].startswith("#"):
                    if _saturated(mcolors.to_rgba(e[k])):
                        e[k] = new; n += 1
        out.append(tuple(e))
    spec["entries"] = out
    return n


def _svg_inner(svg_text: str, prefix: str) -> str:
    """Body of a matplotlib SVG with every id made unique (prefix)."""
    s = re.sub(r"<\?xml[^>]*\?>", "", svg_text)
    s = re.sub(r"<!DOCTYPE[^>]*>", "", s, flags=re.S)
    s = re.sub(r"<metadata>.*?</metadata>", "", s, flags=re.S)
    m = re.search(r"<svg\b[^>]*>(.*)</svg>\s*$", s, flags=re.S)
    inner = m.group(1) if m else s
    inner = re.sub(r'\bid="([^"]+)"', lambda g: f'id="{prefix}{g.group(1)}"', inner)
    inner = re.sub(r"url\(#([^)]+)\)", lambda g: f"url(#{prefix}{g.group(1)})", inner)
    inner = re.sub(r'href="#([^"]+)"', lambda g: f'href="#{prefix}{g.group(1)}"', inner)
    return inner


# ─────────────────────────────────────────────────────────────────────────────
# The tab
# ─────────────────────────────────────────────────────────────────────────────
class FigureArranger:
    HANDLE = 8          # px, resize handle
    ORIGIN = 24         # px, page offset in the canvas

    def __init__(self, parent: ttk.Frame, app):
        self.app = app
        self.items: List[Panel] = []
        self._next_id = 1
        self.sel: Optional[Panel] = None
        self._drag = None

        self.page_preset = tk.StringVar(value="180 mm (double column)")
        self.page_w = tk.StringVar(value="180")
        self.page_h = tk.StringVar(value="120")
        self.rows = tk.StringVar(value="2")
        self.cols = tk.StringVar(value="3")
        # Per-row column counts (user request 2026-11-15): "2 2 2 4" = three
        # rows of 2 then a row of 4 in the same width; "4x40" = 4 columns,
        # 40 mm tall.  Blank = the plain Rows x Cols grid.
        self.row_cols = tk.StringVar(value="")
        # Fixed panel size (user request 2026-11-12): the page is derived from
        # it — more rows = taller page, more columns = wider page.
        self.panel_w = tk.StringVar(value="56")
        self.panel_h = tk.StringVar(value="56")
        self.gap = tk.StringVar(value="4")
        self.margin = tk.StringVar(value="2")
        self.snap = tk.StringVar(value="1")
        self.zoom = tk.StringVar(value="4")
        self.tick_pt = tk.StringVar(value="6")
        self.label_pt = tk.StringVar(value="7")
        self.lw = tk.StringVar(value="0.6")
        self.letters = tk.BooleanVar(value=True)     # on by default (2026-11-18)
        self.titles = tk.BooleanVar(value=True)     # panel titles (state / genotype / n)
        self.letter_pt = tk.StringVar(value="9")
        self.align = tk.BooleanVar(value=True)
        # mm between violin centres (blank = stretch across the panel, the
        # old behaviour).  11 mm ~ the tab's shape in a 56 mm panel.
        self.vspace = tk.StringVar(value="9")
        # Row layout (user request 2026-11-18): every panel is sized from its
        # content with ONE standard — plot height, mm per group, heatmap cell,
        # starburst square — and rows are centred on the page.
        self.axes_h = tk.StringVar(value="35")      # plot (axes) height, mm
        self.cell_mm = tk.StringVar(value="")       # heatmap cell; blank = fills axes height
        self.sq_mm = tk.StringVar(value="")         # starburst square; blank = rows fill axes height
        # Food / opto: one width for every trace panel and every scatter
        # (phenotype) panel, so they match across figures; blank = keep the
        # tab's shape.
        self.trace_w = tk.StringVar(value="50")
        self.scatter_w = tk.StringVar(value="35")
        self.per_row = tk.StringVar(value="")       # e.g. "4 2"; blank = wrap at journal width
        self.scale = tk.StringVar(value="1")        # one factor for every size (Fit width)
        # Fixed sizes by default (user 2026-11-18): a too-wide row wraps, nearly
        # full rows are spread to the page width; shrinking is opt-in.
        self.shrink = tk.BooleanVar(value=False)    # opt-in: one scale to fit the width
        self.spread = tk.BooleanVar(value=False)    # opt-in: spread nearly full rows edge to edge
        # Same sizes in EVERY figure by default (user 2026-11-18: pdf12 came out
        # x0.83, HermMasc x1).  Auto-shrinking each page to the width is opt-in.
        self.autofit = tk.BooleanVar(value=False)
        self.vcenter = tk.BooleanVar(value=True)    # centre narrowed violin plots
        self.show_slots = tk.BooleanVar(value=True)
        self.sx, self.sy = tk.StringVar(), tk.StringVar()
        self.sw, self.sh = tk.StringVar(), tk.StringVar()

        self._last_tmpl = self._template()   # grid the panels were last laid out on
        self._build(parent)

    # ── small helpers ────────────────────────────────────────────────────────
    @staticmethod
    def _f(var, default):
        try:
            v = float(var.get())
            return v if math.isfinite(v) else default
        except (ValueError, tk.TclError):
            return default

    def _page(self) -> Tuple[float, float]:
        if any(not it.pinned for it in self.items):
            self._flow(self._style())
            return self._flow_page
        if self.items:                         # all hand-placed: page = their extent
            m = max(0.0, self._f(self.margin, 2))
            return (max(it.x + it.w for it in self.items) + m,
                    max(it.y + it.h for it in self.items) + m)
        plan, W, H = self._plan()
        return W, H

    @staticmethod
    def _parse_rows(text: str) -> tuple:
        """'2 2 2 4' / '2,2,4x40' -> ((2, None), (2, None), (4, 40.0)).
        Unreadable tokens are skipped."""
        out = []
        for tok in re.split(r"[\s,;]+", (text or "").strip()):
            mt = re.fullmatch(r"(\d+)(?:\s*[xX\u00d7@]\s*(\d+(?:\.\d+)?))?", tok)
            if mt and int(mt.group(1)) >= 1:
                out.append((min(12, int(mt.group(1))),
                            float(mt.group(2)) if mt.group(2) else None))
        return tuple(out)

    def _template(self):
        """(rows, cols, gap, margin, panel_w, panel_h, row_spec) in mm.
        row_spec = () for a plain Rows x Cols grid, else ((ncols, h|None), ...)."""
        spec = self._parse_rows(self.row_cols.get()) if hasattr(self, "row_cols") else ()
        r = len(spec) if spec else max(1, int(self._f(self.rows, 2)))
        c = max(n for n, _ in spec) if spec else max(1, int(self._f(self.cols, 3)))
        return (r, c, max(0.0, self._f(self.gap, 4)), max(0.0, self._f(self.margin, 2)),
                max(5.0, self._f(self.panel_w, 56)), max(5.0, self._f(self.panel_h, 56)),
                spec)

    def _plan(self, tmpl=None):
        """Row-by-row layout: ([(y, h, [(x, w), ...]), ...], page_w, page_h).
        Panel W x H is the size of the panels in the row with the FEWEST
        columns; that row sets the page width, and rows with more columns
        split the same width into narrower panels of the same shape (or the
        height typed as '4x40')."""
        r, c, g, m, pw, ph, spec = tmpl or self._template()
        if not spec:
            spec = tuple((c, None) for _ in range(r))
        cmin = min(n for n, _ in spec)
        cw = cmin * pw + (cmin - 1) * g                  # content width
        plan, y = [], m
        for n, h in spec:
            w = (cw - (n - 1) * g) / n
            hh = h if h else w * ph / pw
            plan.append((y, hh, [(m + j * (w + g), w) for j in range(n)]))
            y += hh + g
        return plan, 2 * m + cw, y - g + m

    def _grow_rows(self, need: int):
        """Add rows until `need` panels fit (a typed row layout repeats its
        last row)."""
        spec = self._template()[6]
        if spec:
            toks = self.row_cols.get().split()
            while sum(n for n, _ in self._parse_rows(" ".join(toks))) < need:
                toks.append(toks[-1])
            self.row_cols.set(" ".join(toks))
        else:
            c = self._template()[1]
            self.rows.set(str(-(-need // c)))

    def _z(self) -> float:
        return max(1.0, self._f(self.zoom, 4))     # px per mm

    def _style(self) -> dict:
        tick = max(3.0, self._f(self.tick_pt, 6))
        return {"tick": tick, "label": max(3.0, self._f(self.label_pt, 7)),
                "lw": max(0.1, self._f(self.lw, 0.6)), "ticklen": max(1.0, tick * 0.45),
                "letters": bool(self.letters.get()),
                "titles": bool(self.titles.get()),
                "letter": max(4.0, self._f(self.letter_pt, 9)),
                "vspace": self._group_mm(tick),
                "vcenter": bool(self.vcenter.get())}

    def _text_need(self, it: "Panel", tick: float, label: float) -> Tuple[str, float]:
        """(kind, mm) the widest column text of a panel needs so neighbours
        never touch: violin group labels (Ticks pt), heatmap column labels
        (Ticks pt), starburst column titles (Titles pt); + gap."""
        cache = it.__dict__.setdefault("_txtneed", {})
        key = (tick, label)
        if key not in cache:
            kind, need = "", 0.0
            try:
                f = pickle.loads(it.blob)
                r = FigureCanvasAgg(f).get_renderer()
                if getattr(f, "_arr_whole", False):
                    ts = [a.title for a in f.axes if a.title.get_text()]
                    for t in ts:
                        t.set_fontsize(label)
                    if ts:
                        kind = "grid"
                        need = max(t.get_window_extent(r).width for t in ts) / f.dpi * MM_PER_IN + 1.0
                else:
                    ax = _main_ax(f)
                    labs = [t for t in ax.get_xticklabels() if t.get_text()]
                    if labs and all(abs(t.get_rotation()) < 1 for t in labs):
                        for t in labs:
                            t.set_fontsize(tick)
                        w = max(t.get_window_extent(r).width for t in labs) / f.dpi * MM_PER_IN
                        if _violin_range(ax) is not None:
                            kind, need = "violin", w + 1.0
                        elif _is_heatmap(ax):
                            kind, need = "heatmap", w + 0.8
            except Exception:
                kind, need = "", 0.0
            cache[key] = (kind, need)
        return cache[key]

    def _label_need_mm(self, it: "Panel", tick: float) -> float:
        kind, need = self._text_need(it, tick, max(3.0, self._f(self.label_pt, 7)))
        return need if kind == "violin" else 0.0

    def _group_mm(self, tick: float) -> float:
        """mm per violin: the typed Group x Scale, widened for the WHOLE page
        if a group label would otherwise overlap its neighbour (user
        2026-11-18: 'pdfr-1^gof' labels overlapped)."""
        if not self.vspace.get().strip():
            return 0.0
        base = max(2.0, self._f(self.vspace, 0)) * self._scale()
        need = max((self._label_need_mm(it, tick) for it in self.items if it.kind == "plot"),
                   default=0.0)
        self._group_widened = need if need > base + 0.01 else 0.0
        return max(base, need)

    def _scale(self) -> float:
        """Your Scale x the automatic fit factor.  The fit factor is worked
        out fresh on every redraw and never written into Scale, so building
        again does not shrink further (user report 2026-11-18)."""
        base = min(5.0, max(0.2, self._f(self.scale, 1.0)))
        return base * getattr(self, "_auto_k", 1.0)

    def _style_key(self, st) -> tuple:
        return tuple(sorted(st.items()))

    def _snap(self, v: float) -> float:
        s = self._f(self.snap, 1)
        return round(v / s) * s if s > 0 else v

    # ── UI ───────────────────────────────────────────────────────────────────
    def _build(self, parent):
        outer = ttk.Frame(parent)
        outer.pack(fill=tk.BOTH, expand=True)
        # Compact, collapsible control column (user request 2026-11-12: the
        # old one was too wide and ate the canvas).  Two fields per row.
        # Control column (reorganised 2026-11-18, user: "out of control"):
        # SCROLLS, figure actions first, hand-placement options grouped last.
        holder = ttk.Frame(outer)
        holder.pack(side=tk.LEFT, fill=tk.Y)
        scv = tk.Canvas(holder, highlightthickness=0, width=230)
        ssb = ttk.Scrollbar(holder, orient="vertical", command=scv.yview)
        scv.configure(yscrollcommand=ssb.set)
        ssb.pack(side=tk.RIGHT, fill=tk.Y)
        scv.pack(side=tk.LEFT, fill=tk.Y)
        side = ttk.Frame(scv, padding=(2, 2))
        scv.create_window((0, 0), window=side, anchor="nw")
        side.bind("<Configure>", lambda _e: scv.configure(
            scrollregion=scv.bbox("all"), width=side.winfo_reqwidth()))
        self._side = holder
        main = ttk.Frame(outer)
        main.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        SMALL = ("", 9)

        def fields(parent_, pairs, cb=None, width=5):
            """One row of 'label [entry]' pairs."""
            r = ttk.Frame(parent_)
            r.pack(fill=tk.X, pady=0)
            for i, (label, var) in enumerate(pairs):
                ttk.Label(r, text=label, font=SMALL).pack(side=tk.LEFT, padx=(0 if i == 0 else 4, 1))
                e = ttk.Entry(r, textvariable=var, width=width, font=SMALL)
                e.pack(side=tk.LEFT)
                e.bind("<Return>", lambda _e: (cb or self.redraw)())
                e.bind("<FocusOut>", lambda _e: (cb or self.redraw)())
            return r

        def section(text):
            f = ttk.LabelFrame(side, text=text, padding=(3, 1))
            f.pack(fill=tk.X, pady=(2, 0))
            return f

        def pair(parent_, a, fa, b, fb):
            r = ttk.Frame(parent_); r.pack(fill=tk.X)
            ttk.Button(r, text=a, style="Toolbutton", command=fa).pack(
                side=tk.LEFT, expand=True, fill=tk.X)
            ttk.Button(r, text=b, style="Toolbutton", command=fb).pack(
                side=tk.LEFT, expand=True, fill=tk.X)

        # ── 1. Figure: build / templates / layouts ─────────────────────────
        ff = section("Figure")
        ttk.Button(ff, text="Build for experiment(s)…",
                   command=self.rebuild_for_experiment).pack(fill=tk.X)
        ttk.Label(ff, text="Redraws this page for the experiments you pick;\n"
                           "each experiment gets its own block of rows.",
                  foreground="gray", font=("", 8), justify="left").pack(anchor="w")
        pair(ff, "Save template…", self.save_template,
             "Open template…", self.build_from_template)
        pair(ff, "Save layout", self.save_layout, "Load layout", self.load_layout)
        self.status = ttk.Label(ff, text="Add graphs with 'Send to Figure Arranger →'\n"
                                         "(bottom-right of every graph tab).",
                                foreground="gray", wraplength=215, justify="left",
                                font=("", 8))
        self.status.pack(fill=tk.X, pady=(2, 0))

        # ── 2. Export ───────────────────────────────────────────────────────
        ef = section("Export (SVG / PDF vector)")
        ttk.Button(ef, text="Export page…", command=self.export).pack(fill=tk.X)
        pair(ef, "Selected panel…", self.export_selected, "Each panel…", self.export_each)
        ttk.Button(ef, text="Export figure data (per panel)…",
                   command=self.export_figure_data).pack(fill=tk.X)

        # ── 3. Sizes + rows ─────────────────────────────────────────────────
        tp = section("Standard sizes (mm)")
        rd = self.redraw
        fields(tp, (("Plot H", self.axes_h), ("Group", self.vspace)), cb=rd, width=4)
        fields(tp, (("Trace W", self.trace_w), ("Scatter W", self.scatter_w)), cb=rd, width=4)
        ttk.Label(tp, text="Plot H = every plot's height · Group = mm\n"
                           "per violin · Trace / Scatter W = width of\n"
                           "every trace / scatter plot (blank = tab shape)",
                  foreground="gray", font=("", 8), justify="left").pack(anchor="w")
        fields(tp, (("Per row", self.per_row), ("Gap", self.gap)), cb=rd, width=5)
        ttk.Label(tp, text="Per row e.g. 4 2 (blank = as many as fit)",
                  foreground="gray", font=("", 8)).pack(anchor="w")
        fields(tp, (("Scale", self.scale), ("Margin", self.margin)), cb=rd, width=4)
        self.page_lbl = ttk.Label(tp, text="", font=("", 9, "bold"))
        self.page_lbl.pack(anchor="w")

        pg = section("Journal width")
        cbp = ttk.Combobox(pg, textvariable=self.page_preset, state="readonly",
                           values=list(PAGE_PRESETS), width=17, font=SMALL)
        cbp.pack(fill=tk.X)
        cbp.bind("<<ComboboxSelected>>", lambda _e: self._on_preset())
        fr = ttk.Frame(pg); fr.pack(fill=tk.X)
        self.fit_lbl = ttk.Label(fr, text="", font=("", 8))
        self.fit_lbl.pack(side=tk.LEFT)
        ttk.Button(fr, text="Fit width", style="Toolbutton",
                   command=self.fit_width).pack(side=tk.RIGHT)
        ttk.Checkbutton(pg, text="Auto-shrink each page to fit (sizes then\ndiffer between figures)",
                        variable=self.autofit, command=self.redraw).pack(anchor="w")
        ttk.Checkbutton(pg, text="Spread full rows to the edges", variable=self.spread,
                        command=self.redraw).pack(anchor="w")

        # ── 4. Text style ───────────────────────────────────────────────────
        sf = section("Text & lines (pt)")
        fields(sf, (("Ticks", self.tick_pt), ("Titles", self.label_pt)), cb=self._restyle, width=3)
        fields(sf, (("Lines", self.lw), ("Letters", self.letter_pt)), cb=self._restyle, width=3)
        lr = ttk.Frame(sf); lr.pack(fill=tk.X)
        ttk.Checkbutton(lr, text="Panel titles", variable=self.titles,
                        command=self._restyle).pack(side=tk.LEFT)
        ttk.Checkbutton(lr, text="Panel letters", variable=self.letters,
                        command=self._restyle).pack(side=tk.LEFT, padx=(6, 0))

        # ── 5. Panels list ──────────────────────────────────────────────────
        lf = ttk.LabelFrame(side, text="Panels (order = layout order)", padding=(3, 1))
        lf.pack(fill=tk.X, pady=(2, 0))
        self.lb = tk.Listbox(lf, height=8, exportselection=False, width=24, font=SMALL)
        self.lb.pack(fill=tk.BOTH, expand=True)
        self.lb.bind("<<ListboxSelect>>", self._on_list_select)
        br = ttk.Frame(lf)
        br.pack(fill=tk.X, pady=(1, 0))
        for txt, fn in (("▲", lambda: self._move_in_list(-1)),
                        ("▼", lambda: self._move_in_list(1)),
                        ("Remove", self.remove_selected),
                        ("Clear", self.clear)):
            ttk.Button(br, text=txt, style="Toolbutton",
                       command=fn).pack(side=tk.LEFT, padx=0)

        # ── 6. Hand-placed panels (only matter once you drag one) ───────────
        pf = section("Hand-placed panels (\U0001F4CC)")
        ttk.Label(pf, text="Dragging / resizing a panel pins it.",
                  foreground="gray", font=("", 8)).pack(anchor="w")
        g = ttk.Frame(pf)
        g.pack(fill=tk.X)
        for c_, (lbl, var) in enumerate((("x", self.sx), ("y", self.sy),
                                         ("w", self.sw), ("h", self.sh))):
            ttk.Label(g, text=lbl, font=SMALL).grid(row=0, column=2 * c_)
            e = ttk.Entry(g, textvariable=var, width=4, font=SMALL)
            e.grid(row=0, column=2 * c_ + 1, padx=(0, 2))
            e.bind("<Return>", lambda _e: self._apply_sel_geom())
        ttk.Button(pf, text="Re-flow all (unpin)", style="Toolbutton",
                   command=self.reflow).pack(fill=tk.X)
        lr = ttk.Frame(pf); lr.pack(fill=tk.X)
        ttk.Checkbutton(lr, text="Align axes", variable=self.align,
                        command=self._restyle).pack(side=tk.LEFT)
        ttk.Checkbutton(lr, text="Centre violins", variable=self.vcenter,
                        command=self._restyle).pack(side=tk.LEFT, padx=(6, 0))
        fields(pf, (("Snap", self.snap), ("Zoom px/mm", self.zoom)), cb=self._restyle, width=3)

        # Collapse / expand the control column
        topbar = ttk.Frame(main)
        topbar.pack(side=tk.TOP, fill=tk.X)
        self._side_btn = ttk.Button(topbar, text="\u25c0 Hide controls", width=15,
                                    command=self._toggle_side)
        self._side_btn.pack(side=tk.LEFT)
        ttk.Label(topbar, text="Drag = move \u00b7 corner = resize \u00b7 arrows = nudge \u00b7 "
                               "Delete = remove \u00b7 wheel / Shift+wheel = scroll",
                  foreground="gray", font=("", 8)).pack(side=tk.LEFT, padx=8)

        hsb = ttk.Scrollbar(main, orient="horizontal")
        vsb = ttk.Scrollbar(main, orient="vertical")
        self.cv = tk.Canvas(main, bg="#e8e8e8", highlightthickness=0,
                            xscrollcommand=hsb.set, yscrollcommand=vsb.set)
        hsb.config(command=self.cv.xview)
        vsb.config(command=self.cv.yview)
        hsb.pack(side=tk.BOTTOM, fill=tk.X)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.cv.bind("<ButtonPress-1>", self._on_press)
        self.cv.bind("<B1-Motion>", self._on_motion)
        self.cv.bind("<ButtonRelease-1>", self._on_release)
        for k, (dx, dy) in {"<Left>": (-1, 0), "<Right>": (1, 0),
                            "<Up>": (0, -1), "<Down>": (0, 1)}.items():
            self.cv.bind(k, lambda _e, dx=dx, dy=dy: self._nudge(dx, dy))
        self.cv.bind("<Delete>", lambda _e: self.remove_selected())
        self.cv.bind("<BackSpace>", lambda _e: self.remove_selected())
        self.redraw()

    def _toggle_side(self):
        if self._side.winfo_ismapped():
            self._side.pack_forget()
            self._side_btn.configure(text="\u25b6 Show controls")
        else:
            self._side.pack(side=tk.LEFT, fill=tk.Y, before=self._side.master.winfo_children()[1])
            self._side_btn.configure(text="\u25c0 Hide controls")

    # ── adding / removing ────────────────────────────────────────────────────
    def _new(self, kind, name, **kw) -> Panel:
        p = Panel(self._next_id, kind, name, **kw)
        self._next_id += 1
        return p

    def add_from_figure(self, fig: Figure, tab_name: str, recipe: Optional[dict] = None,
                        only: Optional[int] = None, redraw: bool = True) -> Tuple[int, int]:
        """Add every subplot of `fig` (or only subplot number `only`).
        Returns (#plots, #new legend elements)."""
        plots, cbars, legs = extract_panels(fig, tab_name)
        subs = list(enumerate(plots))
        if only is not None:
            want = (recipe or {}).get("sub_name")
            pick = [x for x in subs if x[0] == only]
            if want and not (pick and _sub_key(pick[0][1][0]) == want):
                pick = [x for x in subs if _sub_key(x[1][0]) == want] or pick
            subs = pick[:1]
            keep_c = {x[1][2] for x in subs}; keep_l = {x[1][3] for x in subs}
            cbars = {k: v for k, v in cbars.items() if k in keep_c}
            legs = {k: v for k, v in legs.items() if k in keep_l}
        have = {it.key for it in self.items if it.kind in ("colorbar", "legend")}
        start = len(self.items)
        for k, (name, blob, cbk, lgk) in subs:
            p = self._new("plot", name, blob=blob)
            p.cbar_key, p.legend_key = cbk, lgk
            if recipe is not None:
                p.recipe = dict(recipe, sub=k, sub_name=_sub_key(name))
            self.items.append(p)
        n_new = 0
        for key, spec in cbars.items():
            if key not in have:
                lbl = spec["label"] or "colour scale"
                self.items.append(self._new("colorbar", f"Colorbar · {lbl}",
                                            spec=spec, key=key))
                have.add(key)
                n_new += 1
        for key, spec in legs.items():
            if key not in have:
                spec = dict(spec, ncol=1)
                self.items.append(self._new("legend", f"Legend · {tab_name} "
                                            f"({len(spec['entries'])} entries)",
                                            spec=spec, key=key))
                have.add(key)
                n_new += 1
        self._place_new(self.items[start:])
        if redraw:
            self._refresh_list()
            self.redraw()
        return len(subs), n_new

    # ── data behind the whole figure ────────────────────────────────────────
    def export_figure_data(self, fp: Optional[str] = None):
        """One data export per panel (the same files each tab's Export data
        writes), one after another in figure order, for exactly what is on
        the page (user request 2026-11-18)."""
        if self.app is None:
            return
        let = self._letters()
        plots = [it for it in self.items if it.kind == "plot"]
        items = [(let[it.id], it.name, it.recipe) for it in plots if it.recipe]
        missing = [let[it.id] for it in plots if not it.recipe]
        if not items:
            messagebox.showwarning("No panel data", "These panels were sent before this "
                                   "feature — re-send them (or Build for experiment) first.")
            return
        if fp is None:
            _ox = bool(getattr(self.app, "xlsx_ok", False))
            types = ([("Excel workbook per panel", "*.xlsx")] if _ox else []) + \
                    [("CSV files per panel", "*.csv")]
            fp = filedialog.asksaveasfilename(
                defaultextension=".xlsx" if _ox else ".csv", filetypes=types,
                initialfile="Figure_data", title="Export figure data — base name for the files")
            if not fp:
                return
        base, ext = os.path.splitext(fp)
        ext = ext.lower() if ext.lower() in (".xlsx", ".csv") else ".xlsx"
        self.status.configure(text=f"Exporting data for {len(items)} panel(s)…",
                              foreground="black")
        self.cv.configure(cursor="watch"); self.cv.update_idletasks()

        def done(log):
            self.cv.configure(cursor="")
            ok = sum(1 for x in log if x[3] == "ok")
            bad = [f"{x[0]} ({x[3]})" for x in log if x[3] != "ok"]
            msg = (f"Exported data for {ok} panel(s) to {os.path.dirname(base)} "
                   f"(list: {os.path.basename(base)}__index.csv).")
            if missing:
                msg += " No recipe (re-send): " + ", ".join(missing) + "."
            if bad:
                msg += " Problems: " + "; ".join(bad)
            self.status.configure(text=msg, foreground="#b05000" if (bad or missing) else "black")

        self.app.export_figure_data(items, base, ext, done)

    # ── templates ───────────────────────────────────────────────────────────
    def save_template(self):
        plots = [it for it in self.items if it.kind == "plot"]
        rec = [it for it in plots if it.recipe]
        if not rec:
            messagebox.showwarning("No template",
                                   "These panels were sent before templates existed — "
                                   "re-send them from their tabs, then save.")
            return
        fp = filedialog.asksaveasfilename(defaultextension=".wftemplate",
                                          filetypes=[("Figure template", "*.wftemplate")],
                                          title="Save figure template")
        if not fp:
            return
        rec = self._pattern(rec)
        settings = self._settings()
        if not settings.get("per_row", "").strip() and getattr(self, "_flow_rows", None):
            ids = {it.id for it in rec}
            pat = [sum(1 for x in r if x.id in ids) for r in self._flow_rows]
            settings["per_row"] = " ".join(str(n) for n in pat if n)   # e.g. "4 2"
        d = {"version": 1, "settings": settings,
             "panels": [{"recipe": it.recipe, "pinned": it.pinned,
                         "x": it.x, "y": it.y, "w": it.w, "h": it.h} for it in rec]}
        with open(fp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1, default=str)
        miss = len(plots) - len(rec)
        self.status.configure(
            text=f"Template saved ({len(rec)} panels)" +
                 (f" \u2014 {miss} older panel(s) left out (re-send them)" if miss else "") +
                 f": {fp}", foreground="#b05000" if miss else "black")

    def _ask_experiments(self, title: str) -> List[str]:
        """Pick one or more experiments (ctrl/shift-click); in click order."""
        vals = list(self.app.experiment_names()) if self.app else []
        if not vals:
            messagebox.showwarning("No data", "Load the data first.")
            return []
        win = tk.Toplevel(self.cv); win.title(title); win.transient(self.cv.winfo_toplevel())
        ttk.Label(win, text="Build the figure for experiment(s):\n"
                            "ctrl/\u2318- or shift-click for several \u2014 each gets its own\n"
                            "block of rows, in the order listed here.",
                  justify="left").pack(padx=10, pady=(10, 4), anchor="w")
        lb = tk.Listbox(win, selectmode=tk.EXTENDED, height=min(16, len(vals)),
                        exportselection=False, width=26)
        for v in vals:
            lb.insert(tk.END, v)
        cur = self.app.current_experiment()
        if cur in vals:
            lb.selection_set(vals.index(cur)); lb.see(vals.index(cur))
        lb.pack(padx=10, fill=tk.BOTH, expand=True)
        out = {}
        bf = ttk.Frame(win); bf.pack(pady=10)
        ttk.Button(bf, text="Build", command=lambda: (
            out.update(v=[lb.get(i) for i in lb.curselection()]), win.destroy())
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(bf, text="Cancel", command=win.destroy).pack(side=tk.LEFT, padx=4)
        win.grab_set(); win.wait_window()
        return out.get("v", [])

    def build_from_template(self, fp: Optional[str] = None, exp=None):
        if fp is None:
            fp = filedialog.askopenfilename(filetypes=[("Figure template", "*.wftemplate")],
                                            title="Build figure from template")
            if not fp:
                return
        with open(fp, encoding="utf-8") as fh:
            d = json.load(fh)
        self._build_tpl(d["settings"], d["panels"], exp)

    @staticmethod
    def _pattern(rec):
        """A page built for several experiments holds the pattern once per
        experiment: the first block is the pattern."""
        if rec and rec[0].block is not None:
            first = rec[0].block
            rec = [it for it in rec if it.block == first]
        return rec

    def rebuild_for_experiment(self, exp=None):
        rec = self._pattern([it for it in self.items if it.kind == "plot" and it.recipe])
        if not rec:
            messagebox.showwarning("Nothing to rebuild",
                                   "Re-send the panels from their tabs first (older panels "
                                   "carry no recipe).")
            return
        panels = [{"recipe": it.recipe, "pinned": it.pinned,
                   "x": it.x, "y": it.y, "w": it.w, "h": it.h} for it in rec]
        self._build_tpl(self._settings(), panels, exp)

    def _build_tpl(self, settings: dict, panels: list, exp):
        if self.app is None:
            return
        exps = [exp] if isinstance(exp, str) else list(exp or [])
        if not exps:
            exps = self._ask_experiments("Build figure")
            if not exps:
                return
        for n, v in settings.items():
            if n in ("zoom", "snap", "show_slots", "page_w", "page_h"):
                continue                       # view-only / derived
            if n == "page_preset" and PAGE_PRESETS.get(v) is None:
                continue                       # a "Custom" template keeps your journal width
            if hasattr(self, n):
                try:
                    getattr(self, n).set(v)
                except tk.TclError:
                    pass
        if not self.per_row.get().strip() and panels:
            # no saved pattern: read it off the saved page (panels whose top
            # edges are level form a row), e.g. "4 2"
            pat, last_y = [], None
            for q in panels:
                if last_y is None or abs(q["y"] - last_y) > 1.0:
                    pat.append(0); last_y = q["y"]
                pat[-1] += 1
            self.per_row.set(" ".join(str(n) for n in pat))
        s_before = self._scale()
        self.items, self.sel = [], None
        exp = ", ".join(exps)
        self.status.configure(text=f"Building the figure for {exp}\u2026", foreground="black")
        self.cv.configure(cursor="watch"); self.cv.update_idletasks()
        geo = {}
        multi = len(exps) > 1
        cur_blk = {"e": exps[0]}
        all_skipped = []

        def place(r, fig, tab_name):
            before = len(self.items)
            self.add_from_figure(fig, tab_name, recipe=r, only=r.get("sub"), redraw=False)
            for it in self.items[before:]:
                it.block = cur_blk["e"] if multi else None
                if it.recipe is not None:
                    it.recipe["built_exp"] = cur_blk["e"]   # for Export figure data
                if it.kind == "plot":
                    geo[it.id] = r

        def next_exp(i, skipped=()):
            all_skipped.extend(f"{exps[i - 1]}: {x}" if multi else x for x in skipped)
            if i < len(exps):
                cur_blk["e"] = exps[i]
                self.app.build_figure([p["recipe"] for p in panels], exps[i], place,
                                      lambda sk, i=i: next_exp(i + 1, sk))
            else:
                done(all_skipped)

        def done(skipped):
            for it in self.items:
                p = next((q for q in panels if q["recipe"] is geo.get(it.id)), None)
                if p is not None and p.get("pinned") and not multi:
                    it.pinned = True
                    it.x, it.y, it.w, it.h = p["x"], p["y"], p["w"], p["h"]
            self.cv.configure(cursor="")
            self._refresh_list(); self.redraw()
            msg = f"Built {sum(it.kind == 'plot' for it in self.items)} panel(s) for {exp}."
            if getattr(self, "_auto_k", 1.0) < 0.999:
                msg += (f" Same rows as the template, shrunk \u00d7{self._auto_k:.2f} "
                        "to fit the journal width.")
            if skipped:
                msg += " Skipped: " + ", ".join(skipped)
            self.status.configure(text=msg, foreground="#b05000" if skipped else "black")

        next_exp(0)

    def _slots(self, tmpl=None):
        plan, _, _ = self._plan(tmpl)
        return [(x, y, w, h) for y, h, cols in plan for x, w in cols]

    def _in_slots(self, tmpl, items=None) -> bool:
        """True if every plot panel still sits exactly in a slot of `tmpl`
        (i.e. the user has not hand-placed or resized it)."""
        slots = self._slots(tmpl)
        plots = [it for it in (self.items if items is None else items) if it.kind == "plot"]
        return bool(plots) and all(
            any(abs(it.x - x) < 0.05 and abs(it.y - y) < 0.05 and
                abs(it.w - w) < 0.05 and abs(it.h - h) < 0.05 for x, y, w, h in slots)
            for it in plots)

    def _on_layout_change(self):
        """Panel size / rows / cols / gap / margin edited: the page follows.
        Panels still on the template grid move/resize with it; hand-placed
        panels are left where they are."""
        new = self._template()
        old = getattr(self, "_last_tmpl", None)
        # The page was fitted to the journal width and only the column layout
        # changed (Cols / Row cols): stay fitted — panels resize to fit.
        target = PAGE_PRESETS.get(self.page_preset.get())
        if (old is not None and target is not None and len(old) == 7
                and (old[1], old[6]) != (new[1], new[6])
                and abs(self._plan(old)[1] - target) < 0.1):
            r, c, g, m, pw, ph, spec = new
            cmin = min(n for n, _ in spec) if spec else c
            nw = (target - 2 * m - (cmin - 1) * g) / cmin
            if nw >= 5:
                self.panel_w.set(f"{nw:.2f}".rstrip("0").rstrip("."))
                self.panel_h.set(f"{ph * nw / pw:.2f}".rstrip("0").rstrip("."))
                new = self._template()
        if old is not None and old != new and self._in_slots(old):
            self._last_tmpl = new
            self.apply_template()
            return
        self._last_tmpl = new
        self.redraw()

    def _fits(self) -> bool:
        self._flow(self._style())
        return getattr(self, "_flow_overflow", 0.0) <= 0.05

    def _ensure_fit(self):
        """Per row pattern wider than the journal width: find the largest
        automatic factor (<= 1) at which the typed rows fit, by measuring.
        Text never shrinks, so if even 0.2 cannot fit the factor stays 1 and
        the status line says why."""
        self._fit_warn = ""
        if getattr(self, "_in_fit", False):
            return
        self._auto_k = 1.0
        target = PAGE_PRESETS.get(self.page_preset.get())
        if (not target or not self.per_row.get().strip()
                or not any(not it.pinned for it in self.items)):
            return
        self._in_fit = True
        try:
            if self._fits():
                return
            if not self.autofit.get():           # same sizes in every figure: just warn
                over = getattr(self, "_flow_overflow", 0.0)
                self._fit_warn = (f"Page is {over:.1f} mm wider than {target:g} mm at these sizes "
                                  "\u2014 sizes kept identical to your other figures. Use fewer "
                                  "panels per row, smaller Ticks or Group, or tick Auto-shrink.")
                return
            self._auto_k = 0.2
            if not self._fits():
                self._auto_k = 1.0
                self._fit_warn = (f"Rows can't fit {target:g} mm at these text sizes "
                                  "(labels set the width) \u2014 use fewer panels per row "
                                  "or smaller Ticks / Titles.")
                return
            lo, hi = 0.2, 1.0
            for _ in range(12):
                self._auto_k = (lo + hi) / 2
                if self._fits():
                    lo = self._auto_k
                else:
                    hi = self._auto_k
            self._auto_k = lo
        finally:
            self._in_fit = False
            self._flow(self._style())

    def _fit_rows(self, target: float, m: float) -> bool:
        for _ in range(4):                      # margins barely depend on size
            st = self._style()
            self._flow(st)
            s0 = self._scale()
            best = None
            for r in self._flow_rows:
                nat = [self._natural(it, st) for it in r]
                fixed = sum(n[2] + n[3] for n in nat) + max(0.0, self._f(self.gap, 4)) * (len(r) - 1)
                scal = sum(n[0] for n in nat) / s0
                if scal > 0:
                    sr = (target - 2 * m - fixed) / scal
                    best = sr if best is None else min(best, sr)
            if best is None or best <= 0.2:
                self.status.configure(text="Rows too full for that width.", foreground="#b05000")
                return False
            best = math.floor(best * 1000) / 1000        # round DOWN: never overshoot
            self.scale.set(f"{best:.3f}".rstrip("0").rstrip("."))
        return True

    def fit_width(self):
        """Row layout: ONE scale factor for every size so the widest row fills
        the journal width exactly (text stays at its pt size).  Hand-placed
        layouts: the old behaviour (scale the grid panel)."""
        target = PAGE_PRESETS.get(self.page_preset.get())
        if target is None:
            self.status.configure(text="Pick 85 or 180 mm first.", foreground="#b05000")
            return
        if any(not it.pinned for it in self.items) and self.per_row.get().strip():
            m = max(0.0, self._f(self.margin, 2))
            self._in_fit = True
            self._auto_k = 1.0
            try:
                self.scale.set("0.2")
                ok = self._fits()
                if ok:
                    lo, hi = 0.2, 5.0
                    for _ in range(16):
                        mid = (lo + hi) / 2
                        self.scale.set(f"{mid:.4f}")
                        if self._fits():
                            lo = mid
                        else:
                            hi = mid
                    self.scale.set(f"{math.floor(lo * 1000) / 1000:.3f}".rstrip("0").rstrip("."))
                else:
                    self.scale.set("1")
                    self.status.configure(text="Rows can't fit that width at these text "
                                               "sizes.", foreground="#b05000")
            finally:
                self._in_fit = False
            if ok:
                self.status.configure(text=f"Scale {self._scale():.3f}: widest row = {target:g} mm.",
                                      foreground="black")
            self.redraw()
            return
        if any(not it.pinned for it in self.items):
            self.status.configure(text="Fit width needs a fixed 'Per row' (e.g. 4 2); blank "
                                       "wraps at the journal width instead.", foreground="#b05000")
            return
        r, c, g, m, pw, ph, spec = self._template()
        if spec:
            c = min(n for n, _ in spec)      # the widest panels set the width
        new_w = (target - 2 * m - (c - 1) * g) / c
        if new_w < 5:
            self.status.configure(text="Too many columns for that width.", foreground="#b05000")
            return
        self.panel_w.set(f"{new_w:.2f}".rstrip("0").rstrip("."))
        self.panel_h.set(f"{ph * new_w / pw:.2f}".rstrip("0").rstrip("."))
        self._on_layout_change()

    def _place_new(self, new_items):
        if all(not it.pinned for it in new_items):
            return                             # row layout places them
        need = len(self.items)
        old = [i for i in self.items if i not in new_items]
        if need > len(self._slots()) and (not old or self._in_slots(self._template(), old)):
            # Panels keep their size: add rows (page grows) to fit them
            self._grow_rows(need)
            self._last_tmpl = self._template()
        slots = self._slots()
        used = len([it for it in self.items if it not in new_items])
        for k, it in enumerate(new_items):
            idx = used + k
            if it.kind != "plot":
                # legends / colorbars: narrow strip by default
                base = slots[min(idx, len(slots) - 1)]
                it.w = 14.0 if it.kind == "colorbar" else 30.0
                it.h = max(15.0, base[3])
            if idx < len(slots):
                x, y, w, h = slots[idx]
                it.x, it.y = x, y
                if it.kind == "plot":
                    it.w, it.h = w, h
            else:
                W, H = self._page()
                it.x = min(W - 10, 4 + 6 * (idx - len(slots)))
                it.y = min(H - 10, 4 + 6 * (idx - len(slots)))
                if it.kind == "plot":
                    it.w, it.h = slots[0][2], slots[0][3]

    def _on_shrink(self):
        if self.shrink.get() and PAGE_PRESETS.get(self.page_preset.get()) \
                and self.per_row.get().strip() and self._page()[0] > \
                PAGE_PRESETS[self.page_preset.get()] + 0.05:
            self.fit_width()                    # opted in: shrink now
        else:
            self.redraw()

    def reflow(self):
        """Put every panel back into the row layout (undo hand placement)."""
        for it in self.items:
            it.pinned = False
        self.status.configure(text="All panels laid out in rows.", foreground="black")
        self.redraw()

    def apply_template(self):
        grew = ""
        if len(self.items) > len(self._slots()):
            # Panels keep their size, so add rows (taller page) until all fit
            self._grow_rows(len(self.items))
            grew = f"Rows added so all {len(self.items)} panels fit."
        self._last_tmpl = self._template()
        slots = self._slots()
        for k, it in enumerate(self.items):
            if k < len(slots):
                it.x, it.y, it.w, it.h = slots[k]
            else:
                it.x = it.y = 2 + 4 * (k - len(slots))
        if len(self.items) > len(slots):
            self.status.configure(
                text=f"{len(self.items)} panels but only {len(slots)} slots — the "
                     "extra panels are stacked at the top-left.", foreground="#b05000")
        elif grew:
            self.status.configure(text=grew, foreground="black")
        self.redraw()

    def remove_selected(self):
        if self.sel is None:
            return
        self.items.remove(self.sel)
        self.sel = None
        self._refresh_list()
        self.redraw()

    def clear(self):
        if self.items and not messagebox.askyesno("Clear arranger",
                                                  "Remove all panels?"):
            return
        self.items, self.sel = [], None
        self._refresh_list()
        self.redraw()

    # ── list ─────────────────────────────────────────────────────────────────
    def _letters(self) -> Dict[int, str]:
        out, k = {}, 0
        for it in self.items:
            if it.kind == "plot":
                out[it.id] = chr(ord("A") + k) if k < 26 else f"A{k - 25}"
                k += 1
        return out

    def _refresh_list(self):
        self.lb.delete(0, tk.END)
        let = self._letters()
        for it in self.items:
            tag = let.get(it.id, "·")
            pin = "  \U0001F4CC" if it.pinned else ""
            self.lb.insert(tk.END, f"{tag}  {it.name}{pin}")
        if self.sel in self.items:
            i = self.items.index(self.sel)
            self.lb.selection_set(i)
            self.lb.see(i)
        self._sync_sel_fields()

    def _on_list_select(self, _e=None):
        cur = self.lb.curselection()
        self.sel = self.items[cur[0]] if cur else None
        self._sync_sel_fields()
        self.redraw()

    def _move_in_list(self, d):
        if self.sel is None:
            return
        i = self.items.index(self.sel)
        j = i + d
        if 0 <= j < len(self.items):
            self.items[i], self.items[j] = self.items[j], self.items[i]
            self._refresh_list()
            self.redraw()

    def _sync_sel_fields(self):
        it = self.sel
        for var, v in ((self.sx, it and it.x), (self.sy, it and it.y),
                       (self.sw, it and it.w), (self.sh, it and it.h)):
            var.set("" if it is None else f"{v:.1f}")

    def _apply_sel_geom(self):
        it = self.sel
        if it is None:
            return
        it.pinned = True
        it.x = self._f(self.sx, it.x)
        it.y = self._f(self.sy, it.y)
        it.w = max(5.0, self._f(self.sw, it.w))
        it.h = max(5.0, self._f(self.sh, it.h))
        self.redraw()

    # ── page preset / style ─────────────────────────────────────────────────
    def _on_preset(self):
        self.redraw()           # journal width is a target; see fit_width()

    def _restyle(self):
        self.redraw()

    # ── layout maths ────────────────────────────────────────────────────────
    def _needed_margins(self, it: Panel, st) -> Tuple[float, ...]:
        key = (round(it.w, 2), round(it.h, 2), self._style_key(st))
        if key not in it._mcache and getattr(it.fig(), "_arr_whole", False):
            it._mcache = {key: (0.0, 0.0, 0.0, 0.0), "solo": True}   # lays itself out
        if key not in it._mcache:
            # measure on a FRESH copy: the live figure carries state from
            # earlier redraws, which made results drift (a fitted page came
            # back 0.7 mm wider after save / load)
            f = pickle.loads(it.blob)
            f.set_size_inches(it.w / MM_PER_IN, it.h / MM_PER_IN)
            ax = _main_ax(f)
            _apply_style(f, ax, st)
            cax = _attached_cax(f)
            if cax is not None:
                _style_cax(cax, st)
            m = _measure_margins(f, ax, st=st)
            it._mcache = {key: m, "cbar_extra": getattr(f, "_arr_cbar_extra", 0.0)}
        return it._mcache[key]

    # ── row layout ─────────────────────────────────────────────────────────
    def _content_mm(self, it: Panel, st) -> Tuple[float, float]:
        """Size (mm) of a panel's data area under the shared standard."""
        s = self._scale()
        ah = max(5.0, self._f(self.axes_h, 35)) * s
        f = it.fig()
        if getattr(f, "_arr_whole", False):                 # starburst grid
            nr, nc = _grid_shape(f)
            sq = (self._f(self.sq_mm, 0) * s if self.sq_mm.get().strip()
                  else (ah - (nr - 1) * _GRID_GAP_MM) / nr)
            sq = max(3.0, sq)          # never enlarged for a title (titles wrap instead)
            return (nc * sq + (nc - 1) * _GRID_GAP_MM, nr * sq + (nr - 1) * _GRID_GAP_MM)
        ax = _main_ax(f)
        rng = _violin_range(ax)
        if rng is not None:                                 # violins / bars / LD
            sp = st.get("vspace") or 9.0 * s
            return rng * sp, ah
        if _is_heatmap(ax):                                 # matrix / TM heatmap
            nc = abs(np.diff(ax.get_xlim())[0]); nr = abs(np.diff(ax.get_ylim())[0])
            c = (self._f(self.cell_mm, 0) * s if self.cell_mm.get().strip()
                 else ah / max(1.0, nr))
            cw = max(c, self._text_need(it, st["tick"], st["label"])[1])
            return nc * cw, nr * c                 # height always = rows x cell
        if ax.get_aspect() != "auto":                       # single starburst etc.
            return ah, ah
        kind = getattr(ax, "_arr_kind", None)
        if kind == "trace" and self.trace_w.get().strip():  # every trace panel the same width
            return max(5.0, self._f(self.trace_w, 50)) * s, ah
        if kind == "scatter" and self.scatter_w.get().strip():
            return max(5.0, self._f(self.scatter_w, 35)) * s, ah
        src = getattr(f, "_arr_src_mm", None)
        ratio = (src[0] / src[1]) if src and src[1] > 0 else 1.3
        return ah * min(3.0, max(0.5, ratio)), ah

    def _natural(self, it: Panel, st):
        """(w_ax, h_ax, left, right, bottom, top) for an unpinned panel."""
        if it.kind == "legend":
            # sized from its entries: as many columns as needed to fit the
            # standard plot height
            ah = max(5.0, self._f(self.axes_h, 35)) * self._scale()
            key = ("legend", len(it.spec.get("entries", ())), st["tick"], st["lw"], round(ah, 2))
            if it._mcache.get("legsize", (None,))[0] != key:
                it._mcache["legsize"] = (key, _legend_size(it.spec, st, ah))
            ncol, w, h = it._mcache["legsize"][1]
            it.spec["ncol"] = ncol
            return (w, h, 0.0, 0.0, 0.0, 0.0)
        if it.kind != "plot":
            return (it.w, it.h, 0.0, 0.0, 0.0, 0.0)
        wa, ha = self._content_mm(it, st)
        f = it.fig()
        if getattr(f, "_arr_whole", False):
            key = ("gridLT", st["tick"], st["label"], st["lw"], st.get("titles"))
            if key not in it._mcache:
                f = pickle.loads(it.blob)          # fresh copy (deterministic)
                f.set_size_inches((wa + 60) / MM_PER_IN, (ha + 30) / MM_PER_IN)
                for a in f.axes:
                    _apply_style(f, a, st)
                _layout_grid(f, wa + 60, ha + 30, st)
                it._mcache[key] = f._arr_grid_LT
            L, T, pad = it._mcache[key]
            return (wa, ha, pad + L, pad, pad, pad + T)
        # margins depend on the text, not (much) on the size: measure once
        # per text style, so the fit search below stays fast and stable
        nk = (st["tick"], st["label"], st["lw"], st.get("titles"), st.get("letters"))
        nm = it.__dict__.setdefault("_natm", {})
        if nk not in nm:
            it.w, it.h = wa + 20, ha + 20
            nm[nk] = self._needed_margins(it, st)
        l, r, b, t = nm[nk]
        return (wa, ha, l, r, b, t)

    def _flow(self, st) -> Dict[int, Tuple[float, ...]]:
        """Place every unpinned panel in centred rows; returns their margins.
        Rows: 'Per row' tokens (e.g. 4 2, the last repeats) or, blank, wrap
        at the journal width.  In a row all plot tops / bottoms line up."""
        g = max(0.0, self._f(self.gap, 4)); m = max(0.0, self._f(self.margin, 2))
        flow = [it for it in self.items if not it.pinned]
        pinned = [it for it in self.items if it.pinned]
        nat = {it.id: self._natural(it, st) for it in flow}
        width = {it.id: nat[it.id][0] + nat[it.id][2] + nat[it.id][3] for it in flow}
        toks = [int(t) for t in re.findall(r"\d+", self.per_row.get()) if int(t) > 0]
        target = PAGE_PRESETS.get(self.page_preset.get()) or 180.0
        rows, cur, k = [], [], 0
        blk = object()
        for it in flow:
            if it.block != blk:                  # new experiment block: new row, pattern restarts
                if cur:
                    rows.append(cur); cur = []
                k, blk = 0, it.block
            if toks:
                n = toks[min(k, len(toks) - 1)]
                cur.append(it)
                if len(cur) == n:
                    rows.append(cur); cur = []; k += 1
            else:
                w_now = sum(width[x.id] for x in cur) + min(g, _MIN_GAP_MM) * len(cur)
                if cur and w_now + width[it.id] > target - 2 * m + 0.01:
                    rows.append(cur); cur = []
                cur.append(it)
        if cur:
            rows.append(cur)
        page_t = PAGE_PRESETS.get(self.page_preset.get())      # None = Custom
        avail = (page_t - 2 * m) if page_t else None
        # A typed Per row pattern is the layout and is never re-wrapped (user
        # 2026-11-18: a template build re-wrapped the rows - "changed the
        # layout").  Too wide -> the whole figure shrinks (_ensure_fit).
        self._flow_wrapped = 0
        self._flow_rows = rows
        row_w = [sum(width[x.id] for x in r) + g * (len(r) - 1) for r in rows]
        # narrowest each row can be (gaps closed to the minimum)
        row_min = [sum(width[x.id] for x in r) + min(g, _MIN_GAP_MM) * (len(r) - 1) for r in rows]
        content_w = (max(max(row_min, default=0.0), avail) if avail
                     else max(row_w, default=0.0))
        self._flow_overflow = (max(row_min, default=0.0) - avail) if (avail and toks) else 0.0
        W = content_w + 2 * m
        y = m + (max((it.y + it.h for it in pinned), default=0.0) + g if pinned else 0.0)
        out = {}
        for r, rw in zip(rows, row_w):
            plots = [x for x in r if x.kind == "plot"]
            t_line = max((nat[x.id][5] for x in plots), default=0.0)
            b_line = max((nat[x.id][4] for x in plots), default=0.0)
            h_max = max((nat[x.id][1] for x in plots), default=max(x.h for x in r))
            # Nearly full row (>= 75 % of the width): spread edge to edge by
            # widening the gaps, sizes untouched.  Otherwise: centred.
            gap_r = g
            if len(r) > 1 and rw > content_w + 0.01:
                # a few mm too wide: narrower gaps (never the plots), min 1 mm
                sumw = rw - g * (len(r) - 1)
                gap_r = max(min(g, _MIN_GAP_MM), (content_w - sumw) / (len(r) - 1))
                x = m
            elif (self.spread.get() and len(r) > 1 and rw >= 0.75 * content_w):
                gap_r = g + (content_w - rw) / (len(r) - 1)
                x = m
            else:
                x = m + max(0.0, (content_w - rw) / 2)       # centred row
            for it in r:
                wa, ha, l, rr, b, t = nat[it.id]
                if it.kind == "plot":
                    it.x, it.y = x, y
                    it.w, it.h = l + wa + rr, t_line + ha + b_line
                    out[it.id] = ((0.0, 0.0, b_line, t_line)
                                  if getattr(it.fig(), "_arr_whole", False)
                                  else (l, rr, b_line, t_line))
                elif it.kind == "legend":                    # its own size, top-aligned
                    it.x, it.y, it.w, it.h = x, y + t_line, wa, ha
                else:                                        # colorbar
                    it.x, it.y, it.h = x, y + t_line, h_max
                x += width[it.id] + gap_r
            leg_h = max((nat[x_.id][1] for x_ in r if x_.kind == "legend"), default=0.0)
            y += t_line + max(h_max, leg_h - b_line) + b_line + g
        H = y - g + m if rows else y + m
        ext_w = max((it.x + it.w for it in pinned), default=0.0) + m
        self._flow_page = (max(W, ext_w), max(H, m))
        self._flow_content_w = content_w
        return out

    def _margins(self, st) -> Dict[int, Tuple[float, ...]]:
        flow = self._flow(st) if any(not it.pinned for it in self.items) else {}
        out = self._margins_pinned(st)
        out.update(flow)
        return out

    def _margins_pinned(self, st) -> Dict[int, Tuple[float, ...]]:
        plots = [it for it in self.items if it.kind == "plot" and it.pinned]
        need = {it.id: list(self._needed_margins(it, st)) for it in plots}
        if not self.align.get():
            return {k: tuple(v) for k, v in need.items()}
        # A self-contained panel (plot + its own colorbar, e.g. the Sex-Typical
        # matrix: tall column labels on top, colorbar on the right) is left out
        # of alignment both ways — sharing its margins shrank every other panel
        # in its row/column (user report 2026-11-15: starbursts came out small).
        solo = {it.id for it in plots if it._mcache.get("cbar_extra", 0.0) > 0
                or it._mcache.get("solo")}
        # Fixed 1:1 panels (starbursts) only align with each other, never with
        # violins etc.: a violin's long y title would otherwise widen their
        # shared margin and, at equal aspect, shrink them in both directions.
        def _equal(it):
            try:
                return _main_ax(it.fig()).get_aspect() != "auto"
            except Exception:
                return False
        kind = {it.id: _equal(it) for it in plots}
        out = {k: list(v) for k, v in need.items()}
        tol = 0.6
        for a in plots:
            if a.id in solo:
                continue
            for b in plots:
                if b.id in solo or kind[b.id] != kind[a.id]:
                    continue
                if abs(a.y - b.y) < tol and abs(a.h - b.h) < tol:      # same row
                    out[a.id][2] = max(out[a.id][2], need[b.id][2])
                    out[a.id][3] = max(out[a.id][3], need[b.id][3])
                if abs(a.x - b.x) < tol and abs(a.w - b.w) < tol:      # same column
                    out[a.id][0] = max(out[a.id][0], need[b.id][0])
                    out[a.id][1] = max(out[a.id][1], need[b.id][1])
        # Grid panels (starbursts) take the axes box of a plot in the same row
        # as their squares' top / bottom (bottom, top margins only).
        for g in plots:
            if not g._mcache.get("solo") or not getattr(g.fig(), "_arr_whole", False):
                continue
            # neighbours: plots whose top edge is level with this panel's
            nb = [b for b in plots if b.id not in solo and b.id != g.id
                  and abs(b.y - g.y) < tol]
            if nb:
                ax_top = min(b.y + out[b.id][3] for b in nb)              # page mm
                ax_bot = max(b.y + b.h - out[b.id][2] for b in nb)
                tm = max(0.0, ax_top - g.y)
                bm = max(0.0, (g.y + g.h) - ax_bot)
                if g.h - tm - bm > 5:
                    out[g.id] = [0.0, 0.0, bm, tm]
        return {k: tuple(v) for k, v in out.items()}

    def _prepared_fig(self, it: Panel, st, marg, letter: Optional[str]) -> Figure:
        """A figure for `it` at its page size, styled and laid out."""
        if it.kind == "colorbar":
            return _make_colorbar_fig(it.spec, it.w, it.h, st)
        if it.kind == "legend":
            return _make_legend_fig(it.spec, it.w, it.h, st)
        f = it.fig()
        f.set_size_inches(it.w / MM_PER_IN, it.h / MM_PER_IN)
        if getattr(f, "_arr_whole", False):          # starburst grid: one panel
            for a in f.axes:
                _apply_style(f, a, st)
            vb = (marg[2], marg[3]) if marg and (marg[2] or marg[3]) else None
            cell = _layout_grid(f, it.w, it.h, st, vb)
            for a in f.axes:
                _scale_marks(f, a, cell, cell, st)
            return self._add_letter(it, f, st, letter)
        ax = _main_ax(f)
        _apply_style(f, ax, st)
        if not it.pinned and _is_heatmap(ax):
            ax.set_aspect("auto")       # row layout sets the exact cell box
        _set_box(ax, marg, it.w, it.h)
        kcap = _fit_violin_width(f, ax, it.w, st)
        _scale_marks(f, ax, it.w, it.h, st, kcap)
        cax = _attached_cax(f)
        if cax is not None:
            _style_cax(cax, st)
            _place_cax(f, ax, cax)
        return self._add_letter(it, f, st, letter)

    def _add_letter(self, it: Panel, f: Figure, st, letter):
        if it._letter_artist is not None:
            try:
                it._letter_artist.remove()
            except (ValueError, AttributeError):
                pass
            it._letter_artist = None
        if letter and st["letters"]:
            it._letter_artist = f.text(0.0, 1.0, letter, ha="left", va="top",
                                       fontsize=st["letter"], fontweight="bold")
        return f

    # ── drawing the canvas ──────────────────────────────────────────────────
    def _preview(self, it: Panel, st, marg, letter) -> Optional["ImageTk.PhotoImage"]:
        if not PIL_OK:
            return None
        z = self._z()
        key = (round(it.w, 2), round(it.h, 2), self._style_key(st),
               tuple(round(m, 2) for m in (marg or ())), z, letter)
        if it._imgkey == key and it._img is not None:
            return it._img
        f = self._prepared_fig(it, st, marg, letter)
        f.set_dpi(z * MM_PER_IN)
        canvas = FigureCanvasAgg(f)
        canvas.draw()
        buf = np.asarray(canvas.buffer_rgba())
        img = Image.fromarray(buf.copy(), "RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        it._img = ImageTk.PhotoImage(bg, master=self.cv)
        it._imgkey = key
        return it._img

    def redraw(self):
        self._ensure_fit()
        cv, z, o = self.cv, self._z(), self.ORIGIN
        W, H = self._page()
        self.page_w.set(f"{W:g}"); self.page_h.set(f"{H:g}")    # saved with layouts
        if hasattr(self, "page_lbl"):
            gw = getattr(self, "_group_widened", 0.0)
            if getattr(self, "_fit_warn", ""):
                self.status.configure(text=self._fit_warn, foreground="#b05000")
            elif str(self.status.cget("text")).startswith(("Rows can't fit", "Page is ")):
                self.status.configure(text=f"Page fits {W:.0f} mm.", foreground="black")
            ak = getattr(self, "_auto_k", 1.0)
            self.page_lbl.configure(text=f"Page {W:.1f} \u00d7 {H:.1f} mm" +
                                    (f"  (auto-fit \u00d7{ak:.2f})" if ak < 0.999 else "") +
                                    (f"\nGroup widened to {gw:.1f} mm so labels don't overlap"
                                     if gw else ""))
            target = PAGE_PRESETS.get(self.page_preset.get())
            if target is None:
                self.fit_lbl.configure(text="no width limit", foreground="gray")
            elif W <= target + 0.05:
                self.fit_lbl.configure(text=f"\u2713 fits {target:g} mm "
                                            f"({target - W:.1f} spare)", foreground="#2a7a2a")
            else:
                self.fit_lbl.configure(text=f"\u26a0 {W - target:.1f} mm too wide",
                                       foreground="#b05000")
        cv.delete("all")
        cv.create_rectangle(o, o, o + W * z, o + H * z, fill="white", outline="#888")
        target = PAGE_PRESETS.get(self.page_preset.get())
        if target is not None and abs(target - W) > 0.05:     # journal width guide
            cv.create_line(o + target * z, o - 10, o + target * z, o + H * z + 10,
                           fill="#d08030", dash=(4, 3))
        if self.show_slots.get() and self.items and all(it.pinned for it in self.items):
            for x, y, w, h in self._slots():
                cv.create_rectangle(o + x * z, o + y * z, o + (x + w) * z, o + (y + h) * z,
                                    outline="#c8d4f0", dash=(3, 3))
        st = self._style()
        try:
            self.cv.configure(cursor="watch")
            self.cv.update_idletasks()
            margs = self._margins(st)
            let = self._letters()
            for it in self.items:
                img = self._preview(it, st, margs.get(it.id), let.get(it.id))
                x0, y0 = o + it.x * z, o + it.y * z
                if img is not None:
                    cv.create_image(x0, y0, image=img, anchor="nw",
                                    tags=("item", f"i{it.id}"))
                cv.create_rectangle(x0, y0, x0 + it.w * z, y0 + it.h * z,
                                    outline="#bbbbbb", dash=(2, 2),
                                    tags=("item", f"i{it.id}"))
        except Exception as e:      # a broken panel must not kill the tab
            self.status.configure(text=f"Render error: {e}", foreground="red")
        finally:
            self.cv.configure(cursor="")
        if self.sel in self.items:
            it = self.sel
            x0, y0, x1, y1 = (o + it.x * z, o + it.y * z,
                              o + (it.x + it.w) * z, o + (it.y + it.h) * z)
            cv.create_rectangle(x0, y0, x1, y1, outline="#1e64dc", width=2, tags="selbox")
            hs = self.HANDLE
            cv.create_rectangle(x1 - hs, y1 - hs, x1, y1, fill="#1e64dc",
                                outline="", tags="handle")
        ext_w = max(W, max((it.x + it.w for it in self.items), default=0))
        ext_h = max(H, max((it.y + it.h for it in self.items), default=0))
        cv.configure(scrollregion=(0, 0, 2 * o + ext_w * z, 2 * o + ext_h * z))
        self._sync_sel_fields()

    # ── mouse ───────────────────────────────────────────────────────────────
    def _mm(self, ev) -> Tuple[float, float]:
        z, o = self._z(), self.ORIGIN
        return ((self.cv.canvasx(ev.x) - o) / z, (self.cv.canvasy(ev.y) - o) / z)

    def _hit(self, mx, my) -> Optional[Panel]:
        for it in reversed(self.items):
            if it.x <= mx <= it.x + it.w and it.y <= my <= it.y + it.h:
                return it
        return None

    def _on_press(self, ev):
        self.cv.focus_set()
        mx, my = self._mm(ev)
        z = self._z()
        hs_mm = self.HANDLE / z
        it = self.sel
        if (it is not None and it.x + it.w - hs_mm <= mx <= it.x + it.w + 1
                and it.y + it.h - hs_mm <= my <= it.y + it.h + 1):
            self._drag = ("resize", it, mx, my, it.w, it.h)
            return
        hit = self._hit(mx, my)
        self.sel = hit
        self._refresh_list()
        self.redraw()
        if hit is not None:
            self._drag = ("move", hit, mx, my, hit.x, hit.y)
        else:
            self._drag = None

    def _on_motion(self, ev):
        if not self._drag:
            return
        mode, it, mx0, my0, a0, b0 = self._drag
        mx, my = self._mm(ev)
        z, o = self._z(), self.ORIGIN
        it.pinned = True                       # placed by hand from now on
        if mode == "move":
            nx, ny = self._snap(a0 + mx - mx0), self._snap(b0 + my - my0)
            dx, dy = (nx - it.x) * z, (ny - it.y) * z
            it.x, it.y = nx, ny
            for tag in (f"i{it.id}", "selbox", "handle"):
                self.cv.move(tag, dx, dy)
        else:
            it.w = max(5.0, self._snap(a0 + mx - mx0))
            it.h = max(5.0, self._snap(b0 + my - my0))
            x0, y0 = o + it.x * z, o + it.y * z
            x1, y1 = x0 + it.w * z, y0 + it.h * z
            self.cv.coords("selbox", x0, y0, x1, y1)
            hs = self.HANDLE
            self.cv.coords("handle", x1 - hs, y1 - hs, x1, y1)
        self._sync_sel_fields()

    def _on_release(self, _ev):
        if self._drag:
            self._drag = None
            self.redraw()

    def _nudge(self, dx, dy):
        if self.sel is None:
            return
        step = self._f(self.snap, 1) or 1
        self.sel.pinned = True
        self.sel.x += dx * step
        self.sel.y += dy * step
        self.redraw()

    # ── export ──────────────────────────────────────────────────────────────
    def _export_dpi(self) -> int:
        try:
            v = self.app.export_dpi
            d = int(float(v() if callable(v) else v.get()))
            return d if d > 0 else 300
        except Exception:
            return 300

    def export(self):
        if not self.items:
            messagebox.showwarning("Nothing to export", "The arranger is empty.")
            return
        types = [("SVG (vector)", "*.svg"), ("PNG", "*.png")]
        if PYPDF_OK:
            types.insert(1, ("PDF (vector)", "*.pdf"))
        fp = filedialog.asksaveasfilename(defaultextension=".svg", filetypes=types,
                                          title="Export arranged figure",
                                          initialfile="Figure.svg")
        if not fp:
            return
        ext = fp.rsplit(".", 1)[-1].lower()
        if ext == "pdf" and not PYPDF_OK:
            messagebox.showerror(
                "PDF needs pypdf",
                "Composite PDF export needs the 'pypdf' package.\n\n"
                "Install it with:\n  micromamba install -n worm_suite pypdf\n\n"
                "SVG export is available now and is fully vector.")
            return
        try:
            self.cv.configure(cursor="watch")
            self.cv.update_idletasks()
            if ext == "png":
                self._export_png(fp)
            elif ext == "pdf":
                self._export_pdf(fp)
            else:
                self._export_svg(fp)
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            return
        finally:
            self.cv.configure(cursor="")
            self.redraw()        # previews were re-rendered at export DPI
        W, H = self._page()
        messagebox.showinfo("Exported", f"Saved {W:g} × {H:g} mm figure:\n{fp}")

    _PANEL_TYPES = [("SVG (vector)", "*.svg"), ("PDF (vector)", "*.pdf"), ("PNG", "*.png")]

    def _save_panel(self, it: Panel, f: Figure, fp: str):
        """One panel at exactly its arranged size (mm) and style — no tight
        bbox, so panels exported separately line up when re-assembled."""
        ext = fp.rsplit(".", 1)[-1].lower()
        if ext not in ("svg", "pdf", "png"):
            ext, fp = "svg", fp + ".svg"
        if ext == "svg":
            save_editable_svg(f, fp, transparent=True, dpi=self._export_dpi())
        else:
            f.savefig(fp, format=ext, transparent=True, dpi=self._export_dpi())
        it._imgkey = None
        return fp

    def export_selected(self):
        """Export only the selected panel (or legend / colour scale)."""
        it = self.sel
        if it is None:
            messagebox.showwarning("No panel selected",
                                   "Click a panel on the page (or in the list) first.")
            return
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", it.name)[:60] or "panel"
        fp = filedialog.asksaveasfilename(defaultextension=".svg",
                                          filetypes=self._PANEL_TYPES,
                                          title="Export selected panel",
                                          initialfile=f"{safe}.svg")
        if not fp:
            return
        st = self._style()
        try:
            f = self._prepared_fig(it, st, self._margins(st).get(it.id),
                                   self._letters().get(it.id))
            fp = self._save_panel(it, f, fp)
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            return
        finally:
            self.redraw()
        messagebox.showinfo("Exported", f"Saved {it.w:g} × {it.h:g} mm panel:\n{fp}")

    def export_each(self):
        """Export every panel as its own file: <name>_01_<panel>.<ext>."""
        if not self.items:
            messagebox.showwarning("Nothing to export", "The arranger is empty.")
            return
        fp = filedialog.asksaveasfilename(defaultextension=".svg",
                                          filetypes=self._PANEL_TYPES,
                                          title="Export each panel — choose base name and format",
                                          initialfile="Figure_panels.svg")
        if not fp:
            return
        base, _, ext = fp.rpartition(".")
        if not base or ext.lower() not in ("svg", "pdf", "png"):
            base, ext = fp, "svg"
        written = []
        try:
            for k, (it, f) in enumerate(self._each_prepared()):
                safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", it.name)[:50] or "panel"
                written.append(self._save_panel(it, f, f"{base}_{k + 1:02d}_{safe}.{ext.lower()}"))
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            return
        finally:
            self.redraw()
        messagebox.showinfo("Exported", f"Saved {len(written)} panel file(s), e.g.:\n"
                            + "\n".join(written[:4]) + ("\n…" if len(written) > 4 else ""))

    def _each_prepared(self):
        st = self._style()
        margs = self._margins(st)
        let = self._letters()
        for it in self.items:
            yield it, self._prepared_fig(it, st, margs.get(it.id), let.get(it.id))
            it._imgkey = None        # preview cache invalid after export render

    def svg_text(self) -> str:
        self._ensure_fit()
        W, H = self._page()
        dpi = self._export_dpi()
        parts = [f'<?xml version="1.0" encoding="utf-8" standalone="no"?>\n'
                 f'<svg xmlns="http://www.w3.org/2000/svg" '
                 f'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 f'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" version="1.1" '
                 f'width="{W:g}mm" height="{H:g}mm" '
                 f'viewBox="0 0 {W * PT_PER_MM:.3f} {H * PT_PER_MM:.3f}">\n']
        for k, (it, f) in enumerate(self._each_prepared()):
            svg = save_editable_svg(f, None, transparent=True, dpi=dpi)
            inner = _svg_inner(svg.decode("utf-8"), f"p{k + 1}_")
            safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", it.name)[:60]
            lbl = it.name.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
            parts.append(f'<g id="panel{k + 1}_{safe}" inkscape:label="Panel {k + 1} · {lbl}" '
                         f'transform="translate('
                         f'{it.x * PT_PER_MM:.3f} {it.y * PT_PER_MM:.3f})">'
                         f'{inner}</g>\n')
        parts.append("</svg>\n")
        return "".join(parts)

    def _export_svg(self, fp):
        with open(fp, "w", encoding="utf-8") as fh:
            fh.write(self.svg_text())

    def _export_pdf(self, fp):
        W, H = self._page()
        dpi = self._export_dpi()
        page = PageObject.create_blank_page(width=W * PT_PER_MM, height=H * PT_PER_MM)
        for it, f in self._each_prepared():
            buf = io.BytesIO()
            f.savefig(buf, format="pdf", transparent=True, dpi=dpi)
            src = PdfReader(io.BytesIO(buf.getvalue())).pages[0]
            page.merge_transformed_page(src, Transformation().translate(
                it.x * PT_PER_MM, (H - it.y - it.h) * PT_PER_MM))
        w = PdfWriter()
        w.add_page(page)
        with open(fp, "wb") as fh:
            w.write(fh)

    def _export_png(self, fp):
        W, H = self._page()
        dpi = self._export_dpi()
        px = dpi / MM_PER_IN
        out = Image.new("RGBA", (int(round(W * px)), int(round(H * px))),
                        (255, 255, 255, 255))
        for it, f in self._each_prepared():
            f.set_dpi(dpi)
            c = FigureCanvasAgg(f)
            c.draw()
            img = Image.fromarray(np.asarray(c.buffer_rgba()).copy(), "RGBA")
            out.alpha_composite(img, (int(round(it.x * px)), int(round(it.y * px))))
        out.save(fp, dpi=(dpi, dpi))

    # ── save / load layout ─────────────────────────────────────────────────
    def _settings(self) -> dict:
        names = ("titles", "page_preset", "page_w", "page_h", "panel_w", "panel_h",
                 "rows", "cols", "row_cols", "gap", "margin",
                 "snap", "zoom", "tick_pt", "label_pt", "lw", "letters", "letter_pt",
                 "align", "show_slots", "vspace", "vcenter",
                 "axes_h", "cell_mm", "sq_mm", "trace_w", "scatter_w",
                 "per_row", "scale", "spread", "autofit")
        return {n: getattr(self, n).get() for n in names}

    def save_layout(self):
        if not self.items:
            messagebox.showwarning("Nothing to save", "The arranger is empty.")
            return
        fp = filedialog.asksaveasfilename(defaultextension=".wfig",
                                          filetypes=[("Worm figure layout", "*.wfig")],
                                          title="Save figure layout")
        if not fp:
            return
        with open(fp, "wb") as fh:
            pickle.dump({"version": 1, "settings": self._settings(),
                         "items": [it.state() for it in self.items],
                         "next_id": self._next_id}, fh)
        self.status.configure(text=f"Layout saved: {fp}", foreground="black")

    def load_layout(self):
        fp = filedialog.askopenfilename(filetypes=[("Worm figure layout", "*.wfig")],
                                        title="Load figure layout")
        if not fp:
            return
        try:
            with open(fp, "rb") as fh:
                d = pickle.load(fh)     # only open layouts you saved yourself
            st = d["settings"]
            self.row_cols.set("")           # older layouts: plain grid
            for n, v in st.items():
                getattr(self, n).set(v)
            if "panel_w" not in st:     # layout saved before fixed panel size
                r, c, g, m = (max(1, int(float(st["rows"]))), max(1, int(float(st["cols"]))),
                              float(st["gap"]), float(st["margin"]))
                self.panel_w.set(f"{(float(st['page_w']) - 2 * m - (c - 1) * g) / c:g}")
                self.panel_h.set(f"{(float(st['page_h']) - 2 * m - (r - 1) * g) / r:g}")
            self._last_tmpl = self._template()
            self.items = [Panel.from_state(s) for s in d["items"]]
            if "axes_h" not in st:      # saved before row layout: exactly as it was
                for it in self.items:
                    it.pinned = True
            # Older layouts: bring every panel to the lab colour scheme
            # (herm #BE1E2D, male #2E3192 — user rule 2026-11-15)
            # (food / opto: the host leaves recolor_on_load False, so the
            # colours chosen in the viewer are kept)
            n_re = 0
            for it in (self.items if getattr(self.app, "recolor_on_load", False) else []):
                try:
                    if it.kind == "plot":
                        f = it.fig()
                        k = recolor_to_scheme(f, it.name)
                        if k:
                            it.blob = pickle.dumps(f); n_re += 1
                    elif it.kind == "legend":
                        n_re += bool(recolor_legend_spec(it.spec, it.name))
                except Exception:
                    pass                 # a panel that cannot be recoloured stays as is
            self._next_id = d.get("next_id", len(self.items) + 1)
            self.sel = None
        except Exception as e:
            messagebox.showerror("Load failed", str(e))
            return
        self._refresh_list()
        self.redraw()
        if n_re:
            self.status.configure(text=f"Layout loaded \u2014 {n_re} panel(s) recoloured to "
                                       "the lab colours (herm #BE1E2D, male #2E3192).",
                                  foreground="black")
