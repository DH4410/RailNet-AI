"""Causal features from a focal train's previously observed stops.

This is retrospective feature extraction, not a live feed. Actual timestamps
are reconstructed from the public archive; the latency buffer is assumed.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .segments import ordered_stops

KEYS = ["day", "service_id", "up_stop_id"]


def origin_history(raw, *, lags=3, latency_minutes=2):
    """Build one row per valid observed origin, preserving missing observations.

    Prior departures come only from preceding scheduled stops of the same
    service/date. They must be strictly earlier than the issue time minus
    the latency buffer. Cancelled or unknown departures do not become zero.
    The current departure is the defining observation at issue time.
    """
    if not isinstance(lags, int) or isinstance(lags,bool) or not 1<=lags<=10:
        raise ValueError("lags must be an integer from 1 to 10")
    if not np.isfinite(latency_minutes) or latency_minutes<=0:
        raise ValueError("Require positive finite latency buffer")
    d,audit=ordered_stops(raw)
    valid=d.dep_flag.eq(0)&np.isfinite(d.dep_delay)&d.scheduled_departure.notna()
    d["event_time"]=d.scheduled_departure+pd.to_timedelta(
        d.dep_delay.where(np.isfinite(d.dep_delay)),unit="min")
    d["known_departure"]=valid&d.event_time.notna()
    cutoff=d.event_time-pd.Timedelta(minutes=latency_minutes)
    g=d.groupby(["day","service_id"],sort=False)
    features={}
    delay_cols=[]
    for k in range(1,lags+1):
        earlier=g.event_time.shift(k)
        lag_delay=g.dep_delay.shift(k)
        known=g.known_departure.shift(k,fill_value=False)&earlier.lt(cutoff)
        elapsed=(d.event_time-earlier).dt.total_seconds()/60
        delay=lag_delay.where(known).astype(float)
        delay_cols.append(delay)
        features[f"prior_{k}_delay_minutes"]=delay
        features[f"prior_{k}_elapsed_minutes"]=elapsed.where(known).astype(float)
        features[f"prior_{k}_delay_change_minutes"]=(d.dep_delay-lag_delay).where(known).astype(float)
    hist=pd.concat(delay_cols,axis=1)
    features["prior_known_count"]=hist.notna().sum(axis=1).astype(float)
    features["prior_mean_delay_minutes"]=hist.mean(axis=1)
    actual_arrival=d.scheduled_arrival+pd.to_timedelta(
        d.arr_delay.where(np.isfinite(d.arr_delay)),unit="min")
    known_arrival=(d.arr_flag.eq(0)&np.isfinite(d.arr_delay)&actual_arrival.lt(cutoff))
    features["origin_arrival_delay_minutes"]=d.arr_delay.where(known_arrival).astype(float)
    features["origin_observed_dwell_minutes"]=(
        (d.event_time-actual_arrival).dt.total_seconds()/60).where(known_arrival).astype(float)
    features["origin_dwell_delay_change_minutes"]=(
        d.dep_delay-d.arr_delay).where(known_arrival).astype(float)
    result=pd.concat([d[["day","service_id","stop_id","event_time","dep_delay"]],
                      pd.DataFrame(features,index=d.index)],axis=1)
    result=result.loc[d.known_departure].rename(columns={
        "stop_id":"up_stop_id","event_time":"issue_time","dep_delay":"up_dep_delay"
    }).reset_index(drop=True)
    result.attrs["trajectory_audit"]={**audit,"valid_origin_rows":len(result),
                                       "latency_minutes":latency_minutes,"lags":lags}
    return result


def trajectory_features(pairs, raw, *, lags=3, latency_minutes=2):
    """Join origin-only history to a multi-horizon query table without reordering."""
    if not set(KEYS+["issue_time","up_dep_delay"]).issubset(pairs.columns):
        raise ValueError("Missing origin identity or issue observation")
    h=origin_history(raw,lags=lags,latency_minutes=latency_minutes)
    if h.duplicated(KEYS).any():
        raise ValueError("Ambiguous origin history")
    queries=pairs[KEYS+["issue_time","up_dep_delay"]].copy().reset_index(drop=True)
    queries["row"]=np.arange(len(queries))
    merged=queries.merge(h,on=KEYS,how="left",validate="many_to_one",
                         suffixes=("_query","_history"),sort=False)
    merged=merged.sort_values("row",kind="stable")
    if (merged.issue_time_history.isna().any() or
        not merged.issue_time_query.eq(merged.issue_time_history).all() or
        not merged.up_dep_delay_query.eq(merged.up_dep_delay_history).all()):
        raise ValueError("Origin observation mismatch")
    columns=[c for c in h.columns if c not in KEYS+["issue_time","up_dep_delay"]]
    result=merged[columns].copy()
    result.index=pairs.index
    return result
