from copy import deepcopy
import json
import shutil

import pytest

from railnet.generalization import CANDIDATES, HORIZONS
from railnet.generalization_replay import load_bundle, replay, expected_features
from railnet.replay import origins
from railnet.segments import demo_stops
from railnet.train_only import fit_release


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    pytest.importorskip("catboost")
    import railnet.train_only as training
    raw=demo_stops(days=243,services_per_day=4,stations=tuple("ABCDEFG"))
    past=raw.loc[raw.service_date.lt("2025-07-01")].copy()
    out=tmp_path_factory.mktemp("v09")/"models"

    # Synthetic test-only gate inputs exercise all four inference branches.
    # This is not a measured model-performance result. The actual models
    # are still fit on the generated training rows and calibrated on June.
    errors={1:(1.,1.01,.9,.91),2:(1.,1.01,.9,.8),
            3:(1.,1.01,1.02,1.03),5:(1.,.9,.95,.94)}
    def scores(frame,predictions):
        return {str(h):{"rows":1000,"late_rows":150,
                         "mae":dict(zip(CANDIDATES,errors[h])),
                         "late_mae":dict(zip(CANDIDATES,[2.]*4))}
                for h in HORIZONS}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(training,"score_horizons",scores)
        fit_release(past,"synthetic",first_month="2025-01-01",
                    iterations=3,directory=out)
    return raw,out


def query(raw):
    a=origins(raw,"2025-07-01","A",limit=1)[0]
    return {"service_date":"2025-07-01","service_id":a["service_id"],
            "origin_stop_id":a["origin_stop_id"]}


def test_verified_bundle_and_all_inference_branches(bundle):
    raw,out=bundle
    m=load_bundle(out,"synthetic")
    assert set(m["selected"].values())==set(CANDIDATES)
    for k,v in m["models"].items():
        assert v["features"]==expected_features(k)
    a=replay(raw,m,out,coverage=.9,**query(raw))
    b=replay(raw,m,out,coverage=.95,**query(raw))
    assert a["model_version"]=="0.9" and a["declared_holdout_period"]
    assert a["source_kind"]=="synthetic"
    assert [r["stations_ahead"] for r in a["forecasts"]]==list(HORIZONS)
    assert set(r["selected_model"] for r in a["forecasts"])==set(CANDIDATES)
    for x,y in zip(a["forecasts"],b["forecasts"]):
        assert x["predicted_delay_minutes"]==y["predicted_delay_minutes"]
        assert y["raw_interval_delay_minutes"][0]<=x["raw_interval_delay_minutes"][0]+1e-10
        assert y["raw_interval_delay_minutes"][1]>=x["raw_interval_delay_minutes"][1]-1e-10
        assert not x["network_context_used"]
    p=a["forecasts"][2]
    assert p["selected_model"]=="persistence"
    assert p["predicted_delay_minutes"]==a["observed_origin_delay_minutes"]


def test_future_target_outcomes_do_not_affect_replay(bundle):
    raw,out=bundle
    m=load_bundle(out,"synthetic")
    q=query(raw)
    a=replay(raw,m,out,**q)
    changed=raw.copy()
    future=changed.service_id.eq(q["service_id"]) & changed.station.ne("A")
    changed.loc[future,"arrival_delay"]="80"
    changed.loc[future,"departure_delay"]="90"
    changed.loc[future,"arrival_cancelled"]="true"
    changed.loc[future,"departure_cancelled"]="true"
    assert replay(changed,m,out,**q)==a
    with pytest.raises(ValueError,match="boundary"):
        replay(raw,m,out,**(q|{"service_date":"2025-06-30"}))
    with pytest.raises(ValueError,match="coverage"):
        replay(raw,m,out,coverage=.93,**q)


def test_manifest_tampering_and_source_mismatch(bundle,tmp_path):
    raw,out=bundle
    with pytest.raises(ValueError,match="source kind"):
        load_bundle(out,"historical")
    dest=tmp_path/"tampered"
    shutil.copytree(out,dest)
    m=json.loads((dest/"manifest.json").read_text())
    bad=deepcopy(m)
    bad["selected"]["1"]="trajectory_catboost"
    (dest/"manifest.json").write_text(json.dumps(bad))
    with pytest.raises(ValueError,match="frozen development"):
        load_bundle(dest,"synthetic")
    bad=deepcopy(m)
    spec=bad["interval_calibration"]["1"]["0.9"]
    spec["groups"]["already_late"]["extra_minutes"]=-1
    (dest/"manifest.json").write_text(json.dumps(bad))
    with pytest.raises(ValueError,match="margins"):
        load_bundle(dest,"synthetic")
    (dest/"manifest.json").write_text(json.dumps(m))
    with (dest/m["models"]["timetable_catboost"]["file"]).open("ab") as f:
        f.write(b"bad")
    with pytest.raises(ValueError,match="checksum"):
        load_bundle(dest,"synthetic")
