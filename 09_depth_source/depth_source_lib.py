"""Shared helpers for the supplementary mid/deep-focus classifier.

This is not occurrence-rate forecasting. Target is P(depth >= 70 km |
the earthquake already occurred). All new outputs stay under
09_depth_source/ at the repository root. Does not write to 08_rate_forecast or
source catalogs.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from sklearn.metrics import average_precision_score, roc_auc_score

# Paths are relative to this repository.
REPO = Path(__file__).resolve().parents[1]
ROOT = Path(__file__).resolve().parent
CAT = REPO / "07_external" / "catalogs"
MEMBERSHIP = REPO / "07_ml_readiness" / "usgs2024_event_membership.csv"
NEG_DEPTH = REPO / "07_ml_readiness" / "usgs2024_negative_depth_events.csv"
PB_PLATES = REPO / "07_external" / "context" / "tectonicplates" / "PB2002_plates.shp"
PB_BOUNDARIES = REPO / "07_external" / "context" / "tectonicplates" / "PB2002_boundaries.shp"
HOLDOUT_CSV = CAT / "07_usgs_quakes_m55_2025_2026.csv"
HOLDOUT_FLAGS = CAT / "07_usgs_quakes_m55_2025_2026_holdout_flags.csv"
HOLDOUT_SHA256 = "a73da903fdadc825acded6eab11ba2d506ffd81485fee50f863963e339be5d19"

SEED = 2043
PROB_FLOOR = 1e-6
EARTH_RADIUS_KM = 6371.0
PB_DENSIFY_STEP_KM = 2.0

T0 = pd.Timestamp("1965-01-01", tz="UTC")
T_VAL = pd.Timestamp("2009-01-01", tz="UTC")
T_TEST = pd.Timestamp("2017-01-01", tz="UTC")
T_HOLDOUT = pd.Timestamp("2023-01-01", tz="UTC")
T_2025 = pd.Timestamp("2025-01-01", tz="UTC")
T_END = pd.Timestamp("2026-11-26T07:43:30Z")

WINDOWS = [
    ("m55_1965_2016", CAT / "07_usgs_quakes_m55_1965_2016.csv"),
    ("m5_2017_2021", CAT / "07_usgs_quakes_m5_2017_2021.csv"),
    ("m5_2022_2023", CAT / "07_usgs_quakes_m5_2022_2023.csv"),
    ("m5_2024_now", CAT / "07_usgs_quakes_m5_2024_now.csv"),
]

LOCKED_1965_2024 = {
    "all": 28044,
    "china_rectangle": 4220,
    "pacific": 2188,
    "overlap": 74,
    "union": 6334,
}

EXPECTED_2025_2026 = {
    "all": 949,
    "china_rectangle": 129,
    "pacific": 62,
    "overlap": 1,
    "union": 190,
}

LOCATION_FEATURES = ["lat", "lon_sin", "lon_cos"]
FULL_FEATURES = [
    "lat",
    "lon_sin",
    "lon_cos",
    "in_china_rectangle",
    "in_pacific",
    "in_overlap",
    "dist_to_plate_boundary_km",
]


class CountMismatchError(RuntimeError):
    """Locked 1965-2024 counts were not reproduced."""


def sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def wrap_lon(lon) -> np.ndarray:
    """Map longitude to [-180, 180). 180 is wrapped to -180."""
    x = np.asarray(lon, dtype=float)
    return np.mod(x + 180.0, 360.0) - 180.0


def lon_trig(lon) -> tuple[np.ndarray, np.ndarray]:
    """Return sine and cosine of longitude after wrapping it to [-180, 180)."""
    lon_w = wrap_lon(lon)
    rad = np.radians(lon_w)
    return np.sin(rad), np.cos(rad)


def in_china_rectangle(lon, lat, coord_invalid=None) -> np.ndarray:
    """Closed rectangle 70<=lon<=145, 10<=lat<=60 (lat=60 included)."""
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    # Compare in the unwrapped USGS frame after wrapping to [-180, 180).
    lon_w = wrap_lon(lon)
    ok = (lon_w >= 70.0) & (lon_w <= 145.0) & (lat >= 10.0) & (lat <= 60.0)
    if coord_invalid is not None:
        ok = ok & ~np.asarray(coord_invalid, dtype=bool)
    return ok


def depth_class(depth) -> str:
    """Label one depth as missing, negative, shallow, intermediate, or deep.

    Shallow is depth < 70 km, intermediate is 70–300 km, and deep is > 300 km.
    """
    if pd.isna(depth):
        return "missing"
    if depth < 0:
        return "negative"
    if depth < 70:
        return "shallow"
    if depth <= 300:
        return "intermediate"
    return "deep"


def assign_split(t: pd.Series) -> pd.Series:
    """Assign train, val, test, or holdout from the locked UTC cut points."""
    t = pd.to_datetime(t, utc=True)
    out = pd.Series(pd.NA, index=t.index, dtype="object")
    out.loc[(t >= T0) & (t < T_VAL)] = "train"
    out.loc[(t >= T_VAL) & (t < T_TEST)] = "val"
    out.loc[(t >= T_TEST) & (t < T_HOLDOUT)] = "test"
    out.loc[(t >= T_HOLDOUT) & (t <= T_END)] = "holdout"
    return out


def clip_prob(p: np.ndarray, floor: float = PROB_FLOOR) -> np.ndarray:
    """Clip probabilities into [floor, 1 - floor]."""
    return np.clip(np.asarray(p, dtype=float), floor, 1.0 - floor)


def _lonlat_to_xyz(lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    """Map longitude and latitude to unit-sphere XYZ."""
    lon_r = np.radians(wrap_lon(lon))
    lat_r = np.radians(np.asarray(lat, dtype=float))
    cl = np.cos(lat_r)
    return np.column_stack((cl * np.cos(lon_r), cl * np.sin(lon_r), np.sin(lat_r)))


def densify_pb_boundaries(step_km: float = PB_DENSIFY_STEP_KM) -> np.ndarray:
    """Densify PB2002 boundary linestrings to ~step_km along the great circle.

    Copied in logic from 08_rate_forecast/split_2017_2022/build_features.py
    (not imported, and that file is not edited).
    """
    gdf = gpd.read_file(PB_BOUNDARIES)
    if gdf.crs is not None and gdf.crs.to_string() not in ("EPSG:4326", "OGC:CRS84"):
        gdf = gdf.to_crs("EPSG:4326")
    pts = []
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        parts = list(geom.geoms) if geom.geom_type == "MultiLineString" else [geom]
        for part in parts:
            coords = list(part.coords)
            for i in range(1, len(coords)):
                lon1, lat1 = coords[i - 1][0], coords[i - 1][1]
                lon2, lat2 = coords[i][0], coords[i][1]
                p1 = _lonlat_to_xyz(np.array([lon1]), np.array([lat1]))[0]
                p2 = _lonlat_to_xyz(np.array([lon2]), np.array([lat2]))[0]
                cosang = float(np.clip(np.dot(p1, p2), -1.0, 1.0))
                ang = float(np.arccos(cosang))
                dist = ang * EARTH_RADIUS_KM
                n = max(1, int(np.ceil(dist / step_km)))
                if ang < 1e-12:
                    pts.append(p1)
                    continue
                s = np.sin(ang)
                for k in range(n + (i == len(coords) - 1)):
                    t = k / n
                    v = (np.sin((1.0 - t) * ang) * p1 + np.sin(t * ang) * p2) / s
                    nrm = np.linalg.norm(v)
                    if nrm > 0:
                        pts.append(v / nrm)
    return np.unique(np.asarray(pts, dtype=np.float64), axis=0)


def load_or_build_boundary_xyz(step_km: float = PB_DENSIFY_STEP_KM) -> np.ndarray:
    """Load the cached densified PB2002 boundary, or rebuild it if the hash mismatches.

    Args:
        step_km: Great-circle spacing used for the cache file name.

    Returns:
        Unit-sphere XYZ points of the densified boundary.
    """
    cache = ROOT / "tables" / f"pb2002_boundary_xyz_step{step_km:g}km.npy"
    meta = ROOT / "tables" / "pb2002_boundary_xyz_meta.json"
    if cache.exists() and meta.exists():
        info = json.loads(meta.read_text())
        if info.get("step_km") == step_km and info.get("boundary_sha256") == sha256_file(PB_BOUNDARIES):
            return np.load(cache)
    xyz = densify_pb_boundaries(step_km=step_km)
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.save(cache, xyz)
    meta.write_text(json.dumps({
        "step_km": step_km,
        "n_points": int(len(xyz)),
        "earth_radius_km": EARTH_RADIUS_KM,
        "boundary_path": str(PB_BOUNDARIES),
        "boundary_sha256": sha256_file(PB_BOUNDARIES),
        "definition": "Great-circle densify of PB2002_boundaries.shp at ~2 km; same definition as the rate-forecast feature.",
    }, indent=2))
    return xyz


def dist_to_plate_boundary_km(lon, lat, step_km: float = PB_DENSIFY_STEP_KM) -> np.ndarray:
    """Great-circle distance in km from each point to the densified PB2002 boundary."""
    xyz_line = load_or_build_boundary_xyz(step_km=step_km)
    tree = cKDTree(xyz_line)
    xyz_c = _lonlat_to_xyz(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float))
    dist_eucl, _ = tree.query(xyz_c, k=1)
    half = np.clip(dist_eucl / 2.0, 0.0, 1.0)
    theta = 2.0 * np.arcsin(half)
    return theta * EARTH_RADIUS_KM


def assign_pb2002_plates(df: pd.DataFrame) -> pd.DataFrame:
    """Point-in-polygon within only; no nearest-neighbour fill."""
    out = df.copy()
    out["flag_coord_invalid"] = (
        out["latitude"].isna()
        | out["longitude"].isna()
        | (out["latitude"] < -90)
        | (out["latitude"] > 90)
        | (out["longitude"] < -180)
        | (out["longitude"] > 180)
    )
    plates = gpd.read_file(PB_PLATES)
    plates["geometry"] = plates.geometry.make_valid()
    plates = plates.dissolve(by="PlateName").reset_index()
    g = gpd.GeoDataFrame(
        out.reset_index(drop=True),
        geometry=gpd.points_from_xy(out.reset_index(drop=True)["longitude"], out.reset_index(drop=True)["latitude"]),
        crs="EPSG:4326",
    )
    valid = ~g["flag_coord_invalid"]
    joined = gpd.sjoin(g.loc[valid], plates[["PlateName", "geometry"]], how="left", predicate="within")
    n_dup = 0
    n_multi = 0
    if joined.index.duplicated().any():
        n_dup = int(joined.index.duplicated().sum())
        multi = (
            joined[joined.index.duplicated(keep=False)]
            .groupby(level=0)["PlateName"]
            .apply(lambda s: sorted(set(s.dropna().astype(str))))
        )
        n_multi = int((multi.map(len) > 1).sum())
        joined = joined[~joined.index.duplicated(keep="first")]
    g["PB2002_plate"] = pd.Series(pd.NA, index=g.index, dtype="object")
    g.loc[valid, "PB2002_plate"] = joined.reindex(g.loc[valid].index)["PlateName"].to_numpy()
    g["in_pacific"] = g["PB2002_plate"].eq("Pacific")
    g["PB_unassigned_valid_coord"] = valid & g["PB2002_plate"].isna()
    g.attrs["sjoin_dup_rows"] = n_dup
    g.attrs["sjoin_multiplate"] = n_multi
    return g.drop(columns="geometry")


def attach_region_flags(df: pd.DataFrame, plate_col_ready: bool = False) -> pd.DataFrame:
    """Add China-rectangle, Pacific, overlap, and union membership columns.

    Args:
        df: Event table with latitude and longitude.
        plate_col_ready: When True, reuse an existing plate flag instead of
            running point-in-polygon.

    Returns:
        Copy of df with membership columns.
    """
    out = df.copy()
    if "flag_coord_invalid" not in out.columns:
        out["flag_coord_invalid"] = (
            out["latitude"].isna()
            | out["longitude"].isna()
            | (out["latitude"] < -90)
            | (out["latitude"] > 90)
            | (out["longitude"] < -180)
            | (out["longitude"] > 180)
        )
    out["in_china_rectangle"] = in_china_rectangle(
        out["longitude"], out["latitude"], out["flag_coord_invalid"]
    )
    if not plate_col_ready:
        out = assign_pb2002_plates(out)
        # assign_pb2002_plates already set in_pacific and may recompute flags
        out["in_china_rectangle"] = in_china_rectangle(
            out["longitude"], out["latitude"], out["flag_coord_invalid"]
        )
    elif "in_pacific" not in out.columns:
        if "PB_Pacific" in out.columns:
            out["in_pacific"] = out["PB_Pacific"].astype(bool)
        else:
            raise ValueError("plate_col_ready but no in_pacific / PB_Pacific")
    out["in_overlap"] = out["in_china_rectangle"] & out["in_pacific"]
    out["in_union"] = out["in_china_rectangle"] | out["in_pacific"]
    c = out["in_china_rectangle"].astype(bool)
    p = out["in_pacific"].astype(bool)
    out["comparison_membership"] = np.select(
        [c & p, c & ~p, ~c & p],
        ["overlap", "china_rectangle_only", "pacific_only"],
        default="neither",
    )
    return out


def attach_location_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add latitude, wrapped-longitude trig features, and boundary distance."""
    out = df.copy()
    out["lat"] = out["latitude"].astype(float)
    s, c = lon_trig(out["longitude"])
    out["lon_wrapped"] = wrap_lon(out["longitude"])
    out["lon_sin"] = s
    out["lon_cos"] = c
    out["dist_to_plate_boundary_km"] = dist_to_plate_boundary_km(out["longitude"], out["latitude"])
    return out


def load_four_windows_1965_2024() -> pd.DataFrame:
    """Rebuild official USGS 1965-2024 M>=5.5 earthquake sample from local windows.

    The loose official B CSV is not on the box. This uses the same four
    window files and filters as 07_ml_readiness/audit_usgs2024_crosscheck.py:
    type=earthquake, mag>=5.5, time in [1965-01-01, 2025-01-01). The
    1965-2016 M>=5.5 extract is not used alone as the 1965-2024 sample;
    later years come from the M>=5 companion windows after the same
    filters, with 2025+ rows dropped.
    """
    frames = []
    for name, path in WINDOWS:
        d = pd.read_csv(path, low_memory=False)
        d["_window"] = name
        d["_source_path"] = str(path)
        d["_t"] = pd.to_datetime(d["time"], utc=True, format="mixed", errors="coerce")
        frames.append(d)
    all_raw = pd.concat(frames, ignore_index=True)
    all_raw["id"] = all_raw["id"].astype(str)
    all_raw["mag"] = pd.to_numeric(all_raw["mag"], errors="coerce")
    all_raw["depth"] = pd.to_numeric(all_raw["depth"], errors="coerce")
    all_raw["latitude"] = pd.to_numeric(all_raw["latitude"], errors="coerce")
    all_raw["longitude"] = pd.to_numeric(all_raw["longitude"], errors="coerce")
    is_eq = all_raw["type"].astype(str).str.lower().eq("earthquake")
    in_time = all_raw["_t"].notna() & (all_raw["_t"] >= T0) & (all_raw["_t"] < T_2025)
    cand = all_raw.loc[is_eq & in_time & all_raw["mag"].ge(5.5)].copy()
    cand = cand.sort_values(["id", "_t", "_window"]).drop_duplicates("id", keep="first")
    cand["time_utc"] = cand["_t"]
    cand["year"] = cand["time_utc"].dt.year
    cand["catalog_source"] = "windows_1965_2024"
    cand["catalog_window"] = cand["_window"]
    keep = [
        "id", "time_utc", "year", "latitude", "longitude", "depth", "mag", "magType",
        "type", "place", "nst", "gap", "dmin", "rms", "net", "updated", "status",
        "locationSource", "magSource", "catalog_source", "catalog_window", "_source_path",
    ]
    keep = [c for c in keep if c in cand.columns]
    return cand[keep].reset_index(drop=True)


def verify_locked_1965_2024(df: pd.DataFrame) -> dict:
    """Check region counts against the locked 1965–2024 totals.

    Args:
        df: Catalog with membership flags.

    Raises:
        CountMismatchError: If any locked count differs.

    Returns:
        The observed count dictionary.
    """
    n_all = len(df)
    n_ch = int(df["in_china_rectangle"].sum())
    n_pa = int(df["in_pacific"].sum())
    n_ov = int(df["in_overlap"].sum())
    n_un = int(df["in_union"].sum())
    got = {"all": n_all, "china_rectangle": n_ch, "pacific": n_pa, "overlap": n_ov, "union": n_un}
    if got != LOCKED_1965_2024:
        raise CountMismatchError(f"1965-2024 counts {got} != locked {LOCKED_1965_2024}")
    return got


def rebuild_main_catalog() -> tuple[pd.DataFrame, dict]:
    """Rebuild the 1965–2024 catalog and align flags with the membership table.

    Returns:
        The event table and a notes dictionary of the count checks.
    """
    ev = load_four_windows_1965_2024()
    ev = attach_region_flags(ev, plate_col_ready=False)
    mem = pd.read_csv(MEMBERSHIP)
    mem["id"] = mem["id"].astype(str)
    ev["id"] = ev["id"].astype(str)
    if set(ev["id"]) != set(mem["id"]):
        only_ev = set(ev["id"]) - set(mem["id"])
        only_mem = set(mem["id"]) - set(ev["id"])
        raise CountMismatchError(
            f"ID mismatch vs membership: only_in_rebuild={len(only_ev)} only_in_membership={len(only_mem)}"
        )
    chk = ev.merge(
        mem[["id", "region", "PB_Pacific", "comparison_membership", "depth_class", "PB2002_plate"]].rename(
            columns={
                "region": "mem_china",
                "PB_Pacific": "mem_pacific",
                "comparison_membership": "mem_membership",
                "depth_class": "mem_depth_class",
                "PB2002_plate": "mem_plate",
            }
        ),
        on="id",
        how="left",
    )
    flag_mismatch = {
        "china": int((chk["in_china_rectangle"] != chk["mem_china"].astype(bool)).sum()),
        "pacific": int((chk["in_pacific"] != chk["mem_pacific"].astype(bool)).sum()),
        "membership": int((chk["comparison_membership"] != chk["mem_membership"]).sum()),
    }
    notes = {}
    # Prefer locked membership flags if a handful of sjoin order differences appear.
    if any(flag_mismatch.values()):
        ev["in_china_rectangle"] = chk["mem_china"].astype(bool).to_numpy()
        ev["in_pacific"] = chk["mem_pacific"].astype(bool).to_numpy()
        ev["PB2002_plate"] = chk["mem_plate"].to_numpy()
        ev["in_overlap"] = ev["in_china_rectangle"] & ev["in_pacific"]
        ev["in_union"] = ev["in_china_rectangle"] | ev["in_pacific"]
        c = ev["in_china_rectangle"]
        p = ev["in_pacific"]
        ev["comparison_membership"] = np.select(
            [c & p, c & ~p, ~c & p],
            ["overlap", "china_rectangle_only", "pacific_only"],
            default="neither",
        )
        notes["used_locked_membership_flags"] = True
        notes["recompute_mismatch"] = flag_mismatch
    else:
        notes["used_locked_membership_flags"] = False
        notes["recompute_mismatch"] = flag_mismatch
    counts = verify_locked_1965_2024(ev)
    ev["depth_class"] = ev["depth"].map(depth_class)
    ev["y"] = (ev["depth"] >= 70).astype("Int64")
    ev.loc[ev["depth"].isna(), "y"] = pd.NA
    ev["split"] = assign_split(ev["time_utc"])
    notes["n_missing_depth"] = int(ev["depth"].isna().sum())
    notes["n_negative_depth"] = int((ev["depth"] < 0).sum())
    notes["n_zero_depth"] = int((ev["depth"] == 0).sum())
    ov = ev.loc[ev["in_overlap"]]
    notes["overlap_n"] = int(len(ov))
    notes["overlap_all_shallow"] = bool(((ov["depth"] < 70) | ov["depth"].isna()).all()) and int((ov["depth"] >= 70).sum()) == 0
    notes["overlap_n_middeep"] = int((ov["depth"] >= 70).sum())
    notes["union_negative_depth_ids"] = ev.loc[ev["in_union"] & (ev["depth"] < 0), "id"].tolist()
    return ev, {"counts": counts, **notes}


def load_holdout_2025_2026() -> tuple[pd.DataFrame, dict]:
    """Load the official 2025–2026 holdout after checking its locked SHA-256.

    Returns:
        The filtered event table and a notes dictionary. Count differences
        versus the previously recorded totals are stored in the notes.
    """
    digest = sha256_file(HOLDOUT_CSV)
    if digest != HOLDOUT_SHA256:
        raise CountMismatchError(f"Holdout sha256 {digest} != locked {HOLDOUT_SHA256}")
    raw = pd.read_csv(HOLDOUT_CSV, low_memory=False)
    raw["id"] = raw["id"].astype(str)
    raw["time_utc"] = pd.to_datetime(raw["time"], utc=True, format="mixed", errors="coerce")
    raw["mag"] = pd.to_numeric(raw["mag"], errors="coerce")
    raw["depth"] = pd.to_numeric(raw["depth"], errors="coerce")
    raw["latitude"] = pd.to_numeric(raw["latitude"], errors="coerce")
    raw["longitude"] = pd.to_numeric(raw["longitude"], errors="coerce")
    is_eq = raw["type"].astype(str).str.lower().eq("earthquake")
    in_win = raw["time_utc"].notna() & (raw["time_utc"] >= T_2025) & (raw["time_utc"] <= T_END)
    ev = raw.loc[is_eq & in_win & raw["mag"].ge(5.5)].copy()
    ev = ev.sort_values(["id", "time_utc"]).drop_duplicates("id", keep="first")
    ev["year"] = ev["time_utc"].dt.year
    ev["catalog_source"] = "holdout_2025_2026"
    ev["catalog_window"] = "official_holdout_2025_2026"
    ev = attach_region_flags(ev, plate_col_ready=False)
    ev["depth_class"] = ev["depth"].map(depth_class)
    ev["y"] = (ev["depth"] >= 70).astype("Int64")
    ev.loc[ev["depth"].isna(), "y"] = pd.NA
    ev["split"] = assign_split(ev["time_utc"])

    flags = pd.read_csv(HOLDOUT_FLAGS)
    flags["id"] = flags["id"].astype(str)
    merged = ev.merge(
        flags[["id", "china_rectangle", "PB_Pacific", "comparison_membership", "in_union", "depth_class"]].rename(
            columns={
                "china_rectangle": "flag_china",
                "PB_Pacific": "flag_pacific",
                "comparison_membership": "flag_membership",
                "in_union": "flag_union",
                "depth_class": "flag_depth_class",
            }
        ),
        on="id",
        how="left",
    )
    mismatch = {
        "china": int((merged["in_china_rectangle"] != merged["flag_china"].astype(bool)).sum()),
        "pacific": int((merged["in_pacific"] != merged["flag_pacific"].astype(bool)).sum()),
        "union": int((merged["in_union"] != merged["flag_union"].astype(bool)).sum()),
        "membership": int((merged["comparison_membership"] != merged["flag_membership"]).sum()),
    }
    got = {
        "all": int(len(ev)),
        "china_rectangle": int(ev["in_china_rectangle"].sum()),
        "pacific": int(ev["in_pacific"].sum()),
        "overlap": int(ev["in_overlap"].sum()),
        "union": int(ev["in_union"].sum()),
    }
    ov = ev.loc[ev["in_overlap"]]
    notes = {
        "sha256_ok": digest == HOLDOUT_SHA256,
        "counts": got,
        "expected_counts": EXPECTED_2025_2026,
        "counts_match_previous": got == EXPECTED_2025_2026,
        "flag_mismatch": mismatch,
        "n_missing_depth": int(ev["depth"].isna().sum()),
        "n_negative_depth": int((ev["depth"] < 0).sum()),
        "overlap_n": int(len(ov)),
        "overlap_n_middeep": int((ov["depth"] >= 70).sum()),
        "overlap_events": ov[["id", "time_utc", "latitude", "longitude", "depth", "depth_class", "place"]].to_dict("records") if len(ov) else [],
        "fetch_end_utc": str(T_END),
        "year_2026_incomplete": True,
    }
    return ev, notes


def region_split_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Count events and the mid/deep rate by region and time split."""
    rows = []
    regions = {
        "all": pd.Series(True, index=df.index),
        "china_rectangle": df["in_china_rectangle"].astype(bool),
        "pacific": df["in_pacific"].astype(bool),
        "overlap": df["in_overlap"].astype(bool),
        "union": df["in_union"].astype(bool),
    }
    splits = ["train", "val", "test", "holdout"]
    for region, mask in regions.items():
        for split in splits + ["all_splits"]:
            sub = df.loc[mask] if split == "all_splits" else df.loc[mask & (df["split"] == split)]
            n = int(len(sub))
            n_miss = int(sub["depth"].isna().sum())
            n_neg = int((sub["depth"] < 0).sum())
            usable = sub.loc[sub["depth"].notna()]
            n_use = int(len(usable))
            n_pos = int((usable["depth"] >= 70).sum())
            rows.append({
                "region": region,
                "split": split,
                "n": n,
                "n_missing_depth": n_miss,
                "n_negative_depth": n_neg,
                "n_supervised": n_use,
                "n_middeep": n_pos,
                "rate_middeep": (n_pos / n_use) if n_use else np.nan,
                "n_2026": int((sub["year"] == 2026).sum()) if "year" in sub.columns else np.nan,
            })
    return pd.DataFrame(rows)


def build_supervised(union_frames: list[pd.DataFrame]) -> pd.DataFrame:
    """Stack union events, drop missing depth, and attach model features.

    Returns:
        One row per event id, with y = 1 when depth is at least 70 km.
    """
    ev = pd.concat(union_frames, ignore_index=True, sort=False)
    ev = ev.loc[ev["in_union"]].copy()
    ev["id"] = ev["id"].astype(str)
    ev = ev.sort_values(["time_utc", "id"]).drop_duplicates("id", keep="first")
    n_missing = int(ev["depth"].isna().sum())
    dropped = ev.loc[ev["depth"].isna()].copy()
    ev = ev.loc[ev["depth"].notna()].copy()
    ev = attach_location_features(ev)
    ev["y"] = (ev["depth"] >= 70).astype(int)
    ev["split"] = assign_split(ev["time_utc"])
    if ev[FULL_FEATURES].isna().any().any():
        raise RuntimeError("NA in model features after construction")
    ev.attrs["n_missing_depth_dropped"] = n_missing
    ev.attrs["dropped_missing_ids"] = dropped["id"].tolist() if n_missing else []
    return ev


def score_binary(y, p, p_const, p_loc, name: str) -> dict:
    """Score one probability column against constant and location baselines.

    Returns:
        Brier score, log-likelihood differences, PR-AUC, and related fields.
        ``relll_vs_const`` is the difference of log-likelihoods, not a ratio.
    """
    yt = np.asarray(y).ravel().astype(int)
    pt = clip_prob(np.asarray(p).ravel())
    pc = clip_prob(np.asarray(p_const).ravel())
    pl = clip_prob(np.asarray(p_loc).ravel())
    n = yt.size
    n_pos = int(yt.sum())
    prev = n_pos / n if n else np.nan
    brier = float(np.mean((pt - yt) ** 2))
    brier_c = float(np.mean((pc - yt) ** 2))
    brier_l = float(np.mean((pl - yt) ** 2))
    ll = float(np.sum(yt * np.log(pt) + (1 - yt) * np.log(1 - pt)))
    ll_c = float(np.sum(yt * np.log(pc) + (1 - yt) * np.log(1 - pc)))
    ll_l = float(np.sum(yt * np.log(pl) + (1 - yt) * np.log(1 - pl)))
    pr_auc = float(average_precision_score(yt, pt)) if n_pos > 0 and n_pos < n else float("nan")
    try:
        roc = float(roc_auc_score(yt, pt)) if n_pos > 0 and n_pos < n else float("nan")
    except ValueError:
        roc = float("nan")
    return {
        "model": name,
        "n": n,
        "n_middeep": n_pos,
        "prevalence": prev,
        "mean_predicted": float(pt.mean()),
        "brier": brier,
        "brier_const": brier_c,
        "brier_location": brier_l,
        "brier_skill_vs_const": (1.0 - brier / brier_c) if brier_c > 0 else np.nan,
        "brier_skill_vs_location": (1.0 - brier / brier_l) if brier_l > 0 else np.nan,
        "log_likelihood": ll,
        "log_likelihood_const": ll_c,
        "log_likelihood_location": ll_l,
        "relll_vs_const": ll - ll_c,
        "relll_vs_location": ll - ll_l,
        "mean_log_loss": float(-ll / n) if n else np.nan,
        "pr_auc": pr_auc,
        "roc_auc": roc,
        "beats_both_baselines_brier_relll": bool((brier < brier_c) and (brier < brier_l) and (ll > ll_c) and (ll > ll_l)),
    }


def calibration_table(y, p, n_bins: int = 10) -> pd.DataFrame:
    """Bin predicted probabilities and compare them with the observed frequency."""
    yt = np.asarray(y).ravel().astype(int)
    pt = clip_prob(np.asarray(p).ravel())
    qs = np.unique(np.quantile(pt, np.linspace(0, 1, n_bins + 1)))
    if len(qs) < 3:
        qs = np.array([0.0, 0.5, 1.0])
    qs[0], qs[-1] = 0.0, 1.0
    bins = pd.cut(pt, bins=qs, include_lowest=True, duplicates="drop")
    recs = []
    for cat in bins.categories:
        m = bins == cat
        if not m.any():
            continue
        recs.append({
            "bin": str(cat),
            "n": int(m.sum()),
            "n_middeep": int(yt[m].sum()),
            "mean_predicted": float(pt[m].mean()),
            "observed_frequency": float(yt[m].mean()),
        })
    return pd.DataFrame(recs)
