# Historical timetable journey search

This is a deterministic timetable-only comparator for later reliability-aware route planning. It is not a live timetable or an actual travel recommendation.

The initial scope is NS Intercity and Sprinter services with unambiguous station and scheduled-stop identities, direct journeys, or one transfer at a common station. The search reads **only** schedule columns from complete historical monthly Rijden de Treinen archives (CC BY 4.0). Scheduled times may have been retrospectively revised; the archive does not prove availability at the original query time.

```sh
python -m pip install numpy==2.2.6 pandas==2.3.3
python -m railnet.timetable_journeys data/services-2026-10.csv.gz --origin LEDN --destination HFD --start 2026-10-12T07:00:00+02:00 --output reports/journeys.json
```

A query must specify an explicit timezone offset. The default horizon is 240 minutes with a 90-minute first departure window, five-minute minimum and 90-minute maximum scheduled transfer time. Use `--max-transfers 0` for direct-only results. The search supports at most six hours, one transfer and 50 returned alternatives; it fails rather than silently truncating enumeration at the candidate safety bound. Candidate totals are reported before the requested output limit.

Previous-day service dates are included for midnight crossings, and the complete monthly archives covering all relevant service dates must be supplied. Only completed calendar months are accepted. Input checksums and row-level exclusion totals are recorded. An ambiguous planned service is quarantined in full, rather than bridging missing or malformed stops. Other operators and service categories are excluded; transfer alternatives may not revisit a station.

The search ranks candidates by earliest scheduled arrival, then fewer transfers, then later scheduled departure, then stable service identity. All planned times are returned in UTC with explicit offsets. No actual departure/arrival delays or cancellation flags are read or used, even if those columns exist in an archive. There are no estimated probabilities or assumptions that a scheduled journey actually operated.

## Validation

Fabricated regression fixtures check the exact minimum transfer boundary, direct and one-transfer alternatives, outcome-independence, malformed services, output limits, complete months, explicit timezones and after-midnight service dates. The [historical timetable workflow](../.github/workflows/timetable-journeys.yml) downloads a real completed month and checks route timing and ordering invariants on two Dutch station pairs.

## Verified real-data integration

The [October 2026 integration run](https://github.com/DH4410/RailNet-AI/actions/runs/46301084928) passed all five dedicated tests and real-data timing/ordering checks. Both queries used 2026-10-12 07:00 Amsterdam time, the same fixed default constraints, and 7,202 validated services (74,391 scheduled stop rows; 552 malformed-service rows quarantined; 42,778 out-of-scope rows). Leiden to Hoofddorp yielded 339 candidate combinations and Leiden to Utrecht 1,036; each output returned the first 20. The numbers count itinerary combinations, not unique trains or feasible observed journeys. The [full regression suite](https://github.com/DH4410/RailNet-AI/actions/runs/46301092387) reported 218 passed, 6 skipped on the planner branch. The integration used a newer transitive NumPy version and emitted deprecation warnings; the standalone workflow now pins the project's existing NumPy 2.2.6 version alongside pandas 2.3.3 for consistent subsequent runs.

## Future reliability-aware planner

This is a baseline rather than a probabilistic planner. The next steps are strict historical endpoint outcome matching for both legs, joint (not independent) delay and cancellation observations, explicit unknown-outcome coverage, and chronological validation of probability estimates and ranking against this fixed timetable-only baseline. Platform availability, actual walking time, accessibility, tickets, missed connections, alternative operators and current disruptions are outside this first implementation. Do not mix the conditional arrival-delay model's outputs with a journey success probability without validation.

## Offline journey comparison

Convert a completed search result to a standalone HTML report:

```sh
python -m railnet.timetable_report reports/journeys.json --output reports/journeys.html
python -m railnet.timetable_report --demo --output reports/demo-journeys.html
```

Open the HTML file locally. It shows candidate counts and the query window,
scheduled arrival/departure times in Europe/Amsterdam (including the local
date and timezone), scheduled journey and transfer times, wait from query, and
expandable train details. Synthetic demonstrations are clearly labeled; the
renderer does not fetch current schedules or infer any train reliability. It
checks the displayed schedule relationships, ordering, and source metadata
before rendering, but does not authenticate the input archive or claim that
the trains operated. Existing output files are never overwritten.

The historical timetable integration workflow now publishes HTML alongside
the original JSON reports for both station pairs.

### Browser acceptance checks

The timetable integration workflow also opens the generated synthetic demo and
both historical HTML reports in Chromium. It verifies source labels and counts,
keyboard and pointer interaction with the expandable train details, no horizontal
overflow at desktop/390 px/320 px viewport widths, no page errors, and no
automatic external HTTP(S) requests. Desktop and mobile PNG screenshots are
published alongside the fixed reports for visual inspection.
