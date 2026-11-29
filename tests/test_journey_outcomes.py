"""Fabricated joint outcomes; no passenger journeys."""
import pandas as pd
import pytest

from railnet.journey_outcomes import evaluate,summarize,requested,index_endpoints
from railnet.timetable_journeys import search
from test_timetable_journeys import fixture,q


def outcomes():
    d=fixture()
    for prefix in ("arr","dep"):
        d[prefix+"_flag"]="false"
        d[prefix+"_delay"]="0"
    return d


def score(raw,**kw):
    r=search(raw,q(**kw))
    scored,audit=evaluate([r],raw)
    return scored[0]["outcomes"],audit


def test_joint_transfer_threshold_and_direct_counterfactual():
    raw=outcomes()
    rows,audit=score(raw)
    assert [r["status"] for r in rows]==["completed_by_deadline"]*2
    raw.loc[raw.service_id.eq("first")&raw.station.eq("SHL"),"arr_delay"]="1"
    rows,_=score(raw)
    assert [r["status"] for r in rows]==["missed_transfer","completed_by_deadline"]
    raw.loc[raw.service_id.eq("second")&raw.station.eq("SHL"),"dep_delay"]="1"
    assert score(raw)[0][0]["status"]=="completed_by_deadline"
    assert audit["requested_endpoints"]==6


def test_cancelled_and_unknown_outcomes_do_not_count_as_success():
    raw=outcomes()
    raw.loc[raw.service_id.eq("second")&raw.station.eq("HFD"),"arr_flag"]="true"
    raw.loc[raw.service_id.eq("direct")&raw.station.eq("HFD"),"arr_delay"]="inf"
    rows,_=score(raw)
    assert [r["status"] for r in rows]==["cancelled_endpoint","unknown_endpoint_outcome"]
    assert summarize(rows)["missing_outcome_bounds"]==[0,0.5]
    assert summarize(rows)["known"]==1


def test_late_arrival_and_early_departure():
    raw=outcomes()
    raw.loc[raw.service_id.eq("first")&raw.station.eq("LEDN"),"dep_delay"]="-1"
    raw.loc[raw.service_id.eq("direct")&raw.station.eq("HFD"),"arr_delay"]="20"
    rows,_=score(raw,duration_minutes=60,departure_window_minutes=30)
    assert [r["status"] for r in rows]==["missed_initial_departure","completed_late"]


def test_identity_ambiguity_and_inconsistent_actual_order():
    raw=outcomes()
    r=search(raw,q())
    duplicate=raw.loc[raw.service_id.eq("direct")&raw.station.eq("HFD")].copy()
    duplicate["stop_id"]="other"
    rows,audit=evaluate([r],pd.concat([raw,duplicate],ignore_index=True))
    assert rows[0]["outcomes"][1]["status"]=="unknown_identity"
    assert audit["ambiguous_endpoints"]==1
    raw.loc[raw.service_id.eq("direct")&raw.station.eq("LEDN"),"dep_delay"]="60"
    assert score(raw)[0][1]["status"]=="inconsistent_actual_order"
