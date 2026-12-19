"""Descriptive paired-policy effects for a fixed historical journey experiment.

Bounds assume only binary success labels. They are not confidence intervals or
passenger probabilities, and they never participate in itinerary selection.
"""
from collections import defaultdict


def decision_effect(outcomes, baseline, selected):
    """Return a conservative selected-minus-baseline effect for one query."""
    a = outcomes[baseline]["completed_by_deadline"]
    b = outcomes[selected]["completed_by_deadline"]
    if a not in (None, 0, 1) or b not in (None, 0, 1):
        raise ValueError("Outcome must be binary or unknown")
    known = a is not None and b is not None
    # The same itinerary cannot have two different outcomes, even if unknown.
    if baseline == selected:
        lower = upper = 0
    else:
        lower = (b if b is not None else 0) - (a if a is not None else 1)
        upper = (b if b is not None else 1) - (a if a is not None else 0)
    return {
        "changed": baseline != selected,
        "known_pair": known,
        "known_difference": b - a if known else None,
        "lower": lower,
        "upper": upper,
    }


def summarize_effects(records):
    """Summarize candidate-bearing queries, preserving their local-day clusters.

    Each record is (local day, decision effect). Empty searches have no policy
    choice and are excluded here; the caller separately counts those searches.
    """
    records = list(records)
    effects = [e for _, e in records]
    known = [e["known_difference"] for e in effects if e["known_pair"]]
    changed = [e for e in effects if e["changed"]]
    changed_known = [e["known_difference"] for e in changed if e["known_pair"]]
    by_day = defaultdict(list)
    for day, effect in records:
        by_day[day].append(effect)

    def mean(values):
        return sum(values) / len(values) if values else None

    def bounds(es):
        return [mean([e["lower"] for e in es]),
                mean([e["upper"] for e in es])] if es else None

    day_bounds = [bounds(es) for es in by_day.values()]
    return {
        "queries_with_candidates": len(effects),
        "local_query_days": len(by_day),
        "known_pairs": len(known),
        "unknown_pairs": len(effects) - len(known),
        "unknown_unchanged_pairs": sum(not e["changed"] and not e["known_pair"] for e in effects),
        "changed_queries": len(changed),
        "known_changed_pairs": len(changed_known),
        "known_pair_mean_difference": mean(known),
        "known_changed_pair_mean_difference": mean(changed_known),
        "all_query_missing_outcome_bounds": bounds(effects),
        "changed_query_missing_outcome_bounds": bounds(changed),
        "day_equal_weight_missing_outcome_bounds": (
            [mean([b[i] for b in day_bounds]) for i in (0, 1)]
            if day_bounds else None
        ),
    }


def timing_effect(search, outcomes, baseline, selected):
    """Measure planned and observed arrival differences for a locked query.

    The observed arrival proxy is comparable only when both itineraries
    completed, including late completions. Missing/uncompleted outcomes are
    excluded, not silently assigned a delay or the deadline.
    """
    from datetime import datetime

    def parse(value):
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.utcoffset() is None:
            raise ValueError("Expected offset-aware arrival timestamp")
        return dt

    journeys = search["journeys"]
    planned = (
        parse(journeys[selected]["scheduled_arrival_utc"])
        - parse(journeys[baseline]["scheduled_arrival_utc"])
    ).total_seconds() / 60
    if planned < 0:
        raise ValueError("Selected arrival precedes earliest-arrival baseline")

    a, b = outcomes[baseline], outcomes[selected]
    completed = {"completed_by_deadline", "completed_late"}
    actual = None
    if (a["status"] in completed and b["status"] in completed
        and a.get("actual_arrival_utc") is not None
        and b.get("actual_arrival_utc") is not None):
        actual = (parse(b["actual_arrival_utc"]) -
                  parse(a["actual_arrival_utc"])).total_seconds() / 60
    effect = decision_effect(outcomes, baseline, selected)
    return {
        "changed": effect["changed"],
        "planned_minutes": planned,
        "observed_minutes": actual,
        "later_without_known_deadline_gain": (
            effect["changed"] and planned > 0 and effect["known_pair"]
            and effect["known_difference"] <= 0
        ),
    }


def summarize_timing(records):
    """Report signed arrival differences with their explicit denominators."""
    from statistics import median

    records = list(records)
    changed = [r for r in records if r["changed"]]

    def summarize(rows):
        planned = [r["planned_minutes"] for r in rows]
        observed = [r["observed_minutes"] for r in rows
                    if r["observed_minutes"] is not None]

        def stats(values):
            return {
                "count": len(values),
                "mean": sum(values) / len(values) if values else None,
                "median": median(values) if values else None,
                "min": min(values) if values else None,
                "max": max(values) if values else None,
            }

        return {
            "queries": len(rows),
            "scheduled_arrival_difference_minutes": stats(planned),
            "observed_arrival_difference_minutes": stats(observed),
            "observed_unavailable_pairs": len(rows) - len(observed),
            "observed_selected_earlier": sum(v < 0 for v in observed),
            "observed_equal_arrival": sum(v == 0 for v in observed),
            "observed_selected_later": sum(v > 0 for v in observed),
            "scheduled_later_without_known_deadline_gain":
                sum(r["later_without_known_deadline_gain"] for r in rows),
        }

    return {"all_queries": summarize(records), "changed_queries": summarize(changed)}
