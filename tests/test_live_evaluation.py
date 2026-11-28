from copy import deepcopy
import csv
import gzip
import sqlite3

import pytest

from railnet.ns_snapshots import normalize,store
from railnet.live_evaluation import (
    FIELDS, identity, lead_bin, select_snapshots, match_outcomes, evaluate,
    archive_rows,snapshots_from_db
)


def snapshot(received, rows):
    board=[]
    for number,cancelled,actual in rows:
        item={"product":{"number":str(number),"operatorName":"NS"},
              "plannedDateTime":"2026-11-28T14:00:00+01:00",
              "actualDateTime":actual}
        if cancelled is not None:
            item["cancelled"]=cancelled
        board.append(item)
    return normalize({"payload":{"departures":board}},"UT",
                     "2026-11-28T12:40:00Z",received)


def archived(number,delay,cancelled="false",**changes):
    row={"Service:RDT-ID":"service-"+str(number),"Service:Date":"2026-11-28",
         "Service:Company":"NS","Service:Train number":str(number),
         "Stop:RDT-ID":"stop-"+str(number),"Stop:Station code":"UT",
         "Stop:Departure time":"2026-11-28T14:00:00+0100",
         "Stop:Departure delay":str(delay),"Stop:Departure cancelled":cancelled}
    return row|changes


def test_exact_identity_with_timezone_and_operator_normalization():
    a=identity("ut","00123","Nederlandse Spoorwegen","2026-11-28T14:00+0100")
    b=identity("UT","123","NS","2026-11-28T13:00Z")
    assert a==b
    assert a!=identity("UT","123","Arriva","2026-11-28T13:00Z")
    assert a!=identity("UT","123","NS","2026-11-28T13:01Z")
    assert identity("UT","123,124","NS","2026-11-28T13:00Z") is None
    assert identity("UT","123",None,"2026-11-28T13:00Z") is None
    assert identity("UT","123","NS","2026-11-28T13:00") is None
    assert [lead_bin(x) for x in (-1,0,4.99,5,15,30,60)]==[
        None,"0-5min","0-5min","5-15min","15-30min","30-60min",None]


def test_latest_in_bin_without_labels_and_conflict_rejection():
    a=snapshot("2026-11-28T12:50Z",[(1,False,"2026-11-28T13:03Z")])
    b=snapshot("2026-11-28T12:55Z",[(1,False,"2026-11-28T13:04Z")])
    c=snapshot("2026-11-28T12:56Z",[(1,False,"2026-11-28T13:05Z")])
    d=snapshot("2026-11-28T13:01Z",[(1,False,"2026-11-28T13:06Z")])
    selected,audit=select_snapshots([b,d,a,c])
    assert len(selected)==2
    assert audit["distinct_events"]==1 and audit["outside_lead_bins"]==1
    assert next(v for (k,bin),v in selected.items() if bin=="5-15min")["provider_reported_delay_minutes"]==4
    e=snapshot("2026-11-28T12:55Z",[(1,False,"2026-11-28T13:08Z")])
    selected,audit=select_snapshots([a,b,e,c])
    assert len(selected)==1 and audit["same_receipt_conflicts"]==1
    duplicate=snapshot("2026-11-28T12:55Z",[(1,False,None),(1,False,None)])
    selected,audit=select_snapshots([duplicate])
    assert not selected and audit["duplicate_board_rows"]==1


def test_outcome_matching_and_metrics_exclude_post_departure_and_unknown():
    rows=[(1,False,"2026-11-28T13:04Z"),(2,True,None),(3,False,None),
          (4,False,"2026-11-28T12:54Z"),(5,False,None),
          (6,False,"2026-11-28T13:04Z"),(7,False,None),
          (8,False,None),(9,None,None)]
    selected,audit=select_snapshots([snapshot("2026-11-28T12:55Z",rows)])
    labels=[archived(1,3),archived(2,"","true"),archived(3,"",""),
            archived(4,-6),archived(5,2),archived(6,4),
            archived(6,5),archived(8,"","true"),archived(9,1)]
    matches,ambiguous,audit=match_outcomes(selected,labels)
    assert audit["unique_matched_events"]==7
    assert audit["ambiguous_events"]==1 and audit["unmatched_events"]==1
    result=evaluate(selected,matches,ambiguous)["5-15min"]
    assert result["selected"]==9
    assert result["matched"]==7 and result["unknown_outcome"]==1
    assert result["post_departure_excluded"]==1
    assert result["cancelled_outcome"]==2 and result["completed_outcome"]==3
    assert result["true_positive"]==1 and result["false_negative"]==1
    assert result["true_negative"]==2 and result["unknown_provider_cancelled"]==1
    assert result["scored_delay_pairs"]==1 and result["missing_provider_delay"]==2
    assert result["provider_delay_mae_minutes"]==1
    assert result["scheduled_zero_mae_minutes"]==3
    assert result["delay_estimate_coverage"]==pytest.approx(1/3)
    assert evaluate({}, {}, set())["5-15min"]["provider_delay_mae_minutes"] is None


def test_missing_identity_or_duplicate_archive_outcome_never_guessed():
    selected,_=select_snapshots([snapshot("2026-11-28T12:55Z",[(1,False,None)])])
    m,audit_set,audit=match_outcomes(selected,[archived(1,0,**{"Stop:RDT-ID":""})])
    assert not m and len(audit_set)==1 and audit["malformed_matching_ids"]==1
    m,audit_set,audit=match_outcomes(selected,[archived(1,0,**{"Stop:Departure time":"2026-11-28T14:01+0100"})])
    assert not m and not audit_set and audit["unmatched_events"]==1


def test_readonly_capture_database_and_archive_streaming(tmp_path):
    db=tmp_path/"capture.sqlite"
    snap=snapshot("2026-11-28T12:55Z",[(1,False,"2026-11-28T13:04Z")])
    with sqlite3.connect(db) as conn:
        store(conn,snap)
    assert list(snapshots_from_db(db))==[snap]
    archive=tmp_path/"archive.csv.gz"
    with gzip.open(archive,"wt",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow(archived(1,3))
    assert list(archive_rows([archive]))==[archived(1,3)]
    with pytest.raises(ValueError,match="distinct"):
        list(archive_rows([archive,archive]))
