from datetime import datetime
import gzip

import pytest

from railnet.infoplus import DVS,RIT,Rejected,unpack,dvs,rit,combine,duration_seconds
from railnet.infoplus_capture import Reconciler,collect
from railnet.prospective import feature_rows

DAY="2026-11-28"
SCHED_RECEIVED=DAY+"T12:04:00.000000+00:00"
DEPART_RECEIVED=DAY+"T12:05:12.000000+00:00"


def frame(envelope,product,body,produced):
    ns="urn:ns:cdm:reisinformatie:data:rit:5" if envelope==RIT else "urn:ndov:cdm:trein:reisinformatie:data:4"
    xml=f"""<PutReisInformatieBoodschapIn xmlns="{ns}">
    <{product} TimeStamp="{DAY}T{produced}Z">{body}</{product}>
    </PutReisInformatieBoodschapIn>"""
    return [envelope,gzip.compress(xml.encode())]


def departure(*,status="5",delay="PT5M",planned="12:00:00",actual="12:05:00",
              produced="12:05:05",change="",number="123",rit_id="123"):
    body=f"""<DynamischeVertrekStaat><RitId>{rit_id}</RitId><RitDatum>{DAY}</RitDatum>
    <RitStation><StationCode>UT</StationCode></RitStation>
    <Trein><TreinNummer>{number}</TreinNummer><TreinSoort Code="IC">Intercity</TreinSoort>
    <TreinStatus>{status}</TreinStatus><Vervoerder>NS</Vervoerder>
    <VertrekTijd InfoStatus="Gepland">{DAY}T{planned}Z</VertrekTijd>
    <VertrekTijd InfoStatus="Actueel">{DAY}T{actual}Z</VertrekTijd>
    <ExacteVertrekVertraging>{delay}</ExacteVertrekVertraging>{change}
    </Trein></DynamischeVertrekStaat>"""
    return frame(DVS,"ReisInformatieProductDVS",body,produced)


def schedule(*,produced="12:03:00",expires="12:30:00",change="",stopping="J",
             part="123",extra_part="",origin="12:00:00",future_delay="PT90M"):
    stops=[]
    for i,station in enumerate(("UT","ASD","HFD","LEDN","GVC","RTD")):
        arr=f'<AankomstTijd InfoStatus="Gepland">{DAY}T12:{i*10:02d}:00Z</AankomstTijd>' if i else ""
        dep=f'<VertrekTijd InfoStatus="Gepland">{DAY}T12:{i*10+1:02d}:00Z</VertrekTijd>' if 0<i<5 else (
            f'<VertrekTijd InfoStatus="Gepland">{DAY}T{origin}Z</VertrekTijd>' if not i else "")
        stops.append(f"""<LogischeRitDeelStation><Station><StationCode>{station}</StationCode></Station>
        <Stopt InfoStatus="Gepland">J</Stopt><Stopt InfoStatus="Actueel">{stopping if i==2 else 'J'}</Stopt>
        {arr}{dep}<ExacteAankomstVertraging>{future_delay}</ExacteAankomstVertraging>
        </LogischeRitDeelStation>""")
    body=f"""<RIPAdministratie><GeldigTot>{DAY}T{expires}Z</GeldigTot></RIPAdministratie>
    <RitInfo><TreinNummer>123</TreinNummer><TreinDatum>{DAY}</TreinDatum>
    <TreinSoort Code="IC">Intercity</TreinSoort><Vervoerder>NS</Vervoerder><Reisplanner>J</Reisplanner>
    <LogischeRit><LogischeRitNummer>123</LogischeRitNummer>
    <LogischeRitDeel><LogischeRitDeelNummer>{part}</LogischeRitDeelNummer>{''.join(stops)}
    </LogischeRitDeel>{extra_part}{change}</LogischeRit></RitInfo>"""
    return frame(RIT,"ReisInformatieProductRitInfo",body,produced)


def parse_dvs(frames,receipt=DEPART_RECEIVED):
    _,p,h=unpack(frames)
    return dvs(p,receipt,h)


def parse_rit(frames,receipt=SCHED_RECEIVED):
    _,p,h=unpack(frames)
    return rit(p,receipt,h)


def test_combines_only_explicit_departed_report_and_prior_schedule():
    d=parse_dvs(departure())
    s=parse_rit(schedule())
    req=combine(d,s,source_kind="synthetic")
    assert req["provider"]=="ndov-infoplus-raw"
    assert req["departure"]["event_time"]==DAY+"T12:05:00.000000+00:00"
    assert req["service_type"]=="Intercity"
    rows=feature_rows(req)
    assert rows.horizon.tolist()==[1,2,3,5]
    assert rows.up_dep_delay.tolist()==[5]*4
    assert rows.runtime.tolist()==[10,20,30,50]
    # Future actual delay values are never mapped to scheduled features.
    s2=parse_rit(schedule(future_delay="PT0S"))
    assert combine(d,s2,source_kind="synthetic")==req


@pytest.mark.parametrize("kwargs,reason",[
    ({"status":"2"},"not_departed"),({"status":"0"},"not_departed"),
    ({"delay":""},"invalid_ExacteVertrekVertraging"),
    ({"delay":"unknown"},"invalid_exact_delay"),
    ({"actual":"12:10:00"},"inconsistent_departed_time"),
    ({"produced":"12:06:00"},"stale_or_future_source_timestamp"),
    ({"number":"321"},"renumbered_service"),
    ({"change":"<Wijziging><WijzigingType>50</WijzigingType></Wijziging>"},"unsupported_modification"),
    ({"change":"<Wijziging><WijzigingType>32</WijzigingType></Wijziging>"},"unsupported_modification"),
    ({"change":"<NietInstappen>J</NietInstappen>"},"unsupported_service_flag")
])
def test_rejects_nonconfirmed_nonrealtime_and_inconsistent_departures(kwargs,reason):
    with pytest.raises(Rejected,match=reason):
        parse_dvs(departure(**kwargs))


@pytest.mark.parametrize("kwargs,reason",[
    ({"stopping":"N"},"changed_stop_pattern"),
    ({"expires":"12:03:30"},"expired_schedule"),
    ({"part":"999"},"multi_part_service"),
    ({"extra_part":"<LogischeRitDeel/>"},"multi_part_service"),
    ({"change":"<Wijziging><WijzigingType>33</WijzigingType></Wijziging>"},"unsupported_modification")
])
def test_rejects_ambiguous_or_expired_schedule(kwargs,reason):
    with pytest.raises(Rejected,match=reason):
        parse_rit(schedule(**kwargs))


def test_reconciliation_never_retries_origin_after_new_schedule():
    r=Reconciler(source_kind="synthetic")
    assert r.ingest(departure(),DEPART_RECEIVED) is None
    r.ingest(schedule(produced="12:05:13"),DAY+"T12:05:14Z")
    assert r.ingest(departure(produced="12:05:15"),DAY+"T12:05:16Z") is None
    assert r.counts["rejected:no_eligible_prior_schedule"]==1
    assert r.counts["rejected:duplicate_origin"]==1


def test_newer_invalid_schedule_clears_previous_and_older_cannot_restore():
    r=Reconciler(source_kind="synthetic")
    r.ingest(schedule(),SCHED_RECEIVED)
    r.ingest(schedule(produced="12:04:10",stopping="N"),DAY+"T12:04:11Z")
    r.ingest(schedule(),DAY+"T12:04:12Z")
    assert r.ingest(departure(),DEPART_RECEIVED) is None
    assert r.counts["rejected:changed_stop_pattern"]==1
    assert r.counts["rejected:older_schedule"]==1
    assert r.counts["rejected:no_eligible_prior_schedule"]==1


def test_conflicting_schedule_at_same_version_fails_closed():
    r=Reconciler()
    r.ingest(schedule(),SCHED_RECEIVED)
    r.ingest(schedule(origin="12:01:00"),DAY+"T12:04:01Z")
    r.ingest(schedule(),DAY+"T12:04:02Z")
    assert r.ingest(departure(),DEPART_RECEIVED) is None
    assert r.counts["rejected:conflicting_schedule_version"]==2


def test_gzip_frame_and_xml_limits():
    for frames in ([DVS,b"not-gzip"],[DVS], [b"unknown",b"x"],
                   [DVS,gzip.compress(b"<!DOCTYPE x><x/>")]):
        with pytest.raises(Rejected):
            unpack(frames)
    assert duration_seconds("PT2M30S")==150
    assert duration_seconds("-PT30S")==-30
    with pytest.raises(Rejected):
        duration_seconds("PT")
    with pytest.raises(ValueError):
        collect(duration_seconds=301)


def test_successful_ingest_counts_and_duplicate_schedule_keeps_first_receipt():
    r=Reconciler(source_kind="synthetic")
    s=schedule()
    r.ingest(s,SCHED_RECEIVED)
    r.ingest(s,DAY+"T12:04:10Z")
    req=r.ingest(departure(),DEPART_RECEIVED)
    assert req["schedule_received_at"]==SCHED_RECEIVED
    assert r.summary()["counts"]["reconciled_requests"]==1


def test_adapter_evidence_is_bound_to_matching_input():
    from copy import deepcopy
    from railnet.prediction_ledger import validate_evidence
    r=Reconciler()
    r.ingest(schedule(),SCHED_RECEIVED)
    req=r.ingest(departure(),DEPART_RECEIVED)
    evidence=r.last_evidence
    validate_evidence(req,evidence)
    assert len(evidence["dvs_sha256"])==len(evidence["rit_sha256"])==64
    bad=deepcopy(evidence)
    bad["rit_produced_at"]=DAY+"T12:06:00Z"
    with pytest.raises(ValueError,match="contradict"):
        validate_evidence(req,bad)
    bad=deepcopy(evidence)
    bad["dvs_sha256"]="invalid"
    with pytest.raises(ValueError,match="checksum"):
        validate_evidence(req,bad)
    r.ingest(departure(),DEPART_RECEIVED)
    assert r.last_evidence is None


def test_frozen_artifact_raw_feed_to_ledger():
    import os
    import sqlite3
    from railnet.prospective import FrozenPredictor
    from railnet.prediction_ledger import register,record,records
    path=os.environ.get("RAILNET_HISTORICAL_BUNDLE")
    if not path:
        pytest.skip("Optional fixed historical artifact contract test")
    predictor=FrozenPredictor(path,"historical")
    # Fabricated provider messages; not a genuine prospective cohort.
    r=Reconciler()
    r.ingest(schedule(),SCHED_RECEIVED)
    req=r.ingest(departure(),DEPART_RECEIVED)
    with sqlite3.connect(":memory:") as conn:
        register(conn,predictor,"ndov-infoplus-raw","fixture",DAY+"T12:00Z",
                 DAY+"T13:00Z",clock=lambda:datetime.fromisoformat(DAY+"T11:59:00+00:00"))
        out=record(conn,predictor,"fixture",req,evidence=r.last_evidence,
                   clock=lambda:datetime.fromisoformat(DAY+"T12:05:13+00:00"))
        assert out["adapter_evidence"]==r.last_evidence
        assert list(records(conn,"fixture"))==[out]
        assert all(p["status"]=="estimated" for p in out["prediction"]["forecasts"])
        assert all(p["model"]=="timetable_catboost" for p in out["prediction"]["forecasts"])


def test_product_namespace_is_specific_to_the_published_envelope():
    from railnet.infoplus import PRODUCT_NAMESPACES
    for envelope,frames in ((DVS,departure()),(RIT,schedule())):
        raw=gzip.decompress(frames[1])
        assert PRODUCT_NAMESPACES[envelope].encode() in raw
        bad=raw.replace(PRODUCT_NAMESPACES[envelope].encode(),b"urn:unrecognized:namespace")
        with pytest.raises(Rejected,match="namespace"):
            unpack([envelope,gzip.compress(bad)])


def test_foreign_namespace_cannot_supply_required_delay_or_schedule_fields():
    frames=departure()
    raw=gzip.decompress(frames[1]).replace(
        b"<ExacteVertrekVertraging>",b'<ExacteVertrekVertraging xmlns="urn:untrusted">')
    with pytest.raises(Rejected,match="mixed_product_namespace"):
        parse_dvs([DVS,gzip.compress(raw)])
    frames=schedule()
    raw=gzip.decompress(frames[1]).replace(b"<RitInfo>",b'<RitInfo xmlns="urn:untrusted">')
    with pytest.raises(Rejected,match="mixed_product_namespace"):
        parse_rit([RIT,gzip.compress(raw)])


def test_subscriber_lock_prevents_overlapping_local_runs(tmp_path):
    from railnet.infoplus_capture import subscriber_lock
    p=tmp_path/"data"/"subscriber.lock"
    with subscriber_lock(p):
        assert p.is_file()
        with pytest.raises(ValueError,match="subscriber lock"):
            with subscriber_lock(p):
                pytest.fail("Second subscriber acquired lock")
        assert p.is_file()
    assert not p.exists()
    with pytest.raises(RuntimeError):
        with subscriber_lock(p):
            raise RuntimeError("fixture failure")
    assert not p.exists()


def with_stop_flag(frames,station,xml):
    raw=gzip.decompress(frames[1])
    start=raw.index(("<StationCode>"+station+"</StationCode>").encode())
    end=raw.index(b"</LogischeRitDeelStation>",start)
    return [frames[0],gzip.compress(raw[:end]+xml.encode()+raw[end:])]


def test_terminal_no_boarding_does_not_invalidate_arrival_only_schedule():
    valid=with_stop_flag(schedule(),"RTD","<NietInstappen>J</NietInstappen>")
    d=parse_dvs(departure())
    assert combine(d,parse_rit(valid))==combine(d,parse_rit(schedule()))
    for station in ("UT","HFD"):
        with pytest.raises(Rejected,match="unsupported_service_flag"):
            parse_rit(with_stop_flag(schedule(),station,"<NietInstappen>J</NietInstappen>"))
    for flag in ("<RangeerBeweging>J</RangeerBeweging>","<NietInstappen>unknown</NietInstappen>",
                 "<SpeciaalKaartje>J</SpeciaalKaartje>"):
        with pytest.raises(Rejected,match="unsupported_service_flag"):
            parse_rit(with_stop_flag(schedule(),"RTD",flag))
    raw=gzip.decompress(valid[1]).replace(
        b"<NietInstappen>J</NietInstappen>",b'<VertrekTijd InfoStatus="Gepland">2026-11-28T12:51:00Z</VertrekTijd><NietInstappen>J</NietInstappen>')
    with pytest.raises(Rejected,match="unsupported_service_flag"):
        parse_rit([RIT,gzip.compress(raw)])


def test_audit_separates_missing_and_ineligible_schedule_and_bounds_values():
    r=Reconciler()
    r.ingest(departure(),DEPART_RECEIVED)
    summary=r.summary()
    assert summary["audit"]["matching"]["no_prior_message"]==1
    assert summary["audit"]["rejections_by_envelope"]["DVS:no_eligible_prior_schedule"]==1
    r=Reconciler()
    r.ingest(with_stop_flag(schedule(),"HFD","<NietInstappen>J</NietInstappen>"),SCHED_RECEIVED)
    r.ingest(departure(),DEPART_RECEIVED)
    summary=r.summary()
    assert summary["audit"]["matching"]["prior_schedule_ineligible"]==1
    assert summary["audit"]["flag_occurrences"]["RIT:NietInstappen:stop_with_departure:J"]==1
    assert summary["audit"]["rejections_by_envelope"]["RIT:unsupported_service_flag"]==1
    raw=gzip.decompress(schedule()[1]).replace(b"<Vervoerder>NS</Vervoerder>",b"<Vervoerder>untrusted-label</Vervoerder>")
    r.ingest([RIT,gzip.compress(raw)],SCHED_RECEIVED)
    assert r.audit.categories["RIT:operator=other:type=IC"]==1
    assert "untrusted-label" not in str(r.summary())


def test_end_state_overlap_does_not_reissue_a_forecast():
    r=Reconciler()
    assert r.ingest(departure(),DEPART_RECEIVED) is None
    r.ingest(schedule(produced="12:05:13"),DAY+"T12:05:14Z")
    assert r.summary()["end_of_capture_origin_cache_overlap"]["with_eligible_schedule_key"]==1
    assert r.counts["reconciled_requests"]==0


def test_shadow_inference_counts_only_and_checks_completion_time():
    from collections import Counter
    from railnet.infoplus_capture import shadow_infer
    class Predictor:
        def predict(self,req,*,decision_time):
            return {"forecasts":[
                {"horizon":1,"status":"estimated","predicted_arrival":DAY+"T12:05:13Z"},
                {"horizon":2,"status":"estimated","predicted_arrival":DAY+"T12:30Z"},
                {"horizon":3,"status":"unavailable_horizon"}]}
    counts=Counter()
    shadow_infer(Predictor(),{},counts,clock=lambda:datetime.fromisoformat(DAY+"T12:05:14+00:00"))
    assert counts["shadow_attempts"]==1 and counts["shadow_successful_calls"]==1
    assert counts["shadow:noncausal_at_completion"]==1
    assert counts["shadow:h2:estimated"]==1 and counts["shadow:h3:unavailable_horizon"]==1
    assert "12:30" not in str(counts)
    class RejectedPredictor:
        def predict(self,req,*,decision_time):
            raise ValueError("fixture")
    shadow_infer(RejectedPredictor(),{},counts)
    assert counts["shadow_rejected"]==1


def test_frozen_artifact_shadow_inference():
    import os
    from collections import Counter
    from railnet.prospective import FrozenPredictor
    from railnet.infoplus_capture import shadow_infer
    path=os.environ.get("RAILNET_HISTORICAL_BUNDLE")
    if not path:
        pytest.skip("Optional fixed historical artifact")
    r=Reconciler()
    r.ingest(with_stop_flag(schedule(),"RTD","<NietInstappen>J</NietInstappen>"),SCHED_RECEIVED)
    req=r.ingest(departure(),DEPART_RECEIVED)
    counts=Counter()
    shadow_infer(FrozenPredictor(path,"historical"),req,counts,
                 clock=lambda:datetime.fromisoformat(DAY+"T12:05:13+00:00"))
    assert counts["shadow:estimated"]==4


def test_single_letter_station_supported_through_live_reconciliation():
    from railnet.live_evaluation import identity
    def rename(frames):
        xml=gzip.decompress(frames[1]).replace(
            b"<StationCode>UT</StationCode>",b"<StationCode>G</StationCode>").replace(
            b"<StationCode>ASD</StationCode>",b"<StationCode>O</StationCode>")
        return [frames[0],gzip.compress(xml)]
    r=Reconciler()
    r.ingest(rename(schedule()),SCHED_RECEIVED)
    req=r.ingest(rename(departure()),DEPART_RECEIVED)
    assert req is not None
    assert req["stops"][req["origin_index"]]["station"]=="G"
    rows=feature_rows(req)
    assert rows.loc[rows.horizon.eq(1),"leg"].iloc[0]=="G>O"
    assert identity("O","123","NS",req["stops"][1]["arrival"])[0]=="O"
