#!/usr/bin/env python3
"""Build and execute the Chinese mid/deep ML notebook."""
from __future__ import annotations

from pathlib import Path

import nbformat as nbf
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "12_middeep_ml.ipynb"


def md(text: str):
    """Return a markdown notebook cell."""
    return nbf.v4.new_markdown_cell(text)


def code(text: str):
    """Return a code notebook cell with trailing whitespace stripped from the source."""
    return nbf.v4.new_code_cell(text.strip() + "\n")


def build() -> nbf.NotebookNode:
    """Assemble the mid/deep model notebook without executing it."""
    nb = nbf.v4.new_notebook()
    nb["metadata"] = {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "pygments_lexer": "ipython3"},
    }
    cells = []

    cells.append(md("""# 事件级中深源分类：加入 PB2002 板块后的训练、对照与分析

BNBU DS 2043（2026 Fall）。这不是发生预测，也不使用 2°×30 天预报格子，不重训 08 / 10 模型，不重做队友已提交的 K-means。

预测目标是：在已经发生的 USGS ComCat 地震（`eventtype=earthquake`，M≥5.5）上，只用位置与构造信息估计 \(P(\mathrm{depth}\\ge 70\\,\\mathrm{km}\\mid\) 事件已发生）。分析重点是：模型技巧是否相对 09 的锁定结果有增量，以及预测图案是否与 `11_event_character` 一致——中国矩形区中深源比例在距板块边界 200–500 km 处最高，太平洋超过 200 km 基本为 0，矩形区更高的中深源比例主要来自上盘板块中的 Wadati–Benioff 事件。
"""))

    cells.append(md("""## 1. 数据核对

监督表只读复用 `09_depth_source/`，特征不包含深度或震级。时间划分与 09 相同。官方质量看并集检验集（2017–2022）与后续检验（2023–2026，其中 2026 不完整）；XGBoost 用官方验证集早停，验证集分数略偏乐观。2025–2026 只作一致性切片。09 模型用已保存预测重新评分，不覆盖原文件。
"""))

    cells.append(code("""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from IPython.display import Image, display, Markdown

def _package_dir(folder):
    here = Path.cwd().resolve()
    candidates = [here, here / folder]
    candidates += [parent / folder for parent in here.parents]
    for item in candidates:
        if (item / "tables").is_dir() and item.name == folder:
            return item
    raise FileNotFoundError(
        f"{folder}/tables not found; run from the repo root or that folder"
    )

ROOT = _package_dir("12_middeep_ml")
TAB, FIG = ROOT / "tables", ROOT / "figures"

ver = json.loads((TAB / "catalog_verification.json").read_text())
met = json.loads((TAB / "metrics.json").read_text())
chk = json.loads((TAB / "locked_09_rescore_check.json").read_text())
metrics = pd.read_csv(TAB / "metrics.csv")
cmp09 = pd.read_csv(TAB / "comparison_vs_09.csv")
bins = pd.read_csv(TAB / "dist_bin_obs_pred.csv")
imp = pd.read_csv(TAB / "permutation_importance_test.csv")
coef = pd.read_csv(TAB / "tectonic_glm_coefficients.csv")
plates = pd.read_csv(TAB / "plate_train_counts.csv")

print("计数核对通过:", ver["ok"])
print("1965-2024 目录:", ver["catalog_1965_2024"]["got"])
print("2025-2026 目录:", ver["catalog_2025_2026"]["got"])
print("监督并集 n=", ver["supervised_n"]["got"], "训练 n=", ver["train_n"]["got"], "训练阳性率=", ver["train_prevalence"]["got"])
print("负深度:", ver["union_negative_depth"])
print("交集（监督并集）:", ver["overlap"])
print("2025-2026 切片:", ver["slice_2025_2026"])
print("09 源目录未被改写:", met["source_09_unchanged"])
print("09 预测重评分与锁定表一致:", chk["rescore_vs_metrics_csv"]["ok"], "比较行数", chk["rescore_vs_metrics_csv"]["n_compared"])
print("引用数字与 metrics.json 的分歧:", chk["quote_vs_metrics_json"])
print("板块训练计数（未合并）:")
display(plates)
"""))

    cells.append(md("""锁定计数已核对一致：1965–2024 全目录 28,044 / 矩形区 4,220 / 太平洋 2,188 / 交集 74（全部浅源）/ 并集 6,334；官方 2025–2026 为 949 / 129 / 62 / 1（`us7000twg9`，浅源）/ 190。监督并集 6,524，训练 4,558，阳性率 0.15884159719175076。无缺失深度；2 条负深度保留为 y=0。2023–2026 后续检验中交集为 2 条（另有 2024 年 `us6000mwf5`），全部浅源。

09 锁定并集检验集头条（文件值，与既有四舍五入引用一致，无分歧）：常数 Brier 0.130427；位置逻辑回归 0.127647；随机森林 0.081705 / RelLL +74.9 / PR-AUC 0.700；XGBoost 0.067129 / +101.2 / 0.784（技巧 48.5%）。后续检验 XGBoost 0.048814 / +83.8 / 0.855（技巧 58.1%）。
"""))

    cells.append(md("""## 2. 方法

官方结果不加权。验证集选择：先最小化 Brier，并列时看平均对数损失。超参数网格与 09 相同。

- **可解释构造基线**：无缩放逻辑回归。距离分箱与 11 相同（0–25、25–50、50–100、100–200、200–500、>500 km）。区域编码为 `china_only` / `pacific_only` / `overlap`。对照格子为 `0-25×pacific_only`。带板块的版本再加入板块主效应（对照为 Pacific）。11 个板块在训练集中至少 52 条，未合并。
- **重训**：位置逻辑回归（仅 `lat, lon_sin, lon_cos`）；全特征逻辑回归、随机森林、XGBoost（原 7 个特征 + 板块独热）。
- **对照**：同一划分上报告锁定 09 模型。
- 不用准确率当头条，不用深度作特征，不预测区域归属。
"""))

    cells.append(code("""
print("选择规则:", met["selection"])
print("板块处理:", met["plate_grouping"])
print("距离分箱:", met["distance_bins"])
print("入选超参数:")
print(json.dumps(met["chosen"], ensure_ascii=False, indent=2))
"""))

    cells.append(md("""## 3. 官方结果：并集检验集与后续检验

先看并集检验集（2017–2022）和后续检验（2023–2026）。位置逻辑回归与 09 完全一致。加入板块后，**XGBoost 在两个官方面板上都有改进**；随机森林则略差于锁定的 09 模型。全特征逻辑回归的增减不稳健（检验集略好，后续检验略差）。构造基线已经明显超过位置逻辑回归和全特征逻辑回归，但仍低于树上模型。
"""))

    cells.append(code("""
def show(split, region="union"):
    models = [
        "constant", "location_logistic", "tectonic_glm", "tectonic_glm_plate",
        "logistic_l2", "logistic_l2_09", "random_forest_09", "random_forest",
        "xgboost_09", "xgboost",
    ]
    cols = ["model", "n", "n_middeep", "prevalence", "mean_predicted",
            "brier", "relll_vs_const", "pr_auc", "brier_skill_vs_const"]
    sub = metrics[(metrics.split == split) & (metrics.region == region) & (metrics.model.isin(models))].copy()
    sub["_ord"] = pd.Categorical(sub.model, models, ordered=True)
    return sub.sort_values("_ord")[cols]

print("并集检验集 2017–2022")
display(show("test"))
print("并集后续检验 2023–2026（2026 不完整）")
display(show("holdout"))
print("相对 09 的增量（并集）")
inc = cmp09[(cmp09.region == "union") & (cmp09.split.isin(["test", "holdout"]))
            & (cmp09.model.isin(["location_logistic", "logistic_l2", "random_forest", "xgboost"]))]
display(inc[["split", "model", "brier", "brier_09", "brier_minus_09",
             "relll_vs_const", "relll_minus_09", "pr_auc", "pr_auc_minus_09"]])
display(Image(FIG / "fig01_metrics_comparison.png"))
"""))

    cells.append(md("""检验集（n=467，中深源 72）上，新 XGBoost 的 Brier 为 0.059868，RelLL +111.6，PR-AUC 0.816，相对常数的技巧 54.1%；锁定 09 XGBoost 为 0.067129 / +101.2 / 0.784 / 48.5%。Brier 下降 0.007261，RelLL 增加 10.4。后续检验（n=366，中深源 49）上，新 XGBoost 为 0.046375 / +87.4 / 0.861 / 60.2%，优于 09 的 0.048814 / +83.8 / 0.855 / 58.1%。

随机森林加入板块后，检验集 Brier 0.083394（09 为 0.081705），后续检验 0.070417（09 为 0.067527），都略差，不能把板块增量推广到所有树上模型。构造基线（距离×区域+板块）检验集 Brier 0.106409、RelLL +42.3、PR-AUC 0.420、技巧 18.4%，大约相当于新 XGBoost RelLL 的 38%（42.3/111.6）。
"""))

    cells.append(md("""## 4. 分区与 2025–2026 一致性切片

同一套并集训练模型，按中国矩形区与官方太平洋分层报告。交集很小且全部浅源，不作单独结论。2025–2026 只作时间一致性检查，官方中深源后续检验仍是 2023–2026。
"""))

    cells.append(code("""
print("检验集 / 后续检验：矩形区与太平洋")
sub = metrics[(metrics.split.isin(["test", "holdout"]))
              & (metrics.region.isin(["china_rectangle", "pacific"]))
              & (metrics.model.isin(["tectonic_glm_plate", "random_forest", "random_forest_09", "xgboost", "xgboost_09"]))]
cols = ["split", "region", "model", "n", "n_middeep", "prevalence", "brier", "relll_vs_const", "pr_auc", "brier_skill_vs_const"]
display(sub[cols].sort_values(["split", "region", "brier"]))
print("2025–2026 并集一致性切片")
display(show("2025_2026"))
print("2025–2026 太平洋中深源条数很少，PR-AUC 会不稳定。")
display(Image(FIG / "fig09_dist_bin_2025_2026.png"))
"""))

    cells.append(md("""检验集上，XGBoost 的增量主要来自中国矩形区（Brier 0.061347，对 09 的 0.076158）；官方太平洋子集上新模型略差（0.053020 对 0.047944）。后续检验上两个区域都略有改进。2025–2026 并集（n=190，中深源 21）方向一致：新 XGBoost Brier 0.028146 / RelLL +47.1 / PR-AUC 0.930 / 技巧 72.0%。样本小，太平洋中深源只有 2 条，2026 不完整，不当作官方质量。
"""))

    cells.append(md("""## 5. 分析：距离–深度图案、重要性与校准

下面检查模型是否再现 11 中已经记录的构造图案，以及技巧主要依赖哪些特征。
"""))

    cells.append(code("""
def peak_table(split):
    rows = []
    for region in ["china_rectangle", "pacific"]:
        s = bins[(bins.split == split) & (bins.region == region)][
            ["dist_bin", "n", "n_middeep", "observed_rate",
             "pred_tectonic_glm", "pred_tectonic_glm_plate",
             "pred_logistic_l2", "pred_random_forest", "pred_xgboost", "pred_xgboost_09"]
        ]
        s = s.assign(region=region)
        rows.append(s)
    return pd.concat(rows, ignore_index=True)

print("检验集分箱")
display(peak_table("test"))
print("图案核对（预测高峰是否落在矩形区 200–500 km；太平洋 >200 km 的预测）")
for split in ["test", "holdout", "1965_2024_supervised"]:
    print("\\n", split)
    for m, d in met["pattern_recovery"][split].items():
        print(f"  {m}: 矩形区观测高峰={d['china_obs_peak_bin']} 预测高峰={d['china_pred_peak_bin']}; "
              f"太平洋>200 km 观测={d['pacific_gt200_obs_rate']} 预测={d['pacific_gt200_pred_mean']} "
              f"(n={d['pacific_gt200_n']}, 中深源={d['pacific_gt200_n_middeep']})")

display(Image(FIG / "fig03_dist_bin_obs_pred.png"))
display(Image(FIG / "fig04_dist_bin_1965_2024.png"))
display(Image(FIG / "fig06_pdp_distance.png"))
"""))

    cells.append(md("""构造基线、随机森林和 XGBoost 都再现了矩形区 200–500 km 高峰；线性全特征逻辑回归做不到，预测高峰会落到别的距离箱。太平洋超过 200 km 的观测中深源为 0。在 1965–2024 监督并集上，XGBoost 与带板块的构造基线给出接近 0 的平均预测（约 0.012 与 0.006）；不带板块的构造基线因小样本与收缩略高（约 0.079）。检验集矩形区 200–500 km 的观测比例为 0.500（30/60），XGBoost 平均预测为 0.486。

条件偏依赖里，把距离改到 200–500 km 时，矩形区背景的预测上升，太平洋背景在 200 km 以外被 XGBoost 和带板块的构造基线压低。随机森林在太平洋远边界处下降不足，与它在该区间略偏高的分箱预测一致。
"""))

    cells.append(code("""
print("构造基线系数（对照格子 0-25×pacific_only；Pacific 板块为板块对照）")
for name in ["tectonic_glm", "tectonic_glm_plate"]:
    print("\\n", name)
    g = coef[coef.model == name].sort_values("coefficient", ascending=False)
    display(g[["feature", "coefficient", "odds_ratio", "C"]])

print("检验集分组置换重要性（板块独热作为一组，20 次）")
display(imp.sort_values(["model", "delta_brier_mean"], ascending=[True, False]))
display(Image(FIG / "fig05_permutation_importance.png"))
display(Image(FIG / "fig07_plate_obs_pred_test.png"))
display(Image(FIG / "fig02_calibration.png"))
display(Image(FIG / "fig08_prediction_maps.png"))
"""))

    cells.append(md("""`200-500×china_only` 是构造基线中最大的正系数（不加板块时优势比约 5.91，加板块后约 19.63），与 11 的俯冲带图案一致。Yangtze、Mariana、Amur 等上盘板块也有较高正系数。

检验集置换重要性：XGBoost 最依赖到边界的距离，其次是纬度与经度三角；板块有贡献但小于位置，区域标记接近 0。随机森林同样是距离最重要，板块贡献相对更大。这说明 09 的树上模型已经能通过纬经度近似板块地理，把板块显式加进去不是对所有模型都有增益。校准图上，XGBoost 总体靠近对角线，分箱后的中高概率段仍有波动。地图中红圈是实际中深源，填充色是新 XGBoost 的预测概率。
"""))

    cells.append(md("""## 6. 局限

目录在 M≥5.5 截断，部分区域完整震级可能更高。10 km / 33 km 固定深度会影响浅源中位数，但不改变 70 km 处的标签。PB2002 是地表多边形，不是三维板片。地震成丛，指标只作描述。2026 年不完整。区域标记由位置定义，但目标是深度，这是可接受的。加入板块对 XGBoost 有增益，对随机森林没有；检验集上太平洋子集的 XGBoost 也没有改进。这不是发生预测，没有格子发生概率，也不声称对未发生地震的预报技巧。
"""))

    nb["cells"] = cells
    return nb


def main():
    """Write the notebook and execute it in place.

    Running this replaces the saved notebook outputs. The committed notebook
    is the record of the locked run.
    """
    nb = build()
    client = NotebookClient(
        nb,
        timeout=180,
        kernel_name="python3",
        resources={"metadata": {"path": str(ROOT)}},
    )
    client.execute()
    OUT.write_text(nbf.writes(nb), encoding="utf-8")
    print("wrote", OUT, "cells", len(nb.cells))


if __name__ == "__main__":
    main()
