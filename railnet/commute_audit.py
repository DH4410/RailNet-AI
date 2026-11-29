"""Descriptive, unsampled station and direct-journey reliability audit.

Source: Rijden de Treinen (CC BY 4.0), complete monthly service archives.
Not a forecast. Cancellations and >=5/15/30-minute delay are separate.
No passenger data, cause inference, model fitting or outcome tuning.
"""
from __future__ import annotations
import argparse
from calendar import monthrange
import hashlib
import json
from pathlib import Path
import re
import numpy as np
import pandas as pd

from .commute_patterns import recurring_patterns
from .commute_grid import calendar_grid

COLUMNS={
    "Service:RDT-ID":"service","Service:Date":"date","Service:Train number":"train",
    "Service:Type":"type","Service:Company":"operator","Stop:RDT-ID":"stop",
    "Stop:Station code":"station","Stop:Arrival time":"arr","Stop:Arrival delay":"ad",
    "Stop:Arrival cancelled":"ac","Stop:Departure time":"dep","Stop:Departure delay":"dd",
    "Stop:Departure cancelled":"dc"}
STATIONS={"HFD","LEDN"}
DAYS=["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]


def load_month(path):
    month=re.fullmatch(r"services-(\d{4}-\d{2})\.csv\.gz",path.name)
    if not month:
        raise ValueError("Expected complete monthly archive filename")
    m=month[1]
    year,mon=map(int,m.split("-"))
    expected={f"{m}-{d:02d}" for d in range(1,monthrange(year,mon)[1]+1)}
    dates=set()
    selected=[]
    for chunk in pd.read_csv(path,usecols=list(COLUMNS),dtype=str,
                             keep_default_na=False,chunksize=200000):
        chunk=chunk.rename(columns=COLUMNS)
        dates.update(chunk.date.unique())
        chunk=chunk.loc[chunk.station.str.strip().str.upper().isin(STATIONS)].copy()
        selected.append(chunk)
    if dates!=expected:
        raise ValueError(f"Unexpected or incomplete calendar in {path.name}")
    d=pd.concat(selected,ignore_index=True)
    for c in ("service","stop"):
        d[c]=d[c].str.strip()
    invalid=d[["date","service","stop"]].eq("").any(axis=1)|d.stop.duplicated(keep=False)
    audit={"selected_stop_rows":len(d),"quarantined_identity_rows":int(invalid.sum())}
    d=d.loc[~invalid].copy()
    d.station=d.station.str.strip().str.upper()
    for c in ("arr","dep"):
        valid=d[c].str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$",regex=True)
        d[c]=pd.to_datetime(d[c].where(valid),format="mixed",utc=True,errors="coerce")
    for c in ("ad","dd"):
        parsed=pd.to_numeric(d[c],errors="coerce")
        d[c]=parsed.where(np.isfinite(parsed))
    for c in ("ac","dc"):
        d[c]=d[c].str.strip().str.lower().replace(
            {"1":"true","1.0":"true","0":"false","0.0":"false"})
    return d,audit


def observations(d):
    h=d.loc[d.station.eq("HFD")]
    out={}
    for name,time,delay,flag in (("Hoofddorp departures","dep","dd","dc"),
                                 ("Hoofddorp arrivals","arr","ad","ac")):
        x=h.loc[h[time].notna(),["date","train","type","operator",time,delay,flag]].copy()
        x=x.rename(columns={time:"scheduled",delay:"delay",flag:"flag"})
        x["cancelled"]=x.flag.eq("true")
        x["known"]=x.cancelled|(x.flag.eq("false")&x.delay.notna())
        out[name]=x
    # Match exactly one scheduled stop at each endpoint within the same
    # archive service/date; do not infer connections or transfer alternatives.
    ambiguous=d.duplicated(["date","service","station"],keep=False)
    clean=d.loc[~ambiguous]
    keys=["date","service"]
    for a,b,name in (("HFD","LEDN","Hoofddorp to Leiden"),("LEDN","HFD","Leiden to Hoofddorp")):
        origin=clean.loc[clean.station.eq(a)&clean.dep.notna(),
                        keys+["train","type","operator","dep","dc"]]
        target=clean.loc[clean.station.eq(b)&clean.arr.notna(),
                        keys+["arr","ad","ac","operator"]]
        x=origin.merge(target,on=keys,how="inner",validate="one_to_one",suffixes=("","_target"))
        runtime=(x.arr-x.dep).dt.total_seconds()/60
        x=x.loc[runtime.gt(0)&runtime.le(180)&x.operator.eq(x.operator_target)].copy()
        x["cancelled"]=x.dc.eq("true")|x.ac.eq("true")
        x["known"]=x.cancelled|(x.dc.eq("false")&x.ac.eq("false")&x.ad.notna())
        out[name]=x.rename(columns={"dep":"scheduled","ad":"delay"})
    return out,{"ambiguous_station_rows":int(ambiguous.sum())}


def disruption_bounds(events,known,scheduled):
    """Identification bounds if every unknown outcome is good or disrupted."""
    if not 0<=events<=known<=scheduled:
        raise ValueError("Invalid disruption denominator")
    if not scheduled:
        return None
    return [round(100*events/scheduled,2),
            round(100*(events+scheduled-known)/scheduled,2)]


def metrics(x):
    k=x.loc[x.known]
    completed=k.loc[~k.cancelled]
    n=len(k)
    c=int(k.cancelled.sum())
    counts={f"delay{t}":int(completed.delay.ge(t).sum()) for t in (5,15,30)}
    return {"scheduled":len(x),"known":n,"unknown":len(x)-n,"cancelled":c,
            **counts,"cancel_pct":round(100*c/n,2) if n else None,
            "disruption5_pct":round(100*(c+counts["delay5"])/n,2) if n else None,
            "disruption15_pct":round(100*(c+counts["delay15"])/n,2) if n else None,
            "disruption5_missing_outcome_bounds_pct":disruption_bounds(c+counts["delay5"],n,len(x)),
            "known_outcome_pct":round(100*n/len(x),2) if len(x) else None,
            "average_completed_delay":round(float(completed.delay.mean()),2) if len(completed) else None}


def aggregate(x,cols,minimum=1):
    rows=[]
    for key,g in x.groupby(cols,sort=True):
        m=metrics(g)
        if m["known"]<minimum:
            continue
        key=key if isinstance(key,tuple) else (key,)
        rows.append(dict(zip(cols,key))|m)
    return rows


def report(x, archive_months=None):
    x=x.copy()
    local=x.scheduled.dt.tz_convert("Europe/Amsterdam")
    x["archive_month"]=x.date.str.slice(0,7)
    x["day"]=local.dt.day_name()
    x["hour"]=local.dt.strftime("%H:00")
    x["time"]=local.dt.strftime("%H:%M")
    x["calendar_date"]=local.dt.strftime("%Y-%m-%d")
    x["period"]=local.dt.hour.map(lambda h:f"{h//2*2:02d}:00-{h//2*2+2:02d}:00")
    months=archive_months if archive_months is not None else sorted(x.archive_month.unique())
    def ranked(rows,key,limit=8):
        return sorted(rows,key=lambda r:(-r[key],-r["known"]))[:limit]
    week=aggregate(x,["day"])
    weekday=x.loc[x.day.isin(DAYS[:5])]
    morning=weekday.loc[local.dt.hour.between(6,9)]
    afternoon=weekday.loc[local.dt.hour.between(14,18)]
    columns=["calendar_date","day","time","train","type","operator","delay"]
    top=x.loc[x.known&~x.cancelled].sort_values("delay",ascending=False).head(8)
    return {"total":metrics(x),"weekdays":week,
            "by_archive_month":aggregate(x,["archive_month"],0),
            "by_archive_month_and_weekday":aggregate(x,["archive_month","day"],0),
            "calendar_grid":calendar_grid(x,months),
            "recurring_disruption_screen":recurring_patterns(x,months),
            "worst_two_hour_periods":ranked(aggregate(weekday,["period"],30),"disruption5_pct"),
            "worst_weekday_hour":ranked(aggregate(x,["day","hour"],20),"disruption5_pct"),
            "morning_slots":ranked(aggregate(morning,["time"],20),"disruption5_pct",6),
            "afternoon_slots":ranked(aggregate(afternoon,["time"],20),"disruption5_pct",6),
            "worst_cancellation_dates":ranked(aggregate(x,["calendar_date","day"],1),"cancelled",6),
            "largest_completed_delays":top[columns].to_dict("records")}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archives",type=Path,nargs="+")
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if len({v.name for v in a.archives})!=len(a.archives):
        raise ValueError("Duplicate monthly archives")
    data={}
    audits=[]
    for path in a.archives:
        d,audit=load_month(path)
        obs,route_audit=observations(d)
        audits.append({"file":path.name,"sha256":hashlib.file_digest(path.open("rb"),"sha256").hexdigest(),
                       **audit,**route_audit})
        for name,x in obs.items():
            data.setdefault(name,[]).append(x)
    months=sorted(p.name[9:16] for p in a.archives)
    result={"schema":"railnet-commute-audit-4","archives":audits,
            "source":"Rijden de Treinen, CC BY 4.0, complete monthly archives, no sampling",
            "method":"Known outcomes only for rates. Disruption5 = cancellation or completed arrival/departure >=5 min late. Journey cancellation = planned origin departure or destination arrival cancelled. Exact endpoint match only; no transfers. Local scheduled time. Counts are planned events, not passengers.",
            "limitations":"Missing planned times, ambiguous identities and trains omitted from the original schedule cannot be counted. Planned works can affect observed cancellation rates. Cause is not in this data. Historical rates are not future probabilities. Missing-outcome bounds are worst-case identification bounds, not confidence intervals. Monthly and weekday breakdowns are descriptive, not independent samples.",
            "results":{name:report(pd.concat(xs,ignore_index=True),months) for name,xs in data.items()}}
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    # Full grids belong in the artifact, not the Actions log.
    summary={**result,"calendar_grid_in_artifact":True,
             "results":{k:{a:b for a,b in v.items() if a!="calendar_grid"}
                        for k,v in result["results"].items()}}
    print(json.dumps(summary,separators=(",",":"),allow_nan=False))


if __name__=="__main__":
    main()
