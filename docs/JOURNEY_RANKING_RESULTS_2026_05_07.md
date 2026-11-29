# Joint journey-ranking experiment: verified May–July 2026 results

Source: [completed historical workflow](https://github.com/DH4410/RailNet-AI/actions/runs/46307458340), commit [2a7fcbb](https://github.com/DH4410/RailNet-AI/commit/2a7fcbbd22ff0b2ec20ecd0ad1eb84990d918356). The dedicated suite passed 13 tests; the [full regression suite](https://github.com/DH4410/RailNet-AI/actions/runs/46307468324) passed 236 with six skipped. The [fixed protocol](JOURNEY_RANKING.md) was committed before the workflow loaded outcome data.

| Archive phase | Queries | Candidates | Known | Deadline success | Cancelled endpoint | Missed transfer | Completed late |
|---|---:|---:|---:|---:|---:|---:|---:|
| May development | 18 | 305 | 305 | 271 | 18 | 6 | 10 |
| June development | 18 | 340 | 340 | 274 | 51 | 14 | 1 |
| July replication | 18 | 350 | 350 | 302 | 40 | 8 | 0 |

No missed initial departures, ambiguous/unmatched identities, unknown endpoints or inconsistent actual order were reported for these candidates. There were 535, 586 and 569 distinct requested archive endpoints respectively; all matched uniquely. This is a joint feasibility proxy under the fixed transfer margin, not evidence that passengers boarded or that the archived timetable was published at the original query time.

| July probability metric (lower is better) | Route-rate comparator | Group or fallback |
|---|---:|---:|
| Candidate Brier | 0.12389156 | 0.12463735 |
| Equal-weight query-day Brier | 0.12410155 | 0.12485187 |

The group method changed five of 18 selected journeys, all in the Leiden–Utrecht scope. Both methods achieved deadline success in all 18 paired queries. No improved or worsened deadline outcome occurred. The later month covers only six distinct query days; candidates share trains and are not independent. There is no evidence of improved journey selection, and group Brier was slightly worse.

**Decision: do not promote the experimental group ranker.** Earliest scheduled arrival remains the default. Do not select different bins, margins, features or thresholds using July labels. Future experiments need a separately fixed protocol and a new evaluation period, with enough distinct dates, disrupted baseline choices, and paired actual arrival-time costs. Do not infer a live success probability from the above descriptive results.

Archive SHA-256 values:

- May: `ab445e2bece52d22a9b1e297e131dbf86f6cae71f8e05b84a3f391b026064f12`
- June: `4ce2138e9e678678f9725a8c6aca42b5a900fe07fa071c6bfc0d54fbe35f82b7`
- July: `691f21ae8625c3ca7101bded5a67dcabf2f1c79cdddbee001b41db745a61690a`

The frozen arrival-delay model and the previously recorded prospective pilot are unchanged.
