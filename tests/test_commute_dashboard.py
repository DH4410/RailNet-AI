"""Offline dashboard contract; all inputs are fabricated."""
from copy import deepcopy
import pytest
from railnet.commute_audit import report
from railnet.commute_dashboard import render,verify,SCOPES,SCHEMA
from test_commute_grid import frame


def audit():
    return {"schema":SCHEMA,"archives":[{"file":"services-2026-03.csv.gz","sha256":"a"*64},
                                       {"file":"services-2026-04.csv.gz","sha256":"b"*64}],
            "results":{name:report(frame(),["2026-03","2026-04"]) for name in SCOPES}}


def test_dashboard_has_every_scope_and_day_but_no_active_script():
    result=audit()
    months,cells=verify(result)
    assert months==["2026-03","2026-04"]
    assert len(cells[SCOPES[0]])==3*7*12
    html=render(result)
    assert html.count("<details>")==4*7
    assert "Insufficient sample" in html and "No observations" in html
    assert "Not a current timetable" in html and "CC BY 4.0" in html
    assert "<script" not in html and "<iframe" not in html
    assert "— (0)" in html


@pytest.mark.parametrize("change",["duplicate","missing","rate","empty_rate","count","provenance","status"])
def test_dashboard_rejects_corrupted_input(change):
    result=audit()
    rows=result["results"][SCOPES[0]]["calendar_grid"]
    if change=="duplicate":
        rows.append(deepcopy(rows[0]))
    elif change=="missing":
        rows.pop()
    elif change=="rate":
        # The fixture already has a cancelled departure in the first cell.
        observed=next(r for r in rows if r["known"]>0)
        observed["known_disruption_pct"]=0 if observed["known_disruption_pct"]!=0 else 100
    elif change=="empty_rate":
        next(r for r in rows if r["scheduled"]==0)["known_disruption_pct"]=0
    elif change=="count":
        rows[0]["scheduled"]=-1
    elif change=="provenance":
        result["archives"][0]["file"]="<script>alert(1)</script>"
    elif change=="status":
        rows[0]["status"]="supported"
    with pytest.raises(ValueError):
        render(result)
