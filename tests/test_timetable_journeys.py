"""Fabricated timetable fixtures; planner cannot see outcome fields."""
from calendar import monthrange
from copy import deepcopy
import pandas as pd
import pytest

from railnet.timetable_journeys import COLUMNS,query,search,read_schedule,required_days


def service(sid,stops,day="2026-03-02",kind="Intercity",operator="NS"):
    rows=[]
    for i,(station,arrival,departure) in enumerate(stops):
        def stamp(t):
            return f"{day}T{t}:00+01:00" if t else ""
        rows.append(dict(service_date=day,service_id=sid,train_number="123",
                         stop_id=f"{sid}-{i}",operator=operator,service_type=kind,
                         station=station,arrival=stamp(arrival),departure=stamp(departure)))
    return rows


def fixture():
    return pd.DataFrame(
        service("direct",[("LEDN",None,"08:05"),("HFD","08:50",None)])+
        service("first",[("LEDN",None,"08:00"),("SHL","08:15",None)])+
        service("second",[("SHL",None,"08:20"),("HFD","08:30",None)])+
        service("too-close",[("SHL",None,"08:19"),("HFD","08:29",None)])+
        service("bus",[("LEDN",None,"08:01"),("HFD","08:10",None)],kind="Bus"))


def q(**kw):
    return query("LEDN","HFD","2026-03-02T08:00:00+01:00",**kw)


def test_one_transfer_and_direct_order_and_exact_minimum():
    result=search(fixture(),q())
    assert result["candidate_count"]==2
    first,direct=result["journeys"]
    assert [leg["service_id"] for leg in first["legs"]]==["first","second"]
    assert first["scheduled_transfer_minutes"]==5
    assert direct["transfers"]==0 and direct["scheduled_travel_minutes"]==45
    assert result["audit"]["out_of_scope_rows"]==2
    assert search(fixture(),q(max_transfers=0))["candidate_count"]==1
    assert search(fixture(),q(min_transfer_minutes=6))["candidate_count"]==1


def test_outcome_columns_never_change_membership_or_order():
    raw=fixture()
    baseline=search(raw,q())
    raw["departure_cancelled"]="true"
    raw["arrival_delay"]=999
    raw["arrival_cancelled"]="unknown"
    assert search(raw,q())==baseline


def test_bad_service_not_bridged_and_limits_are_audited():
    raw=fixture()
    raw.loc[raw.service_id.eq("first")&raw.station.eq("SHL"),"arrival"]="not a time"
    result=search(raw,q())
    assert result["audit"]["malformed_service_rows"]==2
    assert result["candidate_count"]==1
    result=search(fixture(),q(limit=1))
    assert result["candidate_count"]==2 and result["returned_count"]==1
    with pytest.raises(ValueError):
        q(max_transfers=2)
    with pytest.raises(ValueError):
        query("LEDN","LEDN","2026-03-02T08:00:00+01:00")
    with pytest.raises(ValueError):
        query("LEDN","HFD","2026-03-02T08:00:00")


def test_after_midnight_service_date_and_time_boundary():
    raw=pd.DataFrame(service("overnight",[("LEDN",None,"00:05"),("HFD","00:20",None)],
                             day="2026-03-01"))
    for col in ("arrival","departure"):
        raw[col]=raw[col].str.replace("2026-03-01T","2026-03-02T")
    query_=query("LEDN","HFD","2026-03-02T00:00:00+01:00")
    assert required_days(query_)=={"2026-03-01","2026-03-02"}
    assert search(raw,query_)["journeys"][0]["legs"][0]["service_date"]=="2026-03-01"
    cross=query("LEDN","HFD","2026-03-01T00:00:00+01:00")
    assert required_days(cross)=={"2026-02-28","2026-03-01"}


def test_complete_archives_and_explicit_outcome_exclusion(tmp_path):
    path=tmp_path/"services-2026-03.csv.gz"
    fillers=[service(f"f{i}",[("UT",None,"08:00"),("ASD","08:30",None)],
                     day=f"2026-03-{i:02d}",operator="Other")
             for i in range(1,monthrange(2026,3)[1]+1)]
    raw=pd.concat([fixture(),pd.DataFrame([x for pair in fillers for x in pair])],ignore_index=True)
    raw["departure_delay"]="garbage"
    raw.rename(columns={v:k for k,v in COLUMNS.items()}).to_csv(path,index=False)
    loaded,provenance=read_schedule([path],q(),now="2026-04-02T00:00:00Z")
    assert set(loaded.columns)==set(COLUMNS.values())
    assert set(loaded.service_date)=={"2026-03-01","2026-03-02"}
    assert search(loaded,q())["candidate_count"]==2
    assert len(provenance[0]["sha256"])==64
    with pytest.raises(ValueError,match="completed"):
        read_schedule([path],q(),now="2026-03-30T00:00:00Z")
    raw=raw.loc[raw.service_date.ne("2026-03-31")]
    raw.rename(columns={v:k for k,v in COLUMNS.items()}).to_csv(path,index=False)
    with pytest.raises(ValueError,match="calendar"):
        read_schedule([path],q(),now="2026-04-02T00:00:00Z")
