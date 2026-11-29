# Verified historical commute results: August–October 2026

Source: [completed historical workflow](https://github.com/DH4410/RailNet-AI/actions/runs/46280618233), commit [65c7f60](https://github.com/DH4410/RailNet-AI/commit/65c7f60c199b88a2d672790afdad4a39263fad78). The [regression run](https://github.com/DH4410/RailNet-AI/actions/runs/46280628243) reported 213 passed, 6 skipped. The archive data were not sampled. The source is Rijden de Treinen, CC BY 4.0. All numbers below are taken from the completed schema-3 audit, not a forecast.

| Scope | Planned events | Known | Cancelled | Completed 5+ min late | Combined disruption |
|---|---:|---:|---:|---:|---:|
| Hoofddorp departures | 25,756 | 25,756 | 1,252 | 1,056 | 8.96% |
| Hoofddorp arrivals | 25,788 | 25,788 | 1,276 | 1,243 | 9.77% |
| Hoofddorp to Leiden | 5,560 | 5,560 | 362 | 267 | 11.31% |
| Leiden to Hoofddorp | 5,555 | 5,555 | 347 | 215 | 10.12% |

The four scopes overlap and must not be added together. The two direct journey directions contain 11,115 planned journeys combined. All selected rows with usable planned event times had known outcome labels. Across the two station codes there were 98,791 selected stop rows, zero quarantined identities and zero ambiguous station rows. Missing planned times and trains omitted from the original schedule remain outside the denominator.

## Fixed chronological screen

Candidate selection used August and September; replication was October. Only 7 of 13 candidate windows replicated; the comparison is to other times on the same weekday in the same scope and month. No new threshold was selected after examining the replication results.

| Scope | Selected | Replicated |
|---|---:|---:|
| Hoofddorp departures | 4 | 2 |
| Hoofddorp arrivals | 4 | 3 |
| Hoofddorp to Leiden | 4 | 1 |
| Leiden to Hoofddorp | 1 | 1 |

| Replicated scope and local time | Smallest August/September lower excess (pp) | October excess (pp) |
|---|---:|---:|
| Hoofddorp departures, Wednesday 04:00–06:00 | 14.73 | 16.23 |
| Hoofddorp departures, Thursday 20:00–22:00 | 6.03 | 0.98 |
| Hoofddorp arrivals, Wednesday 04:00–06:00 | 17.10 | 12.05 |
| Hoofddorp arrivals, Thursday 20:00–22:00 | 7.95 | 0.58 |
| Hoofddorp arrivals, Thursday 18:00–20:00 | 6.82 | 0.69 |
| Hoofddorp to Leiden, Thursday 18:00–20:00 | 11.16 | 6.17 |
| Leiden to Hoofddorp, Monday 16:00–18:00 | 5.57 | 2.80 |

These are descriptive percentage-point differences, not statistical significance or independent train counts. Several replicated October differences were small, and non-replication is important evidence against treating pooled historical hotspots as stable. The archives do not establish whether the causes were maintenance, weather, staffing or other events. The results are not used to select the frozen arrival model.

## Archive provenance

- `services-2026-08.csv.gz`: `38e4d46293d656f7b477003e1f368626ea563799e4120c2313487386592e7832`
- `services-2026-09.csv.gz`: `d0ea262fc8bc79b78f2ef05f93651daebc32576ef421b392cd8acaa5f594374e`
- `services-2026-10.csv.gz`: `7d113a91381a792bf205b8eee27137d40a7cd9e44cddaf27ab824b278b270a9d`

See [the fixed protocol](COMMUTE_RELIABILITY.md). Schema 4 adds presentation and complete calendar tables, not a different screening algorithm.
