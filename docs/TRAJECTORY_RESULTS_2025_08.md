# Trajectory + network ablation: verified August 2025 results

Source: [GitHub Actions 46154572600](https://github.com/DH4410/RailNet-AI/actions/runs/46154572600), commit [ca57ae4](https://github.com/DH4410/RailNet-AI/commit/ca57ae4efc52007f23cf08b082eb12709203fe0d). Synthetic tests, historical evaluation and native model export completed successfully. Full metrics and research model files are attached to the run.

Rijden de Treinen, CC BY 4.0, May–August 2025, whole-service context modulus 4, target modulus 24. Scored forecasts are not unique trains.

| Phase | Scored forecasts |
|---|---:|
| Training (May) | 204,446 |
| Selection (June) | 181,012 |
| Calibration (July) | 200,463 |
| Held-out test (August) | 204,108 |

Training schedule graph: 527 station identities, 1,330 directed neighbor links. Reconstructed context: 1,538,626 departure events. At least one preceding valid departure was available for 85.58% of test forecasts.

## MAE (minutes)

| Stops ahead | Test rows | Persistence | Timetable | Graph | Trajectory | Combined | June-selected |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | 64,270 | 0.388299 | 0.347982 | 0.347071 | 0.340157 | 0.342135 | trajectory |
| 2 | 56,251 | 0.551795 | 0.470319 | 0.470127 | 0.468687 | 0.468056 | combined |
| 3 | 48,627 | 0.667592 | 0.553973 | 0.554135 | 0.555586 | 0.553221 | timetable |
| 5 | 34,960 | 0.812958 | 0.656577 | 0.659100 | 0.655232 | 0.658671 | combined |

Validation-selected models reduce MAE relative to persistence at all four horizons. These are matched comparisons on the same rows; different held-out months are not directly comparable. Trajectory improves one-, two- and five-stop MAE versus timetable, but worsens three-stop MAE. Combined context is worse than trajectory alone at one and five stops, and graph alone is worse than timetable at five stops. Do not select a new winner based on August.

| Stops ahead | Selected improvement over persistence (min) | Approx. 95% paired block-bootstrap interval |
|---:|---:|---|
| 1 | 0.048143 | [0.041831, 0.053178] |
| 2 | 0.083738 | [0.075586, 0.090299] |
| 3 | 0.113619 | [0.101621, 0.123871] |
| 5 | 0.154287 | [0.141429, 0.167417] |

## Interval coverage on already-delayed trains

For the June-selected model at each horizon, nominal 90% quantile intervals have the following empirical August coverage:

| Stops ahead | Late-origin rows | Pooled | Origin-risk stratified | Overall stratified |
|---:|---:|---:|---:|---:|
| 1 | 2,495 | 74.51% | 77.35% | 89.64% |
| 2 | 2,116 | 71.27% | 79.77% | 91.37% |
| 3 | 1,710 | 77.43% | 86.90% | 94.10% |
| 5 | 1,164 | 70.79% | 91.07% | 95.11% |

Risk stratification improves coverage for already-late trains in this sample but still substantially undercovers at shorter horizons. The selected model's already-late MAE ranges from 1.723 min at one stop to 3.115 min at five stops, much worse than headline MAE. Point accuracy and uncertainty must both be assessed on high-risk subgroups.

## Generalization decision

There is no blanket promotion of graph or trajectory context. The August holdout is now inspected and must not be used for tuning and subsequently described as unseen. A predeclared multi-period rolling development selection rule and a separate two-month final holdout will test whether more complex candidates provide consistent gains. Calibration remains independent of selection. All results are conditional on completed arrivals and retrospective reconstructed event availability, not live operations or passenger journey reliability.
