# Network context ablation (v0.7)

## Question

Does station congestion and the schedule-derived neighborhood graph improve multi-station arrival-delay forecasts beyond a strong categorical timetable model? The prior April 2026 experiment established the CatBoost residual approach. This experiment is a matched, three-way ablation, not a graph neural network.

See [network research and information contract](NETWORK.md) and [v0.6 benchmark](MULTIHORIZON_RESULTS_2026_04.md) for the motivations and previous results.

## Frozen protocol

- Public Rijden de Treinen [train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0, September–December 2025. This period was not evaluated by the previous published forecasting experiments. Train September 1–29, select October 1–30, calibrate November 1–29, and evaluate December 1–31. Separate dates by one service-day gap; purge reconstructed labels crossing the next phase boundary. December is the held-out test period, not a tuning set.
- Read monthly files separately. Select one in four complete service/date identities for context, and one in 24 for target forecasts, using nested stable hashes. Retain all rows belonging to selected services. The target sample is a subset of the context sample, but exclude all observations of each focal train from its context. Record input hashes, sample density, and per-archive data-quality audits. This is a sampled proxy, not a full-network census.
- Fit a schedule-derived adjacency graph using **training dates only**; at most four neighbors per station, ranked by frequency. No physical track or dispatch capacity information is implied.
- At each observed completed origin departure, predict arrival delay one, two, three or five scheduled stops ahead. Include only unambiguous scheduled paths, and condition scoring on a known, causally later completed target arrival. Count cancelled, unknown, and noncausal targets separately.
- For each issue timestamp, summarize other completed departures at origin, target and their graph neighbors, over the previous 15 and 60 minutes. Strictly exclude events at or after issue time minus two minutes. Use count, mean delay (context only clipped to -30..180 min), and fraction delayed at least five minutes. Missing support stays missing rather than zero. The assumed two-minute buffer is not measured live feed latency.
- Fit three CatBoost MultiQuantile residual regressors (5th/50th/95th percentiles): (1) timetable + observed origin delay, (2) identical inputs plus local station windows, (3) identical inputs plus local and neighboring station windows. Same train rows, objective, depth 6, 180 iterations, learning rate 0.08, L2 regularization 5, chronological order, seed 42, CPU two threads. Baselines: scheduled zero, persistence, train-only shrunk segment corrections. No test tuning, early stopping, or different hyperparameter budgets between variants.
- Select the lowest October validation MAE per horizon across all six candidates. Independently of selection, report matched December graph-vs-timetable, graph-vs-local and local-vs-timetable MAE differences with paired circular three-service-day block bootstrap intervals. Positive improvement means lower error. A negative or inconclusive result is retained; no automatic promotion.
- Calibrate each CatBoost model's conditional variable-width interval using November labels only. Also calibrate a symmetric interval around the selected point forecast. Report width, empirical coverage and interval score. Report MAE slices for initially late trains and presence/absence of network support; they are descriptive and not model-selection criteria.
- The archive records finalized schedules and reconstructed timestamps, not the actual time a live feed made an event available. Correlated observations, possible schedule revisions, limited sample density and a single month of test data limit generalization. This is not a deployed forecasting service.

## Reproduce

Python 3.12:

```sh
python -m pip install -r requirements-horizon.txt
python -m pytest -q tests
python -m railnet.network_ablation --synthetic
python -m railnet.network_ablation data/services-2025-09.csv.gz data/services-2025-10.csv.gz data/services-2025-11.csv.gz data/services-2025-12.csv.gz --context-mod 4 --target-mod 24 --output reports/historical_network_ablation.json
```

The [workflow](../.github/workflows/network-ablation.yml) downloads the original public archives and publishes aggregate metrics. No personal data is used. Synthetic output is a smoke test and never evidence of real railway accuracy. Do not tune against December and describe it as an untouched holdout again.
