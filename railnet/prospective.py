"""Point-in-time inference for the frozen v0.9 timetable model.

This is an adapter contract, not an authenticated provider integration.
The collector's receipt timestamps and completed-event assertion must come
from a verified adapter before prospective results can be trusted.
"""
from __future__ import annotations

from datetime import date, datetime
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .generalization import HORIZONS, COVERAGES, risk_bounds
from .generalization_replay import load_bundle, load_native, expected_features
from .horizons import feature_frame
from .live_evaluation import number, operator
from .ns_snapshots import station_code, utc_stamp

SCHEMA="railnet-observed-service-1"
LOCAL=ZoneInfo("Europe/Amsterdam")
MAX_EVENT_AGE_SECONDS=120
MAX_SCHEDULE_AGE_SECONDS=900
SOURCE_KINDS=("synthetic","external_adapter")
SUPPORTED=("timetable_catboost","persistence","segment_adjusted")


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,
                      separators=(",",":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def exact_fields(value,fields):
    if not isinstance(value,dict) or set(value)!=set(fields):
        raise ValueError("Unexpected input fields; use only the observed-service schema")


def token(value):
    if not isinstance(value,str) or not value.strip() or len(value)>200:
        raise ValueError("Missing or invalid identity/category")
    return value.strip()


def stamp(value):
    if not isinstance(value,str):
        raise ValueError("Expected explicit timezone-aware timestamp string")
    return utc_stamp(value)


def seconds(a,b):
    return (datetime.fromisoformat(a)-datetime.fromisoformat(b)).total_seconds()


def normalize(request):
    exact_fields(request,("schema","source_kind","provider","service_date",
        "train_number","operator","service_type","schedule_received_at",
        "origin_index","stops","departure"))
    if request["schema"]!=SCHEMA or request["source_kind"] not in SOURCE_KINDS:
        raise ValueError("Wrong observed-service schema/source")
    provider=token(request["provider"])
    # Board data and retrospective archives are not completed-event adapters.
    if provider.lower() in {"ns-reisinformatie-v2","rijdendetreinen-archive","archive"}:
        raise ValueError("Board estimates and finalized archives are not confirmed live events")
    day=date.fromisoformat(request["service_date"])
    if day.isoformat()!=request["service_date"]:
        raise ValueError("Require canonical service date")
    train=number(request["train_number"])
    if train is None:
        raise ValueError("Require a single numeric train number")
    schedule=stamp(request["schedule_received_at"])
    stops=request["stops"]
    i=request["origin_index"]
    if (not isinstance(stops,list) or not 2<=len(stops)<=100 or
        isinstance(i,bool) or not isinstance(i,int) or not 0<=i<len(stops)-1):
        raise ValueError("Invalid ordered schedule or origin")
    clean=[]
    for j,s in enumerate(stops):
        exact_fields(s,("station","arrival","departure"))
        arr=stamp(s["arrival"]) if s["arrival"] is not None else None
        dep=stamp(s["departure"]) if s["departure"] is not None else None
        if (j>0 and arr is None) or (j<len(stops)-1 and dep is None):
            raise ValueError("Missing intermediate scheduled event")
        if arr is not None and dep is not None and dep<arr:
            raise ValueError("Inconsistent scheduled dwell")
        station=station_code(s["station"])
        if clean:
            prev=clean[-1]
            runtime=seconds(arr,prev["departure"])/60
            if prev["station"]==station or not 0<runtime<=180:
                raise ValueError("Invalid adjacent scheduled movement")
        clean.append({"station":station,"arrival":arr,"departure":dep})
    obs=request["departure"]
    exact_fields(obs,("event_id","status","event_time","received_at"))
    if obs["status"]!="confirmed_departure":
        raise ValueError("Only confirmed completed departures are eligible")
    event,received=stamp(obs["event_time"]),stamp(obs["received_at"])
    if received<event:
        raise ValueError("Observation receipt predates completed event")
    # Keep service date explicit; do not infer it from UTC/local clock time.
    scheduled=datetime.fromisoformat(clean[i]["departure"]).astimezone(LOCAL).date()
    if not 0<=(scheduled-day).days<=1:
        raise ValueError("Origin schedule does not agree with declared service date")
    return {"schema":SCHEMA,"source_kind":request["source_kind"],"provider":provider,
            "service_date":day.isoformat(),"train_number":train,
            "operator":token(request["operator"]),"service_type":token(request["service_type"]),
            "schedule_received_at":schedule,"origin_index":i,"stops":clean,
            "departure":{"event_id":token(obs["event_id"]),"status":"confirmed_departure",
                         "event_time":event,"received_at":received}}


def origin_key(req):
    s=req["stops"][req["origin_index"]]
    return (req["service_date"],req["train_number"],operator(req["operator"]),
            s["station"],s["departure"])


def feature_rows(req):
    """Match the historical model's feature clock to the observed event time."""
    i=req["origin_index"]
    origin=req["stops"][i]
    event=req["departure"]["event_time"]
    delay=seconds(event,origin["departure"])/60
    day=date.fromisoformat(req["service_date"])
    hour=datetime.fromisoformat(event).astimezone(LOCAL).hour
    rows=[]
    for h in HORIZONS:
        if i+h>=len(req["stops"]):
            continue
        target=req["stops"][i+h]
        runtime=seconds(target["arrival"],origin["departure"])/60
        if not 0<runtime<=360:
            continue
        rows.append({"horizon":h,"runtime":runtime,"up_dep_delay":delay,
                     "issue_hour":hour,"weekday":day.weekday(),"operator":req["operator"],
                     "service_type":req["service_type"],"up_station":origin["station"],
                     "station":target["station"],"leg":origin["station"]+">"+target["station"],
                     "scheduled_arrival":target["arrival"]})
    return pd.DataFrame(rows)


class FrozenPredictor:
    def __init__(self,directory,source_kind):
        self.directory=Path(directory)
        self.manifest=load_bundle(directory,source_kind)
        self.bundle_sha256=digest(self.manifest)
        self.models={}
        self.offsets={tuple(r["key"]):float(r["offset"]) for r in self.manifest["segment_offsets"]}
        for v in set(self.manifest["selected"].values())&{"timetable_catboost"}:
            self.models[v]=load_native(directory,self.manifest,v)

    def predict(self,request,*,decision_time):
        req=normalize(request)
        decision=stamp(decision_time)
        m=self.manifest
        if (req["source_kind"]=="synthetic")!=(m["source_kind"]=="synthetic"):
            raise ValueError("Synthetic and historical models/inputs cannot mix")
        observed=req["departure"]
        if max(observed["received_at"],req["schedule_received_at"])>decision:
            raise ValueError("Input was not available at decision time")
        if date.fromisoformat(req["service_date"])<date.fromisoformat(m["earliest_evaluation_issue_date"]):
            raise ValueError("Service precedes evaluation boundary")
        earliest=datetime.fromisoformat(m["earliest_evaluation_issue_date"]).replace(tzinfo=LOCAL)
        if datetime.fromisoformat(observed["event_time"])<earliest:
            raise ValueError("Observed event precedes evaluation boundary")
        rows=feature_rows(req)
        stale=(seconds(decision,observed["event_time"])>MAX_EVENT_AGE_SECONDS or
               seconds(decision,req["schedule_received_at"])>MAX_SCHEDULE_AGE_SECONDS)
        results=[]
        for h in HORIZONS:
            winner=m["selected"][str(h)]
            item={"horizon":h,"model":winner,"status":"unavailable_horizon"}
            p=rows.loc[rows.horizon.eq(h)] if not rows.empty else rows
            if p.empty:
                results.append(item)
                continue
            r=p.iloc[0]
            item.update(station=r.station,scheduled_arrival=r.scheduled_arrival,
                        persistence_delay_minutes=float(r.up_dep_delay))
            if stale:
                item["status"]="stale_input"
            elif winner not in SUPPORTED:
                item["status"]="unsupported_model_features"
            else:
                base=float(r.up_dep_delay)
                if winner=="timetable_catboost":
                    x=feature_frame(p)
                    if list(x.columns)!=expected_features(winner):
                        raise ValueError("Feature contract mismatch")
                    q=np.asarray(self.models[winner].predict(x),dtype=float)+base
                else:
                    point=base
                    if winner=="segment_adjusted":
                        key=(h,r.operator,r.service_type,r.leg)
                        point+=self.offsets.get(key,float(m["segment_medians"][str(h)]))
                    q=np.full((1,3),point)
                if q.shape!=(1,3) or not np.isfinite(q).all():
                    raise ValueError("Invalid model output")
                center=float(q[0,1])
                arrival=pd.Timestamp(r.scheduled_arrival)+pd.Timedelta(minutes=center)
                if arrival<=pd.Timestamp(decision):
                    item["status"]="noncausal_prediction"
                else:
                    intervals={}
                    for coverage in COVERAGES:
                        lo,hi=risk_bounds(q,np.array([base]),
                            m["interval_calibration"][str(h)][str(coverage)])
                        low,high=float(lo[0]),float(hi[0])
                        if not np.isfinite([low,high]).all() or not low<=center<=high:
                            raise ValueError("Invalid interval")
                        intervals[str(coverage)]=[low,high]
                    item.update(status="estimated",predicted_delay_minutes=center,
                                intervals_delay_minutes=intervals,
                                predicted_arrival=arrival.isoformat(),
                                feature_sha256=digest(feature_frame(p).iloc[0].to_dict()))
            results.append(item)
        return {"schema":"railnet-point-in-time-prediction-1",
                "source_kind":req["source_kind"],"bundle_sha256":self.bundle_sha256,
                "decision_time":decision,"input_sha256":digest(req),
                "origin_key":list(origin_key(req)),"forecasts":results,
                "limitations":"Conditional on completed arrival; adapter provenance is not independently verified."}
