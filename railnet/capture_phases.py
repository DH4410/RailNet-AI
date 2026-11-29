"""Predeclared warm-up gate for prospective feed collection.

The same reconciler sees every receipt. Warm-up may populate the schedule
cache and mark seen origins, but cannot emit a forecast. Total counters retain
the cost of warm-up, and active-phase counters are separately reported.
"""
from collections import Counter
import math

WARMUP_SECONDS=300


def validate_warmup(duration,warmup):
    if (type(warmup) is not int or warmup not in (0,WARMUP_SECONDS)
        or type(duration) is not int or not 1<=duration<=900 or warmup>=duration):
        raise ValueError("Warm-up must be 0 or 300 seconds, strictly shorter than the bounded total capture")


class CapturePhases:
    def __init__(self,reconciler,duration,warmup=0):
        validate_warmup(duration,warmup)
        self.reconciler=reconciler
        self.duration=duration
        self.warmup=warmup
        self.prefix=Counter() if warmup==0 else None
        self.last=0.

    def ingest(self,frames,received_at,elapsed):
        if not math.isfinite(elapsed) or not self.last<=elapsed<self.duration:
            raise ValueError("Receipt outside monotonic capture phases")
        self.last=elapsed
        if elapsed>=self.warmup and self.prefix is None:
            self.prefix=Counter(self.reconciler.counts)
        request=self.reconciler.ingest(frames,received_at)
        if elapsed<self.warmup:
            if request is not None:
                self.reconciler.counts["warmup_matched_not_recorded"]+=1
            return None
        return request

    def summary(self,elapsed):
        if not math.isfinite(elapsed) or elapsed<self.last:
            raise ValueError("Invalid phase completion time")
        prefix=self.prefix if self.prefix is not None else Counter(self.reconciler.counts)
        total=Counter(self.reconciler.counts)
        if any(total[k]<v for k,v in prefix.items()):
            raise ValueError("Capture counters must be monotonic")
        active=total-prefix
        if prefix["recorded_origins"] or prefix["forecast:estimated"]:
            raise ValueError("Warm-up must not record forecasts")
        return {"schema":"railnet-capture-phases-1","warmup_seconds":self.warmup,
                "total_duration_seconds":self.duration,
                "warmup_observed_seconds":round(min(elapsed,self.warmup),3),
                "active_observed_seconds":round(max(0,min(elapsed,self.duration)-self.warmup),3),
                "warmup_complete":elapsed>=self.warmup,
                "full_duration_complete":elapsed>=self.duration,
                "warmup_counts":dict(sorted(prefix.items())),
                "active_counts":dict(sorted(active.items())),
                "policy":"same cache and seen origins throughout; no forecasts during warm-up; total counters include both phases"}


def validate_phase_counts(capture,expected_warmup=None):
    """Verify aggregate phase counters, including when reading sealed evidence.

    Legacy cold-start reports have no phase field. Never invent an active
    denominator for a legacy report that claims a nonzero warm-up.
    """
    phases=capture.get("capture_phases")
    if phases is None:
        if expected_warmup not in (None,0):
            raise ValueError("Missing registered warm-up phase evidence")
        return None
    if phases.get("schema")!="railnet-capture-phases-1":
        raise ValueError("Unrecognized capture phase contract")
    warm=phases["warmup_seconds"]
    duration=phases["total_duration_seconds"]
    validate_warmup(duration,warm)
    if expected_warmup is not None and warm!=expected_warmup:
        raise ValueError("Capture warm-up differs from registration")
    prefix=phases["warmup_counts"]
    active=phases["active_counts"]
    total=capture["counts"]
    for counts in (prefix,active,total):
        if any(type(n) is not int or n<0 for n in counts.values()):
            raise ValueError("Invalid capture phase counter")
    if any(prefix.get(k,0)+active.get(k,0)!=total.get(k,0)
           for k in set(prefix)|set(active)|set(total)):
        raise ValueError("Capture phase counters do not reconcile")
    if (prefix.get("recorded_origins",0) or
        any(k.startswith("forecast:") and v for k,v in prefix.items()) or
        prefix.get("reconciled_requests",0)!=prefix.get("warmup_matched_not_recorded",0) or
        active.get("warmup_matched_not_recorded",0) or
        (warm==0 and any(prefix.values()))):
        raise ValueError("Unexpected recorded or suppressed warm-up forecast")
    for counts in (prefix,active):
        if not 0<=counts.get("recorded_origins",0)<=counts.get("reconciled_requests",0)<=counts.get("eligible_departure_reports",0):
            raise ValueError("Capture phase denominators do not reconcile")
    w,a=phases["warmup_observed_seconds"],phases["active_observed_seconds"]
    if (not all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (w,a))
        or not 0<=w<=warm or not 0<=a<=duration-warm
        or (not phases["warmup_complete"] and (a or any(active.values())))
        or (phases["full_duration_complete"] and not phases["warmup_complete"])):
        raise ValueError("Invalid capture phase durations")
    return phases
