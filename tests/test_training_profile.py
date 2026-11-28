from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from railnet.training_profile import numeric_profile,summarize,verified_inputs
from railnet.horizons import build_horizons
from railnet.segments import demo_stops
from railnet.train_only import sha256


def test_numeric_profile_reports_fractional_precision_and_rejects_bad_values():
    p=numeric_profile([0.,1.,1.5,2.])
    assert p["rows"]==4 and p["fraction_noninteger"]==.25
    assert p["min"]==0 and p["max"]==2
    for values in ([],[float("nan")],[float("inf")]):
        with pytest.raises(ValueError):
            numeric_profile(values)


def test_feature_profile_matches_horizon_rows_and_known_category_support():
    raw=demo_stops(2,4,stations=tuple("ABCDEFG"))
    raw["operator"]="NS"
    raw["service_type"]="Intercity"
    p=build_horizons(raw)
    result=summarize(p)
    assert sum(r["rows"] for r in result.values())==len(p)
    for h,v in result.items():
        assert v["ns_ic_sprinter_support"]==v["rows"]
        assert v["operator_type_support"]==[{"operator":"NS","service_type":"Intercity","rows":v["rows"]}]
        assert v["numeric"]["up_dep_delay"]["fraction_noninteger"]==0
        assert v["categorical_cardinality"]["leg"]>0
        assert sum(v["station_support"]["up_station"].values())==v["rows"]
        assert sum(v["station_support"]["station"].values())==v["rows"]
        assert sum(r["rows"] for r in v["operator_type_leg_support"])==v["rows"]
        assert all(r["operator"]=="NS" and r["service_type"]=="Intercity" for r in v["operator_type_leg_support"])
    with pytest.raises(ValueError,match="four"):
        summarize(p.loc[p.horizon.eq(1)])


def test_provenance_requires_exact_training_months_and_checksums(tmp_path):
    a=tmp_path/"services-2024-12.csv.gz"
    b=tmp_path/"services-2025-01.csv.gz"
    a.write_bytes(b"fixture-1")
    b.write_bytes(b"fixture-2")
    m={"first_month":"2024-09-01","provenance":{"sample_mod":48,
        "inputs":[{"file":p.name,"sha256":sha256(p)} for p in (a,b)]}}
    start,end,mod=verified_inputs([a,b],m)
    assert str(start.date())=="2024-12-01"
    assert str(end.date())=="2025-02-01"
    assert mod==48
    with pytest.raises(ValueError,match="exact"):
        verified_inputs([a],m)
    with pytest.raises(ValueError,match="exact"):
        verified_inputs([a,b,tmp_path/"services-2025-03.csv.gz"],m)
    b.write_bytes(b"changed")
    with pytest.raises(ValueError,match="checksum"):
        verified_inputs([a,b],m)
