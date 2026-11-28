# Point-in-time railway data and prospective evaluation

## Provider and access

The [NS API developer portal](https://apiportal.ns.nl/) offers timetable and travel information to registered developers. Follow the [starter guide](https://apiportal.ns.nl/startersguide), obtain an authorized Reisinformatie API product subscription, and comply with its current quota and [terms](https://apiportal.ns.nl/voorwaarden). This is separate from Mijn NS or OV-chipkaart data. No passenger account is needed.

RailNet implements an independent client for the v2 departure board endpoint based on the published API ecosystem (see the [aquatix/ns-api client](https://github.com/aquatix/ns-api) for another implementation). The exact provider contract still requires verification with an authorized key. NS may revise its schemas or limits. RailNet does not copy third-party code or use the NS logo.

Alternative for a larger continuous network: [GoTrain](https://github.com/rijdendetreinen/gotrain), a GPL-3.0 standalone server consuming NDOV InfoPlus messages and exposing a REST API. Its [documentation](https://github.com/rijdendetreinen/gotrain/blob/main/README.md) explains the feed, warm-up and service status. A future adapter may consume an independently operated instance after verifying feed access, licensing and actual event-state semantics. No GoTrain code is embedded here.

## Capture (one bounded round, not automatic polling)

Install Python 3.12. Set `NS_API_KEY` in your local environment using your authorized developer key. Do not send it in chat, store it in source, expose it in browser JS, or commit it to GitHub. Data and SQLite files are ignored by Git.

```sh
python -m railnet.ns_snapshots --db data/ns_snapshots.sqlite capture --station HFD --station SHL --max-journeys 25
```

The collector uses a fixed HTTPS endpoint, subscription header, bounded response size and timeout, no redirects and no automatic retries. It permits up to ten stations in one invocation with at least five seconds between requests; the operator must also respect their actual product quota. HTTP 401/403/429 cause sanitized failures rather than repeated requests.

Each snapshot records request start and collector receipt in UTC, provider name, planned and provider-reported departure timestamps, explicit cancellation flag (or unknown), train number, carrier, and a schema-rejection count. Provider `actualDateTime` may contain an estimate, not a confirmed event. All rows explicitly have `is_confirmed_departure=false`; absent estimates never become zero delay. No service date is inferred from clock time. Raw passenger records, headers and credentials are not stored. Snapshot timestamps reflect local collector receipt, not guaranteed provider production time or freshness.

The append-only local SQLite collection permits point-in-time queries. A future or stale snapshot is never returned as available.

```sh
python -m railnet.ns_snapshots --db data/ns_snapshots.sqlite as-of --station HFD --issue-time 2026-11-28T13:00:00+01:00 --max-age-seconds 120
```

Use a timestamp corresponding to a capture you actually made. The command abstains if no matching prior snapshot exists. An available snapshot is a captured board, not a confirmation that trains have moved.

## Later outcome evaluation

Once public archive data covering the captured dates are available, obtain the original files from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0. Include the preceding service-date month when necessary around midnight.

```sh
python -m railnet.live_evaluation data/services-2026-11.csv.gz --db data/ns_snapshots.sqlite --output reports/live_evaluation.json
```

The evaluator is deliberately strict. It matches station code, single numeric train number, normalized operator, and exact scheduled UTC departure. It does not infer a train's service date from a snapshot, match nearby times or parse ambiguous multi-number services. It rejects duplicate matching archive rows and missing archive service/stop IDs. Receipt timestamp must be before the known completed departure to score the estimate. Select the latest captured receipt in each predeclared scheduled lead interval [0,5), [5,15), [15,30), [30,60) minutes, without using outcome labels. Conflicting board rows at the selected receipt are excluded.

The report separates unmatched, ambiguous, unknown and post-departure records; cancellation confusion counts; and completed departures with an available provider delay estimate. Compare provider MAE/RMSE/bias with scheduled-zero MAE on the same rows, reporting estimate coverage. Lead bins and observations are correlated. No archived departure value is used as a model feature before it was captured. The archive is finalized provider-derived information, not an independent sensor-level ground truth.

## Remaining live ML requirements

Neither the historical arrival models nor this departure-board evaluator is a live arrival forecast service. The existing models require a confirmed upstream departure, an unambiguous future schedule, and (where used) preceding observed events. A departure board is insufficient evidence to satisfy those feature contracts. Before prospective ML evaluation, establish a timestamped completed-event and schedule feed, reconcile service IDs, capture predictions with immutable model/feature versions and issue times, and attach labels only after outcomes are finalized. Freeze the model and protocol before collecting prospective scores; report failures and abstentions. Never use prospective test labels to tune a model and then claim an independent test.

The collector and evaluator are tested with mock/synthetic data. A real authenticated NS capture and prospective evaluation have not been performed in this repository. No continuous collection is configured or running.
