"""Day-ahead departure disruption benchmark with strictly lagged history."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss, roc_auc_score, average_precision_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

LABELS = np.array([0, 1, 2])  # on time, >=5 min late, cancelled
RAW = {"Service:Date": "service_date", "Service:RDT-ID": "service_id",
       "Stop:RDT-ID": "stop_id", "Stop:Station code": "station",
       "Service:Company": "operator", "Service:Type": "service_type",
       "Stop:Departure time": "departure", "Stop:Departure delay": "departure_delay",
       "Stop:Departure cancelled": "departure_cancelled"}
COLS = list(RAW.values())
SOURCE = "https://www.rijdendetreinen.nl/en/open-data/train-archive"


def ingest(paths, sample_mod=1, stations=(), *, source_kind=None):
    """Stream raw archive CSV/gzip or normalized CSV; sample whole services by stable hash."""
    if sample_mod < 1:
        raise ValueError("sample_mod must be positive")
    if not paths or len({Path(p).resolve() for p in paths}) != len(paths):
        raise ValueError("Supply distinct input archives")
    frames, kinds = [], set()
    audit = {"input_rows": 0, "missing_identity_rows": 0, "invalid_service_date_rows": 0,
             "station_filtered_rows": 0, "sampled_out_rows": 0}
    for path in paths:
        names = pd.read_csv(path, nrows=0).columns
        raw = set(RAW).issubset(names)
        cols = list(RAW) if raw else COLS + ["source_kind"]
        if not set(cols).issubset(names):
            raise ValueError(f"Unsupported schema: {Path(path).name}")
        for chunk in pd.read_csv(path, usecols=cols, dtype=str, chunksize=100000, keep_default_na=False):
            audit["input_rows"] += len(chunk)
            if raw:
                chunk = chunk.rename(columns=RAW)
                if source_kind not in {"historical", "synthetic"}:
                    raise ValueError("Raw archives require explicit source_kind")
                kinds.add(source_kind)
            else:
                labels = chunk.pop("source_kind")
                if labels.isna().any() or labels.str.strip().eq("").any():
                    raise ValueError("Missing source kind")
                kinds.update(labels.unique())
            identity = ["service_id", "stop_id", "station", "service_date"]
            for col in identity:
                chunk[col] = chunk[col].str.strip()
            missing = chunk[identity].eq("").any(axis=1) | chunk[identity].isna().any(axis=1)
            audit["missing_identity_rows"] += int(missing.sum())
            chunk = chunk.loc[~missing].copy()
            bad_date = pd.to_datetime(chunk.service_date, format="%Y-%m-%d", errors="coerce").isna()
            audit["invalid_service_date_rows"] += int(bad_date.sum())
            chunk = chunk.loc[~bad_date].copy()
            chunk.station = chunk.station.str.upper()
            if stations:
                matched = chunk.station.isin(stations)
                audit["station_filtered_rows"] += int((~matched).sum())
                chunk = chunk.loc[matched]
            if sample_mod > 1:
                keys = chunk.service_id + "|" + chunk.service_date
                selected = pd.util.hash_pandas_object(keys, index=False) % sample_mod == 0
                audit["sampled_out_rows"] += int((~selected).sum())
                chunk = chunk.loc[selected]
            frames.append(chunk)
    if len(kinds) != 1 or not kinds <= {"historical", "synthetic"}:
        raise ValueError("One explicit source kind required")
    if source_kind is not None and kinds != {source_kind}:
        raise ValueError("Declared source kind disagrees with normalized data")
    df = pd.concat(frames, ignore_index=True)
    if df.stop_id.duplicated().any():
        raise ValueError("Duplicate stop identities; check overlapping archives")
    if df.empty:
        raise ValueError("No valid selected archive records")
    audit["selected_rows"] = len(df)
    df.attrs["ingestion"] = audit
    return df, kinds.pop()


def prepare(df):
    """Use scheduled timestamps and explicit known outcomes only."""
    df = df.copy()
    df["day"] = pd.to_datetime(df.service_date, format="%Y-%m-%d", errors="raise").dt.normalize()
    times = pd.to_datetime(df.departure, utc=True, format="ISO8601", errors="coerce")
    local = times.dt.tz_convert("Europe/Amsterdam")
    flag = df.departure_cancelled.astype(str).str.lower().str.strip().map(
        {"true": 1, "1": 1, "1.0": 1, "false": 0, "0": 0, "0.0": 0})
    delay = pd.to_numeric(df.departure_delay, errors="coerce")
    explicit_offset = df.departure.fillna("").str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", regex=True)
    valid = times.notna() & explicit_offset & (flag.eq(1) | (flag.eq(0) & np.isfinite(delay)))
    df["y"] = np.where(flag.eq(1), 2, np.where(delay.ge(5), 1, 0))
    df["hour"] = local.dt.hour
    df["weekday"] = local.dt.dayofweek
    df["month"] = local.dt.month
    for col in ("operator", "service_type", "station"):
        df[col] = df[col].fillna("unknown").astype(str)
    return df.loc[valid, ["day", "service_id", "station", "operator", "service_type",
                         "hour", "weekday", "month", "y"]].reset_index(drop=True)


def lagged_features(df, window=28, embargo=2):
    """Forecast day D using outcomes on service dates D-window through D-embargo.

    Entire days are added/evicted together. No actual delay from day D or D-1
    enters features. Archive finalization timing is not available, so this is a
    retrospective approximation, not proof of real-time availability.
    """
    if embargo < 2 or window < embargo:
        raise ValueError("Require a >=2-day embargo and a nonempty window")
    groups = [[], ["station"], ["station", "service_type", "operator"],
              ["station", "service_type", "operator", "hour"]]
    days = [(pd.Timestamp(d), part) for d, part in df.groupby("day", sort=True)]
    counts = [defaultdict(lambda: np.zeros(3, dtype=np.int64)) for _ in groups]
    queue = deque()
    pointer = 0
    blocks, priors = [], []

    def aggregate(day):
        result = [{(): np.bincount(day.y, minlength=3)}]
        for keys in groups[1:]:
            tab = day.groupby(keys + ["y"], observed=True).size().unstack(fill_value=0)
            result.append({k if isinstance(k, tuple) else (k,): row.to_numpy(dtype=np.int64)
                           for k, row in tab.reindex(columns=LABELS, fill_value=0).iterrows()})
        return result

    def apply(tables, sign):
        for store, table in zip(counts, tables):
            for k, value in table.items():
                store[k] += sign * value
                if not store[k].any():
                    del store[k]

    for date, part in days:
        while pointer < len(days) and days[pointer][0] <= date - pd.Timedelta(days=embargo):
            d, past = days[pointer]
            agg = aggregate(past)
            apply(agg, 1)
            queue.append((d, agg))
            pointer += 1
        while queue and queue[0][0] < date - pd.Timedelta(days=window):
            _, agg = queue.popleft()
            apply(agg, -1)
        global_counts = counts[0].get((), np.zeros(3))
        prior = np.tile((global_counts + 1) / (global_counts.sum() + 3), (len(part), 1))
        x = part[["hour", "weekday", "month"]].astype(float).to_numpy()
        x = np.column_stack([np.sin(2*np.pi*x[:, 0]/24), np.cos(2*np.pi*x[:, 0]/24),
                             np.sin(2*np.pi*x[:, 1]/7), np.cos(2*np.pi*x[:, 1]/7), x[:, 2]])
        for store, keys in zip(counts[1:], groups[1:]):
            values = np.array([store.get(tuple(k), np.zeros(3))
                               for k in part[keys].itertuples(index=False, name=None)])
            n = values.sum(axis=1, keepdims=True)
            prior = (values + 30*prior)/(n+30)
            x = np.column_stack([x, prior[:, 1:], np.log1p(n)])
        blocks.append(pd.DataFrame(x, index=part.index))
        priors.append(pd.DataFrame(prior, index=part.index))
    return (pd.concat(blocks).sort_index().to_numpy(),
            pd.concat(priors).sort_index().to_numpy())


def temperature(p, t):
    z = np.log(np.clip(p, 1e-12, 1))/t
    z -= z.max(axis=1, keepdims=True)
    z = np.exp(z)
    return z/z.sum(axis=1, keepdims=True)


def scores(y, p):
    risk = p[:, 1:].sum(axis=1)
    event = y != 0
    bins = []
    for i in range(10):
        mask = (risk >= i/10) & (risk < (i+1)/10 if i < 9 else risk <= 1)
        if mask.any():
            bins.append({"n": int(mask.sum()), "predicted": float(risk[mask].mean()),
                         "observed": float(event[mask].mean())})
    return {"log_loss": float(log_loss(y, p, labels=LABELS)),
            "brier": float(np.mean((event-risk)**2)),
            "roc_auc": float(roc_auc_score(event, risk)) if np.unique(event).size == 2 else None,
            "average_precision": float(average_precision_score(event, risk)) if np.unique(event).size == 2 else None,
            "calibration": bins}


def paired_ci(y, model, base, days, seed=42):
    """Paired circular 3-service-day block bootstrap of Brier improvement."""
    event = y != 0
    diff = (event-base[:, 1:].sum(axis=1))**2 - (event-model[:, 1:].sum(axis=1))**2
    daily = pd.DataFrame({"day": days, "diff": diff}).groupby("day")["diff"].agg(["sum", "count"]).to_numpy()
    n = len(daily)
    if n < 6:
        return None
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n, size=(1000, int(np.ceil(n/3))))
    idx = ((starts[..., None]+np.arange(3)) % n).reshape(1000, -1)[:, :n]
    samples = daily[idx].sum(axis=1)
    return [float(v) for v in np.quantile(samples[:, 0]/samples[:, 1], [.025, .975])]


def benchmark(df, source_kind):
    input_rows = len(df)
    df = prepare(df)
    dates = np.sort(df.day.unique())
    if len(dates) < 30:
        raise ValueError("Need at least 30 distinct service dates")
    if df.groupby("service_id").day.nunique().max() > 1:
        raise ValueError("Service identity crosses dates")
    x, rolling = lagged_features(df)
    masks = [df.day.isin(d).to_numpy() for d in np.split(dates, [int(.6*len(dates)), int(.8*len(dates))])]
    train, val, test = masks
    # The embargo also applies to fixed estimator training: remove the service
    # day immediately before validation and test boundaries.
    train &= df.day.le(pd.Timestamp(dates[int(.6*len(dates))])-pd.Timedelta(days=2)).to_numpy()
    val &= df.day.le(pd.Timestamp(dates[int(.8*len(dates))])-pd.Timedelta(days=2)).to_numpy()
    y = df.y.to_numpy()
    if set(y[train]) != set(LABELS):
        raise ValueError("Training set must contain all three outcomes")
    p0 = (np.bincount(y[train], minlength=3)+1)/(train.sum()+3)
    preds = {"global": np.tile(p0, (test.sum(), 1)), "rolling": rolling[test]}
    selection = {"rolling": float(log_loss(y[val], rolling[val], labels=LABELS))}
    for name, estimator in {
        "logistic": make_pipeline(StandardScaler(), LogisticRegression(max_iter=400)),
        "boosted": HistGradientBoostingClassifier(max_iter=100, max_leaf_nodes=15,
                                                   learning_rate=.08, l2_regularization=2,
                                                   early_stopping=False, random_state=42),
    }.items():
        estimator.fit(x[train], y[train])
        vp = estimator.predict_proba(x[val])
        t = min(np.geomspace(.5, 3, 25), key=lambda t: log_loss(y[val], temperature(vp,t),labels=LABELS))
        selection[name] = float(log_loss(y[val], temperature(vp,t),labels=LABELS))
        preds[name] = temperature(estimator.predict_proba(x[test]), t)
    winner = min(selection, key=selection.get)
    return {"source_kind": source_kind, "source": SOURCE if source_kind == "historical" else "generated fixture",
            "target": "day-ahead departure: on time (<5 min), delayed (>=5 min), cancelled",
            "history": "28 days, two-day embargo; rolling evaluation updates on earlier outcomes",
            "excluded_unknown_or_unscheduled": input_rows-len(df),
            "split": {k: {"rows": int(m.sum()), "start": str(df.day[m].min().date()),
                           "end": str(df.day[m].max().date())} for k,m in zip(["train","validation","test"],masks)},
            "validation_log_loss": selection, "selected_by_validation": winner,
            "test_class_counts": {str(i): int((y[test]==i).sum()) for i in LABELS},
            "test": {k: scores(y[test], p) for k,p in preds.items()},
            "selected_vs_rolling_brier_improvement_95pct": paired_ci(y[test],preds[winner],preds["rolling"],df.day[test].to_numpy())}


def fixture():
    rng = np.random.default_rng(42)
    rows = []
    for day in pd.date_range("2025-01-01", periods=75):
        shock = rng.random() < .18
        for i in range(180):
            station = ["A", "B", "C"][i%3]
            hour = 6+i%15
            late = rng.random() < (.08 + .18*(station=="B")+.12*(hour in (7,8,17))+.25*shock)
            cancel = rng.random() < (.025+.12*shock)
            rows.append([day.date().isoformat(), f"{day.date()}-{i}", f"{day.date()}-{i}", station,
                         "demo", "sprinter", (day+pd.Timedelta(hours=hour)).tz_localize("Europe/Amsterdam").isoformat(),
                         "8" if late else "0", str(cancel).lower()])
    return pd.DataFrame(rows, columns=COLS)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("inputs", nargs="*", type=Path)
    p.add_argument("--synthetic", action="store_true")
    p.add_argument("--source-kind", choices=["historical", "synthetic"], help="Required for raw archive input")
    p.add_argument("--sample-mod", type=int, default=1)
    p.add_argument("--station", action="append", default=[])
    p.add_argument("--output", type=Path, default=Path("reports/forecast.json"))
    a = p.parse_args(argv)
    if a.synthetic and (a.inputs or a.station or a.sample_mod != 1 or a.source_kind):
        p.error("Do not mix fixture and archive inputs")
    df, kind = (fixture(), "synthetic") if a.synthetic else ingest(a.inputs,a.sample_mod,[s.upper() for s in a.station],source_kind=a.source_kind)
    report = benchmark(df, kind)
    report["input_rows"] = len(df)
    report["ingestion"] = df.attrs.get("ingestion")
    report["sample_mod"] = a.sample_mod
    report["station_filter"] = a.station
    report["inputs"] = []
    for f in a.inputs:
        digest = hashlib.sha256()
        with f.open("rb") as handle:
            for block in iter(lambda: handle.read(1024*1024), b""):
                digest.update(block)
        report["inputs"].append({"file": f.name, "sha256": digest.hexdigest()})
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({"source_kind":kind,"selected":report["selected_by_validation"],
                      "test_brier":{k:v["brier"] for k,v in report["test"].items()}},indent=2))


if __name__ == "__main__":
    main()
