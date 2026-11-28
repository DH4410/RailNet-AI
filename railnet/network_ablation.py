"""Independent historical ablation of local and network congestion features."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .forecast import SOURCE
from .horizons import HORIZONS, CATEGORICAL, feature_frame, build_horizons
from .intervals import envelope, expansion, interval_scores
from .multihorizon import split_examples, fit_offsets, offset_prediction, choose_by_horizon
from .network import fit_topology, observed_departures, context_features
from .nowcast import mae, point_scores, conformal_radius, paired_mae_interval
from .segments import read_archive, demo_stops

VARIANTS = ("timetable_catboost", "local_catboost", "graph_catboost")
WINDOWS = (15, 60)
LATENCY_MINUTES = 2


def check_sampling(context_mod, target_mod):
    """Nested whole-service hash samples: every target is in the context sample."""
    if (not all(isinstance(m, int) and not isinstance(m, bool) and m>=1
                for m in (context_mod,target_mod)) or target_mod % context_mod):
        raise ValueError("Target modulus must be a positive multiple of context modulus")


def target_sample(context, target_mod):
    key = context.service_id + "|" + context.service_date
    return context.loc[pd.util.hash_pandas_object(key,index=False)%target_mod==0].copy()


def assemble(frames, *, context_mod, target_mod, training_through):
    """Process archive months individually to limit peak memory.

    frames must already be whole-service sampled by context_mod. Training graph
    uses scheduled edges only, and target services use the nested target sample.
    """
    check_sampling(context_mod,target_mod)
    seen=set()
    event_parts, target_parts, training_parts, audits = [],[],[],[]
    cutoff = pd.Timestamp(training_through).normalize()
    for frame in frames:
        day = pd.to_datetime(frame.service_date,format="%Y-%m-%d",errors="raise")
        dates = set(day.unique())
        if seen & dates:
            raise ValueError("Archive inputs have overlapping service dates")
        seen.update(dates)
        e = observed_departures(frame)
        event_parts.append(e)
        t = target_sample(frame,target_mod)
        target_parts.append(t)
        training_parts.append(frame.loc[day.le(cutoff)].copy())
        audits.append({"context_stop_rows":len(frame),"target_stop_rows":len(t),
                       "service_dates":len(dates),"archive":frame.attrs.get("archive_audit"),
                       "departure_event_audit":e.attrs["event_audit"]})
    if not event_parts:
        raise ValueError("No archives")
    train = pd.concat(training_parts,ignore_index=True)
    topology = fit_topology(train,cutoff)
    if not topology:
        raise ValueError("Empty training topology")
    targets = pd.concat(target_parts,ignore_index=True)
    events = pd.concat(event_parts,ignore_index=True)
    return targets,events,topology,audits


def design(pairs, context, variant):
    """Exact same categorical timetable inputs for all three model variants."""
    if variant not in VARIANTS:
        raise ValueError("Unknown model variant")
    if not context.index.equals(pairs.index):
        raise ValueError("Context rows do not align with forecast rows")
    x=feature_frame(pairs)
    if variant=="timetable_catboost":
        return x
    # Explicit selection of the generated feature names, never arbitrary columns.
    roles = ("origin","target") if variant=="local_catboost" else (
        "origin","target","origin_neighbors","target_neighbors")
    columns=[f"{role}_{window}m_{metric}" for window in WINDOWS for role in roles
             for metric in ("count","mean_delay","late_fraction")]
    return pd.concat([x,context[columns].astype(float)],axis=1)


def fit_variant(train, context, variant, iterations):
    from catboost import CatBoostRegressor
    y=(train.target_delay-train.up_dep_delay).to_numpy(dtype=float)
    model=CatBoostRegressor(loss_function="MultiQuantile:alpha=0.05,0.5,0.95",
        iterations=iterations,depth=6,learning_rate=.08,l2_leaf_reg=5,
        has_time=True,thread_count=2,random_seed=42,verbose=False,allow_writing_files=False)
    model.fit(design(train,context,variant),y,cat_features=CATEGORICAL)
    return model


def forecast(model,pairs,context,variant):
    p=np.asarray(model.predict(design(pairs,context,variant)),dtype=float)
    if p.shape!=(len(pairs),3) or not np.isfinite(p).all():
        raise ValueError("Invalid CatBoost quantiles")
    return p+pairs.up_dep_delay.to_numpy(dtype=float)[:,None]


def support_summary(context):
    return {col:{"mean":float(context[col].mean()),
                 "fraction_nonempty":float(context[col].gt(0).mean())}
            for col in context.columns if col.endswith("_count")}


def evaluate(targets, events, topology, source_kind, *, validation_start,
             calibration_start,test_start,test_end,iterations=180):
    if source_kind not in {"synthetic","historical"} or iterations<1:
        raise ValueError("Invalid source or iterations")
    pairs=build_horizons(targets)
    phases,audit=split_examples(pairs,validation_start=validation_start,
        calibration_start=calibration_start,test_start=test_start,test_end=test_end)
    # Build context on the same ordered rows for every candidate. Only events
    # strictly before the issue cutoff contribute, even on held-out days.
    joined=pd.concat(phases, names=["phase","row"], ignore_index=False)
    ctx=context_features(joined,events,topology,windows=WINDOWS,
                         latency_minutes=LATENCY_MINUTES,exclude_focal=True)
    contexts={k:ctx.xs(k,level="phase").copy() for k in phases}
    for k in phases:
        if not contexts[k].index.equals(phases[k].index):
            raise ValueError("Context alignment failure")
    train=phases["train"]
    medians,offsets=fit_offsets(train)
    preds={}
    quantiles={}
    for k in ("validation","calibration","test"):
        p=phases[k]
        preds[k]={"scheduled_zero":np.zeros(len(p)),
                  "persistence":p.up_dep_delay.to_numpy(dtype=float),
                  "segment_adjusted":offset_prediction(p,medians,offsets)}
        quantiles[k]={}
    for variant in VARIANTS:
        model=fit_variant(train,contexts["train"],variant,iterations)
        for k in preds:
            q=forecast(model,phases[k],contexts[k],variant)
            quantiles[k][variant]=q
            preds[k][variant]=q[:,1]
        del model
    winners,losses=choose_by_horizon(phases["validation"],preds["validation"])
    cal,test=phases["calibration"],phases["test"]
    yc=cal.target_delay.to_numpy(dtype=float)
    yt=test.target_delay.to_numpy(dtype=float)
    results={}
    for h in HORIZONS:
        c=cal.horizon.eq(h).to_numpy()
        t=test.horizon.eq(h).to_numpy()
        y=yt[t]
        days=test.loc[t,"day"].to_numpy()
        pt={k:v[t] for k,v in preds["test"].items()}
        winner=winners[h]
        pred=pt[winner]
        base=pt["persistence"]
        radius=conformal_radius(yc[c],preds["calibration"][winner][c])
        intervals={"selected_symmetric":{"radius_minutes":radius,
                    **interval_scores(y,pred-radius,pred+radius)}}
        for v in VARIANTS:
            qc=quantiles["calibration"][v][c]
            qt=quantiles["test"][v][t]
            lo,hi=envelope(qc[:,0],qc[:,2],qc[:,1])
            extra=expansion(yc[c],lo,hi)
            lo,hi=envelope(qt[:,0],qt[:,2],qt[:,1])
            intervals[v]={"extra_minutes":extra,**interval_scores(y,lo-extra,hi+extra)}
        slices={}
        local_count=contexts["test"].loc[t,"origin_60m_count"].to_numpy()
        neighbor_count=contexts["test"].loc[t,"origin_neighbors_60m_count"].to_numpy()
        for key,i in {"already_late":base>=5,"not_already_late":base<5,
                      "local_context_available":local_count>0,
                      "neighbor_context_available":neighbor_count>0,
                      "neighbor_context_missing":neighbor_count==0}.items():
            if i.any():
                slices[key]={"rows":int(i.sum()),"mae_minutes":{k:mae(y[i],p[i]) for k,p in pt.items()}}
        comparisons={}
        for name,candidate,baseline in [
            ("local_vs_timetable","local_catboost","timetable_catboost"),
            ("graph_vs_timetable","graph_catboost","timetable_catboost"),
            ("graph_vs_local","graph_catboost","local_catboost"),
            ("selected_vs_persistence",winner,"persistence")]:
            comparisons[name]={"mae_improvement_minutes":mae(y,pt[baseline])-mae(y,pt[candidate]),
                "paired_block_bootstrap_95pct":paired_mae_interval(y,pt[candidate],pt[baseline],days)}
        results[str(h)]={"test_rows":int(t.sum()),"selected":winner,
            "test":{k:point_scores(y,v) for k,v in pt.items()},
            "comparisons":comparisons,"nominal_interval_coverage":.9,"intervals":intervals,
            "slices":slices}
    return {"version":"0.7","source_kind":source_kind,
            "source":SOURCE if source_kind=="historical" else "generated fixture",
            "target":"arrival delay at 1/2/3/5 scheduled stops, conditional on completed arrival",
            "context":"reconstructed departure events; strict 2-minute buffer; all focal-train events excluded",
            "graph":"training-only scheduled-stop adjacency proxy, up to 4 neighbors",
            "selection":"per-horizon validation MAE; calibration separate; test labels never select",
            "iterations":iterations,"phases":audit,
            "network":{"stations":len(topology),"directed_neighbor_links":sum(map(len,topology.values())),
                       "context_departure_events":len(events),
                       "support":{k:support_summary(v) for k,v in contexts.items()}},
            "validation_mae_minutes":losses,"results":results,
            "horizon_audit":pairs.attrs["horizon_audit"]}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--context-mod",type=int,default=4)
    a.add_argument("--target-mod",type=int,default=24)
    a.add_argument("--iterations",type=int)
    a.add_argument("--validation-start",default="2025-10-01")
    a.add_argument("--calibration-start",default="2025-11-01")
    a.add_argument("--test-start",default="2025-12-01")
    a.add_argument("--test-end",default="2025-12-31")
    a.add_argument("--output",type=Path,default=Path("reports/network_ablation.json"))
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
    report=evaluate(targets,events,topology,kind,iterations=iterations,**cut)
    report["sampling"]={"context_mod":cm,"target_mod":tm,"archive_audits":audits}
    report["inputs"]=[]
    for p in args.inputs:
        with p.open("rb") as f:
            report["inputs"].append({"file":p.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({"source_kind":kind,"phases":report["phases"],"network":report["network"],
          "results":{h:{"rows":v["test_rows"],"selected":v["selected"],
             "mae":{k:m["mae_minutes"] for k,m in v["test"].items()},
             "comparisons":v["comparisons"],"intervals":v["intervals"],"slices":v["slices"]}
             for h,v in report["results"].items()}},indent=2))


if __name__=="__main__":
    main()
