"""Compare baseline and categorical residual models across forecast horizons."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from .forecast import SOURCE
from .horizons import HORIZONS, CATEGORICAL, NUMERIC, build_horizons, feature_frame
from .intervals import envelope, expansion, interval_scores
from .nowcast import mae, point_scores, conformal_radius, paired_mae_interval, phase_masks
from .segments import read_archive, demo_stops

OFFSET_KEYS = ["horizon", "operator", "service_type", "leg"]


def split_examples(pairs, *, validation_start, calibration_start, test_start, test_end):
    """Split by service date and purge labels arriving after the next phase begins."""
    masks = phase_masks(pairs, validation_start, calibration_start, test_start, test_end)
    dates = {"train": (None, validation_start),
             "validation": (validation_start, calibration_start),
             "calibration": (calibration_start, test_start),
             "test": (test_start, None)}
    arrival = pairs.scheduled_arrival + pd.to_timedelta(pairs.target_delay, unit="min")
    result, audit = {}, {}
    for name, mask in masks.items():
        eligible = mask & pairs.label_valid
        before = int(eligible.sum())
        start, stop = dates[name]
        if start is not None:
            start = pd.Timestamp(start, tz="Europe/Amsterdam").tz_convert("UTC")
            eligible &= pairs.issue_time.ge(start)
        if stop is not None:
            stop = pd.Timestamp(stop, tz="Europe/Amsterdam").tz_convert("UTC")
            eligible &= pairs.issue_time.lt(stop) & arrival.lt(stop)
        phase = pairs.loc[eligible].sort_values(
            ["issue_time", "service_id", "up_stop_id", "horizon"], kind="stable"
        ).reset_index(drop=True)
        for h in HORIZONS:
            if phase.loc[phase.horizon.eq(h), "day"].nunique() < 5:
                raise ValueError(f"{name}, horizon {h} needs at least five scorable service dates")
        result[name] = phase
        audit[name] = {"issueable": int(mask.sum()), "scorable_before_time_purge": before,
                       "purged_by_event_time": before-len(phase), "scorable": len(phase),
                       "from": str(phase.day.min().date()), "through": str(phase.day.max().date()),
                       "by_horizon": {str(h): int(phase.horizon.eq(h).sum()) for h in HORIZONS}}
    return result, audit


def fit_offsets(train):
    """Shrink route/horizon-specific median delay changes toward horizon medians."""
    t = train.assign(residual=train.target_delay-train.up_dep_delay)
    medians = t.groupby("horizon").residual.median().to_dict()
    groups = t.groupby(OFFSET_KEYS, observed=True).residual.agg(["median","size"])
    estimates = {}
    for key, row in groups.iterrows():
        prior = medians[key[0]]
        estimates[key] = float((row["size"]*row["median"]+30*prior)/(row["size"]+30))
    return medians, estimates


def offset_prediction(pairs, medians, estimates):
    delta = np.array([estimates.get(k, medians[k[0]])
                      for k in pairs[OFFSET_KEYS].itertuples(index=False,name=None)])
    return pairs.up_dep_delay.to_numpy(dtype=float)+delta


def fit_models(train, iterations=180):
    """Fit residuals relative to already observed delay, not absolute arrival delay."""
    from catboost import CatBoostRegressor
    x = feature_frame(train)
    y = (train.target_delay-train.up_dep_delay).to_numpy(dtype=float)
    numeric = HistGradientBoostingRegressor(loss="absolute_error", max_iter=iterations,
        max_leaf_nodes=15, learning_rate=.07, l2_regularization=3,
        early_stopping=False, random_state=42)
    numeric.fit(x[NUMERIC], y)
    categorical = CatBoostRegressor(
        loss_function="MultiQuantile:alpha=0.05,0.5,0.95",
        iterations=iterations, depth=6, learning_rate=.08, l2_leaf_reg=5,
        has_time=True, thread_count=2, random_seed=42, verbose=False,
        allow_writing_files=False)
    categorical.fit(x, y, cat_features=CATEGORICAL)
    return numeric, categorical


def predictions(data, numeric, categorical, medians, estimates):
    x = feature_frame(data)
    base = data.up_dep_delay.to_numpy(dtype=float)
    q = np.asarray(categorical.predict(x), dtype=float)
    if q.shape != (len(data),3) or not np.isfinite(q).all():
        raise ValueError("Unexpected or nonfinite quantile predictions")
    q += base[:,None]
    p = {"scheduled_zero":np.zeros(len(data)), "persistence":base,
         "segment_adjusted":offset_prediction(data,medians,estimates),
         "numeric_residual":base+numeric.predict(x[NUMERIC]), "catboost_residual":q[:,1]}
    for weight in (.25,.5,.75):
        p[f"catboost_blend_{weight:g}"] = base + weight*(q[:,1]-base)
    return p, q


def choose_by_horizon(data, preds):
    """Select the minimum validation MAE independently at each fixed horizon."""
    y = data.target_delay.to_numpy(dtype=float)
    winners, losses = {}, {}
    for h in HORIZONS:
        i = data.horizon.eq(h).to_numpy()
        if not i.any():
            raise ValueError(f"No validation rows at horizon {h}")
        loss = {k:mae(y[i],p[i]) for k,p in preds.items()}
        winners[h] = min(loss,key=lambda k:(loss[k],k))
        losses[str(h)] = loss
    return winners, losses


def evaluate(raw, source_kind, *, validation_start, calibration_start,
             test_start, test_end, iterations=180):
    if source_kind not in {"synthetic", "historical"} or iterations < 1:
        raise ValueError("Declare source and positive iteration count")
    pairs = build_horizons(raw)
    phases, audit = split_examples(pairs, validation_start=validation_start,
        calibration_start=calibration_start,test_start=test_start,test_end=test_end)
    train,val,cal,test = (phases[k] for k in ("train","validation","calibration","test"))
    medians, offsets = fit_offsets(train)
    num, cat = fit_models(train,iterations)
    pv,_ = predictions(val,num,cat,medians,offsets)
    winners, losses = choose_by_horizon(val,pv)
    pc,qc = predictions(cal,num,cat,medians,offsets)
    pt,qt = predictions(test,num,cat,medians,offsets)
    yc = cal.target_delay.to_numpy(dtype=float)
    yt = test.target_delay.to_numpy(dtype=float)
    results = {}
    for h in HORIZONS:
        c = cal.horizon.eq(h).to_numpy()
        t = test.horizon.eq(h).to_numpy()
        winner = winners[h]
        pred = pt[winner][t]
        base = pt["persistence"][t]
        target = yt[t]
        radius = conformal_radius(yc[c],pc[winner][c])
        cl,ch = envelope(qc[c,0],qc[c,2],pc[winner][c])
        extra = expansion(yc[c],cl,ch)
        lo,hi = envelope(qt[t,0],qt[t,2],pred)
        slices = {}
        # These are descriptive slices, never used to select the model.
        for key,idx in {"origin_already_late":base>=5, "origin_less_than_5min_late":base<5,
                        "target_delay_abs_le_180":np.abs(target)<=180}.items():
            if idx.any():
                slices[key] = {"rows":int(idx.sum()),"selected_mae":mae(target[idx],pred[idx]),
                    "persistence_mae":mae(target[idx],base[idx])}
        results[str(h)] = {"test_rows":int(t.sum()),"selected":winner,
            "test":{k:point_scores(target,p[t]) for k,p in pt.items()},
            "selected_vs_persistence_mae_improvement_95pct":
                paired_mae_interval(target,pred,base,test.loc[t,"day"].to_numpy()),
            "intervals":{"nominal_coverage":.9,
                "symmetric":{"radius_minutes":radius,
                    **interval_scores(target,pred-radius,pred+radius)},
                "variable_width":{"extra_minutes":extra,
                    **interval_scores(target,lo-extra,hi+extra)}},
            "test_slices":slices,
            "abs_target_delay_gt_180":int(np.sum(np.abs(target)>180))}
    return {"version":"0.6","source_kind":source_kind,
            "source":SOURCE if source_kind=="historical" else "generated fixture",
            "target":"arrival delay at 1, 2, 3 or 5 scheduled stops ahead, conditional on completed arrival",
            "forecast_information":"observed origin departure plus published schedule, reconstructed retrospectively",
            "selection":"per-horizon validation MAE; separate interval calibration; no test selection",
            "interval_caveat":"time-correlated service rows; coverage is empirical, not a live guarantee",
            "iterations":iterations,"phases":audit,"validation_mae_minutes":losses,
            "results":results,"horizon_audit":pairs.attrs["horizon_audit"],
            "archive_audit":pairs.attrs["archive_audit"]}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--sample-mod",type=int,default=24)
    a.add_argument("--iterations",type=int)
    a.add_argument("--validation-start",default="2026-02-01")
    a.add_argument("--calibration-start",default="2026-03-01")
    a.add_argument("--test-start",default="2026-04-01")
    a.add_argument("--test-end",default="2026-04-30")
    a.add_argument("--output",type=Path,default=Path("reports/multihorizon.json"))
    args=a.parse_args(argv)
    if args.synthetic:
        if args.inputs:
            a.error("Cannot combine synthetic fixture and archive inputs")
        raw,kind=demo_stops(stations=tuple("ABCDEFG")),"synthetic"
        cut=dict(validation_start="2025-02-05",calibration_start="2025-02-20",
                 test_start="2025-03-05",test_end="2025-03-16")
    else:
        raw,kind=read_archive(args.inputs,args.sample_mod),"historical"
        cut=dict(validation_start=args.validation_start,calibration_start=args.calibration_start,
                 test_start=args.test_start,test_end=args.test_end)
    iterations=args.iterations if args.iterations is not None else (60 if args.synthetic else 180)
    report=evaluate(raw,kind,iterations=iterations,**cut)
    report["sample_mod"]=1 if args.synthetic else args.sample_mod
    report["inputs"]=[]
    for path in args.inputs:
        with path.open("rb") as f:
            report["inputs"].append({"file":path.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({k:report[k] for k in ("source_kind","phases","results")},indent=2))


if __name__=="__main__":
    main()
