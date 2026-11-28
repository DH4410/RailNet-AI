import numpy as np
import pandas as pd
import pytest
from railnet.forecast import fixture, prepare
from railnet.adaptive import (network_priors, regime_adjust, feature_set, split_masks,
                               choose_candidates, evaluate)


def test_network_history_uses_exact_calendar_window():
    f=pd.DataFrame({"day":pd.to_datetime(["2025-01-01","2025-01-06","2025-01-07","2025-01-08","2025-01-09"]),
                    "y":[0,1,1,2,2]})
    p=network_priors(f,window=7,embargo=2)
    # Jan 8 includes Jan 1 and Jan 6; Jan 9 excludes Jan 1, includes Jan 6/7.
    np.testing.assert_allclose(p[3],[.4,.4,.2])
    np.testing.assert_allclose(p[4],[.2,.6,.2])


def test_future_and_previous_day_cannot_change_features():
    f=prepare(fixture())
    cutoff=pd.Timestamp("2025-02-10")
    x,p=feature_set(f)
    modified=f.copy()
    modified.loc[modified.day>=cutoff-pd.Timedelta(days=1),"y"]=2
    x2,p2=feature_set(modified)
    mask=f.day<=cutoff
    np.testing.assert_array_equal(x[mask],x2[mask])
    for key in p:
        np.testing.assert_array_equal(p[key][mask],p2[key][mask])
        np.testing.assert_allclose(p[key].sum(axis=1),1)


def test_regime_adjustment_is_identity_when_network_unchanged():
    p=np.array([[.8,.15,.05],[.6,.3,.1]])
    np.testing.assert_allclose(regime_adjust(p,p,p),p)
    q=regime_adjust(p,np.array([[.6,.3,.1],[.6,.3,.1]]),p)
    np.testing.assert_allclose(q,np.array([[.6,.3,.1],[.6,.3,.1]]))


def test_global_baseline_can_win_selection():
    y=np.zeros(4,dtype=int)
    winner,_,_=choose_candidates(y,{"global":np.tile([1,0,0],(4,1)),
                                    "other":np.tile([.5,.25,.25],(4,1))})
    assert winner=="global"


def test_split_embargo_and_end():
    f=prepare(fixture())
    m=split_masks(f,"2025-02-05","2025-02-20","2025-03-05","2025-03-16",warmup=14)
    for a,b in zip(("train","calibration","validation"),("calibration","validation","test")):
        assert (f.day[m[b]].min()-f.day[m[a]].max()).days>=2
    assert f.day[m["test"]].max()==pd.Timestamp("2025-03-16")
    assert not np.any(sum(v.astype(int) for v in m.values())>1)


def test_end_to_end_and_selection_is_untouched_by_test_labels():
    f=fixture()
    args=dict(calibration_start="2025-02-05",validation_start="2025-02-20",
              test_start="2025-03-05",test_end="2025-03-16",warmup=14)
    a=evaluate(f,"synthetic",**args)
    assert a["selected"] in a["test"]
    assert a["selected"]==min(a["validation_brier"],key=lambda k:(a["validation_brier"][k],k))
    f.loc[f.service_date>="2025-03-05","departure_cancelled"]="true"
    b=evaluate(f,"synthetic",**args)
    assert a["selected"]==b["selected"]
    assert a["validation_brier"]==b["validation_brier"]
