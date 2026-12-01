# Supplementary mid/deep-focus classifier

Event-level \(P(\mathrm{depth}\ge 70\,\mathrm{km}\mid\) earthquake already occurred\).
This is **not** the rate-forecast main line and does not overwrite `/workspace/08_rate_forecast/`.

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
