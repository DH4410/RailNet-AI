# Model replay and portable research bundles

RailNet v0.8 writes four native CatBoost model files and a JSON manifest when training with `--model-dir`. The manifest freezes validation-selected point estimators by horizon, interval calibration, model feature order, checksums, and the training-only graph. Baselines are supported as well as native models. Model files remain out of Git; download the trusted `trajectory-research-models` artifact from a successful trajectory-ablation GitHub Actions run. Never load arbitrary third-party model files. SHA-256 validates consistency with the manifest, not authenticity.

## Synthetic smoke test

With the Python 3.12 environment from [the trajectory benchmark](TRAJECTORY_ABLATION.md):

```sh
python -m railnet.trajectory_ablation --synthetic --model-dir models/demo --output reports/demo_trajectory.json
python -m railnet.replay --synthetic --model-dir models/demo --output reports/demo_replay.json
python -m railnet.replay_report reports/demo_replay.json --output reports/demo_replay.html
```

The first command requires a new output directory. The second loads the exported models (no retraining) and chooses an available observed origin on the synthetic test date. The third renders the JSON as a self-contained HTML report: open the generated file in a browser. It displays the scheduled and predicted arrivals, delay interval, selected model and observation counts in Amsterdam local time. No external scripts or services are used. Synthetic and historical output are explicitly distinguished.

## Historical replay

Extract the historical bundle from the trusted run, keeping its manifest and model files together. Use public stop archives matching the desired service date and, if replaying just after midnight at the beginning of a month, the previous month's file for preceding context. The manifest determines the training context-sampling modulus. The sampled service IDs may not cover every train; do not treat absent services as cancelled.

For example, list sampled issueable origins at Hoofddorp on August 15, 2025:

```sh
python -m railnet.replay data/services-2025-08.csv.gz --model-dir models/historical --date 2025-08-15 --station HFD --list
```

Choose the returned service ID and origin stop ID and substitute both placeholders:

```sh
python -m railnet.replay data/services-2025-08.csv.gz --model-dir models/historical --date 2025-08-15 --service-id YOUR_SERVICE_ID --origin-stop-id YOUR_STOP_ID --output reports/example_replay.json
```

Output includes current observed origin delay, forecast horizons, selected model names, estimated target arrival delays, arrival timestamps, calibrated intervals, and the number of supporting prior/neighbor observations. Model selection and calibration come from the manifest, not from the queried target outcome. The raw delay interval is preserved, and the displayed lower arrival bound is floored at the issue timestamp when needed; physically impossible point estimates lead to explicit abstention instead of a fabricated arrival.

## Important limits

The archive replay accepts only issueable observed origin departures after the model's evaluation boundary. It removes future target labels before inference and uses strict time windows for reconstructed context and prior observations. A two-minute buffer is an assumption, not measured feed latency. This is not a connection to live NS data, a current timetable API, a cancellation forecast or a passenger journey planner. It estimates delays conditional on completed arrival. The latest benchmark only supports empirical evaluation on its declared holdout, not arbitrary future dates. Use a matching CatBoost version; the manifest's checksum and feature-name checks do not make untrusted binaries safe.
