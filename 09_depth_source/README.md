# Supplementary mid/deep-focus classifier

Event-level \(P(\mathrm{depth}\ge 70\,\mathrm{km}\mid\) earthquake already occurred\).
This is **not** the rate-forecast main line and does not write into `08_rate_forecast`.

## Run from a clone

Paths are anchored to this directory (`Path(__file__)`) and the repository root. Catalog windows are read from `07_external/catalogs`. PB2002 polygons are read from `07_external/context/tectonicplates`. Outputs stay in `tables/`, `figures/`, and `models/` next to the library.

Open either notebook with the working directory set to the repository root or to `09_depth_source`. The first code cell finds `depth_source_lib.py` from that directory or a parent. The saved notebook outputs are the locked run; re-running the training notebook would refit models.

Rebuilding the 1965–2024 sample still needs two files that are not in this branch:

- `07_ml_readiness/usgs2024_event_membership.csv`
- `07_ml_readiness/usgs2024_negative_depth_events.csv`

The locked tables already in `tables/` do not need that rebuild.

## Notebooks
- `09_depth_sample_features.ipynb` — rebuild the locked USGS union sample, features, counts
- `09_depth_train_eval.ipynb` — train, tune on val, evaluate test and 2023–2026 holdout

## Official outputs
- `tables/counts_by_region_split.csv`
- `tables/supervised_union.csv` and `.parquet`
- `tables/metrics.csv`, `tables/metrics.json`
- `tables/predictions_union.csv` and `.parquet`
- `tables/calibration_bins.csv`
- `tables/sample_metadata.json`
- `figures/` — sample map, rates, calibration, metric bars
- `models/` — joblib (and XGBoost JSON)

Seed: 2043. 2026 holdout year is incomplete (fetch end 2026-11-26T07:43:30Z).
