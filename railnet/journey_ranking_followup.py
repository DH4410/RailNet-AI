"""Fixed later-month replication of the unchanged historical ranking policy.

Keep July outside this follow-up and fit only on the original May–June
development archives. Lock all August–October schedule-only choices before
reading any follow-up outcome fields. This is retrospective research.
"""
import argparse
import hashlib
import json
from pathlib import Path

from . import journey_ranking as ranking
from .journey_outcomes import evaluate, read_endpoints, requested, summarize

DEVELOPMENT_MONTHS = ("2026-05", "2026-06")
FOLLOWUP_MONTHS = ("2026-08", "2026-09", "2026-10")
ORIGINAL_REPLICATION_MONTH = "2026-07"


def digest(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def model_digest(model):
    # Tuple feature keys cannot be JSON object keys; canonicalize them as rows.
    return digest([
        [[list(key), counts] for key, counts in sorted(component.items())]
        for component in model
    ])


def run(paths):
    paths = list(map(Path, paths))
    by_name = {p.name: p for p in paths}
    expected = {
        f"services-{month}.csv.gz"
        for month in DEVELOPMENT_MONTHS + FOLLOWUP_MONTHS
    }
    if len(paths) != len(expected) or set(by_name) != expected:
        raise ValueError("Supply the exact May–June and August–October archives; exclude July")

    training = []
    development = []
    for month in DEVELOPMENT_MONTHS:
        path = by_name[f"services-{month}.csv.gz"]
        schedules, inputs = ranking.prepare(path, month)
        raw = read_endpoints([path], inputs, requested(schedules))
        scored, audit = evaluate(schedules, raw)
        training.extend(scored)
        development.append({
            "month": month,
            "inputs": inputs,
            "endpoint_audit": audit,
            "queries": len(scored),
            "outcomes": summarize([o for entry in scored for o in entry["outcomes"]]),
        })

    # Match the original training cutoff, not merely the first later month.
    model = ranking.fit(training, before_month=ORIGINAL_REPLICATION_MONTH)
    frozen_model_sha256 = model_digest(model)
    prepared = []
    for month in FOLLOWUP_MONTHS:
        path = by_name[f"services-{month}.csv.gz"]
        schedules, inputs = ranking.prepare(path, month)
        locked = [ranking.select(model, report) for report in schedules]
        prepared.append((month, path, schedules, inputs, locked))

    # All three months are locked before reading the first follow-up outcome.
    selection_sha256 = digest([
        {"month": month, "locked": locked}
        for month, _, _, _, locked in prepared
    ])
    monthly = []
    pooled_scored, pooled_locked = [], []
    for month, path, schedules, inputs, locked in prepared:
        raw = read_endpoints([path], inputs, requested(schedules))
        scored, audit = evaluate(schedules, raw)
        monthly.append({
            "month": month,
            "inputs": inputs,
            "endpoint_audit": audit,
            "queries": len(scored),
            "locked_selection_sha256": digest(locked),
            **ranking.score_locked(scored, locked),
        })
        pooled_scored.extend(scored)
        pooled_locked.extend(locked)

    return {
        "schema": "railnet-journey-ranking-followup-1",
        "source_kind": "historical_archive",
        "protocol": {
            "development_months": list(DEVELOPMENT_MONTHS),
            "excluded_original_replication_month": ORIGINAL_REPLICATION_MONTH,
            "followup_months": list(FOLLOWUP_MONTHS),
            "queries": [list(q) for q in ranking.QUERIES],
            "query_days": "Mondays and Thursdays, dates 8–28",
            "candidate_limit": ranking.LIMIT,
            "minimum_known": ranking.MIN_KNOWN,
            "minimum_days": ranking.MIN_DAYS,
            "minimum_completeness": ranking.MIN_COMPLETENESS,
            "prior_strength": ranking.PRIOR_STRENGTH,
            "minimum_probability_gain": ranking.MIN_GAIN,
            "maximum_planned_arrival_penalty_minutes": ranking.MAX_PLANNED_PENALTY,
        },
        "development": development,
        "frozen_frequency_model_sha256": frozen_model_sha256,
        "locked_followup_selection_sha256": selection_sha256,
        "monthly": monthly,
        # Pool underlying records; do not average differently sized month means.
        "pooled": {"queries": len(pooled_scored),
                   **ranking.score_locked(pooled_scored, pooled_locked)},
        "limitations": (
            "Fixed retrospective follow-up selected after seeing the July experiment. "
            "Not an untouched model holdout, a prospectively witnessed seal or live accuracy. "
            "Archive schedules may have been revised; endpoint feasibility is not passenger ground truth. "
            "Candidate itineraries overlap and local dates are not necessarily independent. "
            "No tuning, refitting on follow-up months or automatic policy promotion."
        ),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    report = run(args.archives)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps(report, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
