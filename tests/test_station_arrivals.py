from copy import deepcopy
from datetime import datetime,timedelta,timezone

import pytest

from railnet.station_arrivals import station_arrivals,arrival_stamp

DAY="2026-11-28"
COHORT={"cohort_id":"pilot","bundle_sha256":"fixture","source_kind":"external_adapter",
        "start":DAY+"T12:00:00.000000+00:00","end":DAY+"T13:00:00.000000+00:00"}


def at(minutes,seconds=0):
    return (datetime(2026,11,28,12,tzinfo=timezone.utc)+
            timedelta(minutes=minutes,seconds=seconds)).isoformat(timespec="microseconds")


def item(record_min,*,train="123",origin="UT",scheduled=20,delay=3.,
         horizon=1,status="estimated",station="ASD",carrier="NS",record_sec=0):
    recorded=at(record_min,record_sec)
    forecasts=[{"horizon":h,"model":"timetable_catboost","status":"unavailable_horizon"}
               for h in (1,2,3,5)]
    f=next(x for x in forecasts if x["horizon"]==horizon)
    f.update(station=station,scheduled_arrival=at(scheduled),status=status)
    if status=="estimated":
        f.update(predicted_delay_minutes=delay,predicted_arrival=arrival_stamp(at(scheduled),delay),
                 intervals_delay_minutes={"0.9":[delay-2,delay+2],"0.95":[delay-4,delay+4]})
    return {"cohort_id":"pilot","recorded_at":recorded,"request":{
        "service_date":DAY,"train_number":train,"operator":carrier,
        "service_type":"Intercity","origin_index":0,"stops":[{"station":origin}]},
        "prediction":{"bundle_sha256":"fixture","decision_time":recorded,"forecasts":forecasts}}


def test_as_of_excludes_future_predictions_and_uses_latest_available_origin():
    older=item(1,origin="UT",delay=3.,horizon=2)
    newer=item(3,origin="HFD",delay=2.,horizon=1)
    future=item(5,origin="SHL",delay=6.)
    data=[future,newer,older]
    snapshot=deepcopy(data)
    r=station_arrivals(COHORT,data,"asd",at(4))
    assert data==snapshot
    assert r["audit"]["future_records_excluded"]==1
    assert len(r["results"])==1
    x=r["results"][0]
    assert x["origin_station"]=="HFD" and x["estimated_arrival"]==at(22)
    assert x["arrival_interval"]==[at(20),at(24)]
    assert x["age_seconds"]==60
    assert station_arrivals(COHORT,data,"ASD",at(2))["results"][0]["origin_station"]=="UT"


def test_latest_abstention_and_stale_or_past_estimates_never_fall_back():
    data=[item(1,delay=4.),item(2,status="stale_input")]
    r=station_arrivals(COHORT,data,"ASD",at(3))
    assert r["results"]==[] and r["audit"]["latest_abstained"]==1
    r=station_arrivals(COHORT,[item(1)],"ASD",at(7))
    assert r["results"]==[] and r["audit"]["stale_latest_estimate"]==1
    r=station_arrivals(COHORT,[item(19,scheduled=20,delay=0.)],"ASD",at(20))
    assert r["results"]==[] and r["audit"]["point_arrival_not_future"]==1


def test_exact_target_identity_and_ties_are_handled_without_guessing():
    # Normalized numeric train IDs and carrier aliases represent the same event.
    a=item(1,train="00123",carrier="Nederlandse Spoorwegen",delay=2.)
    b=item(2,train="123",delay=4.)
    c=item(2,train="123",delay=7.,origin="HFD")
    r=station_arrivals(COHORT,[a,b,c],"ASD",at(3))
    assert r["results"]==[] and r["audit"]["ambiguous_latest_record"]==1
    newest=item(3,delay=1.)
    r=station_arrivals(COHORT,[a,b,c,newest],"ASD",at(4))
    assert len(r["results"])==1 and r["results"][0]["estimated_delay_minutes"]==1
    # Another operator or planned arrival is a distinct event.
    d=item(3,carrier="Arriva",delay=0.)
    e=item(3,scheduled=25,delay=0.)
    r=station_arrivals(COHORT,[newest,d,e],"ASD",at(4))
    assert len(r["results"])==3


def test_sorting_limit_and_single_letter_station():
    data=[item(2,train="3",scheduled=23,station="G"),
          item(2,train="1",scheduled=20,station="G"),
          item(2,train="2",scheduled=21,station="G")]
    r=station_arrivals(COHORT,data,"g",at(3),coverage=.95,limit=2)
    assert [x["train_number"] for x in r["results"]]==["1","2"]
    assert r["results"][0]["arrival_interval"]==[at(19),at(27)]
    assert r["audit"]["omitted_by_display_limit"]==1
    assert r["audit"]["eligible_estimates_before_limit"]==3


def test_invalid_bounds_and_forecast_corruption_fail_closed():
    for kwargs in ({"max_age_seconds":301},{"max_age_seconds":float("nan")},
                   {"coverage":.8},{"limit":0}):
        with pytest.raises(ValueError,match="bounds"):
            station_arrivals(COHORT,[],"ASD",at(4),**kwargs)
    with pytest.raises(ValueError,match="precedes"):
        station_arrivals(COHORT,[],"ASD",at(-1))
    bad=item(1)
    bad["prediction"]["forecasts"][0]["predicted_arrival"]=at(25)
    with pytest.raises(ValueError,match="timestamp"):
        station_arrivals(COHORT,[bad],"ASD",at(3))
    bad=item(1)
    bad["prediction"]["bundle_sha256"]="different"
    with pytest.raises(ValueError,match="cohort"):
        station_arrivals(COHORT,[bad],"ASD",at(3))


def test_closed_cohort_status_and_empty_result_are_explicit():
    r=station_arrivals(COHORT,[],"ASD",at(61))
    assert r["cohort_capture_status"]=="closed" and r["results"]==[]
    assert "Empty results do not imply" in r["limitations"]
