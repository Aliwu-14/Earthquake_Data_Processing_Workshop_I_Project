# 中深源分类交互探查（13）

BNBU DS 2043。这是给演示和探查用的 Plotly 交互页，**不替代**报告正文已定的 6 张静态图。

## 怎么打开

用浏览器直接打开本目录里的页面即可，不必起服务器，也不需要联网（Plotly.js 已内嵌）。Windows 上双击该文件，或把文件拖进 Chrome / Edge / Firefox。不要只用只支持静态图的预览窗（例如部分邮件附件预览），那些环境往往不运行 JavaScript。GitHub 文件页不是运行预览。

- `middeep_interactive_dashboard.html`：原来的中文离线演示。生成脚本是 `build_dashboard.py`，说明见同目录笔记本 `13_middeep_interactive.ipynb`。
- `middeep_interactive_dashboard_en.html`：较新的英文深色演示，与英文讲稿一致。模板是 `dashboard_template_en.html`，生成脚本是 `build_dashboard_en.py`。该脚本只写出英文页，不覆盖中文页。

```bash
python build_dashboard.py
python build_dashboard_en.py
```

两条命令都可以在仓库根目录或本目录运行。脚本用 `__file__` 定位本目录，并读取仓库里已有的 `12_middeep_ml/tables/predictions_union.csv`、`09_depth_source/tables/supervised_union.csv` 和 `07_external/context/tectonicplates/GeoJSON/PB2002_boundaries.json`。Plotly.js 取自当前环境已安装的 `plotly` 包。英文脚本只写出 `middeep_interactive_dashboard_en.html`，不覆盖中文页。已提交的两个 HTML 就是页面本身，不必为了打开而重新生成。

## 默认视图

两页打开后默认都是 **检验 + 后续检验**（n=833），两个区域都显示，板块不限，概率阈值 0.50，不勾选“突出显示不一致”，也不预先筛距离箱。页上抄录的头条指标对应 2017–2022 检验集；2026 年不完整。

- 左图：中国矩形区（70°–145°E，10°–60°N）。
- 右图：太平洋，经度按 0°–360° 展开，避免在 180° 把盆地切开。
- 点的填充色是头条模型 **XGBoost（+ PB2002_plate）** 的中深源预测概率 `p_xgboost`；红圈是实际中深源（深度 ≥ 70 km，`y=1`）。
- 下方分箱图给出当前筛选事件里，各距离箱的观测中深源比例、XGBoost 平均预测，以及构造基线（距离×区域+板块）平均预测。点击某个分箱会筛选地图；再点一次，或按“清除距离筛选”，即可恢复。

时间划分、区域、板块、概率阈值、“仅显示预测 ≥ 阈值”、“突出显示不一致”都会在浏览器里即时生效，无需 Jupyter 内核。75 条区域交集事件在两侧地图都会画出，选中国矩形区或太平洋时也计入该侧；计数和分箱图对交集只计一次。

## 目录截止与口径

预测表来自 `12_middeep_ml/tables/predictions_union.csv`（6,524 条）。震级按事件 `id` 左连接自 `09_depth_source/tables/supervised_union.csv`（本次 6,524 条全部匹配到震级；若有缺失，悬停显示“（缺）”，不用 0 填补）。

**目录截止：2026-11-26T07:43:30Z（珀斯 / 北京时间 2026-11-26 15:43:30）。** 这不是队友 B 包的 2026-11-18 截止。

本页估计的是 \(P(\mathrm{depth}\ge 70\,\mathrm{km}\mid\) 事件已经发生\)，不是发生预报。官方指标只用检验集与后续检验；2026 年不完整。不以准确率作为头条。检验集 XGBoost（+板块）的 Brier 0.059868、相对对数似然 +111.6、PR-AUC 0.816、技巧 54.1% 抄自 `12_middeep_ml` 锁定结果，交互页不重新计算。
