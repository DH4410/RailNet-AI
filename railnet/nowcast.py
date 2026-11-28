"""Retrospective next-station arrival delay forecast.

Forecasts are conditioned on a known completed departure upstream. Evaluation
uses only valid completed arrivals; cancellation prediction is a separate task.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .forecast import SOURCE
from .segments import build_pairs, demo_stops, read_archive

KEYS = ["operator", "service_type", "leg"]


def features(pairs):
    """Use only the timetable and upstream departure observation."""
    hour = pairs.issue_hour.to_numpy(dtype=float)
    weekday = pairs.weekday.to_numpy(dtype=float)
    return np.column_stack([pairs.up_dep_delay, pairs.runtime,
                            np.sin(2*np.pi*hour/24), np.cos(2*np.pi*hour/24),
                            np.sin(2*np.pi*weekday/7), np.cos(2*np.pi*weekday/7),
                            (weekday>=5).astype(float)])


def fit_leg_offsets(train):
    """Train-only robust, shrunk typical delay change for a directed segment."""
    work = train.assign(delta=train.target_delay-train.up_dep_delay)
    prior = float(work.delta.median())
    table = work.groupby(KEYS, observed=True).delta.agg(["median","size"])
    estimates = (table["size"]*table["median"]+30*prior)/(table["size"]+30)
    return prior, estimates.to_dict()


def leg_predict(pairs, prior, offsets):
    delta = np.array([offsets.get(k,prior) for k in pairs[KEYS].itertuples(index=False,name=None)])
    return pairs.up_dep_delay.to_numpy(dtype=float)+delta


def phase_masks(pairs, validation_start, calibration_start, test_start, test_end):
    a,b,c,d = [pd.Timestamp(t).normalize() for t in
               (validation_start,calibration_start,test_start,test_end)]
    if not a<b<c<=d or pairs.day.max()<d:
        raise ValueError("Invalid or incomplete chronological experiment")
    day = pairs.day
    masks = {"train":day.le(a-pd.Timedelta(days=2)),
             "validation":day.between(a,b-pd.Timedelta(days=2)),
             "calibration":day.between(b,c-pd.Timedelta(days=2)),
             "test":day.between(c,d)}
    for name,m in masks.items():
        if pairs.loc[m & pairs.label_valid,"day"].nunique()<5:
            raise ValueError(f"{name} requires at least five scorable service dates")
    return masks


def mae(y,p):
    return float(np.mean(np.abs(y-p)))


def conformal_radius(y,p,coverage=.9):
    """Finite-sample split-conformal radius; no exchangeability guarantee here."""
    if not 0<coverage<1 or len(y)!=len(p) or len(y)==0:
        raise ValueError("Invalid calibration inputs")
    residual = np.sort(np.abs(np.asarray(y)-np.asarray(p)))
    rank = int(np.ceil((len(residual)+1)*coverage))
    if rank>len(residual):
        raise ValueError("Not enough calibration observations for coverage")
    return float(residual[rank-1])


def point_scores(y,p):
    e=p-y
    return {"mae_minutes":mae(y,p),"rmse_minutes":float(np.sqrt(np.mean(e**2))),
            "bias_minutes":float(np.mean(e)),
            "within_2_minutes":float(np.mean(np.abs(e)<=2)),
            "within_5_minutes":float(np.mean(np.abs(e)<=5)),
            "late_5min_classification_accuracy":float(np.mean((p>=5)==(y>=5)))}


def paired_mae_interval(y,p,base,dates,seed=42):
    """Paired circular three-service-day block bootstrap of MAE improvement."""
    diff=np.abs(y-base)-np.abs(y-p)
    daily=pd.DataFrame({"day":dates,"improvement":diff}).groupby("day")["improvement"].agg(["sum","count"])
    values=daily.to_numpy()
    n=len(values)
    if n<6:
        return None
    rng=np.random.default_rng(seed)
    starts=rng.integers(0,n,size=(1000,int(np.ceil(n/3))))
    idx=((starts[...,None]+np.arange(3))%n).reshape(1000,-1)[:,:n]
    samples=values[idx].sum(axis=1)
    return [float(v) for v in np.quantile(samples[:,0]/samples[:,1],[.025,.975])]


def evaluate(raw,source_kind,*,validation_start,calibration_start,test_start,test_end):
    if source_kind not in {"historical","synthetic"}:
        raise ValueError("Declare source kind")
    pairs=build_pairs(raw)
    masks=phase_masks(pairs,validation_start,calibration_start,test_start,test_end)
    phase={}
    for name,m in masks.items():
        p=pairs.loc[m]
        q=p.loc[p.label_valid]
        phase[name]={"issueable":len(p),"scorable":len(q),"from":str(p.day.min().date()),
                     "through":str(p.day.max().date()),"observed_median_delay":float(q.target_delay.median())}
    train,val,cal,test=(pairs.loc[masks[k]&pairs.label_valid].reset_index(drop=True)
                        for k in ("train","validation","calibration","test"))
    prior,offsets=fit_leg_offsets(train)
    model=HistGradientBoostingRegressor(loss="absolute_error",max_iter=120,max_leaf_nodes=15,
                  learning_rate=.07,l2_regularization=3,early_stopping=False,random_state=42)
    model.fit(features(train),train.target_delay.to_numpy(dtype=float))
    median=float(train.target_delay.median())

    def predictions(data):
        return {"scheduled_zero":np.zeros(len(data)),
                "global_median":np.full(len(data),median),
                "persistence":data.up_dep_delay.to_numpy(dtype=float),
                "segment_adjusted":leg_predict(data,prior,offsets),
                "boosted":model.predict(features(data))}
    pv=predictions(val)
    yv=val.target_delay.to_numpy(dtype=float)
    losses={k:mae(yv,p) for k,p in pv.items()}
    winner=min(losses,key=lambda k:(losses[k],k))
    pc=predictions(cal)[winner]
    radius=conformal_radius(cal.target_delay.to_numpy(dtype=float),pc)
    pt=predictions(test)
    y=test.target_delay.to_numpy(dtype=float)
    chosen=pt[winner]
    covered=np.abs(y-chosen)<=radius
    lead=(test.scheduled_arrival-test.issue_time).dt.total_seconds()/60
    buckets={"scheduled_arrival_already_passed":lead<=0,"0_to_5_minutes":(lead>0)&(lead<=5),
             "5_to_15_minutes":(lead>5)&(lead<=15),"over_15_minutes":lead>15}
    groups={}
    for key,mask in buckets.items():
        i=mask.to_numpy()
        if i.any():
            groups[key]={"rows":int(i.sum()),"mae_minutes":mae(y[i],chosen[i]),
                         "persistence_mae_minutes":mae(y[i],pt["persistence"][i]),
                         "interval_coverage":float(covered[i].mean())}
    return {"version":"0.5","source_kind":source_kind,
            "source":SOURCE if source_kind=="historical" else "generated fixture",
            "target":"next scheduled station arrival delay, minutes",
            "issue_time":"upstream scheduled departure plus recorded delay; archive reconstruction",
            "population":"known completed upstream departure and valid completed arrival; not all scheduled trains",
            "selection":"validation MAE; calibration separate; test untouched for selection",
            "phases":phase,"validation_mae_minutes":losses,"selected":winner,
            "test":{k:point_scores(y,p) for k,p in pt.items()},
            "selected_vs_persistence_mae_improvement_95pct":paired_mae_interval(y,chosen,pt["persistence"],test.day.to_numpy()),
            "interval":{"nominal_coverage":.9,"radius_minutes":radius,"mean_width_minutes":2*radius,
                        "test_coverage":float(covered.mean()),
                        "caveat":"time-correlated data; empirical coverage only"},
            "test_by_scheduled_lead":groups,"pair_audit":pairs.attrs["pair_audit"],
            "archive_audit":pairs.attrs["archive_audit"]}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--sample-mod",type=int,default=12)
    a.add_argument("--validation-start",default="2026-08-01")
    a.add_argument("--calibration-start",default="2026-09-01")
    a.add_argument("--test-start",default="2026-10-01")
    a.add_argument("--test-end",default="2026-10-31")
    a.add_argument("--output",type=Path,default=Path("reports/nowcast.json"))
    args=a.parse_args(argv)
    if args.synthetic:
        if args.inputs:
            a.error("Cannot combine synthetic fixture and archive inputs")
        raw,kind=demo_stops(),"synthetic"
        cut=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
                 test_start="2025-03-05",test_end="2025-03-16")
    else:
        raw,kind=read_archive(args.inputs,args.sample_mod),"historical"
        cut=dict(validation_start=args.validation_start,calibration_start=args.calibration_start,
                 test_start=args.test_start,test_end=args.test_end)
    result=evaluate(raw,kind,**cut)
    result["sample_mod"]=1 if args.synthetic else args.sample_mod
    result["inputs"]=[]
    for path in args.inputs:
        with path.open("rb") as f:
            result["inputs"].append({"file":path.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({k:result[k] for k in ("source_kind","phases","selected","test",
              "interval","selected_vs_persistence_mae_improvement_95pct","pair_audit")},indent=2))


if __name__=="__main__":
    main()
