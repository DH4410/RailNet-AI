"""Calendar grid fixtures: a local late-night/UTC boundary and empty cells."""
from copy import deepcopy
import pandas as pd
import pytest

from railnet.commute_audit import report
from railnet.commute_grid import DAYS,calendar_grid
from railnet.commute_patterns import PERIODS


def frame():
    times=pd.to_datetime(["2026-03-01T23:30:00Z","2026-03-02T07:30:00Z",
                           "2026-03-02T07:35:00Z"],utc=True)
    return pd.DataFrame(dict(scheduled=times,date=["2026-03-01","2026-03-02","2026-03-02"],
        train=["1","2","3"],type="Intercity",operator="NS",
        known=[True,True,False],cancelled=[True,False,False],delay=[None,5,None]))


def test_full_grid_and_local_calendar():
    r=report(frame(),["2026-03","2026-04"])
    rows=r["calendar_grid"]
    assert len(rows)==3*7*12
    lookup={(x["archive_month"],x["weekday"],x["period"]):x for x in rows}
    assert len(lookup)==len(rows)
    midnight=lookup["2026-03","Monday","00:00-02:00"]
    assert midnight["scheduled"]==midnight["cancelled"]==1
    morning=lookup[None,"Monday","08:00-10:00"]
    assert morning["known"]==morning["delay5"]==1
    assert morning["scheduled"]==2
    assert morning["missing_outcome_bounds_pct"]==[50.0,100.0]
    assert morning["status"]=="insufficient_support"
    assert lookup["2026-04","Monday","08:00-10:00"]["status"]=="no_observations"
    assert sum(x["scheduled"] for x in rows if x["archive_month"] is None)==3
    assert sum(x["disrupted"] for x in rows if x["archive_month"] is None)==2


def test_supported_window_requires_multiple_dates_and_known_outcomes():
    x=pd.DataFrame(dict(archive_month="2026-03",day="Monday",period=PERIODS[4],
        calendar_date=["2026-03-02"]*10+["2026-03-09"]*10+["2026-03-16"]*10,
        known=True,cancelled=False,delay=5))
    rows=calendar_grid(x,["2026-03"])
    cell=next(r for r in rows if r["archive_month"] is None and r["weekday"]==DAYS[0] and r["period"]==PERIODS[4])
    assert cell["status"]=="supported"
    assert cell["known_local_dates"]==3 and cell["disrupted"]==30
    with pytest.raises(ValueError,match="months"):
        calendar_grid(x,["2026-04"])
