"""Helpers for event-level mid/deep classification with PB2002 plate features.

All outputs stay under 12_middeep_ml/ at the repository root. This module does not write
to 07_external, 08_rate_forecast, 09_depth_source, 10_etas, or 11_event_character.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.inspection import partial_dependence
from sklearn.metrics import average_precision_score, log_loss
from sklearn.preprocessing import OneHotEncoder

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
sys.path.insert(0, str(REPO / "09_depth_source"))
from depth_source_lib import (  # noqa: E402
    FULL_FEATURES,
    LOCATION_FEATURES,
    PROB_FLOOR,
    SEED,
    calibration_table,
    clip_prob,
    score_binary,
)

SRC09 = REPO / "09_depth_source"
SRC11 = REPO / "11_event_character"

# Same distance bins as 11_event_character (right-closed, include_lowest).
DIST_EDGES = [0.0, 25.0, 50.0, 100.0, 200.0, 500.0, 20000.0]
DIST_LABELS = ["0-25", "25-50", "50-100", "100-200", "200-500", ">500"]

# Interpretable-baseline reference cell: near-boundary Pacific (low mid/deep rate).
TECTONIC_REFERENCE = "0-25×pacific_only"

LOCKED_1965_2024 = {
    "all": 28044,
    "china_rectangle": 4220,
    "pacific": 2188,
    "overlap": 74,
    "union": 6334,
}
LOCKED_2025_2026 = {
    "all": 949,
    "china_rectangle": 129,
    "pacific": 62,
    "overlap": 1,
    "union": 190,
}
LOCKED_SUPERVISED_N = 6524
LOCKED_TRAIN_N = 4558
LOCKED_TRAIN_PREV = 0.15884159719175076
UNION_NEG_IDS = ("hv19743383", "ak9996r8tfqa")
OVERLAP_HOLDOUT_ID = "us7000twg9"

# Quote rounding used in the 09 write-up; official comparison uses file values.
LOCKED_09_HEADLINE_QUOTES = {
    "test": {
        "constant_brier": 0.130427,
        "location_logistic_brier": 0.127647,
        "random_forest": {"brier": 0.081705, "relll_vs_const": 74.9, "pr_auc": 0.700},
        "xgboost": {"brier": 0.067129, "relll_vs_const": 101.2, "pr_auc": 0.784, "skill": 0.485},
    },
    "holdout": {
        "xgboost": {"brier": 0.048814, "relll_vs_const": 83.8, "pr_auc": 0.855, "skill": 0.581},
    },
}


def sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_dir(root: Path) -> dict:
    """Hash every file under root, skipping __pycache__."""
    files = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            files[str(p.relative_to(root))] = {
                "sha256": sha256_file(p),
                "size": p.stat().st_size,
            }
    return files


def assign_dist_bin(dist: pd.Series) -> pd.Series:
    """Bin boundary distance with the same edges used in the event-level analysis."""
    return pd.cut(
        dist,
        bins=DIST_EDGES,
        labels=DIST_LABELS,
        right=True,
        include_lowest=True,
    )


def assign_region_group(df: pd.DataFrame) -> pd.Series:
    """Label overlap, pacific_only, or china_only. Overlap is checked first."""
    return np.select(
        [
            df["in_overlap"].astype(bool),
            df["in_pacific"].astype(bool),
            df["in_china_rectangle"].astype(bool),
        ],
        ["overlap", "pacific_only", "china_only"],
        default="other",
    )


def attach_tectonic_labels(df: pd.DataFrame) -> pd.DataFrame:
    """Add distance bin, region group, their interaction, and the 2025–2026 flag."""
    out = df.copy()
    out["dist_bin"] = assign_dist_bin(out["dist_to_plate_boundary_km"])
    out["region_group"] = assign_region_group(out)
    if (out["region_group"] == "other").any():
        raise RuntimeError("union events found outside china rectangle and Pacific")
    if out["dist_bin"].isna().any():
        bad = out.loc[out["dist_bin"].isna(), "dist_to_plate_boundary_km"]
        raise RuntimeError(f"distance bin NA, values={bad.tolist()[:5]}")
    out["dist_region"] = out["dist_bin"].astype(str) + "×" + out["region_group"].astype(str)
    out["slice_2025_2026"] = pd.to_datetime(out["time_utc"], utc=True) >= pd.Timestamp(
        "2025-01-01", tz="UTC"
    )
    return out


def numeric_location_or_full(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Return the requested numeric columns as float64, with flags cast to float."""
    x = df[cols].copy()
    for c in ["in_china_rectangle", "in_pacific", "in_overlap"]:
        if c in x.columns:
            x[c] = x[c].astype(np.float64)
    return x.astype(np.float64)


def make_plate_encoder(drop: str | None = None) -> OneHotEncoder:
    """One-hot encoder for PB2002 plate names. Unknown plates become zeros."""
    return OneHotEncoder(
        sparse_output=False,
        handle_unknown="ignore",
        drop=drop,
        dtype=np.float64,
    )


def transform_full_plus_plate(
    df: pd.DataFrame, encoder: OneHotEncoder
) -> tuple[np.ndarray, list[str]]:
    """Stack the 09 numeric features with plate dummies.

    Returns:
        The design matrix and the column names.
    """
    num = numeric_location_or_full(df, FULL_FEATURES)
    enc = encoder.transform(df[["PB2002_plate"]])
    names = list(FULL_FEATURES) + list(encoder.get_feature_names_out(["PB2002_plate"]))
    X = np.hstack([num.to_numpy(dtype=np.float64), enc])
    return X, names


def fit_plate_encoder(train_df: pd.DataFrame, drop: str | None = None) -> OneHotEncoder:
    """Fit a plate one-hot encoder on the training events."""
    enc = make_plate_encoder(drop=drop)
    enc.fit(train_df[["PB2002_plate"]])
    return enc


def fit_tectonic_encoder(
    train_df: pd.DataFrame,
    include_plate: bool,
    reference_cell: str = TECTONIC_REFERENCE,
) -> dict:
    """One-hot for dist_bin×region, optionally plus plate.

    The reference interaction cell is dropped so coefficients are contrasts
    against near-boundary Pacific events. Plate uses drop-first among the
    training plates (documented in metadata).
    """
    labeled = attach_tectonic_labels(train_df)
    all_cells = [f"{b}×{r}" for r in ("pacific_only", "china_only", "overlap") for b in DIST_LABELS]
    seen = set(labeled["dist_region"].astype(str))
    # Keep every bin×region cell so PDP / rare holdout cells do not become
    # unknown categories. Cells absent from train stay all-zero and, with L2,
    # get near-zero coefficients.
    cells = list(all_cells)
    if reference_cell in cells:
        cells = [reference_cell] + [c for c in cells if c != reference_cell]
        drop_cell = reference_cell
    else:
        drop_cell = cells[0]
    cell_enc = OneHotEncoder(
        categories=[cells],
        sparse_output=False,
        handle_unknown="ignore",
        drop=[drop_cell],
        dtype=np.float64,
    )
    cell_enc.fit(labeled[["dist_region"]])
    plate_enc = None
    if include_plate:
        # Drop Pacific: it is already implied by pacific_only / overlap cells.
        plates = list(pd.Index(labeled["PB2002_plate"].astype(str).unique()).sort_values())
        drop_plate = "Pacific" if "Pacific" in plates else plates[0]
        plate_enc = OneHotEncoder(
            categories=[plates],
            sparse_output=False,
            handle_unknown="ignore",
            drop=[drop_plate],
            dtype=np.float64,
        )
        plate_enc.fit(labeled[["PB2002_plate"]])
    return {
        "cell_enc": cell_enc,
        "plate_enc": plate_enc,
        "include_plate": include_plate,
        "drop_cell": drop_cell,
        "drop_plate": None if plate_enc is None else plate_enc.drop,
        "cells_present_in_train": sorted(seen),
        "cells_absent_in_train": sorted(set(all_cells) - seen),
    }


def transform_tectonic(df: pd.DataFrame, bundle: dict) -> tuple[np.ndarray, list[str]]:
    """Apply a fitted tectonic encoder bundle.

    Returns:
        The design matrix and the column names.
    """
    labeled = attach_tectonic_labels(df)
    X = bundle["cell_enc"].transform(labeled[["dist_region"]])
    names = list(bundle["cell_enc"].get_feature_names_out(["dist_region"]))
    if bundle["plate_enc"] is not None:
        Xp = bundle["plate_enc"].transform(labeled[["PB2002_plate"]])
        X = np.hstack([X, Xp])
        names = names + list(bundle["plate_enc"].get_feature_names_out(["PB2002_plate"]))
    return X, names


class DFModel:
    """Thin wrapper so saved models accept a DataFrame in predict_proba."""

    def __init__(self, estimator, kind: str, extras: dict | None = None):
        """Store an estimator, its kind name, and optional encoders."""
        self.estimator = estimator
        self.kind = kind
        self.extras = extras or {}
        self.feature_names_ = list(self.extras.get("feature_names", []))

    def transform(self, df: pd.DataFrame) -> np.ndarray:
        """Build the design matrix for this model's kind."""
        kind = self.kind
        if kind == "location_logistic":
            return numeric_location_or_full(df, LOCATION_FEATURES).to_numpy(dtype=np.float64)
        if kind in {"logistic_l2", "random_forest", "xgboost"}:
            X, names = transform_full_plus_plate(df, self.extras["plate_encoder"])
            self.feature_names_ = names
            return X
        if kind in {"tectonic_glm", "tectonic_glm_plate"}:
            X, names = transform_tectonic(df, self.extras["tectonic_bundle"])
            self.feature_names_ = names
            return X
        raise ValueError(f"unknown kind {kind}")

    def predict_proba(self, df: pd.DataFrame) -> np.ndarray:
        """Return class probabilities for a feature DataFrame."""
        X = self.transform(df)
        return self.estimator.predict_proba(X)

    def predict_p(self, df: pd.DataFrame) -> np.ndarray:
        """Return the positive-class probability for each row."""
        return self.predict_proba(df)[:, 1]


def predict_p(model, df: pd.DataFrame) -> np.ndarray:
    """Positive-class probability, using predict_p when the model provides it."""
    if hasattr(model, "predict_p"):
        return np.asarray(model.predict_p(df), dtype=float)
    return np.asarray(model.predict_proba(df)[:, 1], dtype=float)


def verify_supervised(sup: pd.DataFrame, cat_1965: pd.DataFrame, cat_2025: pd.DataFrame) -> dict:
    """Check the supervised table and catalogs against the locked counts.

    Returns:
        A report whose ``ok`` field is True only when every check passes.
    """
    checks = {}

    def _count(df, china="in_china_rectangle", pac="in_pacific"):
        """Count regions from the named China and Pacific columns."""
        return {
            "all": int(len(df)),
            "china_rectangle": int(df[china].sum()),
            "pacific": int(df[pac].sum()),
            "overlap": int((df[china] & df[pac]).sum()) if "in_overlap" not in df.columns
            else int(df["in_overlap"].sum()) if "in_overlap" in df.columns else int((df[china] & df[pac]).sum()),
            "union": int((df[china] | df[pac]).sum()) if "in_union" not in df.columns
            else int(df["in_union"].sum()),
        }

    # Prefer explicit flags when present.
    def counts(df):
        """Count all, China, Pacific, overlap, and union rows from boolean flags."""
        china = df["in_china_rectangle"].astype(bool)
        pac = df["in_pacific"].astype(bool)
        ov = df["in_overlap"].astype(bool) if "in_overlap" in df.columns else (china & pac)
        un = df["in_union"].astype(bool) if "in_union" in df.columns else (china | pac)
        return {
            "all": int(len(df)),
            "china_rectangle": int(china.sum()),
            "pacific": int(pac.sum()),
            "overlap": int(ov.sum()),
            "union": int(un.sum()),
        }

    c24 = counts(cat_1965)
    c26 = counts(cat_2025)
    checks["catalog_1965_2024"] = {"got": c24, "expected": LOCKED_1965_2024, "ok": c24 == LOCKED_1965_2024}
    checks["catalog_2025_2026"] = {"got": c26, "expected": LOCKED_2025_2026, "ok": c26 == LOCKED_2025_2026}

    n = int(len(sup))
    checks["supervised_n"] = {"got": n, "expected": LOCKED_SUPERVISED_N, "ok": n == LOCKED_SUPERVISED_N}
    n_train = int((sup["split"] == "train").sum())
    prev = float(sup.loc[sup["split"] == "train", "y"].mean())
    checks["train_n"] = {"got": n_train, "expected": LOCKED_TRAIN_N, "ok": n_train == LOCKED_TRAIN_N}
    checks["train_prevalence"] = {
        "got": prev,
        "expected": LOCKED_TRAIN_PREV,
        "ok": abs(prev - LOCKED_TRAIN_PREV) < 1e-15,
    }
    checks["missing_depth"] = {"got": int(sup["depth"].isna().sum()), "expected": 0, "ok": bool(sup["depth"].isna().sum() == 0)}
    checks["y_matches_depth"] = {"ok": bool(((sup["depth"] >= 70).astype(int) == sup["y"]).all())}
    neg_ids = sorted(sup.loc[sup["depth"] < 0, "id"].astype(str).tolist())
    checks["union_negative_depth"] = {
        "got": neg_ids,
        "expected": list(UNION_NEG_IDS),
        "ok": set(neg_ids) == set(UNION_NEG_IDS),
        "y_all_zero": bool((sup.loc[sup["depth"] < 0, "y"] == 0).all()),
    }
    split_n = sup["split"].value_counts().to_dict()
    checks["split_n"] = {k: int(v) for k, v in split_n.items()}
    overlap_all = sup.loc[sup["in_overlap"].astype(bool)]
    checks["overlap"] = {
        "n": int(len(overlap_all)),
        "n_middeep": int(overlap_all["y"].sum()),
        "all_shallow": bool(overlap_all["y"].sum() == 0),
        "holdout_ids": overlap_all.loc[overlap_all["split"] == "holdout", "id"].astype(str).tolist(),
    }
    t = pd.to_datetime(sup["time_utc"], utc=True)
    m25 = t >= pd.Timestamp("2025-01-01", tz="UTC")
    sub = sup.loc[m25]
    checks["slice_2025_2026"] = {
        "n_union": int(len(sub)),
        "n_china": int(sub["in_china_rectangle"].sum()),
        "n_pacific": int(sub["in_pacific"].sum()),
        "n_overlap": int(sub["in_overlap"].sum()),
        "n_2026": int((sub["year"] == 2026).sum()),
        "ok": int(len(sub)) == 190,
    }
    # Feature leakage guard
    forbidden = {"depth", "depth_class", "y", "mag", "log_depth", "depth_km"}
    checks["no_depth_in_full_features"] = {"ok": not (set(FULL_FEATURES) & forbidden)}
    checks["plate_missing"] = {"got": int(sup["PB2002_plate"].isna().sum()), "ok": bool(sup["PB2002_plate"].isna().sum() == 0)}
    plates = sorted(sup["PB2002_plate"].astype(str).unique().tolist())
    checks["plates"] = plates
    checks["ok"] = all(
        (v.get("ok", True) if isinstance(v, dict) else True)
        for v in checks.values()
    )
    return checks


def score_frame(y, p, p_const, p_loc, name: str, split: str, region: str) -> dict:
    """Score one split and region, and attach those labels to the metric row."""
    d = score_binary(y, p, p_const, p_loc, name)
    d["split"] = split
    d["region"] = region
    return d


def dist_bin_obs_pred(
    df: pd.DataFrame,
    pred_cols: dict[str, np.ndarray] | dict[str, str],
    split_label: str,
    region_label: str,
) -> pd.DataFrame:
    """Observed vs mean predicted mid/deep rate by the 11 distance bins."""
    labeled = attach_tectonic_labels(df)
    rows = []
    for i, lab in enumerate(DIST_LABELS):
        m = labeled["dist_bin"].astype(str) == lab
        n = int(m.sum())
        n_pos = int(labeled.loc[m, "y"].sum()) if n else 0
        rec = {
            "split": split_label,
            "region": region_label,
            "dist_bin": lab,
            "dist_lo": DIST_EDGES[i],
            "dist_hi": DIST_EDGES[i + 1],
            "n": n,
            "n_middeep": n_pos,
            "observed_rate": (n_pos / n) if n else np.nan,
        }
        for model, vals in pred_cols.items():
            if isinstance(vals, str):
                arr = labeled[vals].to_numpy(dtype=float)
            else:
                arr = np.asarray(vals, dtype=float)
            rec[f"pred_{model}"] = float(arr[m.to_numpy()].mean()) if n else np.nan
        rows.append(rec)
    return pd.DataFrame(rows)


def grouped_permutation_importance(
    model: DFModel,
    df: pd.DataFrame,
    y: np.ndarray,
    feature_groups: dict[str, list[str]],
    n_repeats: int = 20,
    seed: int = SEED,
    scoring: str = "brier",
) -> pd.DataFrame:
    """Permute raw DataFrame columns (plate is one group) and measure Brier rise.

    Higher delta Brier means the group was more useful. Uses the evaluation
    frame as given (typically the official test set).
    """
    rng = np.random.default_rng(seed)
    base_p = clip_prob(predict_p(model, df))
    yt = np.asarray(y).ravel().astype(int)
    base_brier = float(np.mean((base_p - yt) ** 2))
    base_ll = float(np.sum(yt * np.log(base_p) + (1 - yt) * np.log(1 - base_p)))
    rows = []
    for name, cols in feature_groups.items():
        deltas_b, deltas_ll = [], []
        for _ in range(n_repeats):
            shuf = df.copy()
            idx = rng.permutation(len(shuf))
            for c in cols:
                shuf[c] = shuf[c].to_numpy()[idx]
            p = clip_prob(predict_p(model, shuf))
            brier = float(np.mean((p - yt) ** 2))
            ll = float(np.sum(yt * np.log(p) + (1 - yt) * np.log(1 - p)))
            deltas_b.append(brier - base_brier)
            deltas_ll.append(base_ll - ll)  # increase in loss
        rows.append({
            "model": model.kind,
            "feature": name,
            "n": int(len(df)),
            "n_repeats": n_repeats,
            "base_brier": base_brier,
            "delta_brier_mean": float(np.mean(deltas_b)),
            "delta_brier_std": float(np.std(deltas_b, ddof=1)) if n_repeats > 1 else 0.0,
            "delta_logloss_mean": float(np.mean(deltas_ll)),
            "delta_logloss_std": float(np.std(deltas_ll, ddof=1)) if n_repeats > 1 else 0.0,
        })
    return pd.DataFrame(rows).sort_values("delta_brier_mean", ascending=False)


def native_importance(model: DFModel) -> pd.DataFrame:
    """Read impurity, gain, or weight importance already stored on a fitted model."""
    est = model.estimator
    names = list(model.feature_names_)
    if not names:
        # trigger transform on empty? names should be set after a predict
        pass
    if hasattr(est, "feature_importances_"):
        imp = np.asarray(est.feature_importances_, dtype=float)
        kind = "impurity" if model.kind == "random_forest" else "gain_or_weight"
        return pd.DataFrame({"model": model.kind, "feature": names, "importance": imp, "source": "native"})
    if hasattr(est, "get_booster"):
        booster = est.get_booster()
        # XGB may use f0, f1, ... if fitted on arrays
        gain = booster.get_score(importance_type="gain")
        weight = booster.get_score(importance_type="weight")
        rows = []
        for i, name in enumerate(names):
            key = f"f{i}"
            rows.append({
                "model": model.kind,
                "feature": name,
                "importance": float(gain.get(key, gain.get(name, 0.0))),
                "importance_weight": float(weight.get(key, weight.get(name, 0.0))),
                "source": "xgboost_gain",
            })
        return pd.DataFrame(rows)
    return pd.DataFrame(columns=["model", "feature", "importance", "source"])


def aggregate_plate_importance(imp: pd.DataFrame) -> pd.DataFrame:
    """Sum one-hot plate columns into a single PB2002_plate row, keep others."""
    if imp.empty:
        return imp
    out_rows = []
    for model, g in imp.groupby("model"):
        plate_m = g["feature"].astype(str).str.startswith("PB2002_plate_")
        keep = g.loc[~plate_m].copy()
        if plate_m.any():
            rec = {
                "model": model,
                "feature": "PB2002_plate (all dummies)",
                "importance": float(g.loc[plate_m, "importance"].sum()),
                "source": str(g["source"].iloc[0]) + "_summed_plate",
            }
            if "importance_weight" in g.columns:
                rec["importance_weight"] = float(g.loc[plate_m, "importance_weight"].sum())
            keep = pd.concat([keep, pd.DataFrame([rec])], ignore_index=True)
        out_rows.append(keep)
    return pd.concat(out_rows, ignore_index=True)


def distance_pdp_by_region(
    model: DFModel,
    df: pd.DataFrame,
    grid: np.ndarray,
    region_masks: dict[str, pd.Series],
) -> pd.DataFrame:
    """Conditional PDP: for events in a region, replace distance and average p."""
    rows = []
    for region, mask in region_masks.items():
        sub = df.loc[mask].copy()
        if len(sub) == 0:
            continue
        for x in grid:
            tmp = sub.copy()
            tmp["dist_to_plate_boundary_km"] = float(x)
            p = predict_p(model, tmp)
            rows.append({
                "model": model.kind,
                "region": region,
                "dist_km": float(x),
                "n": int(len(sub)),
                "mean_predicted": float(np.mean(p)),
            })
    return pd.DataFrame(rows)


def compare_locked_09(rescored: pd.DataFrame, locked_metrics: pd.DataFrame, atol: float = 1e-12) -> dict:
    """Compare re-scored 09 saved predictions with locked metrics.csv."""
    keys = ["split", "region", "model"]
    cols = ["brier", "relll_vs_const", "relll_vs_location", "pr_auc", "mean_predicted"]
    a = rescored[keys + cols].copy()
    b = locked_metrics[keys + cols].copy()
    a["model"] = a["model"].str.replace("_09$", "", regex=True)
    merged = a.merge(b, on=keys, suffixes=("_rescored", "_locked"))
    diffs = {}
    ok = True
    for c in cols:
        d = (merged[f"{c}_rescored"] - merged[f"{c}_locked"]).abs()
        mx = float(d.max()) if len(d) else 0.0
        diffs[c] = {"max_abs": mx, "ok": mx <= atol or mx <= 1e-10}
        if mx > 1e-8:
            ok = False
    return {"ok": ok, "n_compared": int(len(merged)), "max_abs_by_col": diffs}


def quote_disagreement(locked_json: dict) -> list[dict]:
    """If a previously quoted rounded figure disagrees with the file, trust the file."""
    issues = []
    tu = locked_json["headline_union"]["test"]
    hu = locked_json["headline_union"]["holdout"]
    pairs = [
        ("test.constant.brier", LOCKED_09_HEADLINE_QUOTES["test"]["constant_brier"], tu["constant"]["brier"], 6),
        ("test.location_logistic.brier", LOCKED_09_HEADLINE_QUOTES["test"]["location_logistic_brier"], tu["location_logistic"]["brier"], 6),
        ("test.random_forest.brier", LOCKED_09_HEADLINE_QUOTES["test"]["random_forest"]["brier"], tu["random_forest"]["brier"], 6),
        ("test.random_forest.relll_vs_const", LOCKED_09_HEADLINE_QUOTES["test"]["random_forest"]["relll_vs_const"], tu["random_forest"]["relll_vs_const"], 1),
        ("test.random_forest.pr_auc", LOCKED_09_HEADLINE_QUOTES["test"]["random_forest"]["pr_auc"], tu["random_forest"]["pr_auc"], 3),
        ("test.xgboost.brier", LOCKED_09_HEADLINE_QUOTES["test"]["xgboost"]["brier"], tu["xgboost"]["brier"], 6),
        ("test.xgboost.relll_vs_const", LOCKED_09_HEADLINE_QUOTES["test"]["xgboost"]["relll_vs_const"], tu["xgboost"]["relll_vs_const"], 1),
        ("test.xgboost.pr_auc", LOCKED_09_HEADLINE_QUOTES["test"]["xgboost"]["pr_auc"], tu["xgboost"]["pr_auc"], 3),
        ("holdout.xgboost.brier", LOCKED_09_HEADLINE_QUOTES["holdout"]["xgboost"]["brier"], hu["xgboost"]["brier"], 6),
        ("holdout.xgboost.relll_vs_const", LOCKED_09_HEADLINE_QUOTES["holdout"]["xgboost"]["relll_vs_const"], hu["xgboost"]["relll_vs_const"], 1),
        ("holdout.xgboost.pr_auc", LOCKED_09_HEADLINE_QUOTES["holdout"]["xgboost"]["pr_auc"], hu["xgboost"]["pr_auc"], 3),
    ]
    for name, quoted, file_v, ndp in pairs:
        rounded = float(np.round(file_v, ndp))
        # RelLL quotes were to 1 decimal; 74.9 vs 74.891 is agreement
        agree = np.isclose(quoted, rounded, atol=0.5 * 10 ** (-ndp) + 1e-12) or np.isclose(quoted, file_v, atol=0.05)
        if not agree:
            issues.append({"name": name, "quoted": quoted, "file": file_v, "rounded_file": rounded})
    return issues
