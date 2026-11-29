# Joint historical journey outcomes and reliability ranking

This is a fixed exploratory experiment on completed monthly archives, separate from the frozen arrival-delay model. The observed target is a **joint itinerary feasibility proxy**, not passenger tracking or live train predictions. Scheduled times may have been retrospectively revised. No route is guaranteed to operate.

## Outcome protocol

Candidate search reads only scheduled fields. After all candidate choices have been generated, the evaluator reads arrival/departure delay and cancellation fields from the same archive hashes. Each endpoint must match service date, archive service ID, station, train number, operator, service category and scheduled event time. Duplicate endpoint identities are rejected, not resolved in favor of a convenient outcome.

The outcome is successful if both endpoints of each leg are known and noncancelled, actual events occur in sensible order, the first departure is at or after the query time, any transfer has at least the fixed minimum actual time, and final arrival occurs by the common query deadline. Otherwise distinguish cancellations, missed initial departures, missed transfers, late arrivals, unknown endpoint identities/outcomes and inconsistent event order. Unknowns remain unknown, with worst-case missing-outcome bounds. Minute-rounded historical delays can change the apparent classification close to a time boundary. There is no assumption of independent legs or a hypothetical replacement train after a missed connection.

## Frozen chronological comparison

Development uses May and June 2026, and the later July 2026 archive is used for replication. For each month, Mondays and Thursdays falling on dates 8–28 are queried at fixed local times:

| Route | Local start | Common arrival deadline | First departure window |
|---|---|---|---|
| Leiden to Hoofddorp | 07:00 | +60 min | +40 min |
| Hoofddorp to Leiden | 16:00 | +60 min | +40 min |
| Leiden to Utrecht | 07:00 | +100 min | +40 min |

For every query use the existing timetable ranker, at most 20 returned candidates, zero or one transfer, fixed 5–90 minute scheduled transfer constraints. These are engineering choices, not fit to July. Candidate itineraries share trains and are correlated; days, not individual candidate counts, are the relevant independent-support proxy.

The baseline probability is a Laplace-smoothed route-specific frequency of deadline success among known development candidates. The comparison groups candidates by route, direct versus transfer-margin bin (5–9, 10–19, 20+ minutes), and scheduled deadline-slack bin (0–9, 10–19, 20+ minutes), shrinking group estimates toward the route estimate using ten pseudo-observations. Both group and route require at least 30 known outcomes across six dates and 90% completeness; unsupported groups fall back to the route rate and unsupported routes abstain.

Select the earliest-arrival itinerary by default. Change it only if a group-supported alternative has at least a two-percentage-point improvement over the original predicted success and arrives at most 15 scheduled minutes later. Ties retain schedule ordering. The selection for **every July query** is locked before the July outcome columns are opened. No re-ranking after labels. Assess Brier score against the route-rate baseline on the same supported, known candidates, including date-equal-weight Brier; compare actual deadline-success proxies for the two locked choices on paired known queries. Report unknown pairs, total outcome coverage and changes even if the reliability method performs worse.

This is not a statistically independent or untouched model holdout, an optimized deployment policy, or a claim that the group method should replace timetable ranking. Do not select thresholds after inspecting July. A later evaluation requires a fresh protocol and later archive period. The small fixed weekday set, overlapping itineraries, missing transfers beyond the modeled margin, unobserved platforms and passenger conditions limit generalization.

## Reproduce

```sh
python -m pip install numpy==2.2.6 pandas==2.3.3 pytest
python -m pytest -q tests/test_timetable_journeys.py tests/test_journey_outcomes.py tests/test_journey_ranking.py
python -m railnet.journey_ranking data/services-2026-05.csv.gz data/services-2026-06.csv.gz data/services-2026-07.csv.gz --output reports/journey-ranking.json
```

Source: Rijden de Treinen, CC BY 4.0, complete monthly archives. The workflow publishes aggregate results only. The original November prospective pilot and all frozen arrival model parameters remain unchanged.
