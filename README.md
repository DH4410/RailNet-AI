# RailNet AI

## Current GitHub implementation: v0.9 generalization-first forecasting

- [Day-ahead disruption risk (v0.3)](docs/FORECAST.md): verified historical archive benchmark, with the global historical baseline still strongest on July's Brier score.
- [Adaptive day-ahead risk (v0.4)](docs/ADAPTIVE.md): six-month chronological experiment with separate calibration and model selection; [verified October results](docs/ADAPTIVE_RESULTS_2026_10.md) beat the stationary global baseline by approximately 2.22% in Brier score over 143,547 held-out departures.
- [Next-station arrival delay (v0.5)](docs/NOWCAST.md): upstream observations, segment delay baselines, absolute-error gradient boosting, and calibrated prediction intervals. [Verified October results](docs/NOWCAST_RESULTS_2026_10.md): 0.406 min MAE across 136,447 completed next-station arrivals, 3.08% below delay persistence.

- [Multi-horizon forecasting (v0.6)](docs/MULTIHORIZON.md): CatBoost residual quantiles, 1/2/3/5-station targets, conditional prediction intervals and a new April 2026 test period. [Verified April results](docs/MULTIHORIZON_RESULTS_2026_04.md): CatBoost residual forecasts beat persistence by 8.27–16.36% in MAE across 209,054 held-out forecast observations (1, 2, 3 and 5 scheduled stops ahead).

- [Network-aware forecasting foundation](docs/NETWORK.md): training-only station topology, strict observed-event windows and focal-train exclusion. The feature tests passed.

- [Network context ablation (v0.7)](docs/NETWORK_ABLATION.md): matched timetable, local-station and graph-neighborhood CatBoost models, a denser context sample, and a separate December 2025 holdout. [Verified December results](docs/NETWORK_RESULTS_2025_12.md): graph context improved five-stop MAE by 1.24% against the matched timetable model, but shorter-horizon results were negative or inconclusive.

- [Within-train trajectory features](docs/TRAJECTORY.md): recent upstream delays, time recovery, and observed dwell, with causal availability checks. Feature extraction and its regression tests passed.

- [Trajectory + network ablation (v0.8)](docs/TRAJECTORY_ABLATION.md): four matched CatBoost variants, delay-risk-stratified conformal calibration and a separate August 2025 holdout. [Verified August results](docs/TRAJECTORY_RESULTS_2025_08.md): selected models improved MAE versus persistence, but the added features were inconsistent and late-train intervals undercovered.
- [Portable model replay](docs/REPLAY.md): native model exports with checksums, frozen per-horizon selections and calibrated intervals; replay archived observed departures without retraining. Saved-model replay and offline HTML report regression tests passed.

- [Generalization-first forecasting (v0.9)](docs/GENERALIZATION.md): three rolling development months, conservative complexity gates and a two-month holdout. [Verified March–April results](docs/GENERALIZATION_RESULTS_2025_03_04.md): timetable CatBoost selected at every horizon; 6.13–16.27% lower MAE than persistence on 206,997 held-out forecasts. Nominal 90% intervals achieved at least 90% empirical coverage for already-late trains in both months at all four horizons.
- [Holdout-free model export and replay](docs/FROZEN_MODEL.md): [verified training-only artifact](https://github.com/DH4410/RailNet-AI/actions/runs/46156101137) independently selected timetable CatBoost at every horizon with zero final-test rows loaded. Saved models are checksummed and replay checks the frozen feature contract.
- [Point-in-time live-data foundation](docs/LIVE_DATA.md): authorized NS departure-board snapshots, freshness checks and strict later archive matching. Mock-data validation only; no live account or continuous collection is connected.

- [Prospective validation infrastructure](docs/PROSPECTIVE.md): confirmed-event input contract, registered append-only prediction cohorts, strict later outcome matching, and fixed manual drift-review thresholds. The v0.9 model remains frozen. The first prospective pilot is preserved; independent feed authentication and later outcome scoring are still required.

- [Raw InfoPlus movement adapter](docs/INFOPLUS.md): bounded DVS/RIT subscriber, explicit provider departed-status evidence, causal timetable reconciliation and raw-message fingerprints. Initial NS IC/SPR scope; [first verified real-feed inference](docs/LIVE_INFERENCE_RESULTS.md) produced 73 arrival estimates from 22 matched departures; a later ten-minute run produced 246 estimates from 73 matched departures. These are not live accuracy results. The [sealed prospective pilot](docs/SEALED_PILOT.md) preserves predictions for later complete-archive scoring. [Verified first pilot results](docs/PROSPECTIVE_PILOT_RESULTS_2026_11_28.md): 26 recorded origins, 80 exactly reproduced estimates and an outcome-free precision audit; actual arrival outcomes are still pending. [Verified paired cache experiment](docs/CACHE_WARMUP_RESULTS.md): five-minute warm-up raised same-receipt matching coverage from 32.11% to 42.20% (35 to 46 of 109 eligible reports). Replication is needed; no accuracy claim. New private pilots can explicitly predeclare the same fixed five-minute warm-up; separate phase counters preserve the full-session cost and suppress all warm-up forecasts. The private ledger can now answer [station-level as-of arrival queries](docs/PROSPECTIVE.md#station-level-as-of-estimates) with stale-estimate and latest-abstention safeguards. The [offline arrival monitor](docs/STATION_BOARD.md) visualizes fixed as-of estimates with uncertainty and freshness information, using synthetic demonstration data or a private captured ledger.

- [Historical commute reliability screening](docs/COMMUTE_RELIABILITY.md): complete service archives, direct endpoint matching, outcome completeness, monthly summaries and fixed chronological checks of recurring weekday/time disruption. [Verified August–October results](docs/COMMUTE_RESULTS_2026_08_10.md). Full-grid offline HTML dashboard; separate from frozen arrival forecasting, no passenger data or causal attribution.

- [Historical timetable journey search](docs/TIMETABLE_JOURNEYS.md): direct and one-transfer NS IC/Sprinter alternatives from complete scheduled archives, verified on real October 2026 data. Earliest-arrival default. [Experimental joint journey ranking](docs/JOURNEY_RANKING.md) and [verified results](docs/JOURNEY_RANKING_RESULTS_2026_05_07.md): group method did not improve the comparator and is not promoted.

These are research experiments and bounded live-feed captures, not a continuously operating passenger-facing prediction service. Historical accuracy is established only for the documented holdouts; prospective live accuracy remains unmeasured. The published timetable search and offline dashboards supersede parts of the earlier local release; its probabilistic journey and refund helper code is not yet fully published here. The repository's runnable commands are in the linked protocols. See the [research release checklist](docs/RELEASE_CHECKLIST.md) for completed milestones and outstanding validation gates.

**A research prototype for probabilistic railway journey planning, with a bounded live-data forecasting pipeline.**

RailNet AI explores whether passengers can select a more reliable journey than the one with the shortest scheduled travel time. It separates a calibrated, scheduled-departure disruption predictor from an empirical journey simulator: these are independent first-stage baselines, not yet a unified production model.

## Run the published repository

Use Python 3.12. Clone this repository and open a terminal in its root:

```sh
python -m venv .venv
# Activate your virtual environment for your operating system.
python -m pip install -r requirements-horizon.txt
python -m pytest -q tests
python -m railnet.forecast --synthetic
python -m railnet.adaptive --synthetic
python -m railnet.predict --demo
python -m railnet.nowcast --synthetic
python -m railnet.multihorizon --synthetic
python -m railnet.network_ablation --synthetic
python -m railnet.trajectory_ablation --synthetic --model-dir models/demo
python -m railnet.replay --synthetic --model-dir models/demo --output reports/demo_replay.json
python -m railnet.replay_report reports/demo_replay.json --output reports/demo_replay.html
python -m railnet.generalization --synthetic
python -m railnet.train_only --synthetic --model-dir models/demo-v09
python -m railnet.generalization_replay --synthetic --model-dir models/demo-v09
python -m railnet.station_report --demo --output reports/station-board.html
```

All demos use explicitly labeled generated fixtures. For the public historical datasets, follow the linked experiment protocols and see the [GitHub Actions runs](https://github.com/DH4410/RailNet-AI/actions). The following v0.1/v0.2 instructions apply **only to the separately distributed local archive**, not to the current GitHub checkout.

## Status: v0.1

- Documented archive ingestion, explicit outcome handling, UTC timestamps and SHA-256 provenance.
- Three-class prediction of departure cancellation, delay of at least five minutes, or departure less than five minutes late. Scheduled features only, chronological train/validation/test partitions, temperature calibration, global and station/type frequency baselines.
- Time-aware historical schedule search, multi-stop through-rides, minimum transfer times and bounded alternatives.
- Monte Carlo journey estimates from prior service-date joint boarding/alighting outcome samples. Reports probability of completion and arrival by a common deadline; no invented probability when support is inadequate.
- Standalone research dashboard with route sorting, selected journey detail, held-out metrics and calibration plot.
- Automated tests and GitHub Actions configuration.

**Important:** only generated fixture data was used for the initial run. The real archive could not be downloaded in the development environment. The included numbers are NOT empirical Dutch railway performance, and the synthetic timetable is not an actual timetable. The route estimator is not live travel advice. Real-data validation is the next release gate.

## Quick start (Windows PowerShell)

Install Python 3.10+ and extract the project folder. In a terminal opened inside that folder:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m railnet.cli demo
.\.venv\Scripts\python.exe -m railnet.dashboard
Start-Process dashboard\index.html
```

The included `dashboard/index.html` can also be opened directly without Python or internet. On Linux/macOS, substitute `python3 -m venv .venv` and `.venv/bin/python` for the first two Python commands. The generated fixture uses a fixed random seed.

## Use real historical archives

Source: [Rijden de Treinen train archive](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0. Monthly files from 2023 onwards are published as compressed CSV. Download from the original provider and keep the raw data out of Git. The downloader below follows the URL pattern verified from the source listing, but network retrieval and full-file parsing have not yet been tested on a real archive. You can manually download the files instead.

```powershell
.\.venv\Scripts\python.exe -m railnet.cli download 2025-08
.\.venv\Scripts\python.exe -m railnet.cli download 2025-09
.\.venv\Scripts\python.exe -m railnet.cli normalize data/services-2025-08.csv.gz data/services-2025-09.csv.gz --source-kind historical --output data/stops.csv
.\.venv\Scripts\python.exe -m railnet.cli evaluate data/stops.csv --output reports/metrics.json
.\.venv\Scripts\python.exe -m railnet.cli route data/stops.csv HFD UT 2025-09-25T08:00:00+02:00 --deadline 100 --output reports/routes.json
.\.venv\Scripts\python.exe -m railnet.dashboard --metrics reports/metrics.json --routes reports/routes.json --output dashboard/historical.html
```

Station codes must match the archive's actual codes (the CLI uppercases input; the archive adapter uppercases station codes). For a real date, the algorithm searches available historical scheduled services; it does not fetch today's timetable. Monthly datasets may require considerable RAM/time; start with one month and then scale. A route may be absent or have insufficient sample support. A model may perform worse than its baseline; report that rather than tuning on the held-out test set.

## Initial synthetic benchmark

60 generated service dates, 9,180 labeled departures, 1,836 held-out departures, 15 sample journey alternatives. All numbers are illustrative fixture outcomes only.

| Method | Disruption Brier | Multiclass log loss | Disruption ROC AUC |
|---|---:|---:|---:|
| Global historical rate | 0.230 | 0.800 | 0.500 |
| Smoothed station/type historical rate | 0.226 | 0.790 | 0.584 |
| Calibrated logistic model | 0.215 | 0.774 | 0.648 |

See `reports/demo_metrics.json` and `reports/demo_routes.json` for full metrics and assumptions.

## Architecture

```text
Rijden de Treinen compressed CSV (or generated fixture)
  -> validated, normalized stops + checksum manifest
       |-> leakage-aware feature extraction
       |   -> chronological train/validation/test
       |   -> logistic model + calibration + baseline metrics
       |
       |-> scheduled timetable candidate search
           -> historical joint endpoint outcomes before query date
           -> Monte Carlo simulation and deadline ranking
                    |
                    v
              standalone HTML research console
```

## Roadmap

See the research protocol included in the separate local archive. Before making any CV performance claims, run actual archive evaluation, validate the route probabilities on held-out journeys, quantify uncertainty, publish reproducible benchmarks and document personal contributions. Later releases can add weather and disruption events, rolling forecasts, correlated network disruption, live data ingestion, scalable timetable routing and a map-based UI.

## RailNet Refunds (v0.2)

A local-only, commission-free candidate scanner for completed NS journeys. See
refund workflow and data contract in the separate local archive. Run the synthetic example:

```sh
python -m railnet.refunds scan examples/refund_journeys.csv --synthetic --as-of 2026-11-28T12:00:00+01:00
```

This does not connect to your card or submit claims; use the official NS flow.

Try `python -m railnet.predict --demo` for an individual scheduled-departure estimate. See the forecasting protocol for archive-backed queries and abstention rules.

## v0.4 adaptive research experiment

The first [real-data benchmark](https://github.com/DH4410/RailNet-AI/actions/runs/46152223125) completed on 87,130 held-out July departure observations. The global historical baseline had Brier 0.06428; rolling 0.06944; logistic 0.06877; boosted 0.06835. Boosted ROC AUC 0.6563 versus 0.5 for global. Better risk ranking did not establish better calibration. The selected logistic model's improvement over rolling had a 95% interval spanning zero. See [adaptive forecasting protocol](docs/ADAPTIVE.md) for a new six-month experiment with a later October holdout, shorter history windows, separate calibration and validation phases, baseline-inclusive selection, and drift diagnostics. The new experiment passed CI; see [verified October results](docs/ADAPTIVE_RESULTS_2026_10.md). It is not a live forecasting product.

## Next-station forecasting (v0.5)

Run `python -m railnet.nowcast --synthetic` after installing the forecasting requirements. See [the nowcast protocol](docs/NOWCAST.md) for the real-data experiment, issue-time information restrictions and conditional evaluation population. [GitHub Actions](https://github.com/DH4410/RailNet-AI/actions) publishes aggregate validation artifacts; no private travel data is used.

## Network comparison reports

Run `python -m railnet.benchmark_report reports/network_ablation.json --output reports/network_ablation.md` to turn a v0.7 aggregate JSON report into Markdown. The report validates candidate selection, per-horizon counts and model comparison arithmetic, and labels synthetic data clearly. See the [network ablation protocol](docs/NETWORK_ABLATION.md) for historical input and output filenames.
