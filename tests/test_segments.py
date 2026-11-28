import numpy as np
import pandas as pd
import pytest
from railnet.segments import build_pairs, demo_stops, read_archive, COLUMNS


def example():
    return demo_stops(days=1, services_per_day=1)


def test_order_uses_schedule_not_row_order_or_opaque_stop_ids():
    x=example()
    x["stop_id"]=["9","7","2","1"]
    p=build_pairs(x.sample(frac=1,random_state=13))
    assert p.leg.tolist()==["A>B","B>C","C>D"]
    assert p.up_stop_id.tolist()==["9","7","2"]
    assert p.runtime.tolist()==[10,10,10]
    assert p.label_valid.all()


def test_cancelled_or_unknown_upstream_not_bridged():
    x=example()
    x.loc[x.station=="B","departure_cancelled"]="true"
    p=build_pairs(x)
    assert p.leg.tolist()==["A>B","C>D"]
    assert p.attrs["pair_audit"]["no_valid_upstream_observation"]==1
    x.loc[x.station=="B","departure_cancelled"]=""
    assert build_pairs(x).leg.tolist()==["A>B","C>D"]


def test_target_outcomes_do_not_change_forecast_features():
    x=example()
    p=build_pairs(x)
    x["arrival_delay"]="80"
    x["arrival_cancelled"]="true"
    q=build_pairs(x)
    fields=[c for c in p.columns if c not in {"target_delay","label_valid"}]
    pd.testing.assert_frame_equal(p[fields],q[fields])
    assert not q.label_valid.any()
    assert q.attrs["pair_audit"]["target_cancelled"]==3


def test_late_upstream_after_next_scheduled_arrival_is_still_issueable():
    x=example()
    x.loc[x.station=="A","departure_delay"]="20"
    x.loc[x.station=="B","arrival_delay"]="22"
    p=build_pairs(x)
    ab=p.loc[p.leg=="A>B"].iloc[0]
    assert ab.issue_time>ab.scheduled_arrival
    assert ab.label_valid and ab.target_delay==22


def test_equal_minute_and_impossible_arrival_excluded_only_from_scoring():
    x=example()
    x.loc[x.station=="A","departure_delay"]="20"
    x.loc[x.station=="B","arrival_delay"]="10"
    p=build_pairs(x)
    ab=p.loc[p.leg=="A>B"].iloc[0]
    assert not ab.label_valid and pd.isna(ab.target_delay)
    assert p.attrs["pair_audit"]["noncausal_or_equal_minute_labels"]==1


def test_ambiguous_service_quarantined():
    x=demo_stops(days=1,services_per_day=2)
    sid=x.service_id.iloc[0]
    x.loc[(x.service_id==sid)&(x.station=="B"),"station"]=""
    p=build_pairs(x)
    assert len(p)==3
    assert p.attrs["pair_audit"]["malformed_service_rows"]==4


def test_nonempty_naive_timestamp_quarantines_service():
    x=demo_stops(days=1,services_per_day=2)
    x.loc[1,"arrival"]="2025-01-01T06:12:00"
    p=build_pairs(x)
    assert len(p)==3
    assert p.attrs["pair_audit"]["malformed_service_rows"]==4


def test_archive_schema_preserves_literal_na_and_whole_services(tmp_path):
    x=demo_stops(days=2,services_per_day=10)
    x.loc[x.station=="A","station"]="NA"
    path=tmp_path/"archive.csv.gz"
    x.rename(columns={v:k for k,v in COLUMNS.items()}).to_csv(path,index=False)
    all_rows=read_archive([path],sample_mod=1)
    assert len(all_rows)==len(x)
    assert "NA" in all_rows.station.values
    sampled=read_archive([path],sample_mod=3)
    assert set(sampled.groupby("service_id").size())=={4}
    assert sampled.attrs["archive_audit"]["raw_rows"]==len(x)
    assert sampled.attrs["archive_audit"]["sampled_rows"]==len(sampled)
    with pytest.raises(ValueError):
        read_archive([path,path])
