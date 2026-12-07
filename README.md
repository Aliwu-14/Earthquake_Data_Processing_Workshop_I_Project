# 地震目录数据处理与可视化

DS 2043 Data Processing Workshop I · 2026 Fall · 选题 07

项目以 1965–2016 年的 USGS 地震目录为输入，完成数据清洗、国家和中国省级区域匹配、海域分类、K-means 聚类及制图。课程 B 部分的 Notebook、扩展目录和提交材料见 [B 部分提交与复现说明](country%20match/part-b/B部分_提交说明.md)。

第 9 部分的中深源分类代码在 `09_depth_source/`、`11_event_character/`、`12_middeep_ml/` 和 `13_middeep_interactive/`，说明见下方「中深源分类」。仓库里还保留了更早的精细清洗与外部数据目录（`07_*`）。

## 目录结构

| 目录 | 内容 |
| --- | --- |
| [`data cleaning/`](data%20cleaning/) | 清洗脚本、原始目录 `07earthquake.csv` 和清洗后的 `earthquake_only.csv` |
| [`country match/`](country%20match/) | 国家、省份和海域匹配脚本，匹配结果 CSV，以及绘图共用的国家和省界文件。B 部分提交材料在 `part-b/` |
| [`plot/`](plot/) | 全球和中国地图脚本、全球底图数据，以及两套震中分布图和深度分组图 |
| [`K-means/`](K-means/) | K-means 聚类和绘图脚本、聚类结果 CSV、全球聚类分布和年度计数图 |

课程 B 部分之外的附加目录：

| 目录 | 内容 |
| --- | --- |
| [`07_fine_clean/`](07_fine_clean/) | 精细清洗笔记本与清洗结果 |
| [`07_analysis/`](07_analysis/) | 分析样本、对照目录、时空平面图与立体图 |
| [`07_external/`](07_external/) | 外部数据原文（只保存、未清洗） |
| [`09_depth_source/`](09_depth_source/) | 中深源样本、特征与基线模型 |
| [`11_event_character/`](11_event_character/) | 中国矩形区与太平洋板块的事件级格局 |
| [`12_middeep_ml/`](12_middeep_ml/) | 加入 PB2002 板块后的中深源分类（头条模型） |
| [`13_middeep_interactive/`](13_middeep_interactive/) | 离线 Plotly 探查页 |
| [`mapdata/`](mapdata/) | Natural Earth 50m 陆地底图，供地图复现 |

## 安装与运行

使用 Python 3.13。克隆项目后，在仓库根目录安装依赖。

```bash
git clone https://github.com/pig-xuan/Earthquake_Data_Processing_Workshop_I_Project.git
cd Earthquake_Data_Processing_Workshop_I_Project
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

下面的命令指向各阶段 `code/` 目录中的脚本。脚本用 `__file__` 定位输入和输出，内部路径仍写着重组前的目录名 `1.datacleaning` 和 `2.country match`，并在脚本旁边查找 CSV 和边界文件。这些文件实际在各阶段的 `data/` 目录里，结果图在 `figures/`。

```bash
# 1. Data cleaning
python "data cleaning/code/clean_earthquakes.py"

# 2. Country, province and ocean matching
python "country match/code/match_countries.py"
python "country match/code/match_china_provinces.py"
python "country match/code/match_oceans.py"

# 3. Earthquake maps
python "plot/code/plot_world.py"
python "plot/code/plot_china.py"

# 4. K-means clustering and visualization
python "K-means/code/cluster_earthquakes.py"
python "K-means/code/plot_clusters.py"
```

| 脚本 | 生成文件或用途 |
| --- | --- |
| `clean_earthquakes.py` | `earthquake_only.csv`。加 `--inspect` 可只打印前 19 步清洗检查，不写入 CSV |
| `match_countries.py` | `earthquake_country.csv`，按国家边界匹配 |
| `match_china_provinces.py` | `earthquake_country_province.csv` 和 `earthquake_china_province.csv` |
| `match_oceans.py` | `earthquake_ocean.csv`、`earthquake_ocean_summary.csv` 和 `earthquake_ocean_unresolved.csv`。默认读取全球国家与省级匹配表，也可用 `--input` 指定其他匹配表 |
| `cluster_earthquakes.py` | `earthquake_kmeans.csv`。将经纬度转成单位球面坐标，再用 NumPy 实现的 K-means 分为 6 组 |
| `plot_world.py` | 从清洗表生成全球震中分布图和深度分组图 |
| `plot_china.py` | 从中国省级匹配表生成中国震中分布图和深度分组图 |
| `plot_clusters.py` | 从聚类表生成全球聚类分布和年度计数图 |

主要脚本所需边界数据随仓库提供，依赖装好后可以离线运行。B 部分提交包包含独立的 Notebook 流程和 1965–2024 年扩展目录，使用的海域边界和分类口径见该提交包的说明。

## 数据与检查结果

原始课程 CSV 有 23,412 条记录，涵盖 1965–2016 年，字段为日期、时间、纬度、经度、事件类型、深度（km）和震级。清洗在副本上筛选 `Earthquake` 事件，统一日期时间格式，保留零基原始行号 `source_row`，并给深度和震级添加标记。原始 CSV 及经纬度、深度和震级测量值保持原样。

| 检查项 | 结果 |
| --- | ---: |
| 原始记录 / 地震记录 | 23,412 / 23,232 |
| 非地震事件 | 180 |
| 格式异常的日期 / 时间文本 | 3 / 3 |
| 时间解析失败 / 坐标越界 | 0 / 0 |
| 年度与年月统计合计 | 均为 23,232 |
| 负深度 / 零深度 / M ≥ 7 | 3 / 4 / 738 |
| 匹配到国家或地区 / 未匹配 | 4,781 / 18,451 |

国家和省级匹配按 Natural Earth 多边形的内部进行空间连接。海域分类只处理国家匹配为空的记录，对边界重叠且海洋归属不一致的震中标记 `ambiguous`，并将未得到海洋归属的记录一并保存在待复核表中。地图深度区间为浅源（低于 70 km）、中源（70 至低于 300 km）和深源（至少 300 km）。

## 结果预览

![1965–2016 年全球地震震中分布](plot/figures/global_earthquake_distribution.png)

[中国地震深度分组图](plot/figures/china_earthquake_depth_panels.png) · [全球 K-means 聚类图](K-means/figures/earthquake_kmeans_visualization.png) · [海域统计表](country%20match/data/earthquake_ocean_summary.csv)

## 附加目录：精细清洗、外部数据与中深源分类

### 07_fine_clean/

对课程原始表和 USGS 2022–2023 年目录做精细清洗：标记与派生列，不改已导出的原始值（负深度除外：加标记后在分析副本中置空）。输出在 `cleaned/`：

- `07_earthquake_fine_cleaned.csv`（本地 23,412 行）
- `07_usgs_quakes_fine_cleaned.csv`（USGS 2022–2023，3,503 行）
- `07_geocode_corrections.csv`（逆地理校正表）

课程原始表在本仓库中位于 `data/07earthquake.csv`（与桌面项目里的 `ProjectData/07earthquake.csv` 为同一份数据）。课程 B 部分使用的原始表还在 `data cleaning/`。

### 07_analysis/

在精细清洗结果上做样本界定和时空格局，新开笔记本，不覆盖旧的升级图。

- [`interactive/`](07_analysis/interactive/)：中国及周边离线三维震源图。请下载 [`07_china_region_hypocenter_3d.html`](07_analysis/interactive/07_china_region_hypocenter_3d.html) 到本地后用浏览器打开；GitHub 文件页不是运行预览。Plotly 已内嵌。范围是 1965–2016、70–145°E / 10–60°N，3515 个事件；真实深度向下，水平垂直 1:1 与深度夸大 5 倍可切换。
- `07_earthquake_analysis_sample.ipynb`：样本界定与质量清点
- `07_earthquake_analysis_sample.csv`：本地主样本（23,232 条）
- `07_analysis_sample_quality.csv`：清点表
- `07_usgs_*_flagged.csv`：各时段 USGS 标记副本
- `07_earthquake_analysis_spatiotemporal.ipynb`：时空平面图（年度/十年频次、全球密度与 M≥7、按深度分层）
- `figures/`：平面图；`figures/3d/`：按板块分张的紫金立体图（52 张）
- `07_st_annual_counts.csv`、`07_st_decade_counts.csv`、`07_st_3d_plate_counts.csv`：配套计数表

立体图规则：每个板块单独一张，地图斜铺在底部，每场地震在震中立柱，柱高 `h = M − 5.0`；同一张图内 9.1 明显高于 5.5，不同板块之间的柱高不能直接比较。板块归属使用 `07_external/context/tectonicplates/` 中的 PB2002 多边形，点在多边形内则归该板块，落在边界上则就近归属。本样本 23,232 条全部归属，未归属 0 条。

### 07_external/

按三层收集的公开数据，只保存原文，不做清洗。来源、许可、抓取参数和缺口记在 `07_external/SOURCES.md` 和 `07_external/nbs/SOURCES.md`。

- `catalogs/`：USGS 目录（1965–2016 年 M≥5.5 同期对照，2017–2021、2022–2023、2024 至抓取日的 M≥5）
- `impact/`：NOAA NCEI 显著地震与海啸目录
- `context/`：板块边界（PB2002）、GEM 全球活动断层、Global CMT 震源机制
- `nbs/`：国家统计局年鉴「地震灾害情况」、分省人口和地区生产总值，以及环境统计资料中的地震灾害表。尚未转录成分析表。
- `china/`：中国优先补充，位于 `07_external/china/`。含中国地震台网正式目录（2009 年起）、CN-block 地块与 CN-faults 活动断层；国家地震台网整包目录因需登录未收入。说明见 `07_external/china/SOURCES.md`。

### 中深源分类（09 / 11 / 12 / 13）

这四项目录估计的是 P(depth ≥ 70 km | 事件已经发生)，不是“会不会发生地震”的预报。表、图、模型和交互页按已完成的结果收入，本分支没有重训。头条模型是 `12_middeep_ml` 里加入 `PB2002_plate` 的 XGBoost。

- [`09_depth_source/`](09_depth_source/)：较早的 USGS 并集样本、到板块边界的距离，以及位置逻辑回归、决策树、随机森林和 XGBoost 基线。
- [`11_event_character/`](11_event_character/)：中国矩形区与 PB2002 太平洋板块在震级-频度、深度和边界距离上的事件级比较。
- [`12_middeep_ml/`](12_middeep_ml/)：在 09 的特征上加入板块后的对照。官方质量看并集检验集（2017–2022）和后续检验（2023–2026，其中 2026 不完整）。
- [`13_middeep_interactive/`](13_middeep_interactive/)：两份离线探查页。中文页是 [`middeep_interactive_dashboard.html`](13_middeep_interactive/middeep_interactive_dashboard.html)；较新的英文深色页（与英文讲稿一致）是 [`middeep_interactive_dashboard_en.html`](13_middeep_interactive/middeep_interactive_dashboard_en.html)。请下载后用浏览器打开；GitHub 文件页不是运行预览。Plotly 已内嵌。默认仍是检验 + 后续检验（n=833），颜色是 `p_xgboost`（XGBoost + 板块）。估计的是 P(depth ≥ 70 km | 事件已经发生)，不是发生预报。页上头条指标的官方质量窗口是 2017–2022 检验集；2026 年不完整。

可复现脚本用 `__file__` 从本仓库定位输入和输出，锁定的指标、预测和图没有改。笔记本的代码单元格从当前工作目录或上级目录找到对应文件夹；已经保存的输出仍是当初那次运行的记录，不必重跑。若要从 USGS 目录重做 `09_depth_source` 的样本，还需要本分支没有的 `07_ml_readiness/` 两张成员表；已锁定的 `tables/` 不依赖这次重跑。`08_rate_forecast` 和 `10_etas` 不在本分支。

精细清洗与分析笔记本在 `07_fine_clean/` 和 `07_analysis/` 中，需额外安装 `geopandas`、`matplotlib`、`seaborn`、`pyproj`。地图基于 Natural Earth 50m，立体图使用 matplotlib 的三维坐标。读取 `Date_parsed` 时请使用：

```python
pd.to_datetime(..., format="ISO8601", utc=True)
```

布尔标记从 CSV 读入后可能变成字符串，使用前需再转成布尔值。

## 数据来源

- 课程 B 部分使用的本地长序列见 `data cleaning/` 中的原始课程表
- 精细清洗使用的课程原始表副本为 `data/07earthquake.csv`（与桌面项目里的 `ProjectData/07earthquake.csv` 为同一份数据）
- USGS、NCEI、GEM、Global CMT、板块边界与国家统计局数据的出处和许可见 `07_external/SOURCES.md` 与 `07_external/nbs/SOURCES.md`
