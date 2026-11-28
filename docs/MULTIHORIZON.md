# Multi-horizon delay forecasts (v0.6)

## Research inspiration

- [CatBoost categorical features](https://catboost.ai/docs/en/features/categorical-features) and [MultiQuantile objective](https://catboost.ai/docs/en/concepts/loss-functions-regression): station, operator, and directed-route categories without manual one-hot encoding; conditional delay quantiles. The code imports the upstream CatBoost package, not copied implementation code. Chronological training order is preserved via [has_time](https://catboost.ai/docs/en/references/training-parameters/common).
- [MAPIE](https://github.com/scikit-learn-contrib/MAPIE) and Romano, Patterson & Candes, [Conformalized Quantile Regression, NeurIPS 2019](https://proceedings.neurips.cc/paper_files/paper/2019/hash/5103c3584b063c431bd1268e9b5e76fb-Abstract.html): variable-width prediction intervals. RailNet implements its own conservative split-calibration variant (nonnegative expansion) rather than importing MAPIE or copying its source.
- [ONCycle](https://github.com/chelzakaria/ONCycle): a railway prediction project using temporal and route characteristics with gradient boosting. Inspiration for feature design only; its reported metrics and dataset are not directly comparable to RailNet.
- v0.5 real-data result: [next-station benchmark](https://github.com/DH4410/RailNet-AI/actions/runs/46152807733). The strongest selected model was a shrunk segment-specific correction, not the direct boosted model. This motivates predicting the *change* from a known delay rather than rebuilding the entire delay from scratch.

## Frozen experiment before accessing April labels

Use Rijden de Treinen [open train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0, January–April 2026. A whole-service 1-in-24 hash sample keeps the first run CPU-feasible. This is a new, older chronological holdout period relative to the October experiment; January through April were not evaluated in the previous benchmarks. The seasonal change and sample mean v0.5/v0.6 scores cannot be compared directly.

Forecast at a known completed departure. Target the arrival delay at exactly 1, 2, 3 or 5 scheduled stops ahead, if that scheduled path is unambiguous. Ignore future intermediate actual departures/arrivals in membership and feature construction. Validate target actual time strictly after issue time only for retrospective scoring. Unknown/cancelled targets are counted and not scored as zero delay. An observed origin and completed target define a conditional task; no prediction of cancellation is made.

- Train January 1–30, select point models February 1–27, calibrate intervals March 1–30, evaluate April 1–30, with a calendar-day embargo and reconstructed-event-time purges before the next phase. Finalized archive timestamps do not establish live feed availability.
- Candidate point forecasts: scheduled zero, persistence, train-only shrunk route/horizon medians, numerical gradient boosting on residuals, categorical CatBoost quantile median residual, and three fixed persistence/median blends.
- CatBoost uses the residual (target arrival delay minus origin departure delay), horizon, elapsed scheduled travel time, origin delay, local time/week cycles, stations, directed endpoint pair, operator and service type. Train jointly across horizons; independently choose the lowest validation MAE for each. Train with fixed iterations and no early stopping using holdout labels.
- Calibrate a symmetric residual interval around the selected point and a separate variable-width interval using the learned 5th/95th residual quantiles. Repair quantile crossing and include the selected point, then expand by a nonnegative finite-sample quantile of calibration misses. Report coverage, width and proper interval score. These are empirical evaluations, not coverage guarantees under temporal dependence.
- Report MAE, RMSE, bias, 2/5-minute accuracy, paired service-day block bootstrap uncertainty against persistence, and subgroup MAE for initially late trains and for absolute target delays <=180 minutes. Outliers remain in headline results; the subgroup is an explicit sensitivity analysis, not a basis for selection.

## Run

Python 3.12:

```sh
python -m pip install -r requirements-horizon.txt
python -m pytest -q tests
python -m railnet.multihorizon --synthetic --output reports/demo_multihorizon.json
python -m railnet.multihorizon data/services-2026-01.csv.gz data/services-2026-02.csv.gz data/services-2026-03.csv.gz data/services-2026-04.csv.gz --sample-mod 24 --output reports/historical_multihorizon.json
```

The [GitHub Actions workflow](../.github/workflows/multihorizon.yml) downloads the public data, runs all tests and uploads aggregate results. No personal data is used. Any failure or negative result must be reported; do not tune against April and then call it an untouched test.
