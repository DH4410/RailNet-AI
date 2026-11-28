import numpy as np
import pandas as pd
import pytest
from railnet.horizons import HORIZONS, build_horizons
from railnet.multihorizon import split_examples, fit_offsets, offset_prediction, choose_by_horizon, evaluate
from railnet.segments import demo_stops

CUTS=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
          test_start="2025-03-05",test_end="2025-03-16")


def dataset(days=75, services=5):
    return demo_stops(days,services,stations=tuple("ABCDEFG"))


def test_cutoffs_and_event_time_purge():
    p=build_horizons(dataset())
    late=p.day.eq(pd.Timestamp("2025-02-03")) & p.horizon.eq(1)
    p.loc[late,"target_delay"]=4000.
    phases,audit=split_examples(p,**CUTS)
    assert audit["train"]["purged_by_event_time"]==int(late.sum())
    for name,next_phase in zip(("train","validation","calibration"),("validation","calibration","test")):
        a,b=phases[name],phases[next_phase]
        assert (b.day.min()-a.day.max()).days>=2
        arrival=a.scheduled_arrival+pd.to_timedelta(a.target_delay,unit="min")
        assert arrival.max()<b.issue_time.min()


def test_offsets_are_shrunk_and_unknown_legs_fall_back():
    train=pd.DataFrame({"horizon":[1,1],"operator":["N","N"],"service_type":["S","S"],
                        "leg":["A>B","B>C"],"up_dep_delay":[2,4],"target_delay":[4,4]})
    med,offset=fit_offsets(train)
    assert med=={1:1}
    assert offset[(1,"N","S","A>B")]==pytest.approx(32/31)
    train.loc[0,"leg"]="unknown"
    assert offset_prediction(train,med,offset)[0]==3


def test_per_horizon_selection_uses_validation_only():
    data=pd.DataFrame({"horizon":list(HORIZONS),"target_delay":[0,1,2,3]})
    preds={"first":np.array([0,5,2,5]),"second":np.array([5,1,5,3])}
    winners,losses=choose_by_horizon(data,preds)
    assert winners=={1:"first",2:"second",3:"first",5:"second"}
    assert all(losses[str(h)][winners[h]]==0 for h in HORIZONS)


def test_integration_multiquantile_and_test_label_independence():
    pytest.importorskip("catboost")
    raw=dataset()
    a=evaluate(raw,"synthetic",iterations=8,**CUTS)
    assert set(a["results"])==set(map(str,HORIZONS))
    raw.loc[raw.service_date>="2025-03-05","arrival_delay"]="30"
    b=evaluate(raw,"synthetic",iterations=8,**CUTS)
    assert a["validation_mae_minutes"]==b["validation_mae_minutes"]
    for h in a["results"]:
        x,y=a["results"][h],b["results"][h]
        assert x["selected"]==y["selected"]
        assert x["intervals"]["symmetric"]["radius_minutes"]==y["intervals"]["symmetric"]["radius_minutes"]
        assert x["intervals"]["variable_width"]["extra_minutes"]==y["intervals"]["variable_width"]["extra_minutes"]
        assert 0<=y["intervals"]["variable_width"]["coverage"]<=1
