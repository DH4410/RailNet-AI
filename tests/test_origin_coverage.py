from copy import deepcopy
import pytest

from railnet.capture_phases import CapturePhases
from railnet.infoplus_capture import Reconciler
from railnet.origin_coverage import build_origin_coverage,verify_origin_coverage
from test_infoplus import DAY,departure,schedule,SCHED_RECEIVED,DEPART_RECEIVED
from test_capture_phases import other_train


def capture(mode="unverified_adapter_cohort"):
    r=Reconciler()
    g=CapturePhases(r,600,300)
    g.ingest(schedule(),SCHED_RECEIVED,240)
    g.ingest(other_train(schedule()),DAY+"T12:04:01Z",241)
    g.ingest(departure(),DEPART_RECEIVED,299)
    g.ingest(departure(),DEPART_RECEIVED,300)
    g.ingest(other_train(departure()),DEPART_RECEIVED,301)
    g.ingest(other_train(departure()),DEPART_RECEIVED,302)
    if mode=="unverified_adapter_cohort":
        r.counts["recorded_origins"]=1
    return {"mode":mode,"counts":dict(r.counts),
            "origin_cache_entries":len(r.seen),"capture_phases":g.summary(600)}


def test_full_session_and_active_distinct_denominators():
    r=capture()
    out=build_origin_coverage(r)
    assert out["full_session"]["eligible_receipts"]==4
    assert out["full_session"]["distinct_origins"]==2
    assert out["full_session"]["recorded_fraction_of_distinct_origins"]==.5
    assert out["warmup"]["matched_origins"]==1
    assert out["active"]["duplicate_receipts"]==2
    assert out["active"]["recorded_fraction_of_distinct_origins"]==1
    r["origin_coverage"]=out
    assert verify_origin_coverage(r)==out
    r["origin_coverage"]["full_session"]["distinct_origins"]=3
    with pytest.raises(ValueError,match="differs"):
        verify_origin_coverage(r)


def test_diagnostic_modes_do_not_report_ledger_rates():
    r=capture("shadow_diagnostic")
    out=build_origin_coverage(r)
    assert out["active"]["recorded_fraction_of_distinct_origins"] is None
    assert out["active"]["matched_fraction_of_distinct_origins"]==1
    r["origin_cache_entries"]=1
    assert build_origin_coverage(r)["status"]=="unavailable_origin_cache_loss"
    assert verify_origin_coverage(r) is None
