from datetime import date
import pytest

pytest.importorskip("cryptography")
from railnet.pilot_evaluation import (
    required_months,validate_archive_paths,complete_month_rows,month_days,coverage_summary
)


def test_service_date_and_local_capture_months_are_both_required(tmp_path):
    cohort={"start":"2026-11-30T23:05:00+00:00","end":"2026-11-30T23:15:00+00:00"}
    items=[{"request":{"service_date":"2026-11-30"}}]
    months=required_months(cohort,items)
    assert months==["2026-11","2026-12"]
    a=tmp_path/"services-2026-11.csv.gz"
    b=tmp_path/"services-2026-12.csv.gz"
    assert validate_archive_paths([a,b],months,"2027-01-01T00:00Z")==[
        (a,"2026-11"),(b,"2026-12")]
    with pytest.raises(ValueError,match="months have ended"):
        validate_archive_paths([a,b],months,"2026-12-31T12:00Z")
    with pytest.raises(ValueError,match="exactly"):
        validate_archive_paths([a],months,"2027-01-01T00:00Z")


def test_complete_calendar_checks_leap_year_and_rejects_missing_or_foreign_days(tmp_path):
    p=tmp_path/"services-2024-02.csv.gz"
    days=sorted(month_days("2024-02"))
    assert len(days)==29 and days[-1]=="2024-02-29"
    def reader(ds):
        return lambda paths: ({"Service:Date":day} for day in ds)
    assert len(list(complete_month_rows(p,"2024-02",reader=reader(days))))==29
    with pytest.raises(ValueError,match="missing service dates"):
        list(complete_month_rows(p,"2024-02",reader=reader(days[:-1])))
    with pytest.raises(ValueError,match="out-of-month"):
        list(complete_month_rows(p,"2024-02",reader=reader(days+["2024-03-01"])))


def fixture():
    summary={"verified_recorded_origins":2,"status":"recorded","capture":{"counts":{
        "frames":30,"eligible_departure_reports":10,"reconciled_requests":3,
        "recorded_origins":2,"forecast:estimated":5}}}
    evaluation={"recorded_origins":2,"forecast_statuses":{"estimated":5,"unavailable_horizon":3},
        "results":{str(h):{"recorded_origins":2,"dispositions":{"scored":1,"unmatched_identity":1},
                          "scores":{"rows":1}} for h in (1,2,3,5)}}
    return summary,evaluation


def test_funnel_keeps_unmatched_eligible_reports_in_denominator():
    summary,evaluation=fixture()
    out=coverage_summary(summary,evaluation)
    assert out["scored_horizons"]==4
    assert out["scored_fraction_of_estimated_horizons"]==.8
    assert out["scored_fraction_of_all_recorded_horizons"]==.5
    assert out["recorded_fraction_of_eligible_reports"]==.2
    summary["capture"]=None
    assert coverage_summary(summary,evaluation)["recorded_fraction_of_eligible_reports"] is None


def test_funnel_rejects_inconsistent_counts_instead_of_reporting_metrics():
    summary,evaluation=fixture()
    summary["capture"]["counts"]["forecast:estimated"]=4
    with pytest.raises(ValueError,match="contradict"):
        coverage_summary(summary,evaluation)
    summary,evaluation=fixture()
    evaluation["results"]["1"]["dispositions"]["scored"]=3
    with pytest.raises(ValueError,match="Per-horizon"):
        coverage_summary(summary,evaluation)


def test_warmup_cost_is_retained_and_active_coverage_is_separate():
    summary,evaluation=fixture()
    cap=summary["capture"]
    warm={"frames":12,"eligible_departure_reports":4,"reconciled_requests":1,
          "warmup_matched_not_recorded":1}
    active={"frames":18,"eligible_departure_reports":6,"reconciled_requests":2,
            "recorded_origins":2,"forecast:estimated":5}
    cap["counts"]["warmup_matched_not_recorded"]=1
    cap["capture_phases"]={"schema":"railnet-capture-phases-1","warmup_seconds":300,
        "total_duration_seconds":600,"warmup_observed_seconds":300,
        "active_observed_seconds":300,"warmup_complete":True,"full_duration_complete":True,
        "warmup_counts":warm,"active_counts":active}
    out=coverage_summary(summary,evaluation)
    assert out["recorded_fraction_of_eligible_reports"]==.2
    assert out["recorded_fraction_of_active_eligible_reports"]==pytest.approx(2/6)
    assert out["warmup_matched_not_recorded"]==1
    assert out["warmup_eligible_departure_reports"]==4
    warm["recorded_origins"]=1
    active["recorded_origins"]=1
    with pytest.raises(ValueError,match="warm-up forecast"):
        coverage_summary(summary,evaluation)


def test_legacy_pilot_does_not_invent_unique_origins():
    summary,evaluation=fixture()
    assert "origin_coverage" not in coverage_summary(summary,evaluation)
