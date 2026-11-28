"""Causal multi-station forecast examples from scheduled train services."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .segments import ordered_stops

HORIZONS = (1, 2, 3, 5)
CATEGORICAL = ["operator", "service_type", "up_station", "station", "leg"]
NUMERIC = ["horizon", "runtime", "up_dep_delay", "hour_sin", "hour_cos",
           "weekday_sin", "weekday_cos"]


def build_horizons(raw, horizons=HORIZONS):
    """Use one observed origin departure, then only scheduled future stops.

    Missing or cancelled intermediate observations never change forecast
    membership or features. Actual target outcomes only determine scoring.
    Horizon counts scheduled stop edges, not minutes or observed movements.
    """
    horizons = tuple(horizons)
    if not horizons or len(set(horizons)) != len(horizons) or any(
        not isinstance(h, int) or isinstance(h, bool) or not 1 <= h <= 10 for h in horizons
    ):
        raise ValueError("Require unique integer horizons from 1 to 10")
    d, audit = ordered_stops(raw)
    keys = ["day", "service_id"]
    g = d.groupby(keys, sort=False)
    next_arrival = g.scheduled_arrival.shift(-1)
    next_station = g.station.shift(-1)
    edge_runtime = (next_arrival - d.scheduled_departure).dt.total_seconds() / 60
    d["edge_ok"] = (next_station.notna() & next_station.ne(d.station)
                    & edge_runtime.gt(0) & edge_runtime.le(180))
    d["issue_time"] = d.scheduled_departure + pd.to_timedelta(
        d.dep_delay.where(np.isfinite(d.dep_delay)), unit="min")
    origin_ok = d.dep_flag.eq(0) & np.isfinite(d.dep_delay) & d.issue_time.notna()
    g = d.groupby(keys, sort=False)
    parts = []
    audit["horizons"] = {}
    for h in horizons:
        path_ok = d.edge_ok.copy()
        for k in range(1, h):
            path_ok &= g.edge_ok.shift(-k, fill_value=False)
        arr = g.scheduled_arrival.shift(-h)
        station = g.station.shift(-h)
        stop_id = g.stop_id.shift(-h)
        runtime = (arr - d.scheduled_departure).dt.total_seconds() / 60
        possible = path_ok & runtime.gt(0) & runtime.le(360)
        issueable = possible & origin_ok
        idx = d.index[issueable]
        p = d.loc[idx, ["day", "service_id", "operator", "service_type",
                         "issue_time", "station", "stop_id", "dep_delay"]].rename(
            columns={"station":"up_station", "stop_id":"up_stop_id",
                     "dep_delay":"up_dep_delay"}).copy()
        p["station"] = station.loc[idx]
        p["stop_id"] = stop_id.loc[idx]
        p["scheduled_arrival"] = arr.loc[idx]
        p["horizon"] = h
        p["runtime"] = runtime.loc[idx]
        target_delay = g.arr_delay.shift(-h).loc[idx]
        target_flag = g.arr_flag.shift(-h).loc[idx]
        actual_arrival = p.scheduled_arrival + pd.to_timedelta(
            target_delay.where(np.isfinite(target_delay)), unit="min")
        known = target_flag.eq(0) & np.isfinite(target_delay)
        causal = actual_arrival.gt(p.issue_time)
        p["label_valid"] = known & causal
        p["target_delay"] = target_delay.where(p.label_valid)
        p["issue_hour"] = p.issue_time.dt.tz_convert("Europe/Amsterdam").dt.hour
        p["weekday"] = p.day.dt.dayofweek
        p["leg"] = p.up_station + ">" + p.station
        for col in CATEGORICAL:
            p[col] = p[col].fillna("").astype(str).replace("", "unknown")
        audit["horizons"][str(h)] = {
            "scheduled_paths": int(possible.sum()),
            "no_valid_origin_observation": int((possible & ~issueable).sum()),
            "issueable": len(p),
            "cancelled_targets": int(target_flag.eq(1).sum()),
            "unknown_targets": int((~target_flag.eq(1) & ~known).sum()),
            "noncausal_targets": int((known & ~causal).sum()),
            "scorable": int(p.label_valid.sum())}
        parts.append(p)
    result = pd.concat(parts, ignore_index=True)
    if result.empty:
        raise ValueError("No issueable multi-station forecasts")
    result.attrs["horizon_audit"] = audit
    result.attrs["archive_audit"] = raw.attrs.get("archive_audit")
    return result


def feature_frame(pairs):
    """Explicit feature whitelist: no target outcomes, IDs or future observations."""
    x = pairs[["horizon", "runtime", "up_dep_delay"] + CATEGORICAL].copy()
    hour = pairs.issue_hour.to_numpy(dtype=float)
    weekday = pairs.weekday.to_numpy(dtype=float)
    x["hour_sin"] = np.sin(2*np.pi*hour/24)
    x["hour_cos"] = np.cos(2*np.pi*hour/24)
    x["weekday_sin"] = np.sin(2*np.pi*weekday/7)
    x["weekday_cos"] = np.cos(2*np.pi*weekday/7)
    # Explicit dtypes prevent unrelated future rows from changing model inputs.
    x[NUMERIC] = x[NUMERIC].astype(float)
    return x[NUMERIC + CATEGORICAL]
