"""
plot_data.py — write the data behind a plot (ported from worm_graph_viewer_v1).

A plot's export record is  {"sheets": {name: DataFrame}, "meta": [(setting, value), ...]}.
write_plot_export() writes it as one .xlsx workbook (an "Info" sheet with the
settings, then one sheet per table) or, for .csv, one file per table plus
<base>__Info.csv.  Tables too long for Excel are written as CSV instead.
Used by each tab's "Export data…" button and by the Figure Arranger's
"Export figure data", so both write the same files.
"""
from __future__ import annotations

import os
import re

import pandas as pd

try:
    import openpyxl  # noqa: F401  (pandas' .xlsx writer)
    XLSX_OK = True
except ImportError:
    XLSX_OK = False

XLSX_MAX_ROWS = 1_048_575          # Excel's row limit minus the header


def write_plot_export(rec: dict, fp: str):
    """Write one plot's data to `fp`. Returns (files written, sheets)."""
    sheets = {k: v for k, v in rec["sheets"].items() if v is not None and not v.empty}
    info = pd.DataFrame(rec["meta"], columns=["Setting", "Value"])
    info = pd.concat([info, pd.DataFrame(
        [(f"Sheet: {k}", f"{len(v):,} rows") for k, v in sheets.items()],
        columns=["Setting", "Value"])], ignore_index=True)
    ext = os.path.splitext(fp)[1].lower()
    if ext == ".xlsx" and (not XLSX_OK or any(len(v) > XLSX_MAX_ROWS for v in sheets.values())):
        fp, ext = os.path.splitext(fp)[0] + ".csv", ".csv"
    written = []
    if ext == ".xlsx":
        used = set()
        with pd.ExcelWriter(fp, engine="openpyxl") as xw:
            info.to_excel(xw, sheet_name="Info", index=False)
            for name, df in sheets.items():
                sn = re.sub(r"[\[\]:*?/\\]", "-", name)[:31]
                while sn in used:
                    sn = sn[:28] + f"_{len(used)}"
                used.add(sn)
                df.to_excel(xw, sheet_name=sn, index=False)
        written.append(fp)
    else:
        base = os.path.splitext(fp)[0]
        for k, name in enumerate(sheets):
            tag = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
            out = f"{base}.csv" if k == 0 else f"{base}__{tag}.csv"
            sheets[name].to_csv(out, index=False)
            written.append(out)
        info.to_csv(f"{base}__Info.csv", index=False)
        written.append(f"{base}__Info.csv")
    return written, sheets
