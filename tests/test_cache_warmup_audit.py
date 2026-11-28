from collections import Counter
import gzip

import pytest

from railnet.cache_warmup_audit import PairedCacheAudit,capture
from test_infoplus import DAY,departure,schedule,SCHED_RECEIVED,DEPART_RECEIVED


def test_prior_schedule_improves_same_receipt_match_without_future_data():
    a=PairedCacheAudit(300,300)
    a.ingest(schedule(),SCHED_RECEIVED,299)
    a.ingest(departure(),DEPART_RECEIVED,300)
    r=a.summary(600)
    assert r["evaluation_complete"]
    assert r["warmup_counts"]["frames"]==1
    assert r["warmup_schedule_entries"]==1
    assert r["eligible_departure_reports"]==1
    assert r["warm_only"]==1 and r["cold_only"]==0 and r["both_matched"]==0
    assert r["warm_match_fraction"]==1 and r["cold_match_fraction"]==0
    assert r["paired_match_fraction_difference"]==1
    assert r["evaluation_messages"]==1


def test_warmup_departures_excluded_in_both_branches_and_later_schedule_not_retroactive():
    a=PairedCacheAudit(300,300)
    a.ingest(departure(),DEPART_RECEIVED,299)
    a.ingest(schedule(produced="12:05:13"),DAY+"T12:05:14Z",300)
    a.ingest(departure(produced="12:05:15"),DAY+"T12:05:16Z",301)
    r=a.summary(600)
    assert r["warmup_seen_origins"]==1
    assert r["eligible_departure_reports"]==1
    assert r["neither_matched"]==1
    assert r["warm_evaluation_counts"]["rejected:duplicate_origin"]==1
    assert r["cold_evaluation_counts"]["rejected:duplicate_origin"]==1
    assert r["warm_match_fraction"]==r["cold_match_fraction"]==0


def test_both_branches_match_if_schedule_arrives_during_evaluation():
    a=PairedCacheAudit(300,300)
    a.ingest(schedule(),SCHED_RECEIVED,300)
    a.ingest(departure(),DEPART_RECEIVED,301)
    r=a.summary(600)
    assert r["both_matched"]==1
    assert r["warm_only"]==r["cold_only"]==r["neither_matched"]==0
    assert r["paired_match_fraction_difference"]==0


def test_warm_cache_cannot_ignore_newer_invalid_schedule():
    a=PairedCacheAudit(300,300)
    a.ingest(schedule(),SCHED_RECEIVED,299)
    a.ingest(schedule(produced="12:04:10",stopping="N"),DAY+"T12:04:11Z",300)
    a.ingest(departure(),DEPART_RECEIVED,301)
    r=a.summary(600)
    assert r["neither_matched"]==1
    assert r["warm_only"]==r["cold_only"]==0
    assert r["warm_evaluation_counts"]["rejected:changed_stop_pattern"]==1


def test_incomplete_windows_and_bounds_do_not_report_success():
    a=PairedCacheAudit(300,300)
    a.ingest(schedule(),SCHED_RECEIVED,299)
    r=a.summary(299)
    assert not r["warmup_complete"] and not r["evaluation_complete"]
    assert r["warm_match_fraction"] is None
    assert r["evaluation_observed_seconds"]==0
    with pytest.raises(ValueError,match="monotonic"):
        a.ingest(schedule(),SCHED_RECEIVED,298)
    with pytest.raises(ValueError,match="monotonic"):
        a.ingest(schedule(),SCHED_RECEIVED,600)
    with pytest.raises(ValueError,match="bounded"):
        PairedCacheAudit(600,600)
    with pytest.raises(ValueError,match="message bound"):
        capture(1,1,max_messages=50001)
