#!/usr/bin/env python3
"""Train event-level mid/deep models with PB2002 plate, evaluate, and write artifacts.

Writes only under 12_middeep_ml/. Does not modify 07/08/09/10/11.
"""
from __future__ import annotations

import json
import sys
from itertools import product
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
import xgboost as xgb
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from middeep_ml_lib import (  # noqa: E402
    DIST_EDGES,
    DIST_LABELS,
    FULL_FEATURES,
    LOCATION_FEATURES,
    LOCKED_TRAIN_PREV,
    ROOT as LIB_ROOT,
    SEED,
    SRC09,
    SRC11,
    TECTONIC_REFERENCE,
    DFModel,
    aggregate_plate_importance,
    attach_tectonic_labels,
    calibration_table,
    clip_prob,
    compare_locked_09,
    dist_bin_obs_pred,
    distance_pdp_by_region,
    fit_plate_encoder,
    fit_tectonic_encoder,
    grouped_permutation_importance,
    native_importance,
    numeric_location_or_full,
    predict_p,
    quote_disagreement,
    score_binary,
    snapshot_dir,
    transform_full_plus_plate,
    transform_tectonic,
    verify_supervised,
)

assert LIB_ROOT == ROOT

TAB = ROOT / "tables"
FIG = ROOT / "figures"
MOD = ROOT / "models"
for d in (TAB, FIG, MOD):
    d.mkdir(parents=True, exist_ok=True)

# Same modest grids as 09; not expanded except that models now see plate dummies.
LOGISTIC_C_GRID = [0.01, 0.03, 0.1, 0.3, 1.0, 3.0, 10.0, 30.0, 100.0]
RF_GRID = {
    "n_estimators": [200, 400],
    "max_depth": [4, 6, 8],
    "min_samples_leaf": [20, 40, 80],
}
XGB_GRID = {
    "max_depth": [3, 5],
    "learning_rate": [0.05, 0.1],
    "min_child_weight": [1, 10],
    "reg_lambda": [1.0],
    "n_estimators_cap": 400,
    "early_stopping_rounds": 30,
}

SUBGROUPS = {
    "union": lambda d: pd.Series(True, index=d.index),
    "china_rectangle": lambda d: d["in_china_rectangle"].astype(bool),
    "pacific": lambda d: d["in_pacific"].astype(bool),
    "overlap": lambda d: d["in_overlap"].astype(bool),
}

PERM_GROUPS = {
    "lat": ["lat"],
    "lon_sin": ["lon_sin"],
    "lon_cos": ["lon_cos"],
    "in_china_rectangle": ["in_china_rectangle"],
    "in_pacific": ["in_pacific"],
    "in_overlap": ["in_overlap"],
    "dist_to_plate_boundary_km": ["dist_to_plate_boundary_km"],
    "PB2002_plate": ["PB2002_plate"],
}

PRETTY = {
    "constant": "常数（训练阳性率）",
    "location_logistic": "位置逻辑回归",
    "tectonic_glm": "构造基线（距离×区域）",
    "tectonic_glm_plate": "构造基线（距离×区域+板块）",
    "logistic_l2": "逻辑回归（+板块）",
    "random_forest": "随机森林（+板块）",
    "xgboost": "XGBoost（+板块）",
    "location_logistic_09": "09 位置逻辑回归",
    "logistic_l2_09": "09 逻辑回归",
    "decision_tree_09": "09 决策树",
    "random_forest_09": "09 随机森林",
    "xgboost_09": "09 XGBoost",
}

# Colorblind-friendly
COLORS = {
    "constant": "#7F7F7F",
    "location_logistic": "#4C78A8",
    "tectonic_glm": "#F2CF5B",
    "tectonic_glm_plate": "#B279A2",
    "logistic_l2": "#54A24B",
    "random_forest": "#E45756",
    "xgboost": "#1F6FEB",
    "random_forest_09": "#F4A261",
    "xgboost_09": "#9B59B6",
    "logistic_l2_09": "#88C999",
    "location_logistic_09": "#A0C4E8",
    "decision_tree_09": "#C9A066",
}


def setup_style():
    """Set plot defaults, including a CJK font when one is installed."""
    import matplotlib.font_manager as fm
    for fp in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    ):
        try:
            fm.fontManager.addfont(fp)
        except Exception:
            pass
    sns.set_theme(style="whitegrid", font_scale=0.95)
    plt.rcParams.update({
        "font.sans-serif": ["Noto Sans CJK SC", "Noto Sans CJK JP", "Droid Sans Fallback", "DejaVu Sans"],
        "font.family": "sans-serif",
        "axes.unicode_minus": False,
        "figure.dpi": 120,
        "savefig.dpi": 160,
        "savefig.bbox": "tight",
    })


def fit_logit_scaled(X, y, C, class_weight=None):
    """Fit L2 logistic regression after a standard scaler."""
    pipe = Pipeline([
        ("scaler", StandardScaler()),
        ("clf", LogisticRegression(
            C=C, solver="lbfgs", max_iter=2000, random_state=SEED, class_weight=class_weight,
        )),
    ])
    pipe.fit(X, y)
    return pipe


def fit_logit_unscaled(X, y, C, class_weight=None):
    """Unscaled L2 logistic so tectonic dummy coefficients stay interpretable."""
    clf = LogisticRegression(
        C=C, solver="lbfgs", max_iter=4000, random_state=SEED,
        class_weight=class_weight, fit_intercept=True,
    )
    clf.fit(X, y)
    return clf


def pick_best(rows):
    """Choose the validation row with the lowest Brier, then the lowest log loss."""
    return sorted(rows, key=lambda r: (r["brier"], r["mean_log_loss"], str({k: v for k, v in r.items() if k != "_model"})))[0]


def grid_to_plain(rows):
    """Drop the fitted estimator from validation-grid rows before writing them."""
    return [{k: v for k, v in r.items() if k != "_model"} for r in rows]


def main():
    """Train the plate-augmented models and write tables, figures, and models.

    Reads locked inputs under 09_depth_source. Writes only under 12_middeep_ml
    and checks that the 09 directory hash is unchanged.
    """
    setup_style()
    checksums_before = snapshot_dir(SRC09)

    cat24 = pd.read_csv(SRC09 / "tables" / "catalog_1965_2024.csv")
    cat26 = pd.read_csv(SRC09 / "tables" / "catalog_2025_2026.csv")
    sup = pd.read_parquet(SRC09 / "tables" / "supervised_union.parquet")
    sup["split"] = pd.Categorical(sup["split"], ["train", "val", "test", "holdout"], ordered=True)
    sup = attach_tectonic_labels(sup)

    ver = verify_supervised(sup, cat24, cat26)
    (TAB / "catalog_verification.json").write_text(json.dumps(ver, indent=2, ensure_ascii=False, default=str))
    if not ver["ok"]:
        raise RuntimeError(f"locked count verification failed: {json.dumps(ver, default=str)[:2000]}")

    locked_metrics_json = json.loads((SRC09 / "tables" / "metrics.json").read_text())
    locked_metrics = pd.read_csv(SRC09 / "tables" / "metrics.csv")
    locked_preds = pd.read_parquet(SRC09 / "tables" / "predictions_union.parquet")
    quote_issues = quote_disagreement(locked_metrics_json)

    splits = {s: sup.loc[sup["split"] == s].copy() for s in ["train", "val", "test", "holdout"]}
    p_const = float(splits["train"]["y"].mean())
    if abs(p_const - LOCKED_TRAIN_PREV) > 1e-15:
        raise RuntimeError(f"train prevalence {p_const} != locked {LOCKED_TRAIN_PREV}")

    ytr = splits["train"]["y"].to_numpy(dtype=int)
    yva = splits["val"]["y"].to_numpy(dtype=int)
    p_const_va = np.full(len(yva), p_const)

    # Encoders fit on train only
    plate_enc = fit_plate_encoder(splits["train"], drop=None)
    Xtr_loc = numeric_location_or_full(splits["train"], LOCATION_FEATURES).to_numpy()
    Xva_loc = numeric_location_or_full(splits["val"], LOCATION_FEATURES).to_numpy()
    Xtr_full, full_names = transform_full_plus_plate(splits["train"], plate_enc)
    Xva_full, _ = transform_full_plus_plate(splits["val"], plate_enc)

    tec_bundle = fit_tectonic_encoder(splits["train"], include_plate=False)
    tec_plate_bundle = fit_tectonic_encoder(splits["train"], include_plate=True)
    Xtr_tec, tec_names = transform_tectonic(splits["train"], tec_bundle)
    Xva_tec, _ = transform_tectonic(splits["val"], tec_bundle)
    Xtr_tecp, tecp_names = transform_tectonic(splits["train"], tec_plate_bundle)
    Xva_tecp, _ = transform_tectonic(splits["val"], tec_plate_bundle)

    plate_counts = (
        splits["train"].groupby("PB2002_plate")
        .agg(n_train=("y", "size"), n_middeep_train=("y", "sum"), rate_train=("y", "mean"))
        .reset_index()
        .sort_values("n_train", ascending=False)
    )
    plate_counts.to_csv(TAB / "plate_train_counts.csv", index=False)
    min_train_plate = int(plate_counts["n_train"].min())
    plate_grouping_note = (
        f"全部 11 个 PB2002 板块在训练集中至少有 {min_train_plate} 条事件"
        f"（最少为 {plate_counts.loc[plate_counts.n_train.idxmin(), 'PB2002_plate']}），"
        "未做稀有板块合并。"
    )

    # ---------- location logistic (same features as 09; should match closely) ----------
    loc_rows = []
    for C in LOGISTIC_C_GRID:
        m = fit_logit_scaled(Xtr_loc, ytr, C)
        p = m.predict_proba(Xva_loc)[:, 1]
        d = score_binary(yva, p, p_const_va, p, "location_logistic")
        d["C"] = C
        loc_rows.append(d)
    loc_best = pick_best(loc_rows)
    loc_est = fit_logit_scaled(Xtr_loc, ytr, loc_best["C"])
    loc_model = DFModel(loc_est, "location_logistic", {"feature_names": list(LOCATION_FEATURES)})
    p_loc_va = predict_p(loc_model, splits["val"])

    # ---------- tectonic GLMs (unscaled, val-tuned C) ----------
    def tune_tectonic(name, Xtr, Xva, names, bundle):
        """Tune one unscaled tectonic logistic model on the validation Brier score."""
        rows = []
        for C in LOGISTIC_C_GRID:
            m = fit_logit_unscaled(Xtr, ytr, C)
            p = m.predict_proba(Xva)[:, 1]
            d = score_binary(yva, p, p_const_va, p_loc_va, name)
            d["C"] = C
            d["class_weight"] = "none"
            rows.append(d)
        best = pick_best(rows)
        est = fit_logit_unscaled(Xtr, ytr, best["C"])
        model = DFModel(est, name, {
            "tectonic_bundle": bundle,
            "feature_names": names,
            "C": best["C"],
        })
        return rows, best, model

    tec_rows, tec_best, tec_model = tune_tectonic(
        "tectonic_glm", Xtr_tec, Xva_tec, tec_names, tec_bundle,
    )
    tecp_rows, tecp_best, tecp_model = tune_tectonic(
        "tectonic_glm_plate", Xtr_tecp, Xva_tecp, tecp_names, tec_plate_bundle,
    )

    # ---------- full L2 logistic + plate ----------
    log_rows = []
    for C in LOGISTIC_C_GRID:
        m = fit_logit_scaled(Xtr_full, ytr, C)
        p = m.predict_proba(Xva_full)[:, 1]
        d = score_binary(yva, p, p_const_va, p_loc_va, "logistic_l2")
        d["C"] = C
        d["class_weight"] = "none"
        log_rows.append(d)
    log_best = pick_best(log_rows)
    log_est = fit_logit_scaled(Xtr_full, ytr, log_best["C"])
    log_model = DFModel(log_est, "logistic_l2", {
        "plate_encoder": plate_enc,
        "feature_names": full_names,
        "C": log_best["C"],
    })

    # sensitivity only
    log_bal_rows = []
    for C in LOGISTIC_C_GRID:
        m = fit_logit_scaled(Xtr_full, ytr, C, class_weight="balanced")
        p = m.predict_proba(Xva_full)[:, 1]
        d = score_binary(yva, p, p_const_va, p_loc_va, "logistic_l2_balanced")
        d["C"] = C
        log_bal_rows.append(d)
    log_bal_best = pick_best(log_bal_rows)

    # ---------- random forest ----------
    rf_rows = []
    for n_est, depth, leaf in product(RF_GRID["n_estimators"], RF_GRID["max_depth"], RF_GRID["min_samples_leaf"]):
        rf = RandomForestClassifier(
            n_estimators=n_est, max_depth=depth, min_samples_leaf=leaf,
            n_jobs=-1, random_state=SEED, bootstrap=True,
        )
        rf.fit(Xtr_full, ytr)
        p = rf.predict_proba(Xva_full)[:, 1]
        d = score_binary(yva, p, p_const_va, p_loc_va, "random_forest")
        d.update({"n_estimators": n_est, "max_depth": depth, "min_samples_leaf": leaf})
        rf_rows.append(d)
    rf_best = pick_best(rf_rows)
    rf_est = RandomForestClassifier(
        n_estimators=rf_best["n_estimators"], max_depth=rf_best["max_depth"],
        min_samples_leaf=rf_best["min_samples_leaf"], n_jobs=-1, random_state=SEED, bootstrap=True,
    )
    rf_est.fit(Xtr_full, ytr)
    rf_model = DFModel(rf_est, "random_forest", {
        "plate_encoder": plate_enc,
        "feature_names": full_names,
    })

    # ---------- xgboost, early stopping on official val only ----------
    xgb_rows = []
    xgb_space = list(product(
        XGB_GRID["max_depth"], XGB_GRID["learning_rate"],
        XGB_GRID["min_child_weight"], XGB_GRID["reg_lambda"],
    ))
    for depth, lr, mcw, reg in xgb_space:
        model = xgb.XGBClassifier(
            objective="binary:logistic", eval_metric="logloss",
            n_estimators=XGB_GRID["n_estimators_cap"], max_depth=depth, learning_rate=lr,
            min_child_weight=mcw, reg_lambda=reg,
            early_stopping_rounds=XGB_GRID["early_stopping_rounds"],
            random_state=SEED, n_jobs=-1, tree_method="hist", verbosity=0,
        )
        model.fit(Xtr_full, ytr, eval_set=[(Xva_full, yva)], verbose=False)
        p = model.predict_proba(Xva_full)[:, 1]
        d = score_binary(yva, p, p_const_va, p_loc_va, "xgboost")
        best_it = int(getattr(model, "best_iteration", -1))
        d.update({
            "max_depth": depth, "learning_rate": lr, "min_child_weight": mcw, "reg_lambda": reg,
            "best_iteration": best_it,
            "n_estimators_used": best_it + 1 if best_it >= 0 else XGB_GRID["n_estimators_cap"],
        })
        d["_model"] = model
        xgb_rows.append(d)
    xgb_best_full = pick_best(xgb_rows)
    xgb_est = xgb_best_full["_model"]
    xgb_model = DFModel(xgb_est, "xgboost", {
        "plate_encoder": plate_enc,
        "feature_names": full_names,
    })

    models = {
        "location_logistic": loc_model,
        "tectonic_glm": tec_model,
        "tectonic_glm_plate": tecp_model,
        "logistic_l2": log_model,
        "random_forest": rf_model,
        "xgboost": xgb_model,
    }

    # Coefficient table for interpretable baselines
    coef_rows = []
    for name, model, names in [
        ("tectonic_glm", tec_model, tec_names),
        ("tectonic_glm_plate", tecp_model, tecp_names),
    ]:
        est = model.estimator
        coefs = np.asarray(est.coef_).ravel()
        for feat, c in zip(names, coefs):
            coef_rows.append({
                "model": name, "feature": feat, "coefficient": float(c),
                "odds_ratio": float(np.exp(c)), "intercept": float(est.intercept_.ravel()[0]),
                "C": float(model.extras["C"]), "reference_cell": TECTONIC_REFERENCE,
            })
    pd.DataFrame(coef_rows).to_csv(TAB / "tectonic_glm_coefficients.csv", index=False)

    # ---------- score all splits + 2025-2026 slice, including locked 09 preds ----------
    pred09_map = {
        "location_logistic_09": "p_location_logistic",
        "logistic_l2_09": "p_logistic_l2",
        "decision_tree_09": "p_decision_tree",
        "random_forest_09": "p_random_forest",
        "xgboost_09": "p_xgboost",
    }
    pred09 = locked_preds.set_index("id")

    NEW_MODEL_ORDER = [
        "constant", "location_logistic", "tectonic_glm", "tectonic_glm_plate",
        "logistic_l2", "random_forest", "xgboost",
    ]
    REF09_ORDER = list(pred09_map.keys())

    rows = []
    cal_frames = []
    pred_parts = []
    stored_all = {}  # split -> {model: array aligned to split df}

    eval_frames = {**splits, "2025_2026": sup.loc[sup["slice_2025_2026"]].copy()}

    for split_name, df in eval_frames.items():
        p_c = np.full(len(df), p_const)
        stored = {"constant": p_c}
        stored["location_logistic"] = predict_p(loc_model, df)
        for name, model in models.items():
            stored[name] = predict_p(model, df)
        # locked 09, aligned by id
        missing = [i for i in df["id"].astype(str) if i not in pred09.index]
        if missing:
            raise RuntimeError(f"09 predictions missing ids in {split_name}: {missing[:5]}")
        aligned = pred09.loc[df["id"].astype(str)]
        if not np.array_equal(aligned["y"].to_numpy(), df["y"].to_numpy()):
            raise RuntimeError(f"09 prediction y mismatch in {split_name}")
        for alias, col in pred09_map.items():
            stored[alias] = aligned[col].to_numpy(dtype=float)

        p_loc = stored["location_logistic"]
        for name, p in stored.items():
            for region, mask_fn in SUBGROUPS.items():
                m = mask_fn(df)
                if int(m.sum()) == 0:
                    continue
                d = score_binary(
                    df.loc[m, "y"], p[m.to_numpy()], p_c[m.to_numpy()], p_loc[m.to_numpy()], name,
                )
                d["split"] = split_name
                d["region"] = region
                rows.append(d)
                if region == "union" and split_name in ("test", "holdout", "val", "2025_2026"):
                    cal = calibration_table(df.loc[m, "y"], p[m.to_numpy()], n_bins=10)
                    cal["model"] = name
                    cal["split"] = split_name
                    cal["region"] = region
                    cal_frames.append(cal)

        part = df[[
            "id", "split", "year", "y", "depth", "latitude", "longitude",
            "in_china_rectangle", "in_pacific", "in_overlap", "PB2002_plate",
            "dist_to_plate_boundary_km", "dist_bin", "region_group",
            "catalog_source", "slice_2025_2026",
        ]].copy()
        for name, p in stored.items():
            part[f"p_{name}"] = p
        pred_parts.append(part)
        stored_all[split_name] = stored

    metrics = pd.DataFrame(rows)
    front = [
        "split", "region", "model", "n", "n_middeep", "prevalence", "mean_predicted",
        "brier", "relll_vs_const", "relll_vs_location", "pr_auc", "roc_auc",
        "brier_skill_vs_const", "brier_skill_vs_location", "beats_both_baselines_brier_relll",
    ]
    metrics = metrics[front + [c for c in metrics.columns if c not in front]]
    metrics.to_csv(TAB / "metrics.csv", index=False)
    cal_df = pd.concat(cal_frames, ignore_index=True)
    cal_df.to_csv(TAB / "calibration_bins.csv", index=False)

    # Official union predictions (train/val/test/holdout only, no duplicated 2025 slice)
    preds = pd.concat([pred_parts[i] for i, k in enumerate(eval_frames) if k != "2025_2026"], ignore_index=True)
    preds.to_csv(TAB / "predictions_union.csv", index=False)
    preds.to_parquet(TAB / "predictions_union.parquet", index=False)

    # Re-score 09 models from saved predictions should match locked metrics
    rescored_09 = metrics[metrics["model"].isin(REF09_ORDER) & metrics["split"].isin(["train", "val", "test", "holdout"])].copy()
    # compare after stripping _09
    cmp09 = compare_locked_09(rescored_09, locked_metrics)
    (TAB / "locked_09_rescore_check.json").write_text(json.dumps({
        "rescore_vs_metrics_csv": cmp09,
        "quote_vs_metrics_json": quote_issues,
        "note": "Official 09 reference uses file values in metrics.json/csv. Quotes are rounded display of those files.",
    }, indent=2))

    # ---------- comparison vs 09 on official panels ----------
    def headline_row(mdf, split, region, model):
        """Return the single metrics row for a split, region, and model."""
        sub = mdf[(mdf.split == split) & (mdf.region == region) & (mdf.model == model)]
        if len(sub) != 1:
            raise RuntimeError(f"expected 1 row for {split}/{region}/{model}, got {len(sub)}")
        return sub.iloc[0]

    comparison_rows = []
    for split in ["test", "holdout", "val", "2025_2026"]:
        for region in ["union", "china_rectangle", "pacific"]:
            for model in NEW_MODEL_ORDER + REF09_ORDER:
                sub = metrics[(metrics.split == split) & (metrics.region == region) & (metrics.model == model)]
                if len(sub) != 1:
                    continue
                r = sub.iloc[0]
                rec = r.to_dict()
                # increment vs 09 counterpart if any
                counterpart = {
                    "location_logistic": "location_logistic_09",
                    "logistic_l2": "logistic_l2_09",
                    "random_forest": "random_forest_09",
                    "xgboost": "xgboost_09",
                }.get(model)
                if counterpart:
                    r09 = headline_row(metrics, split, region, counterpart)
                    rec["brier_09"] = float(r09["brier"])
                    rec["brier_minus_09"] = float(r["brier"] - r09["brier"])
                    rec["relll_minus_09"] = float(r["relll_vs_const"] - r09["relll_vs_const"])
                    rec["pr_auc_minus_09"] = float(r["pr_auc"] - r09["pr_auc"])
                    rec["improved_brier_vs_09"] = bool(r["brier"] < r09["brier"])
                    rec["improved_relll_vs_09"] = bool(r["relll_vs_const"] > r09["relll_vs_const"])
                comparison_rows.append(rec)
    comparison = pd.DataFrame(comparison_rows)
    comparison.to_csv(TAB / "comparison_vs_09.csv", index=False)

    # ---------- distance-bin observed vs predicted ----------
    bin_frames = []
    pred_models_for_bins = [
        "constant", "location_logistic", "tectonic_glm", "tectonic_glm_plate",
        "logistic_l2", "random_forest", "xgboost",
        "random_forest_09", "xgboost_09",
    ]
    region_defs = {
        "union": lambda d: pd.Series(True, index=d.index),
        "china_rectangle": lambda d: d["in_china_rectangle"].astype(bool),
        "pacific": lambda d: d["in_pacific"].astype(bool),
    }
    for split_name, df in eval_frames.items():
        stored = stored_all[split_name]
        for region, mask_fn in region_defs.items():
            m = mask_fn(df)
            sub = df.loc[m]
            cols = {mod: stored[mod][m.to_numpy()] for mod in pred_models_for_bins}
            bin_frames.append(dist_bin_obs_pred(sub, cols, split_name, region))
    # also 1965-2024 descriptive (train+val+test, excluding incomplete 2025-26 holdout years? 
    # "1965_2024" = year<=2024 in supervised union, includes part of holdout 2023-2024)
    m64 = sup["year"] <= 2024
    # Need predictions for all supervised rows: use official split predictions already in `preds`
    pred_by_id = preds.set_index("id")
    sub64 = sup.loc[m64].copy()
    for region, mask_fn in region_defs.items():
        m = mask_fn(sub64)
        s = sub64.loc[m]
        aligned = pred_by_id.loc[s["id"].astype(str)]
        cols = {mod: aligned[f"p_{mod}"].to_numpy() for mod in pred_models_for_bins}
        bin_frames.append(dist_bin_obs_pred(s, cols, "1965_2024_supervised", region))
    bins_df = pd.concat(bin_frames, ignore_index=True)
    bins_df.to_csv(TAB / "dist_bin_obs_pred.csv", index=False)

    # ---------- importance & PDP on official test ----------
    testdf = splits["test"]
    y_test = testdf["y"].to_numpy(dtype=int)
    imp_frames = []
    native_frames = []
    for name in ["random_forest", "xgboost", "logistic_l2"]:
        model = models[name]
        # ensure feature names populated
        _ = predict_p(model, testdf)
        imp_frames.append(grouped_permutation_importance(
            model, testdf, y_test, PERM_GROUPS, n_repeats=20, seed=SEED,
        ))
        nat = native_importance(model)
        if not nat.empty:
            native_frames.append(nat)
    importance = pd.concat(imp_frames, ignore_index=True)
    importance.to_csv(TAB / "permutation_importance_test.csv", index=False)
    if native_frames:
        native = pd.concat(native_frames, ignore_index=True)
        native_agg = aggregate_plate_importance(native)
        native.to_csv(TAB / "native_importance.csv", index=False)
        native_agg.to_csv(TAB / "native_importance_aggregated.csv", index=False)
    else:
        native_agg = pd.DataFrame()

    # also permutation on holdout as supplementary
    holddf = splits["holdout"]
    hold_imp = []
    for name in ["random_forest", "xgboost"]:
        hold_imp.append(grouped_permutation_importance(
            models[name], holddf, holddf["y"].to_numpy(dtype=int), PERM_GROUPS, n_repeats=20, seed=SEED,
        ))
    pd.concat(hold_imp, ignore_index=True).assign(split="holdout").to_csv(
        TAB / "permutation_importance_holdout.csv", index=False
    )

    grid = np.array([5, 15, 35, 75, 150, 250, 350, 450, 600, 800, 1200], dtype=float)
    pdp_frames = []
    # Use train+val background? Official analysis uses test events as the conditional sample,
    # plus a 1965-2024 descriptive sample. Test n is modest; also compute on all official
    # quality events (test+holdout) and on 1965-2024 supervised.
    backgrounds = {
        "test": testdf,
        "test_holdout": pd.concat([testdf, holddf], ignore_index=True),
        "1965_2024_supervised": sub64,
    }
    for bg_name, bg in backgrounds.items():
        masks = {
            "union": pd.Series(True, index=bg.index),
            "china_rectangle": bg["in_china_rectangle"].astype(bool),
            "pacific": bg["in_pacific"].astype(bool),
        }
        for name in ["tectonic_glm", "tectonic_glm_plate", "random_forest", "xgboost", "logistic_l2"]:
            part = distance_pdp_by_region(models[name], bg, grid, masks)
            part["background"] = bg_name
            pdp_frames.append(part)
    pdp_df = pd.concat(pdp_frames, ignore_index=True)
    pdp_df.to_csv(TAB / "pdp_distance.csv", index=False)

    # plate-level obs vs pred
    plate_rows = []
    for split_name, df in eval_frames.items():
        stored = stored_all[split_name]
        for region, mask_fn in region_defs.items():
            m = mask_fn(df)
            s = df.loc[m]
            for plate, g in s.groupby("PB2002_plate"):
                idx = g.index
                # boolean mask vs original df
                sel = m & (df["PB2002_plate"] == plate)
                rec = {
                    "split": split_name, "region": region, "PB2002_plate": plate,
                    "n": int(sel.sum()), "n_middeep": int(df.loc[sel, "y"].sum()),
                    "observed_rate": float(df.loc[sel, "y"].mean()) if sel.sum() else np.nan,
                }
                for mod in pred_models_for_bins:
                    rec[f"pred_{mod}"] = float(stored[mod][sel.to_numpy()].mean()) if sel.sum() else np.nan
                plate_rows.append(rec)
    pd.DataFrame(plate_rows).to_csv(TAB / "plate_obs_pred.csv", index=False)

    # ---------- figures ----------
    def get_metric(split, region, model, col):
        """Return one numeric metric for a split, region, and model."""
        return float(headline_row(metrics, split, region, model)[col])

    # Fig 1: metric comparison union test / holdout
    fig, axes = plt.subplots(2, 3, figsize=(13.2, 7.4))
    show_models = [
        "constant", "location_logistic", "tectonic_glm", "tectonic_glm_plate",
        "logistic_l2", "random_forest_09", "random_forest", "xgboost_09", "xgboost",
    ]
    metric_specs = [
        ("brier", "Brier（越低越好）", False),
        ("relll_vs_const", "相对对数似然（对常数，越高越好）", True),
        ("pr_auc", "PR-AUC（越高越好）", True),
    ]
    for row, split in enumerate(["test", "holdout"]):
        for col, (key, title, _higher) in enumerate(metric_specs):
            ax = axes[row, col]
            vals = [get_metric(split, "union", m, key) for m in show_models]
            colors = [COLORS.get(m, "#333333") for m in show_models]
            labels = [PRETTY[m] for m in show_models]
            ax.barh(range(len(show_models)), vals, color=colors, edgecolor="white")
            ax.set_yticks(range(len(show_models)))
            ax.set_yticklabels(labels if col == 0 else [""] * len(labels))
            ax.invert_yaxis()
            ax.set_title(f"{'并集检验集 2017–2022' if split=='test' else '并集后续检验 2023–2026'} · {title}", fontsize=10)
            for i, v in enumerate(vals):
                fmt = f"{v:.3f}" if key != "relll_vs_const" else f"{v:.1f}"
                ax.text(v, i, " " + fmt, va="center", ha="left", fontsize=8)
            ax.set_xlabel(key)
    fig.tight_layout()
    fig.savefig(FIG / "fig01_metrics_comparison.png")
    plt.close(fig)

    # Fig 2: calibration
    cal_models = ["location_logistic", "tectonic_glm", "tectonic_glm_plate", "logistic_l2",
                  "random_forest", "xgboost", "random_forest_09", "xgboost_09"]
    fig, axes = plt.subplots(1, 2, figsize=(11.4, 5.2), sharex=True, sharey=True)
    for ax, split in zip(axes, ["test", "holdout"]):
        ax.plot([0, 1], [0, 1], "--", color="#888888", lw=1, label="完全校准")
        for m in cal_models:
            sub = cal_df[(cal_df.split == split) & (cal_df.region == "union") & (cal_df.model == m)]
            if sub.empty:
                continue
            ax.plot(
                sub["mean_predicted"], sub["observed_frequency"],
                "o-", color=COLORS.get(m, "#333"), label=PRETTY[m], ms=5, lw=1.2,
            )
        ax.set_xlim(-0.02, 1.02)
        ax.set_ylim(-0.02, 1.02)
        ax.set_xlabel("平均预测概率")
        ax.set_ylabel("观测中深源频率")
        ax.set_title("并集检验集" if split == "test" else "并集后续检验")
        ax.set_aspect("equal", adjustable="box")
    axes[1].legend(loc="upper left", fontsize=8, frameon=True)
    fig.suptitle("校准图（分位数分箱）", y=1.02)
    fig.tight_layout()
    fig.savefig(FIG / "fig02_calibration.png")
    plt.close(fig)

    # Fig 3: distance-bin obs vs pred by region, official test and holdout
    fig, axes = plt.subplots(2, 2, figsize=(12.6, 8.0), sharex=True)
    plot_models = [
        ("observed_rate", "观测比例", "black", "o", 2.0),
        ("pred_tectonic_glm", PRETTY["tectonic_glm"], COLORS["tectonic_glm"], "s", 1.4),
        ("pred_tectonic_glm_plate", PRETTY["tectonic_glm_plate"], COLORS["tectonic_glm_plate"], "D", 1.2),
        ("pred_random_forest", PRETTY["random_forest"], COLORS["random_forest"], "^", 1.3),
        ("pred_xgboost", PRETTY["xgboost"], COLORS["xgboost"], "v", 1.3),
        ("pred_xgboost_09", PRETTY["xgboost_09"], COLORS["xgboost_09"], "x", 1.1),
    ]
    panel = [
        ("test", "china_rectangle", "检验集 · 中国矩形区"),
        ("test", "pacific", "检验集 · 太平洋板块"),
        ("holdout", "china_rectangle", "后续检验 · 中国矩形区"),
        ("holdout", "pacific", "后续检验 · 太平洋板块"),
    ]
    x = np.arange(len(DIST_LABELS))
    for ax, (split, region, title) in zip(axes.ravel(), panel):
        sub = bins_df[(bins_df.split == split) & (bins_df.region == region)].set_index("dist_bin").loc[DIST_LABELS]
        for col, lab, color, marker, lw in plot_models:
            ax.plot(x, sub[col].to_numpy(), marker=marker, color=color, label=lab, lw=lw, ms=6)
        # annotate n
        for i, (lab, n, npos) in enumerate(zip(DIST_LABELS, sub["n"], sub["n_middeep"])):
            ax.text(i, -0.08 if ax.get_ylim() else -0.05, f"n={int(n)}\n{int(npos)}深", ha="center", va="top", fontsize=7, color="#555")
        ax.set_xticks(x)
        ax.set_xticklabels(DIST_LABELS, rotation=20)
        ax.set_title(title)
        ax.set_ylabel("中深源比例")
        ax.set_ylim(-0.02, 1.0)
        ax.axvspan(4 - 0.5, 4 + 0.5, color="#F4A261", alpha=0.12, zorder=0)  # 200-500
    axes[0, 1].legend(loc="upper right", fontsize=8)
    fig.suptitle("分箱观测中深源比例与模型平均预测（竖带为 200–500 km）", y=1.01)
    fig.tight_layout()
    fig.savefig(FIG / "fig03_dist_bin_obs_pred.png")
    plt.close(fig)

    # Fig 3b: 1965-2024 descriptive pattern recovery (larger n)
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.8), sharey=True)
    for ax, region, title in zip(axes, ["china_rectangle", "pacific"], ["中国矩形区", "太平洋板块"]):
        sub = bins_df[(bins_df.split == "1965_2024_supervised") & (bins_df.region == region)].set_index("dist_bin").loc[DIST_LABELS]
        for col, lab, color, marker, lw in plot_models:
            ax.plot(x, sub[col].to_numpy(), marker=marker, color=color, label=lab, lw=lw, ms=6)
        for i, n in enumerate(sub["n"]):
            ax.text(i, 0.02, f"n={int(n)}", ha="center", fontsize=7, color="#555")
        ax.set_xticks(x)
        ax.set_xticklabels(DIST_LABELS, rotation=20)
        ax.set_title(title)
        ax.set_ylabel("中深源比例")
        ax.axvspan(4 - 0.5, 4 + 0.5, color="#F4A261", alpha=0.12, zorder=0)
        ax.set_ylim(-0.02, 0.75)
    axes[1].legend(loc="upper right", fontsize=8)
    fig.suptitle("1965–2024 监督并集（描述性，含训练期）：模型是否再现区域距离–深度图案", y=1.02)
    fig.tight_layout()
    fig.savefig(FIG / "fig04_dist_bin_1965_2024.png")
    plt.close(fig)

    # Fig 5: permutation importance on test
    fig, axes = plt.subplots(1, 2, figsize=(11.6, 4.8), sharex=False)
    feat_pretty = {
        "lat": "纬度",
        "lon_sin": "经度正弦",
        "lon_cos": "经度余弦",
        "in_china_rectangle": "中国矩形区标记",
        "in_pacific": "太平洋板块标记",
        "in_overlap": "交集标记",
        "dist_to_plate_boundary_km": "到板块边界距离",
        "PB2002_plate": "PB2002 板块归属",
    }
    for ax, model in zip(axes, ["random_forest", "xgboost"]):
        sub = importance[importance.model == model].sort_values("delta_brier_mean")
        ax.barh(
            [feat_pretty.get(f, f) for f in sub["feature"]],
            sub["delta_brier_mean"],
            xerr=sub["delta_brier_std"],
            color=COLORS[model], edgecolor="white",
        )
        ax.set_title(PRETTY[model])
        ax.set_xlabel("置换后 Brier 上升（检验集，20 次）")
    fig.suptitle("分组置换重要性（板块独热作为一组）", y=1.02)
    fig.tight_layout()
    fig.savefig(FIG / "fig05_permutation_importance.png")
    plt.close(fig)

    # Fig 6: PDP distance, test+holdout background
    fig, axes = plt.subplots(1, 2, figsize=(11.6, 4.8), sharey=True)
    pdp_sub = pdp_df[pdp_df.background == "test_holdout"]
    for ax, region, title in zip(axes, ["china_rectangle", "pacific"], ["中国矩形区事件为背景", "太平洋板块事件为背景"]):
        for m, ls in [
            ("tectonic_glm", "--"),
            ("tectonic_glm_plate", ":"),
            ("random_forest", "-"),
            ("xgboost", "-"),
        ]:
            s = pdp_sub[(pdp_sub.region == region) & (pdp_sub.model == m)]
            ax.plot(s["dist_km"], s["mean_predicted"], ls=ls, color=COLORS[m], label=PRETTY[m], lw=1.8)
        ax.axvspan(200, 500, color="#F4A261", alpha=0.12, zorder=0)
        ax.set_xlabel("到板块边界距离（km）")
        ax.set_ylabel("条件平均预测概率")
        ax.set_title(title)
        ax.set_xlim(0, 1250)
    axes[1].legend(loc="upper right", fontsize=8)
    fig.suptitle("距离的条件偏依赖（检验+后续检验事件，只改距离）", y=1.02)
    fig.tight_layout()
    fig.savefig(FIG / "fig06_pdp_distance.png")
    plt.close(fig)

    # Fig 7: plate observed vs predicted on test
    fig, ax = plt.subplots(figsize=(11.0, 5.0))
    pt = pd.read_csv(TAB / "plate_obs_pred.csv")
    sub = pt[(pt.split == "test") & (pt.region == "union")].sort_values("n", ascending=False)
    idx = np.arange(len(sub))
    width = 0.18
    ax.bar(idx - 2 * width, sub["observed_rate"], width, label="观测比例", color="black")
    ax.bar(idx - width, sub["pred_tectonic_glm"], width, label=PRETTY["tectonic_glm"], color=COLORS["tectonic_glm"])
    ax.bar(idx, sub["pred_tectonic_glm_plate"], width, label=PRETTY["tectonic_glm_plate"], color=COLORS["tectonic_glm_plate"])
    ax.bar(idx + width, sub["pred_random_forest"], width, label=PRETTY["random_forest"], color=COLORS["random_forest"])
    ax.bar(idx + 2 * width, sub["pred_xgboost"], width, label=PRETTY["xgboost"], color=COLORS["xgboost"])
    ax.set_xticks(idx)
    labels_p = [f"{p}\n(n={int(n)})" for p, n in zip(sub["PB2002_plate"], sub["n"])]
    ax.set_xticklabels(labels_p, fontsize=8)
    ax.set_ylabel("中深源比例")
    ax.set_title("并集检验集：各 PB2002 板块的观测比例与平均预测")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(FIG / "fig07_plate_obs_pred_test.png")
    plt.close(fig)

    # Fig 8: maps of test+holdout predictions
    th = pd.concat([
        testdf.assign(_split="test"),
        holddf.assign(_split="holdout"),
    ], ignore_index=True)
    th = th.merge(preds[["id", "p_xgboost", "p_random_forest", "p_tectonic_glm_plate"]], on="id", how="left")
    fig, axes = plt.subplots(1, 2, figsize=(12.6, 5.4))
    for ax, region, title, xlim in [
        (axes[0], "china_rectangle", "中国矩形区（检验+后续检验）", (68, 147)),
        (axes[1], "pacific", "太平洋板块（检验+后续检验）", None),
    ]:
        if region == "china_rectangle":
            s = th[th["in_china_rectangle"]]
        else:
            s = th[th["in_pacific"]]
        lon = np.asarray(s["longitude"], dtype=float)
        # wrap Pacific longitudes for a continuous view around the basin
        if region == "pacific":
            lon = np.where(lon < 0, lon + 360, lon)
        shallow = s["y"].to_numpy() == 0
        deep = ~shallow
        sc = ax.scatter(
            lon[shallow], s.loc[shallow, "latitude"], c=s.loc[shallow, "p_xgboost"],
            cmap="viridis", s=14, vmin=0, vmax=1, linewidths=0, alpha=0.85, zorder=2,
        )
        ax.scatter(
            lon[deep], s.loc[deep, "latitude"], c=s.loc[deep, "p_xgboost"],
            cmap="viridis", s=36, vmin=0, vmax=1, edgecolors="red", linewidths=0.7, zorder=3,
        )
        ax.set_title(title)
        ax.set_xlabel("经度")
        ax.set_ylabel("纬度")
        if xlim:
            ax.set_xlim(*xlim)
            ax.set_ylim(8, 62)
            # rectangle outline
            ax.plot([70, 145, 145, 70, 70], [10, 10, 60, 60, 10], color="#333", lw=0.8, ls="--")
        else:
            ax.set_ylim(-75, 70)
    cbar = fig.colorbar(sc, ax=axes, fraction=0.03, pad=0.02)
    cbar.set_label("XGBoost（+板块）预测概率")
    fig.suptitle("红圈为实际中深源（深度 ≥ 70 km），填充色为预测概率", y=1.02, fontsize=11)
    fig.savefig(FIG / "fig08_prediction_maps.png")
    plt.close(fig)

    # Fig 9: 2025-2026 consistency (small n)
    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.6), sharey=True)
    for ax, region, title in zip(axes, ["china_rectangle", "pacific"], ["中国矩形区", "太平洋板块"]):
        sub = bins_df[(bins_df.split == "2025_2026") & (bins_df.region == region)].set_index("dist_bin").reindex(DIST_LABELS)
        for col, lab, color, marker, lw in plot_models:
            ax.plot(x, sub[col].to_numpy(), marker=marker, color=color, label=lab, lw=lw, ms=6)
        for i, (n, npos) in enumerate(zip(sub["n"].fillna(0), sub["n_middeep"].fillna(0))):
            ax.text(i, 0.02, f"n={int(n)}", ha="center", fontsize=7, color="#555")
        ax.set_xticks(x)
        ax.set_xticklabels(DIST_LABELS, rotation=20)
        ax.set_title(title)
        ax.set_ylabel("中深源比例")
        ax.axvspan(4 - 0.5, 4 + 0.5, color="#F4A261", alpha=0.12, zorder=0)
        ax.set_ylim(-0.05, 1.05)
    axes[1].legend(loc="upper right", fontsize=8)
    fig.suptitle("2025–2026 一致性切片（样本小，2026 不完整；太平洋中深源很少）", y=1.02)
    fig.tight_layout()
    fig.savefig(FIG / "fig09_dist_bin_2025_2026.png")
    plt.close(fig)

    # ---------- save models (12 only) ----------
    joblib.dump(loc_model, MOD / "model_location_logistic.joblib")
    joblib.dump(tec_model, MOD / "model_tectonic_glm.joblib")
    joblib.dump(tecp_model, MOD / "model_tectonic_glm_plate.joblib")
    joblib.dump(log_model, MOD / "model_logistic_l2.joblib")
    joblib.dump(rf_model, MOD / "model_random_forest.joblib")
    joblib.dump(xgb_model, MOD / "model_xgboost.joblib")
    xgb_est.get_booster().save_model(MOD / "model_xgboost.json")
    joblib.dump(plate_enc, MOD / "plate_encoder.joblib")

    # ---------- official JSON ----------
    def pack_row(split, region, model):
        """Copy the headline metric fields from one metrics row."""
        r = headline_row(metrics, split, region, model)
        keep = [
            "n", "n_middeep", "prevalence", "mean_predicted", "brier",
            "relll_vs_const", "relll_vs_location", "pr_auc", "roc_auc",
            "brier_skill_vs_const", "brier_skill_vs_location",
            "beats_both_baselines_brier_relll",
        ]
        return {k: (None if pd.isna(r[k]) else (bool(r[k]) if k.startswith("beats") else float(r[k]) if k not in {"n", "n_middeep"} else int(r[k]))) for k in keep}

    def pack_panel(split, region):
        """Pack headline rows for every model present in one split and region."""
        out = {}
        for m in NEW_MODEL_ORDER + REF09_ORDER:
            sub = metrics[(metrics.split == split) & (metrics.region == region) & (metrics.model == m)]
            if len(sub) == 1:
                out[m] = pack_row(split, region, m)
        return out

    # Increments for official union
    def increment(split, new_m, old_m):
        """Compare one new union model with its locked 09 counterpart."""
        a = headline_row(metrics, split, "union", new_m)
        b = headline_row(metrics, split, "union", old_m)
        return {
            "brier_new": float(a["brier"]),
            "brier_09": float(b["brier"]),
            "brier_minus_09": float(a["brier"] - b["brier"]),
            "relll_new": float(a["relll_vs_const"]),
            "relll_09": float(b["relll_vs_const"]),
            "relll_minus_09": float(a["relll_vs_const"] - b["relll_vs_const"]),
            "pr_auc_new": float(a["pr_auc"]),
            "pr_auc_09": float(b["pr_auc"]),
            "pr_auc_minus_09": float(a["pr_auc"] - b["pr_auc"]),
            "skill_new": float(a["brier_skill_vs_const"]),
            "skill_09": float(b["brier_skill_vs_const"]),
            "improved_brier": bool(a["brier"] < b["brier"]),
            "improved_relll": bool(a["relll_vs_const"] > b["relll_vs_const"]),
        }

    # Pattern recovery checks on 1965-2024 and official test
    def pattern_check(split, model_col):
        """Record observed and predicted mid/deep rates by distance bin."""
        ch = bins_df[(bins_df.split == split) & (bins_df.region == "china_rectangle")].set_index("dist_bin")
        pa = bins_df[(bins_df.split == split) & (bins_df.region == "pacific")].set_index("dist_bin")
        # rectangle peak at 200-500 among observed and predicted
        ch_obs = ch["observed_rate"].to_dict()
        ch_pr = ch[model_col].to_dict()
        pa_obs = pa["observed_rate"].to_dict()
        pa_pr = pa[model_col].to_dict()
        ch_peak_obs = max(ch_obs, key=ch_obs.get) if ch_obs else None
        ch_peak_pred = max(ch_pr, key=lambda k: -np.inf if pd.isna(ch_pr[k]) else ch_pr[k])
        return {
            "china_obs_rates": {k: (None if pd.isna(v) else float(v)) for k, v in ch_obs.items()},
            "china_pred_rates": {k: (None if pd.isna(v) else float(v)) for k, v in ch_pr.items()},
            "pacific_obs_rates": {k: (None if pd.isna(v) else float(v)) for k, v in pa_obs.items()},
            "pacific_pred_rates": {k: (None if pd.isna(v) else float(v)) for k, v in pa_pr.items()},
            "china_obs_peak_bin": ch_peak_obs,
            "china_pred_peak_bin": ch_peak_pred,
            "china_peak_is_200_500_obs": ch_peak_obs == "200-500",
            "china_peak_is_200_500_pred": ch_peak_pred == "200-500",
            "pacific_gt200_obs_rate": float(pa.loc[["200-500", ">500"], "n_middeep"].sum() / pa.loc[["200-500", ">500"], "n"].sum())
            if pa.loc[["200-500", ">500"], "n"].sum() else None,
            "pacific_gt200_pred_mean": float(
                np.average(
                    pa.loc[["200-500", ">500"], model_col].to_numpy(),
                    weights=pa.loc[["200-500", ">500"], "n"].to_numpy(),
                )
            ) if pa.loc[["200-500", ">500"], "n"].sum() else None,
            "pacific_gt200_n": int(pa.loc[["200-500", ">500"], "n"].sum()),
            "pacific_gt200_n_middeep": int(pa.loc[["200-500", ">500"], "n_middeep"].sum()),
        }

    pattern = {}
    for split in ["test", "holdout", "2025_2026", "1965_2024_supervised"]:
        pattern[split] = {
            m: pattern_check(split, f"pred_{m}")
            for m in ["tectonic_glm", "tectonic_glm_plate", "logistic_l2", "random_forest", "xgboost", "xgboost_09"]
        }

    checksums_after = snapshot_dir(SRC09)
    unchanged_09 = checksums_before == checksums_after

    chosen = {
        "location_logistic": {"C": loc_best["C"]},
        "tectonic_glm": {
            "C": tec_best["C"], "class_weight": "none", "scaled": False,
            "features": "dist_bin × region_group",
            "bins": DIST_LABELS, "bin_edges": DIST_EDGES,
            "bin_rule": "pd.cut right=True, include_lowest=True, edges [0,25,50,100,200,500,20000] (same as 11_event_character)",
            "reference_cell": TECTONIC_REFERENCE,
            "region_coding": "overlap, else pacific_only, else china_only",
        },
        "tectonic_glm_plate": {
            "C": tecp_best["C"], "class_weight": "none", "scaled": False,
            "features": "dist_bin × region_group + PB2002_plate (drop Pacific)",
            "reference_cell": TECTONIC_REFERENCE,
        },
        "logistic_l2": {"C": log_best["C"], "class_weight": "none", "features": "FULL_FEATURES + PB2002_plate one-hot"},
        "logistic_l2_balanced_sensitivity": {"C": log_bal_best["C"], "val_brier": float(log_bal_best["brier"])},
        "random_forest": {
            "n_estimators": int(rf_best["n_estimators"]),
            "max_depth": int(rf_best["max_depth"]),
            "min_samples_leaf": int(rf_best["min_samples_leaf"]),
        },
        "xgboost": {
            "max_depth": int(xgb_best_full["max_depth"]),
            "learning_rate": float(xgb_best_full["learning_rate"]),
            "min_child_weight": int(xgb_best_full["min_child_weight"]),
            "reg_lambda": float(xgb_best_full["reg_lambda"]),
            "n_estimators_used": int(xgb_best_full["n_estimators_used"]),
            "early_stopping_rounds": 30,
            "val_note": "Early stopping uses official val, so XGB val scores are slightly optimistic and are not official quality.",
        },
    }

    official = {
        "role": "event-level mid/deep classification with PB2002 plate; not occurrence-rate forecasting",
        "seed": SEED,
        "train_prevalence": p_const,
        "n_train": int(len(splits["train"])),
        "features_09": list(FULL_FEATURES),
        "features_12": list(FULL_FEATURES) + ["PB2002_plate (one-hot, 11 plates, no grouping)"],
        "location_features": list(LOCATION_FEATURES),
        "class_weight": "none (official); balanced logistic kept only as sensitivity",
        "selection": "minimize val Brier, ties broken by val mean log-loss",
        "plate_grouping": plate_grouping_note,
        "distance_bins": {
            "labels": DIST_LABELS,
            "edges": DIST_EDGES,
            "rule": "same as 11_event_character: right-closed, include_lowest=True",
        },
        "chosen": chosen,
        "grids": {
            "logistic_C": LOGISTIC_C_GRID,
            "rf": RF_GRID,
            "xgb": XGB_GRID,
            "note": "Same modest grids as 09. Not expanded except that full models now include plate dummies.",
        },
        "headline_union": {
            "test": pack_panel("test", "union"),
            "holdout": pack_panel("holdout", "union"),
            "val_not_official_for_xgb": pack_panel("val", "union"),
            "slice_2025_2026": pack_panel("2025_2026", "union"),
        },
        "headline_china_rectangle": {
            "test": pack_panel("test", "china_rectangle"),
            "holdout": pack_panel("holdout", "pacific") and pack_panel("holdout", "china_rectangle"),
        },
        "headline_pacific": {
            "test": pack_panel("test", "pacific"),
            "holdout": pack_panel("holdout", "pacific"),
        },
        "increment_vs_09_union": {
            "test": {m: increment("test", m, m + "_09") for m in ["location_logistic", "logistic_l2", "random_forest", "xgboost"]},
            "holdout": {m: increment("holdout", m, m + "_09") for m in ["location_logistic", "logistic_l2", "random_forest", "xgboost"]},
        },
        "pattern_recovery": pattern,
        "locked_09_file_headlines": {
            "test_constant_brier": locked_metrics_json["headline_union"]["test"]["constant"]["brier"],
            "test_location_logistic_brier": locked_metrics_json["headline_union"]["test"]["location_logistic"]["brier"],
            "test_random_forest": locked_metrics_json["headline_union"]["test"]["random_forest"],
            "test_xgboost": locked_metrics_json["headline_union"]["test"]["xgboost"],
            "holdout_xgboost": locked_metrics_json["headline_union"]["holdout"]["xgboost"],
        },
        "locked_09_rescore_ok": cmp09["ok"],
        "quote_vs_file_disagreements": quote_issues,
        "year_2026_incomplete": True,
        "holdout_window": "[2023-01-01, 2026-11-26T07:43:30Z]",
        "slice_2025_2026_note": "Consistency slice aligned with 11_event_character; official mid/deep holdout remains 2023–2026.",
        "source_09_unchanged": unchanged_09,
        "n_09_files_snapshotted": len(checksums_before),
    }
    # fix the accidental `and` typo in headline_china holdout — I already assigned pack_panel correctly
    # wait, I wrote: "holdout": pack_panel("holdout", "pacific") and pack_panel("holdout", "china_rectangle")
    # that's a bug - the `and` would return the china panel only if pacific is truthy (it is).
    # Actually both are non-empty dicts so `and` returns the second. So holdout is china, but I lost pacific... 
    # pacific is in headline_pacific. And I overwrote meaning. Let me fix after writing? I'll fix officially:
    official["headline_china_rectangle"]["holdout"] = pack_panel("holdout", "china_rectangle")
    official["headline_china_rectangle"]["slice_2025_2026"] = pack_panel("2025_2026", "china_rectangle")
    official["headline_pacific"]["slice_2025_2026"] = pack_panel("2025_2026", "pacific")

    (TAB / "metrics.json").write_text(json.dumps(official, indent=2, ensure_ascii=False))
    (TAB / "chosen_hyperparams.json").write_text(json.dumps(chosen, indent=2, ensure_ascii=False, default=str))

    pd.DataFrame(loc_rows).assign(stage="val_grid").to_csv(TAB / "val_grid_location_logistic.csv", index=False)
    pd.DataFrame(tec_rows).assign(stage="val_grid").to_csv(TAB / "val_grid_tectonic_glm.csv", index=False)
    pd.DataFrame(tecp_rows).assign(stage="val_grid").to_csv(TAB / "val_grid_tectonic_glm_plate.csv", index=False)
    pd.DataFrame(log_rows).assign(stage="val_grid").to_csv(TAB / "val_grid_logistic_l2.csv", index=False)
    pd.DataFrame(log_bal_rows).assign(stage="val_grid_sensitivity").to_csv(TAB / "val_grid_logistic_l2_balanced.csv", index=False)
    pd.DataFrame(rf_rows).assign(stage="val_grid").to_csv(TAB / "val_grid_random_forest.csv", index=False)
    pd.DataFrame(grid_to_plain(xgb_rows)).assign(stage="val_grid").to_csv(TAB / "val_grid_xgboost.csv", index=False)

    # Console official summary (for the log)
    print("verification ok:", ver["ok"], "09 unchanged:", unchanged_09, "09 rescore ok:", cmp09["ok"])
    print("plate grouping:", plate_grouping_note)
    print("chosen:", json.dumps(chosen, default=str))
    cols = ["split", "model", "n", "n_middeep", "brier", "relll_vs_const", "pr_auc", "brier_skill_vs_const"]
    show = metrics[(metrics.region == "union") & (metrics.split.isin(["test", "holdout"]))
                   & (metrics.model.isin(NEW_MODEL_ORDER + ["random_forest_09", "xgboost_09", "logistic_l2_09"]))]
    print("\nUNION official panels:")
    print(show[cols].sort_values(["split", "brier"]).to_string(index=False))
    print("\nIncrements vs 09 (union):")
    print(json.dumps(official["increment_vs_09_union"], indent=2))
    print("saved artifacts under", ROOT)


if __name__ == "__main__":
    main()
