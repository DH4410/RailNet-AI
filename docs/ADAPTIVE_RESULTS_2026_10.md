# Adaptive forecasting: verified October 2026 results

Run: [GitHub Actions 46152566792](https://github.com/DH4410/RailNet-AI/actions/runs/46152566792), commit [8aa69a9](https://github.com/DH4410/RailNet-AI/commit/8aa69a9154237bedc9e791bf7251e4e1e47878fd). Both regression tests and the six-month historical benchmark passed. The values below are transcribed from the completed job's historical result. Download the full JSON artifact for the complete audit and calibration data.

Source: Rijden de Treinen, CC BY 4.0, public May–October 2026 stop archive, sampled by whole service (modulus 12).

| Phase | Dates (inclusive) | Scored departures | Observed disruption |
| --- | --- | ---: | ---: |
| Training | May 29–July 30 | 293,435 | 10.19% |
| Calibration | August 1–30 | 139,403 | 8.43% |
| Model selection | September 1–29 | 135,444 | 11.90% |
| Held-out test | October 1–31 | 143,547 | 9.52% |

Validation selected a blend of 75% calibrated adaptive gradient boosting and 25% global historical class frequencies.

| Test candidate | Brier | Multiclass log loss | ROC AUC | Average precision |
| --- | ---: | ---: | ---: | ---: |
| Global baseline | 0.086189 | 0.384128 | 0.5000 | 0.0952 |
| Rolling 28-day | 0.085166 | 0.387424 | 0.5968 | 0.1552 |
| Rolling 7-day | 0.086480 | 0.396809 | 0.5890 | 0.1340 |
| Regime adjusted | 0.084708 | 0.383681 | 0.6163 | 0.1637 |
| Adaptive logistic | 0.086112 | 0.421260 | 0.6332 | 0.1675 |
| Adaptive boosted | 0.085382 | 0.373604 | 0.6175 | 0.1518 |
| Adaptive boosted calibrated | 0.084359 | 0.369856 | 0.6214 | 0.1634 |
| Validation-selected blend | 0.084277 | 0.368765 | 0.6214 | 0.1634 |

The selected blend reduces Brier score relative to global by 0.001912 (approximately 2.22% relative). The paired three-service-day block bootstrap gave a 95% improvement interval of [0.001135, 0.002595]. This is evidence for improved probability forecasts on this particular sample and period, not a 2.22 percentage-point increase in accuracy. The higher AUC of logistic regression does not imply better probability calibration.

Limitations: archived outcomes are proxies for historical availability; the sampling and single month limit external validity, and temporal dependence makes the interval approximate. The October holdout has now been inspected and must not be used for tuning and then described as a fresh test. The next comparison needs a genuinely unseen date range or an explicitly labeled exploratory backtest. The model is not validated for live operational use.
