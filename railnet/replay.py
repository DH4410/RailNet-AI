"""Replay a trained RailNet v0.8 model at an archived observed departure.

This is not a live timetable or real-time event collector. Only load model
bundles from trusted RailNet runs. Checksums check integrity, not trust.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .horizons import HORIZONS, build_horizons
from .network import context_features, observed_departures
from .segments import demo_stops, read_archive
from .trajectory import trajectory_features
from .trajectory_ablation import VARIANTS, LAGS, LATENCY, WINDOWS, forecast, design, calibrated_bounds

BASELINES=("scheduled_zero","persistence","segment_adjusted")


def load_manifest(directory,source_kind):
    p=Path(directory)/"manifest.json"
    m=json.loads(p.read_text(encoding="utf-8"))
    if m.get("schema")!="railnet-arrival-research-0.8" or m.get("source_kind")!=source_kind:
        raise ValueError("Wrong manifest schema or data source; synthetic and historical cannot mix")
    if tuple(m["horizons"])!=HORIZONS or set(m["models"])!=set(VARIANTS):
        raise ValueError("Unexpected manifest model set")
    if set(m["selection"])!=set(map(str,HORIZONS)):
        raise ValueError("Unexpected horizon selections")
    if (m["history_lags"],m["latency_minutes"],tuple(m["windows_minutes"]))!=(LAGS,LATENCY,WINDOWS):
        raise ValueError("Incompatible feature settings")
    dates=[pd.Timestamp(m[k]).normalize() for k in ("training_through","validation_through",
           "calibration_through","earliest_evaluation_issue_date")]
    if not all(a<b for a,b in zip(dates,dates[1:])):
        raise ValueError("Invalid manifest dates")
    for h,s in m["selection"].items():
        if s["selected"] not in VARIANTS+BASELINES:
            raise ValueError("Unknown selected model")
        radius=float(s["symmetric_radius_minutes"])
        if not np.isfinite(radius) or radius<0:
            raise ValueError("Invalid interval radius")
    for k,v in m["models"].items():
        if v["file"]!=k+".cbm":
            raise ValueError("Unexpected model filename")
        f=Path(directory)/v["file"]
        with f.open("rb") as stream:
            digest=hashlib.file_digest(stream,"sha256").hexdigest()
        if digest!=v["sha256"]:
            raise ValueError("Model checksum mismatch: "+k)
    return m


def load_model(directory,manifest,variant):
    from catboost import CatBoostRegressor
    from catboost import __version__ as version
    if manifest["catboost_version"]!=version:
        raise ValueError("Use the CatBoost version recorded in the model manifest")
    model=CatBoostRegressor()
    model.load_model(str(Path(directory)/(variant+".cbm")),format="cbm")
    if list(model.feature_names_)!=manifest["models"][variant]["features"]:
        raise ValueError("Model feature metadata mismatch")
    return model


def origins(raw,service_date,station=None,limit=20):
    """List observed departures from the context sample, with usable origin IDs."""
    if not 1<=limit<=100:
        raise ValueError("Limit must be 1..100")
    day=pd.Timestamp(service_date).date().isoformat()
    raw=raw.loc[raw.service_date.eq(day)].copy()
    if raw.empty:
        return []
    p=build_horizons(raw)
    p=p.drop_duplicates(["day","service_id","up_stop_id"])
    if station:
        p=p.loc[p.up_station.eq(station.upper())]
    p=p.sort_values(["issue_time","service_id","up_stop_id"]).head(limit)
    return [{"service_id":str(r.service_id),"origin_stop_id":str(r.up_stop_id),
             "station":r.up_station,"issue_time":r.issue_time.isoformat()}
            for r in p.itertuples()]


def replay(raw, manifest, directory, *, service_date,service_id,origin_stop_id):
    """Generate selected per-horizon predictions from the observed origin only."""
    day=pd.Timestamp(service_date).normalize()
    earliest=pd.Timestamp(manifest["earliest_evaluation_issue_date"])
    if day<earliest:
        raise ValueError("Replay date precedes the model's evaluation boundary")
    focal=raw.loc[raw.service_date.eq(day.date().isoformat())&
                  raw.service_id.astype(str).eq(str(service_id))].copy()
    if focal.empty:
        raise ValueError("Service is absent from the archive context sample")
    pairs=build_horizons(focal)
    pairs=pairs.loc[pairs.up_stop_id.astype(str).eq(str(origin_stop_id))].copy()
    if pairs.empty:
        raise ValueError("No issueable forecast for that origin stop")
    pairs=pairs.drop(columns=["target_delay","label_valid"]).sort_values("horizon").reset_index(drop=True)
    earliest_utc=earliest.tz_localize("Europe/Amsterdam").tz_convert("UTC")
    if not pairs.issue_time.ge(earliest_utc).all():
        raise ValueError("Observed issue time precedes evaluation boundary")
    events=observed_departures(raw)
    ctx=context_features(pairs,events,manifest["topology"],windows=WINDOWS,
                         latency_minutes=LATENCY,exclude_focal=True)
    hist=trajectory_features(pairs,focal,lags=LAGS,latency_minutes=LATENCY)
    offsets={tuple(row["key"]):float(row["offset"]) for row in manifest["segment_offsets"]}
    models={}
    results=[]
    for i,r in pairs.iterrows():
        h=int(r.horizon)
        spec=manifest["selection"][str(h)]
        winner=spec["selected"]
        p=pairs.loc[[i]]
        if winner in VARIANTS:
            if winner not in models:
                models[winner]=load_model(directory,manifest,winner)
            x=design(p,ctx.loc[[i]],hist.loc[[i]],winner)
            if list(x.columns)!=manifest["models"][winner]["features"]:
                raise ValueError("Inference feature order mismatch")
            q=forecast(models[winner],p,ctx.loc[[i]],hist.loc[[i]],winner)
            center=float(q[0,1])
            lo,hi=calibrated_bounds(q,[r.up_dep_delay],
                                    spec["quantile_calibration"][winner])
            low,high=float(lo[0]),float(hi[0])
            interval_kind="origin-risk-stratified conformal quantiles"
        else:
            if winner=="scheduled_zero":
                center=0.
            elif winner=="persistence":
                center=float(r.up_dep_delay)
            elif winner=="segment_adjusted":
                key=(h,r.operator,r.service_type,r.leg)
                center=float(r.up_dep_delay)+offsets.get(key,float(manifest["segment_medians"][str(h)]))
            else:
                raise ValueError("Unknown selected model")
            radius=float(spec["symmetric_radius_minutes"])
            low,high=center-radius,center+radius
            interval_kind="symmetric conformal interval"
        if not np.isfinite([center,low,high]).all() or not low<=center<=high:
            raise ValueError("Nonfinite or inconsistent forecast")
        arrival=r.scheduled_arrival+pd.Timedelta(minutes=center)
        lower=r.scheduled_arrival+pd.Timedelta(minutes=low)
        upper=r.scheduled_arrival+pd.Timedelta(minutes=high)
        # Preserve the raw benchmark delay outputs; flag impossible point
        # estimates and explicitly floor the displayed lower arrival bound.
        valid=arrival>r.issue_time
        results.append({"stations_ahead":h,"station":r.station,
                        "scheduled_arrival":r.scheduled_arrival.isoformat(),
                        "selected_model":winner,"predicted_delay_minutes":center,
                        "raw_interval_delay_minutes":[low,high],
                        "predicted_arrival":arrival.isoformat() if valid else None,
                        "arrival_interval":[max(lower,r.issue_time).isoformat(),upper.isoformat()]
                        if valid else None,
                        "lower_arrival_bound_floored_at_issue":bool(valid and lower<r.issue_time),
                        "status":"estimated" if valid else "abstained_noncausal_point",
                        "nominal_coverage":.9,"interval_kind":interval_kind,
                        "prior_departure_count":int(hist.loc[i,"prior_known_count"]),
                        "origin_context_departures_60m":int(ctx.loc[i,"origin_60m_count"]),
                        "origin_neighbor_departures_60m":int(ctx.loc[i,"origin_neighbors_60m_count"])})
    return {"source_kind":manifest["source_kind"],"mode":"historical_archive_replay"
            if manifest["source_kind"]=="historical" else "synthetic_replay",
            "service_date":day.date().isoformat(),"service_id":str(service_id),
            "origin_stop_id":str(origin_stop_id),"origin":pairs.up_station.iloc[0],
            "issue_time":pairs.issue_time.iloc[0].isoformat(),
            "observed_origin_delay_minutes":float(pairs.up_dep_delay.iloc[0]),
            "forecasts":results,
            "limitations":"Conditional on completed arrival; not a cancellation forecast or live travel advice. Model and event availability are reconstructed; interval coverage is empirical."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--model-dir",type=Path,required=True)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--date")
    a.add_argument("--station")
    a.add_argument("--list",action="store_true",dest="list_origins")
    a.add_argument("--service-id")
    a.add_argument("--origin-stop-id")
    a.add_argument("--output",type=Path)
    args=a.parse_args(argv)
    kind="synthetic" if args.synthetic else "historical"
    manifest=load_manifest(args.model_dir,kind)
    if args.synthetic:
        if args.inputs:
            a.error("Cannot combine synthetic fixture and archive inputs")
        raw=demo_stops(days=75,services_per_day=16,stations=tuple("ABCDEFG"))
        date=args.date or "2025-03-05"
    else:
        if not args.inputs or not args.date:
            a.error("Historical replay needs archive files and --date")
        modulus=manifest.get("sampling",{}).get("context_mod")
        if not isinstance(modulus,int) or isinstance(modulus,bool) or modulus<1:
            a.error("Missing context sampling settings")
        raw=read_archive(args.inputs,modulus)
        date=args.date
    if args.list_origins:
        result={"source_kind":kind,"date":date,"origins":origins(raw,date,args.station)}
    else:
        service,stop=args.service_id,args.origin_stop_id
        if args.synthetic and service is None and stop is None:
            available=origins(raw,date,args.station,limit=1)
            if not available:
                a.error("No observed origin on the selected date")
            service,stop=available[0]["service_id"],available[0]["origin_stop_id"]
        if not service or not stop:
            a.error("Choose --service-id and --origin-stop-id from --list")
        result=replay(raw,manifest,args.model_dir,service_date=date,
                      service_id=service,origin_stop_id=stop)
    output=json.dumps(result,indent=2,allow_nan=False)+"\n"
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(output,encoding="utf-8")
    print(output,end="")


if __name__=="__main__":
    main()
