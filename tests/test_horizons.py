import numpy as np
import pandas as pd
import pytest
from railnet.horizons import HORIZONS, CATEGORICAL, NUMERIC, build_horizons, feature_frame
from railnet.segments import build_pairs, demo_stops

STATIONS = tuple("ABCDEFG")


def sample():
    return demo_stops(days=1, services_per_day=1, stations=STATIONS)


def test_horizon_counts_and_station_order():
    raw = sample()
    p = build_horizons(raw.sample(frac=1, random_state=8))
    assert p.groupby("horizon").size().to_dict() == {1:6, 2:5, 3:4, 5:2}
    a = p[p.up_station=="A"].sort_values("horizon")
    assert a.station.tolist() == ["B","C","D","F"]
    assert a.runtime.tolist() == [10,22,34,58]
    assert a.label_valid.all()


def test_single_horizon_agrees_with_original_next_station_examples():
    raw = demo_stops(days=2, services_per_day=5, stations=STATIONS)
    a = build_pairs(raw).sort_values(["up_stop_id","stop_id"]).reset_index(drop=True)
    b = build_horizons(raw, (1,)).sort_values(["up_stop_id","stop_id"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(a[["up_stop_id","stop_id","runtime","target_delay","label_valid"]],
                                  b[["up_stop_id","stop_id","runtime","target_delay","label_valid"]])


def test_future_actual_events_cannot_change_origin_features_or_membership():
    raw = sample()
    a = build_horizons(raw)
    a = a[a.up_station=="A"].reset_index(drop=True)
    later = raw.station!="A"
    raw.loc[later,"departure_delay"]="300"
    raw.loc[later,"departure_cancelled"]="true"
    raw.loc[later,"arrival_delay"]="300"
    raw.loc[later,"arrival_cancelled"]="true"
    b = build_horizons(raw)
    b = b[b.up_station=="A"].reset_index(drop=True)
    pd.testing.assert_frame_equal(feature_frame(a),feature_frame(b))
    assert a[["stop_id","horizon"]].equals(b[["stop_id","horizon"]])
    assert not b.label_valid.any()
    assert a.label_valid.all()


def test_cancelled_origin_is_not_issueable_but_other_paths_remain():
    raw = sample()
    raw.loc[raw.station=="B","departure_cancelled"]="true"
    p = build_horizons(raw)
    assert "B" not in p.up_station.values
    assert "C" in p[p.up_station=="A"].station.values


def test_invalid_scheduled_edge_blocks_longer_paths():
    raw = sample()
    # Keep B's arrival before its departure, but make B->C runtime negative.
    raw.loc[raw.station=="B","departure"]="2025-01-01T06:25:00+01:00"
    p = build_horizons(raw)
    assert p[p.up_station=="A"].horizon.tolist()==[1]


def test_feature_whitelist_and_service_boundaries():
    raw = demo_stops(days=1,services_per_day=2,stations=STATIONS)
    p = build_horizons(raw)
    assert p.groupby("service_id").size().tolist()==[17,17]
    x = feature_frame(p)
    assert list(x.columns)==NUMERIC+CATEGORICAL
    assert "target_delay" not in x
    assert np.isfinite(x[NUMERIC].to_numpy()).all()


@pytest.mark.parametrize("invalid", [(), (0,), (1,1), (True,), (11,)])
def test_bad_horizon_configuration(invalid):
    with pytest.raises(ValueError):
        build_horizons(sample(),invalid)
