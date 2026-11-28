# Sealed prospective pilot and outcome-free precision audit

## First registered cloud capture

[Run 46190491207](https://github.com/DH4410/RailNet-AI/actions/runs/46190491207) launches one pre-registered five-minute capture with the frozen v0.9 research bundle (training-only run 46156101137). It runs contract tests before connecting, shares the existing single-subscriber GitHub concurrency group, and does not run on a recurring schedule. The job skips rerun attempts rather than repeating the same pilot. The local pilot plan includes the cold-start period, the fixed capture duration, the model fingerprint and the original cohort timestamps. It never uses future outcomes or retrains.

The runner does not publish an individual plaintext train forecast or database. It verifies the recorded plan, summary and SQLite ledger, packages only those three files, and encrypts the archive before artifact upload. Only the receiver public key is committed; the private receiver key is kept outside GitHub. Encryption uses a random AES-256-GCM key, a fresh 96-bit nonce and RSA-OAEP with SHA-256/MGF1-SHA256 wrapping. Metadata is authenticated as associated data. A SHA-256 fingerprint identifies the public key. Decryption fails closed on a different key or altered ciphertext. Anyone possessing the public key could encrypt a new package, so this is confidentiality and integrity protection, not sender authentication. Retain the original successful workflow run, encrypted artifact and reported ciphertext/record digests as provenance. The source stream is best effort and unauthenticated.

Receiver fingerprint for the first pilot: `b34d3fdde9b5d56bcf1477798bac34d04308dbdae99b2e71752978186b3bfa78`. Do not put the corresponding private key in the repository, workflow logs, environment files, or a public upload. Store it privately; losing it makes the encrypted artifact unrecoverable. Download the encrypted artifact before its configured retention expires (90 days, subject to repository settings). Do not use the first pilot workflow as a recurring capture service. The workflow path triggers a new bounded capture if changed on main, so coordinate any edits to avoid unintended additional connections.

## Recover privately

Install the optional dependencies and create a private parent directory:

```sh
python -m pip install -r requirements-pilot.txt
```

Download the artifact `sealed-prospective-pilot` from the successful run, extract its ZIP to obtain `sealed-pilot.json`, and place the receiver's private PEM file in a secure directory outside the repository. Choose a new nonexistent recovery directory under an existing private parent:

```sh
python -m railnet.pilot_seal unseal --package sealed-pilot.json --private-key PATH_TO_PRIVATE_KEY.pem --directory private/pilot-recovered
```

The command verifies the key fingerprint, authenticated encryption, exact allowed archive members, plan/summary identity, SQLite integrity and every ledger record. It refuses to overwrite an existing destination. No raw passenger records are involved; nevertheless preserve the individual forecast ledger privately. The receiver key is not needed to run future local unencrypted pilots on a trusted local machine.

## Outcome-free numerical sensitivity

The [ten-minute diagnostic](LIVE_INFERENCE_RESULTS.md) found that 228/246 issueable rows contained fractional-minute origin delay; historical training input had whole-minute values. The [archive documentation](https://www.rijdendetreinen.nl/en/open-data/train-archive) defines delays in minutes, but does not state the precise rounding transformation. Do not silently change the live model input encoding.

With a recovered ledger and the exact trusted frozen bundle:

```sh
python -m railnet.precision_sensitivity --db private/pilot-recovered/predictions.sqlite --cohort pilot --model-dir models/reference-v09 --output private/precision-sensitivity.json
```

This reproduces the saved original model point, interval and feature fingerprint first. It compares two fixed hypothetical encodings: floor to the lower integer minute, and nearest minute with ties toward positive infinity. It changes only the observed delay input and corresponding persistence residual/risk group, keeping the event-hour, timetable runtime and categories fixed. Report aggregate changes in points and intervals, risk-group changes and hypothetical past-arrival estimates. No future labels are loaded, the ledger is not modified, and no encoding is selected from this diagnostic. These perturbations do not prove which transformation represents the historical archive or improves accuracy.

## Score after the required archive months end

Obtain the complete original monthly Rijden de Treinen service archives (CC BY 4.0) covering both the capture's Amsterdam-local months and the recorded explicit service-date months. For a November-only pilot the expected archive is `services-2026-11.csv.gz`. Do not evaluate a partial November archive before the month ends; wait until the source publishes the complete archive. A structurally complete calendar is not independent proof of finality.

```sh
python -m railnet.pilot_evaluation data/services-2026-11.csv.gz --directory private/pilot-recovered --output private/pilot-evaluation.json
```

The wrapper validates the registered plan and ledger, requires exactly the monthly input files, checks all service dates in each archive, checks input hashes before and after matching, and runs the existing exact origin/target identity and completed-event evaluation. It reports the entire captured-eligible-report-to-record-to-score funnel, all dispositions, model versus persistence error, intervals, subgroup metrics and minimum-support review flags. Empty or failed captures and unavailable denominators remain visible. A five-minute pilot is necessarily a small feasibility sample and cannot establish representative network-wide live accuracy. Do not tune against this cohort or select alternate encodings using its outcomes. A new prospective experiment must be registered before collecting new data.

## Validation

The offline frozen-artifact CI runs tests for encryption and wrong-key rejection, tampering, plan and ledger reconciliation, complete-calendar and denominator safeguards, and the entire native-model-to-sealed-ledger-to-fabricated-outcome path. Fabricated inputs/outcomes are contract tests, not real-world accuracy measurements.


## One-command private retrieval and scoring

The optional evaluator derives the exact required service months from the verified original ledger and registered cohort, refusing to fetch any month that has not ended in Europe/Amsterdam:

```sh
python -m railnet.pilot_outcomes --directory private/pilot-recovered --cache-dir data/outcomes --output private/pilot-evaluation.json
```

It requests only the corresponding public HTTPS archive URL, without uploading ledger data, following redirects, or polling. The download is bounded and validated for gzip integrity, size, CSV schema and all service dates before installation. It will not overwrite a cached file; an existing cache is checked and explicitly identified as local, not independently authenticated. If the official publication is missing or incomplete, no evaluation report is written. The evaluator preserves the original exact-identity scoring rules and records archive checksums, retrieval provenance and the captured-to-scored funnel. A complete calendar is not proof of provider finality. No new model selection or training occurs. Keep the recovered ledger and report private.
