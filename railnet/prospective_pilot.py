"""Run one predeclared, private, bounded prospective InfoPlus pilot.

This does not schedule future work, publish train records, or train models.
Run on a machine with authorized feed access and keep the directory private.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import time

from .infoplus import PROVIDER
from .capture_phases import validate_warmup,validate_phase_counts
from .infoplus_capture import collect,subscriber_lock
from .ns_snapshots import utc_now
from .prediction_ledger import register,records
from .prospective import FrozenPredictor,digest,stamp,seconds

LEAD_SECONDS=5
COMPLETION_MARGIN_SECONDS=15
COHORT_ID="pilot"


def write_new(path,value):
    with path.open("x",encoding="utf-8") as f:
        f.write(json.dumps(value,indent=2,allow_nan=False)+"\n")


def run(directory,predictor,*,duration_seconds=600,max_messages=30000,warmup_seconds=0,
        lock_path=Path("data/infoplus-subscriber.lock"),clock=utc_now,
        sleeper=time.sleep,collector=collect):
    """Register before the first receipt; never extend or overwrite a pilot."""
    if predictor.manifest["source_kind"]!="historical":
        raise ValueError("Pilot requires a trusted frozen historical bundle")
    if (isinstance(duration_seconds,bool) or not isinstance(duration_seconds,int)
        or not 1<=duration_seconds<=900 or isinstance(max_messages,bool)
        or not isinstance(max_messages,int) or not 1<=max_messages<=50000):
        raise ValueError("Capture bounds: 1–900 seconds and 1–50000 messages")
    validate_warmup(duration_seconds,warmup_seconds)
    directory=Path(directory)
    with subscriber_lock(lock_path):
        directory.mkdir(mode=0o700,parents=False,exist_ok=False)
        db=directory/"predictions.sqlite"
        with closing(sqlite3.connect(db)) as conn:
            now=clock()
            start=stamp((now+timedelta(seconds=LEAD_SECONDS)).isoformat())
            end=stamp((now+timedelta(seconds=LEAD_SECONDS+duration_seconds+
                       COMPLETION_MARGIN_SECONDS)).isoformat())
            cohort=register(conn,predictor,PROVIDER,COHORT_ID,start,end,clock=clock)
            plan={"schema":"railnet-local-pilot-plan-1","cohort":cohort,
                  "duration_seconds":duration_seconds,"max_messages":max_messages,
                  "warmup_seconds":warmup_seconds,
                  "registration_lead_seconds":LEAD_SECONDS,
                  "completion_margin_seconds":COMPLETION_MARGIN_SECONDS,
                  "policy":"one connection, all receipts included in coverage; optional fixed warm-up emits no forecasts; first eligible origin only, no retries or extension"}
            write_new(directory/"plan.json",plan)
            started=None
            capture=None
            failure=None
            try:
                delay=seconds(start,stamp(clock().isoformat()))
                if delay>0:
                    sleeper(delay)
                started=stamp(clock().isoformat())
                if started<start or seconds(end,started)<duration_seconds:
                    raise ValueError("Cannot fit capture into registered window")
                opts={"warmup_seconds":warmup_seconds} if warmup_seconds else {}
                capture=collector(duration_seconds=duration_seconds,max_messages=max_messages,
                                  conn=conn,predictor=predictor,cohort_id=COHORT_ID,**opts)
                phases=validate_phase_counts(capture,warmup_seconds)
                if phases is not None and phases["total_duration_seconds"]!=duration_seconds:
                    raise ValueError("Capture duration differs from registered plan")
            except (Exception,KeyboardInterrupt) as exc:
                # The original exception is propagated after writing a partial
                # status report. No raw message text is put in the summary.
                failure=exc
            entries=list(records(conn,COHORT_ID))
            n=len(entries)
            counts=capture["counts"] if capture is not None else {}
            status=("failed" if failure is not None else "no_messages" if not counts.get("frames")
                    else "recorded" if n else "no_recorded_origins")
            report={"schema":"railnet-local-pilot-summary-1","status":status,
                    "plan_sha256":digest(plan),"cohort":cohort,
                    "capture_started_at":started,"capture_finished_at":stamp(clock().isoformat()),
                    "capture":capture,"verified_recorded_origins":n,
                    "ledger_count_matches_capture":(counts.get("recorded_origins",0)==n)
                        if capture is not None else None,
                    "evidence_status":"external_adapter_unverified",
                    "limitations":"Private local prospective records; public best-effort feed is unauthenticated. No outcome evaluation has been performed. A short pilot is not representative railway accuracy."}
            if failure is not None:
                report["failure_type"]=type(failure).__name__
            write_new(directory/"capture-summary.json",report)
            if failure is not None:
                raise failure
            return report


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--model-dir",type=Path,required=True)
    a.add_argument("--directory",type=Path,required=True)
    a.add_argument("--duration-seconds",type=int,default=600)
    a.add_argument("--max-messages",type=int,default=30000)
    a.add_argument("--warmup-seconds",type=int,choices=(0,300),default=0,
                   help="Fixed no-forecast prefix included in total duration")
    args=a.parse_args(argv)
    predictor=FrozenPredictor(args.model_dir,"historical")
    report=run(args.directory,predictor,duration_seconds=args.duration_seconds,
               max_messages=args.max_messages,warmup_seconds=args.warmup_seconds)
    print(json.dumps(report,indent=2,allow_nan=False))
    if report["status"]!="recorded" or not report["ledger_count_matches_capture"]:
        a.exit(2,"Pilot did not produce a verified matching ledger; inspect local summary.\n")


if __name__=="__main__":
    main()
