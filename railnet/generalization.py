"""Conservative model selection across rolling months and a sealed two-month test.

All timestamps are retrospective archive proxies. Do not select or tune models
using the final test metrics. The experiment is conditional on completed arrivals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .forecast import SOURCE
from .horizons import HORIZONS, CATEGORICAL, build_horizons, feature_frame
from .intervals import envelope, expansion, interval_scores
from .multihorizon import fit_offsets, offset_prediction
from .nowcast import mae, point_scores, paired_mae_interval
from .segments import read_archive, demo_stops
from .trajectory import trajectory_features
from .trajectory_ablation import HISTORY_COLUMNS, risk_group

CANDIDATES = ("persistence", "segment_adjusted", "timetable_catboost",
              "trajectory_catboost")
LEARNED = CANDIDATES[2:]
MIN_RELATIVE_GAIN = .01
MAX_LATE_REGRESSION = .05
MIN_LATE_ROWS = 100
MIN_GROUP_CALIBRATION = 100
COVERAGES = (.9, .95)


def month_start(value):
    t = pd.Timestamp(value)
    if t.tzinfo is not None or t != t.normalize() or t.day != 1:
        raise ValueError("Expected timezone-naive first day of a month")
    return t


def month_after(value, n=1):
    return month_start(value) + pd.DateOffset(months=n)


def plan(first_month):
    """Eight months: 2 initial training, 3 rolling development, 1 calibration, 2 test."""
    start = month_start(first_month)
    months = [month_after(start, i) for i in range(9)]
    return {"development":[{"train_start":months[i], "validation_start":months[i+2],
                           "validation_end":months[i+3]} for i in range(3)],
            "final_train_start":months[3], "calibration_start":months[5],
            "test_start":months[6], "test_end":months[8]}


def check_calendar(raw, first_month, end):
    start, stop = month_start(first_month), month_start(end)
    days = pd.to_datetime(raw.service_date,format="%Y-%m-%d",errors="coerce")
    if days.isna().any() or days.lt(start).any() or days.ge(stop).any():
        raise ValueError("Archive dates outside frozen experiment or malformed")
    expected = pd.date_range(start, stop-pd.Timedelta(days=1),freq="D")
    missing = expected.difference(pd.DatetimeIndex(days.unique()))
    if len(missing):
        raise ValueError("Missing calendar days: "+", ".join(str(d.date()) for d in missing[:10]))


def phase(pairs, start, end, *, embargo=True):
    """Select complete labels and issue events inside the phase's local boundaries.

    Training/development/calibration leave one calendar day before the next phase.
    The final test uses the full two-month window. Purge reconstructed arrivals
    outside the phase's event-time interval as well.
    """
    start, end = month_start(start), month_start(end)
    if start >= end:
        raise ValueError("Empty phase")
    upper = end-pd.Timedelta(days=int(embargo))
    svc = pairs.day.ge(start) & pairs.day.lt(upper)
    known = svc & pairs.label_valid
    event_start = start.tz_localize("Europe/Amsterdam").tz_convert("UTC")
    event_end = end.tz_localize("Europe/Amsterdam").tz_convert("UTC")
    arrival = pairs.scheduled_arrival+pd.to_timedelta(pairs.target_delay,unit="min")
    eligible = known & pairs.issue_time.ge(event_start) & pairs.issue_time.lt(event_end) & arrival.lt(event_end)
    out = pairs.loc[eligible].sort_values(
        ["issue_time","service_id","up_stop_id","horizon"],kind="stable")
    for h in HORIZONS:
        if out.loc[out.horizon.eq(h),"day"].nunique()<5:
            raise ValueError(f"Insufficient scorable dates at horizon {h}")
    return out, {"from":str(start.date()),"through":str((upper-pd.Timedelta(days=1)).date()),
                 "issueable":int(svc.sum()),"scorable":len(out),
                 "purged_by_event_time":int(known.sum()-len(out)),
                 "by_horizon":{str(h):int(out.horizon.eq(h).sum()) for h in HORIZONS}}


def designs(pairs, raw):
    """One feature matrix per learned candidate, with fixed feature whitelists."""
    if not pairs.index.is_unique:
        raise ValueError("Forecast row identity must be unique")
    base=feature_frame(pairs)
    history=trajectory_features(pairs,raw)
    if not history.index.equals(base.index):
        raise ValueError("Trajectory feature rows do not align")
    return {"timetable_catboost":base,
            "trajectory_catboost":pd.concat([base,history[HISTORY_COLUMNS].astype(float)],axis=1)}


def fit_candidates(train, x, iterations=120):
    from catboost import CatBoostRegressor
    y=(train.target_delay-train.up_dep_delay).to_numpy(dtype=float)
    medians,offsets=fit_offsets(train)
    models={}
    for candidate in LEARNED:
        model=CatBoostRegressor(loss_function="MultiQuantile:alpha=0.05,0.5,0.95",
            iterations=iterations,depth=5,learning_rate=.07,l2_leaf_reg=8,
            has_time=True,thread_count=2,random_seed=42,verbose=False,
            allow_writing_files=False)
        model.fit(x[candidate].loc[train.index],y,cat_features=CATEGORICAL)
        models[candidate]=model
    return medians,offsets,models


def predict_candidates(frame,x,fitted):
    medians,offsets,models=fitted
    base=frame.up_dep_delay.to_numpy(dtype=float)
    # Represent point-only baselines as degenerate quantile intervals. Their
    # conformal expansion is then an absolute-residual interval.
    offsets=offset_prediction(frame,medians,offsets)
    preds={"persistence":np.repeat(base[:,None],3,axis=1),
           "segment_adjusted":np.repeat(offsets[:,None],3,axis=1)}
    for candidate in LEARNED:
        q=np.asarray(models[candidate].predict(x[candidate].loc[frame.index]),dtype=float)
        if q.shape!=(len(frame),3) or not np.isfinite(q).all():
            raise ValueError("Invalid model quantiles")
        preds[candidate]=q+base[:,None]
    return preds


def score_horizons(frame,preds):
    scores={}
    for h in HORIZONS:
        idx=frame.horizon.eq(h).to_numpy()
        y=frame.target_delay.to_numpy(dtype=float)[idx]
        late=frame.up_dep_delay.to_numpy(dtype=float)[idx]>=5
        row={"rows":int(idx.sum()),"late_rows":int(late.sum()),"mae":{},"late_mae":{}}
        for c in CANDIDATES:
            p=preds[c][idx,1]
            row["mae"][c]=mae(y,p)
            row["late_mae"][c]=mae(y[late],p[late]) if late.any() else None
        scores[str(h)]=row
    return scores


def stable_choice(folds, *, min_gain=MIN_RELATIVE_GAIN, late_tolerance=MAX_LATE_REGRESSION,
                  min_late=MIN_LATE_ROWS):
    """Sequential simplicity gate using development folds only.

    Promote a more complex candidate only if it improves every development
    month, averages at least a practical relative gain, and never increases
    late-origin MAE by more than the predeclared tolerance. A candidate with
    insufficient subgroup support cannot be promoted. No test data accepted.
    """
    if len(folds)!=3 or not 0<=min_gain<1 or late_tolerance<0 or min_late<1:
        raise ValueError("Require three development folds and valid gate thresholds")
    selections, traces={},{}
    for h in HORIZONS:
        key=str(h)
        incumbent=CANDIDATES[0]
        trace=[]
        for candidate in CANDIDATES[1:]:
            relative,late_change,support=[],[],[]
            for fold in folds:
                row=fold[key]
                a,b=float(row["mae"][incumbent]),float(row["mae"][candidate])
                if not np.isfinite([a,b]).all() or min(a,b)<0:
                    raise ValueError("Invalid development MAE")
                relative.append((a-b)/a if a>0 else 0.)
                enough=row["late_rows"]>=min_late
                support.append(bool(enough))
                if enough:
                    a,b=row["late_mae"][incumbent],row["late_mae"][candidate]
                    if a is None or b is None or not np.isfinite([a,b]).all() or min(a,b)<0:
                        raise ValueError("Invalid late-origin development MAE")
                    # None means deterioration from a perfect subgroup baseline;
                    # this fails the guard rather than creating an infinite JSON value.
                    late_change.append((b-a)/a if a>0 else (0. if b==0 else None))
                else:
                    late_change.append(None)
            mean=float(np.mean(relative))
            gates={"positive_every_month":all(x>0 for x in relative),
                   "practical_mean_gain":mean>=min_gain,
                   "late_support":all(support),
                   "late_guard":all(x is not None and x<=late_tolerance for x in late_change)}
            promoted=all(gates.values())
            trace.append({"candidate":candidate,"incumbent":incumbent,
                          "monthly_relative_mae_gain":relative,
                          "mean_relative_mae_gain":mean,
                          "monthly_late_relative_deterioration":late_change,
                          "gates":gates,"promoted":promoted})
            if promoted:
                incumbent=candidate
        selections[key]=incumbent
        traces[key]=trace
    return selections,traces


def risk_calibration(y,q,origin,coverage,minimum=MIN_GROUP_CALIBRATION):
    """Conservative group expansion: never narrower than the pooled expansion."""
    y=np.asarray(y,dtype=float)
    q=np.asarray(q,dtype=float)
    origin=np.asarray(origin,dtype=float)
    if q.shape!=(len(y),3) or origin.shape!=y.shape or minimum<1:
        raise ValueError("Invalid calibration inputs")
    lo,hi=envelope(q[:,0],q[:,2],q[:,1])
    pooled=expansion(y,lo,hi,coverage)
    group=risk_group(origin)
    specs={}
    for name in ("already_late","other"):
        i=group==name
        n=int(i.sum())
        supported=n>=minimum and int(np.ceil((n+1)*coverage))<=n
        own=expansion(y[i],lo[i],hi[i],coverage) if supported else None
        specs[name]={"rows":n,"group_extra_minutes":own,
                     "extra_minutes":max(pooled,own) if supported else pooled,
                     "fallback":not supported}
    return {"nominal_coverage":coverage,"pooled_extra_minutes":pooled,"groups":specs}


def risk_bounds(q,origin,spec):
    lo,hi=envelope(q[:,0],q[:,2],q[:,1])
    group=risk_group(origin)
    margin=np.array([spec["groups"][g]["extra_minutes"] for g in group],dtype=float)
    return lo-margin,hi+margin


def evaluate(raw,source_kind,*,first_month="2024-09-01",iterations=120):
    if source_kind not in {"historical","synthetic"} or iterations<1:
        raise ValueError("Invalid source or iterations")
    protocol=plan(first_month)
    check_calendar(raw,first_month,protocol["test_end"])
    pairs=build_horizons(raw)
    x=designs(pairs,raw)
    development=[]
    for fold in protocol["development"]:
        train,ta=phase(pairs,fold["train_start"],fold["validation_start"])
        val,va=phase(pairs,fold["validation_start"],fold["validation_end"])
        fitted=fit_candidates(train,x,iterations)
        preds=predict_candidates(val,x,fitted)
        development.append({"train":ta,"validation":va,"scores":score_horizons(val,preds)})
        del fitted,preds,train,val
    selected,trace=stable_choice([f["scores"] for f in development])
    # Selection is now frozen; only the declared final training window is fit.
    train,ta=phase(pairs,protocol["final_train_start"],protocol["calibration_start"])
    fitted=fit_candidates(train,x,iterations)
    cal,ca=phase(pairs,protocol["calibration_start"],protocol["test_start"])
    pc=predict_candidates(cal,x,fitted)
    # Compute interval parameters before generating test forecasts.
    calibration={}
    for h in HORIZONS:
        c=cal.horizon.eq(h).to_numpy()
        winner=selected[str(h)]
        calibration[str(h)]={}
        for coverage in COVERAGES:
            calibration[str(h)][str(coverage)]=risk_calibration(
                cal.target_delay.to_numpy(dtype=float)[c],pc[winner][c],
                cal.up_dep_delay.to_numpy(dtype=float)[c],coverage)
    test,tsa=phase(pairs,protocol["test_start"],protocol["test_end"],embargo=False)
    pt=predict_candidates(test,x,fitted)
    results={}
    for h in HORIZONS:
        key=str(h)
        t=test.horizon.eq(h).to_numpy()
        y=test.target_delay.to_numpy(dtype=float)[t]
        origin=test.up_dep_delay.to_numpy(dtype=float)[t]
        dates=test.loc[t,"day"]
        month=dates.dt.strftime("%Y-%m").to_numpy()
        months=sorted(set(month))
        if len(months)!=2:
            raise ValueError("Both untouched test months must be represented")
        points={k:q[t,1] for k,q in pt.items()}
        winner=selected[key]
        p=points[winner]
        groups=risk_group(origin)
        result={"rows":len(y),"selected":winner,
                "test":{k:point_scores(y,v) for k,v in points.items()},
                "months":{},"origin_groups":{},"intervals":{},
                "selected_vs_persistence_mae_improvement_95pct":
                    paired_mae_interval(y,p,points["persistence"],dates.to_numpy()),
                "selected_vs_timetable_mae_improvement_95pct":
                    paired_mae_interval(y,p,points["timetable_catboost"],dates.to_numpy())}
        for label in months:
            i=month==label
            result["months"][label]={"rows":int(i.sum()),"mae_minutes":{k:mae(y[i],v[i]) for k,v in points.items()},
                "selected_vs_persistence_mae_improvement_95pct":
                    paired_mae_interval(y[i],p[i],points["persistence"][i],dates.to_numpy()[i])}
        for group in ("already_late","other"):
            i=groups==group
            if i.any():
                result["origin_groups"][group]={"rows":int(i.sum()),
                    "mae_minutes":{k:mae(y[i],v[i]) for k,v in points.items()}}
        for coverage in COVERAGES:
            spec=calibration[key][str(coverage)]
            lo,hi=risk_bounds(pt[winner][t],origin,spec)
            stats=interval_scores(y,lo,hi,coverage)
            by_group={}
            by_month={}
            for group in ("already_late","other"):
                i=groups==group
                if i.any():
                    by_group[group]={"rows":int(i.sum()),**interval_scores(y[i],lo[i],hi[i],coverage)}
            for label in months:
                i=month==label
                by_month[label]={"rows":int(i.sum()),**interval_scores(y[i],lo[i],hi[i],coverage)}
                late=i&(groups=="already_late")
                if late.any():
                    by_month[label]["already_late"]={"rows":int(late.sum()),
                        **interval_scores(y[late],lo[late],hi[late],coverage)}
            result["intervals"][str(coverage)]={**stats,"calibration":spec,
                "by_origin_group":by_group,"by_month":by_month}
        results[key]=result
    return {"version":"0.9","source_kind":source_kind,
            "source":SOURCE if source_kind=="historical" else "generated fixture",
            "target":"arrival delay at 1/2/3/5 scheduled stops, conditional on completed arrival",
            "selection":"sequential simplicity gate across three rolling development months",
            "thresholds":{"minimum_mean_relative_mae_gain":MIN_RELATIVE_GAIN,
                          "maximum_late_relative_deterioration":MAX_LATE_REGRESSION,
                          "minimum_late_rows_per_fold":MIN_LATE_ROWS,
                          "minimum_group_calibration_rows":MIN_GROUP_CALIBRATION},
            "iterations":iterations,"development":development,"selection_trace":trace,
            "selected":selected,"final_training":ta,"calibration":ca,"test":tsa,
            "results":results,"horizon_audit":pairs.attrs["horizon_audit"],
            "limitations":"Reconstructed archive availability, time-correlated outcomes, conditional completed arrivals. Not live or an exchangeability guarantee."}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--sample-mod",type=int,default=48)
    a.add_argument("--iterations",type=int)
    a.add_argument("--output",type=Path,default=Path("reports/generalization.json"))
    args=a.parse_args(argv)
    if args.synthetic:
        if args.inputs:
            a.error("Cannot combine generated fixture and archive inputs")
        first="2025-01-01"
        raw=demo_stops(days=243,services_per_day=16,stations=tuple("ABCDEFG"))
        kind="synthetic"
        iterations=args.iterations if args.iterations is not None else 20
        modulus=1
    else:
        if len(args.inputs)!=8 or len({p.resolve() for p in args.inputs})!=8:
            a.error("Provide the eight distinct September 2024–April 2025 archives")
        first="2024-09-01"
        modulus=args.sample_mod
        if modulus<1:
            a.error("Sample modulus must be positive")
        frames=[]
        seen=set()
        audits=[]
        for p in args.inputs:
            f=read_archive([p],modulus)
            dates=set(f.service_date.unique())
            if seen&dates:
                a.error("Overlapping archive service dates")
            seen.update(dates)
            audits.append({"file":p.name,"audit":f.attrs.get("archive_audit")})
            frames.append(f)
        raw=pd.concat(frames,ignore_index=True)
        kind="historical"
        iterations=args.iterations if args.iterations is not None else 120
    report=evaluate(raw,kind,first_month=first,iterations=iterations)
    report["sample_mod"]=modulus
    report["inputs"]=[]
    if not args.synthetic:
        report["archive_audits"]=audits
    for p in args.inputs:
        with p.open("rb") as f:
            report["inputs"].append({"file":p.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({k:report[k] for k in ("source_kind","selected","development","final_training","calibration","test","results")},indent=2))


if __name__=="__main__":
    main()
