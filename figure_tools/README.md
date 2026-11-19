# figure_tools

Figure tools used by the food and opto graph viewers
(`food_analysis/graph_viewer_food.py`, `opto_analysis/graph_viewer_opto.py`).
Nothing here is launched directly; the viewers import it.

| File | What it does |
|---|---|
| `figure_arranger.py` | Figure Arranger tab: panels with uniform size, rows, templates, SVG/PDF/PNG export |
| `svg_export.py` | Editable SVG: named layers, plain circles, minimal clip groups |
| `sex_colors.py` | Lab colours (herm `#BE1E2D`, male `#2E3192`) |
| `plot_data.py` | Writes a plot's data (Info + data sheets) as .xlsx or CSV |

`figure_arranger.py`, `svg_export.py`, `sex_colors.py` copied on 2026-11-19 from `RF_worm_greg_project` (worm_graph_viewer_v1).
This copy is maintained separately for this pipeline. Changes here do
not go back to that project, and changes there do not come here.

Fallback: tag `pre-arranger` (suite, food_analysis, opto_analysis) is the
state before the arranger was ported.
