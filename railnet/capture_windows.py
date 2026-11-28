"""Fixed elapsed-time capture windows for diagnosing cold timetable caches."""
from collections import Counter
import math

WINDOW_SECONDS=300
KEYS=("frames","dvs_messages","rit_messages","eligible_schedules",
      "eligible_departure_reports","reconciled_requests",
      "rejected:no_eligible_prior_schedule","rejected:duplicate_origin",
      "shadow_attempts","shadow_successful_calls","shadow:estimated",
      "recorded_origins","forecast:estimated")


class CaptureWindows:
    def __init__(self,duration_seconds):
        if not math.isfinite(duration_seconds) or duration_seconds<=0:
            raise ValueError("Invalid capture duration")
        self.duration=duration_seconds
        self.last=Counter()
        self.last_elapsed=0.
        self.windows=[{"from_elapsed_seconds":i*WINDOW_SECONDS,
                       "to_elapsed_seconds":min((i+1)*WINDOW_SECONDS,duration_seconds),
                       "counts":Counter(),"schedule_cache_entries_after_last_message":None}
                      for i in range(math.ceil(duration_seconds/WINDOW_SECONDS))]

    def observe(self,elapsed,cumulative,schedule_cache_entries):
        if not self.last_elapsed<=elapsed<self.duration:
            raise ValueError("Capture receipt time outside monotonic windows")
        current=Counter({k:cumulative.get(k,0) for k in KEYS})
        if any(current[k]<self.last[k] for k in KEYS):
            raise ValueError("Capture counters must be monotonic")
        delta=current-self.last
        i=int(elapsed//WINDOW_SECONDS)
        self.windows[i]["counts"].update(delta)
        self.windows[i]["schedule_cache_entries_after_last_message"]=schedule_cache_entries
        self.last=current
        self.last_elapsed=elapsed

    def summary(self,elapsed):
        if not math.isfinite(elapsed) or elapsed<self.last_elapsed:
            raise ValueError("Invalid capture completion time")
        rows=[]
        for w in self.windows:
            a,b=w["from_elapsed_seconds"],w["to_elapsed_seconds"]
            count=w["counts"]
            n=count["eligible_departure_reports"]
            rows.append({**w,"counts":dict(sorted(count.items())),
                         "observed_seconds":round(max(0,min(elapsed,b)-a),3),
                         "matched_fraction_of_eligible_departure_reports":
                             count["reconciled_requests"]/n if n else None})
        return {"window_seconds":WINDOW_SECONDS,"windows":rows,
                "note":"Fixed elapsed windows include the cold-start period. Later-window differences may reflect service mix or traffic, not a causal warm-up effect."}
