"""Capture point-in-time NS departure board snapshots for future live validation.

Provider-reported actualDateTime may be a prediction. These snapshots are never
completed departure labels. No Mijn NS account or passenger data is involved.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENDPOINT = "https://gateway.apiportal.ns.nl/reisinformatie-api/api/v2/departures"
PROVIDER = "ns-reisinformatie-v2"
MAX_BYTES = 2_000_000
STATION = re.compile(r"(?:[A-Z]|[A-Z0-9]{2,10})\Z")


class FeedError(RuntimeError):
    """Sanitized provider/transport failure without credentials or response body."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise FeedError("Unexpected provider redirect")


def utc_stamp(value):
    if isinstance(value,str):
        value=datetime.fromisoformat(value.replace("Z","+00:00"))
    if not isinstance(value,datetime) or value.utcoffset() is None:
        raise ValueError("An explicit timezone is required")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def utc_now():
    return datetime.now(timezone.utc)


def station_code(value):
    if not isinstance(value,str):
        raise ValueError("Invalid station code")
    value=value.strip()
    if not value.isascii():
        raise ValueError("Invalid station code")
    value=value.upper()
    if not STATION.fullmatch(value):
        raise ValueError("Invalid station code")
    return value


def text(value,max_length=200):
    if value is None:
        return None
    if isinstance(value,(str,int)) and not isinstance(value,bool):
        value=str(value).strip()
        return value[:max_length] if value else None
    return None


def normalize(payload,station,requested_at,received_at):
    """Normalize a board snapshot without inferring actual departure or service date."""
    station=station_code(station)
    requested,received=utc_stamp(requested_at),utc_stamp(received_at)
    if requested>received:
        raise ValueError("Receipt predates request")
    if not isinstance(payload,dict) or not isinstance(payload.get("payload"),dict):
        raise FeedError("Unexpected provider response schema")
    board=payload["payload"]
    rows=board.get("departures")
    if not isinstance(rows,list) or len(rows)>500:
        raise FeedError("Unexpected departure board schema or size")
    departures=[]
    rejected=0
    for row in rows:
        try:
            if not isinstance(row,dict) or not isinstance(row.get("product"),dict):
                raise ValueError("Missing product")
            product=row["product"]
            number=text(product.get("number"),40)
            if not number or not isinstance(row.get("plannedDateTime"),str):
                raise ValueError("Missing identity or schedule")
            scheduled=utc_stamp(row["plannedDateTime"])
            reported=row.get("actualDateTime")
            reported=utc_stamp(reported) if isinstance(reported,str) and reported else None
            cancelled=row.get("cancelled")
            cancelled=cancelled if isinstance(cancelled,bool) else None
            delay=None
            if reported is not None and cancelled is False:
                delay=(datetime.fromisoformat(reported)-datetime.fromisoformat(scheduled)).total_seconds()/60
            operator=text(product.get("operatorName"))
            departures.append({"train_number":number,"operator":operator,
                "category_code":text(product.get("categoryCode"),40),
                "train_category":text(row.get("trainCategory"),80),
                "destination":text(row.get("direction")),
                "scheduled_departure_utc":scheduled,
                "provider_reported_departure_utc":reported,
                "provider_reported_delay_minutes":delay,
                "provider_cancelled":cancelled,
                "provider_departure_status":text(row.get("departureStatus"),80),
                "planned_track":text(row.get("plannedTrack"),40),
                "reported_track":text(row.get("actualTrack"),40),
                "is_confirmed_departure":False})
        except (ValueError,TypeError,OverflowError):
            rejected+=1
    return {"schema":"railnet-ns-board-1","provider":PROVIDER,"station":station,
            "request_started_at_utc":requested,"received_at_utc":received,
            "provider_source":text(board.get("source"),80),
            "data_semantics":"point-in-time board estimates; not actual departure labels",
            "source_row_count":len(rows),"rejected_row_count":rejected,
            "departures":departures}


def fetch(station,key,max_journeys=25,timeout=15,*,opener=None,clock=utc_now):
    """One bounded GET. No automatic retries, redirects or credential logging."""
    station=station_code(station)
    if not isinstance(key,str) or not key.strip() or any(c in key for c in "\r\n"):
        raise ValueError("Set a valid NS_API_KEY environment variable locally")
    if isinstance(max_journeys,bool) or not isinstance(max_journeys,int) or not 1<=max_journeys<=50:
        raise ValueError("max_journeys must be between 1 and 50")
    if not 1<=timeout<=60:
        raise ValueError("Timeout must be between 1 and 60 seconds")
    req=Request(ENDPOINT+"?"+urlencode({"station":station,"maxJourneys":max_journeys}),
                headers={"Ocp-Apim-Subscription-Key":key,
                         "Accept":"application/json","User-Agent":"RailNet-AI/0.9 research collector"},
                method="GET")
    requested=clock()
    transport=opener or build_opener(NoRedirect())
    try:
        with transport.open(req,timeout=timeout) as response:
            data=response.read(MAX_BYTES+1)
            received=clock()
    except HTTPError as exc:
        status=exc.code
        exc.close()
        if status==429:
            raise FeedError("Provider rate limit reached; stop and respect your subscription quota") from None
        if status in (401,403):
            raise FeedError("Provider denied access; verify your authorized subscription key") from None
        raise FeedError(f"Provider returned HTTP {status}") from None
    except (URLError,TimeoutError,OSError):
        raise FeedError("Provider connection failed") from None
    if len(data)>MAX_BYTES:
        raise FeedError("Provider response exceeded size limit")
    try:
        payload=json.loads(data)
    except (UnicodeError,json.JSONDecodeError):
        raise FeedError("Provider did not return valid JSON") from None
    return normalize(payload,station,requested,received)


def init_store(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS board_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            station TEXT NOT NULL,
            requested_at TEXT NOT NULL,
            received_at TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS snapshot_station_time
            ON board_snapshots(station, received_at);
    """)


def store(conn,snapshot):
    """Append a snapshot; duplicate identical captures are idempotent."""
    if snapshot.get("schema")!="railnet-ns-board-1" or snapshot.get("provider")!=PROVIDER:
        raise ValueError("Unexpected snapshot contract")
    station=station_code(snapshot["station"])
    requested=utc_stamp(snapshot["request_started_at_utc"])
    received=utc_stamp(snapshot["received_at_utc"])
    if requested>received:
        raise ValueError("Receipt predates request")
    if any(row.get("is_confirmed_departure") is not False for row in snapshot["departures"]):
        raise ValueError("Board snapshots cannot contain confirmed departure labels")
    data=json.dumps(snapshot,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    identity=hashlib.sha256(data.encode("utf-8")).hexdigest()
    init_store(conn)
    with conn:
        conn.execute("INSERT OR IGNORE INTO board_snapshots VALUES(?,?,?,?,?)",
                     (identity,station,requested,received,data))
    return identity


def as_of(conn,station,issue_time,max_age_seconds=120):
    """Latest captured snapshot available at issue time, or an explicit abstention."""
    station=station_code(station)
    cutoff=utc_stamp(issue_time)
    if not math.isfinite(max_age_seconds) or max_age_seconds<=0:
        raise ValueError("Maximum age must be positive")
    init_store(conn)
    row=conn.execute("""SELECT snapshot_id,received_at,payload_json FROM board_snapshots
        WHERE station=? AND received_at<=? ORDER BY received_at DESC, snapshot_id DESC LIMIT 1""",
        (station,cutoff)).fetchone()
    if row is None:
        return {"status":"no_prior_snapshot","snapshot":None}
    age=(datetime.fromisoformat(cutoff)-datetime.fromisoformat(row[1])).total_seconds()
    if age>max_age_seconds:
        return {"status":"stale_snapshot","age_seconds":age,"snapshot":None}
    snapshot=json.loads(row[2])
    if snapshot["source_row_count"] and not snapshot["departures"]:
        return {"status":"unusable_snapshot","age_seconds":age,"snapshot":None}
    return {"status":"available","age_seconds":age,"snapshot_id":row[0],"snapshot":snapshot}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--db",type=Path,default=Path("data/ns_snapshots.sqlite"))
    sub=a.add_subparsers(dest="command",required=True)
    capture=sub.add_parser("capture",help="Capture one bounded round of authorized NS board requests")
    capture.add_argument("--station",action="append",required=True)
    capture.add_argument("--max-journeys",type=int,default=25)
    capture.add_argument("--spacing-seconds",type=float,default=5)
    show=sub.add_parser("as-of",help="Read a captured point-in-time snapshot")
    show.add_argument("--station",required=True)
    show.add_argument("--issue-time",required=True)
    show.add_argument("--max-age-seconds",type=float,default=120)
    args=a.parse_args(argv)
    if args.command=="capture":
        stations=list(dict.fromkeys(station_code(s) for s in args.station))
        if not 1<=len(stations)<=10 or not 5<=args.spacing_seconds<=300:
            a.error("Use 1–10 distinct stations and 5–300 seconds request spacing; respect your subscription limit")
        key=os.environ.get("NS_API_KEY","")
        if not key.strip():
            a.error("Set NS_API_KEY in your local environment; never commit or share the key")
        args.db.parent.mkdir(parents=True,exist_ok=True)
        results=[]
        with sqlite3.connect(args.db) as conn:
            for i,s in enumerate(stations):
                if i:
                    time.sleep(args.spacing_seconds)
                try:
                    snapshot=fetch(s,key,args.max_journeys)
                except FeedError as exc:
                    a.exit(2,str(exc)+"\n")
                identity=store(conn,snapshot)
                results.append({"station":s,"snapshot_id":identity,
                    "received_at_utc":snapshot["received_at_utc"],
                    "rows":len(snapshot["departures"]),"rejected":snapshot["rejected_row_count"]})
        result={"provider":PROVIDER,"captures":results,
                "note":"Provider estimates only, not confirmed train movements or passenger records."}
    else:
        if not args.db.is_file():
            a.error("Snapshot database not found")
        with sqlite3.connect(args.db) as conn:
            result=as_of(conn,args.station,args.issue_time,args.max_age_seconds)
    print(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False))


if __name__=="__main__":
    main()
