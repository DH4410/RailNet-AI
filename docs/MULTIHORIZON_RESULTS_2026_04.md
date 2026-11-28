# Multi-horizon forecasts: verified April 2026 results

Source: [GitHub Actions 46153380914](https://github.com/DH4410/RailNet-AI/actions/runs/46153380914), commit [f43e7d2](https://github.com/DH4410/RailNet-AI/commit/f43e7d2329c82917d585a58f5f224156a55c998c). The historical evaluation succeeded after correcting numeric input dtype stability. All 47 tests at that revision and the synthetic experiment passed. Download the run's aggregate JSON artifact for the full metrics and audit.

Dataset: Rijden de Treinen, CC BY 4.0, public January–April 2026 stop archive, deterministic whole-service sample modulus 24. Scored forecasts (not unique services or independent observations):

| Phase | Service dates | Scored forecasts |
| --- | --- | ---: |
| Training | Jan 1–30 | 198,037 |
| Model selection | Feb 1–27 | 187,045 |
| Interval calibration | Mar 1–30 | 212,687 |
| Held-out test | Apr 1–30 | 209,054 |

No scored forecasts crossed the next phase's reconstructed event-time cutoff. Model selection used February MAE only and selected CatBoost median residual forecasts at each horizon.

## Point forecasts

MAE is measured in minutes. Compare candidates on the **same test sample within each horizon**, not v0.5 October with v0.6 April.

| Scheduled stops ahead | Test rows | Scheduled zero | Persistence | Segment adjusted | Numerical residual | Selected CatBoost residual | Relative MAE reduction vs persistence | Within 2 min |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 65,303 | 0.797069 | 0.351531 | 0.346231 | 0.333400 | 0.322476 | 8.27% | 97.94% |
| 2 | 57,469 | 0.821904 | 0.521655 | 0.517733 | 0.468618 | 0.456993 | 12.40% | 95.72% |
| 3 | 50,005 | 0.839996 | 0.662934 | 0.658208 | 0.574783 | 0.567674 | 14.37% | 93.89% |
| 5 | 36,277 | 0.848637 | 0.852910 | 0.847528 | 0.735425 | 0.713376 | 16.36% | 91.52% |

Paired circular three-service-day block-bootstrap 95% MAE-improvement intervals (minutes): 1 stop [0.02667, 0.03125]; 2 stops [0.05982, 0.06926]; 3 stops [0.08814, 0.10195]; 5 stops [0.13093, 0.14825]. These approximate temporal dependence; observations from overlapping horizons and services are not independent.

## Uncertainty evaluation

Nominal target coverage: 90%. The interval score penalizes both width and missed observations; lower is better.

| Stops ahead | Symmetric coverage | Symmetric mean width (min) | Symmetric score | Variable coverage | Variable mean width (min) | Variable score |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 90.22% | 2.000 | 3.914 | 89.53% | 1.647 | 2.913 |
| 2 | 90.09% | 2.000 | 5.970 | 90.49% | 2.362 | 4.302 |
| 3 | 90.14% | 3.142 | 7.626 | 90.89% | 2.900 | 5.307 |
| 5 | 90.30% | 4.000 | 9.575 | 93.00% | 3.898 | 6.795 |

Variable-width intervals improve interval score at all four horizons. They do **not** improve every metric: one-stop coverage is below nominal, and the two-stop mean interval is wider. Empirical coverage is not a theoretical guarantee for correlated rail data.

## Initially delayed trains (origin departure >=5 minutes late)

| Stops ahead | Test rows | Persistence MAE (min) | Selected MAE (min) |
| ---: | ---: | ---: | ---: |
| 1 | 2,303 | 1.1871 | 1.1742 |
| 2 | 1,978 | 2.1400 | 1.9791 |
| 3 | 1,669 | 2.9790 | 2.6595 |
| 5 | 1,164 | 4.2036 | 3.5303 |

The apparently small headline error partly reflects many nearly on-time trains. The selected model has increasingly negative mean prediction bias (-0.158 min at one stop to -0.482 min at five stops); longer-horizon point estimates tend to underpredict delay. Quantile forecasts and subgroup reporting are important. No scored April target exceeded an absolute delay of 180 minutes in this sample.

Limitations: the benchmark conditions on observed completed origin departures and valid completed target arrivals. It excludes cancellation/unknown outcomes from delay regression and relies on reconstructed archive event times and finalized timetables, not actual feed availability. It does not evaluate entire passenger journeys, transfers, or live forecasts. The April test has now been inspected and must not be tuned against and called unseen again. Next experiment: independent station-network context ablation.
