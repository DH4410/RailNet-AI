"""Score immutable prospective prediction cohorts against later arrival records.

Exact schedule identities only; a cohort's source/registration and outcome
archive provenance are retained. External adapter inputs are unverified until
a real completed-event adapter is independently audited.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
import gzip
import json
import math
from pathlib import Path
import sqlite3

from .generalization import HORIZONS,COVERAGES
from .live_evaluation import identity, archive_flag, numeric
from .prediction_ledger import get_cohort, records
from .prospective import stamp, seconds
from .ns_snapshots import utc_now
from .train_only import sha256
from .monitoring import assess, protocol as monitoring_protocol

FIELDS=("Service:RDT-ID","Service:Date","Service:Company","Service:Train number",
        "Stop:RDT-ID","Stop:Station code","Stop:Departure time",
        "Stop:Departure delay","Stop:Departure cancelled",
        "Stop:Arrival time","Stop:Arrival delay","Stop:Arrival cancelled")


def key(day,station,train,carrier,scheduled):
    k=identity(station,train,carrier,scheduled)
    return (day,*k) if k is not None else None


def archive_rows(paths):
    if not paths or len({Path(p).resolve() for p in paths})!=len(paths):
        raise ValueError("Provide distinct outcome archive files")
    for path in map(Path,paths):
        opener=gzip.open if path.suffix==".gz" else open
        with opener(path,"rt",encoding="utf-8-sig",newline="") as stream:
            reader=csv.DictReader(stream)
            if not set(FIELDS).issubset(reader.fieldnames or ()):
                raise ValueError("Unrecognized outcome archive schema: "+path.name)
            yield from reader


def requested_keys(items):
    origins,targets=set(),set()
    for item in items:
        r=item["request"]
        s=r["stops"][r["origin_index"]]
        common=(r["train_number"],r["operator"])
        origins.add(key(r["service_date"],s["station"],*common,s["departure"]))
        for p in item["prediction"]["forecasts"]:
            if "station" in p:
                targets.add(key(r["service_date"],p["station"],*common,p["scheduled_arrival"]))
    return origins,targets


def match_outcomes(items, rows):
    """Match both origin and target to the same uniquely identified archive service."""
    want_origin,want_target=requested_keys(items)
    origin,target={},{}
    bad_origin,bad_target=set(),set()
    audit={"archive_rows":0,"origin_matches":0,"target_matches":0}
    for r in rows:
        audit["archive_rows"]+=1
        day=r.get("Service:Date")
        args=(r.get("Stop:Station code"),r.get("Service:Train number"),r.get("Service:Company"))
        ko=key(day,*args,r.get("Stop:Departure time"))
        kt=key(day,*args,r.get("Stop:Arrival time"))
        service=str(r.get("Service:RDT-ID") or "").strip()
        stop=str(r.get("Stop:RDT-ID") or "").strip()
        for k,wanted,matched,bad,kind in (
            (ko,want_origin,origin,bad_origin,"origin"),
            (kt,want_target,target,bad_target,"target")):
            if k not in wanted:
                continue
            audit[kind+"_matches"]+=1
            if k in matched or k in bad or not service or not stop:
                bad.add(k)
                matched.pop(k,None)
                continue
            info={"service":service,"stop":stop}
            prefix="Stop:Arrival" if kind=="target" else "Stop:Departure"
            cancelled=archive_flag(r.get(prefix+" cancelled"))
            delay=numeric(r.get(prefix+" delay"))
            actual=None
            if cancelled is False and delay is not None:
                try:
                    actual=stamp((datetime.fromisoformat(k[-1])+timedelta(minutes=delay)).isoformat())
                except (OverflowError,ValueError):
                    delay=None
            info.update(cancelled=cancelled,delay=delay,actual=actual)
            matched[k]=info
    audit.update(unique_origins=len(origin),unique_targets=len(target),
                 ambiguous_origins=len(bad_origin),ambiguous_targets=len(bad_target),
                 unmatched_origins=len(want_origin)-len(origin)-len(bad_origin),
                 unmatched_targets=len(want_target)-len(target)-len(bad_target))
    return origin,target,bad_origin,bad_target,audit


def summarize(rows):
    if not rows:
        return {"rows":0,"service_days":0,"model_mae_minutes":None,"persistence_mae_minutes":None,
                "model_bias_minutes":None,"intervals":{str(c):None for c in COVERAGES}}
    n=len(rows)
    intervals={}
    for c in COVERAGES:
        bounds=[r["intervals"][str(c)] for r in rows]
        errors=[max(lo-r["y"],r["y"]-hi,0) for r,(lo,hi) in zip(rows,bounds)]
        widths=[hi-lo for lo,hi in bounds]
        intervals[str(c)]={"coverage":sum(e==0 for e in errors)/n,
                           "mean_width_minutes":sum(widths)/n,
                           "interval_score":sum(w+2*e/(1-c) for w,e in zip(widths,errors))/n}
    e=[r["p"]-r["y"] for r in rows]
    return {"rows":n,"service_days":len({r["day"] for r in rows}),"model_mae_minutes":sum(map(abs,e))/n,
            "persistence_mae_minutes":sum(abs(r["baseline"]-r["y"]) for r in rows)/n,
            "model_bias_minutes":sum(e)/n,
            "model_rmse_minutes":math.sqrt(sum(x*x for x in e)/n),
            "intervals":intervals}


def evaluate(cohort,items,outcomes,*,evaluated_at):
    now=stamp(evaluated_at)
    if now<cohort["end"]:
        raise ValueError("Wait until the registered cohort ends before evaluating")
    origin,target,bad_origin,bad_target,audit=outcomes
    counts={h:{} for h in HORIZONS}
    scored={h:[] for h in HORIZONS}
    statuses={}
    for item in items:
        req=item["request"]
        if req["source_kind"]!=cohort["source_kind"]:
            raise ValueError("Recorded source differs from cohort")
        s=req["stops"][req["origin_index"]]
        common=(req["train_number"],req["operator"])
        ko=key(req["service_date"],s["station"],*common,s["departure"])
        if [r["horizon"] for r in item["prediction"]["forecasts"]]!=list(HORIZONS):
            raise ValueError("Unexpected recorded horizon list")
        if item["recorded_at"]>=cohort["end"]:
            raise ValueError("Record outside cohort")
        for p in item["prediction"]["forecasts"]:
            h=p["horizon"]
            status=p["status"]
            statuses[status]=statuses.get(status,0)+1
            if "station" not in p:
                disposition="unavailable_horizon"
            else:
                kt=key(req["service_date"],p["station"],*common,p["scheduled_arrival"])
                if ko in bad_origin or kt in bad_target:
                    disposition="ambiguous_identity"
                elif ko not in origin or kt not in target:
                    disposition="unmatched_identity"
                elif (origin[ko]["service"]!=target[kt]["service"] or
                      origin[ko]["stop"]==target[kt]["stop"]):
                    disposition="different_archive_service"
                elif origin[ko]["actual"] is None or abs(seconds(origin[ko]["actual"],req["departure"]["event_time"]))>60:
                    disposition="origin_observation_mismatch"
                else:
                    label=target[kt]
                    if label["cancelled"] is True:
                        disposition="cancelled_target"
                    elif label["cancelled"] is not False or label["actual"] is None:
                        disposition="unknown_target"
                    elif label["actual"]<=item["recorded_at"]:
                        disposition="arrived_before_recording"
                    elif label["actual"]>now:
                        disposition="outcome_not_yet_elapsed"
                    elif status!="estimated":
                        disposition="abstained_completed_target"
                    else:
                        disposition="scored"
                        y,pred,baseline=map(float,(label["delay"],p["predicted_delay_minutes"],
                                                    p["persistence_delay_minutes"]))
                        bounds=p["intervals_delay_minutes"]
                        if (not all(math.isfinite(x) for x in (y,pred,baseline)) or
                            set(bounds)!=set(map(str,COVERAGES)) or
                            any(len(v)!=2 or not all(math.isfinite(x) for x in v) or
                                not v[0]<=pred<=v[1] for v in bounds.values())):
                            raise ValueError("Invalid recorded prediction")
                        scored[h].append({"y":y,"p":pred,"baseline":baseline,
                                          "intervals":bounds,"month":req["service_date"][:7],
                                          "day":req["service_date"]})
            counts[h][disposition]=counts[h].get(disposition,0)+1
    results={}
    for h in HORIZONS:
        rows=scored[h]
        n=sum(counts[h].values())
        eligible=len(rows)+counts[h].get("abstained_completed_target",0)
        months=sorted({r["month"] for r in rows})
        monthly={m:summarize([r for r in rows if r["month"]==m]) for m in months}
        monthly_late={m:summarize([r for r in rows if r["month"]==m and r["baseline"]>=5]) for m in months}
        results[str(h)]={"recorded_origins":n,"dispositions":counts[h],
            "scored_fraction_of_recorded":len(rows)/n if n else None,
            "estimate_coverage_among_matched_completed":len(rows)/eligible if eligible else None,
            "scores":summarize(rows),
            "already_late":summarize([r for r in rows if r["baseline"]>=5]),
            "other":summarize([r for r in rows if r["baseline"]<5]),
            "by_service_month":monthly,"by_service_month_already_late":monthly_late,
            "monthly_review":{m:assess(monthly[m],monthly_late[m]) for m in months}}
    return {"schema":"railnet-prospective-evaluation-1","cohort":cohort,
            "evaluated_at":now,"recorded_origins":len(items),"forecast_statuses":statuses,
            "archive_audit":audit,"results":results,"monitoring_protocol":monitoring_protocol(),
            "evidence_status":"synthetic_only" if cohort["source_kind"]=="synthetic" else
                              "external_adapter_unverified",
            "limitations":"Conditional on matched completed arrivals and archive-confirmed origin within 60 seconds. Not a census of all trains. Adapter assertions and archive finality are not independently verified; no tuning or live accuracy claim."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("archives",nargs="+",type=Path)
    a.add_argument("--db",type=Path,required=True)
    a.add_argument("--cohort",required=True)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    if not args.db.is_file():
        a.error("Ledger does not exist")
    with sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro",uri=True) as conn:
        cohort=get_cohort(conn,args.cohort)
        items=list(records(conn,args.cohort))
    now=utc_now().isoformat()
    if stamp(now)<cohort["end"]:
        a.error("Registered cohort has not ended")
    outcomes=match_outcomes(items,archive_rows(args.archives))
    report=evaluate(cohort,items,outcomes,evaluated_at=now)
    report["inputs"]=[{"file":p.name,"sha256":sha256(p)} for p in args.archives]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
