"""
svg_export.py — editable, named SVG for vector editors (2026-11-12)
====================================================================

User goal: any exported graph can be ungrouped and recoloured in Illustrator,
CorelDraw, Inkscape or Affinity without fighting the file.

  name_artists(fig)       give every element a readable name *before* saving
                          ("Roam · HermWT · violin", "Dwell · y axis", …).
                          Names already set by the plotting code are kept.
  unclipped_inside(fig)   context manager: switches clipping off for artists
                          that lie entirely inside their axes, so the SVG has
                          no needless clip groups (real clipping is kept).
  make_editable(svg)      post-process matplotlib's SVG:
                            * every marker reference (<use href="#m…">) becomes
                              a plain <circle> (or a plain <path> for other
                              marker shapes) carrying its own colour;
                            * names become valid, unique ids (layer names in
                              Illustrator / CorelDraw) plus inkscape:label with
                              the readable original (layer name in Inkscape).
Text stays text (svg.fonttype = "none" is set by the viewer).
"""
from __future__ import annotations

import contextlib
import io
import re
import xml.etree.ElementTree as ET

import numpy as np

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
INK_NS = "http://www.inkscape.org/namespaces/inkscape"
for _p, _u in (("", SVG_NS), ("xlink", XLINK_NS), ("inkscape", INK_NS),
               ("rdf", "http://www.w3.org/1999/02/22-rdf-syntax-ns#"),
               ("dc", "http://purl.org/dc/elements/1.1/"),
               ("cc", "http://creativecommons.org/ns#")):
    ET.register_namespace(_p, _u)

_S = "{%s}" % SVG_NS
_HREF = "{%s}href" % XLINK_NS
_LABEL = "{%s}label" % INK_NS


# ─────────────────────────────────────────────────────────────────────────────
# 1. Names
# ─────────────────────────────────────────────────────────────────────────────
def _kind(a) -> str:
    from matplotlib.collections import PathCollection, LineCollection, PolyCollection
    from matplotlib.lines import Line2D
    from matplotlib.image import AxesImage
    from matplotlib.text import Text
    if isinstance(a, PathCollection):
        return "points"
    if isinstance(a, LineCollection):
        return "lines"
    if isinstance(a, PolyCollection):
        return "shape"
    if isinstance(a, Line2D):
        return "line"
    if isinstance(a, AxesImage):
        return "image"
    if isinstance(a, Text):
        t = a.get_text().replace("\n", " ").strip()
        return f"text '{t[:24]}'" if t else "text"
    return "shape"


def _name_legend(leg, base: str) -> None:
    """Name a legend and each entry: "<base> · <label> · key / label"."""
    if not leg.get_gid():
        leg.set_gid(base)
    handles = getattr(leg, "legend_handles", None) or getattr(leg, "legendHandles", [])
    for t, h in zip(leg.get_texts(), handles):
        lab = t.get_text().replace("\n", " ").strip()
        if not t.get_gid():
            t.set_gid(f"{base} · {lab} · label")
        if h is not None and not h.get_gid():
            h.set_gid(f"{base} · {lab} · key")
    fr = leg.get_frame()
    if fr is not None and not fr.get_gid():
        fr.set_gid(f"{base} · frame")


def name_artists(fig) -> None:
    """Give every unnamed artist a readable gid (matplotlib writes gid as the
    SVG group id).  Plot code sets the important ones explicitly."""
    for i, ax in enumerate(fig.axes):
        if hasattr(ax, "_colorbar"):
            if not ax.get_gid():
                lbl = ax.get_ylabel() or ax.get_xlabel()
                ax.set_gid(f"colorbar · {lbl}" if lbl else "colorbar")
            continue
        title = " ".join(ax.get_title(loc=l) for l in ("left", "center", "right")
                         if ax.get_title(loc=l)).replace("\n", " ").strip()
        if not title:
            sup = getattr(fig, "_suptitle", None)
            title = (sup.get_text().replace("\n", " ").strip()
                     if sup is not None and sup.get_text() else "")
        title = title or f"panel {i + 1}"
        if not ax.get_gid():
            ax.set_gid(f"{title} · panel")
        for obj, nm in ((ax.xaxis, "x axis"), (ax.yaxis, "y axis"),
                        (ax.title, "title"), (ax.xaxis.label, "x axis title"),
                        (ax.yaxis.label, "y axis title")):
            if not obj.get_gid():
                obj.set_gid(f"{title} · {nm}")
        for side, sp in ax.spines.items():
            if not sp.get_gid():
                sp.set_gid(f"{title} · {side} axis line")
        leg = ax.get_legend()
        if leg is not None:
            _name_legend(leg, f"{title} · legend")
        for a in list(ax.collections) + list(ax.lines) + list(ax.patches) + \
                list(ax.images) + list(ax.texts):
            if a.get_gid():
                continue
            lab = str(a.get_label() or "")
            lab = "" if lab.startswith("_") else lab
            a.set_gid(f"{title} · {lab + ' · ' if lab else ''}{_kind(a)}")
    sup = getattr(fig, "_suptitle", None)
    if sup is not None and not sup.get_gid():
        sup.set_gid("figure title")
    for t in fig.texts:
        if not t.get_gid():
            t.set_gid(f"figure {_kind(t)}")
    for lg in fig.legends:
        _name_legend(lg, "legend")


# ─────────────────────────────────────────────────────────────────────────────
# 2. Clipping only where it is needed
# ─────────────────────────────────────────────────────────────────────────────
@contextlib.contextmanager
def unclipped_inside(fig):
    """Turn clipping off (temporarily) for artists drawn fully inside their
    axes; matplotlib then writes them without a clip group."""
    changed = []
    try:
        try:
            renderer = fig.canvas.get_renderer()
        except Exception:
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            renderer = FigureCanvasAgg(fig).get_renderer()
        for ax in fig.axes:
            box = ax.bbox
            for a in list(ax.collections) + list(ax.lines) + list(ax.patches) + list(ax.images):
                if not a.get_clip_on() or not a.get_visible():
                    continue
                try:
                    pts = a.get_window_extent(renderer).get_points()
                except Exception:
                    pts = np.array([[np.inf, np.inf], [-np.inf, -np.inf]])
                if not np.all(np.isfinite(pts)) and hasattr(a, "get_sizes"):
                    # scatter layers: matplotlib may return an empty box —
                    # use the dot centres plus the largest dot radius
                    try:
                        off = np.asarray(a.get_offsets(), float)
                        if len(off):
                            xy = a.get_offset_transform().transform(off)
                            sz = np.asarray(a.get_sizes(), float)
                            rad = (np.sqrt(sz.max()) / 2 * fig.dpi / 72.0) if len(sz) else 0.0
                            pts = np.array([xy.min(0) - rad, xy.max(0) + rad])
                    except Exception:
                        pass
                if not np.all(np.isfinite(pts)) and hasattr(a, "get_segments"):
                    # line collections (error bars): their segment end points
                    try:
                        segs = [np.asarray(sg, float) for sg in a.get_segments() if len(sg)]
                        if segs:
                            xy = a.get_transform().transform(np.vstack(segs))
                            lw = float(np.max(a.get_linewidths())) * fig.dpi / 72.0
                            pts = np.array([xy.min(0) - lw, xy.max(0) + lw])
                    except Exception:
                        pass
                if not np.all(np.isfinite(pts)) and hasattr(a, "get_paths"):
                    # shape collections (e.g. heatmap cells): their outlines
                    try:
                        vs = [p.vertices for p in a.get_paths() if len(p.vertices)]
                        if vs:
                            xy = a.get_transform().transform(np.vstack(vs))
                            pts = np.array([xy.min(0), xy.max(0)])
                    except Exception:
                        pass
                if not np.all(np.isfinite(pts)):
                    continue
                (x0, y0), (x1, y1) = pts
                # outlines are centred on the edge: allow half the line width
                try:
                    lw = float(np.max(np.atleast_1d(a.get_linewidth()))) * fig.dpi / 72.0 / 2
                except Exception:
                    lw = 0.0
                tol = 0.5 + lw
                if (x0 >= box.x0 - tol and x1 <= box.x1 + tol and
                        y0 >= box.y0 - tol and y1 <= box.y1 + tol):
                    a.set_clip_on(False)
                    changed.append(a)
        yield
    finally:
        for a in changed:
            a.set_clip_on(True)


# ─────────────────────────────────────────────────────────────────────────────
# 3. SVG post-processing
# ─────────────────────────────────────────────────────────────────────────────
_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:e-?\d+)?")


def _style_dict(s: str) -> dict:
    out = {}
    for part in (s or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _style_str(d: dict) -> str:
    return "; ".join(f"{k}: {v}" for k, v in d.items())


def _circle_radius(d: str):
    """Radius if a marker path is matplotlib's circle (Bezier, centred on 0)."""
    if "C" not in d:
        return None
    nums = np.array([float(v) for v in _NUM.findall(d)])
    if len(nums) < 8 or len(nums) % 2:
        return None
    xs, ys = nums[0::2], nums[1::2]
    r = max(abs(xs.min()), xs.max(), abs(ys.min()), ys.max())
    if r <= 0:
        return None
    if all(abs(v - r) < 0.02 * r + 1e-6 for v in (abs(xs.min()), xs.max(), abs(ys.min()), ys.max())):
        return r
    return None


def _safe_id(name: str) -> str:
    s = name.replace("·", "_").replace("—", "-").replace("±", "pm")
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_.-") or "item"
    if not re.match(r"[A-Za-z_]", s):
        s = "n" + s
    return s[:80]


def make_editable(svg_bytes: bytes) -> bytes:
    root = ET.fromstring(svg_bytes)
    parent = {c: p for p in root.iter() for c in p}

    # marker definitions
    markers = {}
    for defs in root.iter(_S + "defs"):
        for el in list(defs):
            if el.tag == _S + "path" and el.get("id"):
                markers[el.get("id")] = (el, defs)

    used = set()
    for use in list(root.iter(_S + "use")):
        ref = (use.get(_HREF) or use.get("href") or "").lstrip("#")
        if ref not in markers:
            continue
        mdef, _ = markers[ref]
        used.add(ref)
        x, y = float(use.get("x", 0)), float(use.get("y", 0))
        style = _style_dict(mdef.get("style", ""))
        style.update(_style_dict(use.get("style", "")))
        d = mdef.get("d", "")
        r = _circle_radius(d)
        if r is not None:
            new = ET.Element(_S + "circle", {"cx": f"{x:.4f}", "cy": f"{y:.4f}",
                                            "r": f"{r:.4f}", "style": _style_str(style)})
        else:
            new = ET.Element(_S + "path", {"d": d, "transform": f"translate({x:.4f} {y:.4f})",
                                          "style": _style_str(style)})
        p = parent[use]
        p.insert(list(p).index(use), new)
        p.remove(use)
        parent[new] = p
    for ref in used:
        el, defs = markers[ref]
        if el in list(defs):
            defs.remove(el)
    for defs in list(root.iter(_S + "defs")):
        if len(defs) == 0 and defs in parent:
            parent[defs].remove(defs)

    # one clip per group, not per shape: if every child of a group carries the
    # same clip-path (hexbin writes one per hexagon), move it to the group —
    # a single clip group instead of thousands in Illustrator / CorelDraw
    for g in list(root.iter(_S + "g")):
        kids = list(g)
        clips = {k.get("clip-path") for k in kids}
        if len(kids) > 1 and len(clips) == 1 and None not in clips and not g.get("clip-path"):
            g.set("clip-path", clips.pop())
            for k in kids:
                del k.attrib["clip-path"]

    # rasterised layers (e.g. "All points" clouds) arrive as unnamed images
    for el in root.iter(_S + "image"):
        if not el.get("id"):
            el.set("id", "rasterised points (image)")

    # invisible background boxes: unnamed matplotlib "patch_N" groups whose
    # shapes have neither fill nor stroke (clutter in the Layers panel)
    def _invisible(el):
        st = _style_dict(el.get("style", ""))
        fill = st.get("fill", el.get("fill", "#000000"))
        stroke = st.get("stroke", el.get("stroke", "none"))
        return fill == "none" and stroke == "none"
    for g in list(root.iter(_S + "g")):
        if re.fullmatch(r"patch_\d+", g.get("id", "")) and g in parent:
            shapes = [e for e in g.iter() if e is not g]
            if shapes and all(e.tag == _S + "path" and _invisible(e) for e in shapes):
                parent[g].remove(g)

    # readable names -> valid unique ids + inkscape:label
    seen = set(el.get("id") for el in root.iter() if el.get("id"))
    counts: dict = {}
    for el in root.iter():
        orig = el.get("id")
        if not orig or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", orig):
            continue
        base = _safe_id(orig)
        n = counts.get(base, 0)
        new = base if n == 0 and base not in seen else f"{base}_{n + 1}"
        while new in seen:
            n += 1
            new = f"{base}_{n + 1}"
        counts[base] = n + 1
        seen.add(new)
        el.set("id", new)
        el.set(_LABEL, orig)

    buf = io.BytesIO()
    ET.ElementTree(root).write(buf, xml_declaration=True, encoding="utf-8")
    return buf.getvalue()


def save_editable_svg(fig, fp_or_buf, **savefig_kw) -> bytes:
    """name_artists + unclipped_inside + savefig(svg) + make_editable.
    Writes to fp_or_buf if given (path or file object) and returns the bytes."""
    name_artists(fig)
    buf = io.BytesIO()
    with unclipped_inside(fig):
        fig.savefig(buf, format="svg", **savefig_kw)
    out = make_editable(buf.getvalue())
    if fp_or_buf is not None:
        if hasattr(fp_or_buf, "write"):
            fp_or_buf.write(out)
        else:
            with open(fp_or_buf, "wb") as fh:
                fh.write(out)
    return out
