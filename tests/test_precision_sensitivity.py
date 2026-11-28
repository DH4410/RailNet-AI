from copy import deepcopy
import os

import numpy as np
import pytest

from railnet.generalization import HORIZONS,COVERAGES
from railnet.precision_sensitivity import audit,encode_delay
from railnet.prospective import FrozenPredictor,normalize


def request():
    day="2026-11-28"
    return normalize({"schema":"railnet-observed-service-1","source_kind":"external_adapter",
        "provider":"fixture-adapter","service_date":day,"train_number":"123",
        "operator":"NS","service_type":"Intercity","schedule_received_at":day+"T11:59:00Z",
        "origin_index":0,"stops":[
          {"station":"UT","arrival":None,"departure":day+"T12:00:00Z"},
          {"station":"ASD","arrival":day+"T12:25:00Z","departure":None}],
        "departure":{"event_id":"fixture","status":"confirmed_departure",
                     "event_time":day+"T12:04:45Z","received_at":day+"T12:04:46Z"}})


class NativeFixture:
    def predict(self,x):
        residual=x.up_dep_delay.to_numpy()*0.1
        return np.column_stack([residual-1,residual,residual+1])


def predictor_fixture():
    p=object.__new__(FrozenPredictor)
    p.manifest={"source_kind":"historical","earliest_evaluation_issue_date":"2025-03-01",
                "selected":{str(h):"timetable_catboost" for h in HORIZONS},
                "interval_calibration":{str(h):{str(c):{"groups":{
                    "already_late":{"extra_minutes":3.},"other":{"extra_minutes":1.}}}
                    for c in COVERAGES} for h in HORIZONS}}
    p.models={"timetable_catboost":NativeFixture()}
    p.bundle_sha256="fixture-bundle"
    return p


def recorded(p):
    req=request()
    return {"cohort_id":"pilot","request":req,
            "recorded_at":"2026-11-28T12:04:47.000000+00:00",
            "prediction":p.predict(req,decision_time="2026-11-28T12:04:46Z")}


def cohort(p):
    return {"cohort_id":"pilot","source_kind":"external_adapter","bundle_sha256":p.bundle_sha256}


def test_predeclared_encodings_and_threshold_changes():
    assert encode_delay(4.75,"floor_minute")==4
    assert encode_delay(4.5,"nearest_minute")==5
    assert encode_delay(-.5,"floor_minute")==-1
    assert encode_delay(-.5,"nearest_minute")==0
    with pytest.raises(ValueError):
        encode_delay(float("nan"),"floor_minute")
    p=predictor_fixture()
    item=recorded(p)
    before=deepcopy(item)
    r=audit(cohort(p),[item],p)
    assert item==before
    assert r["recorded_origins"]==1
    assert r["ignored_nonestimated_horizons"]=={"unavailable_horizon":3}
    floor=r["results"]["1"]["floor_minute"]
    near=r["results"]["1"]["nearest_minute"]
    assert floor["mean_signed_point_change_minutes"]==pytest.approx(-.825)
    assert near["mean_signed_point_change_minutes"]==pytest.approx(.275)
    assert floor["risk_group_changes"]==0 and near["risk_group_changes"]==1
    assert near["mean_interval_width_change_minutes"]["0.9"]==pytest.approx(4.)
    assert r["results"]["2"]["floor_minute"]["rows"]==0


def test_reproduction_and_model_identity_are_required():
    p=predictor_fixture()
    item=recorded(p)
    bad=deepcopy(item)
    bad["prediction"]["forecasts"][0]["predicted_delay_minutes"]+=1
    with pytest.raises(ValueError,match="reproduce"):
        audit(cohort(p),[bad],p)
    with pytest.raises(ValueError,match="unchanged"):
        audit(cohort(p)|{"bundle_sha256":"different"},[item],p)


def test_native_frozen_artifact_precision_sensitivity():
    path=os.environ.get("RAILNET_HISTORICAL_BUNDLE")
    if not path:
        pytest.skip("Optional frozen historical artifact")
    p=FrozenPredictor(path,"historical")
    report=audit(cohort(p),[recorded(p)],p)
    assert report["results"]["1"]["floor_minute"]["rows"]==1
    assert report["results"]["1"]["nearest_minute"]["risk_group_changes"]==1
