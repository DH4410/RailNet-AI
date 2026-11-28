# Prospective evaluation contract (v0.9, frozen model)

The [verified training-only artifact](https://github.com/DH4410/RailNet-AI/actions/runs/46156101137) independently selected timetable CatBoost at every horizon. It loaded zero final-test rows. The model stays frozen; this work does not tune it, retrain it or claim improved accuracy. See [generalization results](GENERALIZATION_RESULTS_2025_03_04.md).

## Information contract

`railnet.prospective.FrozenPredictor` accepts a normalized ordered service timetable, a single explicitly completed departure and adapter receipt timestamps. It verifies the native bundle and uses the same feature transformation as historical evaluation. Service date, operator and service type must map to the archive's training semantics; station codes must match the model vocabulary. Train identity is a single numeric train number. Do not infer the service date from a board or use its predicted departure as a completed event.

The input schema is `railnet-observed-service-1`. Exact fields only; no future target outcomes or arbitrary feature columns:

```json
{
  "schema": "railnet-observed-service-1",
  "source_kind": "external_adapter",
  "provider": "your-verified-completed-event-adapter",
  "service_date": "2026-12-01",
  "train_number": "123",
  "operator": "NS",
  "service_type": "IC",
  "schedule_received_at": "2026-12-01T10:00:00+01:00",
  "origin_index": 0,
  "stops": [
    {"station": "AA", "arrival": null, "departure": "2026-12-01T10:01:00+01:00"},
    {"station": "BB", "arrival": "2026-12-01T10:12:00+01:00", "departure": null}
  ],
  "departure": {
    "event_id": "example-only",
    "status": "confirmed_departure",
    "event_time": "2026-12-01T10:05:00+01:00",
    "received_at": "2026-12-01T10:05:01+01:00"
  }
}
```

This is fabricated schema documentation, not a genuine service or an input to submit to a real cohort. A trusted adapter must supply actual provider identities, actual completed movement evidence and collector-side receipt timestamps. The current module cannot authenticate those assertions. NS board estimates and finalized archive data are explicitly not live movement adapters.

The model's feature clock is the completed departure's event time (consistent with the historical model); the actual decision and recording times are separate. Any receipt after decision time is rejected. Fixed freshness limits: completed event no more than 120 seconds old and schedule snapshot no more than 900 seconds old. Missing horizons and stale inputs abstain. A predicted arrival at or before actual decision/record time abstains. The current adapter contract supports timetable CatBoost and the two simpler baselines; an architecture requiring additional train history is explicitly unsupported. It never substitutes an estimated departure for a confirmed departure. The live feature distribution and category mapping still require real-world verification.

## Register and record before outcomes

Use an independently trusted bundle and a new local database. A cohort must be registered before its start and have a fixed provider, model bundle digest and capture window (at most 93 days).

```sh
python -m railnet.prediction_ledger --db data/prospective.sqlite register --model-dir models/research-v09 --cohort pilot-1 --provider YOUR_ADAPTER --start YOUR_FUTURE_START_ISO --end YOUR_FUTURE_END_ISO
python -m railnet.prediction_ledger --db data/prospective.sqlite record --model-dir models/research-v09 --cohort pilot-1 data/observed_service.json
python -m railnet.prediction_ledger --db data/prospective.sqlite inspect --cohort pilot-1
```

The CLI uses the actual system clock, not a caller-supplied historical decision time. Record at first eligible observed origin; retries of identical inputs return the first stored record, and conflicting repeated origins or event IDs are rejected. The ledger records explicit abstentions, normalized inputs, feature and model fingerprints, event receipt, actual decision and recording times. SQLite constraints and triggers prevent ordinary modification/deletion/replacement. SHA-256 integrity checks are not cryptographic proof against someone who controls the database and application. Use external timestamping, signed logs and access-controlled storage for stronger evidence. Invalid input requests fail before recording, so this is not a full census of rejected upstream feed records.

## Score only after the cohort closes

Use original public Rijden de Treinen outcome archives (CC BY 4.0) covering service dates, after finalization. The evaluator matches exact service date, train number, carrier, station and scheduled UTC timestamp for both origin and target, and requires the same archive service identity. It cross-checks the recorded origin against a completed archived departure within 60 seconds (minute-rounded labels). Duplicates, schedule changes, mismatches, cancelled/unknown targets and arrivals before recording are separately counted. No nearest-time guessing. Only matched completed target arrivals after the actual prediction record time are scored. A missing record is never a cancellation. A cohort's coverage is conditional on captured records, not all scheduled trains.

```sh
python -m railnet.prospective_evaluation data/services-YYYY-MM.csv.gz --db data/prospective.sqlite --cohort pilot-1 --output reports/pilot-1.json
```

Report MAE, RMSE, bias, 90/95% interval coverage and width versus persistence on identical rows, with separate already-late (origin delay >=5 min) and monthly metrics. Include counts of unmatched and ambiguous records, abstentions, cancellations and unknowns. The archived source is finalized provider-derived information, not independent sensor ground truth.

## Fixed manual review triggers

Per horizon/month, require at least 500 scored forecasts across 14 service days before assessing overall performance. Require at least 100 already-late forecasts across seven service days for that subgroup. Flag MAE worse than persistence or empirical interval coverage more than five percentage points below nominal. Sparse data are explicitly insufficient, not a pass. These thresholds are predeclared engineering review triggers, not statistical significance tests. **Never retrain automatically.** A new architecture needs a separately registered evaluation protocol and new future data.

## Validation status

Synthetic tests check feature parity, exact timestamps, native inference, ledger integrity, matching, abstentions and monitoring. The separate [frozen artifact workflow](../.github/workflows/frozen-contract.yml) downloads the already-exported historical model and checks inference with fabricated adapter inputs, without training the historical model or accessing test outcomes. Neither test establishes live accuracy. An independently verified completed-event adapter, category mapping, real feed clock/freshness checks and prospective data collection remain prerequisites. No credentials, real passenger records or continuous collection are configured.


## Station-level as-of estimates

The read-only query interface exposes captured forecasts from a private registered ledger:

```sh
python -m railnet.station_arrivals --db private/pilot-recovered/predictions.sqlite --cohort pilot --station UT --as-of 2026-11-28T22:17:00+01:00 --coverage 0.9 --max-age-seconds 300
```

The example is a historical query into the first pilot, not a current timetable or a promise of results for Utrecht. Omit the explicit as-of time to query the current clock. Predictions recorded after the requested instant are excluded. The query groups exact target service date, station, train number, carrier and scheduled arrival UTC. It selects the latest record known at the requested time; conflicting same-time records are excluded, and a later abstention supersedes an older estimate. No fallback to a stale forecast or reissue from a later timetable is allowed. The maximum record age is five minutes (a conservative operational policy, not an empirically validated freshness threshold), and estimated arrivals must still lie after the requested time. Returns include source origin, forecast horizon, nominal interval, timestamps and explicit exclusion counts. Results after a cohort ends are marked closed. An empty result means no eligible captured estimates, not that no trains are running. Cancellation or route changes after prediction are not independently detected by this ledger query. Keep individual records private; this is a local interface, not a deployed public live board.
