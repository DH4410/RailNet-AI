import json
import numpy as np
import pandas as pd
import pytest

from railnet.segments import demo_stops
from railnet.horizons import HORIZONS, build_horizons, feature_frame
from railnet.network import context_features
from railnet.network_ablation import assemble
from railnet.trajectory import trajectory_features
from railnet.trajectory_ablation import (
    VARIANTS,HISTORY_COLUMNS,design,risk_group,calibrate_intervals,
    calibrated_bounds,evaluate
)

CUTS=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
          test_start="2025-03-05",test_end="2025-03-16")


def fixture(days=75, services=8):
    raw=demo_stops(days=days,services_per_day=services,stations=tuple("ABCDEFG"))
    return assemble([raw],context_mod=1,target_mod=1,
                    training_through="2025-02-03")[:3]


def test_factorial_design_uses_exact_feature_subsets():
    t,e,g=fixture(2,8)
    p=build_horizons(t)
    ctx=context_features(p,e,g)
    hist=trajectory_features(p,t)
    hist["target_delay"]=1000
    base,graph,traj,both=[design(p,ctx,hist,v) for v in VARIANTS]
    pd.testing.assert_frame_equal(base,feature_frame(p))
    pd.testing.assert_frame_equal(graph[base.columns],base)
    pd.testing.assert_frame_equal(traj[base.columns],base)
    pd.testing.assert_frame_equal(both[graph.columns],graph)
    pd.testing.assert_frame_equal(both[traj.columns],traj)
    assert graph.shape[1]==base.shape[1]+24
    assert traj.shape[1]==base.shape[1]+14
    assert both.shape[1]==base.shape[1]+38
    assert set(traj.columns)-set(base.columns)==set(HISTORY_COLUMNS)
    assert "target_delay" not in both
    with pytest.raises(ValueError,match="align"):
        design(p,ctx,hist.iloc[::-1],"trajectory_catboost")


def test_late_group_calibration_and_sparse_fallback():
    y=np.r_[np.zeros(200),np.full(20,8.)]
    q=np.tile([0.,0.,1.],(len(y),1))
    delay=np.r_[np.zeros(200),np.full(20,5.)]
    assert risk_group([4.99,5]).tolist()==["other","already_late"]
    spec=calibrate_intervals(y,q,delay,minimum=10)
    assert spec["groups"]["already_late"]["extra_minutes"]==7
    assert spec["groups"]["other"]["extra_minutes"]==0
    lo,hi=calibrated_bounds(q,delay,spec)
    assert np.all((lo<=y)&(y<=hi))
    pooled=calibrate_intervals(y,q,delay,minimum=100)
    assert pooled["groups"]["already_late"]["fallback"]
    assert pooled["groups"]["already_late"]["extra_minutes"]==pooled["pooled_extra_minutes"]
    lo,hi=calibrated_bounds(q,delay,spec,stratified=False)
    assert np.all(hi==hi[0])


def test_historical_and_synthetic_labels_and_export(tmp_path):
    pytest.importorskip("catboost")
    t,e,g=fixture()
    out=tmp_path/"models"
    a=evaluate(t,e,g,"synthetic",iterations=5,model_dir=out,**CUTS)
    manifest=json.loads((out/"manifest.json").read_text())
    assert manifest["source_kind"]=="synthetic"
    assert manifest["earliest_evaluation_issue_date"]==CUTS["test_start"]
    assert set(manifest["models"])==set(VARIANTS)
    assert set(manifest["selection"])==set(map(str,HORIZONS))
    import hashlib
    for v,m in manifest["models"].items():
        assert hashlib.sha256((out/m["file"]).read_bytes()).hexdigest()==m["sha256"]
    assert set(a["results"])==set(map(str,HORIZONS))
    for h,v in a["results"].items():
        assert v["selected"]==manifest["selection"][h]["selected"]
        assert v["intervals"][VARIANTS[0]]["calibration"]==manifest["selection"][h]["quantile_calibration"][VARIANTS[0]]
    with pytest.raises(FileExistsError):
        evaluate(t,e,g,"synthetic",iterations=5,model_dir=out,**CUTS)


def test_test_labels_never_change_selection_or_calibration():
    pytest.importorskip("catboost")
    t,e,g=fixture()
    a=evaluate(t,e,g,"synthetic",iterations=5,**CUTS)
    t=t.copy()
    t.loc[t.service_date.ge(CUTS["test_start"]),"arrival_delay"]="30"
    b=evaluate(t,e,g,"synthetic",iterations=5,**CUTS)
    assert a["validation_mae_minutes"]==b["validation_mae_minutes"]
    for h,v in a["results"].items():
        assert v["selected"]==b["results"][h]["selected"]
        for model in VARIANTS:
            assert v["intervals"][model]["calibration"]==b["results"][h]["intervals"][model]["calibration"]
            assert 0<=v["intervals"][model]["stratified"]["coverage"]<=1
