import numpy as np
import pandas as pd
import pytest

from railnet.generalization import (
    CANDIDATES, HORIZONS, plan, check_calendar, phase, stable_choice,
    risk_calibration, risk_bounds, evaluate
)
from railnet.horizons import build_horizons
from railnet.segments import demo_stops


def fold(errors=(1.,.98,.9,.88), late=(2.,2.,2.,2.), late_rows=150):
    return {str(h):{"rows":1000,"late_rows":late_rows,
                    "mae":dict(zip(CANDIDATES,errors)),
                    "late_mae":dict(zip(CANDIDATES,late))}
            for h in HORIZONS}


def test_calendar_plan_freezes_eight_distinct_months():
    p=plan("2024-09-01")
    assert [str(x["validation_start"].date()) for x in p["development"]]==[
        "2024-11-01","2024-12-01","2025-01-01"]
    assert str(p["final_train_start"].date())=="2024-12-01"
    assert str(p["calibration_start"].date())=="2025-02-01"
    assert str(p["test_start"].date())=="2025-03-01"
    assert str(p["test_end"].date())=="2025-05-01"
    with pytest.raises(ValueError):
        plan("2024-09-02")


def test_simplicity_gate_requires_consistency_and_late_guard():
    a,b=stable_choice([fold() for _ in range(3)])
    assert set(a.values())=={"trajectory_catboost"}
    assert all(x["promoted"] for x in b["1"])
    a,b=stable_choice([fold(),fold(),fold(errors=(1.,.98,.9,.91))])
    assert set(a.values())=={"timetable_catboost"}
    assert not b["1"][-1]["gates"]["positive_every_month"]
    a,b=stable_choice([fold(late=(2.,2.,2.,2.2)) for _ in range(3)])
    assert set(a.values())=={"timetable_catboost"}
    assert not b["1"][-1]["gates"]["late_guard"]


def test_small_gains_and_sparse_late_support_do_not_promote():
    a,b=stable_choice([fold(errors=(1.,.999,.998,.997)) for _ in range(3)])
    assert set(a.values())=={"persistence"}
    assert not b["1"][0]["gates"]["practical_mean_gain"]
    a,b=stable_choice([fold(),fold(late_rows=99),fold()])
    assert set(a.values())=={"persistence"}
    assert not b["1"][0]["gates"]["late_support"]
    a,b=stable_choice([fold(errors=(1.,.98,.9,.88),late=(0.,1.,1.,1.)) for _ in range(3)])
    assert set(a.values())=={"persistence"}
    assert b["1"][0]["monthly_late_relative_deterioration"]==[None]*3


def test_risk_calibration_never_shrinks_below_pooled_and_handles_sparse_groups():
    y=np.r_[np.zeros(200),np.full(30,8.)]
    q=np.tile([0.,0.,1.],(len(y),1))
    delay=np.r_[np.zeros(200),np.full(30,5.)]
    spec=risk_calibration(y,q,delay,.9,minimum=20)
    assert spec["groups"]["already_late"]["extra_minutes"]==7
    assert all(v["extra_minutes"]>=spec["pooled_extra_minutes"] for v in spec["groups"].values())
    lo,hi=risk_bounds(q,delay,spec)
    assert np.all((lo<=y)&(y<=hi))
    sparse=risk_calibration(y,q,delay,.95,minimum=100)
    assert sparse["groups"]["already_late"]["fallback"]
    assert sparse["groups"]["already_late"]["extra_minutes"]==sparse["pooled_extra_minutes"]


def test_calendar_and_event_time_purge():
    raw=demo_stops(days=31,services_per_day=4,stations=tuple("ABCDEFG"))
    check_calendar(raw,"2025-01-01","2025-02-01")
    with pytest.raises(ValueError,match="Missing calendar"):
        check_calendar(raw.loc[raw.service_date!="2025-01-03"],"2025-01-01","2025-02-01")
    p=build_horizons(raw)
    late=p.day.eq(pd.Timestamp("2025-01-30"))
    p.loc[late,"target_delay"]=4000.
    train,a=phase(p,"2025-01-01","2025-02-01")
    assert a["purged_by_event_time"]==int(late.sum())
    assert train.day.max()==pd.Timestamp("2025-01-29")
    assert (train.scheduled_arrival+pd.to_timedelta(train.target_delay,unit="min")).max()<pd.Timestamp("2025-01-31T23:00Z")


def test_rolling_evaluation_isolated_from_final_test_labels():
    pytest.importorskip("catboost")
    raw=demo_stops(days=243,services_per_day=4,stations=tuple("ABCDEFG"))
    a=evaluate(raw,"synthetic",first_month="2025-01-01",iterations=3)
    assert len(a["development"])==3
    assert a["test"]["from"]=="2025-07-01"
    assert a["test"]["through"]=="2025-08-31"
    raw.loc[raw.service_date.ge("2025-07-01"),"arrival_delay"]="30"
    b=evaluate(raw,"synthetic",first_month="2025-01-01",iterations=3)
    assert a["development"]==b["development"]
    assert a["selected"]==b["selected"]
    assert a["selection_trace"]==b["selection_trace"]
    for h,v in a["results"].items():
        assert set(v["months"])=={"2025-07","2025-08"}
        assert v["selected"]==a["selected"][h]
        for c in ("0.9","0.95"):
            assert v["intervals"][c]["calibration"]==b["results"][h]["intervals"][c]["calibration"]
            assert 0<=v["intervals"][c]["coverage"]<=1
