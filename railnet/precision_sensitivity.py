"""Outcome-free precision sensitivity of the exact frozen model on recorded inputs.

Floor and nearest-minute encodings are hypothetical, predeclared perturbations,
not candidate models. The issue clock, runtime and all categorical features stay
unchanged. Never choose an encoding using this report or rewrite a prediction.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from .generalization import COVERAGES,HORIZONS,risk_bounds
from .generalization_replay import expected_features
from .horizons import feature_frame
from .prediction_ledger import get_cohort,records
from .prospective import FrozenPredictor,feature_rows,normalize,digest,stamp

ENCODINGS=("floor_minute","nearest_minute")


def encode_delay(value,variant):
    if not math.isfinite(value):
        raise ValueError("Nonfinite delay")
    if variant=="floor_minute":
        return float(math.floor(value))
    if variant=="nearest_minute":
        # Explicit half-up tie rule, including negative values.
        return float(math.floor(value+.5))
    raise ValueError("Unknown sensitivity encoding")


def alternative(predictor,row,variant):
    h=int(row.horizon.iloc[0])
    x=feature_frame(row)
    if list(x.columns)!=expected_features("timetable_catboost"):
        raise ValueError("Wrong sensitivity feature order")
    base=encode_delay(float(x.up_dep_delay.iloc[0]),variant)
    x=x.assign(up_dep_delay=base)
    q=np.asarray(predictor.models["timetable_catboost"].predict(x),dtype=float)+base
    if q.shape!=(1,3) or not np.isfinite(q).all():
        raise ValueError("Invalid alternative quantiles")
    point=float(q[0,1])
    intervals={}
    for c in COVERAGES:
        lo,hi=risk_bounds(q,np.asarray([base]),predictor.manifest["interval_calibration"][str(h)][str(c)])
        low,high=float(lo[0]),float(hi[0])
        if not low<=point<=high:
            raise ValueError("Invalid alternative interval")
        intervals[str(c)]=[low,high]
    return point,base,intervals


def summarize(rows):
    if not rows:
        return {"rows":0,"fractional_origin_rows":0,"mean_absolute_point_change_minutes":None,
                "median_absolute_point_change_minutes":None,"p90_absolute_point_change_minutes":None,
                "max_absolute_point_change_minutes":None,"mean_signed_point_change_minutes":None,
                "over_one_minute_rows":0,"risk_group_changes":0,
                "hypothetical_noncausal_arrivals":0,"mean_interval_width_change_minutes":None}
    delta=np.asarray([r["delta"] for r in rows],dtype=float)
    a=np.abs(delta)
    return {"rows":len(rows),"fractional_origin_rows":sum(r["fractional"] for r in rows),
            "mean_absolute_point_change_minutes":float(a.mean()),
            "median_absolute_point_change_minutes":float(np.quantile(a,.5)),
            "p90_absolute_point_change_minutes":float(np.quantile(a,.9)),
            "max_absolute_point_change_minutes":float(a.max()),
            "mean_signed_point_change_minutes":float(delta.mean()),
            "over_one_minute_rows":int(np.sum(a>1)),
            "risk_group_changes":sum(r["risk_changed"] for r in rows),
            "hypothetical_noncausal_arrivals":sum(r["noncausal"] for r in rows),
            "mean_interval_width_change_minutes":{str(c):float(np.mean([r["width_delta"][str(c)] for r in rows]))
                                                   for c in COVERAGES}}


def audit(cohort,items,predictor):
    if (cohort["bundle_sha256"]!=predictor.bundle_sha256 or
        predictor.manifest["source_kind"]!="historical" or
        cohort["source_kind"]!="external_adapter" or
        set(predictor.manifest["selected"].values())!={"timetable_catboost"}):
        raise ValueError("Require the unchanged historical timetable-only bundle and matching external cohort")
    changes={str(h):{v:[] for v in ENCODINGS} for h in HORIZONS}
    ignored={}
    n=0
    for item in items:
        n+=1
        req=normalize(item["request"])
        original=item["prediction"]
        if (original["bundle_sha256"]!=predictor.bundle_sha256 or
            original["input_sha256"]!=digest(req) or
            item["cohort_id"]!=cohort["cohort_id"]):
            raise ValueError("Recorded prediction identity mismatch")
        if [r["horizon"] for r in original["forecasts"]]!=list(HORIZONS):
            raise ValueError("Unexpected recorded horizon set")
        replay=predictor.predict(req,decision_time=original["decision_time"])
        features=feature_rows(req)
        for saved,raw in zip(original["forecasts"],replay["forecasts"]):
            status=saved["status"]
            if status!="estimated":
                ignored[status]=ignored.get(status,0)+1
                continue
            h=saved["horizon"]
            row=features.loc[features.horizon.eq(h)]
            if len(row)!=1 or raw["status"]!="estimated" or raw["horizon"]!=h:
                raise ValueError("Could not reproduce recorded forecast")
            if (saved["feature_sha256"]!=raw["feature_sha256"] or
                saved["station"]!=raw["station"] or saved["scheduled_arrival"]!=raw["scheduled_arrival"] or
                saved["persistence_delay_minutes"]!=raw["persistence_delay_minutes"] or
                not math.isclose(saved["predicted_delay_minutes"],raw["predicted_delay_minutes"],abs_tol=1e-8,rel_tol=0) or
                any(not np.allclose(saved["intervals_delay_minutes"][str(c)],raw["intervals_delay_minutes"][str(c)],atol=1e-8,rtol=0)
                    for c in COVERAGES)):
                raise ValueError("Frozen model cannot reproduce original point/intervals")
            base=float(row.up_dep_delay.iloc[0])
            for variant in ENCODINGS:
                point,encoded,intervals=alternative(predictor,row,variant)
                arrival=pd.Timestamp(saved["scheduled_arrival"])+pd.Timedelta(minutes=point)
                width={}
                for c in COVERAGES:
                    k=str(c)
                    width[k]=(intervals[k][1]-intervals[k][0])-(saved["intervals_delay_minutes"][k][1]-saved["intervals_delay_minutes"][k][0])
                changes[str(h)][variant].append({"delta":point-saved["predicted_delay_minutes"],
                    "fractional":abs(base-round(base))>1e-8,
                    "risk_changed":(base>=5)!=(encoded>=5),
                    "noncausal":arrival<=pd.Timestamp(item["recorded_at"]),
                    "width_delta":width})
    return {"schema":"railnet-precision-sensitivity-1","cohort":cohort,
            "bundle_sha256":predictor.bundle_sha256,"recorded_origins":n,
            "ignored_nonestimated_horizons":ignored,
            "results":{h:{v:summarize(rows) for v,rows in variants.items()} for h,variants in changes.items()},
            "protocol":"perturb only observed origin delay; floor and half-up nearest integer; no target labels; frozen model and original forecast preserved",
            "limitations":"Descriptive sensitivity only. It cannot determine the archive's rounding semantics, validate a different encoding, or justify model selection. No outcome labels were loaded."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--db",type=Path,required=True)
    a.add_argument("--cohort",required=True)
    a.add_argument("--model-dir",type=Path,required=True)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    if not args.db.is_file():
        a.error("Private prediction ledger does not exist")
    predictor=FrozenPredictor(args.model_dir,"historical")
    with closing(sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        cohort=get_cohort(conn,args.cohort)
        report=audit(cohort,records(conn,args.cohort),predictor)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as f:
        f.write(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
