from collections import Counter
import gzip

import pytest

from railnet.capture_phases import CapturePhases,validate_phase_counts,validate_warmup
from railnet.infoplus_capture import Reconciler,collect
from test_infoplus import DAY,departure,schedule,SCHED_RECEIVED,DEPART_RECEIVED


def other_train(frames):
    return [frames[0],gzip.compress(gzip.decompress(frames[1]).replace(b">123<",b">456<"))]


def test_warmup_retains_timetable_and_origin_exclusions_but_never_emits():
    r=Reconciler()
    g=CapturePhases(r,600,300)
    # First service is matched during warm-up; its repeat must not be issued.
    assert g.ingest(schedule(),SCHED_RECEIVED,240) is None
    assert g.ingest(other_train(schedule()),DAY+"T12:04:01Z",241) is None
    assert g.ingest(departure(),DEPART_RECEIVED,299) is None
    assert g.ingest(departure(produced="12:05:13"),DAY+"T12:05:14Z",300) is None
    # Another departure first received in the active window may use its
    # existing schedule; there has been no cache reset or later lookahead.
    req=g.ingest(other_train(departure(produced="12:05:15")),DAY+"T12:05:16Z",302)
    assert req is not None and req["train_number"]=="456"
    assert req["schedule_received_at"]==DAY+"T12:04:01.000000+00:00"
    r.counts["recorded_origins"]+=1
    r.counts["forecast:estimated"]+=4
    phases=g.summary(600)
    capture={"capture_phases":phases,"counts":dict(r.counts)}
    assert validate_phase_counts(capture,300)==phases
    assert phases["warmup_counts"]["warmup_matched_not_recorded"]==1
    assert phases["warmup_counts"]["eligible_departure_reports"]==1
    assert phases["active_counts"]["eligible_departure_reports"]==2
    assert phases["active_counts"]["rejected:duplicate_origin"]==1
    assert phases["active_counts"]["recorded_origins"]==1
    assert phases["active_counts"]["forecast:estimated"]==4
    assert phases["full_duration_complete"]


def test_newer_invalid_schedule_overrides_warmed_schedule():
    r=Reconciler()
    g=CapturePhases(r,600,300)
    g.ingest(schedule(),SCHED_RECEIVED,299)
    g.ingest(schedule(produced="12:04:10",stopping="N"),DAY+"T12:04:11Z",300)
    assert g.ingest(departure(),DEPART_RECEIVED,361) is None
    assert g.summary(600)["active_counts"]["rejected:no_eligible_prior_schedule"]==1


def test_incomplete_warmup_and_legacy_counts_are_explicit():
    r=Reconciler()
    g=CapturePhases(r,600,300)
    g.ingest(schedule(),SCHED_RECEIVED,20)
    p=g.summary(60)
    assert not p["warmup_complete"] and not p["full_duration_complete"]
    assert p["active_counts"]=={} and p["active_observed_seconds"]==0
    assert validate_phase_counts({"counts":dict(r.counts),"capture_phases":p},300)==p
    assert validate_phase_counts({"counts":{}},0) is None
    with pytest.raises(ValueError,match="Missing registered"):
        validate_phase_counts({"counts":{}},300)
    with pytest.raises(ValueError,match="monotonic"):
        g.ingest(schedule(),SCHED_RECEIVED,10)


def test_no_warmup_is_backward_compatible_and_phase_corruption_rejected():
    r=Reconciler()
    g=CapturePhases(r,300,0)
    g.ingest(schedule(),SCHED_RECEIVED,0)
    assert g.ingest(departure(),DEPART_RECEIVED,12) is not None
    p=g.summary(300)
    assert p["warmup_counts"]=={}
    assert p["active_counts"]["reconciled_requests"]==1
    cap={"counts":dict(r.counts),"capture_phases":p}
    assert validate_phase_counts(cap,0)==p
    p["active_counts"]["frames"]+=1
    with pytest.raises(ValueError,match="counters do not reconcile"):
        validate_phase_counts(cap,0)


def test_only_fixed_bounded_warmup_is_supported_and_requires_registered_ledger():
    for duration,warm in ((300,300),(900,299),(600,True),(901,300),(0,0)):
        with pytest.raises(ValueError,match="Warm-up"):
            validate_warmup(duration,warm)
    with pytest.raises(ValueError,match="registered ledger"):
        collect(duration_seconds=600,warmup_seconds=300)
