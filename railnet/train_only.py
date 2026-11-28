"""Create a v0.9 research bundle using only the six pre-holdout months.

The release procedure has no final-test data input. It uses the same fixed
development gates, final training and calibration as the v0.9 benchmark.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from .forecast import SOURCE
from .generalization import (
    CANDIDATES, LEARNED, COVERAGES, HORIZONS, MIN_LATE_ROWS, MIN_RELATIVE_GAIN,
    MAX_LATE_REGRESSION, MIN_GROUP_CALIBRATION, check_calendar, plan, phase,
    designs, fit_candidates, predict_candidates, score_horizons, stable_choice,
    risk_calibration
)
from .horizons import build_horizons
from .segments import read_archive, demo_stops


def sha256(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def fit_release(raw, source_kind, *, first_month="2024-09-01", iterations=120,
                directory, provenance=None):
    """Fit on development/training/calibration only; reject any test dates."""
    if source_kind not in {"synthetic","historical"} or iterations<1:
        raise ValueError("Invalid source or iterations")
    protocol=plan(first_month)
    check_calendar(raw,first_month,protocol["test_start"])
    out=Path(directory)
    if out.exists():
        raise FileExistsError("Use a new model bundle directory")
    pairs=build_horizons(raw)
    x=designs(pairs,raw)
    development=[]
    for fold in protocol["development"]:
        train,ta=phase(pairs,fold["train_start"],fold["validation_start"])
        val,va=phase(pairs,fold["validation_start"],fold["validation_end"])
        fitted=fit_candidates(train,x,iterations)
        pv=predict_candidates(val,x,fitted)
        development.append({"train":ta,"validation":va,"scores":score_horizons(val,pv)})
        del fitted,pv,train,val
    selected,trace=stable_choice([f["scores"] for f in development])
    train,ta=phase(pairs,protocol["final_train_start"],protocol["calibration_start"])
    fitted=fit_candidates(train,x,iterations)
    cal,ca=phase(pairs,protocol["calibration_start"],protocol["test_start"])
    pc=predict_candidates(cal,x,fitted)
    calibration={}
    for h in HORIZONS:
        key=str(h)
        c=cal.horizon.eq(h).to_numpy()
        calibration[key]={}
        for coverage in COVERAGES:
            calibration[key][str(coverage)]=risk_calibration(
                cal.target_delay.to_numpy(dtype=float)[c],pc[selected[key]][c],
                cal.up_dep_delay.to_numpy(dtype=float)[c],coverage)
    import catboost
    medians,offsets,models=fitted
    out.mkdir(parents=True,exist_ok=False)
    exports={}
    for variant in sorted(set(selected.values())&set(LEARNED)):
        path=out/(variant+".cbm")
        models[variant].save_model(str(path),format="cbm")
        exports[variant]={"file":path.name,"sha256":sha256(path),
                          "features":list(models[variant].feature_names_)}
    manifest={"schema":"railnet-generalization-0.9","source_kind":source_kind,
              "source":SOURCE if source_kind=="historical" else "generated fixture",
              "catboost_version":catboost.__version__,
              "selection_protocol":"three rolling months; sequential simplicity gate",
              "first_month":str(pd.Timestamp(first_month).date()),
              "earliest_evaluation_issue_date":str(protocol["test_start"].date()),
              "planned_holdout_end_exclusive":str(protocol["test_end"].date()),
              "final_test_rows_loaded":0,
              "horizons":list(HORIZONS),"nominal_coverages":list(COVERAGES),
              "iterations":iterations,"candidates":list(CANDIDATES),
              "thresholds":{"minimum_mean_relative_mae_gain":MIN_RELATIVE_GAIN,
                            "maximum_late_relative_deterioration":MAX_LATE_REGRESSION,
                            "minimum_late_rows_per_fold":MIN_LATE_ROWS,
                            "minimum_group_calibration_rows":MIN_GROUP_CALIBRATION},
              "selected":selected,"selection_trace":trace,"development":development,
              "final_training":ta,"calibration_phase":ca,"interval_calibration":calibration,
              "models":exports,
              "segment_medians":{str(k):float(v) for k,v in medians.items()},
              "segment_offsets":[{"key":[int(k[0]),*map(str,k[1:])],"offset":float(v)}
                                  for k,v in offsets.items()],
              "feature_contract":"timetable/current confirmed departure; optional causal 3-stop history and dwell",
              "provenance":provenance or {},
              "limitations":"Research bundle; not live or a cancellation model. No final holdout rows were loaded. Historical validation is separate."}
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    return manifest


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs",nargs="*",type=Path)
    p.add_argument("--synthetic",action="store_true")
    p.add_argument("--sample-mod",type=int,default=48)
    p.add_argument("--iterations",type=int)
    p.add_argument("--model-dir",type=Path,required=True)
    args=p.parse_args(argv)
    if args.synthetic:
        if args.inputs:
            p.error("Do not combine fixture and archive inputs")
        first="2025-01-01"
        raw=demo_stops(days=181,services_per_day=16,stations=tuple("ABCDEFG"))
        kind="synthetic"
        iterations=20 if args.iterations is None else args.iterations
        provenance={"sample_mod":1,"inputs":[]}
    else:
        if len(args.inputs)!=6 or len({x.resolve() for x in args.inputs})!=6:
            p.error("Provide the six September 2024–February 2025 development/calibration archives only")
        if args.sample_mod<1:
            p.error("Sample modulus must be positive")
        first="2024-09-01"
        kind="historical"
        iterations=120 if args.iterations is None else args.iterations
        frames=[]
        dates=set()
        inputs=[]
        for path in args.inputs:
            f=read_archive([path],args.sample_mod)
            current=set(f.service_date.unique())
            if dates&current:
                p.error("Overlapping archive service dates")
            dates.update(current)
            frames.append(f)
            inputs.append({"file":path.name,"sha256":sha256(path),
                           "audit":f.attrs.get("archive_audit")})
        raw=pd.concat(frames,ignore_index=True)
        provenance={"sample_mod":args.sample_mod,"inputs":inputs}
    manifest=fit_release(raw,kind,first_month=first,iterations=iterations,
                         directory=args.model_dir,provenance=provenance)
    print(json.dumps({k:manifest[k] for k in ("schema","source_kind","selected","final_training",
                                             "calibration_phase","earliest_evaluation_issue_date",
                                             "final_test_rows_loaded","models")},indent=2))


if __name__=="__main__":
    main()
