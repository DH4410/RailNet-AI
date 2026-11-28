# Trajectory + network factorial experiment (v0.8)

## Question and frozen protocol

The [December network ablation](NETWORK_RESULTS_2025_12.md) found mixed and small graph-context gains. Does adding the focal train's preceding delay trajectory improve arrival predictions, and does graph context provide incremental value once that trajectory is available?

- Use the Rijden de Treinen [open train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0, May–August 2025. Train May 1–30, choose models June 1–29, calibrate July 1–30, test August 1–31. These months were not evaluated by the previous published forecasting experiments. Freeze this protocol before inspecting the test scores.
- Use whole-service nested samples: one in four for network departure context, one in 24 for forecast targets. Fit station topology using training dates only. Exclude every focal train's context events. Keep a strict two-minute reconstructed availability buffer. Purge training, validation and calibration labels that cross subsequent phase boundaries.
- Forecast delays at exactly one, two, three or five scheduled stops ahead, conditional on a completed origin departure and valid completed arrival. No cancellation prediction; audit missing, cancelled and noncausal targets.
- Compare four matched CatBoost MultiQuantile residual models: timetable/current delay; timetable + graph; timetable + trajectory; timetable + trajectory + graph. Trajectory features use the preceding three scheduled stops and available origin arrival/dwell observations. See [trajectory contract](TRAJECTORY.md). No future actual events are inputs. All four models have the same fixed hyperparameters (depth 6, 180 iterations, 0.08 learning rate, L2 regularization 5, chronological order, seed 42, two CPU threads) and identical training rows. Include zero-delay, persistence and train-only segment-adjusted baselines.
- Select lowest June MAE by horizon; no test-based switching. Report August absolute and relative MAE, RMSE, bias, within-two-minute rate, MAE on already delayed trains, availability of preceding train history, and paired three-service-day bootstrap intervals for incremental feature effects. Preserve negative results.
- Train quantiles 5%, 50%, 95%. Compare pooled and risk-stratified conformal calibration in July. Risk strata are defined using observed origin departure delay (at least five minutes vs other). Strata with fewer than 100 calibration observations use the pooled expansion. Test each interval method's empirical coverage, width and proper interval score overall and per stratum. Also include symmetric conformal intervals for the validation-selected model.
- Export native CatBoost model files and a manifest containing feature order, SHA-256 checksums, training/calibration dates, validation-selected candidates, interval expansions and the training-only topology. No raw passenger records or arbitrary Python pickle. These artifacts are research models, not deployed live predictors. The source archives do not establish actual feed availability or physical track constraints.

## Reproduce

Python 3.12:

```sh
python -m pip install -r requirements-horizon.txt
python -m pytest -q tests
python -m railnet.trajectory_ablation --synthetic --output reports/demo_trajectory.json --model-dir models/demo
python -m railnet.trajectory_ablation data/services-2025-05.csv.gz data/services-2025-06.csv.gz data/services-2025-07.csv.gz data/services-2025-08.csv.gz --context-mod 4 --target-mod 24 --output reports/historical_trajectory.json --model-dir models/historical
```

Use new, nonexistent output model directories; do not overwrite existing model exports. The [GitHub Actions workflow](../.github/workflows/trajectory-ablation.yml) runs tests, downloads public archives, and publishes aggregate metrics and model artifacts. A successful synthetic run only verifies the implementation; it is not evidence of actual predictive accuracy. The August holdout must not be used for tuning and then described as unseen.
