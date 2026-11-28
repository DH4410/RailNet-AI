from copy import deepcopy
import json
import pandas as pd
import pytest

from railnet.segments import demo_stops
from railnet.network_ablation import assemble
from railnet.trajectory_ablation import evaluate, VARIANTS
from railnet.replay import load_manifest, load_model, origins, replay

CUTS=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
          test_start="2025-03-05",test_end="2025-03-16")


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    pytest.importorskip("catboost")
    raw=demo_stops(days=75,services_per_day=6,stations=tuple("ABCDEFG"))
    t,e,g,_=assemble([raw],context_mod=1,target_mod=1,training_through="2025-02-03")
    out=tmp_path_factory.mktemp("replay")/"models"
    evaluate(t,e,g,"synthetic",iterations=5,model_dir=out,**CUTS)
    return raw,out


def query(raw):
    a=origins(raw,CUTS["test_start"],"A",limit=1)[0]
    return dict(service_date=CUTS["test_start"],service_id=a["service_id"],
                origin_stop_id=a["origin_stop_id"])


def test_native_replay_roundtrip_and_future_outcome_isolation(bundle):
    raw,out=bundle
    manifest=load_manifest(out,"synthetic")
    q=query(raw)
    # Force all four native paths in this test only; production selections
    # are frozen by the validation manifest.
    m=deepcopy(manifest)
    for h,v in zip(m["selection"],VARIANTS):
        m["selection"][h]["selected"]=v
    a=replay(raw,m,out,**q)
    assert a["mode"]=="synthetic_replay"
    assert [r["stations_ahead"] for r in a["forecasts"]]==[1,2,3,5]
    assert set(r["selected_model"] for r in a["forecasts"])==set(VARIANTS)
    assert all(r["nominal_coverage"]==.9 for r in a["forecasts"])
    future=raw.service_id.eq(q["service_id"]) & raw.station.ne("A")
    changed=raw.copy()
    changed.loc[future,"arrival_delay"]="200"
    changed.loc[future,"departure_delay"]="250"
    changed.loc[future,"arrival_cancelled"]="true"
    changed.loc[future,"departure_cancelled"]="true"
    assert replay(changed,m,out,**q)==a


def test_replay_baselines_and_evaluation_boundary(bundle):
    raw,out=bundle
    m=load_manifest(out,"synthetic")
    q=query(raw)
    for h,v in zip(m["selection"],["persistence","scheduled_zero","segment_adjusted","persistence"]):
        m["selection"][h]["selected"]=v
    a=replay(raw,m,out,**q)
    assert a["forecasts"][0]["predicted_delay_minutes"]==a["observed_origin_delay_minutes"]
    assert a["forecasts"][1]["predicted_delay_minutes"]==0
    assert a["forecasts"][2]["interval_kind"]=="symmetric conformal interval"
    with pytest.raises(ValueError,match="boundary"):
        replay(raw,m,out,**(q|{"service_date":"2025-02-01"}))
    with pytest.raises(ValueError,match="absent"):
        replay(raw,m,out,**(q|{"service_id":"nonexistent"}))


def test_manifest_source_and_corruption_checks(bundle,tmp_path):
    raw,out=bundle
    with pytest.raises(ValueError,match="data source"):
        load_manifest(out,"historical")
    m=load_manifest(out,"synthetic")
    for v in VARIANTS:
        model=load_model(out,m,v)
        assert list(model.feature_names_)==m["models"][v]["features"]
    import shutil
    copy=tmp_path/"corrupt"
    shutil.copytree(out,copy)
    path=copy/m["models"][VARIANTS[0]]["file"]
    with path.open("ab") as f:
        f.write(b"bad")
    with pytest.raises(ValueError,match="checksum"):
        load_manifest(copy,"synthetic")
