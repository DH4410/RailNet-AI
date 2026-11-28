"""Opt-in smoke test using the exact previously exported historical bundle.

Inputs are fabricated adapter fixtures. No historical outcomes are loaded,
no model is trained, and no prospective accuracy claim is made.
"""
import os
from pathlib import Path

import pytest

from railnet.prospective import FrozenPredictor


def test_previously_exported_historical_bundle():
    path=os.environ.get("RAILNET_HISTORICAL_BUNDLE")
    if not path:
        pytest.skip("Set RAILNET_HISTORICAL_BUNDLE to the trusted run artifact")
    predictor=FrozenPredictor(Path(path),"historical")
    m=predictor.manifest
    assert m["final_test_rows_loaded"]==0
    assert set(m["selected"].values())=={"timetable_catboost"}
    assert m["models"]["timetable_catboost"]["sha256"]==(
        "1f3cde8fb83461b3751e4de2a3357baa961b049f6e8157e18f2a95e9e450e95e")
    stations=("AA","BB","CC","DD","EE","FF")
    stops=[]
    for i,station in enumerate(stations):
        arrival=f"2026-01-15T12:{i*10:02d}:00Z" if i else None
        departure=f"2026-01-15T12:{i*10+1:02d}:00Z" if i<5 else None
        stops.append({"station":station,"arrival":arrival,"departure":departure})
    req={"schema":"railnet-observed-service-1","source_kind":"external_adapter",
         "provider":"fabricated-test-fixture","service_date":"2026-01-15",
         "train_number":"123","operator":"NS","service_type":"IC",
         "schedule_received_at":"2026-01-15T12:00Z","origin_index":0,"stops":stops,
         "departure":{"event_id":"fixture-only","status":"confirmed_departure",
                      "event_time":"2026-01-15T12:06Z","received_at":"2026-01-15T12:06:01Z"}}
    p=predictor.predict(req,decision_time="2026-01-15T12:06:02Z")
    assert [r["horizon"] for r in p["forecasts"]]==[1,2,3,5]
    assert all(r["status"]=="estimated" for r in p["forecasts"])
    assert all(r["model"]=="timetable_catboost" for r in p["forecasts"])
    print("Frozen historical artifact loads and predicts on fabricated fixtures; not real-world validation.")
