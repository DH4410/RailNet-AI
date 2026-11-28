"""Build next-station forecast examples from public scheduled stop records.

Only completed upstream departures are used as information at issue time. Target
arrival outcomes are used for retrospective scoring, never as input features.
"""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd
from .forecast import RAW

COLUMNS = dict(RAW, **{
    "Stop:Arrival time": "arrival",
    "Stop:Arrival delay": "arrival_delay",
    "Stop:Arrival cancelled": "arrival_cancelled",
})
IDENTITY = ["service_date", "service_id", "stop_id", "station"]
OFFSET = r"(?:Z|[+-]\d{2}:?\d{2})$"
FLAGS = {"true": 1, "1": 1, "1.0": 1, "false": 0, "0": 0, "0.0": 0}


def read_archive(paths, sample_mod=12):
    """Sample complete services; retain malformed stops for service-level auditing."""
    if sample_mod < 1 or not paths or len({Path(p).resolve() for p in paths}) != len(paths):
        raise ValueError("Supply distinct archives and a positive sample modulus")
    frames = []
    audit = {"raw_rows": 0, "missing_service_identity": 0, "sampled_out": 0}
    for path in paths:
        for chunk in pd.read_csv(path, usecols=list(COLUMNS), dtype=str,
                                 keep_default_na=False, chunksize=100000):
            chunk = chunk.rename(columns=COLUMNS)
            audit["raw_rows"] += len(chunk)
            for col in IDENTITY:
                chunk[col] = chunk[col].str.strip()
            valid = (chunk.service_id.ne("") & chunk.service_date.ne("") &
                     pd.to_datetime(chunk.service_date, format="%Y-%m-%d", errors="coerce").notna())
            audit["missing_service_identity"] += int((~valid).sum())
            chunk = chunk.loc[valid].copy()
            key = chunk.service_id + "|" + chunk.service_date
            selected = pd.util.hash_pandas_object(key, index=False) % sample_mod == 0
            audit["sampled_out"] += int((~selected).sum())
            frames.append(chunk.loc[selected])
    if not frames:
        raise ValueError("No archive records")
    frame = pd.concat(frames, ignore_index=True)
    if frame.empty:
        raise ValueError("No sampled archive records")
    audit["sampled_rows"] = len(frame)
    frame.attrs["archive_audit"] = audit
    return frame


def timestamp(series):
    text = series.fillna("").astype(str).str.strip()
    aware = text.str.contains(OFFSET, regex=True)
    return pd.to_datetime(text.where(aware), format="ISO8601", utc=True, errors="coerce")


def flag(series):
    return series.fillna("").astype(str).str.strip().str.lower().map(FLAGS)


def ordered_stops(raw):
    """Validate identities and timetable order independently of actual outcomes."""
    required = set(COLUMNS.values())
    if not required.issubset(raw.columns):
        raise ValueError(f"Missing columns: {sorted(required-set(raw.columns))}")
    d = raw.copy()
    for col in IDENTITY:
        d[col] = d[col].fillna("").astype(str).str.strip()
    d["station"] = d.station.str.upper()
    d["day"] = pd.to_datetime(d.service_date, format="%Y-%m-%d", errors="coerce")
    identified = d.day.notna() & d.service_id.ne("")
    audit = {"input_rows": len(d), "unidentified_rows": int((~identified).sum())}
    d = d.loc[identified].copy()
    d["scheduled_arrival"] = timestamp(d.arrival)
    d["scheduled_departure"] = timestamp(d.departure)
    d["order"] = d.scheduled_arrival.fillna(d.scheduled_departure)
    d["arr_delay"] = pd.to_numeric(d.arrival_delay, errors="coerce")
    d["dep_delay"] = pd.to_numeric(d.departure_delay, errors="coerce")
    d["arr_flag"] = flag(d.arrival_cancelled)
    d["dep_flag"] = flag(d.departure_cancelled)
    keys = ["day", "service_id"]
    # An unparseable nonempty timestamp is not the same as an unscheduled event.
    invalid_time = ((d.arrival.fillna("").astype(str).str.strip().ne("") & d.scheduled_arrival.isna()) |
                    (d.departure.fillna("").astype(str).str.strip().ne("") & d.scheduled_departure.isna()))
    invalid_dwell = (d.scheduled_arrival.notna() & d.scheduled_departure.notna() &
                     d.scheduled_departure.lt(d.scheduled_arrival))
    d["bad"] = (d.stop_id.eq("") | d.station.eq("") | d.order.isna() | invalid_time | invalid_dwell |
                d.duplicated(keys+["order"], keep=False) |
                (d.stop_id.ne("") & d.stop_id.duplicated(keep=False)))
    bad_service = d.groupby(keys, sort=False).bad.transform("any")
    audit["malformed_service_rows"] = int(bad_service.sum())
    d = d.loc[~bad_service].sort_values(keys+["order"], kind="stable").copy()
    audit["ordered_service_rows"] = len(d)
    if d.empty:
        raise ValueError("No unambiguous services")
    return d, audit


def build_pairs(raw):
    """Return all issueable next-station examples and separate label validity.

    Order stops by scheduled arrival (or departure at an origin), not opaque IDs.
    Reject a whole service if its stop order is ambiguous or an identifiable
    stop is malformed. A late upstream departure can occur after the next
    station's scheduled arrival; this is allowed. Target actual time is checked
    only to determine retrospective label validity, never to construct features.
    """
    d, audit = ordered_stops(raw)
    keys = ["day", "service_id"]
    # shift(1) selects the immediately preceding scheduled stop, not the last
    # noncancelled stop. No bridging across skipped/cancelled/unknown stops.
    g = d.groupby(keys, sort=False)
    for col in ("station", "stop_id", "scheduled_departure", "dep_delay", "dep_flag"):
        d["up_"+col] = g[col].shift(1)
    d["runtime"] = (d.scheduled_arrival-d.up_scheduled_departure).dt.total_seconds()/60
    d["issue_time"] = d.up_scheduled_departure + pd.to_timedelta(
        d.up_dep_delay.where(np.isfinite(d.up_dep_delay)), unit="min")
    possible = (d.up_station.notna() & d.up_station.ne(d.station) &
                d.runtime.gt(0) & d.runtime.le(180))
    issueable = possible & d.up_dep_flag.eq(0) & np.isfinite(d.up_dep_delay) & d.issue_time.notna()
    audit["scheduled_adjacent_pairs"] = int(possible.sum())
    audit["no_valid_upstream_observation"] = int((possible & ~issueable).sum())
    p = d.loc[issueable].copy()
    p["actual_arrival"] = p.scheduled_arrival + pd.to_timedelta(
        p.arr_delay.where(np.isfinite(p.arr_delay)), unit="min")
    known_arrival = p.arr_flag.eq(0) & np.isfinite(p.arr_delay)
    # Minute-rounded event times cannot establish order at equal timestamps.
    causal = p.actual_arrival.gt(p.issue_time)
    p["label_valid"] = known_arrival & causal
    audit["issueable_pairs"] = len(p)
    audit["target_cancelled"] = int(p.arr_flag.eq(1).sum())
    audit["unknown_target"] = int((~p.arr_flag.eq(1) & ~known_arrival).sum())
    audit["noncausal_or_equal_minute_labels"] = int((known_arrival & ~causal).sum())
    audit["scorable_pairs"] = int(p.label_valid.sum())
    p["target_delay"] = p.arr_delay.where(p.label_valid)
    p["issue_hour"] = p.issue_time.dt.tz_convert("Europe/Amsterdam").dt.hour
    p["weekday"] = p.day.dt.dayofweek
    p["leg"] = p.up_station + ">" + p.station
    for col in ("operator", "service_type"):
        p[col] = p[col].fillna("").astype(str).replace("", "unknown")
    result = p[["day","service_id","stop_id","up_stop_id","up_station","station",
                "operator","service_type","leg","issue_time","scheduled_arrival",
                "runtime","up_dep_delay","issue_hour","weekday","target_delay","label_valid"]].reset_index(drop=True)
    result.attrs["pair_audit"] = audit
    result.attrs["archive_audit"] = raw.attrs.get("archive_audit")
    return result


def demo_stops(days=75, services_per_day=60, stations=("A", "B", "C", "D")):
    """Deterministic simulated multi-stop services; not a Dutch timetable."""
    rng = np.random.default_rng(42)
    rows = []
    for day in pd.date_range("2025-01-01", periods=days):
        for i in range(services_per_day):
            sid = f"{day.date()}-{i}"
            start = (day+pd.Timedelta(hours=6+i%15,minutes=i%5)).tz_localize("Europe/Amsterdam")
            delay = int(rng.poisson(3))
            for j, station in enumerate(stations):
                scheduled = start+pd.Timedelta(minutes=j*12)
                arr_delay = delay
                delay = int(max(-1, delay+rng.integers(-2,3)))
                rows.append(dict(service_date=str(day.date()), service_id=sid, stop_id=f"{sid}-{j}",
                                 station=station, operator="demo", service_type="sprinter",
                                 arrival=scheduled.isoformat() if j else "",
                                 arrival_delay=str(arr_delay) if j else "", arrival_cancelled="false" if j else "",
                                 departure=(scheduled+pd.Timedelta(minutes=2)).isoformat() if j<len(stations)-1 else "",
                                 departure_delay=str(delay) if j<len(stations)-1 else "", departure_cancelled="false" if j<len(stations)-1 else ""))
    return pd.DataFrame(rows)
