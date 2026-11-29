"""Retrospective joint endpoint outcome audit for fixed timetable itineraries.

A completed itinerary is a proxy for feasible boarding and transfer under a
fixed minimum time, not evidence that a passenger actually travelled.
No outcomes participate in schedule search or candidate ordering.
"""
from collections import Counter
import math
from pathlib import Path

import pandas as pd

from .timetable_journeys import COLUMNS,checksum,timestamp,SCHEMA

OUTCOME_COLUMNS={"Stop:Departure delay":"dep_delay","Stop:Departure cancelled":"dep_flag",
                 "Stop:Arrival delay":"arr_delay","Stop:Arrival cancelled":"arr_flag"}
FLAGS={"true":True,"1":True,"1.0":True,"false":False,"0":False,"0.0":False}
STATUSES=("completed_by_deadline","completed_late","cancelled_endpoint",
          "missed_initial_departure","missed_transfer","unknown_identity",
          "unknown_endpoint_outcome","inconsistent_actual_order")


def key(leg,side):
    return (leg["service_date"],leg["service_id"],
            leg["from"] if side=="dep" else leg["to"])


def requested(reports):
    keys=set()
    for r in reports:
        if r["schema"]!=SCHEMA or r["returned_count"]!=len(r["journeys"]):
            raise ValueError("Invalid timetable search result")
        for j in r["journeys"]:
            for leg in j["legs"]:
                keys.update((key(leg,"dep"),key(leg,"arr")))
    return keys


def read_endpoints(paths,inputs,wanted):
    """Load outcomes after search, against the same immutable archive hashes."""
    paths=list(map(Path,paths))
    by_name={r["file"]:r["sha256"] for r in inputs}
    if len(paths)!=len(by_name) or len(inputs)!=len(by_name) or {p.name for p in paths}!=set(by_name):
        raise ValueError("Outcome archives must match schedule provenance")
    frames=[]
    columns=COLUMNS|OUTCOME_COLUMNS
    days={k[0] for k in wanted}
    services={k[1] for k in wanted}
    stations={k[2] for k in wanted}
    for path in paths:
        if checksum(path)!=by_name[path.name]:
            raise ValueError("Outcome archive differs from schedule input")
        for raw in pd.read_csv(path,usecols=list(columns),dtype=str,
                               keep_default_na=False,chunksize=200000):
            raw=raw.rename(columns=columns)
            keep=raw.service_date.isin(days)&raw.service_id.str.strip().isin(services)&raw.station.str.strip().str.upper().isin(stations)
            if keep.any():
                frames.append(raw.loc[keep])
        if checksum(path)!=by_name[path.name]:
            raise ValueError("Outcome archive changed during read")
    return pd.concat(frames,ignore_index=True) if frames else pd.DataFrame(columns=list(columns.values()))


def index_endpoints(raw,wanted):
    """Quarantine duplicates instead of choosing the most favorable outcome."""
    d=raw.copy()
    for c in ("service_date","service_id","station","stop_id","train_number","operator","service_type"):
        d[c]=d[c].fillna("").astype(str).str.strip()
    d.station=d.station.str.upper()
    d["dep_time"]=timestamp(d.departure.fillna("").astype(str))
    d["arr_time"]=timestamp(d.arrival.fillna("").astype(str))
    d["duplicate_stop"]=d.stop_id.duplicated(keep=False)
    matched,bad={},set()
    for r in d.to_dict("records"):
        k=(r["service_date"],r["service_id"],r["station"])
        if k not in wanted:
            continue
        if k in matched or k in bad or not r["stop_id"] or r["duplicate_stop"]:
            matched.pop(k,None)
            bad.add(k)
        else:
            matched[k]=r
    return matched,{"requested_endpoints":len(wanted),"unique_endpoints":len(matched),
                    "ambiguous_endpoints":len(bad),"unmatched_endpoints":len(wanted)-len(matched)-len(bad)}


def endpoint(leg,side,index):
    r=index.get(key(leg,side))
    time=pd.Timestamp(leg["scheduled_departure_utc"] if side=="dep" else leg["scheduled_arrival_utc"])
    if (r is None or any(r[c]!=leg[c] for c in ("train_number","operator","service_type"))
        or pd.isna(r[side+"_time"]) or r[side+"_time"]!=time):
        return None
    flag=FLAGS.get(str(r[side+"_flag"]).strip().lower())
    actual=None
    if flag is False:
        try:
            delay=float(r[side+"_delay"])
            if math.isfinite(delay):
                actual=time+pd.Timedelta(minutes=delay)
        except (ValueError,TypeError,OverflowError):
            pass
    return {"cancelled":flag,"actual":actual}


def score(j,r,index):
    legs=j["legs"]
    if len(legs) not in (1,2) or j["transfers"]!=len(legs)-1:
        raise ValueError("Invalid itinerary structure")
    if len(legs)==2 and legs[0]["to"]!=legs[1]["from"]:
        raise ValueError("Disconnected itinerary")
    events=[endpoint(leg,side,index) for leg in legs for side in ("dep","arr")]
    def result(status,arrival=None):
        label=1 if status=="completed_by_deadline" else 0 if status in STATUSES[1:5] else None
        return {"status":status,"completed_by_deadline":label,
                "actual_arrival_utc":arrival.isoformat() if arrival is not None else None}
    if any(e is None for e in events):
        return result("unknown_identity")
    if any(e["cancelled"] is True for e in events):
        return result("cancelled_endpoint")
    if any(e["cancelled"] is not False or e["actual"] is None for e in events):
        return result("unknown_endpoint_outcome")
    times=[e["actual"] for e in events]
    if any(times[i+1]<=times[i] for i in range(0,len(times),2)):
        return result("inconsistent_actual_order")
    if times[0]<pd.Timestamp(r["query_start_utc"]):
        return result("missed_initial_departure")
    if len(legs)==2 and times[2]-times[1]<pd.Timedelta(minutes=r["min_transfer_minutes"]):
        return result("missed_transfer")
    arrival=times[-1]
    return result("completed_by_deadline" if arrival<=pd.Timestamp(r["arrival_deadline_utc"])
                  else "completed_late",arrival)


def summarize(rows):
    counts=Counter(r["status"] for r in rows)
    n=len(rows)
    known=sum(r["completed_by_deadline"] is not None for r in rows)
    success=counts["completed_by_deadline"]
    return {"candidates":n,"known":known,"unknown":n-known,
            "dispositions":{s:counts[s] for s in STATUSES},
            "known_success_fraction":success/known if known else None,
            "missing_outcome_bounds":[success/n,(success+n-known)/n] if n else None}


def evaluate(reports,raw):
    wanted=requested(reports)
    index,audit=index_endpoints(raw,wanted)
    scored=[]
    for r in reports:
        outcomes=[score(j,r,index) for j in r["journeys"]]
        scored.append({"search":r,"outcomes":outcomes})
    return scored,audit
