"""Aggregate live feature-support audit against a frozen training sample.

No outcomes, individual live train IDs or raw feature rows are retained.
This is descriptive distribution monitoring, not a model-selection gate.
"""
from __future__ import annotations

from collections import Counter
import math

from .generalization import HORIZONS
from .prospective import feature_rows
from .training_profile import SCHEMA


def count_map(rows,fields,total):
    out={}
    for row in rows:
        key=tuple(row[f] for f in fields)
        n=row["rows"]
        if (key in out or not all(isinstance(k,str) and k for k in key)
            or isinstance(n,bool) or not isinstance(n,int) or n<=0):
            raise ValueError("Invalid training category support")
        out[key]=n
    if sum(out.values())!=total:
        raise ValueError("Training support counts do not reconcile")
    return out


def support_band(n):
    if n==0:
        return "unseen"
    if n<10:
        return "1_to_9"
    if n<100:
        return "10_to_99"
    return "100_or_more"


class LiveFeatureAudit:
    def __init__(self,profile,bundle_sha256):
        if (profile.get("schema")!=SCHEMA or
            profile.get("source_kind")!="historical_training_inputs_only" or
            profile.get("bundle_sha256")!=bundle_sha256 or
            set(profile.get("horizons",{}))!=set(map(str,HORIZONS))):
            raise ValueError("Training profile does not match frozen model")
        self.bundle_sha256=bundle_sha256
        self.reference={}
        self.counts={str(h):Counter() for h in HORIZONS}
        self.requests=0
        for h in HORIZONS:
            row=profile["horizons"][str(h)]
            total=row["rows"]
            if isinstance(total,bool) or not isinstance(total,int) or total<=0:
                raise ValueError("Invalid training row count")
            stations=row["station_support"]
            if set(stations)!={"up_station","station"}:
                raise ValueError("Missing training station support")
            for values in stations.values():
                if (any(not isinstance(k,str) or not k or isinstance(n,bool) or
                        not isinstance(n,int) or n<=0 for k,n in values.items())
                    or sum(values.values())!=total):
                    raise ValueError("Invalid station support")
            numeric={}
            for c in ("up_dep_delay","runtime"):
                p=row["numeric"][c]
                a=[p[k] for k in ("min","p01","median","p99","max")]
                if (p["rows"]!=total or not all(math.isfinite(x) for x in a)
                    or a!=sorted(a) or not 0<=p["fraction_noninteger"]<=1):
                    raise ValueError("Invalid numerical feature profile")
                numeric[c]=p
            self.reference[str(h)]={"rows":total,
                "operator_types":count_map(row["operator_type_support"],
                                           ("operator","service_type"),total),
                "routes":count_map(row["operator_type_leg_support"],
                                   ("operator","service_type","leg"),total),
                "stations":stations,"numeric":numeric}
        if sum(v["rows"] for v in self.reference.values())!=profile.get("rows"):
            raise ValueError("Training profile total does not reconcile")

    def observe(self,request):
        """Audit issueable model features. Never change requests or predictions."""
        self.requests+=1
        rows=feature_rows(request)
        for row in rows.itertuples(index=False):
            h=str(row.horizon)
            ref=self.reference[h]
            count=self.counts[h]
            count["feature_rows"]+=1
            pair=(row.operator,row.service_type)
            n=ref["operator_types"].get(pair,0)
            count["operator_type_support:"+support_band(n)]+=1
            n=ref["routes"].get((*pair,row.leg),0)
            count["route_support:"+support_band(n)]+=1
            for col in ("up_station","station"):
                if getattr(row,col) not in ref["stations"][col]:
                    count[col+":unseen"]+=1
            for col in ("up_dep_delay","runtime"):
                value=float(getattr(row,col))
                p=ref["numeric"][col]
                if not math.isfinite(value):
                    raise ValueError("Nonfinite live feature")
                if abs(value-round(value))>1e-8:
                    count[col+":noninteger"]+=1
                if value<p["min"] or value>p["max"]:
                    count[col+":outside_training_range"]+=1
                if value<p["p01"] or value>p["p99"]:
                    count[col+":outside_training_p01_p99"]+=1
                if value<0:
                    count[col+":negative"]+=1

    def summary(self):
        return {"schema":"railnet-live-feature-support-1",
                "bundle_sha256":self.bundle_sha256,"observed_requests":self.requests,
                "horizons":{h:{"training_rows":self.reference[h]["rows"],
                               "training_fraction_noninteger":{k:p["fraction_noninteger"]
                                   for k,p in self.reference[h]["numeric"].items()},
                               "live_counts":dict(sorted(c.items()))}
                            for h,c in self.counts.items()},
                "limitations":"Descriptive support on reconciled live feature rows only. Unseen categories and range exceedances are not accuracy measurements; no inputs are modified."}
