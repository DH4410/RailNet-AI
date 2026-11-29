"""Fabricated chronology and selection tests."""
from copy import deepcopy
import pytest
import pandas as pd

from railnet.journey_ranking import fit,select,score_locked,plan,features
from railnet.timetable_journeys import search
from test_timetable_journeys import fixture,q


def rows():
    return search(fixture(),q())


def history():
    data=[]
    for day in range(2,8):
        r=deepcopy(rows())
        r["query_start_utc"]=f"2026-02-{day:02d}T07:00:00+00:00"
        # Outcome statistics over distinct dates, not a count of independent trains.
        r["journeys"]=[deepcopy(r["journeys"][0]) for _ in range(5)]+[deepcopy(r["journeys"][1]) for _ in range(5)]
        o=[{"completed_by_deadline":0,"status":"missed_transfer"}]*5+[{"completed_by_deadline":1,"status":"completed_by_deadline"}]*5
        data.append({"search":r,"outcomes":o})
    return data


def test_chronological_fit_and_bounded_selection():
    r=rows()
    model=fit(history(),before_month="2026-03")
    choice=select(model,r)
    # Direct journey arrives 20 min later, outside the fixed 15-minute limit.
    assert choice["selected_index"]==0
    assert choice["forecasts"][1]["probability"]>choice["forecasts"][0]["probability"]
    r["journeys"][1]["scheduled_arrival_utc"]=(pd.Timestamp(r["journeys"][0]["scheduled_arrival_utc"])+pd.Timedelta(minutes=10)).isoformat()
    # Both original arrivals have >=20 minutes deadline slack, so feature is unchanged.
    assert select(model,r)["selected_index"]==1
    with pytest.raises(ValueError,match="strictly earlier"):
        fit(history(),before_month="2026-02")


def test_sparse_history_abstains_and_keeps_timetable_choice():
    m=fit(history()[:2],before_month="2026-03")
    choice=select(m,rows())
    assert choice["selected_index"]==0
    assert all(p["probability"] is None for p in choice["forecasts"])


def test_locked_choices_unchanged_by_replication_outcomes():
    r=rows()
    m=fit(history(),before_month="2026-03")
    locked=select(m,r)
    a={"search":r,"outcomes":[{"status":"missed_transfer","completed_by_deadline":0},{"status":"completed_by_deadline","completed_by_deadline":1}]}
    b={"search":r,"outcomes":[{"status":"completed_by_deadline","completed_by_deadline":1},{"status":"unknown_identity","completed_by_deadline":None}]}
    assert select(m,r)==locked
    assert score_locked([a],[locked])["candidate_brier"]["scored"]==2
    assert score_locked([b],[locked])["candidate_brier"]["scored"]==1
    assert score_locked([b],[locked])["all_candidate_outcomes"]["unknown"]==1


def test_fixed_plan_has_no_month_boundary_and_no_outcome_inputs():
    dates=list(plan("2026-05"))
    assert len(dates)==18
    assert len({d for d,_ in dates})==6
    assert all(8<=int(d[-2:])<=28 for d,_ in dates)
