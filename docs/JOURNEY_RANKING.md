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

## Paired decision-effect audit

The replication report also records `paired_decision_effect`, without changing
any trained frequencies, thresholds, candidate enumeration, choice, or Brier
score. An effect of +0.03 means a three-percentage-point improvement of the
selected policy over the timetable policy in the specified historical query set,
not a forecast of future performance. Negative values favor the timetable policy.

- Known-pair means compare both choices on the same query, with a separate mean
  for queries where the policy actually changes the itinerary.
- Missing-outcome bounds allow every unknown binary outcome to be either success
  or failure. An unchanged itinerary contributes exactly zero to the difference,
  even if its outcome is unknown. A changed itinerary with only one known outcome
  gets the corresponding one-sided bounds; two unknown outcomes allow −1 to +1.
- Bounds are reported across all candidate-bearing queries, across changed
  queries only, and with equal weight per local query date, overall and by route.
  Empty queries are still counted separately in `paired_query_counts` and are
  not included in these policy-effect denominators. No eligible pairs yields
  null rather than a fabricated estimate.
- The bounds are conservative descriptions of missing labels, not statistical
  confidence intervals. Correlation between shared trains and a small number of
  query dates still limit inference. This audit is supplementary and must not
  be used to tune or promote the frozen ranking rule on July results.

A schedule-only SHA-256 fingerprint is stored with each locked selection so
scoring rejects a swapped query or reordered candidate list even if its length
is unchanged. This is an integrity check against accidental misalignment, not
a signed or externally witnessed prospective seal.

### Verified first paired-effect run

The [December 19, 2026 historical workflow](https://github.com/DH4410/RailNet-AI/actions/runs/50503619834)
reproduced the fixed May–July experiment on real archives. July had 350 known
candidate outcomes across 18 queries and six local dates; the timetable policy
and group policy each succeeded by the deadline on all 18 paired queries.
Five locked choices changed (all Leiden to Utrecht), with zero improvements,
zero worsenings and no missing paired outcomes. The overall and changed-only
missing-outcome difference bounds were both [0, 0]. The group/fallback Brier
score was 0.124637 versus 0.123892 for the route-rate baseline (lower is better).
These results do not support promotion or tuning on July. They describe a small,
retrospective, correlated query set, not live or future passenger performance.

### Arrival-time trade-off audit

The ranking report additionally measures the cost of each locked decision
in `paired_timing_effect`: the selected itinerary's scheduled arrival minus the
earliest-arrival timetable choice, in minutes. For two completed itinerary
proxies with known actual arrival times, it also measures the observed arrival
difference, including late completions. Positive differences mean later
arrival, negative differences mean earlier arrival. No delay is imputed for
cancellations, missed connections, unknown outcomes, or missing arrival times.

For all candidate-bearing queries and changed choices only, overall and by
route, the report gives the count, mean, median, minimum and maximum differences.
It separately reports the number of unavailable observed pairs, the number of
earlier/equal/later observed arrivals, and how often a changed itinerary was
scheduled later without a known improvement in deadline success. Equal binary
success does not establish equal travel time. These are descriptive itinerary
proxies, including the archive's minute-level precision limitations; they are
neither a new optimization objective nor a justification to retune July.

## Fixed August–October follow-up

The July comparison was small. The separate `journey_ranking_followup`
command evaluates the **unchanged** policy on August, September and October
2026, with the same three route/time queries, weekday/date plan, candidate
limits, support gates, probability gain and 15-minute maximum scheduled penalty.
The model is fitted once using the original May–June archives, with the original
July cutoff. July is explicitly excluded from inputs and is not used to tune
or refit the policy. All three months' schedule-only selections are locked
before opening any later-month outcome columns.

The JSON reports all existing candidate-level Brier, paired binary effects,
missing-outcome bounds, and observed/scheduled timing differences for each month
and for the pooled underlying queries (not an unweighted average of monthly
means). Archive checksums, a deterministic frequency-model fingerprint and
locked-choice fingerprints make repeated runs comparable. These fingerprints
are reproducibility checks, not externally witnessed prospective seals.

```sh
python -m railnet.journey_ranking_followup data/services-2026-05.csv.gz data/services-2026-06.csv.gz data/services-2026-08.csv.gz data/services-2026-09.csv.gz data/services-2026-10.csv.gz --output reports/journey-ranking-followup.json
```

The accompanying GitHub workflow obtains the same complete monthly source
archives, runs the regression tests and publishes the aggregate JSON. The
follow-up was defined after seeing the July result; it is a later historical
replication, **not** a pristine holdout or live accuracy result. The archive
periods have also been used elsewhere in the project's separate commute and
timetable studies. No model or ranking rule is promoted based on this analysis.
