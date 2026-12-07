"""Event-level characterization for BNBU DS 2043 (2026 Fall).

This is not an occurrence-forecast module. It compares already-observed
M>=5.5 earthquakes in the China rectangle and the PB2002 Pacific plate.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
TABLES = ROOT / "tables"
FIGURES = ROOT / "figures"

SUPERVISED_PATH = REPO / "09_depth_source" / "tables" / "supervised_union.csv"
CATALOG_MAIN_PATH = REPO / "09_depth_source" / "tables" / "catalog_1965_2024.csv"
CATALOG_HOLDOUT_PATH = REPO / "09_depth_source" / "tables" / "catalog_2025_2026.csv"
BOUNDARY_META_PATH = REPO / "09_depth_source" / "tables" / "pb2002_boundary_xyz_meta.json"
PB2002_BOUNDARIES = REPO / "07_external" / "context" / "tectonicplates" / "PB2002_boundaries.shp"

SEED = 2043
N_BOOT = 10000
MC_PRIMARY = 5.5
DM = 0.1  # conventional magnitude bin width for the Utsu/Tinti-Mulargia correction
DEPTH_MIDDEEP_KM = 70.0
CHINA_RECT = dict(lon_min=70.0, lon_max=145.0, lat_min=10.0, lat_max=60.0)
HOLDOUT_END = "2026-11-26T07:43:30Z"

LOCKED = {
    "1965_2024": {
        "all": 28044,
        "china_rectangle": 4220,
        "pacific": 2188,
        "overlap": 74,
        "union": 6334,
    },
    "2025_2026": {
        "all": 949,
        "china_rectangle": 129,
        "pacific": 62,
        "overlap": 1,
        "union": 190,
        "year_2025": 514,
        "year_2026": 435,
    },
}

REGION_SPECS = [
    ("china_rectangle", "中国矩形区", "in_china_rectangle"),
    ("pacific", "太平洋板块", "in_pacific"),
    ("overlap", "交集", "in_overlap"),
    ("union", "并集", "in_union"),
    ("china_only", "仅中国矩形区", "china_only"),
    ("pacific_only", "仅太平洋板块", "pacific_only"),
]

# Quoted, not recomputed, from the finished mid/deep supplement (union official test).
MIDDEEP_ML_QUOTE = {
    "source": "09_depth_source/tables/metrics.json",
    "task": "occurrence-conditional P(depth>=70 km | event already occurred); not occurrence prediction",
    "panel": "union official test (2017-2022)",
    "constant_brier": 0.130427,
    "location_logistic_brier": 0.127647,
    "random_forest": {"brier": 0.081705, "rel_ll": 74.9, "pr_auc": 0.700},
    "xgboost": {"brier": 0.067129, "rel_ll": 101.2, "pr_auc": 0.784},
}


def region_mask(df: pd.DataFrame, key: str) -> pd.Series:
    """Boolean mask for a named region, including china_only and pacific_only."""
    aliases = {
        "china_rectangle": "in_china_rectangle",
        "pacific": "in_pacific",
        "overlap": "in_overlap",
        "union": "in_union",
        "in_china_rectangle": "in_china_rectangle",
        "in_pacific": "in_pacific",
        "in_overlap": "in_overlap",
        "in_union": "in_union",
    }
    if key == "china_only":
        return df["in_china_rectangle"] & ~df["in_pacific"]
    if key == "pacific_only":
        return df["in_pacific"] & ~df["in_china_rectangle"]
    col = aliases.get(key, key)
    return df[col].astype(bool)


def load_union_events() -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Load the locked union events and reuse existing boundary distances."""
    su = pd.read_csv(SUPERVISED_PATH)
    main_cat = pd.read_csv(CATALOG_MAIN_PATH)
    hold_cat = pd.read_csv(CATALOG_HOLDOUT_PATH)

    verification = verify_counts(main_cat, hold_cat, su)
    if not verification["ok"]:
        raise RuntimeError(f"Locked catalog counts failed: {verification}")

    main = su[su["catalog_source"] == "windows_1965_2024"].copy()
    hold = su[su["catalog_source"] == "holdout_2025_2026"].copy()
    if len(main) != LOCKED["1965_2024"]["union"] or len(hold) != LOCKED["2025_2026"]["union"]:
        raise RuntimeError(f"supervised_union split sizes unexpected: {len(main)} {len(hold)}")

    for df in (main, hold):
        df["is_middeep"] = df["depth"] >= DEPTH_MIDDEEP_KM
        df["depth_recorded"] = df["depth"]

    return main, hold, verification


def _count_block(df: pd.DataFrame) -> dict:
    """Count all, China-rectangle, Pacific, overlap, and union rows."""
    return {
        "all": int(len(df)),
        "china_rectangle": int(df["in_china_rectangle"].sum()),
        "pacific": int(df["in_pacific"].sum()),
        "overlap": int(df["in_overlap"].sum()),
        "union": int(df["in_union"].sum()),
    }


def verify_counts(main_cat: pd.DataFrame, hold_cat: pd.DataFrame, su: pd.DataFrame) -> dict:
    """Compare catalog and supervised-table counts with the locked totals.

    Returns:
        A report whose ``ok`` field is True only when every check passes.
    """
    main_counts = _count_block(main_cat)
    hold_counts = _count_block(hold_cat)
    hold_years = {int(k): int(v) for k, v in hold_cat["year"].value_counts().to_dict().items()}
    overlap_hold = hold_cat.loc[hold_cat["in_overlap"], ["id", "depth", "place", "latitude", "longitude", "mag"]].to_dict("records")
    main_union_ids = set(main_cat.loc[main_cat["in_union"], "id"])
    hold_union_ids = set(hold_cat.loc[hold_cat["in_union"], "id"])
    su_main = su[su["catalog_source"] == "windows_1965_2024"]
    su_hold = su[su["catalog_source"] == "holdout_2025_2026"]

    checks = {
        "main_counts_match": main_counts == LOCKED["1965_2024"],
        "hold_counts_match": {k: hold_counts[k] for k in LOCKED["2025_2026"] if k in hold_counts}
        == {k: LOCKED["2025_2026"][k] for k in hold_counts},
        "hold_year_2025": hold_years.get(2025) == LOCKED["2025_2026"]["year_2025"],
        "hold_year_2026": hold_years.get(2026) == LOCKED["2025_2026"]["year_2026"],
        "types_all_earthquake": bool((main_cat["type"] == "earthquake").all() and (hold_cat["type"] == "earthquake").all()),
        "mag_at_least_5_5": bool((main_cat["mag"] >= 5.5).all() and (hold_cat["mag"] >= 5.5).all()),
        "no_missing_depth_catalogs": int(main_cat["depth"].isna().sum() + hold_cat["depth"].isna().sum()) == 0,
        "no_missing_depth_supervised": int(su["depth"].isna().sum()) == 0,
        "no_missing_distance": int(su["dist_to_plate_boundary_km"].isna().sum()) == 0,
        "supervised_covers_union": main_union_ids == set(su_main["id"]) and hold_union_ids == set(su_hold["id"]),
        "overlap_main_all_shallow": bool((main_cat.loc[main_cat["in_overlap"], "depth"] < DEPTH_MIDDEEP_KM).all()),
        "overlap_hold_all_shallow": bool(
            len(overlap_hold) == 1
            and overlap_hold[0]["id"] == "us7000twg9"
            and overlap_hold[0]["depth"] < DEPTH_MIDDEEP_KM
        ),
    }
    main_neg = main_cat.loc[main_cat["depth"] < 0, "id"].tolist()
    union_neg = su.loc[su["depth"] < 0, ["id", "depth", "year", "in_china_rectangle", "in_pacific", "mag"]].to_dict("records")
    out = {
        "ok": all(checks.values()),
        "checks": checks,
        "main_counts": main_counts,
        "hold_counts": hold_counts,
        "hold_years": hold_years,
        "n_negative_depth_main_catalog_all": int((main_cat["depth"] < 0).sum()),
        "n_negative_depth_hold_catalog_all": int((hold_cat["depth"] < 0).sum()),
        "negative_depth_ids_main_catalog_all": main_neg,
        "union_negative_depth_events": union_neg,
        "overlap_hold_events": overlap_hold,
        "distance_source": str(SUPERVISED_PATH),
        "distance_definition": (
            "Reused dist_to_plate_boundary_km from the mid/deep supervised table; "
            "great-circle distance to PB2002 boundaries densified at ~2 km "
            f"(meta: {BOUNDARY_META_PATH})."
        ),
        "holdout_endtime": HOLDOUT_END,
        "year_2026_incomplete": True,
    }
    return out


def quantile_summary(s: pd.Series) -> dict:
    """Sample size and common quantiles for one numeric series."""
    s = pd.to_numeric(s, errors="coerce")
    return {
        "n": int(s.notna().sum()),
        "n_missing": int(s.isna().sum()),
        "mean": float(s.mean()),
        "std": float(s.std(ddof=1)) if s.notna().sum() > 1 else np.nan,
        "min": float(s.min()),
        "q25": float(s.quantile(0.25)),
        "median": float(s.median()),
        "q75": float(s.quantile(0.75)),
        "q90": float(s.quantile(0.90)),
        "max": float(s.max()),
        "iqr": float(s.quantile(0.75) - s.quantile(0.25)),
    }


def describe_region(df: pd.DataFrame, region_key: str, region_label: str, period: str) -> dict:
    """Magnitude, depth, distance, and mid/deep-rate summary for one region."""
    mask = region_mask(df, region_key)
    sub = df.loc[mask]
    mid = sub["depth"] >= DEPTH_MIDDEEP_KM
    neg = sub["depth"] < 0
    row = {
        "period": period,
        "region": region_key,
        "region_label": region_label,
        "n": int(len(sub)),
        "n_missing_depth": int(sub["depth"].isna().sum()),
        "n_negative_depth": int(neg.sum()),
        "n_middeep": int(mid.sum()),
        "n_shallow_or_negative": int((~mid).sum()),
        "middeep_rate": float(mid.mean()) if len(sub) else np.nan,
        "n_2026": int((sub["year"] == 2026).sum()) if "year" in sub else 0,
    }
    for col, prefix in [
        ("mag", "mag"),
        ("depth", "depth"),
        ("dist_to_plate_boundary_km", "dist_km"),
    ]:
        qs = quantile_summary(sub[col])
        for k, v in qs.items():
            row[f"{prefix}_{k}"] = v
    if len(sub):
        row["max_mag_id"] = str(sub.loc[sub["mag"].idxmax(), "id"])
        row["max_depth_id"] = str(sub.loc[sub["depth"].idxmax(), "id"])
        row["plates"] = {str(k): int(v) for k, v in sub["PB2002_plate"].value_counts().to_dict().items()}
    else:
        row["max_mag_id"] = None
        row["max_depth_id"] = None
        row["plates"] = {}
    return row


def aki_utsu_b(mags: np.ndarray, Mc: float = MC_PRIMARY, dM: float = DM) -> dict:
    """Aki-Utsu MLE with Tinti-Mulargia / Utsu binning correction.

    Events with M >= Mc are used. With bin width dM,
        b = log10(e) / (mean(M) - (Mc - dM/2))
    Analytical SE follows Shi & Bolt (1982):
        se = 2.30 * b^2 * sqrt(sum((Mi - mean)^2) / (n(n-1)))
    The uncorrected continuous Aki estimator is also returned as a sensitivity check.
    """
    m = np.asarray(mags, dtype=float)
    m = m[np.isfinite(m) & (m >= Mc)]
    n = int(m.size)
    out = {
        "Mc": Mc,
        "dM": dM,
        "n": n,
        "mean_mag": float(m.mean()) if n else np.nan,
        "b_mle": np.nan,
        "b_mle_uncorrected": np.nan,
        "se_shi_bolt": np.nan,
        "se_aki_simple": np.nan,
        "a_mle": np.nan,
    }
    if n < 2:
        return out
    log10e = np.log10(np.e)
    mean_m = float(m.mean())
    denom = mean_m - (Mc - dM / 2.0)
    denom_raw = mean_m - Mc
    if denom <= 0 or denom_raw <= 0:
        return out
    b = log10e / denom
    b_raw = log10e / denom_raw
    sse = float(np.sum((m - mean_m) ** 2))
    se_shi = 2.30 * (b ** 2) * np.sqrt(sse / (n * (n - 1)))
    se_simple = b / np.sqrt(n)
    # Normalize the cumulative GR line so N(>=Mc) = n:
    # log10 N(>=M) = a - b M, with a = log10(n) + b * Mc
    a = np.log10(n) + b * Mc
    out.update(
        {
            "mean_mag": mean_m,
            "b_mle": float(b),
            "b_mle_uncorrected": float(b_raw),
            "se_shi_bolt": float(se_shi),
            "se_aki_simple": float(se_simple),
            "a_mle": float(a),
        }
    )
    return out


def gr_least_squares(mags: np.ndarray, Mc: float = MC_PRIMARY, dM: float = DM, min_cum: int = 10) -> dict:
    """Unweighted LS of log10 N(>=M) = a - b M on cumulative counts with N>=min_cum."""
    m = np.asarray(mags, dtype=float)
    m = m[np.isfinite(m) & (m >= Mc)]
    if m.size < 2:
        return {"b_ls": np.nan, "a_ls": np.nan, "n_points": 0, "min_cum": min_cum, "r2": np.nan}
    m_max = float(m.max())
    bins = np.arange(Mc, m_max + dM * 0.5, dM)
    n_cum = np.array([(m >= edge).sum() for edge in bins], dtype=float)
    keep = n_cum >= min_cum
    if keep.sum() < 3:
        return {"b_ls": np.nan, "a_ls": np.nan, "n_points": int(keep.sum()), "min_cum": min_cum, "r2": np.nan}
    x = bins[keep]
    y = np.log10(n_cum[keep])
    slope, intercept = np.polyfit(x, y, 1)
    yhat = intercept + slope * x
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else np.nan
    return {
        "b_ls": float(-slope),
        "a_ls": float(intercept),
        "n_points": int(keep.sum()),
        "min_cum": min_cum,
        "r2": float(r2),
    }


def cumulative_gr(mags: np.ndarray, Mc: float = MC_PRIMARY, dM: float = DM) -> tuple[np.ndarray, np.ndarray]:
    """Magnitude edges and cumulative counts N(M >= edge) at or above Mc."""
    m = np.asarray(mags, dtype=float)
    m = m[np.isfinite(m) & (m >= Mc)]
    if m.size == 0:
        return np.array([]), np.array([])
    bins = np.arange(Mc, float(m.max()) + dM * 0.5, dM)
    n_cum = np.array([(m >= edge).sum() for edge in bins], dtype=int)
    return bins, n_cum


def percentile_ci(samples: np.ndarray, alpha: float = 0.05) -> tuple[float, float]:
    """Two-sided percentile interval. The default is the central 95 percent."""
    samples = np.asarray(samples, dtype=float)
    samples = samples[np.isfinite(samples)]
    if samples.size == 0:
        return np.nan, np.nan
    lo, hi = np.percentile(samples, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return float(lo), float(hi)


def bootstrap_region_stats(df: pd.DataFrame, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """Bootstrap median mag/depth/dist, mid/deep rate, and MLE b (Mc=5.5)."""
    n = len(df)
    if n == 0:
        return {}
    rng = np.random.default_rng(seed)
    mag = df["mag"].to_numpy(float)
    depth = df["depth"].to_numpy(float)
    dist = df["dist_to_plate_boundary_km"].to_numpy(float)
    mid = (depth >= DEPTH_MIDDEEP_KM).astype(float)

    idx = rng.integers(0, n, size=(n_boot, n))
    boot_mag_med = np.median(mag[idx], axis=1)
    boot_depth_med = np.median(depth[idx], axis=1)
    boot_dist_med = np.median(dist[idx], axis=1)
    boot_rate = mid[idx].mean(axis=1)

    log10e = np.log10(np.e)
    mean_m = mag[idx].mean(axis=1)
    denom = mean_m - (MC_PRIMARY - DM / 2.0)
    boot_b = np.full(n_boot, np.nan)
    ok = denom > 0
    boot_b[ok] = log10e / denom[ok]

    def pack(point, samples):
        """Point estimate plus a percentile interval for one bootstrap sample."""
        lo, hi = percentile_ci(samples)
        return {"point": float(point), "ci95_lo": lo, "ci95_hi": hi}

    mle = aki_utsu_b(mag)
    return {
        "n": n,
        "n_boot": n_boot,
        "seed": seed,
        "mag_median": pack(np.median(mag), boot_mag_med),
        "depth_median": pack(np.median(depth), boot_depth_med),
        "dist_median": pack(np.median(dist), boot_dist_med),
        "middeep_rate": pack(float(mid.mean()), boot_rate),
        "b_mle": pack(mle["b_mle"], boot_b),
        "b_mle_analytic": mle,
    }


def bootstrap_difference(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    n_boot: int = N_BOOT,
    seed: int = SEED,
) -> dict:
    """Independent-sample bootstrap of Pacific minus China differences is not used;
    this returns China minus Pacific for medians, rate and b, resampling each region separately.
    """
    rng = np.random.default_rng(seed)
    n_a, n_b = len(df_a), len(df_b)
    if min(n_a, n_b) == 0:
        return {}

    def arrays(df):
        """Magnitude, depth, boundary distance, and mid/deep indicator arrays."""
        return (
            df["mag"].to_numpy(float),
            df["depth"].to_numpy(float),
            df["dist_to_plate_boundary_km"].to_numpy(float),
            (df["depth"].to_numpy(float) >= DEPTH_MIDDEEP_KM).astype(float),
        )

    mag_a, depth_a, dist_a, mid_a = arrays(df_a)
    mag_b, depth_b, dist_b, mid_b = arrays(df_b)
    ia = rng.integers(0, n_a, size=(n_boot, n_a))
    ib = rng.integers(0, n_b, size=(n_boot, n_b))

    def diff_med(xa, xb, ia, ib):
        """Bootstrap median of sample A minus the bootstrap median of sample B."""
        return np.median(xa[ia], axis=1) - np.median(xb[ib], axis=1)

    def b_of(mags, idx):
        """Aki–Utsu b-value on each bootstrap draw, with Mc and the bin correction."""
        log10e = np.log10(np.e)
        mean_m = mags[idx].mean(axis=1)
        denom = mean_m - (MC_PRIMARY - DM / 2.0)
        out = np.full(n_boot, np.nan)
        ok = denom > 0
        out[ok] = log10e / denom[ok]
        return out

    diffs = {
        "mag_median_china_minus_pacific": diff_med(mag_a, mag_b, ia, ib),
        "depth_median_china_minus_pacific": np.median(depth_a[ia], axis=1) - np.median(depth_b[ib], axis=1),
        "dist_median_china_minus_pacific": np.median(dist_a[ia], axis=1) - np.median(dist_b[ib], axis=1),
        "middeep_rate_china_minus_pacific": mid_a[ia].mean(axis=1) - mid_b[ib].mean(axis=1),
        "b_mle_china_minus_pacific": b_of(mag_a, ia) - b_of(mag_b, ib),
    }
    points = {
        "mag_median_china_minus_pacific": float(np.median(mag_a) - np.median(mag_b)),
        "depth_median_china_minus_pacific": float(np.median(depth_a) - np.median(depth_b)),
        "dist_median_china_minus_pacific": float(np.median(dist_a) - np.median(dist_b)),
        "middeep_rate_china_minus_pacific": float(mid_a.mean() - mid_b.mean()),
        "b_mle_china_minus_pacific": float(aki_utsu_b(mag_a)["b_mle"] - aki_utsu_b(mag_b)["b_mle"]),
    }
    out = {"n_china": n_a, "n_pacific": n_b, "n_boot": n_boot, "seed": seed}
    for k, samples in diffs.items():
        lo, hi = percentile_ci(samples)
        out[k] = {"point": points[k], "ci95_lo": lo, "ci95_hi": hi, "ci_excludes_zero": bool(lo * hi > 0)}
    return out


def two_sample_tests(a: np.ndarray, b: np.ndarray, name: str) -> dict:
    """Two-sample KS, Mann–Whitney, and Cliff's delta on finite values."""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    a = a[np.isfinite(a)]
    b = b[np.isfinite(b)]
    n1, n2 = int(a.size), int(b.size)
    out = {
        "variable": name,
        "n_a": n1,
        "n_b": n2,
        "median_a": float(np.median(a)) if n1 else np.nan,
        "median_b": float(np.median(b)) if n2 else np.nan,
        "median_diff_a_minus_b": float(np.median(a) - np.median(b)) if min(n1, n2) else np.nan,
    }
    if min(n1, n2) < 2:
        out.update({"ks_stat": np.nan, "ks_p": np.nan, "mw_u": np.nan, "mw_p": np.nan, "cliffs_delta": np.nan})
        return out
    ks = stats.ks_2samp(a, b, alternative="two-sided", mode="asymp")
    mw = stats.mannwhitneyu(a, b, alternative="two-sided", method="asymptotic")
    # Cliff's delta: (2U)/(n1 n2) - 1, with U = # (a>b) + 0.5 ties, i.e. MW U for sample a
    delta = (2.0 * mw.statistic) / (n1 * n2) - 1.0
    out.update(
        {
            "ks_stat": float(ks.statistic),
            "ks_p": float(ks.pvalue),
            "mw_u": float(mw.statistic),
            "mw_p": float(mw.pvalue),
            "cliffs_delta": float(delta),
        }
    )
    return out


def proportion_test(count_a: int, n_a: int, count_b: int, n_b: int) -> dict:
    """Fisher exact and chi-square tests for two mid/deep counts."""
    table = np.array([[count_a, n_a - count_a], [count_b, n_b - count_b]])
    # Fisher exact is exact for 2x2 under independence; chi2 also reported.
    odds, fisher_p = stats.fisher_exact(table, alternative="two-sided")
    chi2 = stats.chi2_contingency(table, correction=False)
    return {
        "rate_a": count_a / n_a if n_a else np.nan,
        "rate_b": count_b / n_b if n_b else np.nan,
        "n_a": n_a,
        "n_b": n_b,
        "count_a": count_a,
        "count_b": count_b,
        "fisher_odds_ratio": float(odds),
        "fisher_p": float(fisher_p),
        "chi2_stat": float(chi2.statistic),
        "chi2_p": float(chi2.pvalue),
    }


def middeep_rate_by_distance(df: pd.DataFrame, bins: list[float] | None = None) -> pd.DataFrame:
    """Mid/deep rate in the locked distance bins (right-closed, lowest included)."""
    if bins is None:
        bins = [0, 25, 50, 100, 200, 500, 20000]
    labels = ["0-25", "25-50", "50-100", "100-200", "200-500", ">500"]
    if len(labels) != len(bins) - 1:
        labels = [f"{bins[i]}-{bins[i+1]}" for i in range(len(bins) - 1)]
    sub = df.copy()
    sub["dist_bin"] = pd.cut(
        sub["dist_to_plate_boundary_km"],
        bins=bins,
        labels=labels,
        right=True,
        include_lowest=True,
    )
    rows = []
    for i, (lab, g) in enumerate(sub.groupby("dist_bin", observed=False)):
        mid = g["depth"] >= DEPTH_MIDDEEP_KM if len(g) else pd.Series(dtype=bool)
        rows.append(
            {
                "dist_bin": str(lab),
                "dist_lo": float(bins[i]),
                "dist_hi": float(bins[i + 1]),
                "n": int(len(g)),
                "n_middeep": int(mid.sum()) if len(g) else 0,
                "middeep_rate": float(mid.mean()) if len(g) else 0.0,
                "depth_median": float(g["depth"].median()) if len(g) else float("nan"),
                "dist_median": float(g["dist_to_plate_boundary_km"].median()) if len(g) else float("nan"),
            }
        )
    return pd.DataFrame(rows)


def b_stability_table(mags: np.ndarray, mcs: list[float] | None = None) -> pd.DataFrame:
    """Aki–Utsu and least-squares b-values across a list of Mc values."""
    if mcs is None:
        mcs = [5.5, 5.6, 5.7, 5.8, 5.9, 6.0, 6.2, 6.5]
    rows = []
    for Mc in mcs:
        est = aki_utsu_b(mags, Mc=Mc)
        ls = gr_least_squares(mags, Mc=Mc)
        rows.append({**est, **{f"ls_{k}": v for k, v in ls.items()}})
    return pd.DataFrame(rows)


def spears(df: pd.DataFrame) -> dict:
    """Pearson and Spearman correlation of depth with boundary distance."""
    if len(df) < 3:
        return {"n": len(df), "pearson": np.nan, "spearman": np.nan, "spearman_p": np.nan}
    x = df["dist_to_plate_boundary_km"].to_numpy(float)
    y = df["depth"].to_numpy(float)
    pr = float(np.corrcoef(x, y)[0, 1])
    sr = stats.spearmanr(x, y)
    return {"n": int(len(df)), "pearson": pr, "spearman": float(sr.statistic), "spearman_p": float(sr.pvalue)}


def time_slices(df: pd.DataFrame) -> dict[str, pd.Series]:
    """Internal consistency slices within 1965-2024; not forecast holdouts."""
    year = df["year"]
    return {
        "1965_1994": year.between(1965, 1994),
        "1995_2024": year.between(1995, 2024),
    }
