import json
from pathlib import Path
import pytest

from railnet.generalization import evaluate, LEARNED, HORIZONS
from railnet.segments import demo_stops
from railnet.train_only import fit_release, sha256


def data(days):
    return demo_stops(days=days,services_per_day=4,stations=tuple("ABCDEFG"))


def test_training_only_rejects_final_test_dates_before_creating_bundle(tmp_path):
    out=tmp_path/"forbidden"
    with pytest.raises(ValueError,match="outside frozen experiment"):
        fit_release(data(182),"synthetic",first_month="2025-01-01",
                    iterations=2,directory=out)
    assert not out.exists()


def test_training_only_matches_full_benchmark_development_and_calibration(tmp_path):
    pytest.importorskip("catboost")
    raw=data(243)
    full=evaluate(raw,"synthetic",first_month="2025-01-01",iterations=3)
    past=raw.loc[raw.service_date.lt("2025-07-01")].copy()
    out=tmp_path/"release"
    m=fit_release(past,"synthetic",first_month="2025-01-01",iterations=3,
                  directory=out,provenance={"sample_mod":1})
    assert m["final_test_rows_loaded"]==0
    assert m["earliest_evaluation_issue_date"]=="2025-07-01"
    assert m["selected"]==full["selected"]
    assert m["development"]==full["development"]
    assert m["selection_trace"]==full["selection_trace"]
    assert m["final_training"]==full["final_training"]
    assert m["calibration_phase"]==full["calibration"]
    for h in HORIZONS:
        for c in ("0.9","0.95"):
            assert m["interval_calibration"][str(h)][c]==full["results"][str(h)]["intervals"][c]["calibration"]
    assert json.loads((out/"manifest.json").read_text())==m
    assert set(m["models"])==set(m["selected"].values())&set(LEARNED)
    for artifact in m["models"].values():
        assert sha256(out/artifact["file"])==artifact["sha256"]
    with pytest.raises(FileExistsError):
        fit_release(past,"synthetic",first_month="2025-01-01",
                    iterations=3,directory=out)


def test_native_export_paths_are_loadable(monkeypatch,tmp_path):
    cb=pytest.importorskip("catboost")
    import railnet.train_only as module
    # Exercise both native output paths even on small synthetic data where
    # the real stability gate conservatively selects a baseline.
    def forced(folds):
        return {str(h):LEARNED[i%2] for i,h in enumerate(HORIZONS)}, {}
    monkeypatch.setattr(module,"stable_choice",forced)
    out=tmp_path/"native"
    m=fit_release(data(181),"synthetic",first_month="2025-01-01",
                  iterations=2,directory=out)
    assert set(m["models"])==set(LEARNED)
    for v,a in m["models"].items():
        model=cb.CatBoostRegressor()
        model.load_model(str(out/a["file"]),format="cbm")
        assert list(model.feature_names_)==a["features"]
        assert sha256(out/a["file"])==a["sha256"]
