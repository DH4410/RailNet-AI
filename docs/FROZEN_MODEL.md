# Frozen v0.9 research model bundle

The [generalization experiment](GENERALIZATION.md) uses three rolling development months, one independent calibration month and a two-month holdout. The [verified results](GENERALIZATION_RESULTS_2025_03_04.md) selected the simpler timetable CatBoost variant at all four horizons. These results do not authorize tuning or refitting on March–April 2025.

## Refit and export with the holdout physically absent

The [holdout-free workflow](../.github/workflows/train-only.yml) downloads only September 2024–February 2025. It does not retrieve the March or April test archives. It repeats the frozen rolling development gate, final training and calibration, then exports only selected native models plus baseline parameters and a JSON manifest. The manifest contains the input archive checksums, training dates, development scores, complete selection trace, feature order, interval calibration and model checksums.

Run with Python 3.12:

```sh
python -m pip install -r requirements-horizon.txt
python -m railnet.train_only data/services-2024-09.csv.gz data/services-2024-10.csv.gz data/services-2024-11.csv.gz data/services-2024-12.csv.gz data/services-2025-01.csv.gz data/services-2025-02.csv.gz --sample-mod 48 --model-dir models/research-v09
```

The output directory must not already exist. The program rejects missing dates or any input service dates outside the six-month development/calibration period. It cannot accept final-test data. Model binaries are generated artifacts, not checked into Git. Download them only from a trusted successful workflow run. Checksums verify consistency, not authenticity.

## Replay a frozen model

After exporting or downloading the bundle, list observed departures on an archived service date:

```sh
python -m railnet.generalization_replay data/services-2025-03.csv.gz --model-dir models/research-v09 --date 2025-03-15 --station HFD --list
```

Choose the returned service ID and origin stop ID:

```sh
python -m railnet.generalization_replay data/services-2025-03.csv.gz --model-dir models/research-v09 --date 2025-03-15 --service-id YOUR_SERVICE_ID --origin-stop-id YOUR_STOP_ID --coverage 0.9 --output reports/frozen_replay.json
```

Use either nominal coverage 0.9 or 0.95. The command verifies bundle source type, model file integrity, selected models against the development gate, feature order, and interval margins. It loads the model rather than retraining. The requested origin must be a known completed departure on or after the model's evaluation boundary. All future target outcomes are removed before prediction. Train history is used only if the validation-selected model needs it; network context is intentionally excluded from v0.9. Raw delay intervals are preserved; physically impossible arrival estimates abstain and lower arrival bounds floored at the observed departure are flagged.

The archive query defaults to all supplied services (not the model's 1-in-48 training sample). A replay on an unsampled service or outside the declared evaluation period is not proof of independently measured accuracy. The report marks the declared holdout period but does not assert that a particular replay was a scored test row. Models forecast conditional completed arrivals, not cancellations, whole passenger journeys or live train movements.

## Generated fixture smoke test

```sh
python -m railnet.train_only --synthetic --model-dir models/demo-v09
python -m railnet.generalization_replay --synthetic --model-dir models/demo-v09
```

Synthetic and historical bundles cannot be mixed. The generated examples are not Dutch railway performance.

## Production gate

Use the [point-in-time capture and prospective evaluation](LIVE_DATA.md) contract before any live ML accuracy claim. The NS departure-board collector provides provider estimates, not confirmed movement observations. Do not feed estimates into a model trained on completed departure delays as if they were confirmed events. Prospective model evaluation requires a verified completed-event feed and a frozen prediction ledger. Report abstentions, uncertainty, missing support, bias and performance on already-delayed trains; do not silently optimize against the now-inspected holdout.
