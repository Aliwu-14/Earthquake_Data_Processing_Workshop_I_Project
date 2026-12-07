#!/usr/bin/env python3
"""Build and execute the event-level characterization notebook."""

from __future__ import annotations

from pathlib import Path

import nbformat as nbf
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "11_event_character.ipynb"


def md(text: str):
    """Return a markdown notebook cell."""
    return nbf.v4.new_markdown_cell(text)


def code(text: str):
    """Return a code notebook cell with trailing whitespace stripped from the source."""
    return nbf.v4.new_code_cell(text.strip() + "\n")


def build() -> nbf.NotebookNode:
    """Assemble the event-level notebook without executing it."""
    nb = nbf.v4.new_notebook()
    nb["metadata"] = {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "pygments_lexer": "ipython3"},
    }
    cells = []

    cells.append(md("""# 事件级特征分析：中国矩形区与太平洋板块的稳定差异

BNBU DS 2043（2026 Fall）。这不是发生预测，也不使用 2°×30 天预报格子。研究对象是**已经发生**的 USGS ComCat 地震（`eventtype=earthquake`，M≥5.5），比较中国矩形区（70–145°E，10–60°N，含边界）与 PB2002 太平洋板块多边形（不做最近邻填充）在震级-频度、深度结构、以及到板块边界距离上的差异，并讨论这些差异能否用构造背景解释。

主时段是 1965–2024。官方 2025–2026 样本只作**时间一致性检查**，不是预报检验集；2026 年不完整（拉取结束于 `2026-11-26T07:43:30Z`，珀斯时间 2026-11-26 15:43:30 AWST）。中深源分类的已有结果只作旁证，此处不重训；也不重做队友已提交的 K-means。
"""))

    cells.append(md("""## 1. 数据与计数核对

事件取自已锁定的并集目录（矩形区内或官方太平洋板块内）。距离特征直接复用中深源监督表中的 `dist_to_plate_boundary_km`：到 PB2002 边界（约 2 km 加密点）的大圆距离，与先前定义一致。缺失深度为 0，不插补。并集中有 2 条负深度，保留在震级分析中，深度分布按记录值使用，不计入中深源（深度 ≥ 70 km）。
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

ROOT = _package_dir("11_event_character")
TABLES, FIGS = ROOT / "tables", ROOT / "figures"

ver = json.loads((TABLES / "catalog_verification.json").read_text())
desc = pd.read_csv(TABLES / "descriptive_summaries.csv")
boot = pd.read_csv(TABLES / "bootstrap_cis.csv")
gr = pd.read_csv(TABLES / "gutenberg_richter.csv")
tests = pd.read_csv(TABLES / "two_sample_tests.csv")
diffs = pd.read_csv(TABLES / "bootstrap_differences.csv")
cons = pd.read_csv(TABLES / "holdout_directional_consistency.csv")
bins = pd.read_csv(TABLES / "middeep_rate_by_distance.csv")
corr = pd.read_csv(TABLES / "depth_distance_correlation.csv")
flags = pd.read_csv(TABLES / "default_depth_flags.csv")
slices = pd.read_csv(TABLES / "time_slice_summaries.csv")
neg = pd.read_csv(TABLES / "negative_depth_events.csv")
overlap = pd.read_csv(TABLES / "overlap_events.csv")
key = json.loads((TABLES / "key_numbers.json").read_text())

print("核对通过:", ver["ok"])
print("1965-2024 计数:", ver["main_counts"])
print("2025-2026 计数:", ver["hold_counts"], "年份", ver["hold_years"])
print("全部检查:", json.dumps(ver["checks"], ensure_ascii=False, indent=2))
print("并集负深度:")
display(neg)
print("2025-2026 交集事件:")
display(overlap[overlap.period == "2025_2026"][["id", "time_utc", "latitude", "longitude", "depth", "mag", "place", "dist_to_plate_boundary_km"]])
"""))

    cells.append(md("""锁定计数已核对一致：

| 时段 | 全目录 | 中国矩形区 | 太平洋板块 | 交集 | 并集 |
|---|---:|---:|---:|---:|---:|
| 1965–2024 | 28,044 | 4,220 | 2,188 | 74（全部浅源） | 6,334 |
| 2025–2026 | 949（2025: 514；2026: 435，不完整） | 129 | 62 | 1（`us7000twg9`，29 km，浅源） | 190 |

交集事件在分区描述中同时计入两个区域，并单独成组。1965–2024 全目录另有 4 条负深度不在并集内；并集的 2 条为 `hv19743383`（−0.669 km，1974）与 `ak9996r8tfqa`（−3.0 km，1999），均只属于太平洋板块。
"""))

    cells.append(md("""## 2. 方法摘要

- **分区**：中国矩形区、太平洋板块（描述时含交集）、交集、并集。假设检验主比较用互斥样本（仅矩形区 vs 仅太平洋），避免 74 条交集被重复计入两边；包容性比较作为敏感性。
- **中深源**：深度 ≥ 70 km。无缺失深度。
- **Gutenberg–Richter**：目录已在 M≥5.5 截断，主分析取 Mc = 5.5。b 值用 Aki–Utsu 极大似然，并作 Utsu / Tinti–Mulargia 的 0.1 级分档校正：\\(b=\\log_{10}e/(\\bar M-(M_c-\\Delta M/2))\\)。区间为 10,000 次百分位自助法（种子 2043），同时报告 Shi & Bolt（1982）标准误。最小二乘拟合只作图上对照。不假装 5.5 以下完整；部分子集的 Mc 可能更高。震级类型混杂（mw / mww / mwc / mb / ms 等）。
- **推断**：深度、距离、震级用 Kolmogorov–Smirnov 与 Mann–Whitney，并报告 Cliff’s δ。中深源比例用 Fisher 精确检验。地震成丛，p 值只作描述，不是独立发现声明。自助法区间同样假定可交换样本，只用于量化不确定性。
- **2025–2026**：只看差异方向是否与主时段一致，不作预报评分。
"""))

    cells.append(md("""## 3. 分区描述统计（1965–2024 为主）
"""))

    cells.append(code("""
cols = ["period", "region", "n", "n_negative_depth", "n_middeep", "middeep_rate",
        "mag_median", "mag_q25", "mag_q75", "depth_median", "depth_q25", "depth_q75",
        "dist_km_median", "dist_km_q25", "dist_km_q75"]
display(desc[cols].round(4))
print("自助法 95% 区间（主指标）:")
display(boot[["period", "region", "n", "mag_median", "mag_median_ci95_lo", "mag_median_ci95_hi",
              "depth_median", "depth_median_ci95_lo", "depth_median_ci95_hi",
              "dist_median", "dist_median_ci95_lo", "dist_median_ci95_hi",
              "middeep_rate", "middeep_rate_ci95_lo", "middeep_rate_ci95_hi",
              "b_mle", "b_mle_ci95_lo", "b_mle_ci95_hi"]].round(4))
"""))

    cells.append(code("""
for fig in [
    "fig01_region_boxplots.png",
    "fig02_ecdf_depth_distance.png",
    "fig03_middeep_rates.png",
    "fig09_magnitude_histograms.png",
    "fig08_event_maps.png",
]:
    display(Markdown(f"**{fig}**"))
    display(Image(filename=str(FIGS / fig)))
"""))

    cells.append(md("""主时段最清楚的描述事实是：

- **震级几乎相同**。中国矩形区中位震级 5.765（95% 自助法区间 5.705–5.800），太平洋板块 5.780（5.700–5.800）。增量直方图几乎重叠。
- **到板块边界的距离差异很大**。矩形区中位距离 103.7 km（100.7–107.8），太平洋 35.5 km（33.6–37.7）。太平洋事件紧贴板块边缘；矩形区同时包含近海沟事件和远离边界的大陆内部事件。
- **中深源比例是矩形区更高，而不是太平洋更高**：17.61%（16.47–18.77%；743/4220）对 10.15%（8.91–11.43%；222/2188）。这与“太平洋板块应有更强的深源/俯冲信号”的望文生义并不一致，第 5 节再解释。
- **中位深度**看起来矩形区更深（32.2 km，31.0–33.0）于太平洋（24.5 km，21.0–26.5），但目录里有大量 10 km、33 km 等常见固定深度。太平洋精确为 10 km 的比例是 26.6%，矩形区只有 10.1%；去掉这些 10 km 事件后，两边中位深度都变成 33.0 km。因此浅源主体的中位深度差**并不稳健**，更可靠的深度结构指标是中深源比例及其空间分布。
- **交集** 74 条全部浅源，中位深度 17 km、中位距离 34.4 km，集中在本州以东至伊豆–小笠原一带、太平洋板块伸进矩形区的角落。
"""))

    cells.append(md("""## 4. 震级-频度（Gutenberg–Richter）

Mc = 5.5 是目录截断，不是从更小震级估计出来的完整震级。若某子集实际完整震级更高，取 5.5 会把 b 值偏向不稳定。下面同时给出 b 随 Mc 的变化。
"""))

    cells.append(code("""
display(gr[["period", "region", "n", "mean_mag", "b_mle", "b_mle_ci95_lo", "b_mle_ci95_hi",
            "se_shi_bolt", "b_mle_uncorrected", "ls_b_ls", "ls_r2"]].round(4))
display(Image(filename=str(FIGS / "fig04_gutenberg_richter.png")))
display(Image(filename=str(FIGS / "fig05_b_value_stability.png")))
"""))

    cells.append(md("""1965–2024、Mc = 5.5 时，中国矩形区 b = 1.006（0.977–1.036），太平洋 b = 0.982（0.941–1.025），并集恰好约 1.000。包容性比较下 b 值之差为 0.025，自助法区间（−0.028，0.075）**包含 0**。震级的 KS 检验 p = 0.23，Mann–Whitney p = 0.67，Cliff’s δ ≈ 0.006，谈不上分布差异。

随 Mc 提高，矩形区 b 值稳定在 1 附近；太平洋 b 值缓慢下降（到 Mc = 6.5 时约 0.85），大震尾部相对更重一些，但那是提高阈值后的样本，不能改写 Mc = 5.5 主结论。2025–2026 样本量小，太平洋 b = 1.249（1.043–1.533）反而高于矩形区 1.014（0.857–1.238），符号与主时段相反，区间也很宽。**震级-频度差异弱，而且不稳定。**
"""))

    cells.append(md("""## 5. 深度与到板块边界的距离
"""))

    cells.append(code("""
display(corr.round(4))
print("按距离分箱的中深源比例（1965-2024）:")
display(bins[(bins.period == "1965_2024") & (bins.region.isin(["china_rectangle", "pacific"]))][
    ["region", "dist_bin", "n", "n_middeep", "middeep_rate", "depth_median"]
].round(4))
print("目录固定深度比例:")
display(flags[flags.region.isin(["china_rectangle", "pacific"])].round(4))
display(Image(filename=str(FIGS / "fig06_depth_vs_distance.png")))
display(Image(filename=str(FIGS / "fig07_middeep_rate_by_distance.png")))
"""))

    cells.append(md("""深度–距离关系比中位深度更有构造含义。

中国矩形区内，中深源比例在距边界 200–500 km 处升到 44.7%（370/828），并在图 6 中形成一条向内陆加深的带，最深约 664 km（伊豆–小笠原、马里亚纳、日本海/东北亚等）。这与西太平洋俯冲带的 Wadati–Benioff 带从海沟向大陆一侧下插相符：深源并不出现在海沟线上，而出现在边界的上盘一侧。距边界 >500 km 的事件又以浅源大陆内部为主（中深源比例回到 7.5%），矩形区确实是“大陆内部 + 活动陆缘”的混合体。

太平洋板块的事件整体更靠近边界。中深源比例在 50–100 km 为 20.4%、100–200 km 为 31.1%，**超过 200 km 则为 0**（37 + 51 条，全部浅源，包括夏威夷一类板内事件）。1965–2024 的 222 条太平洋中深源里，219 条位于 30°S–0°（瓦努阿图、所罗门、新几内亚一带），北太平洋板块几乎没有中深源。PB2002 是地表多边形，不是三维板片模型：日本、千岛、马里亚纳等深源大多被归到上盘板块（菲律宾海、鄂霍次克、欧亚、阿穆尔、马里亚纳等），因此落在中国矩形区，而不在太平洋板块多边形里。

所以，“太平洋应有更强的近边界/俯冲深源签名”只说对了一半：太平洋事件确实更集中在边界附近，且远离边界的都是浅源；但**中深源比例反而更低**，因为西太平洋最深的板片事件主要记在矩形区的上盘一侧。

Spearman 相关在太平洋为 0.32，矩形区为 0.16。矩形区的关系不是单调线性的——它在 200–500 km 达到高峰后，更远的内陆又变浅——因此不要把相关系数单独读成“越远越深”。

已完成的中深源分类（针对已经发生的地震，不是发生预报）可以作为旁证：在并集官方检验集上，位置逻辑回归几乎不比常数基线更好（Brier 0.127647 对 0.130427），而随机森林（0.081705，相对对数似然 +74.9，PR-AUC 0.700）和 XGBoost（0.067129，+101.2，0.784）有明显优势。位置和构造信息可以区分深度类型，这与本节的事件级图像一致。这些数字引自既有结果，此处没有重训。
"""))

    cells.append(md("""## 6. 稳定差异的推断，以及 2025–2026 方向是否一致

主比较是互斥样本（仅矩形区 4,146 对仅太平洋 2,114）。地震成丛，p 值只说明样本内分离程度，不能当成独立观测的发现声明。大样本下很小的差异也会得到极小 p 值，所以同时看效应量和自助法区间。
"""))

    cells.append(code("""
print("假设检验（1965-2024）:")
display(tests[tests.period == "1965_2024"][
    ["mode", "variable", "n_a", "n_b", "median_a", "median_b", "ks_stat", "ks_p", "mw_p",
     "cliffs_delta", "rate_a", "rate_b", "fisher_p"]
].round(6))
print("自助法差值（中国减太平洋）:")
display(diffs.round(4))
print("2025-2026 检验:")
display(tests[tests.period == "2025_2026"][
    ["mode", "variable", "n_a", "n_b", "median_a", "median_b", "ks_p", "mw_p",
     "cliffs_delta", "rate_a", "rate_b", "fisher_p"]
].round(6))
print("方向一致性:")
display(cons.round(4))
print("1965-2024 内部时间切片:")
display(slices[slices.region.isin(["china_rectangle", "pacific", "union"])][
    ["period", "region", "n", "middeep_rate", "depth_median", "dist_km_median", "b_mle"]
].round(4))
"""))

    cells.append(md("""1965–2024（包容性差值，结论与互斥样本一致）：

| 指标 | 差值（矩形区 − 太平洋） | 95% 自助法区间 | 是否排除 0 | 判断 |
|---|---:|---:|---|---|
| 中位震级 | −0.015 | −0.090 ~ 0.090 | 否 | 无稳定差异 |
| b 值（Mc=5.5） | 0.025 | −0.028 ~ 0.075 | 否 | 弱，且 2025–2026 符号翻转 |
| 中位深度 | 7.7 km | 5.5 ~ 11.4 | 是 | 但去掉 10 km 固定深度后两边都是 33.0 km，不稳健 |
| 中深源比例 | +7.46 个百分点 | 5.76 ~ 9.15 | 是 | 稳健方向；效应来自深源尾部 |
| 中位边界距离 | +68.2 km | 64.5 ~ 72.9 | 是 | 最强、最稳定的差异（Cliff’s δ ≈ 0.53） |

2025–2026 中，深度中位数、中深源比例、边界距离的**方向与主时段相同**。距离差异仍然清楚（109.2 km 对 31.0 km）。中深源比例 14.73%（19/129）对 3.23%（仅 2/62），方向一致，但太平洋一侧只有 2 条中深源，比例本身不稳定。深度中位数检验已只是边缘显著（KS p ≈ 0.07），且太平洋 46.8% 的深度恰好为 10 km。震级中位数两边都是 5.7；b 值符号与主时段相反。2026 年不完整（并集 190 条里有 82 条属于 2026），这一段只能当作粗略的方向核对。

1965–1994 与 1995–2024 的内部分段里，矩形区中深源比例（17.9% 与 17.3%）和边界距离（103 与 105 km）很稳定；太平洋中深源比例从 12.8% 降到 8.0%，但“更靠近边界、中深源更少”这一方向没有变。
"""))

    cells.append(md("""## 7. 构造解释（克制）与局限

可以比较有把握说的是：太平洋板块上的 M≥5.5 地震高度集中在板块边界附近，远离边界的基本都是浅源板内事件；中国矩形区则是大陆内部浅源与西太平洋俯冲带（含向内陆下插的中深源）的混合。矩形区更高的中深源比例，主要来自被 PB2002 记在上盘板块上的 Wadati–Benioff 带，而不是来自太平洋板块多边形内部。交集很小，且全部浅源，符合“太平洋板块只在海沟外侧伸进矩形区”的几何关系。

不能有把握说的是：两边有稳定的震级-频度差异；或者浅源主体的中位深度差代表真实的构造深度差——后者受到 10 km / 33 km 目录固定深度的明显影响。

这项分析的局限还包括：目录在 M≥5.5 截断，Mc 至少是 5.5，部分子集可能更高；震级类型不均一；地震成丛，检验与自助法都不是严格的独立推断；2026 年不完整，2025–2026 样本量小；交集只有 74+1 条；PB2002 是地表多边形而非三维板片；负深度 2 条已披露并保留。这不是发生预报，没有格子概率，也没有 Brier / 相对对数似然之类的预报指标（中深源旁证除外）。已有的活动率预测、ETAS 和中深源模型没有被重训或覆盖。
"""))

    nb["cells"] = cells
    return nb


def main() -> None:
    """Write the notebook and execute it in place.

    Running this replaces the saved notebook outputs. The committed notebook
    is the record of the locked run.
    """
    nb = build()
    OUT.write_text(nbf.writes(nb), encoding="utf-8")
    client = NotebookClient(
        nb,
        timeout=180,
        kernel_name="python3",
        resources={"metadata": {"path": str(ROOT)}},
    )
    client.execute()
    OUT.write_text(nbf.writes(nb), encoding="utf-8")
    print("wrote and executed", OUT, "cells", len(nb.cells))


if __name__ == "__main__":
    main()
