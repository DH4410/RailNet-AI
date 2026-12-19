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
