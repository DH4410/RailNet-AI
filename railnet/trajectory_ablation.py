"""Factorial ablation of train history and station-network context.

Identical CatBoost training budgets, same service rows, temporal selection,
and separately calibrated intervals. All source data are retrospective.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .forecast import SOURCE
from .horizons import HORIZONS, CATEGORICAL, build_horizons
from .intervals import envelope, expansion, interval_scores
from .multihorizon import split_examples, fit_offsets, offset_prediction, choose_by_horizon
from .network import context_features
from .network_ablation import assemble, check_sampling, design as network_design
from .nowcast import mae, point_scores, conformal_radius, paired_mae_interval
from .segments import read_archive, demo_stops
from .trajectory import trajectory_features

VARIANTS = ("timetable_catboost", "graph_catboost", "trajectory_catboost",
            "trajectory_graph_catboost")
LAGS = 3
WINDOWS = (15, 60)
LATENCY = 2
MIN_CALIBRATION_ROWS = 100
HISTORY_COLUMNS = [
    f"prior_{k}_{metric}" for k in range(1,LAGS+1)
    for metric in ("delay_minutes","elapsed_minutes","delay_change_minutes")
] + ["prior_known_count","prior_mean_delay_minutes","origin_arrival_delay_minutes",
     "origin_observed_dwell_minutes","origin_dwell_delay_change_minutes"]


def design(pairs, network, history, variant):
    """Use a fixed whitelist and exactly matched timetable features."""
    if variant not in VARIANTS:
        raise ValueError("Unknown variant")
    if not network.index.equals(pairs.index) or not history.index.equals(pairs.index):
        raise ValueError("Context or history rows do not align")
    base = network_design(pairs,network,"graph_catboost" if variant in
                        ("graph_catboost","trajectory_graph_catboost") else "timetable_catboost")
    if variant in ("trajectory_catboost","trajectory_graph_catboost"):
        return pd.concat([base,history[HISTORY_COLUMNS].astype(float)],axis=1)
    return base


def fit(train, network, history, variant, iterations):
    from catboost import CatBoostRegressor
    y=(train.target_delay-train.up_dep_delay).to_numpy(dtype=float)
    model=CatBoostRegressor(loss_function="MultiQuantile:alpha=0.05,0.5,0.95",
        iterations=iterations,depth=6,learning_rate=.08,l2_leaf_reg=5,
        has_time=True,thread_count=2,random_seed=42,verbose=False,allow_writing_files=False)
    model.fit(design(train,network,history,variant),y,cat_features=CATEGORICAL)
    return model


def forecast(model,pairs,network,history,variant):
    q=np.asarray(model.predict(design(pairs,network,history,variant)),dtype=float)
    if q.shape!=(len(pairs),3) or not np.isfinite(q).all():
        raise ValueError("Invalid quantile predictions")
    return q+pairs.up_dep_delay.to_numpy(dtype=float)[:,None]


def risk_group(delay):
    """Predeclared, observed-origin groups, not groups based on target outcomes."""
    return np.where(np.asarray(delay,dtype=float)>=5,"already_late","other")


def calibrate_intervals(y,q,delay,minimum=MIN_CALIBRATION_ROWS):
    """Pooled and group-specific conservative CQR expansions, calibration only.

    Sparse groups fall back to the pooled value. No claim of exchangeability.
    """
    y=np.asarray(y,dtype=float)
    q=np.asarray(q,dtype=float)
    delay=np.asarray(delay,dtype=float)
    if q.shape!=(len(y),3) or delay.shape!=y.shape or minimum<1:
        raise ValueError("Invalid calibration inputs")
    lo,hi=envelope(q[:,0],q[:,2],q[:,1])
    pooled=expansion(y,lo,hi)
    groups={}
    g=risk_group(delay)
    for name in ("already_late","other"):
        idx=g==name
        n=int(idx.sum())
        groups[name]={"rows":n,"extra_minutes":expansion(y[idx],lo[idx],hi[idx])
                      if n>=minimum else pooled,"fallback":n<minimum}
    return {"pooled_extra_minutes":pooled,"groups":groups,"minimum_group_rows":minimum}


def calibrated_bounds(q,delay,calibration,*,stratified=True):
    q=np.asarray(q,dtype=float)
    delay=np.asarray(delay,dtype=float)
    if q.shape!=(len(delay),3):
        raise ValueError("Invalid forecast shape")
    lo,hi=envelope(q[:,0],q[:,2],q[:,1])
    if stratified:
        groups=risk_group(delay)
        extra=np.array([calibration["groups"][g]["extra_minutes"] for g in groups],dtype=float)
    else:
        extra=np.full(len(delay),calibration["pooled_extra_minutes"],dtype=float)
    if not np.isfinite(extra).all() or np.any(extra<0):
        raise ValueError("Invalid interval expansion")
    return lo-extra,hi+extra


def export_model(model, directory, variant):
    """Native CatBoost model, never a pickled Python object."""
    path=directory/(variant+".cbm")
    model.save_model(str(path),format="cbm")
    with path.open("rb") as f:
        digest=hashlib.file_digest(f,"sha256").hexdigest()
    return {"file":path.name,"sha256":digest,"features":list(model.feature_names_)}


def evaluate(targets, events, topology, source_kind, *, validation_start,
             calibration_start,test_start,test_end,iterations=180,model_dir=None):
    if source_kind not in {"historical","synthetic"} or iterations<1:
        raise ValueError("Invalid source or iterations")
    if model_dir is not None:
        model_dir=Path(model_dir)
        model_dir.mkdir(parents=True,exist_ok=False)
    pairs=build_horizons(targets)
    phases,audit=split_examples(pairs,validation_start=validation_start,
        calibration_start=calibration_start,test_start=test_start,test_end=test_end)
    joined=pd.concat(phases,names=["phase","row"],ignore_index=False)
    ctx=context_features(joined,events,topology,windows=WINDOWS,
                         latency_minutes=LATENCY,exclude_focal=True)
    hist=trajectory_features(joined,targets,lags=LAGS,latency_minutes=LATENCY)
    contexts={k:ctx.xs(k,level="phase").copy() for k in phases}
    histories={k:hist.xs(k,level="phase").copy() for k in phases}
    train=phases["train"]
    medians,offsets=fit_offsets(train)
    preds,quantiles={},{}
    for k in ("validation","calibration","test"):
        p=phases[k]
        preds[k]={"scheduled_zero":np.zeros(len(p)),
                  "persistence":p.up_dep_delay.to_numpy(dtype=float),
                  "segment_adjusted":offset_prediction(p,medians,offsets)}
        quantiles[k]={}
    exports={}
    for variant in VARIANTS:
        model=fit(train,contexts["train"],histories["train"],variant,iterations)
        for k in preds:
            q=forecast(model,phases[k],contexts[k],histories[k],variant)
            quantiles[k][variant]=q
            preds[k][variant]=q[:,1]
        if model_dir is not None:
            exports[variant]=export_model(model,model_dir,variant)
        del model
    winners,losses=choose_by_horizon(phases["validation"],preds["validation"])
    cal,test=phases["calibration"],phases["test"]
    yc=cal.target_delay.to_numpy(dtype=float)
    yt=test.target_delay.to_numpy(dtype=float)
    results,release_calibration={},{}
    comparisons_def=(
        ("trajectory_vs_timetable","trajectory_catboost","timetable_catboost"),
        ("graph_vs_timetable","graph_catboost","timetable_catboost"),
        ("combined_vs_graph","trajectory_graph_catboost","graph_catboost"),
        ("combined_vs_trajectory","trajectory_graph_catboost","trajectory_catboost"),
        ("combined_vs_timetable","trajectory_graph_catboost","timetable_catboost"))
    for h in HORIZONS:
        c=cal.horizon.eq(h).to_numpy()
        t=test.horizon.eq(h).to_numpy()
        y=yt[t]
        days=test.loc[t,"day"].to_numpy()
        pt={k:v[t] for k,v in preds["test"].items()}
        winner=winners[h]
        pred,base=pt[winner],pt["persistence"]
        cb=cal.up_dep_delay.to_numpy(dtype=float)[c]
        radius=conformal_radius(yc[c],preds["calibration"][winner][c])
        intervals={"selected_symmetric":{"radius_minutes":radius,
                    **interval_scores(y,pred-radius,pred+radius)}}
        cqr={}
        for v in VARIANTS:
            qc,qt=quantiles["calibration"][v][c],quantiles["test"][v][t]
            spec=calibrate_intervals(yc[c],qc,cb)
            cqr[v]=spec
            by_method={}
            for name,stratified in (("pooled",False),("stratified",True)):
                lo,hi=calibrated_bounds(qt,base,spec,stratified=stratified)
                scores=interval_scores(y,lo,hi)
                group_scores={}
                for group in ("already_late","other"):
                    i=risk_group(base)==group
                    if i.any():
                        group_scores[group]={"rows":int(i.sum()),**interval_scores(y[i],lo[i],hi[i])}
                by_method[name]={**scores,"by_origin_group":group_scores}
            intervals[v]={"calibration":spec,**by_method}
        release_calibration[str(h)]={"selected":winner,"symmetric_radius_minutes":radius,
                                     "quantile_calibration":cqr}
        comparisons={}
        for name,candidate,baseline in (*comparisons_def,
                     ("selected_vs_persistence",winner,"persistence")):
            comparisons[name]={"mae_improvement_minutes":mae(y,pt[baseline])-mae(y,pt[candidate]),
                  "paired_block_bootstrap_95pct":paired_mae_interval(y,pt[candidate],pt[baseline],days)}
        support=histories["test"].loc[t,"prior_known_count"].to_numpy()
        slices={}
        for key,i in {"already_late":base>=5,"other":base<5,
                      "prior_history_available":support>0,"prior_history_missing":support==0,
                      "all_three_prior_departures":support>=LAGS}.items():
            if i.any():
                slices[key]={"rows":int(i.sum()),"mae_minutes":{k:mae(y[i],p[i]) for k,p in pt.items()}}
        results[str(h)]={"test_rows":int(t.sum()),"selected":winner,
            "test":{k:point_scores(y,p) for k,p in pt.items()},
            "comparisons":comparisons,"nominal_interval_coverage":.9,"intervals":intervals,
            "slices":slices}
    report={"version":"0.8","source_kind":source_kind,
            "source":SOURCE if source_kind=="historical" else "generated fixture",
            "target":"arrival delay at 1/2/3/5 scheduled stops, conditional on completed arrival",
            "selection":"per-horizon validation MAE, with separate interval calibration",
            "context":"reconstructed observations; strict 2-minute latency proxy",
            "iterations":iterations,"phases":audit,"validation_mae_minutes":losses,
            "network":{"stations":len(topology),"directed_neighbor_links":sum(map(len,topology.values())),
                       "context_departure_events":len(events)},
            "history_support":{k:{"mean_prior_departures":float(v.prior_known_count.mean()),
                                  "fraction_with_prior":float(v.prior_known_count.gt(0).mean())}
                               for k,v in histories.items()},
            "horizon_audit":pairs.attrs["horizon_audit"],"results":results}
    if model_dir is not None:
        import catboost
        manifest={"schema":"railnet-arrival-research-0.8","source_kind":source_kind,
                  "catboost_version":catboost.__version__,"horizons":list(HORIZONS),
                  "training_through":audit["train"]["through"],
                  "validation_through":audit["validation"]["through"],
                  "calibration_through":audit["calibration"]["through"],
                  "earliest_evaluation_issue_date":test_start,"models":exports,
                  "selection":release_calibration,
                  "topology":{k:list(v) for k,v in topology.items()},
                  "segment_medians":{str(k):float(v) for k,v in medians.items()},
                  "segment_offsets":[{"key":[int(k[0]),*map(str,k[1:])],"offset":float(v)}
                                     for k,v in offsets.items()],
                  "latency_minutes":LATENCY,"history_lags":LAGS,"windows_minutes":list(WINDOWS),
                  "limitations":"Retrospective conditional completed-arrival forecast, not a live feed or cancellation model."}
        (model_dir/"manifest.json").write_text(json.dumps(manifest,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    return report


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--context-mod",type=int,default=4)
    a.add_argument("--target-mod",type=int,default=24)
    a.add_argument("--iterations",type=int)
    a.add_argument("--validation-start",default="2025-06-01")
    a.add_argument("--calibration-start",default="2025-07-01")
    a.add_argument("--test-start",default="2025-08-01")
    a.add_argument("--test-end",default="2025-08-31")
    a.add_argument("--output",type=Path,default=Path("reports/trajectory_ablation.json"))
    a.add_argument("--model-dir",type=Path)
    args=a.parse_args(argv)
    if args.synthetic:
        if args.inputs:
            a.error("Cannot combine synthetic fixture and archive inputs")
        frames=[demo_stops(days=75,services_per_day=16,stations=tuple("ABCDEFG"))]
        cm,tm=1,2
        kind="synthetic"
        cut=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
                 test_start="2025-03-05",test_end="2025-03-16")
    else:
        if not args.inputs or len({p.resolve() for p in args.inputs})!=len(args.inputs):
            a.error("Supply distinct archive files")
        cm,tm=args.context_mod,args.target_mod
        check_sampling(cm,tm)
        frames=(read_archive([p],cm) for p in args.inputs)
        kind="historical"
        cut=dict(validation_start=args.validation_start,calibration_start=args.calibration_start,
                 test_start=args.test_start,test_end=args.test_end)
    train_through=pd.Timestamp(cut["validation_start"])-pd.Timedelta(days=2)
    targets,events,topology,audits=assemble(frames,context_mod=cm,target_mod=tm,
                                         training_through=train_through)
    iterations=args.iterations if args.iterations is not None else (40 if args.synthetic else 180)
    report=evaluate(targets,events,topology,kind,iterations=iterations,model_dir=args.model_dir,**cut)
    report["sampling"]={"context_mod":cm,"target_mod":tm,"archive_audits":audits}
    report["inputs"]=[]
    for p in args.inputs:
        with p.open("rb") as f:
            report["inputs"].append({"file":p.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    if args.model_dir:
        path=args.model_dir/"manifest.json"
        manifest=json.loads(path.read_text(encoding="utf-8"))
        manifest["sampling"]={"context_mod":cm,"target_mod":tm}
        manifest["inputs"]=report["inputs"]
        path.write_text(json.dumps(manifest,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({"source_kind":kind,"phases":report["phases"],"network":report["network"],
          "history_support":report["history_support"],
          "results":{h:{"rows":v["test_rows"],"selected":v["selected"],
             "mae":{k:m["mae_minutes"] for k,m in v["test"].items()},
             "comparisons":v["comparisons"],"intervals":v["intervals"],"slices":v["slices"]}
             for h,v in report["results"].items()}},indent=2))


if __name__=="__main__":
    main()
