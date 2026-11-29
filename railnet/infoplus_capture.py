"""Bounded InfoPlus capture and in-memory schedule reconciliation.

Run exactly one subscriber per user/stream; no automatic reconnect loop or
scheduled CI polling. Diagnostic mode only outputs aggregate reason counts.
Optional ledger mode requires a previously registered prospective cohort.
"""
from __future__ import annotations

import argparse
from collections import Counter, OrderedDict
from contextlib import contextmanager
import json
import os
import secrets
from pathlib import Path
import sqlite3
import time

from .infoplus import DVS,RIT,ENDPOINT,PROVIDER,MAX_COMPRESSED,Rejected,unpack,rit_identity,rit,dvs,combine,header,MAX_RIT_AGE
from .infoplus_audit import FeedAudit
from .capture_windows import CaptureWindows
from .origin_coverage import build_origin_coverage
from .capture_phases import CapturePhases,validate_warmup,validate_phase_counts
from .live_feature_audit import LiveFeatureAudit
from .ns_snapshots import utc_now
from .prospective import FrozenPredictor, stamp, seconds
from .prediction_ledger import get_cohort,record

MAX_SCHEDULES=25000
MAX_ORIGINS=50000


class Reconciler:
    """Bounded latest-version cache; rejected newer schedules invalidate older ones."""
    def __init__(self, *, source_kind="external_adapter"):
        self.source_kind=source_kind
        self.schedules=OrderedDict()
        self.seen=OrderedDict()
        self.counts=Counter()
        self.audit=FeedAudit()
        self.last_evidence=None

    def bounded_set(self,cache,key,value,limit):
        cache[key]=value
        cache.move_to_end(key)
        if len(cache)>limit:
            cache.popitem(last=False)
            self.counts["cache_evictions"]+=1

    def ingest(self,frames,received_at):
        """Return at most one normalized request or None. Never use later messages."""
        self.last_evidence=None
        received=stamp(received_at)
        self.counts["frames"]+=1
        envelope=frames[0] if frames else None
        try:
            envelope,product,raw_hash=unpack(frames)
            self.audit.inspect(envelope,product)
            if envelope==RIT:
                self.counts["rit_messages"]+=1
                key=rit_identity(product)
                produced=header(product,received,MAX_RIT_AGE)
                previous=self.schedules.get(key)
                if previous is not None and produced<previous["produced_at"]:
                    raise Rejected("older_schedule")
                try:
                    value=rit(product,received,raw_hash)
                except Rejected:
                    self.bounded_set(self.schedules,key,{"produced_at":produced,"raw_hash":raw_hash,
                                      "value":None},MAX_SCHEDULES)
                    raise
                if previous is not None and produced==previous["produced_at"]:
                    if previous["raw_hash"]!=raw_hash:
                        self.bounded_set(self.schedules,key,{"produced_at":produced,
                                          "raw_hash":None,"value":None},MAX_SCHEDULES)
                        raise Rejected("conflicting_schedule_version")
                    # An identical repeat must not reset its original receipt age.
                    raise Rejected("duplicate_schedule")
                self.bounded_set(self.schedules,key,{"produced_at":produced,"raw_hash":raw_hash,
                                 "value":value},MAX_SCHEDULES)
                self.counts["eligible_schedules"]+=1
                return None
            self.counts["dvs_messages"]+=1
            departure=dvs(product,received,raw_hash)
            self.counts["eligible_departure_reports"]+=1
            origin=(departure["service_date"],departure["train_number"],
                    departure["station"],departure["scheduled_departure"])
            if origin in self.seen:
                raise Rejected("duplicate_origin")
            # Mark the first eligible status report even if the schedule is
            # unavailable. Do not retry after receiving newer timetable data.
            self.bounded_set(self.seen,origin,True,MAX_ORIGINS)
            key=origin[:2]
            entry=self.schedules.get(key)
            if entry is None or entry["value"] is None:
                self.audit.matching["no_prior_message" if entry is None else "prior_schedule_ineligible"]+=1
                raise Rejected("no_eligible_prior_schedule")
            req=combine(departure,entry["value"],source_kind=self.source_kind)
            self.last_evidence={"schema":"railnet-infoplus-evidence-1",
                "dvs_sha256":departure["raw_hash"],"rit_sha256":entry["value"]["raw_hash"],
                "dvs_produced_at":departure["produced_at"],
                "rit_produced_at":entry["value"]["produced_at"],
                "rit_expires_at":entry["value"]["expires_at"]}
            self.audit.matching["matched_at_first_eligible_departure"]+=1
            self.counts["reconciled_requests"]+=1
            return req
        except Rejected as exc:
            self.audit.reject(envelope,str(exc))
            self.counts["rejected:"+str(exc)]+=1
            return None

    def summary(self):
        return {"counts":dict(sorted(self.counts.items())),
                "schedule_cache_entries":len(self.schedules),
                "origin_cache_entries":len(self.seen),"audit":self.audit.summary(),
                "end_of_capture_origin_cache_overlap":{
                    "with_any_schedule_key":sum(k[:2] in self.schedules for k in self.seen),
                    "with_eligible_schedule_key":sum(k[:2] in self.schedules and self.schedules[k[:2]]["value"] is not None for k in self.seen),
                    "note":"Noncausal end-state audit only; never used to generate or reissue forecasts."}}


def shadow_infer(predictor,req,counts,*,clock=utc_now):
    """Technical live inference only: no outcomes, raw predictions or persistent records."""
    counts["shadow_attempts"]+=1
    try:
        result=predictor.predict(req,decision_time=clock().isoformat())
    except ValueError:
        counts["shadow_rejected"]+=1
        return
    counts["shadow_successful_calls"]+=1
    recorded_at=stamp(clock().isoformat())
    for item in result["forecasts"]:
        status=item["status"]
        if status=="estimated" and stamp(item["predicted_arrival"])<=recorded_at:
            status="noncausal_at_completion"
        counts["shadow:"+status]+=1
        counts[f"shadow:h{item['horizon']}:{status}"]+=1


def collect(*,duration_seconds=60,max_messages=5000,conn=None,predictor=None,cohort_id=None,
            shadow_predictor=None,training_profile=None,warmup_seconds=0):
    """Connect once, bounded in wall time and received messages, then close."""
    validate_warmup(duration_seconds,warmup_seconds)
    if warmup_seconds and conn is None:
        raise ValueError("Forecast warm-up requires a registered ledger pilot")
    duration_limit=900 if shadow_predictor is not None or conn is not None else 300
    if not 1<=duration_seconds<=duration_limit or not 1<=max_messages<=50000:
        raise ValueError("Use a bounded capture duration and 1–50000 messages")
    if training_profile is not None and shadow_predictor is None:
        raise ValueError("Training feature audit requires the frozen shadow model")
    if any(v is not None for v in (conn,predictor,cohort_id)) and not all(
        v is not None for v in (conn,predictor,cohort_id)):
        raise ValueError("Ledger mode requires database, model and cohort together")
    if shadow_predictor is not None and (conn is not None or shadow_predictor.manifest["source_kind"]!="historical"):
        raise ValueError("Shadow mode requires a historical model and no ledger")
    if conn is not None:
        cohort=get_cohort(conn,cohort_id)
        now=stamp(utc_now().isoformat())
        if (cohort["provider"]!=PROVIDER or cohort["source_kind"]!="external_adapter" or
            cohort["bundle_sha256"]!=predictor.bundle_sha256 or not cohort["start"]<=now<cohort["end"]):
            raise ValueError("No matching active prospective cohort")
        if seconds(cohort["end"],now)<duration_seconds:
            raise ValueError("Requested capture does not fit within registered cohort")
    features=LiveFeatureAudit(training_profile,shadow_predictor.bundle_sha256) if training_profile is not None else None
    windows=CaptureWindows(duration_seconds)
    import zmq
    ctx=zmq.Context()
    sock=ctx.socket(zmq.SUB)
    reconciler=Reconciler()
    phases=CapturePhases(reconciler,duration_seconds,warmup_seconds)
    start=time.monotonic()
    stop=start+duration_seconds
    try:
        sock.setsockopt(zmq.LINGER,0)
        sock.setsockopt(zmq.RCVHWM,1000)
        sock.setsockopt(zmq.MAXMSGSIZE,MAX_COMPRESSED)
        sock.setsockopt(zmq.RECONNECT_IVL,-1)
        for envelope in (DVS,RIT):
            sock.setsockopt(zmq.SUBSCRIBE,envelope)
        sock.connect(ENDPOINT)
        while time.monotonic()<stop and reconciler.counts["frames"]<max_messages:
            if not sock.poll(timeout=max(1,min(250,int((stop-time.monotonic())*1000)))):
                continue
            frames=sock.recv_multipart()
            receipt_elapsed=time.monotonic()-start
            if receipt_elapsed>=duration_seconds:
                break
            received=utc_now().isoformat()
            if conn is not None and stamp(received)>=cohort["end"]:
                break
            req=phases.ingest(frames,received,receipt_elapsed)
            if req is not None and conn is not None:
                try:
                    value=record(conn,predictor,cohort_id,req,evidence=reconciler.last_evidence)
                    reconciler.counts["recorded_origins"]+=1
                    for p in value["prediction"]["forecasts"]:
                        reconciler.counts["forecast:"+p["status"]]+=1
                except (ValueError,sqlite3.IntegrityError):
                    reconciler.counts["ledger_rejected"]+=1
            elif req is not None and shadow_predictor is not None:
                if features is not None:
                    features.observe(req)
                shadow_infer(shadow_predictor,req,reconciler.counts)
            windows.observe(receipt_elapsed,reconciler.counts,len(reconciler.schedules))
        finished=time.monotonic()-start
    finally:
        sock.close()
        ctx.term()
    report={"schema":"railnet-infoplus-capture-1","provider":PROVIDER,
            "mode":"shadow_diagnostic" if shadow_predictor is not None else ("diagnostic" if conn is None else "unverified_adapter_cohort"),
            "shadow_model_sha256":shadow_predictor.bundle_sha256 if shadow_predictor is not None else None,
            "elapsed_seconds":round(finished,3),**reconciler.summary(),
            "capture_windows":windows.summary(finished),
            "capture_phases":phases.summary(finished),
            "live_feature_support":features.summary() if features is not None else None,
            "limitations":"Provider-reported completed status, not independent ground truth. Best-effort feed may lose messages. Diagnostic counts are not forecast accuracy."}
    validate_phase_counts(report,warmup_seconds)
    report["origin_coverage"]=build_origin_coverage(report)
    return report


@contextmanager
def subscriber_lock(path):
    """Refuse concurrent captures within a local project directory.

    Does not enforce the quota across multiple computers. A crashed process
    leaves a lock requiring explicit operator inspection before removal.
    """
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    identity=json.dumps({"pid":os.getpid(),"token":secrets.token_hex(16)})
    try:
        with path.open("x",encoding="utf-8") as f:
            f.write(identity)
    except FileExistsError:
        raise ValueError("InfoPlus subscriber lock exists; verify no other capture is running") from None
    try:
        yield
    finally:
        try:
            if path.read_text(encoding="utf-8")==identity:
                path.unlink()
        except FileNotFoundError:
            pass


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--duration-seconds",type=int,default=60)
    a.add_argument("--max-messages",type=int,default=5000)
    a.add_argument("--output",type=Path)
    a.add_argument("--db",type=Path)
    a.add_argument("--model-dir",type=Path)
    a.add_argument("--shadow-model-dir",type=Path,help="Frozen model; publish aggregate inference status counts only")
    a.add_argument("--cohort")
    a.add_argument("--training-profile",type=Path,help="Matching aggregate training profile; shadow audit only")
    args=a.parse_args(argv)
    options=(args.db,args.model_dir,args.cohort)
    if any(options) and not all(options):
        a.error("Supply all of --db, --model-dir and --cohort, or none")
    if args.training_profile and not args.shadow_model_dir:
        a.error("Training feature audit requires --shadow-model-dir")
    if args.shadow_model_dir and any(options):
        a.error("Shadow inference and registered ledger modes are mutually exclusive")
    with subscriber_lock(Path("data/infoplus-subscriber.lock")):
        if all(options):
            if not args.db.is_file():
                a.error("Register a prospective cohort before capture")
            predictor=FrozenPredictor(args.model_dir,"historical")
            with sqlite3.connect(args.db) as conn:
                result=collect(duration_seconds=args.duration_seconds,max_messages=args.max_messages,
                               conn=conn,predictor=predictor,cohort_id=args.cohort)
        else:
            shadow=FrozenPredictor(args.shadow_model_dir,"historical") if args.shadow_model_dir else None
            profile=json.loads(args.training_profile.read_text(encoding="utf-8")) if args.training_profile else None
            result=collect(duration_seconds=args.duration_seconds,max_messages=args.max_messages,
                           shadow_predictor=shadow,training_profile=profile)
    output=json.dumps(result,indent=2,allow_nan=False)+"\n"
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(output,encoding="utf-8")
    print(output,end="")
    if not result["counts"].get("frames"):
        a.exit(2,"No feed messages received; connectivity is not established.\n")


if __name__=="__main__":
    main()
