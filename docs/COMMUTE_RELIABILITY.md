# Historical commute reliability audit

The audit is descriptive and uses complete monthly service archives from [Rijden de Treinen](https://www.rijdendetreinen.nl/en/open-data/train-archive), CC BY 4.0. It covers Hoofddorp arrivals/departures and direct services in both directions between Leiden Centraal and Hoofddorp. It is not a forecast of the next train, a transfer planner or evidence of disruption causes.

## Reproduce

Install NumPy 2.2.6 and pandas 2.3.3 and use the exact complete monthly files, kept outside Git.

```sh
python -m railnet.commute_audit data/services-2026-08.csv.gz data/services-2026-09.csv.gz data/services-2026-10.csv.gz --output reports/commute-audit.json
```

The [historical audit workflow](../.github/workflows/commute-audit.yml) downloads and verifies these three files and publishes the JSON report. It also runs when the audit implementation changes. The report includes input SHA-256 hashes, identity quarantines, scheduled/known/unknown counts, cancellation and delay counts, and known-outcome rates. Unknown outcomes are not classified as successful travel. Missing-outcome bounds assign all unknown outcomes to the best and worst possible categories; these are **identification bounds, not confidence intervals**.

## Recurring weekday and time screen (schema 3)

The fixed grid consists of Monday through Friday and twelve two-hour local-time windows per day. Each candidate is compared with **other times on the same weekday in the same archive month**. Groups are disjoint. Both groups must have at least 20 known observations, at least three distinct local dates with known outcomes and at least 90% known-outcome completeness.

Disruption is cancellation or at least five minutes of completed-event delay. The lower bound on the risk difference assumes every unknown in the candidate is undisrupted and every unknown in its comparison is disrupted.

1. With at least three complete archive months, select candidate windows only if their conservative lower excess is at least five percentage points in **every earlier month**.
2. Freeze the candidate set and order by its smallest earlier-month lower excess. Ties use fixed weekday and period order.
3. Assess all selected windows in the latest month. Report replicated only if support requirements are met and the conservative lower excess is strictly positive; otherwise report non-replication or insufficient support. A complete month with no observations remains in the comparison calendar.

The fixed support rules are engineering choices, not statistical significance thresholds. A chronological retrospective check on already-accessible archives is not an untouched ML holdout. The report does not adjust for service type, train frequency, construction works, repeated trains or correlated disruptions; other times can have a different service mix. The thresholds are not fitted to the latest-month results. Do not select or calibrate the arrival model using this screen. The exact train times, cancellation reasons and passenger outcomes are not inferred.

## Tests

```sh
python -m pytest -q tests/test_commute_audit.py tests/test_commute_patterns.py
```

Fabricated fixtures check nonfinite delay rejection, numeric flags, duplicate identities, incomplete months, endpoint cancellation, chronological selection independence and missing-outcome support.


## Offline dashboard (schema 4)

The audit now exports a complete calendar grid (seven local weekdays by twelve two-hour windows), both pooled and for each declared archive month. It includes zero-observation cells, known/unknown outcomes, distinct local dates, cancelled and late-completed counts, and worst-case missing-outcome bounds. Pooled distinct dates are counted directly, not summed across archive months. The earlier schema-3 recurring-pattern algorithm is unchanged.

```sh
python -m railnet.commute_dashboard reports/commute-audit.json --output reports/commute-dashboard.html
```

Open the HTML file directly in a browser. The static page is accessible without JavaScript, accounts, API credentials or network requests. Choose a station/direction, expand a weekday and compare windows. The dashboard verifies that pooled, monthly and cell counts reconcile before rendering. Sparse cells show their counts and support status, not a headline rate. The report never substitutes zero for a missing estimate. Monthly supported rates use the same fixed support gate as the pooled view.

The workflow publishes both JSON and HTML as the `commute-audit` artifact. The compact Actions log omits the full calendar grid; it is available in the JSON artifact. The report is a retrospective archive view, not a current timetable or a live journey recommendation.

Verified [real-data dashboard artifact](https://github.com/DH4410/RailNet-AI/actions/runs/46300936836/artifacts/15325629487) and [223 passing regression tests, 6 skipped](https://github.com/DH4410/RailNet-AI/actions/runs/46301116260) on the dashboard branch.
