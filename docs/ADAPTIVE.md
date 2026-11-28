# Adaptive forecasting experiment (v0.4)

This experiment responds to the v0.3 July holdout's overprediction and weak Brier score. It uses a fresh later test period rather than optimizing on July.

## Frozen protocol

- Archive: May through October 2026, Rijden de Treinen, CC BY 4.0, [train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive). Sample whole service/date identities (1 in 12), not independent stops.
- Warm-up 28 days. Training through July 30; calibrate August 1–30; choose using September 1–29; test October 1–31. One calendar-day embargo at boundaries. Earlier test outcomes may enter rolling history only at D-2. No test labels used to fit estimators, calibration or model choice.
- Target: three classes (less than 5 min late, 5+ min late, cancelled). Primary score: binary disruption Brier; report multiclass log loss and ranking metrics as well.
- Compare stationary global, network-wide 7/28-day estimates, local rolling 7/28-day rates, and a relative-risk model adjusting local 28-day probabilities by recent network-wide regime. Fit logistic and histogram gradient boosting on combined lagged features. Fit optional regularized multinomial calibration on August only. Choose on September, with global included as a candidate; consider fixed 25/50/75% blends of the best non-global candidate and global. Do not select a model from October results.
- Report per-operator and per-service-type test performance (minimum 1,000 observations), daily probability drift, and paired block-bootstrap intervals versus global and the previous 28-day rolling baseline.
- Finalized archives do not establish availability of historical records at the forecast issue time. This is a retrospective day-ahead proxy, not live operations. The bootstrapped intervals approximate temporal dependence; one test month does not prove generalization.

## Run

```sh
python -m pip install -r requirements-forecast.txt
python -m pytest -q tests
python -m railnet.adaptive --synthetic
python -m railnet.adaptive data/services-2026-*.csv.gz --sample-mod 12 --output reports/historical_adaptive.json
```

Download only the six named months above before running. The workflow [adaptive benchmark](../.github/workflows/adaptive.yml) downloads and checks the public files, runs tests, and uploads aggregate reports. Do not include private journey data.
