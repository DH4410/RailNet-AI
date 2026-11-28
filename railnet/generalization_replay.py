"""Replay a holdout-free v0.9 research bundle, never retraining on query data."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .generalization import CANDIDATES, LEARNED, COVERAGES, HORIZONS, stable_choice, plan, risk_bounds
from .horizons import NUMERIC, CATEGORICAL, build_horizons, feature_frame
from .trajectory_ablation import HISTORY_COLUMNS
from .trajectory import trajectory_features
from .replay import origins
from .segments import read_archive, demo_stops
from .train_only import sha256


def expected_features(variant):
    if variant not in LEARNED:
        raise ValueError("Not a native model variant")
    return NUMERIC+CATEGORICAL+(HISTORY_COLUMNS if variant=="trajectory_catboost" else [])


def load_bundle(directory,source_kind):
    """Check integrity and the predeclared selection rule; trust only known runs."""
    directory=Path(directory)
    m=json.loads((directory/"manifest.json").read_text(encoding="utf-8"))
    if source_kind not in {"synthetic","historical"} or m.get("schema")!="railnet-generalization-0.9" or m.get("source_kind")!=source_kind:
        raise ValueError("Incompatible bundle schema or source kind")
    if m["final_test_rows_loaded"]!=0 or tuple(m["horizons"])!=HORIZONS or tuple(m["nominal_coverages"])!=COVERAGES:
        raise ValueError("Incompatible holdout or horizon contract")
    if tuple(m["candidates"])!=CANDIDATES:
        raise ValueError("Unexpected candidate family")
    protocol=plan(m["first_month"])
    if (m["earliest_evaluation_issue_date"]!=str(protocol["test_start"].date()) or
        m["planned_holdout_end_exclusive"]!=str(protocol["test_end"].date())):
        raise ValueError("Unexpected holdout boundary")
    selected,trace=stable_choice([f["scores"] for f in m["development"]])
    if selected!=m["selected"] or trace!=m["selection_trace"]:
        raise ValueError("Manifest selection does not follow the frozen development rule")
    expected=set(selected.values())&set(LEARNED)
    if set(m["models"])!=expected:
        raise ValueError("Unexpected native model set")
    for v,a in m["models"].items():
        if a["file"]!=v+".cbm" or a["features"]!=expected_features(v):
            raise ValueError("Unexpected model filename or feature order")
        if sha256(directory/a["file"])!=a["sha256"]:
            raise ValueError("Model checksum mismatch")
    for h in HORIZONS:
        for coverage in COVERAGES:
            spec=m["interval_calibration"][str(h)][str(coverage)]
            if spec["nominal_coverage"]!=coverage or set(spec["groups"])!={"already_late","other"}:
                raise ValueError("Unexpected interval contract")
            pooled=spec["pooled_extra_minutes"]
            extras=[g["extra_minutes"] for g in spec["groups"].values()]
            if not np.isfinite([pooled,*extras]).all() or pooled<0 or min(extras)<pooled:
                raise ValueError("Invalid conservative interval margins")
    return m


def load_native(directory,manifest,variant):
    from catboost import CatBoostRegressor,__version__
    if manifest["catboost_version"]!=__version__:
        raise ValueError("Use the CatBoost version recorded in the manifest")
    a=manifest["models"][variant]
    model=CatBoostRegressor()
    model.load_model(str(Path(directory)/a["file"]),format="cbm")
    if list(model.feature_names_)!=expected_features(variant):
        raise ValueError("Native model feature order mismatch")
    return model


def replay(raw,manifest,directory,*,service_date,service_id,origin_stop_id,coverage=.9):
    if coverage not in COVERAGES:
        raise ValueError("Choose a predeclared nominal coverage")
    day=pd.Timestamp(service_date).normalize()
    earliest=pd.Timestamp(manifest["earliest_evaluation_issue_date"])
    end=pd.Timestamp(manifest["planned_holdout_end_exclusive"])
    if day.tzinfo is not None or day<earliest:
        raise ValueError("Replay date precedes the evaluation boundary or has a timezone")
    focal=raw.loc[raw.service_date.eq(day.date().isoformat())&
                  raw.service_id.astype(str).eq(str(service_id))].copy()
    if focal.empty:
        raise ValueError("Service is absent from the supplied archive")
    pairs=build_horizons(focal)
    pairs=pairs.loc[pairs.up_stop_id.astype(str).eq(str(origin_stop_id))].copy()
    if pairs.empty:
        raise ValueError("No issueable forecast for that observed origin")
    pairs=pairs.drop(columns=["target_delay","label_valid"]).sort_values("horizon").reset_index(drop=True)
    earliest_utc=earliest.tz_localize("Europe/Amsterdam").tz_convert("UTC")
    end_utc=end.tz_localize("Europe/Amsterdam").tz_convert("UTC")
    if not pairs.issue_time.ge(earliest_utc).all():
        raise ValueError("Issue time precedes evaluation boundary")
    x=feature_frame(pairs)
    need_history=any(manifest["selected"][str(h)]=="trajectory_catboost" for h in pairs.horizon)
    history=trajectory_features(pairs,focal) if need_history else None
    offsets={tuple(row["key"]):float(row["offset"]) for row in manifest["segment_offsets"]}
    models={}
    results=[]
    for i,r in pairs.iterrows():
        h=int(r.horizon)
        winner=manifest["selected"][str(h)]
        if winner in LEARNED:
            if winner not in models:
                models[winner]=load_native(directory,manifest,winner)
            features=x.loc[[i]]
            if winner=="trajectory_catboost":
                features=pd.concat([features,history.loc[[i],HISTORY_COLUMNS]],axis=1)
            if list(features.columns)!=expected_features(winner):
                raise ValueError("Inference feature order mismatch")
            q=np.asarray(models[winner].predict(features),dtype=float)+r.up_dep_delay
        elif winner in ("persistence","segment_adjusted"):
            center=float(r.up_dep_delay)
            if winner=="segment_adjusted":
                key=(h,r.operator,r.service_type,r.leg)
                center+=offsets.get(key,float(manifest["segment_medians"][str(h)]))
            q=np.full((1,3),center)
        else:
            raise ValueError("Unknown frozen selection")
        if q.shape!=(1,3) or not np.isfinite(q).all():
            raise ValueError("Invalid native quantiles")
        spec=manifest["interval_calibration"][str(h)][str(coverage)]
        lo,hi=risk_bounds(q,np.array([r.up_dep_delay]),spec)
        center,low,high=float(q[0,1]),float(lo[0]),float(hi[0])
        if not np.isfinite([center,low,high]).all() or not low<=center<=high:
            raise ValueError("Invalid delay interval")
        arrival=r.scheduled_arrival+pd.Timedelta(minutes=center)
        lower=r.scheduled_arrival+pd.Timedelta(minutes=low)
        upper=r.scheduled_arrival+pd.Timedelta(minutes=high)
        valid=arrival>r.issue_time
        results.append({"stations_ahead":h,"station":r.station,
                        "scheduled_arrival":r.scheduled_arrival.isoformat(),
                        "selected_model":winner,"predicted_delay_minutes":center,
                        "raw_interval_delay_minutes":[low,high],
                        "predicted_arrival":arrival.isoformat() if valid else None,
                        "arrival_interval":[max(lower,r.issue_time).isoformat(),upper.isoformat()] if valid else None,
                        "lower_arrival_bound_floored_at_issue":bool(valid and lower<r.issue_time),
                        "status":"estimated" if valid else "abstained_noncausal_point",
                        "nominal_coverage":coverage,
                        "interval_kind":"risk-guarded split conformal",
                        "prior_departure_count":int(history.loc[i,"prior_known_count"])
                            if winner=="trajectory_catboost" else None,
                        "network_context_used":False})
    inside=day<end and bool(pairs.issue_time.lt(end_utc).all())
    return {"schema":"railnet-v09-replay-1","source_kind":manifest["source_kind"],
            "mode":"historical_archive_replay" if manifest["source_kind"]=="historical" else "synthetic_replay",
            "model_version":"0.9","declared_holdout_period":bool(inside),
            "service_date":day.date().isoformat(),"service_id":str(service_id),
            "origin_stop_id":str(origin_stop_id),"origin":pairs.up_station.iloc[0],
            "issue_time":pairs.issue_time.iloc[0].isoformat(),
            "observed_origin_delay_minutes":float(pairs.up_dep_delay.iloc[0]),
            "forecasts":results,
            "limitations":"Retrospective observed departure, conditional completed arrivals. Not live or cancellation prediction. Outside the declared holdout, accuracy is not established by this benchmark."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--model-dir",type=Path,required=True)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--date")
    a.add_argument("--station")
    a.add_argument("--list",dest="list_origins",action="store_true")
    a.add_argument("--service-id")
    a.add_argument("--origin-stop-id")
    a.add_argument("--coverage",type=float,choices=COVERAGES,default=.9)
    a.add_argument("--sample-mod",type=int,default=1,
                   help="Archive query sampling only; default searches all supplied services")
    a.add_argument("--output",type=Path)
    args=a.parse_args(argv)
    kind="synthetic" if args.synthetic else "historical"
    m=load_bundle(args.model_dir,kind)
    if args.synthetic:
        if args.inputs:
            a.error("Cannot combine synthetic fixture and archives")
        raw=demo_stops(days=243,services_per_day=16,stations=tuple("ABCDEFG"))
        date=args.date or "2025-07-01"
    else:
        if not args.inputs or not args.date:
            a.error("Provide public archive inputs and --date")
        raw=read_archive(args.inputs,args.sample_mod)
        date=args.date
    if args.list_origins:
        result={"source_kind":kind,"date":date,"origins":origins(raw,date,args.station)}
    else:
        sid,stop=args.service_id,args.origin_stop_id
        if args.synthetic and sid is None and stop is None:
            available=origins(raw,date,args.station,limit=1)
            if not available:
                a.error("No observed origin found")
            sid,stop=available[0]["service_id"],available[0]["origin_stop_id"]
        if not sid or not stop:
            a.error("Choose --service-id and --origin-stop-id from --list")
        result=replay(raw,m,args.model_dir,service_date=date,service_id=sid,
                      origin_stop_id=stop,coverage=args.coverage)
    output=json.dumps(result,indent=2,allow_nan=False)+"\n"
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(output,encoding="utf-8")
    print(output,end="")


if __name__=="__main__":
    main()
