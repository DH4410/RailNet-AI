from datetime import datetime, timezone
from io import BytesIO
import json
import sqlite3
from urllib.error import HTTPError

import pytest

from railnet.ns_snapshots import (
    FeedError, MAX_BYTES, NoRedirect, as_of, fetch, normalize, store, utc_stamp
)


def payload():
    return {"payload":{"source":"DVS","departures":[
        {"product":{"number":"123","operatorName":"NS","categoryCode":"IC"},
         "trainCategory":"Intercity","direction":"Utrecht Centraal",
         "plannedDateTime":"2026-11-28T14:00:00+01:00",
         "actualDateTime":"2026-11-28T14:04:30+01:00",
         "cancelled":False,"departureStatus":"ON_STATION",
         "plannedTrack":"3","actualTrack":"4"},
        {"product":{"number":"456"},
         "plannedDateTime":"2026-11-28T14:10:00+0100","cancelled":True},
        {"product":{"number":"789"},
         "plannedDateTime":"2026-11-28T14:20:00+0100"},
        {"product":{"number":"bad"},"plannedDateTime":"2026-11-28T14:00:00"}
    ]}}


def snap(received="2026-11-28T12:55:10Z"):
    return normalize(payload(),"ut","2026-11-28T12:55:00Z",received)


def test_normalization_preserves_unknowns_and_estimate_semantics():
    p=snap()
    assert p["station"]=="UT"
    assert p["source_row_count"]==4 and p["rejected_row_count"]==1
    a,b,c=p["departures"]
    assert a["provider_reported_delay_minutes"]==4.5
    assert a["scheduled_departure_utc"]=="2026-11-28T13:00:00.000000+00:00"
    assert a["provider_reported_departure_utc"]=="2026-11-28T13:04:30.000000+00:00"
    assert b["provider_cancelled"] is True
    assert b["provider_reported_delay_minutes"] is None
    assert c["provider_cancelled"] is None
    assert c["provider_reported_departure_utc"] is None
    assert all(r["is_confirmed_departure"] is False for r in p["departures"])


def test_invalid_schema_timestamps_and_station():
    with pytest.raises(FeedError):
        normalize({"payload":{}},"UT","2026-11-28T12:00Z","2026-11-28T12:01Z")
    with pytest.raises(ValueError):
        normalize(payload(),"../x","2026-11-28T12:00Z","2026-11-28T12:01Z")
    with pytest.raises(ValueError):
        normalize(payload(),None,"2026-11-28T12:00Z","2026-11-28T12:01Z")
    with pytest.raises(ValueError):
        snap("2026-11-28T12:54:59Z")
    with pytest.raises(ValueError):
        utc_stamp("2026-11-28T12:00:00")


def test_storage_and_as_of_never_use_future_or_stale_snapshot():
    with sqlite3.connect(":memory:") as conn:
        old=snap()
        new=snap("2026-11-28T12:56:10Z")
        a=store(conn,old)
        assert store(conn,old)==a
        b=store(conn,new)
        assert a!=b
        assert conn.execute("select count(*) from board_snapshots").fetchone()[0]==2
        assert as_of(conn,"UT","2026-11-28T12:55:09Z")["status"]=="no_prior_snapshot"
        assert as_of(conn,"UT","2026-11-28T12:56:09Z")["snapshot_id"]==a
        assert as_of(conn,"UT","2026-11-28T12:56:10Z")["snapshot_id"]==b
        assert as_of(conn,"UT","2026-11-28T12:58:10Z")["status"]=="available"
        assert as_of(conn,"UT","2026-11-28T12:58:11Z")["status"]=="stale_snapshot"
        with pytest.raises(ValueError):
            as_of(conn,"UT","2026-11-28T12:58:11Z",float("nan"))
        assert as_of(conn,"HFD","2026-11-28T12:56:10Z")["status"]=="no_prior_snapshot"
        old["departures"][0]["is_confirmed_departure"]=True
        with pytest.raises(ValueError,match="confirmed"):
            store(conn,old)


def test_all_rejected_rows_are_unusable_not_an_empty_board():
    with sqlite3.connect(":memory:") as conn:
        p=normalize({"payload":{"departures":[{}]}},"UT","2026-11-28T12:55:00Z","2026-11-28T12:55:01Z")
        store(conn,p)
        assert as_of(conn,"UT","2026-11-28T12:55:02Z")["status"]=="unusable_snapshot"
        p=normalize({"payload":{"departures":[]}},"UT","2026-11-28T12:56:00Z","2026-11-28T12:56:01Z")
        store(conn,p)
        assert as_of(conn,"UT","2026-11-28T12:56:02Z")["status"]=="available"


class FakeTransport:
    def __init__(self,body=None,error=None):
        self.body=body
        self.error=error
        self.requests=[]
    def open(self,request,timeout):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return BytesIO(self.body)


def clock():
    return datetime(2026,11,28,12,55,tzinfo=timezone.utc)


def test_bounded_request_secret_stays_in_header_and_not_snapshot():
    key="test-secret-do-not-log"
    t=FakeTransport(json.dumps(payload()).encode())
    p=fetch("ut",key,12,opener=t,clock=clock)
    req=t.requests[0]
    assert req.full_url=="https://gateway.apiportal.ns.nl/reisinformatie-api/api/v2/departures?station=UT&maxJourneys=12"
    assert req.get_header("Ocp-apim-subscription-key")==key
    assert key not in json.dumps(p)
    assert req.get_method()=="GET"
    assert len(t.requests)==1


@pytest.mark.parametrize("code",[401,403,429,500])
def test_http_failures_do_not_retry_or_expose_response(code):
    key="test-secret"
    t=FakeTransport(error=HTTPError("https://example.invalid",code,key,{},BytesIO(key.encode())))
    with pytest.raises(FeedError) as error:
        fetch("UT",key,opener=t,clock=clock)
    assert key not in str(error.value)
    assert len(t.requests)==1


def test_reject_oversized_invalid_json_and_redirects():
    for body in (b"x"*(MAX_BYTES+1),b"invalid"):
        with pytest.raises(FeedError):
            fetch("UT","test",opener=FakeTransport(body),clock=clock)
    with pytest.raises(FeedError,match="redirect"):
        NoRedirect().redirect_request(None,None,302,"",{},"https://example.invalid")


def test_station_codes_include_valid_single_letter_archive_identities():
    from railnet.ns_snapshots import station_code
    from railnet.live_evaluation import identity
    for code in ("G","O"):
        assert station_code(code.lower())==code
        p=normalize(payload(),code,"2026-11-28T12:55Z","2026-11-28T12:56Z")
        assert p["station"]==code
        assert identity(code,"123","NS","2026-11-28T13:00Z")[0]==code
    for code in ("","1","../x","A B","A"*11,"\u0131","\u00df"):
        with pytest.raises(ValueError,match="station code"):
            station_code(code)
