import numpy as np
import pandas as pd
import pytest
from railnet.segments import demo_stops
from railnet.horizons import HORIZONS, NUMERIC, CATEGORICAL, build_horizons
from railnet.network import context_features
from railnet.network_ablation import (VARIANTS, assemble, check_sampling,
    target_sample, design, evaluate, support_summary)

CUTS=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
          test_start="2025-03-05",test_end="2025-03-16")


def dataset(days=75, services=8):
    return demo_stops(days,services,stations=tuple("ABCDEFG"))


def test_nested_sample_preserves_whole_service_rows():
    raw=dataset(days=3,services=20)
    sample=target_sample(raw,2)
    target=target_sample(sample,6)
    direct=target_sample(raw,6)
    pd.testing.assert_frame_equal(target,direct)
    assert set(target.groupby("service_id").size())=={7}
    for c,t in [(3,2),(0,1),(True,2),(1,0)]:
        with pytest.raises(ValueError):
            check_sampling(c,t)


def test_assembly_rejects_overlapping_dates_and_freezes_topology():
    raw=dataset(days=2,services=6)
    later=raw.service_date.eq("2025-01-02")
    raw.loc[later & raw.station.eq("G"),"station"]="Z"
    t,e,g,a=assemble([raw.loc[~later],raw.loc[later]],context_mod=1,
                      target_mod=1,training_through="2025-01-01")
    assert len(t)==len(raw)
    assert "Z" not in g
    assert len(e)==2*6*6
    assert len(a)==2
    with pytest.raises(ValueError,match="overlapping"):
        assemble([raw,raw],context_mod=1,target_mod=1,training_through="2025-01-01")


def test_design_has_matched_base_and_exact_context_subsets():
    raw=dataset(days=2,services=8)
    t,e,g,_=assemble([raw],context_mod=1,target_mod=1,training_through="2025-01-01")
    p=build_horizons(t)
    ctx=context_features(p,e,g)
    ctx["target_delay"]=999
    base,local,graph=[design(p,ctx,k) for k in VARIANTS]
    assert list(base.columns)==NUMERIC+CATEGORICAL
    assert local.shape[1]==base.shape[1]+12
    assert graph.shape[1]==base.shape[1]+24
    assert "target_delay" not in graph
    pd.testing.assert_frame_equal(base,local[base.columns])
    pd.testing.assert_frame_equal(local,graph[local.columns])
    with pytest.raises(ValueError,match="align"):
        design(p,ctx.iloc[::-1],"graph_catboost")
    assert all(0<=v["fraction_nonempty"]<=1 for v in support_summary(ctx).values())


def test_complete_ablation_and_test_label_independence():
    pytest.importorskip("catboost")
    raw=dataset()
    t,e,g,_=assemble([raw],context_mod=1,target_mod=2,
                      training_through="2025-02-03")
    a=evaluate(t,e,g,"synthetic",iterations=5,**CUTS)
    t=t.copy()
    t.loc[t.service_date.ge("2025-03-05"),"arrival_delay"]="30"
    b=evaluate(t,e,g,"synthetic",iterations=5,**CUTS)
    assert a["validation_mae_minutes"]==b["validation_mae_minutes"]
    assert set(a["results"])==set(map(str,HORIZONS))
    for h,v in a["results"].items():
        assert v["selected"]==b["results"][h]["selected"]
        assert set(v["comparisons"])=={"local_vs_timetable","graph_vs_timetable",
              "graph_vs_local","selected_vs_persistence"}
        for variant in VARIANTS:
            assert v["intervals"][variant]["extra_minutes"]==b["results"][h]["intervals"][variant]["extra_minutes"]
            assert 0<=v["intervals"][variant]["coverage"]<=1
