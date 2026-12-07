#!/usr/bin/env python3
"""Run the locked event-level characterization analysis and write tables/figures."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

sys.path.insert(0, str(Path(__file__).resolve().parent))
from event_character_lib import (
    BOUNDARY_META_PATH,
    CHINA_RECT,
    DEPTH_MIDDEEP_KM,
    DM,
    FIGURES,
    HOLDOUT_END,
    LOCKED,
    MC_PRIMARY,
    MIDDEEP_ML_QUOTE,
    N_BOOT,
    PB2002_BOUNDARIES,
    REGION_SPECS,
    SEED,
    TABLES,
    aki_utsu_b,
    b_stability_table,
    bootstrap_difference,
    bootstrap_region_stats,
    cumulative_gr,
    describe_region,
    gr_least_squares,
    load_union_events,
    middeep_rate_by_distance,
    proportion_test,
    region_mask,
    spears,
    time_slices,
    two_sample_tests,
)

COLORS = {
    "china_rectangle": "#2C5F8A",
    "pacific": "#C44E3A",
    "overlap": "#2A9D8F",
    "union": "#5C5C5C",
    "china_only": "#4C7EA8",
    "pacific_only": "#D17162",
    "middeep": "#6B3FA0",
    "shallow": "#B8A48A",
}
LABELS = {k: lab for k, lab, _ in REGION_SPECS}


def setup_style() -> None:
    """Set the matplotlib and seaborn defaults used by these figures."""
    plt.rcParams.update(
        {
            "font.family": ["Noto Sans CJK SC", "Noto Sans CJK JP", "DejaVu Sans"],
            "axes.unicode_minus": False,
            "figure.dpi": 140,
            "savefig.dpi": 200,
            "savefig.bbox": "tight",
            "savefig.facecolor": "white",
            "axes.facecolor": "white",
            "axes.grid": True,
            "grid.alpha": 0.28,
            "grid.linestyle": "--",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "font.size": 11,
            "axes.titlesize": 13,
            "axes.labelsize": 11,
            "legend.fontsize": 9,
            "figure.titlesize": 14,
        }
    )
    sns.set_style("whitegrid")
    # Re-apply CJK after seaborn
    plt.rcParams["font.family"] = ["Noto Sans CJK SC", "Noto Sans CJK JP", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False


def json_ready(obj):
    """Convert numpy and pandas values to objects the JSON writer can store."""
    if isinstance(obj, dict):
        return {str(k): json_ready(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_ready(v) for v in obj]
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        x = float(obj)
        return None if not np.isfinite(x) else x
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()
    return obj


def write_json(path: Path, obj) -> None:
    """Write obj as UTF-8 JSON after converting numpy and pandas values."""
    path.write_text(json.dumps(json_ready(obj), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def flatten_boot(period: str, region: str, boot: dict) -> dict:
    """Flatten one region's bootstrap pack into a single table row."""
    row = {"period": period, "region": region, "n": boot.get("n"), "n_boot": boot.get("n_boot"), "seed": boot.get("seed")}
    for key in ["mag_median", "depth_median", "dist_median", "middeep_rate", "b_mle"]:
        pack = boot.get(key, {})
        row[f"{key}"] = pack.get("point")
        row[f"{key}_ci95_lo"] = pack.get("ci95_lo")
        row[f"{key}_ci95_hi"] = pack.get("ci95_hi")
    analytic = boot.get("b_mle_analytic", {})
    row["b_mle_uncorrected"] = analytic.get("b_mle_uncorrected")
    row["b_se_shi_bolt"] = analytic.get("se_shi_bolt")
    row["b_a_mle"] = analytic.get("a_mle")
    row["mean_mag"] = analytic.get("mean_mag")
    return row


def build_tables(main: pd.DataFrame, hold: pd.DataFrame, verification: dict) -> dict:
    """Compute the event-level summary tables and write them under tables/.

    Args:
        main: Locked 1965–2024 union events.
        hold: Locked 2025–2026 union events.
        verification: Catalog check report from the library.

    Returns:
        The in-memory tables used by the figure functions.
    """
    TABLES.mkdir(parents=True, exist_ok=True)
    write_json(TABLES / "catalog_verification.json", verification)

    desc_rows = []
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for key, label, _ in REGION_SPECS:
            desc_rows.append(describe_region(df, key, label, period))
    desc_df = pd.DataFrame(desc_rows)
    # plates column is a dict; keep a slim csv without it and a json with it
    plate_map = {f"{r.period}|{r.region}": r.plates for r in desc_df.itertuples()}
    desc_csv = desc_df.drop(columns=["plates"])
    desc_csv.to_csv(TABLES / "descriptive_summaries.csv", index=False)
    write_json(TABLES / "plate_composition.json", plate_map)
    write_json(TABLES / "descriptive_summaries.json", desc_rows)

    boot_rows = []
    boot_store = {}
    # Skip bootstrap CI for n=1 overlap in holdout (still record point estimates)
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for key, label, _ in REGION_SPECS:
            sub = df.loc[region_mask(df, key)]
            if len(sub) < 5:
                est = {
                    "period": period,
                    "region": key,
                    "n": int(len(sub)),
                    "n_boot": 0,
                    "seed": SEED,
                    "note": "n too small for bootstrap CI",
                    "mag_median": float(sub["mag"].median()) if len(sub) else np.nan,
                    "depth_median": float(sub["depth"].median()) if len(sub) else np.nan,
                    "dist_median": float(sub["dist_to_plate_boundary_km"].median()) if len(sub) else np.nan,
                    "middeep_rate": float((sub["depth"] >= DEPTH_MIDDEEP_KM).mean()) if len(sub) else np.nan,
                    "b_mle": aki_utsu_b(sub["mag"].to_numpy())["b_mle"] if len(sub) else np.nan,
                }
                boot_rows.append(est)
                boot_store[f"{period}|{key}"] = est
                continue
            boot = bootstrap_region_stats(sub, n_boot=N_BOOT, seed=SEED)
            boot_store[f"{period}|{key}"] = boot
            boot_rows.append(flatten_boot(period, key, boot))
    boot_df = pd.DataFrame(boot_rows)
    boot_df.to_csv(TABLES / "bootstrap_cis.csv", index=False)
    write_json(TABLES / "bootstrap_cis.json", boot_store)

    # GR table at Mc=5.5 and stability
    gr_rows = []
    stab_frames = []
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for key, label, _ in REGION_SPECS:
            sub = df.loc[region_mask(df, key)]
            mle = aki_utsu_b(sub["mag"].to_numpy())
            ls = gr_least_squares(sub["mag"].to_numpy())
            row = {"period": period, "region": key, "region_label": label, **mle}
            row.update({f"ls_{k}": v for k, v in ls.items()})
            # attach bootstrap CI if present
            bpack = boot_store.get(f"{period}|{key}", {})
            if "b_mle" in bpack and isinstance(bpack["b_mle"], dict):
                row["b_mle_ci95_lo"] = bpack["b_mle"]["ci95_lo"]
                row["b_mle_ci95_hi"] = bpack["b_mle"]["ci95_hi"]
            else:
                row["b_mle_ci95_lo"] = np.nan
                row["b_mle_ci95_hi"] = np.nan
            gr_rows.append(row)
            stab = b_stability_table(sub["mag"].to_numpy())
            stab.insert(0, "region_label", label)
            stab.insert(0, "region", key)
            stab.insert(0, "period", period)
            stab_frames.append(stab)
    gr_df = pd.DataFrame(gr_rows)
    gr_df.to_csv(TABLES / "gutenberg_richter.csv", index=False)
    pd.concat(stab_frames, ignore_index=True).to_csv(TABLES / "b_value_vs_mc.csv", index=False)

    # Tests: exclusive groups as primary; inclusive as sensitivity
    test_rows = []
    diff_store = {}
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for mode, ka, kb, note in [
            ("exclusive", "china_only", "pacific_only", "primary: mutually exclusive samples; overlap excluded"),
            ("inclusive", "china_rectangle", "pacific", "sensitivity: overlap counted in both regions"),
        ]:
            a = df.loc[region_mask(df, ka)]
            b = df.loc[region_mask(df, kb)]
            if min(len(a), len(b)) < 5:
                test_rows.append(
                    {
                        "period": period,
                        "mode": mode,
                        "note": note + "; n too small for formal tests",
                        "n_china": len(a),
                        "n_pacific": len(b),
                    }
                )
                continue
            for var, col in [
                ("depth", "depth"),
                ("dist_to_plate_boundary_km", "dist_to_plate_boundary_km"),
                ("mag", "mag"),
            ]:
                res = two_sample_tests(a[col].to_numpy(), b[col].to_numpy(), var)
                res.update({"period": period, "mode": mode, "note": note, "sample_a": ka, "sample_b": kb})
                test_rows.append(res)
            mid_a = int((a["depth"] >= DEPTH_MIDDEEP_KM).sum())
            mid_b = int((b["depth"] >= DEPTH_MIDDEEP_KM).sum())
            pr = proportion_test(mid_a, len(a), mid_b, len(b))
            pr.update(
                {
                    "period": period,
                    "mode": mode,
                    "note": note,
                    "variable": "middeep_rate",
                    "sample_a": ka,
                    "sample_b": kb,
                }
            )
            test_rows.append(pr)
            diffs = bootstrap_difference(a, b, n_boot=N_BOOT, seed=SEED)
            diffs.update({"period": period, "mode": mode, "note": note})
            diff_store[f"{period}|{mode}"] = diffs
    tests_df = pd.DataFrame(test_rows)
    tests_df.to_csv(TABLES / "two_sample_tests.csv", index=False)
    write_json(TABLES / "bootstrap_differences.json", diff_store)
    # slim difference table
    diff_rows = []
    for key, d in diff_store.items():
        for stat in [
            "mag_median_china_minus_pacific",
            "depth_median_china_minus_pacific",
            "dist_median_china_minus_pacific",
            "middeep_rate_china_minus_pacific",
            "b_mle_china_minus_pacific",
        ]:
            pack = d[stat]
            diff_rows.append(
                {
                    "key": key,
                    "period": d["period"],
                    "mode": d["mode"],
                    "stat": stat,
                    "point": pack["point"],
                    "ci95_lo": pack["ci95_lo"],
                    "ci95_hi": pack["ci95_hi"],
                    "ci_excludes_zero": pack["ci_excludes_zero"],
                    "n_china": d["n_china"],
                    "n_pacific": d["n_pacific"],
                }
            )
    pd.DataFrame(diff_rows).to_csv(TABLES / "bootstrap_differences.csv", index=False)

    # Distance bins
    bin_rows = []
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for key, label, _ in REGION_SPECS:
            if key in {"overlap"} and period == "2025_2026":
                continue
            tab = middeep_rate_by_distance(df.loc[region_mask(df, key)])
            tab.insert(0, "region_label", label)
            tab.insert(0, "region", key)
            tab.insert(0, "period", period)
            bin_rows.append(tab)
    pd.concat(bin_rows, ignore_index=True).to_csv(TABLES / "middeep_rate_by_distance.csv", index=False)

    # Depth-distance association
    corr_rows = []
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for key, label, _ in REGION_SPECS:
            sub = df.loc[region_mask(df, key)]
            c = spears(sub)
            c.update({"period": period, "region": key, "region_label": label})
            corr_rows.append(c)
    pd.DataFrame(corr_rows).to_csv(TABLES / "depth_distance_correlation.csv", index=False)

    # Time-slice consistency inside 1965-2024
    slice_rows = []
    for slice_name, mask in time_slices(main).items():
        subp = main.loc[mask]
        for key, label, _ in REGION_SPECS:
            row = describe_region(subp, key, label, slice_name)
            mle = aki_utsu_b(subp.loc[region_mask(subp, key), "mag"].to_numpy())
            row["b_mle"] = mle["b_mle"]
            row["b_n"] = mle["n"]
            row["b_se_shi_bolt"] = mle["se_shi_bolt"]
            slice_rows.append(row)
    pd.DataFrame(slice_rows).drop(columns=["plates"]).to_csv(TABLES / "time_slice_summaries.csv", index=False)

    # Negative depth disclosure
    neg = main.loc[main["depth"] < 0, ["id", "time_utc", "year", "latitude", "longitude", "depth", "mag", "place", "in_china_rectangle", "in_pacific", "dist_to_plate_boundary_km"]]
    neg.to_csv(TABLES / "negative_depth_events.csv", index=False)

    # Overlap events list (small n)
    ov = pd.concat(
        [
            main.loc[main["in_overlap"]].assign(period="1965_2024"),
            hold.loc[hold["in_overlap"]].assign(period="2025_2026"),
        ],
        ignore_index=True,
    )
    ov_cols = [
        "period",
        "id",
        "time_utc",
        "year",
        "latitude",
        "longitude",
        "depth",
        "mag",
        "place",
        "PB2002_plate",
        "dist_to_plate_boundary_km",
    ]
    ov[ov_cols].to_csv(TABLES / "overlap_events.csv", index=False)

    write_json(TABLES / "middeep_ml_quote.json", MIDDEEP_ML_QUOTE)

    # Directional consistency 2025-2026 vs 1965-2024 (inclusive point estimates)
    def direction_row(stat_key, main_a, main_b, hold_a, hold_b, higher="china"):
        """Compare the sign of a China-minus-Pacific difference in the two periods."""
        d_main = main_a - main_b
        d_hold = hold_a - hold_b
        same = np.sign(d_main) == np.sign(d_hold) and d_main != 0 and d_hold != 0
        return {
            "stat": stat_key,
            "main_china": main_a,
            "main_pacific": main_b,
            "main_diff_china_minus_pacific": d_main,
            "hold_china": hold_a,
            "hold_pacific": hold_b,
            "hold_diff_china_minus_pacific": d_hold,
            "same_sign": bool(same),
        }

    cons = [
        direction_row(
            "mag_median",
            float(main.loc[main.in_china_rectangle, "mag"].median()),
            float(main.loc[main.in_pacific, "mag"].median()),
            float(hold.loc[hold.in_china_rectangle, "mag"].median()),
            float(hold.loc[hold.in_pacific, "mag"].median()),
        ),
        direction_row(
            "depth_median",
            float(main.loc[main.in_china_rectangle, "depth"].median()),
            float(main.loc[main.in_pacific, "depth"].median()),
            float(hold.loc[hold.in_china_rectangle, "depth"].median()),
            float(hold.loc[hold.in_pacific, "depth"].median()),
        ),
        direction_row(
            "dist_median_km",
            float(main.loc[main.in_china_rectangle, "dist_to_plate_boundary_km"].median()),
            float(main.loc[main.in_pacific, "dist_to_plate_boundary_km"].median()),
            float(hold.loc[hold.in_china_rectangle, "dist_to_plate_boundary_km"].median()),
            float(hold.loc[hold.in_pacific, "dist_to_plate_boundary_km"].median()),
        ),
        direction_row(
            "middeep_rate",
            float((main.loc[main.in_china_rectangle, "depth"] >= DEPTH_MIDDEEP_KM).mean()),
            float((main.loc[main.in_pacific, "depth"] >= DEPTH_MIDDEEP_KM).mean()),
            float((hold.loc[hold.in_china_rectangle, "depth"] >= DEPTH_MIDDEEP_KM).mean()),
            float((hold.loc[hold.in_pacific, "depth"] >= DEPTH_MIDDEEP_KM).mean()),
        ),
        direction_row(
            "b_mle_Mc55",
            aki_utsu_b(main.loc[main.in_china_rectangle, "mag"].to_numpy())["b_mle"],
            aki_utsu_b(main.loc[main.in_pacific, "mag"].to_numpy())["b_mle"],
            aki_utsu_b(hold.loc[hold.in_china_rectangle, "mag"].to_numpy())["b_mle"],
            aki_utsu_b(hold.loc[hold.in_pacific, "mag"].to_numpy())["b_mle"],
        ),
    ]
    pd.DataFrame(cons).to_csv(TABLES / "holdout_directional_consistency.csv", index=False)
    write_json(TABLES / "holdout_directional_consistency.json", cons)

    # Catalog default-depth flags (10 km and 33 km are common USGS/ISC placeholders)
    flag_rows = []
    for period, df in [("1965_2024", main), ("2025_2026", hold)]:
        for key, label, _ in REGION_SPECS:
            sub = df.loc[region_mask(df, key)]
            if len(sub) == 0:
                continue
            n10 = int((sub["depth"] == 10).sum())
            n33 = int((sub["depth"] == 33).sum())
            n35 = int((sub["depth"] == 35).sum())
            mid = sub["depth"] >= DEPTH_MIDDEEP_KM
            not10 = sub[sub["depth"] != 10]
            flag_rows.append(
                {
                    "period": period,
                    "region": key,
                    "n": int(len(sub)),
                    "n_depth_eq_10": n10,
                    "frac_depth_eq_10": n10 / len(sub),
                    "n_depth_eq_33": n33,
                    "frac_depth_eq_33": n33 / len(sub),
                    "n_depth_eq_35": n35,
                    "frac_depth_eq_35": n35 / len(sub),
                    "depth_median_all": float(sub["depth"].median()),
                    "depth_median_excluding_exact_10": float(not10["depth"].median()) if len(not10) else float("nan"),
                    "middeep_rate": float(mid.mean()),
                }
            )
    pd.DataFrame(flag_rows).to_csv(TABLES / "default_depth_flags.csv", index=False)

    return {
        "descriptive": desc_df,
        "bootstrap": boot_store,
        "gr": gr_df,
        "tests": tests_df,
        "diffs": diff_store,
        "consistency": cons,
    }


def _errorbar_ci(ax, x, point, lo, hi, color, label=None, fmt="o"):
    """Draw one point with an asymmetric percentile-interval error bar."""
    yerr = np.array([[point - lo], [hi - point]]) if np.isfinite(lo) and np.isfinite(hi) else None
    ax.errorbar([x], [point], yerr=yerr, fmt=fmt, color=color, capsize=4, markersize=8, label=label, zorder=3)


def fig01_boxplots(main: pd.DataFrame) -> None:
    """Save regional boxplots of magnitude, depth, and boundary distance."""
    order = ["china_rectangle", "pacific", "overlap", "union"]
    labels = [LABELS[k] for k in order]
    fig, axes = plt.subplots(1, 3, figsize=(12.2, 4.4))
    frames = []
    for k in order:
        sub = main.loc[region_mask(main, k), ["mag", "depth", "dist_to_plate_boundary_km"]].copy()
        sub["region"] = LABELS[k]
        frames.append(sub)
    plot_df = pd.concat(frames, ignore_index=True)
    palette = {LABELS[k]: COLORS[k] for k in order}
    specs = [
        ("mag", "震级 M", (5.4, 9.3)),
        ("depth", "深度（km）", None),
        ("dist_to_plate_boundary_km", "到板块边界距离（km）", None),
    ]
    for ax, (col, ylab, ylim) in zip(axes, specs):
        showfliers = col != "depth"
        sns.boxplot(
            data=plot_df,
            x="region",
            y=col,
            hue="region",
            order=labels,
            palette=palette,
            ax=ax,
            fliersize=2,
            linewidth=0.8,
            legend=False,
            showfliers=showfliers,
        )
        ax.set_xlabel("")
        ax.set_ylabel(ylab)
        if col == "dist_to_plate_boundary_km":
            ax.set_yscale("log")
            ax.set_ylim(0.8, 4000)
        if col == "depth":
            ax.axhline(DEPTH_MIDDEEP_KM, color="#6B3FA0", ls=":", lw=1)
            ax.set_ylim(0, 85)
            ax.text(3.55, 70, "70 km", va="bottom", ha="right", fontsize=8, color="#6B3FA0")
        if ylim:
            ax.set_ylim(*ylim)
        ax.tick_params(axis="x", rotation=15)
    fig.suptitle("1965–2024 并集事件：分区震级、深度与边界距离", y=1.04)
    fig.text(0.5, -0.02, "深度箱线只显示主体分布（0–80 km），未绘中深源离群点；完整深度结构见图 2、图 6。", ha="center", fontsize=8, color="#444")
    fig.tight_layout()
    fig.savefig(FIGURES / "fig01_region_boxplots.png")
    plt.close(fig)


def fig02_ecdf(main: pd.DataFrame) -> None:
    """Save empirical distribution functions of depth and boundary distance."""
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 4.4))
    for key, label in [("china_rectangle", "中国矩形区"), ("pacific", "太平洋板块"), ("overlap", "交集")]:
        sub = main.loc[region_mask(main, key)]
        color = COLORS[key]
        for ax, col in zip(axes, ["depth", "dist_to_plate_boundary_km"]):
            x = np.sort(sub[col].to_numpy(float))
            y = np.arange(1, len(x) + 1) / len(x)
            ax.plot(x, y, color=color, lw=1.8, label=f"{label} (n={len(sub)})")
    axes[0].axvline(DEPTH_MIDDEEP_KM, color="#6B3FA0", ls=":", lw=1)
    axes[0].set_xlabel("深度（km）")
    axes[0].set_ylabel("经验分布函数")
    axes[0].set_title("深度 ECDF")
    axes[1].set_xlabel("到板块边界距离（km）")
    axes[1].set_ylabel("经验分布函数")
    axes[1].set_title("边界距离 ECDF")
    axes[1].set_xscale("symlog", linthresh=50)
    for ax in axes:
        ax.set_ylim(0, 1)
        ax.legend(frameon=False, loc="lower right")
    fig.suptitle("1965–2024：深度与边界距离的分区经验分布", y=1.02)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig02_ecdf_depth_distance.png")
    plt.close(fig)


def fig03_middeep_rates(boot_store: dict) -> None:
    """Save mid/deep rates with their bootstrap intervals."""
    fig, ax = plt.subplots(figsize=(8.6, 4.6))
    keys = ["china_rectangle", "pacific", "overlap", "union"]
    x = np.arange(len(keys))
    width = 0.36
    for offset, period, fmt, alpha in [(-width / 2, "1965_2024", "o", 1.0), (width / 2, "2025_2026", "s", 0.95)]:
        pts, los, his = [], [], []
        for k in keys:
            pack = boot_store[f"{period}|{k}"]
            if "middeep_rate" in pack and isinstance(pack["middeep_rate"], dict):
                pts.append(pack["middeep_rate"]["point"])
                los.append(pack["middeep_rate"]["ci95_lo"])
                his.append(pack["middeep_rate"]["ci95_hi"])
            else:
                pts.append(pack.get("middeep_rate", np.nan))
                los.append(np.nan)
                his.append(np.nan)
        pts, los, his = map(np.array, (pts, los, his))
        yerr = np.vstack([pts - los, his - pts])
        yerr = np.where(np.isfinite(yerr), yerr, 0)
        ax.errorbar(
            x + offset,
            pts,
            yerr=yerr,
            fmt=fmt,
            capsize=4,
            markersize=8,
            color="#222" if period == "1965_2024" else "#888",
            ecolor="#222" if period == "1965_2024" else "#888",
            label="1965–2024" if period == "1965_2024" else "2025–2026（一致性检查）",
        )
        for xi, p, k in zip(x + offset, pts, keys):
            ax.scatter([xi], [p], s=60, color=COLORS[k], zorder=5, edgecolor="white", linewidth=0.6)
    ax.set_xticks(x, [LABELS[k] for k in keys])
    ax.set_ylabel("中深源比例（深度 ≥ 70 km）")
    ax.set_ylim(0, 0.28)
    ax.set_title("中深源比例及 95% 自助法区间")
    ax.legend(frameon=False, loc="upper right")
    fig.tight_layout()
    fig.savefig(FIGURES / "fig03_middeep_rates.png")
    plt.close(fig)


def fig04_gr(main: pd.DataFrame, hold: pd.DataFrame) -> None:
    """Save cumulative Gutenberg–Richter curves for the two periods."""
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.8), sharey=False)
    panels = [
        (axes[0], main, "1965–2024（主时段）"),
        (axes[1], hold, "2025–2026（一致性检查，样本较小）"),
    ]
    for ax, df, title in panels:
        for key, label in [("china_rectangle", "中国矩形区"), ("pacific", "太平洋板块"), ("union", "并集")]:
            mags = df.loc[region_mask(df, key), "mag"].to_numpy(float)
            bins, n_cum = cumulative_gr(mags)
            if len(bins) == 0:
                continue
            ax.semilogy(bins, n_cum, marker="o", ms=3.5, lw=1.0, color=COLORS[key], label=f"{label} 观测 (n={len(mags)})")
            mle = aki_utsu_b(mags)
            if np.isfinite(mle["b_mle"]):
                # line through N(Mc)=n
                mline = np.linspace(MC_PRIMARY, max(bins.max(), MC_PRIMARY + 0.1), 80)
                nline = (10 ** mle["a_mle"]) * 10 ** (-mle["b_mle"] * mline)
                ax.semilogy(
                    mline,
                    nline,
                    color=COLORS[key],
                    lw=1.6,
                    ls="--",
                    alpha=0.85,
                    label=f"{label} MLE  b={mle['b_mle']:.3f}",
                )
        ax.set_xlabel("震级 M")
        ax.set_ylabel("累积频度  N(≥M)")
        ax.set_title(title)
        ax.set_xlim(5.45, None)
        ax.legend(frameon=False, fontsize=8)
    fig.suptitle("Gutenberg–Richter 累积震级-频度（Mc = 5.5，Aki–Utsu MLE）", y=1.03)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig04_gutenberg_richter.png")
    plt.close(fig)


def fig05_b_stability(main: pd.DataFrame) -> None:
    """Save b-value versus Mc, with Shi–Bolt standard errors."""
    fig, ax = plt.subplots(figsize=(8.2, 4.6))
    mcs = [5.5, 5.6, 5.7, 5.8, 5.9, 6.0, 6.2, 6.5]
    for key, label in [("china_rectangle", "中国矩形区"), ("pacific", "太平洋板块")]:
        mags = main.loc[region_mask(main, key), "mag"].to_numpy(float)
        bs, se, ns = [], [], []
        for Mc in mcs:
            est = aki_utsu_b(mags, Mc=Mc)
            bs.append(est["b_mle"])
            se.append(est["se_shi_bolt"])
            ns.append(est["n"])
        bs, se = np.array(bs), np.array(se)
        ax.errorbar(mcs, bs, yerr=se, fmt="-o", color=COLORS[key], capsize=3, lw=1.6, label=label)
        dy = 10 if key == "china_rectangle" else -12
        for x, y, n in zip(mcs, bs, ns):
            ax.annotate(f"n={n}", (x, y), textcoords="offset points", xytext=(0, dy), ha="center", fontsize=7, color=COLORS[key])
    ax.set_xlabel("完整震级阈值 Mc")
    ax.set_ylabel("b 值（Aki–Utsu MLE，含 0.1 分档校正）")
    ax.set_title("1965–2024：b 值随 Mc 的稳定性（误差棒为 Shi–Bolt 标准误）")
    ax.legend(frameon=False)
    ax.set_ylim(0.7, 1.25)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig05_b_value_stability.png")
    plt.close(fig)


def fig06_depth_distance(main: pd.DataFrame) -> None:
    """Save depth against boundary distance for the regional subsets."""
    fig, axes = plt.subplots(1, 2, figsize=(11.4, 5.0), sharey=True)
    for ax, key, title in [
        (axes[0], "china_rectangle", "中国矩形区"),
        (axes[1], "pacific", "太平洋板块"),
    ]:
        sub = main.loc[region_mask(main, key)]
        shallow = sub[sub["depth"] < DEPTH_MIDDEEP_KM]
        deep = sub[sub["depth"] >= DEPTH_MIDDEEP_KM]
        ax.scatter(
            shallow["dist_to_plate_boundary_km"],
            shallow["depth"],
            s=8,
            c=COLORS["shallow"],
            alpha=0.35,
            linewidths=0,
            label=f"浅源 n={len(shallow)}",
        )
        ax.scatter(
            deep["dist_to_plate_boundary_km"],
            deep["depth"],
            s=14,
            c=COLORS["middeep"],
            alpha=0.55,
            linewidths=0,
            label=f"中深源 n={len(deep)}",
        )
        ax.axhline(DEPTH_MIDDEEP_KM, color="#6B3FA0", ls=":", lw=1)
        ax.set_xlabel("到板块边界距离（km）")
        ax.set_title(f"{title}（n={len(sub)}）")
        ax.set_xscale("log")
        ax.set_xlim(0.8, max(4000, float(sub["dist_to_plate_boundary_km"].max()) * 1.2))
        ax.legend(frameon=False, loc="lower right")
    axes[0].set_ylabel("深度（km）")
    axes[0].invert_yaxis()
    fig.suptitle("1965–2024：深度与到板块边界距离", y=1.02)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig06_depth_vs_distance.png")
    plt.close(fig)


def fig07_rate_by_distance(main: pd.DataFrame) -> None:
    """Save the mid/deep rate in each boundary-distance bin."""
    fig, ax = plt.subplots(figsize=(8.8, 4.6))
    bins = [0, 25, 50, 100, 200, 500, 20000]
    labels_x = ["0-25", "25-50", "50-100", "100-200", "200-500", ">500"]
    x = np.arange(len(labels_x))
    width = 0.36
    for offset, key, label in [(-width / 2, "china_rectangle", "中国矩形区"), (width / 2, "pacific", "太平洋板块")]:
        tab = middeep_rate_by_distance(main.loc[region_mask(main, key)], bins=bins)
        rate, n = [], []
        for lab in labels_x:
            row = tab[tab["dist_bin"] == lab]
            if len(row):
                rate.append(float(row.iloc[0]["middeep_rate"]))
                n.append(int(row.iloc[0]["n"]))
            else:
                rate.append(0.0)
                n.append(0)
        ax.bar(x + offset, rate, width=width, color=COLORS[key], alpha=0.9, label=label)
        for xi, r, ni in zip(x + offset, rate, n):
            ax.text(xi, r + 0.012, str(ni), ha="center", va="bottom", fontsize=7, color=COLORS[key])
    ax.set_xticks(x, labels_x)
    ax.set_xlabel("到板块边界距离（km）")
    ax.set_ylabel("中深源比例")
    ax.set_ylim(0, 0.58)
    ax.set_title("1965–2024：按边界距离分箱的中深源比例（柱顶为该箱事件数）")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig07_middeep_rate_by_distance.png")
    plt.close(fig)


def _load_boundaries():
    """Read PB2002 boundaries for the map, or return None if they are unavailable."""
    try:
        import geopandas as gpd
    except ImportError:
        return None
    if not PB2002_BOUNDARIES.exists():
        return None
    gdf = gpd.read_file(PB2002_BOUNDARIES)
    return gdf


def _plot_boundaries(ax, gdf, lw=0.4, color="#888888", alpha=0.7):
    """Draw PB2002 boundary lines, splitting segments that cross the dateline."""
    if gdf is None:
        return
    # plot in given axes lon/lat; handle MultiLine
    for geom in gdf.geometry:
        if geom is None or geom.is_empty:
            continue
        geoms = list(geom.geoms) if geom.geom_type == "MultiLineString" else [geom]
        for line in geoms:
            xs, ys = np.array(line.coords).T
            # split at dateline jumps
            jumps = np.where(np.abs(np.diff(xs)) > 180)[0]
            start = 0
            cuts = list(jumps + 1) + [len(xs)]
            for end in cuts:
                ax.plot(xs[start:end], ys[start:end], color=color, lw=lw, alpha=alpha, zorder=1)
                start = end


def fig08_maps(main: pd.DataFrame) -> None:
    """Save the China-rectangle and Pacific event maps."""
    gdf = _load_boundaries()
    fig, axes = plt.subplots(1, 2, figsize=(12.4, 5.4))

    # Left: China rectangle
    ax = axes[0]
    sub = main.loc[main["in_china_rectangle"]]
    _plot_boundaries(ax, gdf)
    sc = ax.scatter(
        sub["longitude"],
        sub["latitude"],
        c=sub["depth"],
        s=np.clip(6 + (sub["mag"] - 5.5) * 8, 6, 40),
        cmap="viridis_r",
        alpha=0.75,
        linewidths=0,
        vmin=0,
        vmax=600,
        zorder=3,
    )
    rect = Rectangle(
        (CHINA_RECT["lon_min"], CHINA_RECT["lat_min"]),
        CHINA_RECT["lon_max"] - CHINA_RECT["lon_min"],
        CHINA_RECT["lat_max"] - CHINA_RECT["lat_min"],
        fill=False,
        edgecolor="#222",
        lw=1.1,
        zorder=4,
    )
    ax.add_patch(rect)
    # overlap outline
    ov = sub[sub["in_overlap"]]
    ax.scatter(ov["longitude"], ov["latitude"], s=28, facecolors="none", edgecolors=COLORS["overlap"], linewidths=0.9, zorder=5, label=f"交集 n={len(ov)}")
    ax.set_xlim(68, 147)
    ax.set_ylim(8, 62)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlabel("经度")
    ax.set_ylabel("纬度")
    ax.set_title(f"中国矩形区（n={len(sub)}）")
    ax.legend(frameon=False, loc="lower left")

    # Right: Pacific plate, wrap to 0-360 for a Pacific-centred view
    ax = axes[1]
    subp = main.loc[main["in_pacific"]].copy()
    subp["lon360"] = np.where(subp["longitude"] < 0, subp["longitude"] + 360, subp["longitude"])
    if gdf is not None:
        for geom in gdf.geometry:
            if geom is None or geom.is_empty:
                continue
            geoms = list(geom.geoms) if geom.geom_type == "MultiLineString" else [geom]
            for line in geoms:
                xs, ys = np.array(line.coords).T
                xs = np.where(xs < 0, xs + 360, xs)
                jumps = np.where(np.abs(np.diff(xs)) > 180)[0]
                start = 0
                cuts = list(jumps + 1) + [len(xs)]
                for end in cuts:
                    ax.plot(xs[start:end], ys[start:end], color="#888888", lw=0.4, alpha=0.7, zorder=1)
                    start = end
    ax.scatter(
        subp["lon360"],
        subp["latitude"],
        c=subp["depth"],
        s=np.clip(6 + (subp["mag"] - 5.5) * 8, 6, 40),
        cmap="viridis_r",
        alpha=0.75,
        linewidths=0,
        vmin=0,
        vmax=600,
        zorder=3,
    )
    # rectangle in 0-360
    ax.add_patch(
        Rectangle(
            (CHINA_RECT["lon_min"], CHINA_RECT["lat_min"]),
            CHINA_RECT["lon_max"] - CHINA_RECT["lon_min"],
            CHINA_RECT["lat_max"] - CHINA_RECT["lat_min"],
            fill=False,
            edgecolor="#222",
            lw=1.0,
            zorder=4,
        )
    )
    ax.set_xlim(100, 300)
    ax.set_ylim(-60, 65)
    ax.set_xlabel("经度（0–360°，太平洋为中心）")
    ax.set_ylabel("纬度")
    ax.set_title(f"太平洋板块（n={len(subp)}）")
    cb = fig.colorbar(sc, ax=axes.ravel().tolist(), fraction=0.025, pad=0.02)
    cb.set_label("深度（km）")
    fig.suptitle("1965–2024 并集事件分布（点大小随震级，灰线为 PB2002 边界）", y=1.03)
    fig.savefig(FIGURES / "fig08_event_maps.png")
    plt.close(fig)


def fig09_mag_hist(main: pd.DataFrame) -> None:
    """Save normalized magnitude histograms for the regional subsets."""
    fig, ax = plt.subplots(figsize=(8.2, 4.5))
    bins = np.arange(5.5, 9.2, 0.1)
    for key, label in [("china_rectangle", "中国矩形区"), ("pacific", "太平洋板块")]:
        mags = main.loc[region_mask(main, key), "mag"].to_numpy(float)
        ax.hist(
            mags,
            bins=bins,
            histtype="step",
            density=True,
            color=COLORS[key],
            lw=1.7,
            label=f"{label} n={len(mags)}",
        )
    ax.set_xlabel("震级 M")
    ax.set_ylabel("密度（归一化）")
    ax.set_title("1965–2024：震级增量分布（目录已在 M≥5.5 截断）")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(FIGURES / "fig09_magnitude_histograms.png")
    plt.close(fig)


def build_key_numbers(main, hold, artifacts, verification) -> dict:
    """Assemble the report numbers already computed in the tables and bootstrap."""
    boot = artifacts["bootstrap"]
    diffs = artifacts["diffs"]

    def get_boot(period, region, field):
        """Return one bootstrap field, or a point-only pack when the interval is absent."""
        pack = boot[f"{period}|{region}"]
        if field in pack and isinstance(pack[field], dict):
            return pack[field]
        return {"point": pack.get(field), "ci95_lo": None, "ci95_hi": None}

    key = {
        "question": "Among already-occurred M>=5.5 earthquakes, what stable differences exist between the China rectangle and the Pacific plate in magnitude-frequency, depth, and distance to the plate boundary?",
        "not_a_forecast": True,
        "catalog_verification_ok": verification["ok"],
        "locked_counts": LOCKED,
        "negative_depth": verification["union_negative_depth_events"],
        "distance_definition": verification["distance_definition"],
        "holdout_endtime": HOLDOUT_END,
        "year_2026_incomplete": True,
        "seed": SEED,
        "n_boot": N_BOOT,
        "Mc_primary": MC_PRIMARY,
        "b_method": "Aki-Utsu MLE with Utsu/Tinti-Mulargia binning correction dM=0.1; 95% bootstrap percentile CI; Shi-Bolt SE also reported",
        "tests_primary_mode": "exclusive (china_only vs pacific_only); independence caveat: earthquakes cluster, p-values are descriptive",
        "main_1965_2024": {
            "china_rectangle": {
                "n": 4220,
                "mag_median": get_boot("1965_2024", "china_rectangle", "mag_median"),
                "depth_median": get_boot("1965_2024", "china_rectangle", "depth_median"),
                "dist_median": get_boot("1965_2024", "china_rectangle", "dist_median"),
                "middeep_rate": get_boot("1965_2024", "china_rectangle", "middeep_rate"),
                "b_mle": get_boot("1965_2024", "china_rectangle", "b_mle"),
            },
            "pacific": {
                "n": 2188,
                "mag_median": get_boot("1965_2024", "pacific", "mag_median"),
                "depth_median": get_boot("1965_2024", "pacific", "depth_median"),
                "dist_median": get_boot("1965_2024", "pacific", "dist_median"),
                "middeep_rate": get_boot("1965_2024", "pacific", "middeep_rate"),
                "b_mle": get_boot("1965_2024", "pacific", "b_mle"),
            },
            "overlap": {
                "n": 74,
                "all_shallow": True,
                "mag_median": get_boot("1965_2024", "overlap", "mag_median"),
                "depth_median": get_boot("1965_2024", "overlap", "depth_median"),
                "dist_median": get_boot("1965_2024", "overlap", "dist_median"),
                "middeep_rate": get_boot("1965_2024", "overlap", "middeep_rate"),
                "b_mle": get_boot("1965_2024", "overlap", "b_mle"),
            },
            "union": {
                "n": 6334,
                "mag_median": get_boot("1965_2024", "union", "mag_median"),
                "depth_median": get_boot("1965_2024", "union", "depth_median"),
                "dist_median": get_boot("1965_2024", "union", "dist_median"),
                "middeep_rate": get_boot("1965_2024", "union", "middeep_rate"),
                "b_mle": get_boot("1965_2024", "union", "b_mle"),
            },
            "differences_exclusive": diffs["1965_2024|exclusive"],
            "differences_inclusive": diffs["1965_2024|inclusive"],
        },
        "holdout_2025_2026": {
            "n_union": 190,
            "n_china": 129,
            "n_pacific": 62,
            "n_overlap": 1,
            "overlap_id": "us7000twg9",
            "year_2026_incomplete": True,
            "china_rectangle": {
                "mag_median": get_boot("2025_2026", "china_rectangle", "mag_median"),
                "depth_median": get_boot("2025_2026", "china_rectangle", "depth_median"),
                "dist_median": get_boot("2025_2026", "china_rectangle", "dist_median"),
                "middeep_rate": get_boot("2025_2026", "china_rectangle", "middeep_rate"),
                "b_mle": get_boot("2025_2026", "china_rectangle", "b_mle"),
            },
            "pacific": {
                "mag_median": get_boot("2025_2026", "pacific", "mag_median"),
                "depth_median": get_boot("2025_2026", "pacific", "depth_median"),
                "dist_median": get_boot("2025_2026", "pacific", "dist_median"),
                "middeep_rate": get_boot("2025_2026", "pacific", "middeep_rate"),
                "b_mle": get_boot("2025_2026", "pacific", "b_mle"),
            },
        },
        "directional_consistency": artifacts["consistency"],
        "middeep_ml_quote": MIDDEEP_ML_QUOTE,
    }
    write_json(TABLES / "key_numbers.json", key)
    return key


def main() -> None:
    """Load the locked inputs, write tables and figures, and stop if counts fail."""
    setup_style()
    FIGURES.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)

    main_df, hold_df, verification = load_union_events()
    if not verification["ok"]:
        raise SystemExit(f"verification failed: {verification}")
    print("Catalog verification OK")
    print("union negatives:", verification["union_negative_depth_events"])

    artifacts = build_tables(main_df, hold_df, verification)
    print("Tables written")

    fig01_boxplots(main_df)
    fig02_ecdf(main_df)
    fig03_middeep_rates(artifacts["bootstrap"])
    fig04_gr(main_df, hold_df)
    fig05_b_stability(main_df)
    fig06_depth_distance(main_df)
    fig07_rate_by_distance(main_df)
    fig08_maps(main_df)
    fig09_mag_hist(main_df)
    print("Figures written:", sorted(p.name for p in FIGURES.glob("*.png")))

    key = build_key_numbers(main_df, hold_df, artifacts, verification)
    print("Key numbers written")
    # brief stdout summary for logs
    m = key["main_1965_2024"]
    for r in ["china_rectangle", "pacific"]:
        print(r, json.dumps(json_ready(m[r]), ensure_ascii=False))


if __name__ == "__main__":
    main()
