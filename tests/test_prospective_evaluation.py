from copy import deepcopy
import csv
import gzip

import pytest

from railnet.prospective import normalize
from railnet.prospective_evaluation import FIELDS,archive_rows,match_outcomes,evaluate

DAY="2026-11-28"
START="2026-11-28T10:00:00.000000+00:00"
END="2026-11-29T00:00:00.000000+00:00"
RECORD="2026-11-28T12:06:00.000000+00:00"
COHORT={"cohort_id":"fixture","source_kind":"synthetic","start":START,"end":END}


def fixture():
    stops=[{"station":"AA","arrival":None,"departure":"2026-11-28T12:00Z"}]
    for i,station in enumerate(("BB","CC","DD","EE","FF"),start=1):
        stops.append({"station":station,"arrival":f"2026-11-28T12:{i*10:02d}Z",
                      "departure":f"2026-11-28T12:{i*10+1:02d}Z" if i<5 else None})
    request=normalize({"schema":"railnet-observed-service-1","source_kind":"synthetic",
                "provider":"fixture-adapter","service_date":DAY,"train_number":"123",
                "operator":"NS","service_type":"IC","schedule_received_at":"2026-11-28T11:59Z",
                "origin_index":0,"stops":stops,
                "departure":{"event_id":"fixture","status":"confirmed_departure",
                "event_time":"2026-11-28T12:05Z","received_at":"2026-11-28T12:05:01Z"}})
    predictions=[]
    for h in (1,2,3,5):
        row={"horizon":h,"station":stops[h]["station"],"scheduled_arrival":stops[h]["arrival"],
             "status":"estimated","persistence_delay_minutes":5.,
             "predicted_delay_minutes":3.,"intervals_delay_minutes":{"0.9":[1.,5.],"0.95":[0.,6.]}}
        predictions.append(row)
    predictions[-1]["status"]="stale_input"
    return {"request":request,"recorded_at":RECORD,"prediction":{"forecasts":predictions}}


def archive(station,minute,delay="4",cancelled="false",service="service1",**changes):
    base={"Service:RDT-ID":service,"Service:Date":DAY,"Service:Company":"Nederlandse Spoorwegen",
          "Service:Train number":"00123","Stop:RDT-ID":"stop-"+station,
          "Stop:Station code":station,"Stop:Departure time":"",
          "Stop:Arrival time":f"2026-11-28T12:{minute:02d}Z",
          "Stop:Arrival delay":delay,"Stop:Arrival cancelled":cancelled,
          "Stop:Departure delay":"5","Stop:Departure cancelled":"false"}
    if station=="AA":
        base.update({"Stop:Departure time":"2026-11-28T13:00+0100","Stop:Arrival time":""})
    return base|changes


def test_exact_matching_abstentions_cancellations_and_unmatched_counts():
    item=fixture()
    outcomes=match_outcomes([item],[archive("AA",0),archive("BB",10),
               archive("CC",20,"","true"),archive("FF",50)])
    report=evaluate(COHORT,[item],outcomes,evaluated_at=END)
    assert report["evidence_status"]=="synthetic_only"
    a=report["results"]["1"]
    assert a["scores"]["model_mae_minutes"]==1
    assert a["scores"]["persistence_mae_minutes"]==1
    assert a["scores"]["intervals"]["0.9"]["coverage"]==1
    assert a["already_late"]["rows"]==1 and a["other"]["rows"]==0
    assert report["results"]["2"]["dispositions"]=={"cancelled_target":1}
    assert report["results"]["3"]["dispositions"]=={"unmatched_identity":1}
    b=report["results"]["5"]
    assert b["dispositions"]=={"abstained_completed_target":1}
    assert b["estimate_coverage_among_matched_completed"]==0
    assert b["scores"]["model_mae_minutes"] is None
    with pytest.raises(ValueError,match="cohort ends"):
        evaluate(COHORT,[item],outcomes,evaluated_at=RECORD)


def test_duplicate_service_mismatch_and_noncausal_labels():
    item=fixture()
    rows=[archive("AA",0),archive("BB",10),archive("BB",10),
          archive("CC",20,service="different"),archive("DD",30,"-25"),
          archive("FF",50,"","")]
    outcomes=match_outcomes([item],rows)
    report=evaluate(COHORT,[item],outcomes,evaluated_at=END)
    assert report["results"]["1"]["dispositions"]=={"ambiguous_identity":1}
    assert report["results"]["2"]["dispositions"]=={"different_archive_service":1}
    assert report["results"]["3"]["dispositions"]=={"arrived_before_recording":1}
    assert report["results"]["5"]["dispositions"]=={"unknown_target":1}


def test_missing_origin_never_scores_target_and_empty_cohort():
    item=fixture()
    out=match_outcomes([item],[archive("BB",10)])
    assert evaluate(COHORT,[item],out,evaluated_at=END)["results"]["1"]["dispositions"]=={"unmatched_identity":1}
    out=match_outcomes([],[])
    report=evaluate(COHORT,[],out,evaluated_at=END)
    assert report["recorded_origins"]==0
    assert report["results"]["1"]["scored_fraction_of_recorded"] is None
    assert report["results"]["1"]["scores"]["model_mae_minutes"] is None


def test_archive_schema_and_source_kind(tmp_path):
    item=fixture()
    path=tmp_path/"fixture.csv.gz"
    rows=[archive("AA",0),archive("BB",10)]
    with gzip.open(path,"wt",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    assert list(archive_rows([path]))==rows
    out=match_outcomes([item],archive_rows([path]))
    cohort=COHORT|{"source_kind":"external_adapter"}
    with pytest.raises(ValueError,match="source differs"):
        evaluate(cohort,[item],out,evaluated_at=END)
    item["request"]["source_kind"]="external_adapter"
    assert evaluate(cohort,[item],out,evaluated_at=END)["evidence_status"]=="external_adapter_unverified"
    with pytest.raises(ValueError,match="distinct"):
        list(archive_rows([path,path]))


def test_origin_observation_mismatch_is_not_scored():
    item=fixture()
    for changes in ({"Stop:Departure delay":"20"},{"Stop:Departure cancelled":"true"},
                    {"Stop:Departure delay":""}):
        out=match_outcomes([item],[archive("AA",0,**changes),archive("BB",10)])
        report=evaluate(COHORT,[item],out,evaluated_at=END)
        assert report["results"]["1"]["dispositions"]=={"origin_observation_mismatch":1}
