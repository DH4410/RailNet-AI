"""Deduplicated departure-opportunity accounting for bounded captures.

No train identifiers are exported. Retained origin-key cardinality verifies
the first-receipt denominator. Legacy reports without this field remain valid.
"""
from .capture_phases import validate_phase_counts

SCHEMA="railnet-origin-coverage-1"


def count(counts,key):
    n=counts.get(key,0)
    if type(n) is not int or n<0:
        raise ValueError("Invalid origin coverage counter: "+key)
    return n


def fraction(n,d):
    return n/d if d else None


def phase(counts,mode):
    reports=count(counts,"eligible_departure_reports")
    duplicates=count(counts,"rejected:duplicate_origin")
    matches=count(counts,"reconciled_requests")
    first=reports-duplicates
    recorded=count(counts,"recorded_origins")
    if not 0<=recorded<=matches<=first<=reports:
        raise ValueError("Distinct origin coverage counts do not reconcile")
    return {"eligible_receipts":reports,"duplicate_receipts":duplicates,
            "distinct_origins":first,"matched_origins":matches,
            "matched_fraction_of_distinct_origins":fraction(matches,first),
            "recorded_origins":recorded if mode=="unverified_adapter_cohort" else None,
            "recorded_fraction_of_distinct_origins":
                fraction(recorded,first) if mode=="unverified_adapter_cohort" else None}


def build_origin_coverage(capture):
    mode=capture["mode"]
    if mode not in ("diagnostic","shadow_diagnostic","unverified_adapter_cohort"):
        raise ValueError("Unrecognized origin coverage mode")
    phases=validate_phase_counts(capture)
    if phases is None:
        raise ValueError("Distinct origin coverage requires phase evidence")
    retained=capture["origin_cache_entries"]
    if type(retained) is not int or retained<0:
        raise ValueError("Invalid retained origin count")
    full=phase(capture["counts"],mode)
    warm=phase(phases["warmup_counts"],mode)
    active=phase(phases["active_counts"],mode)
    if full["distinct_origins"]!=retained:
        return {"schema":SCHEMA,"status":"unavailable_origin_cache_loss",
                "note":"Retained origin keys do not reconcile; distinct-origin rates withheld."}
    return {"schema":SCHEMA,"status":"verified_retained_origin_keys","mode":mode,
            "full_session":full,"warmup":warm,"active":active,
            "full_duration_complete":phases["full_duration_complete"],
            "note":"Distinct scheduled origin keys among received eligible reports, not a census of trains. "
                   "Warm-up opportunities remain in the full-session denominator. "
                   "Recorded coverage applies only to ledger mode, not diagnostic inference or accuracy."}


def verify_origin_coverage(capture):
    supplied=capture.get("origin_coverage")
    if supplied is None:
        return None
    if supplied!=build_origin_coverage(capture):
        raise ValueError("Distinct origin coverage differs from verified counters")
    return supplied
