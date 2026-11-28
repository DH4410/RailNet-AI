"""Evaluate captured NS departure estimates against later public archive outcomes.

Strict identity matching, predeclared scheduled lead bins, one latest snapshot
per event/bin, and explicit coverage/ambiguity reporting. No passenger records.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3

from .ns_snapshots import PROVIDER, station_code, utc_stamp

FIELDS=("Service:RDT-ID","Service:Date","Service:Company","Service:Train number",
        "Stop:RDT-ID","Stop:Station code","Stop:Departure time",
        "Stop:Departure delay","Stop:Departure cancelled")
LEAD_BINS=((0,5),(5,15),(15,30),(30,60))
NUMBER=re.compile(r"[0-9]{1,10}\Z")


def number(value):
    """Match only single numeric train numbers; no guessing split services."""
    if value is None or isinstance(value,bool):
        return None
    s=str(value).strip()
    return str(int(s)) if NUMBER.fullmatch(s) else None


def operator(value):
    if not isinstance(value,str) or not value.strip():
        return None
    s=" ".join(value.casefold().split())
    return "ns" if s in {"ns","nederlandse spoorwegen"} else s


def identity(station,train,carrier,scheduled):
    train,carrier=number(train),operator(carrier)
    if train is None or carrier is None or not isinstance(scheduled,str):
        return None
    try:
        return (station_code(station),train,carrier,utc_stamp(scheduled))
    except (ValueError,TypeError,OverflowError):
        return None


def lead_bin(minutes):
    for low,high in LEAD_BINS:
        if low<=minutes<high:
            return f"{low}-{high}min"
    return None


def select_snapshots(snapshots):
    """Select the latest pre-scheduled receipt per event/bin without reading labels."""
    choices,ties={},set()
    audit={"snapshots":0,"board_rows":0,"source_rejected_rows":0,
           "invalid_identity":0,"outside_lead_bins":0,"duplicate_board_rows":0,
           "same_receipt_conflicts":0}
    for snap in snapshots:
        if snap.get("schema")!="railnet-ns-board-1" or snap.get("provider")!=PROVIDER:
            raise ValueError("Unexpected snapshot contract")
        received=utc_stamp(snap["received_at_utc"])
        request=utc_stamp(snap["request_started_at_utc"])
        if request>received:
            raise ValueError("Receipt predates request")
        audit["snapshots"]+=1
        audit["source_rejected_rows"]+=int(snap["rejected_row_count"])
        staged={}
        duplicates=set()
        for row in snap["departures"]:
            audit["board_rows"]+=1
            if row.get("is_confirmed_departure") is not False:
                raise ValueError("Board estimates must not masquerade as confirmed departures")
            key=identity(snap["station"],row.get("train_number"),row.get("operator"),
                         row.get("scheduled_departure_utc"))
            if key is None:
                audit["invalid_identity"]+=1
                continue
            lead=(datetime.fromisoformat(key[3])-datetime.fromisoformat(received)).total_seconds()/60
            bucket=lead_bin(lead)
            if bucket is None:
                audit["outside_lead_bins"]+=1
                continue
            key=(key,bucket)
            if key in staged:
                duplicates.add(key)
            staged[key]={"received_at_utc":received,
                         "provider_cancelled":row.get("provider_cancelled"),
                         "provider_reported_delay_minutes":row.get("provider_reported_delay_minutes")}
        # An ambiguous board must not cause selection of a guessed duplicate.
        for key in duplicates:
            audit["duplicate_board_rows"]+=1
        for key,candidate in staged.items():
            previous=choices.get(key)
            if previous is None or received>previous["received_at_utc"]:
                choices[key]=candidate
                ties.discard(key)
            elif received==previous["received_at_utc"] and candidate!=previous:
                ties.add(key)
            if key in duplicates and received==choices[key]["received_at_utc"]:
                ties.add(key)
    audit["same_receipt_conflicts"]=len(ties)
    for key in ties:
        choices.pop(key,None)
    audit["selected_event_bin_pairs"]=len(choices)
    audit["distinct_events"]=len({key[0] for key in choices})
    return choices,audit


def archive_rows(paths):
    if not paths or len({Path(p).resolve() for p in paths})!=len(paths):
        raise ValueError("Provide distinct public archive files")
    for path in map(Path,paths):
        opener=gzip.open if path.suffix==".gz" else open
        with opener(path,"rt",encoding="utf-8-sig",newline="") as stream:
            reader=csv.DictReader(stream)
            if not set(FIELDS).issubset(reader.fieldnames or ()):
                raise ValueError("Unrecognized public archive schema: "+path.name)
            yield from reader


def archive_flag(value):
    return {"true":True,"false":False,"1":True,"0":False,"1.0":True,"0.0":False}.get(
        str(value).strip().lower())


def numeric(value):
    if isinstance(value,bool) or value is None:
        return None
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (TypeError,ValueError,OverflowError):
        return None


def match_outcomes(choices, rows):
    """Join strict identity to unique finalized stop records, not nearest times."""
    wanted={key[0] for key in choices}
    matches={}
    ambiguous=set()
    audit={"archive_rows_scanned":0,"matching_archive_rows":0,"malformed_matching_ids":0}
    for row in rows:
        audit["archive_rows_scanned"]+=1
        key=identity(row.get("Stop:Station code"),row.get("Service:Train number"),
                     row.get("Service:Company"),row.get("Stop:Departure time"))
        if key not in wanted:
            continue
        audit["matching_archive_rows"]+=1
        if key in matches or key in ambiguous:
            ambiguous.add(key)
            matches.pop(key,None)
            continue
        if not str(row.get("Service:RDT-ID") or "").strip() or not str(row.get("Stop:RDT-ID") or "").strip():
            audit["malformed_matching_ids"]+=1
            ambiguous.add(key)
            continue
        try:
            datetime.strptime(row.get("Service:Date",""),"%Y-%m-%d")
        except (ValueError,TypeError):
            audit["malformed_matching_ids"]+=1
            ambiguous.add(key)
            continue
        cancelled=archive_flag(row.get("Stop:Departure cancelled"))
        delay=numeric(row.get("Stop:Departure delay"))
        actual=None
        if cancelled is False and delay is not None:
            try:
                actual=datetime.fromisoformat(key[3])+timedelta(minutes=delay)
            except OverflowError:
                delay=None
        matches[key]={"cancelled":cancelled,"delay":delay,"actual":actual}
    audit["unique_matched_events"]=len(matches)
    audit["ambiguous_events"]=len(ambiguous)
    audit["unmatched_events"]=len(wanted)-len(matches)-len(ambiguous)
    return matches,ambiguous,audit


def evaluate(choices, matches, ambiguous):
    """Evaluate provider point estimates only where the later archive supplies a label."""
    result={}
    for low,high in LEAD_BINS:
        bucket=f"{low}-{high}min"
        count={k:0 for k in ("selected","unmatched","ambiguous","matched","unknown_outcome",
              "post_departure_excluded","cancelled_outcome","completed_outcome",
              "unknown_provider_cancelled","known_cancellation_pairs",
              "true_positive","true_negative","false_positive","false_negative",
              "missing_provider_delay","scored_delay_pairs")}
        absolute=baseline=signed=square=0.
        for (key,b),p in choices.items():
            if b!=bucket:
                continue
            count["selected"]+=1
            if key in ambiguous:
                count["ambiguous"]+=1
                continue
            if key not in matches:
                count["unmatched"]+=1
                continue
            count["matched"]+=1
            label=matches[key]
            if label["cancelled"] is None or (label["cancelled"] is False and label["actual"] is None):
                count["unknown_outcome"]+=1
                continue
            if label["actual"] is not None and datetime.fromisoformat(p["received_at_utc"])>=label["actual"]:
                count["post_departure_excluded"]+=1
                continue
            cancelled=label["cancelled"]
            count["cancelled_outcome" if cancelled else "completed_outcome"]+=1
            provider=p["provider_cancelled"]
            if isinstance(provider,bool):
                count["known_cancellation_pairs"]+=1
                classification=("true_positive" if cancelled else "false_positive") if provider else (
                    "false_negative" if cancelled else "true_negative")
                count[classification]+=1
            else:
                count["unknown_provider_cancelled"]+=1
            if cancelled:
                continue
            estimate=numeric(p["provider_reported_delay_minutes"])
            if provider is not False or estimate is None:
                count["missing_provider_delay"]+=1
                continue
            y=label["delay"]
            error=estimate-y
            # All finite provider timestamps and matching archive outcomes are
            # retained; no test-error trimming or winsorizing.
            absolute+=abs(error)
            baseline+=abs(y)
            signed+=error
            square+=error**2
            count["scored_delay_pairs"]+=1
        n=count["scored_delay_pairs"]
        result[bucket]={**count,
            "provider_delay_mae_minutes":absolute/n if n else None,
            "scheduled_zero_mae_minutes":baseline/n if n else None,
            "provider_delay_bias_minutes":signed/n if n else None,
            "provider_delay_rmse_minutes":math.sqrt(square/n) if n else None,
            "delay_estimate_coverage":n/count["completed_outcome"] if count["completed_outcome"] else None}
    return result


def snapshots_from_db(path):
    if not Path(path).is_file():
        raise ValueError("Capture database not found")
    # Open read-only, without modifying an existing capture database.
    uri=Path(path).resolve().as_uri()+"?mode=ro"
    with sqlite3.connect(uri,uri=True) as conn:
        for (data,) in conn.execute("SELECT payload_json FROM board_snapshots ORDER BY received_at,snapshot_id"):
            yield json.loads(data)


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("archives",nargs="+",type=Path)
    a.add_argument("--db",type=Path,required=True)
    a.add_argument("--output",type=Path,default=Path("reports/live_evaluation.json"))
    args=a.parse_args(argv)
    selected,selection_audit=select_snapshots(snapshots_from_db(args.db))
    matches,ambiguous,match_audit=match_outcomes(selected,archive_rows(args.archives))
    report={"schema":"railnet-provider-evaluation-1","source_kind":"captured_provider_estimates",
            "provider":PROVIDER,"outcome_source":"Rijden de Treinen, CC BY 4.0",
            "protocol":"exact train number/operator/station/scheduled UTC, latest receipt in fixed scheduled lead bin",
            "selection_audit":selection_audit,"archive_audit":match_audit,
            "results":evaluate(selected,matches,ambiguous),
            "inputs":[],"limitations":"Archive outcomes are finalized provider-derived labels, not independent ground truth. Repeated lead bins are correlated. No claims about RailNet ML or live arrival forecasts."}
    for path in args.archives:
        with path.open("rb") as f:
            report["inputs"].append({"file":path.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
