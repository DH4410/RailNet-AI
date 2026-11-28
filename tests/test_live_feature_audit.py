from collections import Counter
import pytest

from railnet.capture_windows import CaptureWindows
from railnet.live_feature_audit import LiveFeatureAudit,support_band
from railnet.prospective import normalize,feature_rows
from railnet.training_profile import SCHEMA,summarize


def request():
    day="2026-11-28"
    stops=[]
    for i,station in enumerate(("UT","ASD","HFD","LEDN","GVC","RTD")):
        arr=f"{day}T12:{i*10:02d}:00Z" if i else None
        dep=f"{day}T12:{i*10+1:02d}:00Z" if i<5 else None
        if not i:
            dep=f"{day}T12:00:00Z"
        stops.append({"station":station,"arrival":arr,"departure":dep})
    return normalize({"schema":"railnet-observed-service-1","source_kind":"external_adapter",
        "provider":"fixture-adapter","service_date":day,"train_number":"123",
        "operator":"NS","service_type":"Intercity","schedule_received_at":day+"T11:59:00Z",
        "origin_index":0,"stops":stops,
        "departure":{"event_id":"fixture","status":"confirmed_departure",
                     "event_time":day+"T12:05:00Z","received_at":day+"T12:05:01Z"}})


def profile(req):
    p=feature_rows(req)
    return {"schema":SCHEMA,"source_kind":"historical_training_inputs_only",
            "bundle_sha256":"fixture-model","rows":len(p),"horizons":summarize(p)}


def test_feature_support_does_not_change_input_and_reports_fractional_values():
    req=request()
    reference=profile(req)
    audit=LiveFeatureAudit(reference,"fixture-model")
    audit.observe(req)
    req["departure"]["event_time"]="2026-11-28T12:04:30.000000+00:00"
    req["stops"][1]["station"]="BB"
    audit.observe(req)
    report=audit.summary()
    assert report["observed_requests"]==2
    assert req["departure"]["event_time"].endswith("04:30.000000+00:00")
    row=report["horizons"]["1"]["live_counts"]
    assert row["feature_rows"]==2
    assert row["route_support:1_to_9"]==1
    assert row["route_support:unseen"]==1
    assert row["operator_type_support:1_to_9"]==2
    assert row["station:unseen"]==1
    assert row["up_dep_delay:noninteger"]==1
    assert row["up_dep_delay:outside_training_range"]==1
    assert "BB" not in str(report) and "fixture-adapter" not in str(report)
    for h in ("2","3","5"):
        assert report["horizons"][h]["live_counts"]["route_support:1_to_9"]==2


def test_feature_profile_rejects_mismatched_fingerprint_or_corrupt_counts():
    req=request()
    reference=profile(req)
    with pytest.raises(ValueError,match="does not match"):
        LiveFeatureAudit(reference,"different-model")
    reference["horizons"]["1"]["operator_type_leg_support"][0]["rows"]=2
    with pytest.raises(ValueError,match="reconcile"):
        LiveFeatureAudit(reference,"fixture-model")
    assert [support_band(x) for x in (0,1,9,10,99,100)]==[
        "unseen","1_to_9","1_to_9","10_to_99","10_to_99","100_or_more"]


def test_fixed_windows_include_early_and_late_receipts_and_unobserved_period():
    w=CaptureWindows(900)
    c=Counter(frames=1,eligible_departure_reports=1)
    w.observe(10,c,0)
    c.update({"frames":1,"eligible_departure_reports":1,"reconciled_requests":1,
              "shadow:estimated":4})
    w.observe(300,c,10)
    r=w.summary(340)["windows"]
    assert r[0]["counts"]["frames"]==1
    assert r[0]["matched_fraction_of_eligible_departure_reports"]==0
    assert r[1]["counts"]["frames"]==1
    assert r[1]["counts"]["shadow:estimated"]==4
    assert r[1]["matched_fraction_of_eligible_departure_reports"]==1
    assert r[1]["observed_seconds"]==40
    assert r[2]["observed_seconds"]==0
    assert r[2]["matched_fraction_of_eligible_departure_reports"] is None
    with pytest.raises(ValueError,match="monotonic"):
        w.observe(299,c,10)
    with pytest.raises(ValueError,match="monotonic"):
        w.observe(900,c,10)
    with pytest.raises(ValueError,match="monotonic"):
        w.observe(301,Counter(),0)
