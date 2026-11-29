"""Historical timetable-only journey search; never inspect actual outcome columns.

Initial scope: NS Intercity/Sprinter, direct and one-transfer journeys, exact
scheduled stops. This is a comparator for future journey reliability research,
not a current timetable or a passenger-facing route recommendation.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import re

import pandas as pd

from .ns_snapshots import station_code, utc_stamp, utc_now

COLUMNS={"Service:Date":"service_date","Service:RDT-ID":"service_id",
         "Service:Train number":"train_number","Service:Company":"operator",
         "Service:Type":"service_type","Stop:RDT-ID":"stop_id",
         "Stop:Station code":"station","Stop:Arrival time":"arrival",
         "Stop:Departure time":"departure"}
SCHEMA="railnet-timetable-journeys-1"
LOCAL="Europe/Amsterdam"
MAX_ROWS=1_000_000
MAX_CANDIDATES=100_000
LIMITATIONS=("Historical archive timetable only, not current travel advice. "
             "Schedule may incorporate retrospective revisions; publication at query time is not verified. "
             "NS Intercity/Sprinter only; direct or one transfer, no walking, capacity, platform or ticket checks. "
             "No delay/cancellation outcomes, missed-transfer probabilities or ML estimates are used. "
             "An absent journey is not evidence that no other route exists.")


@dataclass(frozen=True)
class Query:
    origin:str
    destination:str
    start:pd.Timestamp
    deadline:pd.Timestamp
    latest_departure:pd.Timestamp
    min_transfer_minutes:int
    max_transfer_minutes:int
    max_transfers:int
    limit:int


def query(origin,destination,start,*,duration_minutes=240,departure_window_minutes=90,
          min_transfer_minutes=5,max_transfer_minutes=90,max_transfers=1,limit=20):
    origin,destination=station_code(origin),station_code(destination)
    if origin==destination:
        raise ValueError("Origin and destination must differ")
    vals=(duration_minutes,departure_window_minutes,min_transfer_minutes,
          max_transfer_minutes,max_transfers,limit)
    if any(type(n) is not int for n in vals) or not (
        1<=duration_minutes<=360 and 1<=departure_window_minutes<=min(180,duration_minutes)
        and 1<=min_transfer_minutes<=max_transfer_minutes<=120
        and 0<=max_transfers<=1 and 1<=limit<=50):
        raise ValueError("Invalid bounded timetable query")
    start=pd.Timestamp(utc_stamp(start))
    return Query(origin,destination,start,start+pd.Timedelta(minutes=duration_minutes),
                 start+pd.Timedelta(minutes=departure_window_minutes),
                 min_transfer_minutes,max_transfer_minutes,max_transfers,limit)


def required_days(q):
    # Include the previous local service date for after-midnight services.
    first=q.start.tz_convert(LOCAL).date()-timedelta(days=1)
    last=q.deadline.tz_convert(LOCAL).date()
    return {(first+timedelta(days=i)).isoformat() for i in range((last-first).days+1)}


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def read_schedule(paths,q,*,now=None):
    """Stream exact complete-month archives; read only scheduled-event columns."""
    return read_schedule_days(paths,required_days(q),now=now)


def read_schedule_days(paths,days,*,now=None):
    """Read the fixed schedule-only service dates for a bounded retrospective batch."""
    days=set(days)
    if not days or len(days)>16:
        raise ValueError("Require 1–16 scheduled service dates")
    months={d[:7] for d in days}
    expected={f"services-{m}.csv.gz":m for m in months}
    paths=list(map(Path,paths))
    if len(paths)!=len(expected) or {p.name for p in paths}!=set(expected):
        raise ValueError("Provide exactly the required monthly archives: "+", ".join(sorted(expected)))
    current=pd.Timestamp(utc_stamp(now if now is not None else utc_now())).tz_convert(LOCAL).strftime("%Y-%m")
    if any(m>=current for m in months):
        raise ValueError("Only completed historical calendar months may be loaded")
    frames=[]
    inputs=[]
    selected=0
    for p in sorted(paths,key=lambda p:p.name):
        m=expected[p.name]
        year,month=map(int,m.split("-"))
        calendar={f"{m}-{d:02d}" for d in range(1,monthrange(year,month)[1]+1)}
        seen=set()
        before=checksum(p)
        for chunk in pd.read_csv(p,usecols=list(COLUMNS),dtype=str,
                                 keep_default_na=False,chunksize=200000):
            chunk=chunk.rename(columns=COLUMNS)
            seen.update(chunk.service_date.unique())
            keep=chunk.loc[chunk.service_date.isin(days)].copy()
            selected+=len(keep)
            if selected>MAX_ROWS:
                raise ValueError("Selected timetable exceeds row bound")
            if not keep.empty:
                frames.append(keep)
        if seen!=calendar:
            raise ValueError("Incomplete or unexpected service calendar: "+p.name)
        if checksum(p)!=before:
            raise ValueError("Archive changed during read: "+p.name)
        inputs.append({"file":p.name,"sha256":before})
    if not frames:
        raise ValueError("No scheduled rows on selected service dates")
    return pd.concat(frames,ignore_index=True),inputs


def timestamp(values):
    aware=values.str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$",regex=True)
    return pd.to_datetime(values.where(aware),format="ISO8601",utc=True,errors="coerce")


def services(raw,q):
    """Quarantine an entire identifiable service on malformed planned stops."""
    if not set(COLUMNS.values())<=set(raw.columns):
        raise ValueError("Missing timetable fields")
    if len(raw)>MAX_ROWS:
        raise ValueError("Selected timetable exceeds row bound")
    # Explicit whitelist: extra raw outcome columns cannot influence selection.
    d=raw.loc[:,list(COLUMNS.values())].copy()
    for col in d.columns:
        d[col]=d[col].fillna("").astype(str).str.strip()
    wanted=d.service_date.isin(required_days(q))
    d=d.loc[wanted].copy()
    audit={"input_rows":len(raw),"outside_query_service_dates":int((~wanted).sum()),
           "unidentified_rows":0,"out_of_scope_rows":0,"malformed_service_rows":0,
           "valid_service_rows":0,"valid_services":0}
    identified=d.service_id.ne("")
    audit["unidentified_rows"]=int((~identified).sum())
    d=d.loc[identified].copy()
    d["arr"]=timestamp(d.arrival)
    d["dep"]=timestamp(d.departure)
    d["order"]=d.arr.fillna(d.dep)
    invalid_station=~d.station.str.fullmatch(r"[A-Za-z0-9]{1,10}")|d.station.str.fullmatch(r"[0-9]")
    d["station"]=d.station.str.upper()
    local_day=d.order.dt.tz_convert(LOCAL).dt.strftime("%Y-%m-%d")
    following=(pd.to_datetime(d.service_date,format="%Y-%m-%d")+pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d")
    d["bad"]=(d.stop_id.eq("")|d.stop_id.duplicated(keep=False)|invalid_station|
              ~d.train_number.str.fullmatch(r"[0-9]{1,10}")|d.order.isna()|
              (d.arrival.ne("")&d.arr.isna())|(d.departure.ne("")&d.dep.isna())|
              (d.arr.notna()&d.dep.notna()&d.dep.lt(d.arr))|
              (~local_day.eq(d.service_date)&~local_day.eq(following)))
    result=[]
    for (day,sid),g in d.groupby(["service_date","service_id"],sort=False):
        scope=g.operator.eq("NS")&g.service_type.isin(("Intercity","Sprinter"))
        if not scope.any():
            audit["out_of_scope_rows"]+=len(g)
            continue
        if (not scope.all() or g.service_type.nunique()!=1 or g.train_number.nunique()!=1 or
            not 2<=len(g)<=100 or g.bad.any() or g.order.duplicated().any() or
            g.station.duplicated().any()):
            audit["malformed_service_rows"]+=len(g)
            continue
        g=g.sort_values("order",kind="stable")
        arr=list(g.arr)
        dep=list(g.dep)
        # No missing intermediate event, time reversal or impossible edge.
        if any(pd.isna(dep[i]) or pd.isna(arr[i+1]) or
               not pd.Timedelta(0)<arr[i+1]-dep[i]<=pd.Timedelta(minutes=180)
               for i in range(len(g)-1)):
            audit["malformed_service_rows"]+=len(g)
            continue
        result.append({"key":(day,sid),"train_number":g.train_number.iloc[0],
                       "service_type":g.service_type.iloc[0],"operator":"NS",
                       "stops":tuple(zip(g.station,arr,dep))})
        audit["valid_service_rows"]+=len(g)
    audit["valid_services"]=len(result)
    if sum(audit[k] for k in ("outside_query_service_dates","unidentified_rows",
            "out_of_scope_rows","malformed_service_rows","valid_service_rows"))!=len(raw):
        raise ValueError("Timetable input audit does not reconcile")
    return result,audit


def minutes(a,b):
    return round((a-b).total_seconds()/60,6)


def leg(service,i,j):
    a,b=service["stops"][i],service["stops"][j]
    return {"service_date":service["key"][0],"service_id":service["key"][1],
            "train_number":service["train_number"],"operator":service["operator"],
            "service_type":service["service_type"],"from":a[0],"to":b[0],
            "scheduled_departure_utc":a[2].isoformat(),"scheduled_arrival_utc":b[1].isoformat(),
            "scheduled_stops":j-i,"scheduled_minutes":minutes(b[1],a[2])}


def search(raw,q):
    timetable,audit=services(raw,q)
    return search_prepared(timetable,audit,q)


def search_prepared(timetable,audit,q):
    """Reuse the validated timetable only for the same query service dates."""
    next_legs=defaultdict(list)
    if q.max_transfers:
        for s in timetable:
            codes=[r[0] for r in s["stops"]]
            if q.destination not in codes:
                continue
            j=codes.index(q.destination)
            arrival=s["stops"][j][1]
            if pd.isna(arrival) or not q.start<arrival<=q.deadline:
                continue
            for i in range(j):
                st,_,departure=s["stops"][i]
                if st==q.origin or pd.isna(departure) or departure<q.start:
                    continue
                next_legs[st].append((departure,s["key"],s,i,j))
    times={}
    for st,rows in next_legs.items():
        rows.sort(key=lambda r:(r[0],r[1]))
        times[st]=[r[0] for r in rows]

    found=[]
    def add(first,i,j,second=None,k=None,l=None):
        dep=first["stops"][i][2]
        arrival=(second["stops"][l][1] if second is not None else first["stops"][j][1])
        legs=[leg(first,i,j)]
        if second is not None:
            legs.append(leg(second,k,l))
        key=(arrival,len(legs),-dep.value,tuple((x["service_date"],x["service_id"],
             x["from"],x["to"]) for x in legs))
        found.append((key,{"legs":legs,"transfers":len(legs)-1,
                          "scheduled_departure_utc":dep.isoformat(),
                          "scheduled_arrival_utc":arrival.isoformat(),
                          "scheduled_travel_minutes":minutes(arrival,dep),
                          "scheduled_wait_from_query_minutes":minutes(dep,q.start),
                          "scheduled_transfer_minutes":minutes(second["stops"][k][2],
                              first["stops"][j][1]) if second is not None else None}))
        if len(found)>MAX_CANDIDATES:
            raise ValueError("Candidate bound exceeded; use a narrower query")

    for s in timetable:
        codes=[r[0] for r in s["stops"]]
        if q.origin not in codes:
            continue
        i=codes.index(q.origin)
        dep=s["stops"][i][2]
        if pd.isna(dep) or not q.start<=dep<=q.latest_departure:
            continue
        for j in range(i+1,len(codes)):
            st,arrival,_=s["stops"][j]
            if pd.isna(arrival) or arrival>q.deadline:
                break
            if st==q.destination:
                add(s,i,j)
                break
            if st not in next_legs:
                continue
            low=arrival+pd.Timedelta(minutes=q.min_transfer_minutes)
            high=min(arrival+pd.Timedelta(minutes=q.max_transfer_minutes),q.deadline)
            for _,_,other,k,l in next_legs[st][bisect_left(times[st],low):bisect_right(times[st],high)]:
                if other["key"]==s["key"]:
                    continue
                # A transfer cannot revisit an earlier station in the journey.
                if set(codes[i:j])&{r[0] for r in other["stops"][k+1:l+1]}:
                    continue
                add(s,i,j,other,k,l)
    found.sort(key=lambda pair:pair[0])
    rows=[row for _,row in found[:q.limit]]
    return {"schema":SCHEMA,"origin":q.origin,"destination":q.destination,
            "query_start_utc":q.start.isoformat(),"arrival_deadline_utc":q.deadline.isoformat(),
            "latest_departure_utc":q.latest_departure.isoformat(),"min_transfer_minutes":q.min_transfer_minutes,
            "max_transfer_minutes":q.max_transfer_minutes,"max_transfers":q.max_transfers,
            "service_dates":sorted(required_days(q)),"audit":audit,
            "candidate_count":len(found),"returned_count":len(rows),"journeys":rows,
            "ranking":"earliest scheduled arrival, fewer transfers, later scheduled departure, stable service identity",
            "limitations":LIMITATIONS}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archives",type=Path,nargs="+")
    p.add_argument("--origin",required=True)
    p.add_argument("--destination",required=True)
    p.add_argument("--start",required=True,help="Explicit offset-aware historical timestamp")
    p.add_argument("--duration-minutes",type=int,default=240)
    p.add_argument("--departure-window-minutes",type=int,default=90)
    p.add_argument("--min-transfer-minutes",type=int,default=5)
    p.add_argument("--max-transfer-minutes",type=int,default=90)
    p.add_argument("--max-transfers",type=int,choices=(0,1),default=1)
    p.add_argument("--limit",type=int,default=20)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args(argv)
    q=query(a.origin,a.destination,a.start,duration_minutes=a.duration_minutes,
            departure_window_minutes=a.departure_window_minutes,min_transfer_minutes=a.min_transfer_minutes,
            max_transfer_minutes=a.max_transfer_minutes,max_transfers=a.max_transfers,limit=a.limit)
    raw,inputs=read_schedule(a.archives,q)
    result=search(raw,q)
    result.update(source="Rijden de Treinen, CC BY 4.0, complete monthly archives; schedule columns only",
                  source_kind="historical_archive",inputs=inputs)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open("x",encoding="utf-8") as f:
        f.write(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps({k:v for k,v in result.items() if k!="journeys"},indent=2,allow_nan=False))


if __name__=="__main__":
    main()
