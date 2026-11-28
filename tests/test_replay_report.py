from copy import deepcopy
import pytest
from railnet.replay_report import render, clock


def fixture():
    return {"source_kind":"synthetic","mode":"synthetic_replay",
            "origin":"A<script>","service_id":"demo-1",
            "issue_time":"2025-03-05T07:00:00+00:00",
            "observed_origin_delay_minutes":4,
            "limitations":"Conditional on completed arrivals; not live.",
            "forecasts":[
                {"stations_ahead":1,"station":"B","scheduled_arrival":"2025-03-05T07:12:00+00:00",
                 "predicted_arrival":"2025-03-05T07:15:00+00:00",
                 "arrival_interval":["2025-03-05T07:13:00+00:00","2025-03-05T07:17:00+00:00"],
                 "predicted_delay_minutes":3,"raw_interval_delay_minutes":[1,5],
                 "selected_model":"trajectory_catboost","status":"estimated","nominal_coverage":.9,
                 "lower_arrival_bound_floored_at_issue":False,"prior_departure_count":2,
                 "origin_context_departures_60m":3,"origin_neighbor_departures_60m":5}]}


def test_report_labels_and_escaping():
    r=fixture()
    out=render(r)
    assert "Synthetic demonstration" in out
    assert "No actual Dutch train movements" in out
    assert "A&lt;script&gt;" in out and "A<script>" not in out
    assert "08:15:00 CET" in out
    assert "90% nominal coverage" in out
    assert "trajectory catboost" in out
    assert "2 prior stops" in out
    assert "<table>" in out
    r["source_kind"]="historical"
    r["mode"]="historical_archive_replay"
    assert "Historical archive replay" in render(r)


def test_abstention_and_bad_interval():
    r=fixture()
    r["forecasts"][0].update(status="abstained_noncausal_point",
                             predicted_arrival=None,arrival_interval=None)
    assert "Abstained: noncausal estimate" in render(r)
    r["forecasts"][0]["raw_interval_delay_minutes"]=[5,1]
    with pytest.raises(ValueError,match="Inconsistent"):
        render(r)


def test_timezone_and_source_validation():
    with pytest.raises(ValueError,match="timezone aware"):
        clock("2025-03-05T08:00:00")
    r=fixture()
    r["mode"]="historical_archive_replay"
    with pytest.raises(ValueError,match="Wrong replay"):
        render(r)
    r=fixture()
    r["forecasts"][0]["predicted_delay_minutes"]=float("nan")
    with pytest.raises(ValueError,match="Nonfinite"):
        render(r)
