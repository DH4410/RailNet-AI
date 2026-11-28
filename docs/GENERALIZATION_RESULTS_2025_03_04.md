# Generalization-first experiment: verified March–April 2025 results

Source: [completed GitHub Actions run 46155736856](https://github.com/DH4410/RailNet-AI/actions/runs/46155736856), commit [e6ce150](https://github.com/DH4410/RailNet-AI/commit/e6ce150406bf6fd8d9b39ce647c3f0974e15354d). Regression checks, generated smoke test, eight-month archive download and historical evaluation all passed. Full JSON is attached to the run.

Data: Rijden de Treinen, CC BY 4.0, September 2024–April 2025, whole-service sample modulus 48. Forecasts are conditional on completed arrivals and are not unique trains.

## Selection across rolling development months

Selection protocol and thresholds were committed before the historical run. Each candidate had to beat the incumbent in every development month, average at least 1% relative improvement, have at least 100 already-late forecasts per month, and not worsen that subgroup's monthly MAE by more than 5%. The gate selected timetable/current-delay CatBoost at every horizon; neither graph features nor additional train-history features were promoted.

| Development month | Train forecasts | Validation forecasts |
|---|---:|---:|
| 2024-11 | 199,099 | 97,268 |
| 2024-12 | 203,703 | 103,615 |
| 2025-01 | 203,979 | 100,600 |

| Final phase | Dates | Scored forecasts |
|---|---|---:|
| Final training | 2024-12-01 through 2025-01-30 | 206,957 |
| Calibration | 2025-02-01 through 2025-02-27 | 95,804 |
| Holdout | 2025-03-01 through 2025-04-30 | 206,997 |

97 otherwise scorable final-period forecasts were purged by event-time boundaries. The selection rule did not access March–April outcomes.

## Held-out point forecasts

| Stops ahead | Rows | Persistence MAE | Segment MAE | Selected timetable MAE | Trajectory MAE | Relative selected gain | Within 2 min |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 65,659 | 0.333557 | 0.330413 | 0.313094 | 0.311499 | 6.13% | 98.12% |
| 2 | 57,102 | 0.509001 | 0.507167 | 0.452214 | 0.452079 | 11.16% | 95.96% |
| 3 | 49,253 | 0.640611 | 0.637934 | 0.555813 | 0.557518 | 13.24% | 94.36% |
| 5 | 34,983 | 0.814910 | 0.811585 | 0.682338 | 0.688780 | 16.27% | 92.25% |

| Stops ahead | March baseline → selected MAE | April baseline → selected MAE | Paired 95% improvement interval (minutes) |
|---:|---|---|---|
| 1 | 0.32831 → 0.30714 | 0.33883 → 0.31909 | [0.01793, 0.02303] |
| 2 | 0.50250 → 0.44663 | 0.51542 → 0.45773 | [0.05375, 0.05990] |
| 3 | 0.63517 → 0.54918 | 0.64594 → 0.56231 | [0.08038, 0.08951] |
| 5 | 0.81409 → 0.68781 | 0.81570 → 0.67710 | [0.12213, 0.14206] |

The selected model improves over persistence in both months and at every horizon. The more complex trajectory model has slightly lower pooled MAE at one/two stops but is worse at three/five; **do not switch based on these test results**. The simpler model is the validation-selected choice. The three-day block-bootstrap intervals are approximate and the train/horizon observations are correlated.

## Uncertainty: risk-guarded calibration

| Stops ahead | 90% overall coverage | 90% late coverage | 90% mean width (all / late, min) | 95% overall coverage | 95% late coverage | 95% mean width (all / late, min) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 94.44% | 91.23% | 1.41 / 4.71 | 95.74% | 95.40% | 1.49 / 6.65 |
| 2 | 94.04% | 92.20% | 1.98 / 8.90 | 95.96% | 95.27% | 2.83 / 11.66 |
| 3 | 94.19% | 91.85% | 2.53 / 11.65 | 96.04% | 94.83% | 3.32 / 14.07 |
| 5 | 94.26% | 92.24% | 3.21 / 15.23 | 96.18% | 96.16% | 4.32 / 19.96 |

Nominal 90% intervals achieved at least 90% empirical coverage for already-late trains at all four horizons **in both months**. This improvement is accompanied by substantially wider intervals on late trains, which is an explicit tradeoff. Nominal 95% late coverage is slightly below nominal for three stops overall and for some individual months. No theoretical coverage guarantee is asserted.

| Stops ahead | Late-origin rows | Persistence MAE | Selected MAE | Overall selected bias |
|---:|---:|---:|---:|---:|
| 1 | 2,348 | 1.1861 | 1.1772 | -0.1599 |
| 2 | 1,986 | 2.0554 | 1.8573 | -0.2750 |
| 3 | 1,644 | 2.7500 | 2.4058 | -0.3863 |
| 5 | 1,121 | 3.8912 | 3.2085 | -0.5014 |

The model still tends to underpredict delay, particularly at longer horizons. Headline MAE is dominated by nearly on-time arrivals. Calibration, MAE, bias and subgroup metrics are complementary; none establishes live forecasting accuracy.

## Release decision

The timetable CatBoost architecture is the conservative research candidate. Do not tune it using the now-inspected March–April holdout. The separate training-only export path intentionally loads only September 2024–February 2025. A prospective live evaluation still requires verified completed train observations and timestamped schedules; provider board estimates are not such observations. This is not a cancellation forecast or a passenger journey reliability claim.
