# Day-ahead forecasting benchmark (v0.3)

Install dependencies: `python -m pip install -r requirements-forecast.txt`.

Run the new tests: `python -m pytest -q tests/test_forecast.py`.

Run the synthetic experiment: `python -m railnet.forecast --synthetic --output reports/demo_forecast.json`.

Download May, June and July 2026 archives from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0, into data/. Then run:

```sh
python -m railnet.forecast data/services-2026-05.csv.gz data/services-2026-06.csv.gz data/services-2026-07.csv.gz --source-kind historical --sample-mod 12 --output reports/historical_forecast.json
```

## Protocol

- Three mutually exclusive departure outcomes: <5 min late, >=5 min late, or cancelled. Unscheduled and unknown outcomes are excluded and counted.
- Features are calendar attributes and hierarchically smoothed outcome frequencies by station, operator, service type and scheduled hour. History includes service dates D-28 through D-2 only. Actual archive finalization timestamps are unavailable; this is a retrospective day-ahead proxy.
- Chronological 60/20/20 service-date partitions with one-day embargo at boundaries. Earlier test-day outcomes update rolling features only after the two-day embargo; fixed estimators are not retrained on test data. Whole services are sampled by stable hash; this is not a full-network census.
- Compare global rates, hierarchical rolling rates, standardized logistic regression and histogram gradient boosting. Choose model by validation log loss, not test score. Temperature-scale learned probabilities on validation only. Report test Brier, log loss, ROC AUC, average precision and reliability bins. A paired circular three-service-day bootstrap estimates uncertainty in Brier improvement against rolling rates.
- Synthetic data is a smoke test, not empirical accuracy. No real-data result was available in the local development environment because archive download failed. Never publish personal travel records, card details, secrets or raw archives.

## Next validation gates

Evaluate multiple seasons, station-specific metrics, missing-label and archive revisions, timestamped weather and incident features, calibration on an untouched later month, and inference with a data freshness contract. No live predictions or refund actions are made by this module.

## Individual scheduled-departure estimates

`python -m railnet.predict --demo` prints a clearly labeled synthetic example. For a retrospective public-archive query, pass archive inputs followed by `--source-kind historical --station HFD --operator NS --service-type Sprinter --departure 2026-07-30T08:00:00+02:00`. Use actual archive station codes and a known scheduled time. The rolling candidate only sees D-28 through D-2, and abstains when recent or contextual history is inadequate. No real-time timetable is fetched; the query does not validate that a scheduled train exists. These are unvalidated estimates, not travel advice.
