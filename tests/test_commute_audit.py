"""Fabricated archive rows; no external data or personal journeys."""
from calendar import monthrange
import json

import pandas as pd
import pytest

from railnet.commute_audit import COLUMNS, load_month, metrics, observations, report


def row(day, service, stop, station, **fields):
    r=dict.fromkeys(COLUMNS.values(), "")
    r.update(date=day, service=service, stop=stop, station=station,
             train="123", type="Intercity", operator="NS", **fields)
    return r


def archive(tmp_path, rows, *, complete=True):
    month="2026-03"
    fillers=[row(f"{month}-{d:02d}", f"f{d}", f"f{d}", "UT")
             for d in range(1, monthrange(2026, 3)[1]+1)]
    if not complete:
        fillers.pop()
    path=tmp_path/f"services-{month}.csv.gz"
    pd.DataFrame(fillers+rows).rename(columns={v:k for k,v in COLUMNS.items()}).to_csv(path,index=False)
    return path


def test_nonfinite_delays_and_numeric_flags_do_not_corrupt_known_denominator(tmp_path):
    day="2026-03-02"
    records=[row(day,str(i),str(i),"HFD",dep=f"{day}T08:00:00+0100",dc=flag,dd=delay)
             for i,(flag,delay) in enumerate([("false","inf"),("0","-inf"),
             ("0.0","5"),("1",""),("unknown","3"),("false","-2")])]
    data,audit=load_month(archive(tmp_path,records))
    obs,_=observations(data)
    result=metrics(obs["Hoofddorp departures"])
    assert audit["selected_stop_rows"]==6
    assert (result["scheduled"],result["known"],result["unknown"])==(6,3,3)
    assert (result["cancelled"],result["delay5"])==(1,1)
    assert result["average_completed_delay"]==1.5
    # In particular, Infinity/NaN must not escape into the JSON artifact.
    json.dumps(report(obs["Hoofddorp departures"]),allow_nan=False)


def test_same_service_direction_and_endpoint_cancellation(tmp_path):
    day="2026-03-02"
    rows=[
        row(day,"a","a1","HFD",dep=day+"T08:00:00+01:00",dc="false",dd="0"),
        row(day,"a","a2","LEDN",arr=day+"T08:20:00+01:00",ac="true"),
        row(day,"b","b1","LEDN",dep=day+"T09:00:00+01:00",dc="false",dd="0"),
        row(day,"b","b2","HFD",arr=day+"T09:20:00+01:00",ac="false",ad="15"),
        row(day,"c","c1","HFD",dep=day+"T10:00:00+01:00",dc="false",dd="0"),
        row(day,"d","d1","LEDN",arr=day+"T10:20:00+01:00",ac="false",ad="0"),
    ]
    data,_=load_month(archive(tmp_path,rows))
    obs,_=observations(data)
    a=metrics(obs["Hoofddorp to Leiden"])
    b=metrics(obs["Leiden to Hoofddorp"])
    assert (a["scheduled"],a["cancelled"],a["delay5"])==(1,1,0)
    assert (b["scheduled"],b["cancelled"],b["delay15"])==(1,0,1)


def test_incomplete_calendar_and_duplicate_or_blank_ids(tmp_path):
    with pytest.raises(ValueError,match="incomplete calendar"):
        load_month(archive(tmp_path,[],complete=False))
    day="2026-03-02"
    rows=[row(day,"a","duplicate","HFD"),row(day,"b"," duplicate ","LEDN"),
          row(day," ","valid","HFD"),row(day,"c"," ","LEDN")]
    d,audit=load_month(archive(tmp_path,rows))
    assert d.empty
    assert audit["quarantined_identity_rows"]==4


def test_missing_outcome_bounds_and_month_breakdown(tmp_path):
    from railnet.commute_audit import disruption_bounds
    assert disruption_bounds(2,8,10)==[20.0,40.0]
    assert disruption_bounds(0,0,10)==[0.0,100.0]
    assert disruption_bounds(0,0,0) is None
    with pytest.raises(ValueError):
        disruption_bounds(9,8,10)
    day="2026-03-02"
    records=[row(day,"a","a","HFD",dep=day+"T08:00:00+01:00",dc="false",dd="5"),
             row(day,"b","b","HFD",dep=day+"T08:10:00+01:00",dc="false",dd="")]
    data,_=load_month(archive(tmp_path,records))
    obs,_=observations(data)
    result=report(obs["Hoofddorp departures"])
    assert result["total"]["disruption5_pct"]==100
    assert result["total"]["disruption5_missing_outcome_bounds_pct"]==[50.0,100.0]
    assert result["total"]["known_outcome_pct"]==50
    assert result["by_archive_month"][0]["archive_month"]=="2026-03"
    assert result["by_archive_month_and_weekday"][0]["day"]=="Monday"


def test_report_preserves_complete_month_with_no_observations(tmp_path):
    day="2026-03-02"
    records=[row(day,"a","a","HFD",dep=day+"T08:00:00+01:00",dc="false",dd="5")]
    data,_=load_month(archive(tmp_path,records))
    obs,_=observations(data)
    result=report(obs["Hoofddorp departures"],["2026-03","2026-04","2026-05"])
    screen=result["recurring_disruption_screen"]
    assert screen["development_months"]==["2026-03","2026-04"]
    assert screen["replication_month"]=="2026-05"
    assert screen["candidate_count"]==0
    assert screen["status"]=="screen_complete"
