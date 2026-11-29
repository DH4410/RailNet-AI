"""Fixed calendar-screen fixtures; no real railway observations."""
import pandas as pd
import pytest

from railnet.commute_patterns import recurring_patterns


def observations(month, slot_bad, other_bad, unknown=0):
    rows=[]
    # Four distinct Mondays in each of these 2026 months.
    for i,day in enumerate(pd.date_range(month+"-01",periods=31,freq="D")):
        if day.strftime("%Y-%m")!=month or day.weekday()!=0:
            continue
        for period,bad in (("06:00-08:00",slot_bad),("12:00-14:00",other_bad)):
            for j in range(10):
                known=j>=unknown
                rows.append(dict(archive_month=month,day="Monday",period=period,
                                 calendar_date=day.date().isoformat(),
                                 known=known,cancelled=known and j<bad,
                                 delay=0))
    return rows


MONTHS=["2026-08","2026-09","2026-10"]


def test_development_selection_independent_of_replication_month():
    early=observations(MONTHS[0],4,1)+observations(MONTHS[1],5,1)
    good=recurring_patterns(pd.DataFrame(early+observations(MONTHS[2],4,1)),MONTHS)
    bad=recurring_patterns(pd.DataFrame(early+observations(MONTHS[2],0,9)),MONTHS)
    assert good["candidate_count"]==bad["candidate_count"]==1
    a,b=good["candidates"][0],bad["candidates"][0]
    assert a["weekday"]==b["weekday"]=="Monday"
    assert a["period"]==b["period"]=="06:00-08:00"
    assert a["development"]==b["development"]
    assert a["status"]=="replicated" and b["status"]=="not_replicated"
    assert good["replicated_count"]==1 and bad["replicated_count"]==0


def test_missing_outcomes_can_prevent_selection_or_replication():
    uncertain=observations(MONTHS[0],2,0,unknown=1)+observations(MONTHS[1],2,0,unknown=1)
    result=recurring_patterns(pd.DataFrame(uncertain+observations(MONTHS[2],9,0)),MONTHS)
    assert result["candidate_count"]==0
    early=observations(MONTHS[0],5,0)+observations(MONTHS[1],5,0)
    result=recurring_patterns(pd.DataFrame(early+observations(MONTHS[2],9,0,unknown=2)),MONTHS)
    assert result["candidates"][0]["status"]=="insufficient_replication_support"
    assert result["replicated_count"]==0


def test_explicit_months_keep_empty_replication_and_reject_outside_data():
    early=pd.DataFrame(observations(MONTHS[0],5,0)+observations(MONTHS[1],5,0))
    result=recurring_patterns(early,MONTHS[::-1])
    assert result["replication_month"]==MONTHS[2]
    assert result["candidates"][0]["status"]=="insufficient_replication_support"
    assert recurring_patterns(early,MONTHS[:2])["status"]=="insufficient_months"
    with pytest.raises(ValueError,match="outside declared"):
        recurring_patterns(early,MONTHS[1:])
