import numpy as np
import pandas as pd
import pytest
from railnet.network import fit_topology, observed_departures, context_features
from railnet.segments import demo_stops


def events():
    return pd.DataFrame({
        "day":pd.to_datetime(["2025-01-02"]*6),
        "service_id":["a","b","c","d","e","f"],
        "station":["A","A","A","A","B","C"],
        "event_time":pd.to_datetime(["2025-01-02T09:43:00Z","2025-01-02T09:50:00Z",
            "2025-01-02T09:58:00Z","2025-01-02T10:00:00Z",
            "2025-01-02T09:54:00Z","2025-01-02T09:48:00Z"],utc=True),
        "delay_minutes":[3,8,99,100,4,10]})


def queries():
    return pd.DataFrame({"day":pd.to_datetime(["2025-01-02"]*2),"service_id":["query1","query2"],
        "up_station":["A","D"],"station":["B","D"],
        "issue_time":pd.to_datetime(["2025-01-02T10:00:00Z"]*2,utc=True)},index=[7,12])


def test_window_boundaries_neighbor_counts_and_missing_support():
    p=queries()
    g={"A":("B",),"B":("A","C")}
    f=context_features(p,events(),g,windows=(15,),latency_minutes=2)
    assert f.index.equals(p.index)
    assert f.loc[7,"origin_15m_count"]==2
    assert f.loc[7,"origin_15m_mean_delay"]==5.5
    assert f.loc[7,"origin_15m_late_fraction"]==.5
    assert f.loc[7,"origin_neighbors_15m_count"]==1
    assert f.loc[7,"target_neighbors_15m_count"]==3
    assert f.loc[7,"target_neighbors_15m_mean_delay"]==7
    assert f.loc[12,"origin_15m_count"]==0
    assert np.isnan(f.loc[12,"origin_15m_mean_delay"])


def test_late_and_future_records_do_not_change_context():
    e=events()
    p=queries()
    g={"A":("B",),"B":("A","C")}
    a=context_features(p,e,g,windows=(15,),latency_minutes=2)
    e.loc[e.event_time>=pd.Timestamp("2025-01-02T09:58:00Z"),"delay_minutes"]=-1000
    b=context_features(p,e,g,windows=(15,),latency_minutes=2)
    pd.testing.assert_frame_equal(a,b)


def test_topology_uses_only_training_schedule():
    raw=demo_stops(days=2,services_per_day=1)
    raw.loc[(raw.service_date=="2025-01-02")&(raw.station=="D"),"station"]="Z"
    g=fit_topology(raw,"2025-01-01")
    assert g["B"]==("A","C")
    assert g["C"]==("B","D")
    assert "Z" not in g
    assert fit_topology(raw,"2025-01-01",max_neighbors=1)["B"]==("A",)


def test_events_exclude_cancelled_or_unknown_departures():
    raw=demo_stops(days=1,services_per_day=1)
    raw.loc[raw.station=="B","departure_cancelled"]="true"
    raw.loc[raw.station=="C","departure_cancelled"]=""
    e=observed_departures(raw)
    assert e.station.tolist()==["A"]
    assert e.attrs["event_audit"]["known_departures"]==1


def test_require_aware_times_and_positive_latency():
    q=queries()
    q["issue_time"]=q.issue_time.dt.tz_localize(None)
    with pytest.raises(ValueError,match="timezone-aware"):
        context_features(q,events(),{})
    with pytest.raises(ValueError,match="latency"):
        context_features(queries(),events(),{},latency_minutes=0)


def test_focal_service_excluded_even_if_event_timestamp_is_early():
    e=events()
    q=queries()
    e.loc[e.station=="C","service_id"]="query1"
    e.loc[e.index[0],"service_id"]="query1"
    f=context_features(q,e,{"A":("B",),"B":("A","C")},windows=(15,))
    assert f.loc[7,"origin_15m_count"]==1
    assert f.loc[7,"origin_15m_mean_delay"]==8
    assert f.loc[7,"target_neighbors_15m_count"]==1
    assert f.loc[7,"target_neighbors_15m_mean_delay"]==8
    # A distinct service on another day is not conflated with the focal one.
    e.loc[e.index[0],"day"]=pd.Timestamp("2025-01-01")
    f=context_features(q,e,{"A":("B",),"B":("A","C")},windows=(15,))
    assert f.loc[7,"origin_15m_count"]==2
