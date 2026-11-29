# Raw InfoPlus movement adapter

## Sources and rationale

- [GOVI realtime feed access](https://govi.nu/realtime.html): the public best-effort NS InfoPlus ZeroMQ stream, DVS4 and RIT5 envelopes. Fair use permits at most one connection per consumer per stream. Use registered access and follow the current provider agreement for production.
- [NS DVS publication rules v2.1, 30 August 2023](https://data.ndovloket.nl/docs/infoplus/DVS/Publicatiedocument%20DVS%20voor%20NDOV_2.1%20.pdf), section 4.3: raw train status 5 is departed, while status 0/1/2 is unknown/approaching/at station. The publication rules allow display software to synthesize a departed status after a timeout; **RailNet never does this**. Modification 32 denotes a cancelled departure; 50–52 can describe non-realtime/mixed/replacement services. Those reports are excluded.
- [Official RIT v5 schema archive](https://data.ndovloket.nl/docs/infoplus/RIT/RIT-v5-wsdl-xsd.zip): [schema audit run](https://github.com/DH4410/RailNet-AI/actions/runs/46184027600) verified the product namespace urn:ns:cdm:reisinformatie:data:rit:5 (archive SHA-256 969d78adb283ea48fa8c4b0b41b1caba9d365e42a8545d65be04d61eed921879). Parser validates the exact envelope-specific namespaces, including required fields inside the product.
- [GoTrain source](https://github.com/rijdendetreinen/gotrain/tree/140a0f50fea9d90843fdb17b96b4efcc67e9b258): reference for gzip multipart envelope, raw DVS/RIT XML field structure and planned-vs-current timetable semantics. The independent Python implementation does not embed or copy GoTrain source. Its REST output omits some raw flags, so a REST departure record is not sufficient here.
- [Rijden de Treinen archive data dictionary](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0: train type names, operator, service-date identity, planned timestamps and integer-minute outcome delays. The public source archives derive from related provider data, not independent sensor ground truth.

## Initial supported scope

The adapter deliberately supports only single-part NS Intercity and Sprinter services with unchanged stop patterns. It reads raw gzipped XML and requires explicit DVS status 5, exact departure-delay field, planned and reported times consistent within 60 seconds, and a fresh provider timestamp/collector receipt. It never uses an upcoming board estimate as a completed event, never derives status from elapsed time, and rejects mismatched train numbers, unsupported modifications, cancellations, non-realtime/replacement trains, special-service flags, and stale/future reports. A direct no-boarding flag at the final planned arrival-only stop is permitted: this concerns boarding availability, not a departure from that terminal. Intermediate no-boarding restrictions, other positive flags and unknown flag values still reject the schedule. See the [RitInfo publication document v1.3](https://data.ndovloket.nl/docs/infoplus/RIT/Publicatiedocument%20RITI%20voor%20NDOV%201.3.pdf), section 3, rule 10. Train type mapping is limited to IC -> Intercity and SPR -> Sprinter; this is a documented assumption that needs verification against the actual feed and archive category distribution.

RIT schedules must be received before the departure report, have a valid producer timestamp and expiry, contain one logical service part, and have identical actual and planned stop flags. Only planned arrival/departure fields are used as model inputs; actual future delays are ignored. Station and departure time must match exactly. Duplicate origins are skipped in the current capture process, even if a schedule appears afterward. Newer invalid/conflicting timetable messages invalidate an older usable entry. Both caches are bounded; evictions and rejections are counted. A restarted process does not remember rejected origins, but the prospective ledger still prevents replacing an already recorded origin. Station identity validation accepts one ASCII letter or two to ten ASCII alphanumeric characters. The one-letter extension is supported by verified frozen training rows for G and O; non-ASCII aliases are rejected. This is a syntax check, not a station registry. All other exact schedule and event checks remain.

The data is **provider-reported departure evidence**, not an independently measured movement timestamp. Raw DVS time plus exact delay is a reconstruction. The current public TCP feed is best effort, not authenticated or encrypted end-to-end. Treat every prospective cohort as external-adapter-unverified until actual feed, timing, category and matching audits establish the contract. Do not equate a successful connection with verified arrival prediction accuracy.

## One bounded diagnostic

Python 3.12:

```sh
python -m pip install -r requirements-live.txt
python -m pytest -q tests/test_infoplus.py
python -m railnet.infoplus_capture --duration-seconds 45 --max-messages 3000 --output reports/infoplus_diagnostic.json
```

This opens one subscriber, subscribes to DVS4 and RIT5 on the same connection, and closes it after a bounded duration or message count. No automatic reconnect loop, no continuous scheduler and no passenger data. The CLI acquires an exclusive lock in data/infoplus-subscriber.lock; it refuses overlapping invocations in the same project directory. After a crash, inspect the PID and ensure the old process has stopped before removing a stale lock. This does not enforce fair use across multiple machines. The diagnostic only prints aggregate counts, including eligible departed reports, schedules, reconciled requests and categorized rejection reasons. The audit separates rejection counts by envelope, uses fixed category/flag buckets rather than arbitrary provider text, and distinguishes missing prior schedule messages from ineligible prior schedules. Cache overlap measured at the end of capture is explicitly noncausal and cannot cause a prediction or retry. Zero received messages is an explicit unsuccessful connectivity diagnostic. A short cold-cache run may have no matched schedules; do not infer the network is down from that alone. The [GitHub diagnostic workflow](../.github/workflows/infoplus-diagnostic.yml) runs once on creation/change of that workflow file and can be manually dispatched; do not run it while another subscriber for the same consumer is active. It does not publish raw feed messages.

## Experimental prospective recording

Use a trusted frozen v0.9 model and the [registered prediction cohort](PROSPECTIVE.md) procedure with provider `ndov-infoplus-raw`. After registration and only during the cohort's capture period:

```sh
python -m railnet.infoplus_capture --duration-seconds 300 --max-messages 50000 --db data/prospective.sqlite --model-dir models/research-v09 --cohort YOUR_COHORT
```

This optional local path uses the frozen predictor and append-only ledger; no training or retrospective outcomes are loaded. The first accepted record retains input and model fingerprints plus SHA-256 of both raw decompressed source messages, their producer timestamps and schedule expiry. These hashes do not authenticate the feed and cannot reconstruct original messages. For a trustworthy production study, retain verifiable raw-source evidence separately (or signed hashes with externally timestamped logs), audit complete event coverage, confirm timing and category equivalence, and use an authorized stable feed deployment. Registered captures may run for up to fifteen minutes in one connection and must fit inside the pre-registered cohort. The short capture is not a permanent collector. This adapter does not predict cancellations or handle entire passenger itineraries.

## Validation

Generated test fixtures cover status, missing and contradictory delay, unsupported flags, schedule expiration, renumbering, out-of-order and conflicting versions, duplicate origins, gzip/XML bounds and future-delay isolation. An optional fixed-artifact test exercises the whole DVS/RIT-to-model-to-ledger path on fabricated messages without retraining. No test fixture is real train movement evidence. The connectivity diagnostic is separate and must not be presented as model-performance validation.

## First real-feed diagnostic

[Run 46183883911](https://github.com/DH4410/RailNet-AI/actions/runs/46183883911) received 295 messages in 45 seconds: 250 DVS messages, 21 eligible departure reports, 219 not-departed reports, and 45 RIT namespace rejections. No timetable was matched and no model prediction was recorded. The namespace issue was traced to the official RIT v5 schema and corrected; the [follow-up diagnostic](https://github.com/DH4410/RailNet-AI/actions/runs/46184101757) is separate and does not tune the model.

## Schema-corrected diagnostic and shadow inference

[Run 46184101757](https://github.com/DH4410/RailNet-AI/actions/runs/46184101757) received 600 messages over 120 seconds (496 DVS, 104 RIT), including 47 eligible departure reports. There were no matched requests and no eligible cached timetable. The aggregate reasons included unsupported operator/type and service flags; this does not establish which individual conditions caused those failures. The follow-up adds stage-specific diagnostics and the narrow terminal-arrival exception above. It does not alter model training or use later schedule information to reissue predictions.

The optional `--shadow-model-dir models/reference-v09` mode loads a trusted frozen historical bundle and runs inference at actual receipt/decision time for causally matched requests. It is mutually exclusive with the registered prediction ledger. Only aggregate attempted/successful calls and per-horizon estimate/abstention counts and the bundle fingerprint are published; individual live forecasts, train identities, raw feed messages and outcomes are not exported. A prediction whose arrival is already past at computation completion is counted as noncausal, not estimated. The workflow downloads the exact previously validated artifact from run 46156101137 and runs a single bounded ten-minute connection. A successful shadow prediction is a technical integration result, not a prospective evaluation. It does not establish adapter authenticity, broad service coverage, or accuracy. No recurring polling or retraining is configured.

## First real-feed predictions and subsequent audit

The [first successful real-feed inference results](LIVE_INFERENCE_RESULTS.md) record 73 estimated arrival horizons from 22 matched departures. The majority of unmatched eligible departures had no prior timetable message. The ten-minute diagnostic adds fixed elapsed-time coverage windows and a fingerprint-matched training feature-support audit. It never uses the end-of-capture cache to issue earlier predictions. No model changes or outcome-based feature choices are made.

## One-command local prospective pilot

Run only where you have authorized access to the feed, with no overlapping subscriber for the same consumer. Keep the output directory under `private/` (ignored by Git), or another access-controlled location. Create the parent directory first and supply a new, nonexistent pilot directory:

```sh
python -m railnet.prospective_pilot --model-dir models/reference-v09 --directory private/pilot-001 --duration-seconds 600 --max-messages 30000
```

This registers a future cohort before opening the subscriber, saves the plan, runs one bounded connection, and preserves `predictions.sqlite`, `plan.json`, and `capture-summary.json` locally. The cohort has a fixed five-second registration lead and fifteen-second completion margin. It includes cold-start misses and all accepted predictions; no retries, automatic extension, or recurring job. The summary explicitly reports empty or failed captures and checks the ledger count against the capture report. Do not upload the individual prediction ledger to the public repository. Once matching official archive outcomes are available, follow [prospective evaluation](PROSPECTIVE.md). The public feed remains external-adapter-unverified, and a short pilot cannot establish representative accuracy.

## Paired cache warm-up audit

[Verified results](CACHE_WARMUP_RESULTS.md): 46 versus 35 matches on the same 109 eligible reports (42.20% versus 32.11%). This is one bounded outcome-free comparison, not a generalization or accuracy result.

The [paired cache diagnostic](../.github/workflows/cache-warmup.yml) compares warm and cold timetable caches using one connection and identical evaluation receipts. One branch receives the first fixed five minutes of messages and retains the schedule cache, while the other starts with no schedule entries at the five-minute boundary. Both exclude previously seen warm-up departure origins, so neither branch retries an earlier eligible origin. Then both receive every subsequent message for five minutes with identical receipt timestamps. The report reconciles both-matched, warm-only, cold-only and neither-matched counts against the same eligible DVS-report denominator. Newer invalid timetable versions can invalidate a previously accepted schedule; the warmed branch cannot bypass expiry or stale-source checks. A partial or empty diagnostic is reported as such, and only aggregate statistics are uploaded. This is an outcome-free matching feasibility study, not a model accuracy or model selection experiment. It does not alter the prospective pilot or run continuous polling.

The [first sealed pilot results](PROSPECTIVE_PILOT_RESULTS_2026_11_28.md) document successful private recovery of 26 original records, exact reproduction of all 80 estimated horizons, and the outcome-free precision comparison. The trained model and original feature transformation remain frozen.


## Optional registered five-minute cache warm-up

The same-receipt comparison found 46 rather than 35 matches out of 109 eligible reports with a five-minute prefix. This is a feasibility observation, not a basis for tuning the warm-up duration or changing the frozen model. New private pilots may explicitly declare the same fixed warm-up, without modifying the already preserved cold-start cohort:

```sh
python -m railnet.prospective_pilot --model-dir models/reference-v09 --directory private/pilot-warm-001 --duration-seconds 600 --warmup-seconds 300 --max-messages 30000
```

The duration is the **total connected time**, including the warm-up; the example has 300 seconds of warm-up and 300 seconds of forecast collection. Warm-up is optional (default zero) and only the fixed 300-second variant is supported. It must be shorter than the total bounded duration (maximum 900 seconds). The plan is saved before the connection starts. One reconciler sees both phases; all earlier eligible departure origins remain marked as seen even when no forecast was recorded. No inference or ledger record is emitted during warm-up, and newer invalid or expired schedules still invalidate prior entries. No extra connection or retrospective reissue is permitted.

The capture summary reconciles warm-up and active counts against all receipts. The evaluator preserves the original full-session recorded/eligible denominator and separately reports the active-window denominator, suppressed warm-up matches and incomplete duration flags. The sealing verifier rejects records with receipt timestamps during the registered warm-up. Existing cold-start artifacts remain readable; their absent phase metadata is not reconstructed. The warm-up implementation is tested with fabricated feed events. Additional genuine warmed cohorts and later complete archive outcomes remain necessary to measure live coverage and accuracy. There is no automatic new pilot or recurring capture.


## Distinct departure-opportunity accounting

New bounded captures include an additional `origin_coverage` object, separating eligible provider receipts from distinct scheduled origin keys. Duplicate eligible reports never increase the distinct-origin denominator. The number of retained origin keys must match the deduplicated full-session count; if not, rates are withheld. The active phase reports matching and, for ledger mode only, recording fractions among distinct origins. The full-session denominator still includes all prefix opportunities. Diagnostic and shadow runs do not report a misleading zero recording rate.

The paired audit schema 2 also reports distinct warm/cold matching fractions, prefix matches suppressed by the warm-up gate, and a same-cache continuous-matching counterfactual. This counterfactual measures only matching opportunities, not inference throughput or prediction quality. Existing receipt-level metrics are retained unchanged; old sealed reports without the new evidence are not reinterpreted. The optional new coverage block is checked against capture counters when sealing/recovering a pilot and carried into later evaluation. No model parameters, forecast status definitions, or outcome matching rules change.
