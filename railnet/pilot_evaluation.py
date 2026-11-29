"""Evaluate a preserved pilot using complete monthly service-date archives.

A complete calendar is a structural check, not independent proof of archive
finality. The source remains provider-derived and adapter assertions remain
unverified. All recorded forecasts are scored under the existing fixed rules.
"""
from __future__ import annotations

import argparse
from calendar import monthrange
from contextlib import closing
from datetime import date,datetime,timedelta
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from .ns_snapshots import utc_now
from .capture_phases import validate_phase_counts
from .origin_coverage import verify_origin_coverage
from .pilot_seal import verify_pilot
from .prediction_ledger import get_cohort,records
from .prospective import digest,stamp
from .prospective_evaluation import archive_rows,match_outcomes,evaluate
from .train_only import sha256

LOCAL=ZoneInfo("Europe/Amsterdam")


def month_days(month):
    first=date.fromisoformat(month+"-01")
    return {date(first.year,first.month,d).isoformat()
            for d in range(1,monthrange(first.year,first.month)[1]+1)}


def required_months(cohort,items):
    """Include capture-local months and every recorded explicit service month."""
    a=datetime.fromisoformat(cohort["start"]).astimezone(LOCAL).date()
    b=(datetime.fromisoformat(cohort["end"])-timedelta(microseconds=1)).astimezone(LOCAL).date()
    if not 0<=(b-a).days<=94:
        raise ValueError("Invalid pilot calendar")
    months={(a+timedelta(days=i)).strftime("%Y-%m") for i in range((b-a).days+1)}
    for item in items:
        months.add(date.fromisoformat(item["request"]["service_date"]).strftime("%Y-%m"))
    return sorted(months)


def validate_archive_paths(paths,months,now):
    paths=list(map(Path,paths))
    names={f"services-{m}.csv.gz":m for m in months}
    if len(paths)!=len(names) or {p.name for p in paths}!=set(names):
        raise ValueError("Provide exactly the required monthly archives: "+", ".join(sorted(names)))
    current=datetime.fromisoformat(stamp(now)).astimezone(LOCAL).date().isoformat()[:7]
    if any(m>=current for m in months):
        raise ValueError("Do not evaluate before the required calendar months have ended")
    if len({p.resolve() for p in paths})!=len(paths):
        raise ValueError("Duplicate archive paths")
    return [(p,names[p.name]) for p in paths]


def complete_month_rows(path,month,*,reader=archive_rows):
    """Fail if any service date is absent or belongs to the wrong month."""
    expected=month_days(month)
    seen=set()
    for r in reader([path]):
        day=r.get("Service:Date")
        if day not in expected:
            raise ValueError("Archive contains out-of-month or invalid service dates: "+Path(path).name)
        seen.add(day)
        yield r
    if seen!=expected:
        raise ValueError("Archive missing service dates: "+", ".join(sorted(expected-seen)[:10]))


def fraction(n,d):
    return n/d if d else None


def coverage_summary(summary,evaluation):
    """Expose the capture-to-score funnel, with unavailable denominators explicit."""
    n=summary["verified_recorded_origins"]
    if evaluation["recorded_origins"]!=n:
        raise ValueError("Evaluation ledger count differs from sealed pilot")
    statuses=evaluation["forecast_statuses"]
    estimated=statuses.get("estimated",0)
    scored=sum(v["scores"]["rows"] for v in evaluation["results"].values())
    if not 0<=scored<=estimated<=4*n or sum(statuses.values())!=4*n:
        raise ValueError("Forecast/evaluation counts do not reconcile")
    for v in evaluation["results"].values():
        if (v["recorded_origins"]!=n or sum(v["dispositions"].values())!=n or
            v["scores"]["rows"]!=v["dispositions"].get("scored",0)):
            raise ValueError("Per-horizon counts do not reconcile")
    capture=summary["capture"]
    counts=capture["counts"] if capture is not None else None
    result={"capture_status":summary["status"],"recorded_origins":n,
            "estimated_horizons":estimated,"scored_horizons":scored,
            "scored_fraction_of_estimated_horizons":fraction(scored,estimated),
            "scored_fraction_of_all_recorded_horizons":fraction(scored,4*n)}
    if counts is None:
        return result|{"received_messages":None,"eligible_departure_reports":None,
                       "reconciled_requests":None,"recorded_fraction_of_eligible_reports":None,
                       "capture_denominator_status":"unavailable_partial_capture"}
    eligible=counts.get("eligible_departure_reports",0)
    matched=counts.get("reconciled_requests",0)
    if (not 0<=n<=matched<=eligible or counts.get("recorded_origins",0)!=n or
        counts.get("forecast:estimated",0)!=estimated):
        raise ValueError("Capture counters contradict verified ledger")
    phases=validate_phase_counts(capture)
    extra={}
    unique=verify_origin_coverage(capture)
    if unique is not None:
        extra["origin_coverage"]=unique
    if phases is not None:
        warm=phases["warmup_counts"]
        active=phases["active_counts"]
        active_eligible=active.get("eligible_departure_reports",0)
        extra.update({"warmup_seconds":phases["warmup_seconds"],
               "warmup_eligible_departure_reports":warm.get("eligible_departure_reports",0),
               "warmup_matched_not_recorded":warm.get("warmup_matched_not_recorded",0),
               "active_eligible_departure_reports":active_eligible,
               "active_reconciled_requests":active.get("reconciled_requests",0),
               "recorded_fraction_of_active_eligible_reports":fraction(n,active_eligible),
               "full_duration_complete":phases["full_duration_complete"]})
    return result|extra|{"received_messages":counts.get("frames",0),
                   "eligible_departure_reports":eligible,"reconciled_requests":matched,
                   "recorded_fraction_of_eligible_reports":fraction(n,eligible),
                   "capture_denominator_status":"captured_eligible_reports_only"}


def evaluate_pilot(directory,archives,*,evaluated_at):
    directory=Path(directory)
    seal_audit=verify_pilot(directory)
    plan=json.loads((directory/"plan.json").read_text(encoding="utf-8"))
    summary=json.loads((directory/"capture-summary.json").read_text(encoding="utf-8"))
    db=directory/"predictions.sqlite"
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        cohort=get_cohort(conn,plan["cohort"]["cohort_id"])
        items=list(records(conn,cohort["cohort_id"]))
    if digest([digest(r) for r in items])!=seal_audit["record_digest"]:
        raise ValueError("Pilot ledger changed after verification")
    now=stamp(evaluated_at)
    if now<cohort["end"]:
        raise ValueError("Registered cohort has not ended")
    months=required_months(cohort,items)
    paths=validate_archive_paths(archives,months,now)
    inputs=[{"file":p.name,"sha256":sha256(p),"service_month":m} for p,m in paths]
    def rows():
        for p,m in paths:
            yield from complete_month_rows(p,m)
    outcomes=match_outcomes(items,rows())
    if any(sha256(p)!=v["sha256"] for (p,m),v in zip(paths,inputs)):
        raise ValueError("Archive changed during evaluation")
    evaluation=evaluate(cohort,items,outcomes,evaluated_at=now)
    return {"schema":"railnet-pilot-evaluation-1","pilot_integrity":seal_audit,
            "capture_funnel":coverage_summary(summary,evaluation),
            "required_service_months":months,"complete_calendar_checked":True,
            "inputs":inputs,"evaluation":evaluation,
            "limitations":"A structurally complete public archive is not proof of finality or independent ground truth. Short best-effort capture is not representative; denominator covers only received eligible reports. Do not select or retrain models from these results."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("archives",nargs="+",type=Path)
    a.add_argument("--directory",type=Path,required=True)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    result=evaluate_pilot(args.directory,args.archives,evaluated_at=utc_now().isoformat())
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as f:
        f.write(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
