# Generalization-first forecasting experiment (v0.9)

## Why this experiment exists

Prior [multi-horizon](MULTIHORIZON_RESULTS_2026_04.md), [network](NETWORK_RESULTS_2025_12.md), and [trajectory](TRAJECTORY_RESULTS_2025_08.md) results show that CatBoost generally beats delay persistence, but the incremental benefits of graph and trajectory features vary by month and horizon. Nominal 90% intervals also undercovered some already-delayed trains. Do not select architectures based on the best observed holdout result.

## Frozen protocol before reading final scores

Use the public Rijden de Treinen [archive](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0, September 2024–April 2025. None of these months was scored by the previously published RailNet benchmarks. Use a deterministic whole-service 1-in-48 sample, record source checksums and data-quality audits, and require every planned calendar date to be represented. This is a sampled proxy, not the full railway network.

| Stage | Training | Evaluation |
|---|---|---|
| Development fold 1 | Sep–Oct 2024 | Nov 2024 |
| Development fold 2 | Oct–Nov 2024 | Dec 2024 |
| Development fold 3 | Nov–Dec 2024 | Jan 2025 |
| Final fitted models | Dec 2024–Jan 2025 | No selection on later data |
| Interval calibration | Frozen final models | Feb 2025 |
| Final holdout | Frozen final models and calibration | Mar–Apr 2025 |

Training/development/calibration leave one calendar day before the next phase; purge reconstructed issue and target arrival events outside each phase's local event-time bounds. Both final test months must be reported, pooled and separately. Earlier development outcomes may train later rolling folds, but final test outcomes never train, select or calibrate any model in this experiment.

### Fixed candidate family

In increasing complexity order: persistence, train-only shrunk segment adjustment, timetable/current-delay CatBoost, then CatBoost with the preceding three scheduled-stop trajectory and available origin dwell features. Graph context is intentionally excluded from this experiment because previous improvements were inconsistent; no search over architectures, seeds, depth, learning rate, or test-based stopping.

Both learned candidates predict residual quantiles (5th/50th/95th percentiles). Identical fixed CPU budgets: 120 iterations, depth 5, learning rate 0.07, L2 regularization 8, chronological order, seed 42, two threads. Use the same scorable forecasts within each comparison. See [trajectory contract](TRAJECTORY.md) for issue-time features.

### Simplicity and stability gate

Start with persistence independently for each horizon (1/2/3/5 scheduled stops). In the fixed order above, replace the incumbent only if **all** conditions hold in the three development months:

1. Candidate MAE is strictly lower in every month.
2. Mean relative MAE gain across the three equally weighted months is at least 1%.
3. Each month has at least 100 forecasts with observed origin delay >=5 minutes.
4. Candidate MAE on that subgroup is not more than 5% worse than the incumbent in any month.

An unsupported subgroup or perfect incumbent with worsened candidate error fails the gate. Retain the complete promotion/rejection trace. The thresholds are predeclared practical engineering decisions, not claims of statistical significance or optimal hyperparameters. Freeze the choices, fit the final two-month window, then calibrate February. No changes after the final holdout is revealed may be called new untouched results on March or April.

### Intervals and high-risk evaluation

For the selected model at each horizon, compute conservative 90% and 95% nominal intervals. Treat a point-only baseline as a degenerate quantile interval. Repair crossing quantiles and include the point. In each observed-origin risk group (delay >=5 minutes, or other), expand by the larger of the pooled finite-sample conformity quantile and the group conformity quantile. Use pooled fallback if group support is below 100 rows or finite-sample rank is unavailable. Calibration is February only. Report both nominal levels, no selection between them using test coverage, and evaluate empirical coverage, interval width and proper interval score overall, by month and by origin-risk group (including monthly late-origin results).

Report all candidates' MAE, RMSE, bias and within-two-minute rate on the same March–April test sample; report monthly MAE, already-late MAE and paired three-service-day bootstrap intervals against persistence and timetable. Development scores and gate traces remain visible. Negative results must be published. Temporal block bootstrap is approximate, and repeated use of held-out periods invalidates claims of independent validation.

## Run

Python 3.12:

```sh
python -m pip install -r requirements-horizon.txt
python -m pytest -q tests
python -m railnet.generalization --synthetic --output reports/demo_generalization.json
python -m railnet.generalization data/services-2024-09.csv.gz data/services-2024-10.csv.gz data/services-2024-11.csv.gz data/services-2024-12.csv.gz data/services-2025-01.csv.gz data/services-2025-02.csv.gz data/services-2025-03.csv.gz data/services-2025-04.csv.gz --sample-mod 48 --output reports/historical_generalization.json
```

[Automated workflow](../.github/workflows/generalization.yml) downloads and verifies the eight archives, runs regression tests, then evaluates the frozen protocol. Generated fixtures are smoke tests only. Conditional completed-arrival evaluation does not predict cancellations or prove live accuracy. Finalized archive timestamps do not establish actual feed availability. No personal records are used.
