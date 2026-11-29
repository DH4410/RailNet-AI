# Research release checklist

This is a research prototype. Finishing the code and validating a public live passenger service are distinct milestones. The checklist is a proposed engineering definition of done, not a declaration that all gates passed.

| Component | Evidence/status | Remaining gate |
|---|---|---|
| Historical scheduled disruption model | Verified adaptive benchmark | Reproduce on a new chronological period before any promotion |
| Frozen arrival delay model and intervals | Verified March–April 2025 holdout; checksummed training-only bundle | Keep frozen until an independently planned evaluation supports change |
| Historical commute analysis | Verified complete Aug–Oct 2026 archives, chronological screen, and [full-grid offline dashboard](https://github.com/DH4410/RailNet-AI/actions/runs/46300936836) | Re-run on future completed archives as needed |
| Live feed adapter | Bounded real-feed inference and paired cache experiment | Replicate fixed warm-up, investigate coverage and provider verification |
| Prospective evaluation | First sealed cohort recovered and forecasts reproduced | Complete November 2026 archive publication, verified private cohort recovery, original-rule scoring |
| Arrival monitor | Offline snapshot with synthetic and private ledger support | Real operational availability and freshness evidence |
| Passenger journey planning | [Verified scheduled direct/one-transfer search](https://github.com/DH4410/RailNet-AI/actions/runs/46301084928) | [Joint outcome comparison verified](JOURNEY_RANKING_RESULTS_2026_05_07.md); group method did not improve the baseline. Retain timetable-only default; further independent validation needed. |
| Operations and deployment | CI and bounded diagnostic runs | Decide permitted feed use, deployment environment, security/privacy controls, incident response and ongoing service validation |
| Refund helper | Separate local archive only | Optional distinct feature; validate current eligibility rules and keep passenger data private |

No holdout-derived architecture selection, invented delay causes, live accuracy claims from inference counts, or passenger-facing probability claims before the corresponding evidence exists. Use separate development and later evaluation data. A successful CI run is necessary but does not establish operational forecast quality.

## External blockers

The original November 28, 2026 prospective pilot cannot yet be scored under its registered protocol until the complete November service archive is available. The recovered sealed pilot and its receiver key must remain privately accessible. Publication timing is controlled by the archive provider. A short best-effort capture alone cannot establish representative live performance. A future service would also require an authorized and reliably available point-in-time feed.

## Release notes

The public repository currently represents the v0.9 research line, not a production deployment. Historical commute reporting is an independent descriptive tool. For the evidence links and per-horizon scores see [README](../README.md), [generalization results](GENERALIZATION_RESULTS_2025_03_04.md) and [prospective pilot results](PROSPECTIVE_PILOT_RESULTS_2026_11_28.md).
