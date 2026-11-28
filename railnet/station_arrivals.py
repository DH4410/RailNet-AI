"""Read-only, as-of station arrival estimates from a registered prediction ledger.

These are captured model estimates, not a complete timetable or confirmation
that a train is moving. No future records or stale fallback are allowed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime,timedelta
import json
import math
from pathlib import Path
import sqlite3

from .generalization import COVERAGES,HORIZONS
from .live_evaluation import identity
from .ns_snapshots import station_code,utc_now
from .prediction_ledger import get_cohort,records
from .prospective import stamp,seconds

MAX_ESTIMATE_AGE_SECONDS=300


def target_key(req,forecast):
    k=identity(forecast["station"],req["train_number"],req["operator"],
               forecast["scheduled_arrival"])
    if k is None:
        raise ValueError("Invalid recorded target identity")
    return (req["service_date"],*k)


def arrival_stamp(scheduled,delay):
    if isinstance(delay,bool) or not isinstance(delay,(int,float)) or not math.isfinite(delay):
        raise ValueError("Invalid recorded delay")
    return stamp((datetime.fromisoformat(scheduled)+timedelta(minutes=delay)).isoformat())


def station_arrivals(cohort,items,station,as_of,*,max_age_seconds=MAX_ESTIMATE_AGE_SECONDS,
                     coverage=.9,limit=20):
    station=station_code(station)
    cutoff=stamp(as_of)
    if (isinstance(max_age_seconds,bool) or not isinstance(max_age_seconds,(int,float))
        or not math.isfinite(max_age_seconds) or not 1<=max_age_seconds<=MAX_ESTIMATE_AGE_SECONDS
        or coverage not in COVERAGES or type(limit) is not int or not 1<=limit<=100):
        raise ValueError("Invalid arrival-query bounds")
    if cutoff<cohort["start"]:
        raise ValueError("Query time precedes registered cohort")
    latest={}
    conflicts=set()
    counts=Counter()
    for item in items:
        recorded=stamp(item["recorded_at"])
        if recorded>cutoff:
            counts["future_records_excluded"]+=1
            continue
        p=item["prediction"]
        req=item["request"]
        if (item["cohort_id"]!=cohort["cohort_id"] or
            p["bundle_sha256"]!=cohort["bundle_sha256"] or
            not cohort["start"]<=p["decision_time"]<=recorded<cohort["end"]):
            raise ValueError("Prediction does not belong to registered cohort")
        if [f["horizon"] for f in p["forecasts"]]!=list(HORIZONS):
            raise ValueError("Invalid forecast horizon contract")
        for f in p["forecasts"]:
            if f.get("station")!=station:
                continue
            k=target_key(req,f)
            candidate={"request":req,"forecast":f,"recorded_at":recorded,
                       "decision_time":p["decision_time"]}
            old=latest.get(k)
            if old is None or recorded>old["recorded_at"]:
                latest[k]=candidate
                conflicts.discard(k)
            elif recorded==old["recorded_at"] and candidate!=old:
                conflicts.add(k)
    output=[]
    for k,item in latest.items():
        req=item["request"]
        f=item["forecast"]
        recorded=item["recorded_at"]
        if k in conflicts:
            counts["ambiguous_latest_record"]+=1
            continue
        # A newer abstention supersedes older estimates even if the earlier
        # prediction is still inside the age limit.
        if f["status"]!="estimated":
            counts["latest_abstained"]+=1
            continue
        age=seconds(cutoff,recorded)
        if age>max_age_seconds:
            counts["stale_latest_estimate"]+=1
            continue
        planned=stamp(f["scheduled_arrival"])
        point=arrival_stamp(planned,f["predicted_delay_minutes"])
        if abs(seconds(point,stamp(f["predicted_arrival"])))>1e-5:
            raise ValueError("Recorded point timestamp and delay disagree")
        if point<=cutoff:
            counts["point_arrival_not_future"]+=1
            continue
        bounds=f["intervals_delay_minutes"][str(coverage)]
        if (len(bounds)!=2 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in bounds)
            or not bounds[0]<=f["predicted_delay_minutes"]<=bounds[1]):
            raise ValueError("Invalid recorded interval")
        low,high=[arrival_stamp(planned,v) for v in bounds]
        if high<point:
            raise ValueError("Interval excludes point forecast")
        origin=req["stops"][req["origin_index"]]["station"]
        output.append({"service_date":req["service_date"],"train_number":req["train_number"],
            "operator":req["operator"],"service_type":req["service_type"],
            "station":station,"origin_station":origin,"stops_ahead":f["horizon"],
            "scheduled_arrival":planned,"estimated_arrival":point,
            "estimated_delay_minutes":f["predicted_delay_minutes"],
            "nominal_coverage":coverage,"arrival_interval":[low,high],
            "recorded_at":recorded,"decision_time":item["decision_time"],
            "age_seconds":age,"model":f["model"]})
    output.sort(key=lambda r:(r["estimated_arrival"],r["train_number"],r["scheduled_arrival"]))
    counts["latest_target_identities"]=len(latest)
    counts["eligible_estimates_before_limit"]=len(output)
    counts["omitted_by_display_limit"]=max(0,len(output)-limit)
    return {"schema":"railnet-station-arrival-query-1","station":station,
            "as_of":cutoff,"cohort_id":cohort["cohort_id"],"source_kind":cohort["source_kind"],
            "bundle_sha256":cohort["bundle_sha256"],"max_age_seconds":max_age_seconds,
            "cohort_capture_status":"within_registered_period" if cutoff<cohort["end"] else "closed",
            "results":output[:limit],"audit":dict(sorted(counts.items())),
            "limitations":"Partial captured estimates conditional on completed arrivals; no guarantee train has not arrived, changed route, or been cancelled. Interval is nominal, not validated live. Empty results do not imply no trains are running."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--db",type=Path,required=True)
    a.add_argument("--cohort",required=True)
    a.add_argument("--station",required=True)
    a.add_argument("--as-of",help="Historical as-of time with explicit timezone; default current clock")
    a.add_argument("--max-age-seconds",type=float,default=MAX_ESTIMATE_AGE_SECONDS)
    a.add_argument("--coverage",type=float,choices=COVERAGES,default=.9)
    a.add_argument("--limit",type=int,default=20)
    args=a.parse_args(argv)
    if not args.db.is_file():
        a.error("Private prediction ledger does not exist")
    cutoff=args.as_of or utc_now().isoformat()
    with closing(sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        cohort=get_cohort(conn,args.cohort)
        # Filter within the iterator so the API itself enforces as-of semantics.
        result=station_arrivals(cohort,records(conn,args.cohort),args.station,cutoff,
                               max_age_seconds=args.max_age_seconds,coverage=args.coverage,
                               limit=args.limit)
    result["query_mode"]="historical_as_of" if args.as_of else "current_clock"
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
