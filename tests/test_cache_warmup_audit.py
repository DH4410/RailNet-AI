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


def test_distinct_origins_exclude_prefix_and_active_duplicate_receipts():
    a=PairedCacheAudit(300,300)
    a.ingest(schedule(),SCHED_RECEIVED,290)
    a.ingest(departure(),DEPART_RECEIVED,295)
    a.ingest(departure(),DEPART_RECEIVED,296)
    a.ingest(departure(),DEPART_RECEIVED,301)
    a.ingest(departure(number="456",rit_id="456"),DEPART_RECEIVED,302)
    a.ingest(departure(number="456",rit_id="456"),DEPART_RECEIVED,303)
    r=a.summary(600)
    u=r["distinct_origin_coverage"]
    assert u["status"]=="verified_retained_origin_keys"
    assert r["eligible_departure_reports"]==3
    assert u["prefix_distinct_origins"]==u["prefix_duplicate_receipts"]==1
    assert u["evaluation_distinct_origins"]==1
    assert u["evaluation_duplicate_receipts"]==2
    assert u["neither_matched"]==1
    assert u["full_session_distinct_origins"]==2
    assert u["suppressed_prefix_matches"]==1
    assert u["full_session_warmup_gated_match_fraction"]==0
    assert u["full_session_continuous_matching_fraction"]==0.5


def test_distinct_warm_only_match_and_empty_prefix():
    a=PairedCacheAudit(300,300)
    a.ingest(schedule(),SCHED_RECEIVED,299)
    a.ingest(departure(),DEPART_RECEIVED,301)
    a.ingest(departure(),DEPART_RECEIVED,302)
    u=a.summary(600)["distinct_origin_coverage"]
    assert u["evaluation_distinct_origins"]==1
    assert u["evaluation_duplicate_receipts"]==1
    assert u["active_warm_match_fraction"]==1
    assert u["active_cold_match_fraction"]==0
    assert u["active_paired_difference"]==1
    assert u["full_session_warmup_gated_match_fraction"]==1
    assert u["full_session_continuous_matching_fraction"]==1


def test_distinct_origin_loss_withholds_rates_and_empty_is_not_zero():
    a=PairedCacheAudit(300,300)
    assert a.summary(0)["distinct_origin_coverage"]["active_warm_match_fraction"] is None
    a.ingest(departure(),DEPART_RECEIVED,301)
    a.warm.seen.clear()
    u=a.summary(600)["distinct_origin_coverage"]
    assert u["status"]=="unavailable_origin_cache_loss"
    assert "active_warm_match_fraction" not in u
    with pytest.raises(ValueError,match="completion"):
        a.summary(float("nan"))
    with pytest.raises(ValueError,match="monotonic"):
        a.ingest(departure(),DEPART_RECEIVED,float("inf"))
