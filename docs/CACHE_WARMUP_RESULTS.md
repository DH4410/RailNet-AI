# Paired timetable-cache warm-up results

Verified [run 46191440149](https://github.com/DH4410/RailNet-AI/actions/runs/46191440149), commit [fcb4520](https://github.com/DH4410/RailNet-AI/commit/fcb45207bf5d0cde9241c68fe5b101feb901b235), [aggregate report artifact 15282471674](https://github.com/DH4410/RailNet-AI/actions/runs/46191440149/artifacts/15282471674). The single connection ran for 600 seconds with a fixed 300-second warm-up and 300-second paired evaluation. Prerequisite tests: 46 passed, two optional artifact tests skipped.

One reconciler retained the first five minutes of schedule messages; the comparison reconciler started with an empty schedule cache at the fixed boundary. Both retained the exclusion of already-seen warm-up departure origins. Both received identical subsequent messages and receipt times, used the same parser and expiry checks, and never waited for a future schedule to reissue an earlier forecast. No model predictions or outcome labels were needed.

| Capture phase | Warm-up | Evaluation |
|---|---:|---:|
| Received messages | 1,470 | 1,517 |
| Eligible departure reports | 112 | 109 |
| Eligible schedule messages | 181 | 148 |

Total messages: 2,987. Both windows completed. The warm-up cache retained 205 schedule keys (including ineligible entries) at the boundary.

## Matched evaluation receipts

| Paired outcome | Count |
|---|---:|
| Both matched | 35 |
| Warm only | 11 |
| Cold only | 0 |
| Neither matched | 63 |
| Eligible reports | 109 |

| Cache condition | Matches | Fraction |
|---|---:|---:|
| Cold | 35 | 32.11% |
| Warm | 46 | 42.20% |

Absolute difference: **10.09 percentage points**. Relative increase in matched receipts: 11/35 = 31.43%. This within-capture comparison holds the evaluation traffic constant, unlike comparing the first and second halves of a single capture.

The result supports investigating schedule-cache warm-up for a future registered deployment. It does not show that five minutes is an optimal warm-up length, that coverage will generalize to other times, or that the extra matched reports are accurate forecasts. The denominator is eligible received DVS reports, not a census of trains. Both branches retain strict identity, cancellation, route and freshness safeguards. No changes were made to the frozen arrival model, feature transformation or calibration. Do not tune a warm-up duration using this single sample; replicate a predeclared duration on new data and include warm-up costs and misses when assessing user-visible availability.

## Other observed change

The station-code compatibility fix preceded this experiment; neither window reported an invalid-station rejection. This is consistent with the previously identified single-letter syntax issue being resolved for these inputs, but does not establish that every prior invalid-station case was a valid single-letter code.

The complete November archive is still required to evaluate the already-preserved prospective pilot. This experiment is separate, and it has no arrival outcome or accuracy claim.
