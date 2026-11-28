"""Audit the exact frozen model's training feature support, without fitting.

Only the final training months are accepted, and only if their archive
checksums and sample settings match the trusted training-only manifest.
The output contains aggregate feature statistics, never train identities.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .generalization import HORIZONS, plan, phase, check_calendar
from .generalization_replay import load_bundle
from .horizons import CATEGORICAL, NUMERIC, build_horizons, feature_frame
from .prospective import digest
from .segments import read_archive
from .train_only import sha256

SCHEMA="railnet-training-feature-profile-2"


def numeric_profile(values):
    a=np.asarray(values,dtype=float)
    if a.ndim!=1 or not len(a) or not np.isfinite(a).all():
        raise ValueError("Expected finite nonempty feature sample")
    q=np.quantile(a,[0,.01,.5,.99,1])
    return {"rows":len(a),"min":float(q[0]),"p01":float(q[1]),"median":float(q[2]),
            "p99":float(q[3]),"max":float(q[4]),
            "fraction_noninteger":float(np.mean(np.abs(a-np.round(a))>1e-8))}


def summarize(frame):
    x=feature_frame(frame)
    if x.empty or set(x.horizon.unique())!=set(HORIZONS):
        raise ValueError("All four frozen forecast horizons are required")
    result={}
    for h in HORIZONS:
        p=x.loc[x.horizon.eq(h)]
        if p.empty:
            raise ValueError("Empty feature horizon")
        counts=p.groupby(["operator","service_type"],dropna=False).size()
        combinations=[{"operator":str(o),"service_type":str(t),"rows":int(n)}
                      for (o,t),n in counts.items()]
        routes=p.groupby(["operator","service_type","leg"],dropna=False).size()
        result[str(h)]={"rows":len(p),
            "numeric":{c:numeric_profile(p[c]) for c in NUMERIC},
            "categorical_cardinality":{c:int(p[c].nunique()) for c in CATEGORICAL},
            "operator_type_support":combinations,
            "station_support":{col:{str(k):int(n) for k,n in p[col].value_counts().items()}
                               for col in ("up_station","station")},
            "operator_type_leg_support":[{"operator":str(o),"service_type":str(t),"leg":str(l),"rows":int(n)}
                                         for (o,t,l),n in routes.items()],
            "ns_ic_sprinter_support":sum(a["rows"] for a in combinations
                if a["operator"]=="NS" and a["service_type"] in ("Intercity","Sprinter"))}
    return result


def verified_inputs(paths,manifest):
    """Match the two final-training source archives before reading CSV content."""
    dates=plan(manifest["first_month"])
    start=dates["final_train_start"]
    end=dates["calibration_start"]
    expected={f"services-{d:%Y-%m}.csv.gz" for d in pd.date_range(start,end-pd.Timedelta(days=1),freq="MS")}
    paths=list(map(Path,paths))
    if len(paths)!=len(expected) or {p.name for p in paths}!=expected:
        raise ValueError("Provide only the exact frozen final-training archive months")
    provenance=manifest["provenance"]
    source=provenance["inputs"]
    by_name={r["file"]:r["sha256"] for r in source}
    if len(by_name)!=len(source) or not expected<=set(by_name):
        raise ValueError("Missing or duplicate manifest archive provenance")
    mod=provenance["sample_mod"]
    if isinstance(mod,bool) or not isinstance(mod,int) or mod<1:
        raise ValueError("Invalid frozen sampling modulus")
    for p in paths:
        if sha256(p)!=by_name[p.name]:
            raise ValueError("Archive checksum mismatch: "+p.name)
    return start,end,mod


def profile(paths,manifest):
    if manifest.get("source_kind")!="historical" or manifest.get("final_test_rows_loaded")!=0:
        raise ValueError("Expected trusted holdout-free historical model")
    start,end,mod=verified_inputs(paths,manifest)
    raw=read_archive(paths,mod)
    check_calendar(raw,start,end)
    train,audit=phase(build_horizons(raw),start,end)
    if audit!=manifest["final_training"]:
        raise ValueError("Reconstructed training phase differs from frozen manifest")
    return {"schema":SCHEMA,"source_kind":"historical_training_inputs_only",
            "bundle_sha256":digest(manifest),"final_training":audit,
            "sample_mod":mod,"rows":len(train),"horizons":summarize(train),
            "limitations":"Aggregate frozen training feature support only; not model fitting, holdout evaluation or live accuracy. Counts represent forecasts, not unique trains."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("archives",nargs="+",type=Path)
    a.add_argument("--model-dir",type=Path,required=True)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    m=load_bundle(args.model_dir,"historical")
    report=profile(args.archives,m)
    out=json.dumps(report,indent=2,allow_nan=False)+"\n"
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(out,encoding="utf-8")
    print(json.dumps({"schema":report["schema"],"rows":report["rows"],
        "bundle_sha256":report["bundle_sha256"],"final_training":report["final_training"],
        "horizons":{h:{"rows":v["rows"],"ns_ic_sprinter_support":v["ns_ic_sprinter_support"],
                       "operator_type_support":v["operator_type_support"],
                       "departure_delay":v["numeric"]["up_dep_delay"],
                       "runtime":v["numeric"]["runtime"]}
                    for h,v in report["horizons"].items()}},indent=2))


if __name__=="__main__":
    main()
