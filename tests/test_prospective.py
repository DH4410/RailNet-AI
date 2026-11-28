from copy import deepcopy
from datetime import datetime
import sqlite3

import numpy as np
import pandas as pd
import pytest

from railnet.generalization import CANDIDATES,HORIZONS
from railnet.horizons import build_horizons,feature_frame
from railnet.prospective import FrozenPredictor,normalize,feature_rows,digest
from railnet.prediction_ledger import init,register,record,records
from railnet.segments import demo_stops
from railnet.train_only import fit_release

STATIONS=("AA","BB","CC","DD","EE","FF","GG")
START="2025-07-01T04:00:00Z"
END="2025-07-02T00:00:00Z"


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z","+00:00"))


def clock_at(value):
    return lambda:timestamp(value)


def fixture_request():
    rows=demo_stops(182,1,stations=STATIONS)
    raw=rows.loc[rows.service_date.eq("2025-07-01")].reset_index(drop=True)
    event=pd.Timestamp(raw.departure.iloc[0])+pd.Timedelta(minutes=int(raw.departure_delay.iloc[0]))
    request={"schema":"railnet-observed-service-1","source_kind":"synthetic",
             "provider":"fixture-adapter","service_date":"2025-07-01",
             "train_number":"123","operator":"demo","service_type":"sprinter",
             "schedule_received_at":(event-pd.Timedelta(minutes=2)).isoformat(),
             "origin_index":0,"stops":[{"station":r.station,"arrival":r.arrival or None,
                                       "departure":r.departure or None} for r in raw.itertuples()],
             "departure":{"event_id":"demo-1","status":"confirmed_departure",
                          "event_time":event.isoformat(),"received_at":event.isoformat()}}
    return raw,request,event


@pytest.fixture(scope="module")
def predictor(tmp_path_factory):
    pytest.importorskip("catboost")
    import railnet.train_only as training
    raw=demo_stops(181,4,stations=STATIONS)
    out=tmp_path_factory.mktemp("point-in-time")/"models"
    def scores(frame,predictions):
        return {str(h):{"rows":1000,"late_rows":150,
                         "mae":dict(zip(CANDIDATES,[1.,1.01,.9,.91])),
                         "late_mae":dict(zip(CANDIDATES,[2.]*4))} for h in HORIZONS}
    # Test fixture only: force a real native model through the inference path.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(training,"score_horizons",scores)
        fit_release(raw,"synthetic",first_month="2025-01-01",
                    iterations=3,directory=out)
    return FrozenPredictor(out,"synthetic")


def test_feature_parity_with_archive_reconstruction():
    raw,request,_=fixture_request()
    p=build_horizons(raw)
    p=p.loc[p.up_station.eq("AA")].reset_index(drop=True)
    q=feature_rows(normalize(request))
    pd.testing.assert_frame_equal(feature_frame(p),feature_frame(q))
    assert normalize(normalize(request))==normalize(request)


def test_contract_rejects_board_estimates_labels_and_invalid_schedule():
    _,req,_=fixture_request()
    cases=[]
    bad=deepcopy(req);bad["departure"]["status"]="estimated";cases.append(bad)
    bad=deepcopy(req);bad["provider"]="ns-reisinformatie-v2";cases.append(bad)
    bad=deepcopy(req);bad["stops"][1]["actual_arrival"]="future";cases.append(bad)
    bad=deepcopy(req);bad["stops"][1]["station"]="AA";cases.append(bad)
    bad=deepcopy(req);bad["stops"][1]["arrival"]=None;cases.append(bad)
    bad=deepcopy(req);bad["train_number"]="1,2";cases.append(bad)
    bad=deepcopy(req);bad["departure"]["received_at"]="2025-07-01T00:00Z";cases.append(bad)
    for bad in cases:
        with pytest.raises(ValueError):
            normalize(bad)


def test_frozen_native_forecasts_and_stale_or_future_inputs(predictor):
    _,req,event=fixture_request()
    a=predictor.predict(req,decision_time=(event+pd.Timedelta(seconds=1)).isoformat())
    assert a["bundle_sha256"]==predictor.bundle_sha256
    assert a["input_sha256"]==digest(normalize(req))
    assert [r["horizon"] for r in a["forecasts"]]==list(HORIZONS)
    assert all(r["status"]=="estimated" for r in a["forecasts"])
    for r in a["forecasts"]:
        assert r["model"]=="timetable_catboost"
        lo,hi=r["intervals_delay_minutes"]["0.9"]
        assert lo<=r["predicted_delay_minutes"]<=hi
    stale=predictor.predict(req,decision_time=(event+pd.Timedelta(seconds=121)).isoformat())
    assert all(r["status"]=="stale_input" for r in stale["forecasts"])
    with pytest.raises(ValueError,match="not available"):
        predictor.predict(req,decision_time=(event-pd.Timedelta(seconds=1)).isoformat())
    bad=deepcopy(req);bad["source_kind"]="external_adapter"
    with pytest.raises(ValueError,match="cannot mix"):
        predictor.predict(bad,decision_time=event.isoformat())


def registered(conn,predictor):
    return register(conn,predictor,"fixture-adapter","c",START,END,
                    clock=clock_at("2025-07-01T03:59Z"))


def test_ledger_keeps_first_record_and_blocks_replacement(predictor):
    _,req,event=fixture_request()
    with sqlite3.connect(":memory:") as conn:
        registered(conn,predictor)
        clock=clock_at(event.isoformat())
        a=record(conn,predictor,"c",req,clock=clock)
        b=record(conn,predictor,"c",req,clock=clock_at((event+pd.Timedelta(seconds=30)).isoformat()))
        assert a==b
        assert list(records(conn,"c"))==[a]
        bad=deepcopy(req);bad["departure"]["event_id"]="different"
        with pytest.raises(ValueError,match="Conflicting"):
            record(conn,predictor,"c",bad,clock=clock)
        for sql in ("UPDATE predictions SET recorded_at='x'","DELETE FROM predictions",
                    "INSERT OR REPLACE INTO predictions SELECT * FROM predictions",
                    "DELETE FROM cohorts","INSERT OR REPLACE INTO cohorts SELECT * FROM cohorts"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql)
        assert list(records(conn,"c"))==[a]


def test_cohort_boundaries_and_provider_lock(predictor):
    _,req,event=fixture_request()
    with sqlite3.connect(":memory:") as conn:
        with pytest.raises(ValueError,match="future"):
            register(conn,predictor,"fixture-adapter","bad",START,END,
                     clock=clock_at("2025-07-01T04:01Z"))
        registered(conn,predictor)
        with pytest.raises(ValueError,match="outside"):
            record(conn,predictor,"c",req,clock=clock_at(END))
        bad=deepcopy(req);bad["provider"]="different"
        with pytest.raises(ValueError,match="differs"):
            record(conn,predictor,"c",bad,clock=clock_at(event.isoformat()))
        assert list(records(conn,"c"))==[]


def test_late_computation_abstains_instead_of_recording_impossible_arrival(predictor):
    _,req,event=fixture_request()
    with sqlite3.connect(":memory:") as conn:
        registered(conn,predictor)
        times=iter([timestamp(event.isoformat()),timestamp((event+pd.Timedelta(minutes=25)).isoformat())])
        out=record(conn,predictor,"c",req,clock=lambda:next(times))
        assert out["prediction"]["forecasts"][0]["status"]=="noncausal_at_recording"
        assert "predicted_delay_minutes" not in out["prediction"]["forecasts"][0]
