# Network context ablation: verified December 2025 results

Source: [GitHub Actions 46153835198](https://github.com/DH4410/RailNet-AI/actions/runs/46153835198), commit [059312a](https://github.com/DH4410/RailNet-AI/commit/059312ab960fee437d4763ada4722ec798c627cc). Historical benchmark and its regression/synthetic checks completed successfully. Full aggregate JSON is attached to the workflow run.

Dataset: Rijden de Treinen, CC BY 4.0, September–December 2025, whole-service context modulus 4, target modulus 24. Scored forecasts are not unique trains.

| Phase | Scored forecasts |
|---|---:|
| Training (September) | 197,647 |
| Selection (October) | 207,710 |
| Calibration (November) | 201,728 |
| Held-out test (December) | 212,177 |

Training schedule graph: 518 station identities and 1,302 directed neighbor links. Reconstructed context: 1,582,215 departure events. In the test sample, the origin's 60-minute local window had at least one other observed departure in 79.61% of forecasts; its neighbor window in 90.00%.

## Point forecasts

Mean absolute error in minutes. Compare models on the same horizon and same rows. The selected model was chosen using October only, not December.

| Stops ahead | Test rows | Persistence | Timetable CatBoost | Local CatBoost | Graph CatBoost | Validation-selected |
|---:|---:|---:|---:|---:|---:|---|
| 1 | 66,187 | 0.354828 | 0.337907 | 0.335814 | 0.339829 | local |
| 2 | 58,380 | 0.542378 | 0.498715 | 0.529206 | 0.499543 | timetable |
| 3 | 50,803 | 0.683149 | 0.612950 | 0.638100 | 0.611304 | local |
| 5 | 36,807 | 0.867362 | 0.777109 | 0.807134 | 0.767484 | local |

Graph minus timetable improvement is defined as timetable MAE minus graph MAE:

| Stops ahead | Improvement (min) | Approx. 95% paired three-day block-bootstrap interval |
|---:|---:|---|
| 1 | -0.001922 | [-0.003220, -0.000408] |
| 2 | -0.000828 | [-0.002897, 0.000812] |
| 3 | +0.001647 | [-0.000382, 0.003811] |
| 5 | +0.009625 | [0.004109, 0.015693] |

Local context modestly improved one-stop MAE; local context alone performed worse at longer horizons. Graph context gave a small positive five-stop improvement (1.24%) but harmed one-stop accuracy and gave inconclusive two/three-stop improvements. The December best-looking model is not necessarily the October-selected model; there is no blanket promotion of graph features.

## Uncertainty and initially delayed trains

All graph quantile interval empirical coverages exceeded nominal 90% (92.46%, 92.12%, 92.59%, 93.08% in horizon order). Graph interval scores were slightly worse than timetable at one stop and better at the other three horizons. At five stops the graph interval mean width was 3.937 min versus timetable 4.201, with lower interval score (7.160 vs 7.416).

For trains initially delayed at least five minutes, five-stop persistence MAE was 4.134 min, timetable 3.643, local 3.602, graph 3.598 (1,190 forecasts). Those errors are much larger than overall MAE. Graph features are not a physical infrastructure graph or evidence of live feed availability. These outcomes are conditional on completed arrival and do not predict cancellation.

The December period has now been inspected. Do not retune and call it a fresh holdout. The next experiment uses a separately frozen May–August 2025 period and compares within-train trajectory with timetable and network context using matched training budgets.
