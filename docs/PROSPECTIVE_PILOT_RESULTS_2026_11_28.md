# First sealed prospective pilot: recovered and independently reproduced

Source: [completed registered capture run 46190491207](https://github.com/DH4410/RailNet-AI/actions/runs/46190491207), [encrypted artifact 15281940849](https://github.com/DH4410/RailNet-AI/actions/runs/46190491207/artifacts/15281940849), frozen model [training-only run 46156101137](https://github.com/DH4410/RailNet-AI/actions/runs/46156101137). The capture occurred November 28, 2026, 21:14:20–21:19:20 UTC (22:14–22:19 Amsterdam time), after registration. No model fitting or outcome labels were involved.

## Capture funnel

| Metric | Count |
|---|---:|
| Received feed messages | 1,576 |
| DVS messages | 1,315 |
| RIT messages | 261 |
| Eligible departed-status reports | 104 |
| Causally matched and recorded origins | 26 |
| No prior RIT message | 75 |
| Prior RIT schedule ineligible | 3 |
| Estimated arrival horizons | 80 |
| Unavailable horizons | 24 |

The recorded fraction is 25% of captured eligible reports, not a population-wide coverage rate. All 26 matched requests were recorded. This short cold-cache sample cannot establish representative accuracy. The public best-effort feed is not independently authenticated.

## Independent local recovery and reproduction

The encrypted artifact was downloaded, its ZIP hash compared with the completed Actions upload log, and the ciphertext package hash compared with the seal log. The receiver's private key was used only in the local analysis environment, never in GitHub or the repository. AES-GCM authentication succeeded. The recovered package contained only the declared three files. SQLite quick_check succeeded, the plan and cohort matched, every prediction checksum matched, and the ordered record digest reproduced the run's value. The original model archive was also downloaded, and its manifest and native model hashes matched. CatBoost 1.2.8 was used, consistent with the training manifest.

- ZIP SHA-256: `735ac8a8465183f94a4d6f0bfc857591b65a88826ea204f65cd9a77f0bbf6e44`
- Encrypted JSON SHA-256: `b57f94e902799c3fa7b54309457228a13f988a41bd312e4688882abc4f099be8`
- Ordered record digest: `e8e93b9c080826f21c3ac45c7a60fd7c912bfff870b08f9a744505a45fe0273b`
- Frozen manifest digest: `e94994a9894cf48bd048bb7bb87f2f1f406514d093378ca3b9c8043174e0beb8`

An independent local calculation reconstructed the original numerical/categorical features from normalized requests, verified all 80 saved feature hashes, reproduced all 80 original point forecasts exactly (maximum difference 0 minutes), and checked both 90/95% interval bounds to numerical tolerance 1e-8 minutes. Receipt-to-record elapsed time had median 21.44 ms, 90th percentile 27.97 ms and maximum 29.82 ms in the recorded sample. This includes application processing after feed receipt, not provider/network latency.

## Outcome-free precision sensitivity

All 80 estimated horizons had fractional-minute departure delays. Compare two predeclared hypothetical encodings to the unchanged original prediction: floor and nearest-minute (half-up). Only the delay input, corresponding residual baseline and risk group change. The observed-event hour, runtime and categories remain fixed.

| Stops ahead | Rows | Mean absolute change, floor (min) | Mean absolute change, nearest (min) |
|---:|---:|---:|---:|
| 1 | 26 | 0.4866 | 0.2346 |
| 2 | 25 | 0.3796 | 0.2327 |
| 3 | 19 | 0.2774 | 0.2351 |
| 5 | 10 | 0.3146 | 0.2417 |
| Pooled (correlated horizons) | 80 | 0.3820 | 0.2350 |

Floor produced mean signed point change -0.3133 minutes, maximum absolute change 0.9833 minutes, and average interval width change -0.3919 minutes for both nominal levels. Nearest produced mean signed point change -0.0158 minutes, maximum absolute change 0.4833 minutes, and no meaningful interval-width change. Neither variant changed the risk group or made a recorded forecast noncausal in this small sample. No target labels were loaded. Smaller change relative to the original is **not** evidence of greater accuracy, and the original model input encoding remains unchanged.

## Independent compatibility correction

The [ten-minute diagnostic's training profile artifact](https://github.com/DH4410/RailNet-AI/actions/runs/46188742211/artifacts/15280159301) contains single-letter station codes G and O in the frozen training set. For horizon one, G has 89 origin rows and 92 target rows; O has 169 origin rows and 173 target rows. The former live syntax validator rejected these identities. The correction accepts a single ASCII letter (plus the existing two-to-ten ASCII alphanumeric syntax), rejects non-ASCII aliases, and tests DVS/RIT, board and later identity matching. It is an input compatibility fix, not a model change; we cannot infer how many of the earlier invalid-station rejections it will resolve.

## Next outcome evaluation

Every recorded explicit service date was November 28, 2026. The complete original `services-2026-11.csv.gz` archive is needed after November ends and publication is available. The [complete-calendar evaluator](SEALED_PILOT.md) must score the original locked forecasts with the previously fixed rules and expose all match, cancellation, abstention and missing outcome counts. No architecture, rounding or calibration is selected from this small prospective sample. Keep the encrypted evidence and receiver key privately available; artifact retention is finite. No private keys, individual predictions, passenger records or decrypted database are published in this repository.
