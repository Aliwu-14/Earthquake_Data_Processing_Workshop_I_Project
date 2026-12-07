#!/usr/bin/env python3
"""Generate the standalone Plotly HTML dashboard for mid/deep classification.

Reads locked tables under 09_depth_source and 12_middeep_ml (read-only).
Writes only into 13_middeep_interactive/.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
PRED_PATH = REPO / "12_middeep_ml" / "tables" / "predictions_union.csv"
SUP_PATH = REPO / "09_depth_source" / "tables" / "supervised_union.csv"
BOUNDARY_PATH = (
    REPO / "07_external" / "context" / "tectonicplates" / "GeoJSON" / "PB2002_boundaries.json"
)
TEMPLATE = ROOT / "dashboard_template.html"
OUT_HTML = ROOT / "middeep_interactive_dashboard.html"

DIST_BINS = ["0-25", "25-50", "50-100", "100-200", "200-500", ">500"]
SPLIT_ORDER = ["train", "val", "test", "holdout"]
RG_ORDER = ["china_only", "pacific_only", "overlap"]
CATALOG_CUTOFF_UTC = "2026-11-26T07:43:30Z"
CATALOG_CUTOFF_LOCAL = "2026-11-26 15:43:30（珀斯 / 北京时间）"


def _plotly_js_path() -> Path:
    """Plotly bundle shipped with the installed package, not a fixed venv path."""
    import plotly

    path = Path(plotly.__file__).resolve().parent / "package_data" / "plotly.min.js"
    if not path.is_file():
        raise FileNotFoundError(f"plotly.min.js not found at {path}")
    return path


def load_joined() -> tuple[pd.DataFrame, dict]:
    """Read the locked prediction table and left-join magnitude by event id.

    Returns:
        The joined frame and a small count report. Missing magnitudes stay
        missing.
    """
    pred = pd.read_csv(PRED_PATH)
    mag = pd.read_csv(SUP_PATH, usecols=["id", "mag"])
    if mag["id"].duplicated().any():
        mag = mag.drop_duplicates("id", keep="first")
    out = pred.merge(mag, on="id", how="left")
    n = len(out)
    n_mag = int(out["mag"].notna().sum())
    report = {
        "n_pred": int(len(pred)),
        "n_joined": n,
        "n_with_mag": n_mag,
        "n_mag_missing": int(n - n_mag),
        "mag_source": str(SUP_PATH),
        "pred_source": str(PRED_PATH),
        "split_counts": out["split"].value_counts().reindex(SPLIT_ORDER).fillna(0).astype(int).to_dict(),
        "y_positives": int((out["y"] == 1).sum()),
        "region_counts": out["region_group"].value_counts().reindex(RG_ORDER).fillna(0).astype(int).to_dict(),
        "catalog_cutoff_utc": CATALOG_CUTOFF_UTC,
        "catalog_cutoff_local": CATALOG_CUTOFF_LOCAL,
    }
    return out, report


def _round_or_none(v, ndigits):
    """Round a finite number, or return None when the value is missing."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return round(float(v), ndigits)


def compact_payload(df: pd.DataFrame, boundaries: dict) -> dict:
    """Pack events and boundary coordinates into the JSON the page embeds."""
    plates = sorted(df["PB2002_plate"].astype(str).unique())
    plate_index = {p: i for i, p in enumerate(plates)}
    split_index = {s: i for i, s in enumerate(SPLIT_ORDER)}
    rg_index = {s: i for i, s in enumerate(RG_ORDER)}
    bin_index = {s: i for i, s in enumerate(DIST_BINS)}
    missing_bin = df["dist_bin"].isna().sum()
    if missing_bin:
        raise ValueError(f"dist_bin has {missing_bin} missing values")
    unknown = set(df["dist_bin"].unique()) - set(DIST_BINS)
    if unknown:
        raise ValueError(f"unexpected dist_bin values: {unknown}")

    return {
        "ids": df["id"].astype(str).tolist(),
        "year": df["year"].astype(int).tolist(),
        "split": df["split"].map(split_index).astype(int).tolist(),
        "mag": [_round_or_none(v, 2) for v in df["mag"]],
        "depth": [round(float(v), 2) for v in df["depth"]],
        "y": df["y"].astype(int).tolist(),
        "p": [round(float(v), 6) for v in df["p_xgboost"]],
        "pGlm": [round(float(v), 6) for v in df["p_tectonic_glm_plate"]],
        "plate": df["PB2002_plate"].map(plate_index).astype(int).tolist(),
        "dist": [round(float(v), 1) for v in df["dist_to_plate_boundary_km"]],
        "bin": df["dist_bin"].map(bin_index).astype(int).tolist(),
        "rg": df["region_group"].map(rg_index).astype(int).tolist(),
        "lon": [round(float(v), 5) for v in df["longitude"]],
        "lat": [round(float(v), 5) for v in df["latitude"]],
        "plates": plates,
        "bins": DIST_BINS,
        "boundaries": boundaries,
        "cutoff_utc": CATALOG_CUTOFF_UTC,
    }


def _sep_xy(segments):
    """Flatten line segments into x and y lists, with None between segments."""
    lon, lat = [], []
    for seg in segments:
        if lon:
            lon.append(None)
            lat.append(None)
        for x, y in seg:
            lon.append(round(x, 4))
            lat.append(round(y, 4))
    return lon, lat


def load_boundaries(path: Path = BOUNDARY_PATH) -> dict:
    """Read PB2002 GeoJSON boundaries in the standard frame and a 0–360 frame."""
    with path.open(encoding="utf-8") as f:
        geo = json.load(f)
    segs_std = []
    segs_360 = []
    for feat in geo["features"]:
        coords = feat["geometry"]["coordinates"]
        if len(coords) < 2:
            continue
        segs_std.append([[float(c[0]), float(c[1])] for c in coords])
        # wrap to 0-360 and split at the dateline jump
        cur = []
        prev = None
        for c in coords:
            lon, lat = float(c[0]), float(c[1])
            w = lon + 360.0 if lon < 0 else lon
            if prev is not None and abs(w - prev) > 180:
                if len(cur) >= 2:
                    segs_360.append(cur)
                cur = []
            cur.append([w, lat])
            prev = w
        if len(cur) >= 2:
            segs_360.append(cur)
    lon, lat = _sep_xy(segs_std)
    lon360, lat360 = _sep_xy(segs_360)
    return {"lon": lon, "lat": lat, "lon360": lon360, "lat360": lat360}


def build_html(df: pd.DataFrame, out_path: Path = OUT_HTML) -> dict:
    """Inject the payload and Plotly.js into the Chinese template and write HTML.

    Returns:
        File size and event count for the written page.
    """
    boundaries = load_boundaries()
    payload = compact_payload(df, boundaries)
    template = TEMPLATE.read_text(encoding="utf-8")
    if "__PLOTLY_JS__" not in template or "__PAYLOAD_JSON__" not in template:
        raise RuntimeError("dashboard template is missing injection markers")
    payload_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if "</script>" in payload_json.lower():
        raise RuntimeError("payload contains </script>; refusing to inject")
    plotly_js = _plotly_js_path().read_text(encoding="utf-8")
    html = template.replace("__PAYLOAD_JSON__", payload_json).replace(
        "__PLOTLY_JS__", plotly_js
    )
    out_path.write_text(html, encoding="utf-8")
    size = out_path.stat().st_size
    return {
        "html": str(out_path),
        "bytes": size,
        "mb": round(size / (1024 * 1024), 2),
        "n_events": len(df),
        "n_boundary_vertices_std": sum(1 for v in boundaries["lon"] if v is not None),
    }


def main() -> dict:
    """Build the Chinese offline page from the locked tables and print a report."""
    df, join_report = load_joined()
    html_report = build_html(df)
    report = {**join_report, **html_report}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    main()
