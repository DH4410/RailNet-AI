"""Causal station-network features for future delay-propagation experiments.

The graph is a schedule-derived adjacency proxy, not the physical track graph.
All departure events are reconstructed from the finalized public train archive.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .segments import ordered_stops


def fit_topology(raw, through_date, max_neighbors=4):
    """Fit an undirected, weighted scheduled-stop graph on training dates only."""
    if not isinstance(max_neighbors, int) or isinstance(max_neighbors, bool) or max_neighbors<1:
        raise ValueError("max_neighbors must be a positive integer")
    cutoff=pd.Timestamp(through_date).normalize()
    day=pd.to_datetime(raw.service_date,format="%Y-%m-%d",errors="coerce")
    d,_=ordered_stops(raw.loc[day.le(cutoff)].copy())
    g=d.groupby(["day","service_id"],sort=False)
    neighbor=g.station.shift(-1)
    arrival=g.scheduled_arrival.shift(-1)
    runtime=(arrival-d.scheduled_departure).dt.total_seconds()/60
    valid=neighbor.notna() & neighbor.ne(d.station) & runtime.gt(0) & runtime.le(180)
    edges=pd.DataFrame({"a":d.station[valid],"b":neighbor[valid]})
    reverse=edges.rename(columns={"a":"b","b":"a"})[["a","b"]]
    counts=(pd.concat([edges,reverse],ignore_index=True)
              .groupby(["a","b"]).size().rename("count").reset_index())
    result={}
    for station,part in counts.groupby("a",sort=True):
        top=part.sort_values(["count","b"],ascending=[False,True]).head(max_neighbors)
        result[str(station)]=tuple(top.b.astype(str))
    return result


def observed_departures(raw):
    """Known completed departures with explicit reconstructed UTC event time."""
    d,audit=ordered_stops(raw)
    known=d.dep_flag.eq(0) & np.isfinite(d.dep_delay) & d.scheduled_departure.notna()
    d=d.loc[known].copy()
    d["event_time"]=d.scheduled_departure + pd.to_timedelta(d.dep_delay,unit="min")
    result=d[["day","service_id","station","event_time","dep_delay"]].rename(columns={"dep_delay":"delay_minutes"})
    result=result.dropna(subset=["event_time"]).reset_index(drop=True)
    result.attrs["event_audit"]={**audit,"known_departures":len(result)}
    return result


def utc_ns(values):
    times=pd.DatetimeIndex(values)
    if times.tz is None or times.hasnans:
        raise ValueError("Event and query timestamps must be nonmissing and timezone-aware")
    return times.tz_convert("UTC").as_unit("ns").asi8


def service_keys(frame):
    if not {"day","service_id"}.issubset(frame.columns):
        raise ValueError("Focal-service exclusion requires day and service_id")
    days=pd.to_datetime(frame.day,errors="coerce")
    ids=frame.service_id.fillna("").astype(str).str.strip()
    if days.isna().any() or ids.eq("").any():
        raise ValueError("Invalid service identity")
    return (days.dt.strftime("%Y-%m-%d")+"|"+ids).to_numpy()


class StationWindowIndex:
    """Station event prefix sums: O(log n) per timestamp, no future event access.

    Delay means use clipped context values (-30..180 min), not trimmed targets.
    The late fraction is based on the original delay >=5 min. Window observations
    can exclude every observation belonging to the focal service, so even an
    anomalously early reconstructed downstream event cannot enter its features.
    """
    def __init__(self, events, exclude_focal=False):
        required={"station","event_time","delay_minutes"}
        if not required.issubset(events.columns):
            raise ValueError("Missing departure event fields")
        if events.station.isna().any() or events.station.astype(str).str.strip().eq("").any():
            raise ValueError("Missing station identity")
        delays=pd.to_numeric(events.delay_minutes,errors="coerce").to_numpy(dtype=float)
        if not np.isfinite(delays).all():
            raise ValueError("Nonfinite departure delay")
        times=utc_ns(events.event_time)
        self.index={}
        self.focal_index={}
        services=service_keys(events) if exclude_focal else None
        for station,idx in events.reset_index(drop=True).groupby("station",sort=False).indices.items():
            idx=np.asarray(idx)
            order=idx[np.argsort(times[idx],kind="stable")]
            values=delays[order]
            self.index[str(station)]=(times[order],
                np.r_[0.,np.cumsum(np.clip(values,-30,180),dtype=float)],
                np.r_[0,np.cumsum(values>=5,dtype=np.int64)])
            if services is not None:
                self.focal_index[str(station)]=pd.DataFrame({
                    "service":services[order],"time":times[order],
                    "delay":np.clip(values,-30,180),"late":(values>=5).astype(float)})

    def totals(self, station, cutoff, window_ns, focal_keys=None):
        """Count, sum, late count in [cutoff-window, cutoff), UTC nanoseconds."""
        cutoff=np.asarray(cutoff,dtype=np.int64)
        if window_ns<=0:
            raise ValueError("Window must be positive")
        if station not in self.index:
            return np.zeros((len(cutoff),3),dtype=float)
        times,sums,late=self.index[station]
        a=np.searchsorted(times,cutoff-window_ns,side="left")
        b=np.searchsorted(times,cutoff,side="left")
        totals=np.column_stack([b-a,sums[b]-sums[a],late[b]-late[a]])
        if focal_keys is not None:
            if station not in self.focal_index or len(focal_keys)!=len(cutoff):
                raise ValueError("Missing focal-service index or query keys")
            q=pd.DataFrame({"row":np.arange(len(cutoff)),"service":focal_keys,"cutoff":cutoff})
            joined=q.merge(self.focal_index[station],on="service",how="inner")
            joined=joined.loc[joined.time.ge(joined.cutoff-window_ns)&joined.time.lt(joined.cutoff)]
            if len(joined):
                rows=joined.row.to_numpy(dtype=np.int64)
                totals-=np.column_stack([np.bincount(rows,minlength=len(cutoff)),
                    np.bincount(rows,weights=joined.delay,minlength=len(cutoff)),
                    np.bincount(rows,weights=joined.late,minlength=len(cutoff))])
        return totals


def context_features(pairs, events, topology, windows=(15,60), latency_minutes=2, *, exclude_focal=True):
    """Add station/neighbor context at issue time, without future target outcomes.

    A cutoff strictly before issue time provides a conservative latency proxy.
    Empty support is count=0 and NaN statistics, not an assertion of no delay.
    Topology must have been fitted on training schedules only.
    """
    if not np.isfinite(latency_minutes) or latency_minutes<=0:
        raise ValueError("Require positive finite event latency buffer")
    if (not windows or len(set(windows))!=len(windows)
            or any(not isinstance(w,int) or isinstance(w,bool) or w<1 for w in windows)):
        raise ValueError("Require unique positive integer windows")
    if not {"up_station","station","issue_time"}.issubset(pairs.columns):
        raise ValueError("Missing issue context")
    for col in ("up_station","station"):
        if pairs[col].isna().any() or pairs[col].astype(str).str.strip().eq("").any():
            raise ValueError("Missing query station")
    lookup=StationWindowIndex(events,exclude_focal=exclude_focal)
    focal=service_keys(pairs) if exclude_focal else None
    cutoff=utc_ns(pairs.issue_time)-pd.Timedelta(minutes=latency_minutes).value
    output={}
    for w in windows:
        width=pd.Timedelta(minutes=w).value
        for role,col in (("origin","up_station"),("target","station")):
            own=np.zeros((len(pairs),3),dtype=float)
            near=np.zeros_like(own)
            groups=pairs[col].astype(str).reset_index(drop=True).groupby(
                pairs[col].astype(str).reset_index(drop=True),sort=False).indices
            for station,idx in groups.items():
                idx=np.asarray(idx)
                keys=focal[idx] if focal is not None else None
                own[idx]=lookup.totals(station,cutoff[idx],width,keys)
                for neighbor in sorted(set(topology.get(station,()))-{station}):
                    near[idx]+=lookup.totals(neighbor,cutoff[idx],width,keys)
            for label,totals in ((role,own),(role+"_neighbors",near)):
                count=totals[:,0]
                prefix=f"{label}_{w}m"
                output[prefix+"_count"]=count
                output[prefix+"_mean_delay"]=np.divide(totals[:,1],count,
                    out=np.full(len(pairs),np.nan),where=count>0)
                output[prefix+"_late_fraction"]=np.divide(totals[:,2],count,
                    out=np.full(len(pairs),np.nan),where=count>0)
    return pd.DataFrame(output,index=pairs.index)
