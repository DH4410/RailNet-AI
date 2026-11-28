# Next-station forecasting: verified October 2026 results

Source: [completed GitHub Actions benchmark](https://github.com/DH4410/RailNet-AI/actions/runs/46152807733), commit [a99bf2c](https://github.com/DH4410/RailNet-AI/commit/a99bf2c37c60788aa6c29be043c0abf38f624cd4). Rijden de Treinen, CC BY 4.0, sampled whole July–October 2026 services, modulus 12.

| Phase | Scorable arrivals |
| --- | ---: |
| Training | 131,799 |
| Validation | 132,799 |
| Calibration | 124,910 |
| October test | 136,447 |

Validation selected the shrunk segment-specific correction rather than direct numerical gradient boosting.

| Candidate | MAE (min) | RMSE (min) | Within 2 min |
| --- | ---: | ---: | ---: |
| Scheduled zero | 1.307995 | 20.171441 | 89.23% |
| Global median | 1.307995 | 20.171441 | 89.23% |
| Delay persistence | 0.419049 | 1.698629 | 98.05% |
| Selected segment adjustment | 0.406157 | 1.659943 | 98.01% |
| Direct gradient boosting | 1.033648 | 3.386260 | 89.24% |

The selected model reduced MAE by approximately 3.08% versus persistence. Paired three-service-day block bootstrap improvement interval: 0.010545–0.015004 min. The nominal 90% symmetric interval had a 1-minute radius and 95.08% empirical test coverage; discrete minute labels and temporal dependence limit interpretation.

Audit: 643,444 sampled stop rows, 220 quarantined malformed service rows, 540,281 issueable adjacent pairs, 539,977 scorable arrivals (247 target cancellations and 57 noncausal/equal-minute labels excluded from scoring).

The target is the next scheduled arrival conditional on a completed upstream departure and valid completed arrival. The unusually high RMSE of zero-delay predictions indicates heavy tails; headline metrics are not trimmed. The short horizon and large mass at zero mean these accuracy numbers cannot be generalized to longer-horizon, cancellation, passenger journey or live forecasting. The new [multi-horizon experiment](MULTIHORIZON.md) evaluates longer lead times and predicts residual delay changes.
