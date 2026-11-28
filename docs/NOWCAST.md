# Next-station arrival prediction (v0.5)

RailNet now has two distinct research tasks: day-ahead departure disruption risk (v0.3/v0.4) and next-station arrival delay after an upstream departure has been observed (v0.5). These must not be interpreted as interchangeable.

## Data and temporal contract

Use the public [Rijden de Treinen train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0, with provider attribution. The stop records supply scheduled departure/arrival timestamps and delays in minutes. Sort by scheduled time within each service/date, never by opaque stop identifier. Sample complete service identities, retain explicit data-quality counts, quarantine malformed or ambiguous services, and do not bridge missing or cancelled upstream stops.

Forecast issue time is reconstructed from the upstream scheduled departure plus recorded delay. At issue time the only features are upstream departure delay, scheduled segment running time and local calendar/time features; the next arrival delay is the target. An upstream departure can already be later than the next station's scheduled arrival. Reconstructed target arrival must follow the reconstructed upstream departure to be scored. Equal-minute and impossible event orderings are excluded from scoring, not from candidate generation.

The benchmark conditions on observed completed upstream departures and valid completed arrivals. It reports cancellations, unknown outcomes and noncausal timestamps separately; it does not estimate cancellation probabilities for this task. Finalized archive values are an approximation of real-time observations, not proof of what a live feed knew at issue time. Revised schedules and event availability must be audited before deployment.

## Frozen experiment

- July 2026 training (through July 30), August 1–30 model selection, September 1–29 interval calibration, October 1–31 test. One calendar-day gap separates the phases. October was already used in a separate day-ahead research task; it is a separate target here, not a claim of independent cross-project holdout.
- Sample one in twelve complete services with a deterministic hash. Include scheduled-zero, training median, delay persistence, shrunk segment-specific correction and absolute-error gradient boosting.
- Choose by validation MAE, then freeze choice. Calibrate a nominal 90% symmetric residual interval on the separate September phase. Report empirical October coverage, width, bias, RMSE, errors within two/five minutes, scheduled lead-time slices and paired circular three-day block-bootstrap uncertainty versus delay persistence.
- Conditional scoring and temporal dependence limit interpretation of nominal interval guarantees. A simpler model may win. No CV accuracy claims until the historical job passes.

## Running

```sh
python -m pip install -r requirements-forecast.txt
python -m pytest -q tests
python -m railnet.nowcast --synthetic --output reports/demo_nowcast.json
```

For the historical benchmark, download the four named monthly archives (July–October 2026) into data/ from the original provider and run:

```sh
python -m railnet.nowcast data/services-2026-07.csv.gz data/services-2026-08.csv.gz data/services-2026-09.csv.gz data/services-2026-10.csv.gz --sample-mod 12 --output reports/historical_nowcast.json
```

The automated workflow validates the compressed archives, runs regression tests and uploads aggregate metrics. It does not publish passenger data, raw archive files or live forecasts.
