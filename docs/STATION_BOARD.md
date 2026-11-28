# Station arrival monitor

RailNet's arrival monitor is a self-contained HTML **snapshot**, not a continuously updated timetable. It shows captured conditional-arrival estimates from the existing frozen-model ledger query. It does not retrain the model, connect to the railway feed or expose the original ledger.

## Try the illustrative interface

Run from the repository root with Python 3.12:

```sh
python -m pip install -r requirements-horizon.txt
python -m railnet.station_report --demo --output reports/station-board.html
```

Open the HTML file in a browser. The example uses fabricated requests and forecasts, is clearly marked as a synthetic demonstration, and is not a real timetable or a model-accuracy result. Choose a station, filter by train number or origin, and inspect scheduled/estimated arrival times, nominal prediction intervals, forecast horizon and observation age. Times use Europe/Amsterdam. The table is sorted by estimated arrival.

The [station-board workflow](../.github/workflows/station-board.yml) creates an illustrative HTML artifact and runs browser acceptance checks for station selection, filtering, empty states, responsive layout, and absence of external network requests. It publishes only generated fixture data.

## Generate a private snapshot of the registered ledger

After recovering the first pilot with the private receiver key, or running a local registered capture, use an existing private parent directory:

```sh
python -m railnet.station_report --db private/pilot-recovered/predictions.sqlite --cohort pilot --as-of 2026-11-28T22:17:00+01:00 --coverage 0.9 --output private/arrival-snapshot.html
```

Omit `--as-of` for a snapshot using the current clock; old records will usually be stale. The displayed time is always the actual requested cutoff, not the browser's current time. Set the nominal interval with `--coverage 0.9` or `--coverage 0.95`. The maximum accepted estimate age is 300 seconds; use `--max-age-seconds` to choose a stricter threshold. The per-station display limit defaults to 30 and can be set between 1 and 100. The report refuses to overwrite an existing file.

Only records known at the requested time enter the station catalog. The query delegates to the existing as-of station-arrival rules: exact target identity, latest eligible observation, explicit abstentions, no stale fallback, and no arrival estimate in the past at the cutoff. The report includes stale, abstained, ambiguous, past-estimate and display-limit exclusion counts. Its embedded JSON contains only the displayed station-query projections and aggregate counts, not raw requests, private keys, outcome labels, the SQLite database or passenger data. HTML delimiters are escaped; the interface uses text nodes and contains no external scripts, fonts or network requests.

**Keep genuine snapshots private.** They include individual service estimates and are not an anonymized report. The output is an ordinary HTML file, not encrypted storage. It remains unchanged when opened later and cannot detect a subsequent cancellation, reroute or arrival. Nominal interval coverage was historically evaluated, but prospective real-world accuracy remains unverified pending matching outcome archives. Empty results mean no eligible captured estimates, not no trains.

See [the first prospective pilot results](PROSPECTIVE_PILOT_RESULTS_2026_11_28.md) and [the station-level query contract](PROSPECTIVE.md#station-level-as-of-estimates).
