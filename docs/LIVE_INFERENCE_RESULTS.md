# First real-feed frozen model inference

Verified source: [five-minute live shadow diagnostic, run 46187466647](https://github.com/DH4410/RailNet-AI/actions/runs/46187466647), commit [b9ac7af](https://github.com/DH4410/RailNet-AI/commit/b9ac7af81166c0871ee241a430b9118921ba0a7b). Provider: NDOV InfoPlus public best-effort DVS4/RIT5 stream. Frozen model manifest fingerprint: `e94994a9894cf48bd048bb7bb87f2f1f406514d093378ca3b9c8043174e0beb8`, from the original holdout-free training-only run. No model was retrained.

| Measure | Count |
|---|---:|
| Received messages | 1,755 |
| DVS messages | 1,386 |
| RIT messages | 369 |
| Eligible schedule messages | 240 |
| Eligible departed-status reports | 106 |
| Matched causal requests | 22 |
| Missing prior timetable message | 78 |
| Ineligible prior timetable | 6 |
| Successful frozen-model calls | 22 |
| Estimated arrival horizons | 73 |
| Unavailable horizons | 15 |

| Scheduled stops ahead | Estimated | Unavailable |
|---:|---:|---:|
| 1 | 22 | 0 |
| 2 | 21 | 1 |
| 3 | 19 | 3 |
| 5 | 11 | 11 |

All matched requests successfully passed inference. The 22/106 matched fraction (20.75%) is conditional on eligible departed-status reports in this short cold-cache diagnostic, not overall network coverage. An end-of-capture cache overlap of 35 eligible schedule keys across 106 origin keys is noncausal; it is not an achievable first-receipt forecast count. The parser counted 370 direct no-boarding flags at stops without a planned departure and eight at stops with a planned departure. The narrow terminal rule does not permit intermediate boarding restrictions.

The most frequent matching failure was no earlier RIT message for the service, rather than a rejected prior schedule. A longer single-subscriber diagnostic can investigate cold-start behavior without guessing a timetable or waiting for later data to reissue a forecast.

## Verified training-input reconstruction

[Run 46187578860](https://github.com/DH4410/RailNet-AI/actions/runs/46187578860) reconstructed the exact 206,957 final-training forecast rows from the manifest-verified December 2024 and January 2025 archives (sample modulus 48, through January 30). It did not fit a model or read holdout archives. The source is Rijden de Treinen, CC BY 4.0.

| Horizon | Final training rows | NS Intercity/Sprinter rows |
|---:|---:|---:|
| 1 | 64,571 | 42,078 |
| 2 | 56,923 | 37,658 |
| 3 | 49,500 | 33,371 |
| 5 | 35,963 | 25,381 |

Across all four horizons, 138,488 of 206,957 training rows use the initial adapter category labels, confirming substantial support for NS Intercity and Sprinter. The training-profile JSON contains all four horizons. Historical origin delays and scheduled runtimes are integer minutes. The exact raw DVS event timing may produce fractional or negative input delays, and the source archive documentation specifies minutes without explaining the precise rounding transformation. Do not select or change live feature rounding using outcome scores or assume second-level and archive-level data have identical distributions.

## Next diagnostic protocol

A single bounded ten-minute shadow capture measures the fixed first and second five-minute windows. Each records total messages, eligible schedules/departures, causal matches and inferred horizons; both windows are reported even if the second performs worse. The training profile now includes per-horizon station and operator/type/route support counts. Its fingerprint must match the model manifest. Live input counts are aggregated by support band, unseen categories, fractional/negative values and range exceedances, without retaining live train identities or changing predictions. No calibration or model-selection changes are made. Later-window differences may reflect traffic or service mix, not necessarily a causal cache warm-up benefit.

## Evidence boundary

This establishes technical operation of the frozen model on real-feed inputs, not verified accuracy, independent movement truth, or deployment readiness. The public stream is unauthenticated and best effort. Individual live shadow predictions and outcome labels were not retained, so this diagnostic cannot be retroactively scored. A future registered cohort must record predictions before later archive labels arrive, including exclusions and missing records. The model remains frozen.
