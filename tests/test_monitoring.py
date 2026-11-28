from railnet.monitoring import assess, protocol


def score(rows=600,days=20,mae=.5,base=.6,c90=.92,c95=.96):
    return {"rows":rows,"service_days":days,"model_mae_minutes":mae,
            "persistence_mae_minutes":base,"intervals":{"0.9":{"coverage":c90},"0.95":{"coverage":c95}}}


def test_sparse_data_never_implies_pass():
    assert assess(score(rows=499),score())["status"]=="insufficient_support"
    assert assess(score(days=13),score())["status"]=="insufficient_support"
    r=assess(score(),score(rows=99))
    assert r["status"]=="partial_support"
    assert r["late_group_status"]=="insufficient_support"


def test_month_and_late_group_review_flags():
    r=assess(score(mae=.7,c90=.8,c95=.89),score(rows=120,days=10,mae=.8,c90=.7))
    assert r["status"]=="review"
    assert r["late_group_status"]=="review"
    assert "model_worse_than_persistence" in r["flags"]
    assert "coverage_below_review_threshold_0.9" in r["flags"]
    assert "coverage_below_review_threshold_0.95" in r["flags"]
    assert "late_model_worse_than_persistence" in r["late_group_flags"]
    assert "late_coverage_below_review_threshold_0.9" in r["late_group_flags"]


def test_supported_nonbreach_is_not_a_retraining_decision():
    r=assess(score(),score(rows=100,days=7))
    assert r["status"]=="no_threshold_breach"
    assert not r["flags"] and not r["late_group_flags"]
    assert "never automatic" in protocol()["action"]
