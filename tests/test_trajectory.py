import numpy as np
import pandas as pd
import pytest
from railnet.segments import demo_stops
from railnet.horizons import build_horizons
from railnet.trajectory import origin_history, trajectory_features


def fixture():
    raw=demo_stops(1,1,stations=tuple("ABCDEFG"))
    raw.loc[raw.departure.ne(""),"departure_delay"]="0"
    raw.loc[raw.arrival.ne(""),"arrival_delay"]="0"
    return raw


def origin(raw,station):
    h=origin_history(raw)
    stop=raw.loc[raw.station.eq(station),"stop_id"].iloc[0]
    return h.loc[h.up_stop_id.eq(stop)].iloc[0]


def test_prior_change_and_dwell_features():
    raw=fixture()
    raw.loc[raw.station.eq("A"),"departure_delay"]="6"
    raw.loc[raw.station.eq("B"),"departure_delay"]="4"
    a=origin(raw,"A")
    assert a.prior_known_count==0
    assert np.isnan(a.prior_1_delay_minutes)
    b=origin(raw,"B")
    assert b.prior_1_delay_minutes==6
    assert b.prior_1_elapsed_minutes==10
    assert b.prior_1_delay_change_minutes==-2
    assert b.origin_arrival_delay_minutes==0
    assert b.origin_observed_dwell_minutes==6
    assert b.origin_dwell_delay_change_minutes==4


def test_strict_latency_excludes_equal_time_and_anomalous_future_events():
    raw=fixture()
    # B departs 12 minutes after A's scheduled departure. A's reconstructed
    # actual departure is exactly two minutes before B, hence unavailable.
    raw.loc[raw.station.eq("A"),"departure_delay"]="10"
    b=origin(raw,"B")
    assert np.isnan(b.prior_1_delay_minutes)
    assert np.isnan(b.origin_arrival_delay_minutes)
    raw.loc[raw.station.eq("A"),"departure_delay"]="20"
    assert np.isnan(origin(raw,"B").prior_1_delay_minutes)


def test_cancelled_observation_is_missing_not_zero():
    raw=fixture()
    raw.loc[raw.station.eq("B"),"departure_cancelled"]="true"
    c=origin(raw,"C")
    assert np.isnan(c.prior_1_delay_minutes)
    assert c.prior_2_delay_minutes==0
    assert c.prior_known_count==1


def test_future_target_outcomes_do_not_change_origin_history():
    raw=fixture()
    p=build_horizons(raw)
    q=p.loc[p.up_station.eq("C")].copy()
    a=trajectory_features(q,raw)
    future=raw.station.isin(tuple("DEFG"))
    raw.loc[future,"arrival_delay"]="90"
    raw.loc[future,"departure_delay"]="120"
    raw.loc[future,"arrival_cancelled"]="true"
    raw.loc[future,"departure_cancelled"]="true"
    b=trajectory_features(q,raw)
    pd.testing.assert_frame_equal(a,b)


def test_join_preserves_order_and_rejects_mismatched_issue():
    raw=fixture()
    p=build_horizons(raw).sample(frac=1,random_state=42)
    f=trajectory_features(p,raw)
    assert f.index.equals(p.index)
    assert len(f)==len(p)
    assert f.shape[1]==14
    p=p.copy()
    p.loc[p.index[0],"up_dep_delay"]+=1
    with pytest.raises(ValueError,match="mismatch"):
        trajectory_features(p,raw)


def test_no_cross_service_history():
    raw=demo_stops(1,3,stations=tuple("ABCDEFG"))
    h=origin_history(raw)
    first=h.groupby(["day","service_id"],sort=False).head(1)
    assert first.prior_known_count.eq(0).all()
    with pytest.raises(ValueError):
        origin_history(raw,lags=0)
