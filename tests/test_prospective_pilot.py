from datetime import datetime,timedelta,timezone
import json
import sqlite3

import pytest

from railnet.prediction_ledger import get_cohort
from railnet.prospective import digest,stamp
from railnet.prospective_pilot import run,COHORT_ID


class Clock:
    def __init__(self):
        self.now=datetime(2026,11,28,12,0,tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def sleep(self,seconds):
        self.now+=timedelta(seconds=seconds)


class Predictor:
    manifest={"source_kind":"historical"}
    bundle_sha256="fixture-model"


def test_one_shot_pilot_registers_before_capture_and_keeps_cold_start(tmp_path):
    clock=Clock()
    calls=[]
    directory=tmp_path/"pilot"
    lock=tmp_path/"subscriber.lock"
    def collector(*,duration_seconds,max_messages,conn,predictor,cohort_id):
        cohort=get_cohort(conn,cohort_id)
        now=stamp(clock().isoformat())
        assert cohort["registered_at"]<cohort["start"]<=now<cohort["end"]
        assert cohort["bundle_sha256"]==predictor.bundle_sha256
        assert (duration_seconds,max_messages)==(600,30000)
        assert lock.exists()
        assert (directory/"plan.json").is_file()
        calls.append(cohort_id)
        clock.sleep(600)
        return {"counts":{"frames":25,"reconciled_requests":0}}
    result=run(directory,Predictor(),lock_path=lock,clock=clock,
               sleeper=clock.sleep,collector=collector)
    assert calls==[COHORT_ID]
    assert result["status"]=="no_recorded_origins"
    assert result["verified_recorded_origins"]==0 and result["ledger_count_matches_capture"]
    assert result["plan_sha256"]==digest(json.loads((directory/"plan.json").read_text()))
    assert json.loads((directory/"capture-summary.json").read_text())==result
    assert not lock.exists()
    with sqlite3.connect(directory/"predictions.sqlite") as conn:
        assert get_cohort(conn,COHORT_ID)==result["cohort"]
    with pytest.raises(FileExistsError):
        run(directory,Predictor(),lock_path=lock,clock=clock,
            sleeper=clock.sleep,collector=collector)
    assert calls==[COHORT_ID]


def test_failed_capture_preserves_plan_and_failure_status_without_retry(tmp_path):
    clock=Clock()
    directory=tmp_path/"failure"
    calls=[]
    def collector(**kwargs):
        calls.append(1)
        raise RuntimeError("untrusted detail")
    with pytest.raises(RuntimeError,match="untrusted detail"):
        run(directory,Predictor(),lock_path=tmp_path/"lock",clock=clock,
            sleeper=clock.sleep,collector=collector)
    report=json.loads((directory/"capture-summary.json").read_text())
    assert calls==[1]
    assert report["status"]=="failed" and report["failure_type"]=="RuntimeError"
    assert "untrusted detail" not in str(report)
    assert (directory/"plan.json").is_file()
    assert not (tmp_path/"lock").exists()


def test_missed_start_does_not_extend_capture_period(tmp_path):
    clock=Clock()
    directory=tmp_path/"missed"
    def oversleep(seconds):
        clock.sleep(seconds+20)
    def collector(**kwargs):
        pytest.fail("Must not start a capture that would exceed the registered period")
    with pytest.raises(ValueError,match="registered window"):
        run(directory,Predictor(),lock_path=tmp_path/"lock",clock=clock,
            sleeper=oversleep,collector=collector)
    assert json.loads((directory/"capture-summary.json").read_text())["status"]=="failed"


def test_pilot_rejects_bad_bounds_and_synthetic_bundle_before_storage(tmp_path):
    clock=Clock()
    directory=tmp_path/"invalid"
    for opts in ({"duration_seconds":901},{"max_messages":True}):
        with pytest.raises(ValueError,match="bounds"):
            run(directory,Predictor(),**opts)
        assert not directory.exists()
    p=Predictor()
    p.manifest={"source_kind":"synthetic"}
    with pytest.raises(ValueError,match="historical"):
        run(directory,p)
    assert not directory.exists()


def test_interrupted_capture_preserves_partial_ledger_and_releases_lock(tmp_path):
    clock=Clock()
    directory=tmp_path/"interrupted"
    def collector(**kwargs):
        raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run(directory,Predictor(),lock_path=tmp_path/"lock",clock=clock,
            sleeper=clock.sleep,collector=collector)
    report=json.loads((directory/"capture-summary.json").read_text())
    assert report["status"]=="failed" and report["failure_type"]=="KeyboardInterrupt"
    assert (directory/"predictions.sqlite").is_file()
    assert not (tmp_path/"lock").exists()


def test_capture_rejects_duration_beyond_registered_end_before_network():
    from railnet.infoplus_capture import collect
    from railnet.infoplus import PROVIDER
    from railnet.ns_snapshots import utc_now
    from railnet.prediction_ledger import register
    now=utc_now()
    start=(now-timedelta(seconds=10)).isoformat()
    end=(now+timedelta(seconds=30)).isoformat()
    with sqlite3.connect(":memory:") as conn:
        register(conn,Predictor(),PROVIDER,COHORT_ID,start,end,
                 clock=lambda:now-timedelta(seconds=20))
        with pytest.raises(ValueError,match="does not fit"):
            collect(duration_seconds=60,conn=conn,predictor=Predictor(),cohort_id=COHORT_ID)


def test_warmup_protocol_is_declared_before_opening_connection(tmp_path):
    from railnet.capture_phases import CapturePhases
    from railnet.infoplus_capture import Reconciler
    from test_infoplus import schedule,departure,SCHED_RECEIVED,DEPART_RECEIVED
    clock=Clock()
    directory=tmp_path/"warm-pilot"
    calls=[]
    def collector(*,duration_seconds,max_messages,conn,predictor,cohort_id,warmup_seconds):
        plan=json.loads((directory/"plan.json").read_text())
        assert plan["warmup_seconds"]==warmup_seconds==300
        assert plan["duration_seconds"]==duration_seconds==600
        assert plan["cohort"]==get_cohort(conn,cohort_id)
        calls.append(1)
        r=Reconciler()
        gate=CapturePhases(r,duration_seconds,warmup_seconds)
        gate.ingest(schedule(),SCHED_RECEIVED,240)
        gate.ingest(departure(),DEPART_RECEIVED,299)
        gate.ingest(departure(),DEPART_RECEIVED,300)
        clock.sleep(600)
        return {"counts":dict(r.counts),"capture_phases":gate.summary(600)}
    result=run(directory,Predictor(),duration_seconds=600,warmup_seconds=300,
               lock_path=tmp_path/"lock",clock=clock,sleeper=clock.sleep,collector=collector)
    assert calls==[1]
    assert result["status"]=="no_recorded_origins"
    assert result["verified_recorded_origins"]==0
    assert result["capture"]["capture_phases"]["warmup_counts"]["warmup_matched_not_recorded"]==1


def test_bad_warmup_fails_before_creating_storage(tmp_path):
    directory=tmp_path/"bad"
    with pytest.raises(ValueError,match="Warm-up"):
        run(directory,Predictor(),duration_seconds=300,warmup_seconds=300)
    assert not directory.exists()
