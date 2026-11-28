"""Append-only prospective prediction ledger.

SQLite triggers prevent ordinary UPDATE/DELETE. Hash checks detect accidental
corruption, not an adversarial database owner. The external adapter is not yet
authenticated; this is infrastructure for a future prospective study.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import re
from pathlib import Path
import sqlite3

from .ns_snapshots import utc_now
from .prospective import FrozenPredictor, canonical, digest, normalize, origin_key, stamp, seconds

LEDGER_SCHEMA="railnet-prediction-ledger-1"


def init(conn):
    conn.executescript("""
    PRAGMA foreign_keys=ON;
    PRAGMA recursive_triggers=ON;
    CREATE TABLE IF NOT EXISTS cohorts (
        cohort_id TEXT PRIMARY KEY, registered_at TEXT NOT NULL, payload TEXT NOT NULL,
        sha256 TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS predictions (
        prediction_id TEXT PRIMARY KEY, cohort_id TEXT NOT NULL REFERENCES cohorts(cohort_id),
        origin_key TEXT NOT NULL, event_key TEXT NOT NULL, recorded_at TEXT NOT NULL,
        payload TEXT NOT NULL, sha256 TEXT NOT NULL,
        UNIQUE(cohort_id,origin_key), UNIQUE(cohort_id,event_key)
    );
    CREATE TRIGGER IF NOT EXISTS cohorts_no_replace BEFORE INSERT ON cohorts
        WHEN EXISTS(SELECT 1 FROM cohorts WHERE cohort_id=NEW.cohort_id)
        BEGIN SELECT RAISE(ABORT,'cohort already registered'); END;
    CREATE TRIGGER IF NOT EXISTS predictions_no_replace BEFORE INSERT ON predictions
        WHEN EXISTS(SELECT 1 FROM predictions WHERE prediction_id=NEW.prediction_id OR
            (cohort_id=NEW.cohort_id AND (origin_key=NEW.origin_key OR event_key=NEW.event_key)))
        BEGIN SELECT RAISE(ABORT,'prediction already recorded'); END;
    CREATE TRIGGER IF NOT EXISTS cohorts_no_update BEFORE UPDATE ON cohorts
        BEGIN SELECT RAISE(ABORT,'append-only cohorts'); END;
    CREATE TRIGGER IF NOT EXISTS cohorts_no_delete BEFORE DELETE ON cohorts
        BEGIN SELECT RAISE(ABORT,'append-only cohorts'); END;
    CREATE TRIGGER IF NOT EXISTS predictions_no_update BEFORE UPDATE ON predictions
        BEGIN SELECT RAISE(ABORT,'append-only predictions'); END;
    CREATE TRIGGER IF NOT EXISTS predictions_no_delete BEFORE DELETE ON predictions
        BEGIN SELECT RAISE(ABORT,'append-only predictions'); END;
    """)


def checked(payload,checksum):
    value=json.loads(payload)
    if digest(value)!=checksum:
        raise ValueError("Ledger checksum mismatch")
    return value


def register(conn,predictor,provider,cohort_id,start,end,*,clock=utc_now):
    """Declare one frozen bundle, provider, and prospective capture period."""
    init(conn)
    now=stamp(clock().isoformat())
    start,end=stamp(start),stamp(end)
    if not now<=start<end or seconds(end,start)>93*86400:
        raise ValueError("Register a future capture period of at most 93 days")
    if not isinstance(provider,str) or not provider.strip():
        raise ValueError("Provider required")
    if not isinstance(cohort_id,str) or not cohort_id.strip() or len(cohort_id)>100:
        raise ValueError("Invalid cohort ID")
    kind="synthetic" if predictor.manifest["source_kind"]=="synthetic" else "external_adapter"
    value={"schema":LEDGER_SCHEMA,"cohort_id":cohort_id,"registered_at":now,
           "start":start,"end":end,"provider":provider.strip(),"source_kind":kind,
           "bundle_sha256":predictor.bundle_sha256,
           "protocol":"first recorded origin only; conditional arrival; 90/95% intervals; no retraining"}
    with conn:
        conn.execute("INSERT INTO cohorts VALUES(?,?,?,?)",
                     (cohort_id,now,canonical(value),digest(value)))
    return value


def get_cohort(conn,cohort_id):
    row=conn.execute("SELECT payload,sha256 FROM cohorts WHERE cohort_id=?",(cohort_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown cohort")
    return checked(*row)


def validate_evidence(req,evidence):
    """Bind optional raw InfoPlus message hashes to their receipt-time contract."""
    if evidence is None:
        return
    if not isinstance(evidence,dict) or set(evidence)!={"schema","dvs_sha256","rit_sha256",
            "dvs_produced_at","rit_produced_at","rit_expires_at"}:
        raise ValueError("Unexpected adapter evidence fields")
    if evidence["schema"]!="railnet-infoplus-evidence-1" or req["provider"]!="ndov-infoplus-raw":
        raise ValueError("Adapter evidence does not match provider")
    for field in ("dvs_sha256","rit_sha256"):
        if not isinstance(evidence[field],str) or not re.fullmatch(r"[a-f0-9]{64}",evidence[field]):
            raise ValueError("Invalid source message checksum")
    dvs,rit,expiry=(stamp(evidence[k]) for k in ("dvs_produced_at","rit_produced_at","rit_expires_at"))
    if not (req["departure"]["event_time"]<=dvs<=req["departure"]["received_at"] and
            rit<=req["schedule_received_at"]<=req["departure"]["received_at"]<expiry):
        raise ValueError("Adapter evidence timestamps contradict the input")


def record(conn,predictor,cohort_id,request,*,clock=utc_now,evidence=None):
    """Capture once; do not retry an origin to choose a more favorable result."""
    init(conn)
    cohort=get_cohort(conn,cohort_id)
    req=normalize(request)
    validate_evidence(req,evidence)
    if (req["provider"]!=cohort["provider"] or req["source_kind"]!=cohort["source_kind"] or
        predictor.bundle_sha256!=cohort["bundle_sha256"]):
        raise ValueError("Provider, source or frozen model differs from registered cohort")
    decision=stamp(clock().isoformat())
    if not cohort["start"]<=decision<cohort["end"]:
        raise ValueError("Decision outside registered capture period")
    if req["departure"]["received_at"]<cohort["start"]:
        raise ValueError("Departure received before capture period")
    key=canonical(list(origin_key(req)))
    event=canonical([req["provider"],req["departure"]["event_id"]])
    # Detect a duplicate before running inference. An exact repeated request
    # returns its original record, never a later forecast.
    old=conn.execute("SELECT payload,sha256 FROM predictions WHERE cohort_id=? AND (origin_key=? OR event_key=?)",
                     (cohort_id,key,event)).fetchall()
    if old:
        if len(old)==1:
            existing=checked(*old[0])
            if existing["prediction"]["input_sha256"]==digest(req):
                return existing
        raise ValueError("Conflicting repeated origin or event; first record is retained")
    prediction=predictor.predict(req,decision_time=decision)
    recorded=stamp(clock().isoformat())
    if recorded<decision or recorded>=cohort["end"]:
        raise ValueError("Recording time outside capture period or clock moved backwards")
    # Forecasts that become noncausal during computation are explicit abstentions.
    for row in prediction["forecasts"]:
        if row["status"]=="estimated" and stamp(row["predicted_arrival"])<=recorded:
            for field in ("predicted_arrival","predicted_delay_minutes","intervals_delay_minutes","feature_sha256"):
                row.pop(field,None)
            row["status"]="noncausal_at_recording"
    value={"schema":LEDGER_SCHEMA,"cohort_id":cohort_id,"recorded_at":recorded,
           "request":req,"prediction":prediction}
    if evidence is not None:
        value["adapter_evidence"]=evidence
    checksum=digest(value)
    with conn:
        conn.execute("INSERT INTO predictions VALUES(?,?,?,?,?,?,?)",
                     (checksum,cohort_id,key,event,recorded,canonical(value),checksum))
    return value


def records(conn,cohort_id):
    cohort=get_cohort(conn,cohort_id)
    for ident,key,event,recorded,payload,checksum in conn.execute(
        "SELECT prediction_id,origin_key,event_key,recorded_at,payload,sha256 FROM predictions "
        "WHERE cohort_id=? ORDER BY recorded_at,prediction_id",(cohort_id,)):
        value=checked(payload,checksum)
        req=normalize(value["request"])
        validate_evidence(req,value.get("adapter_evidence"))
        p=value["prediction"]
        if (ident!=checksum or value["cohort_id"]!=cohort_id or value["recorded_at"]!=recorded or
            not cohort["start"]<=p["decision_time"]<=recorded<cohort["end"] or
            p["bundle_sha256"]!=cohort["bundle_sha256"] or p["input_sha256"]!=digest(req) or
            key!=canonical(list(origin_key(req))) or event!=canonical([req["provider"],req["departure"]["event_id"]]) or
            req["provider"]!=cohort["provider"] or req["source_kind"]!=cohort["source_kind"]):
            raise ValueError("Ledger identity or cohort contract mismatch")
        yield value


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--db",type=Path,required=True)
    s=a.add_subparsers(dest="command",required=True)
    for name in ("register","record"):
        sub=s.add_parser(name)
        sub.add_argument("--model-dir",type=Path,required=True)
        sub.add_argument("--synthetic",action="store_true")
        sub.add_argument("--cohort",required=True)
        if name=="register":
            sub.add_argument("--provider",required=True)
            sub.add_argument("--start",required=True)
            sub.add_argument("--end",required=True)
        else:
            sub.add_argument("input",type=Path)
    inspect=s.add_parser("inspect")
    inspect.add_argument("--cohort",required=True)
    args=a.parse_args(argv)
    if args.command=="inspect":
        if not args.db.is_file():
            a.error("Ledger does not exist")
        with sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro",uri=True) as conn:
            cohort=get_cohort(conn,args.cohort)
            rows=list(records(conn,args.cohort))
        result={"cohort":cohort,"recorded_origins":len(rows),
                "statuses":{status:sum(r["status"]==status for v in rows for r in v["prediction"]["forecasts"])
                            for status in sorted({r["status"] for v in rows for r in v["prediction"]["forecasts"]})}}
    else:
        predictor=FrozenPredictor(args.model_dir,"synthetic" if args.synthetic else "historical")
        args.db.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(args.db) as conn:
            if args.command=="register":
                result=register(conn,predictor,args.provider,args.cohort,args.start,args.end)
            else:
                req=json.loads(args.input.read_text(encoding="utf-8"))
                result=record(conn,predictor,args.cohort,req)
    print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))


if __name__=="__main__":
    main()
