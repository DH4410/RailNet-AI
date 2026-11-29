from datetime import datetime,timedelta,timezone
import base64
import json
import sqlite3

import pytest

pytest.importorskip("cryptography")
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from railnet.pilot_seal import seal,unseal,verify_pilot
from railnet.prediction_ledger import record
from railnet.prospective import digest,origin_key,stamp
from railnet.prospective_pilot import run


class Clock:
    def __init__(self):
        self.now=datetime(2026,11,28,12,0,tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def sleep(self,seconds):
        self.now+=timedelta(seconds=seconds)


class Predictor:
    manifest={"source_kind":"historical"}
    bundle_sha256="fixture-bundle"

    def predict(self,req,*,decision_time):
        return {"schema":"railnet-point-in-time-prediction-1",
                "source_kind":req["source_kind"],"bundle_sha256":self.bundle_sha256,
                "decision_time":stamp(decision_time),"input_sha256":digest(req),
                "origin_key":list(origin_key(req)),"forecasts":[
                    {"horizon":h,"model":"timetable_catboost","status":"unavailable_horizon"}
                    for h in (1,2,3,5)]}


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    directory=tmp_path_factory.mktemp("keys")
    paths=[]
    for i in range(2):
        private=rsa.generate_private_key(public_exponent=65537,key_size=3072)
        secret=directory/f"private-{i}.pem"
        public=directory/f"public-{i}.pem"
        secret.write_bytes(private.private_bytes(serialization.Encoding.PEM,
                          serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        public.write_bytes(private.public_key().public_bytes(serialization.Encoding.PEM,
                          serialization.PublicFormat.SubjectPublicKeyInfo))
        paths.append((secret,public))
    return paths


def pilot(tmp_path):
    clock=Clock()
    directory=tmp_path/"pilot"
    def collector(*,duration_seconds,max_messages,conn,predictor,cohort_id):
        now=stamp(clock().isoformat())
        req={"schema":"railnet-observed-service-1","source_kind":"external_adapter",
             "provider":"ndov-infoplus-raw","service_date":"2026-11-28",
             "train_number":"123456","operator":"NS","service_type":"Intercity",
             "schedule_received_at":now,"origin_index":0,"stops":[
                 {"station":"UT","arrival":None,"departure":"2026-11-28T12:00:00Z"},
                 {"station":"ASD","arrival":"2026-11-28T12:25:00Z","departure":None}],
             "departure":{"event_id":"fixture-event","status":"confirmed_departure",
                          "event_time":now,"received_at":now}}
        record(conn,predictor,cohort_id,req,clock=clock)
        clock.sleep(duration_seconds)
        return {"counts":{"frames":2,"recorded_origins":1}}
    report=run(directory,Predictor(),duration_seconds=1,max_messages=2,
               lock_path=tmp_path/"lock",clock=clock,sleeper=clock.sleep,collector=collector)
    assert report["status"]=="recorded"
    return directory


def test_sealed_pilot_round_trip_and_wrong_key_rejection(tmp_path,keys):
    directory=pilot(tmp_path)
    secret,public=keys[0]
    package=tmp_path/"sealed.json"
    audit=seal(directory,public,package)
    assert audit["recorded_origins"]==1
    assert "fixture-event" not in package.read_text()
    assert "123456" not in json.loads(package.read_text())["schema"]
    recovered=tmp_path/"recovered"
    result=unseal(package,secret,recovered)
    assert result["record_digest"]==audit["record_digest"]
    assert result["receiver_sha256"]==audit["receiver_sha256"]
    for name in ("plan.json","capture-summary.json","predictions.sqlite"):
        assert (directory/name).read_bytes()==(recovered/name).read_bytes()
    with pytest.raises(ValueError,match="receiver key"):
        unseal(package,keys[1][0],tmp_path/"wrong")
    assert not (tmp_path/"wrong").exists()
    with pytest.raises(FileExistsError):
        unseal(package,secret,recovered)


def test_tampering_fails_authentication_before_creating_output(tmp_path,keys):
    directory=pilot(tmp_path)
    secret,public=keys[0]
    package=tmp_path/"sealed.json"
    seal(directory,public,package)
    obj=json.loads(package.read_text())
    payload=bytearray(base64.b64decode(obj["ciphertext"]))
    payload[-1]^=1
    obj["ciphertext"]=base64.b64encode(payload).decode("ascii")
    package.write_text(json.dumps(obj))
    with pytest.raises(InvalidTag):
        unseal(package,secret,tmp_path/"corrupt")
    assert not (tmp_path/"corrupt").exists()


def test_reject_inconsistent_plan_summary_and_extra_cohort(tmp_path,keys):
    directory=pilot(tmp_path)
    summary=directory/"capture-summary.json"
    obj=json.loads(summary.read_text())
    obj["verified_recorded_origins"]=2
    summary.write_text(json.dumps(obj))
    with pytest.raises(ValueError,match="ledger count"):
        seal(directory,keys[0][1],tmp_path/"never.json")
    assert not (tmp_path/"never.json").exists()


def test_refuse_open_database_sidecar(tmp_path,keys):
    directory=pilot(tmp_path)
    (directory/"predictions.sqlite-wal").write_bytes(b"fixture")
    with pytest.raises(ValueError,match="Close"):
        verify_pilot(directory)


def test_frozen_model_sealed_pilot_to_later_outcomes(tmp_path,keys):
    """Fabricated feed and archive records; never a live-accuracy measurement."""
    import csv
    import gzip
    import os
    from railnet.prospective import FrozenPredictor
    from railnet.prospective_evaluation import FIELDS
    from railnet.pilot_evaluation import evaluate_pilot,month_days

    path=os.environ.get("RAILNET_HISTORICAL_BUNDLE")
    if not path:
        pytest.skip("Optional fixed historical artifact")
    predictor=FrozenPredictor(path,"historical")
    clock=Clock()
    directory=tmp_path/"real-model-fixture"
    def collector(*,duration_seconds,max_messages,conn,predictor,cohort_id):
        now=stamp(clock().isoformat())
        req={"schema":"railnet-observed-service-1","source_kind":"external_adapter",
             "provider":"ndov-infoplus-raw","service_date":"2026-11-28",
             "train_number":"123456","operator":"NS","service_type":"Intercity",
             "schedule_received_at":now,"origin_index":0,"stops":[
                 {"station":"UT","arrival":None,"departure":"2026-11-28T11:55:00Z"},
                 {"station":"ASD","arrival":"2026-11-28T12:25:00Z","departure":None}],
             "departure":{"event_id":"fixture-event","status":"confirmed_departure",
                          "event_time":now,"received_at":now}}
        result=record(conn,predictor,cohort_id,req,clock=clock)
        assert result["prediction"]["forecasts"][0]["status"]=="estimated"
        clock.sleep(duration_seconds)
        return {"counts":{"frames":2,"eligible_departure_reports":1,"reconciled_requests":1,
                          "recorded_origins":1,"forecast:estimated":1}}
    report=run(directory,predictor,duration_seconds=1,max_messages=2,
               lock_path=tmp_path/"lock",clock=clock,sleeper=clock.sleep,collector=collector)
    assert report["verified_recorded_origins"]==1
    package=tmp_path/"fixture-sealed.json"
    seal(directory,keys[0][1],package)
    recovered=tmp_path/"recovered"
    unseal(package,keys[0][0],recovered)

    archive=tmp_path/"services-2026-11.csv.gz"
    def row(day,station,stop,train="123456",**fields):
        return dict.fromkeys(FIELDS,"")|{"Service:RDT-ID":"fixture-"+day,
            "Service:Date":day,"Service:Company":"NS","Service:Train number":train,
            "Stop:RDT-ID":stop,"Stop:Station code":station}|fields
    with gzip.open(archive,"wt",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=FIELDS)
        writer.writeheader()
        for day in sorted(month_days("2026-11")-{"2026-11-28"}):
            writer.writerow(row(day,"UT","other-"+day,train="999"))
        writer.writerow(row("2026-11-28","UT","origin",**{
            "Stop:Departure time":"2026-11-28T11:55:00Z",
            "Stop:Departure delay":"5","Stop:Departure cancelled":"false"}))
        writer.writerow(row("2026-11-28","ASD","target",**{
            "Stop:Arrival time":"2026-11-28T12:25:00Z",
            "Stop:Arrival delay":"4","Stop:Arrival cancelled":"false"}))
    result=evaluate_pilot(recovered,[archive],evaluated_at="2026-12-01T12:00:00Z")
    assert result["complete_calendar_checked"]
    assert result["capture_funnel"]["recorded_origins"]==1
    assert result["capture_funnel"]["estimated_horizons"]==1
    assert result["capture_funnel"]["scored_horizons"]==1
    assert result["evaluation"]["results"]["1"]["scores"]["rows"]==1
    assert result["evaluation"]["results"]["1"]["scores"]["model_mae_minutes"]>=0
    assert result["evaluation"]["results"]["1"]["monthly_review"]["2026-11"]["status"]=="insufficient_support"

    # The automatic evaluator must derive the same month and never make
    # a request before the month ends. This fixture uses a local archive.
    from railnet.pilot_outcomes import evaluate_with_fetch
    with pytest.raises(ValueError,match="months have ended"):
        evaluate_with_fetch(recovered,tmp_path/"premature",
                            now="2026-11-29T12:00:00Z",opener=object())
    assert not (tmp_path/"premature").exists()
    fetched=evaluate_with_fetch(recovered,tmp_path,
                               now="2026-12-01T12:00:00Z",opener=object())
    assert fetched["evaluation"]==result["evaluation"]
    assert fetched["capture_funnel"]==result["capture_funnel"]
    assert fetched["archive_retrieval"]["sources"][0]["source"]=="existing_local_cache"



def test_warmup_metadata_cannot_claim_early_record_as_active(tmp_path):
    directory=pilot(tmp_path)
    plan_path=directory/"plan.json"
    summary_path=directory/"capture-summary.json"
    plan=json.loads(plan_path.read_text())
    summary=json.loads(summary_path.read_text())
    plan["warmup_seconds"]=300
    plan["duration_seconds"]=600
    summary["plan_sha256"]=digest(plan)
    plan_path.write_text(json.dumps(plan))
    summary_path.write_text(json.dumps(summary))
    with pytest.raises(ValueError,match="during registered warm-up"):
        verify_pilot(directory)


def test_warmed_frozen_pilot_preserves_only_active_forecasts(tmp_path,keys):
    """Fabricated messages, native historical model, no real outcomes/network."""
    import os
    from railnet.capture_phases import CapturePhases
    from railnet.infoplus_capture import Reconciler
    from railnet.prospective import FrozenPredictor,seconds
    from test_infoplus import DAY,departure,schedule,SCHED_RECEIVED,DEPART_RECEIVED
    from test_capture_phases import other_train

    path=os.environ.get("RAILNET_HISTORICAL_BUNDLE")
    if not path:
        pytest.skip("Optional fixed historical artifact")
    predictor=FrozenPredictor(path,"historical")
    clock=Clock()
    directory=tmp_path/"warmed"
    def collector(*,duration_seconds,max_messages,conn,predictor,cohort_id,warmup_seconds):
        start=clock()
        r=Reconciler()
        phases=CapturePhases(r,duration_seconds,warmup_seconds)
        def receive(frames,receipt):
            clock.now=datetime.fromisoformat(stamp(receipt))
            return phases.ingest(frames,receipt,(clock.now-start).total_seconds())
        receive(schedule(),SCHED_RECEIVED)
        receive(other_train(schedule()),DAY+"T12:04:01Z")
        assert receive(departure(delay="PT4M58S",actual="12:04:58",produced="12:04:59"),
                       DAY+"T12:04:59Z") is None
        assert receive(departure(delay="PT4M58S",actual="12:04:58",produced="12:05:10"),
                       DAY+"T12:05:11Z") is None
        req=receive(other_train(departure()),DEPART_RECEIVED)
        assert req["train_number"]=="456"
        value=record(conn,predictor,cohort_id,req,clock=clock,evidence=r.last_evidence)
        r.counts["recorded_origins"]+=1
        for row in value["prediction"]["forecasts"]:
            r.counts["forecast:"+row["status"]]+=1
        assert r.counts["forecast:estimated"]==4
        clock.now=start+timedelta(seconds=duration_seconds)
        return {"counts":dict(r.counts),"capture_phases":phases.summary(duration_seconds)}
    report=run(directory,predictor,duration_seconds=600,warmup_seconds=300,
               lock_path=tmp_path/"lock",clock=clock,sleeper=clock.sleep,collector=collector)
    assert report["verified_recorded_origins"]==1
    assert report["capture"]["capture_phases"]["warmup_counts"]["warmup_matched_not_recorded"]==1
    package=tmp_path/"warmed.json"
    original=seal(directory,keys[0][1],package)
    restored=unseal(package,keys[0][0],tmp_path/"restored")
    assert original["record_digest"]==restored["record_digest"]
    assert restored["recorded_origins"]==1
