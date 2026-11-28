"""Fixed monitoring thresholds: flag problems for review, never retrain.

These are engineering review thresholds, not statistical significance tests.
The thresholds must be fixed before prospective cohort collection.
"""
from __future__ import annotations

MIN_MONTH_ROWS=500
MIN_MONTH_DAYS=14
MIN_LATE_ROWS=100
MIN_LATE_DAYS=7
COVERAGE_TOLERANCE=.05


def assess(scores,late_scores):
    """Assess one horizon/month; sparse observations never imply a pass."""
    if scores["rows"]<MIN_MONTH_ROWS or scores["service_days"]<MIN_MONTH_DAYS:
        return {"status":"insufficient_support","flags":[],
                "late_group_status":"not_assessed","late_group_flags":[]}
    flags=[]
    if scores["model_mae_minutes"]>scores["persistence_mae_minutes"]:
        flags.append("model_worse_than_persistence")
    for c in (.9,.95):
        if scores["intervals"][str(c)]["coverage"]<c-COVERAGE_TOLERANCE:
            flags.append(f"coverage_below_review_threshold_{c:g}")
    late_flags=[]
    if late_scores["rows"]<MIN_LATE_ROWS or late_scores["service_days"]<MIN_LATE_DAYS:
        late_status="insufficient_support"
    else:
        if late_scores["model_mae_minutes"]>late_scores["persistence_mae_minutes"]:
            late_flags.append("late_model_worse_than_persistence")
        for c in (.9,.95):
            if late_scores["intervals"][str(c)]["coverage"]<c-COVERAGE_TOLERANCE:
                late_flags.append(f"late_coverage_below_review_threshold_{c:g}")
        late_status="review" if late_flags else "no_threshold_breach"
    return {"status":"review" if flags or late_flags else
            ("partial_support" if late_status=="insufficient_support" else "no_threshold_breach"),
            "flags":flags,"late_group_status":late_status,"late_group_flags":late_flags}


def protocol():
    return {"minimum_month_rows":MIN_MONTH_ROWS,"minimum_month_service_days":MIN_MONTH_DAYS,
            "minimum_late_rows":MIN_LATE_ROWS,"minimum_late_service_days":MIN_LATE_DAYS,
            "coverage_shortfall_tolerance":COVERAGE_TOLERANCE,
            "action":"manual review only; never automatic model selection or retraining",
            "interpretation":"descriptive screening, not statistical significance or proof of generalization"}
