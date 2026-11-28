"""Chronological six-month experiment for distribution shift and calibration."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .forecast import LABELS, SOURCE, fixture, ingest, lagged_features, paired_ci, prepare, scores


def network_priors(frame, window=7, embargo=2):
    """Calendar-day counts D-window..D-embargo, including missing dates as zero."""
    if not 2 <= embargo <= window:
        raise ValueError("Invalid history window")
    calendar = pd.date_range(frame.day.min(), frame.day.max(), freq="D")
    counts = (frame.groupby(["day", "y"]).size().unstack(fill_value=0)
              .reindex(index=calendar, columns=LABELS, fill_value=0))
    totals = counts.shift(embargo, fill_value=0).rolling(window-embargo+1, min_periods=1).sum()
    counts = totals.reindex(pd.DatetimeIndex(frame.day)).to_numpy()
    return (counts + 1)/(counts.sum(axis=1, keepdims=True)+3)


def regime_adjust(local, recent, long):
    """Transfer local relative risk into the current network-wide regime."""
    z = np.asarray(local)*np.asarray(recent)/np.clip(long, 1e-8, None)
    return z/z.sum(axis=1, keepdims=True)


def feature_set(frame):
    long_x, long = lagged_features(frame, window=28)
    short_x, short = lagged_features(frame, window=7)
    n7 = network_priors(frame, 7)
    n28 = network_priors(frame, 28)
    adjusted = regime_adjust(long, n7, n28)
    x = np.column_stack([long_x, short_x[:, 5:], n7[:, 1:], n28[:, 1:],
                         np.log(n7[:, 1:]/n28[:, 1:]), adjusted[:, 1:]])
    return x, {"rolling_28d": long, "rolling_7d": short, "network_7d": n7,
               "network_28d": n28, "regime_adjusted": adjusted}


def split_masks(frame, calibration_start, validation_start, test_start, test_end, warmup=28):
    """Freeze cutoffs before evaluation, with one full service day between phases."""
    a,b,c,d = [pd.Timestamp(t).normalize() for t in (calibration_start, validation_start, test_start, test_end)]
    if not a < b < c <= d:
        raise ValueError("Require strictly ordered train/calibration/validation/test phases")
    day = frame.day
    if day.max() < d or day.min()+pd.Timedelta(days=warmup) >= a:
        raise ValueError("Incomplete history or evaluation period")
    cuts = {"train": day.between(day.min()+pd.Timedelta(days=warmup), a-pd.Timedelta(days=2)),
            "calibration": day.between(a,b-pd.Timedelta(days=2)),
            "validation": day.between(b,c-pd.Timedelta(days=2)),
            "test": day.between(c,d)}
    masks = {k:v.to_numpy() for k,v in cuts.items()}
    for name, mask in masks.items():
        if frame.day[mask].nunique() < 5:
            raise ValueError(f"{name} needs at least five service days")
    return masks


def fit_calibrator(p, y):
    """Regularized multinomial log-probability calibration on its own phase."""
    if set(y) != set(LABELS):
        raise ValueError("Calibration phase must contain all classes")
    return LogisticRegression(C=0.1, max_iter=500).fit(np.log(np.clip(p,1e-8,1)),y)


def calibrate(estimator, p):
    return estimator.predict_proba(np.log(np.clip(p,1e-8,1)))


def brier(y,p):
    return float(np.mean(((y!=0)-p[:,1:].sum(axis=1))**2))


def choose_candidates(y, predictions):
    """Validation only; choose among fixed candidates and one baseline blend family."""
    losses = {k:brier(y,p) for k,p in predictions.items()}
    eligible = [k for k in predictions if k != "global"]
    best = min(eligible,key=lambda k:(losses[k],k))
    # Blend toward the strong stationary baseline, with fixed weights.
    for w in (.25,.5,.75):
        k = f"blend_{best}_{w:g}"
        losses[k] = brier(y,w*predictions[best]+(1-w)*predictions["global"])
    winner = min(losses,key=lambda k:(losses[k],k))
    return winner,best,losses


def evaluate(raw, source_kind, *, calibration_start, validation_start, test_start, test_end, warmup=28):
    frame=prepare(raw)
    if frame.empty or frame.groupby("service_id").day.nunique().max()>1:
        raise ValueError("No labeled data or service identity crosses dates")
    masks=split_masks(frame,calibration_start,validation_start,test_start,test_end,warmup)
    # Discard records strictly after the declared test period; retain warmup rows.
    x, base=feature_set(frame)
    y=frame.y.to_numpy()
    train,cal,val,test=(masks[k] for k in ("train","calibration","validation","test"))
    if set(y[train]) != set(LABELS):
        raise ValueError("Training must contain all classes")
    global_p=(np.bincount(y[train],minlength=3)+1)/(train.sum()+3)
    base["global"]=np.tile(global_p,(len(frame),1))
    candidates_val={k:p[val] for k,p in base.items()}
    candidates_test={k:p[test] for k,p in base.items()}
    for name,model in {
        "adaptive_logistic":make_pipeline(StandardScaler(),LogisticRegression(max_iter=400)),
        "adaptive_boosted":HistGradientBoostingClassifier(max_iter=120,max_leaf_nodes=15,
                      learning_rate=.06,l2_regularization=4,early_stopping=False,random_state=42)
    }.items():
        model.fit(x[train],y[train])
        pc,pv,pt=(model.predict_proba(x[m]) for m in (cal,val,test))
        mapper=fit_calibrator(pc,y[cal])
        candidates_val[name]=pv
        candidates_test[name]=pt
        candidates_val[name+"_calibrated"]=calibrate(mapper,pv)
        candidates_test[name+"_calibrated"]=calibrate(mapper,pt)
    winner,blend_base,losses=choose_candidates(y[val],candidates_val)
    for w in (.25,.5,.75):
        k=f"blend_{blend_base}_{w:g}"
        candidates_test[k]=w*candidates_test[blend_base]+(1-w)*candidates_test["global"]
    p=candidates_test[winner]
    test_frame=frame.loc[test].reset_index(drop=True)
    yt=y[test]
    period={}
    for name,mask in masks.items():
        yy=y[mask]
        period[name]={"rows":int(mask.sum()),"from":str(frame.day[mask].min().date()),
                      "through":str(frame.day[mask].max().date()),
                      "disruption_rate":float(np.mean(yy!=0))}
    segments={}
    # Predefined subgroup analysis, not a basis for model selection.
    for col in ("operator","service_type"):
        group=[]
        for key,part in test_frame.groupby(col):
            idx=part.index.to_numpy()
            if len(idx)>=1000:
                group.append({"group":str(key),"rows":len(idx),
                              "observed_disruption":float(np.mean(yt[idx]!=0)),
                              "forecast_disruption":float(p[idx,1:].sum(axis=1).mean()),
                              "selected_brier":brier(yt[idx],p[idx]),
                              "global_brier":brier(yt[idx],candidates_test["global"][idx])})
        segments[col]=group
    daily=[]
    for date,part in test_frame.groupby("day"):
        idx=part.index.to_numpy()
        daily.append({"date":pd.Timestamp(date).date().isoformat(),"rows":len(idx),
                      "observed":float(np.mean(yt[idx]!=0)),
                      "selected":float(p[idx,1:].sum(axis=1).mean()),
                      "global":float(candidates_test["global"][idx,1:].sum(axis=1).mean())})
    result={"version":"0.4","source_kind":source_kind,"source":SOURCE if source_kind=="historical" else "generated fixture",
            "target":"scheduled departure delayed >=5 minutes or cancelled (three-class model)",
            "selection_metric":"validation disruption Brier; calibration fit on separate earlier period",
            "history_availability":"retrospective archive proxy, D-7/D-28 through D-2",
            "phases":period,"validation_brier":losses,"selected":winner,"blend_base":blend_base,
            "test":{k:scores(yt,v) for k,v in candidates_test.items()},
            "test_class_counts":{str(i):int(np.sum(yt==i)) for i in LABELS},
            "selected_vs_global_brier_improvement_95pct":paired_ci(yt,p,candidates_test["global"],test_frame.day.to_numpy()),
            "selected_vs_rolling_28d_brier_improvement_95pct":paired_ci(yt,p,candidates_test["rolling_28d"],test_frame.day.to_numpy()),
            "test_daily_calibration":daily,"test_subgroups":segments,
            "input_rows":len(raw),"excluded_unknown_or_unscheduled":len(raw)-len(frame),
            "ingestion":raw.attrs.get("ingestion")}
    return result


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("inputs",nargs="*",type=Path)
    a.add_argument("--synthetic",action="store_true")
    a.add_argument("--sample-mod",type=int,default=12)
    a.add_argument("--calibration-start",default="2026-08-01")
    a.add_argument("--validation-start",default="2026-09-01")
    a.add_argument("--test-start",default="2026-10-01")
    a.add_argument("--test-end",default="2026-10-31")
    a.add_argument("--output",type=Path,default=Path("reports/adaptive.json"))
    args=a.parse_args(argv)
    if args.synthetic:
        if args.inputs:
            a.error("Do not mix fixture and archives")
        raw,kind=fixture(),"synthetic"
        cut=dict(calibration_start="2025-02-05",validation_start="2025-02-20",
                 test_start="2025-03-05",test_end="2025-03-16",warmup=14)
    else:
        raw,kind=ingest(args.inputs,sample_mod=args.sample_mod,source_kind="historical")
        cut=dict(calibration_start=args.calibration_start,validation_start=args.validation_start,
                 test_start=args.test_start,test_end=args.test_end)
    report=evaluate(raw,kind,**cut)
    report["sample_mod"]=1 if args.synthetic else args.sample_mod
    report["inputs"]=[]
    for path in args.inputs:
        with path.open("rb") as f:
            report["inputs"].append({"file":path.name,"sha256":hashlib.file_digest(f,"sha256").hexdigest()})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({k:report[k] for k in ("source_kind","phases","selected",
              "selected_vs_global_brier_improvement_95pct")},indent=2))
    print(json.dumps({k:{m:v[m] for m in ("brier","log_loss","roc_auc","average_precision")}
                      for k,v in report["test"].items()},indent=2))


if __name__=="__main__":
    main()
