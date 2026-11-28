import numpy as np
import pandas as pd
import pytest
from railnet.segments import build_pairs, demo_stops
from railnet.nowcast import (features, fit_leg_offsets, leg_predict, phase_masks,
                            conformal_radius, paired_mae_interval, evaluate)


def test_features_exclude_target_and_preserve_late_issue_time():
    p=build_pairs(demo_stops(days=1,services_per_day=10))
    x=features(p)
    p["target_delay"]=1000
    p["label_valid"]=False
    np.testing.assert_array_equal(features(p),x)


def test_leg_offsets_fallback_and_shrinkage():
    p=pd.DataFrame({"operator":["N","N"],"service_type":["S","S"],
                    "leg":["A>B","B>C"],"up_dep_delay":[2,4],"target_delay":[4,4]})
    prior,offsets=fit_leg_offsets(p)
    assert prior==1
    assert offsets[("N","S","A>B")]==pytest.approx(32/31)
    p.loc[0,"leg"]="unknown"
    assert leg_predict(p,prior,offsets)[0]==3


def test_phase_separation_and_calibration_radius():
    p=build_pairs(demo_stops())
    m=phase_masks(p,"2025-02-05","2025-02-20","2025-03-05","2025-03-16")
    for a,b in zip(("train","validation","calibration"),("validation","calibration","test")):
        assert (p.day[m[b]].min()-p.day[m[a]].max()).days>=2
    assert conformal_radius(np.arange(19),np.zeros(19),.9)==17
    with pytest.raises(ValueError):
        conformal_radius([1],[0],.99)


def test_paired_interval_is_zero_when_predictions_are_identical():
    y=np.arange(20,dtype=float)
    dates=pd.date_range("2025-01-01",periods=20)
    assert paired_mae_interval(y,y+1,y+1,dates)==[0,0]


def test_demo_benchmark_is_reproducible_and_selects_on_validation():
    raw=demo_stops(75,12)
    cut=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
             test_start="2025-03-05",test_end="2025-03-16")
    a=evaluate(raw,"synthetic",**cut)
    assert a["source_kind"]=="synthetic"
    assert a["selected"]==min(a["validation_mae_minutes"],key=lambda k:(a["validation_mae_minutes"][k],k))
    raw.loc[raw.service_date>="2025-03-05","arrival_delay"]="30"
    b=evaluate(raw,"synthetic",**cut)
    assert a["selected"]==b["selected"]
    assert a["validation_mae_minutes"]==b["validation_mae_minutes"]
    assert a["interval"]["radius_minutes"]==b["interval"]["radius_minutes"]
    assert 0<=b["interval"]["test_coverage"]<=1
