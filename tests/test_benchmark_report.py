from copy import deepcopy
import pytest
from railnet.benchmark_report import ALL_MODELS, HORIZONS, MODELS, render, validate


def fixture():
    r={"version":"0.7","source_kind":"synthetic","results":{},
       "validation_mae_minutes":{},"phases":{},
       "network":{"stations":7,"directed_neighbor_links":12,
                  "context_departure_events":1000,
                  "support":{"test":{"origin_60m_count":{"mean":3.0,"fraction_nonempty":.8}}}}}
    for phase in ("train","validation","calibration","test"):
        r["phases"][phase]={"from":"2025-01-01","through":"2025-01-31","scorable":40}
    for h in HORIZONS:
        k=str(h)
        errors=dict(zip(ALL_MODELS,[2.0,1.0,.95,.8,.75,.7]))
        r["validation_mae_minutes"][k]=errors.copy()
        p={"test_rows":10,"selected":"graph_catboost",
           "test":{m:{"mae_minutes":v,"rmse_minutes":v+1,"bias_minutes":-.1}
                   for m,v in errors.items()},
           "comparisons":{},"intervals":{},
           "slices":{"already_late":{"rows":2,"mae_minutes":errors.copy()}}}
        for name,candidate,baseline in (
            ("graph_vs_timetable","graph_catboost","timetable_catboost"),
            ("graph_vs_local","graph_catboost","local_catboost"),
            ("local_vs_timetable","local_catboost","timetable_catboost"),
            ("selected_vs_persistence","graph_catboost","persistence")):
            p["comparisons"][name]={"mae_improvement_minutes":errors[baseline]-errors[candidate],
                                      "paired_block_bootstrap_95pct":[.01,.5]}
        for model in (*MODELS,"selected_symmetric"):
            p["intervals"][model]={"coverage":.89,"mean_width_minutes":2.,"interval_score":3.1}
        r["results"][k]=p
    return r


def test_synthetic_label_and_complete_tables():
    r=fixture()
    assert validate(r)==40
    markdown=render(r)
    assert "SYNTHETIC SMOKE TEST" in markdown
    assert "Scored test forecasts: 40" in markdown
    assert "favors candidate" in markdown
    assert "Initially delayed trains" in markdown
    assert "Graph CatBoost" in markdown
    r["source_kind"]="historical"
    assert "Historical public-archive evaluation" in render(r)
    assert "CC BY 4.0" in render(r)


def test_preserves_negative_and_inconclusive_results():
    r=fixture()
    r["results"]["1"]["comparisons"]["graph_vs_local"]["paired_block_bootstrap_95pct"]=[-.1,.2]
    r["results"]["2"]["comparisons"]["graph_vs_local"]["paired_block_bootstrap_95pct"]=[-.5,-.1]
    # CI conclusions must not be changed simply to match positive point estimates.
    out=render(r)
    assert "inconclusive" in out
    assert "favors baseline" in out


@pytest.mark.parametrize("defect",["selection","comparison","total","coverage","nan","inverted"])
def test_invalid_reports_are_rejected(defect):
    r=deepcopy(fixture())
    p=r["results"]["1"]
    if defect=="selection":
        p["selected"]="persistence"
    elif defect=="comparison":
        p["comparisons"]["graph_vs_local"]["mae_improvement_minutes"]=99
    elif defect=="total":
        r["phases"]["test"]["scorable"]=39
    elif defect=="coverage":
        p["intervals"]["graph_catboost"]["coverage"]=1.1
    elif defect=="nan":
        p["test"]["graph_catboost"]["mae_minutes"]=float("nan")
    elif defect=="inverted":
        p["comparisons"]["graph_vs_local"]["paired_block_bootstrap_95pct"]=[2,1]
    with pytest.raises(ValueError):
        validate(r)
