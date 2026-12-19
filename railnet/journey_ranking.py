"""Fixed chronological historical journey-ranking baseline.

Earlier-month outcome frequencies only, with conservative support gates and
shrinkage. The last month's candidates and selections are locked before
reading their outcomes. Never a prospective/live passenger probability.
"""
from collections import Counter,defaultdict
from datetime import date,timedelta
from pathlib import Path
import argparse
import hashlib
import json

import pandas as pd

from .timetable_journeys import (query,required_days,read_schedule_days,
                                services,search_prepared)
from .journey_outcomes import requested,read_endpoints,evaluate,summarize
from .journey_decision_audit import (decision_effect,summarize_effects,
                                    timing_effect,summarize_timing)

MONTHS=("2026-05","2026-06","2026-07")
QUERIES=(("LEDN","HFD","07:00",60,40),("HFD","LEDN","16:00",60,40),
         ("LEDN","UT","07:00",100,40))
MIN_KNOWN=30
MIN_DAYS=6
MIN_COMPLETENESS=.90
PRIOR_STRENGTH=10
MIN_GAIN=.02
MAX_PLANNED_PENALTY=15
LIMIT=20


def plan(month):
    first=date.fromisoformat(month+"-01")
    # Fixed local Mondays and Thursdays on dates 8–28; no month-boundary days.
    for i in range(7,28):
        d=first+timedelta(days=i)
        if d.weekday() not in (0,3):
            continue
        for a,b,clock,deadline,window in QUERIES:
            ts=pd.Timestamp(f"{d.isoformat()}T{clock}").tz_localize("Europe/Amsterdam")
            yield d.isoformat(),query(a,b,ts.isoformat(),duration_minutes=deadline,
                                    departure_window_minutes=window,limit=LIMIT)


def scope(r):
    return r["origin"],r["destination"]


def features(r,j):
    margin=j["scheduled_transfer_minutes"]
    transfer="direct" if j["transfers"]==0 else "5-9" if margin<10 else "10-19" if margin<20 else "20+"
    slack=(pd.Timestamp(r["arrival_deadline_utc"])-pd.Timestamp(j["scheduled_arrival_utc"])).total_seconds()/60
    return (*scope(r),transfer,"0-9" if slack<10 else "10-19" if slack<20 else "20+")


def day(r):
    return pd.Timestamp(r["query_start_utc"]).tz_convert("Europe/Amsterdam").date().isoformat()


def aggregate(rows):
    known=[(d,y) for d,y in rows if y is not None]
    n=len(known)
    return {"rows":len(rows),"known":n,"days":len({d for d,_ in known}),
            "successes":sum(y for _,y in known)}


def supported(s):
    return (s["known"]>=MIN_KNOWN and s["days"]>=MIN_DAYS
            and s["known"]/s["rows"]>=MIN_COMPLETENESS)


def fit(scored,*,before_month):
    by_route,by_group=defaultdict(list),defaultdict(list)
    for entry in scored:
        r=entry["search"]
        d=day(r)
        if d[:7]>=before_month:
            raise ValueError("Training query is not strictly earlier than replication")
        if len(r["journeys"])!=len(entry["outcomes"]):
            raise ValueError("Journey and outcome counts disagree")
        for j,o in zip(r["journeys"],entry["outcomes"]):
            row=(d,o["completed_by_deadline"])
            by_route[scope(r)].append(row)
            by_group[features(r,j)].append(row)
    return ({k:aggregate(v) for k,v in by_route.items()},
            {k:aggregate(v) for k,v in by_group.items()})


def predict(model,r,j):
    routes,groups=model
    route=routes.get(scope(r))
    if route is None or not supported(route):
        return {"probability":None,"baseline_probability":None,"support":"insufficient_route"}
    # Laplace smoothing prevents certainty from a finite historical sample.
    base=(route["successes"]+1)/(route["known"]+2)
    group=groups.get(features(r,j))
    if group is None or not supported(group):
        return {"probability":base,"baseline_probability":base,"support":"route_only"}
    p=(group["successes"]+PRIOR_STRENGTH*base)/(group["known"]+PRIOR_STRENGTH)
    return {"probability":p,"baseline_probability":base,"support":"group"}


def schedule_fingerprint(r):
    """Bind locked indexes to the exact ordered, schedule-only search result.

    This is an accidental-mismatch guard, not a cryptographic pilot seal.
    """
    payload=json.dumps(r,sort_keys=True,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def select(model,r):
    """Pure schedule-only choice, no test outcome argument."""
    forecasts=[predict(model,r,j) for j in r["journeys"]]
    if not forecasts:
        return {"schedule_sha256":schedule_fingerprint(r),"baseline_index":None,"selected_index":None,"forecasts":[]}
    selected=0
    base=forecasts[0]["probability"]
    start=pd.Timestamp(r["journeys"][0]["scheduled_arrival_utc"])
    if base is not None:
        for i,(j,p) in enumerate(zip(r["journeys"],forecasts)):
            delay=(pd.Timestamp(j["scheduled_arrival_utc"])-start).total_seconds()/60
            if (delay<=MAX_PLANNED_PENALTY and p["support"]=="group"
                and p["probability"]>=base+MIN_GAIN
                and p["probability"]>forecasts[selected]["probability"]):
                selected=i
    return {"schedule_sha256":schedule_fingerprint(r),"baseline_index":0,"selected_index":selected,"forecasts":forecasts}


def score_locked(scored,locked):
    if len(scored)!=len(locked):
        raise ValueError("Locked query count differs")
    dispositions=[]
    pairs=Counter()
    by_scope=defaultdict(Counter)
    losses=[]
    by_day=defaultdict(list)
    effects=[]
    effects_by_scope=defaultdict(list)
    timing=[]
    timing_by_scope=defaultdict(list)
    for entry,choice in zip(scored,locked):
        r,o=entry["search"],entry["outcomes"]
        if choice.get("schedule_sha256")!=schedule_fingerprint(r):
            raise ValueError("Locked schedule identity or candidate order differs")
        ps=choice["forecasts"]
        if len(o)!=len(ps) or len(o)!=len(r["journeys"]):
            raise ValueError("Locked forecast count differs")
        a,b=choice["baseline_index"],choice["selected_index"]
        if (o and (type(a) is not int or a!=0 or type(b) is not int or not 0<=b<len(o))
            or not o and (a is not None or b is not None)):
            raise ValueError("Invalid locked choice indexes")
        route=" to ".join(scope(r))
        # Retain an explicit empty audit for routes without any candidates.
        route_effects=effects_by_scope[route]
        route_timing=timing_by_scope[route]
        if o:
            record=(day(r),decision_effect(o,a,b))
            effects.append(record)
            route_effects.append(record)
            time_record=timing_effect(r,o,a,b)
            timing.append(time_record)
            route_timing.append(time_record)
        dispositions.extend(o)
        for out,p in zip(o,ps):
            y=out["completed_by_deadline"]
            if y is not None and p["probability"] is not None:
                group_loss=(p["probability"]-y)**2
                route_loss=(p["baseline_probability"]-y)**2
                losses.append((group_loss,route_loss))
                by_day[day(r)].append((group_loss,route_loss))
        c=Counter(queries=1)
        if not o:
            c["no_candidates"]+=1
        else:
            c["changed_choice"]+=int(a!=b)
            y0,y1=o[a]["completed_by_deadline"],o[b]["completed_by_deadline"]
            if y0 is None or y1 is None:
                c["unknown_pair"]+=1
            else:
                c["known_pair"]+=1
                c["baseline_success"]+=y0
                c["selected_success"]+=y1
                c["improved"]+=int(y1>y0)
                c["worsened"]+=int(y1<y0)
        pairs.update(c)
        by_scope[route].update(c)
    def average(xs,i):
        return sum(x[i] for x in xs)/len(xs) if xs else None
    day_means=[(average(v,0),average(v,1)) for v in by_day.values()]
    return {"all_candidate_outcomes":summarize(dispositions),
            "paired_query_counts":dict(pairs),"paired_by_route":{k:dict(v) for k,v in by_scope.items()},
            "paired_decision_effect":{"overall":summarize_effects(effects),
                "by_route":{k:summarize_effects(v) for k,v in effects_by_scope.items()},
                "interpretation":"Selected minus timetable baseline success fraction; missing-outcome bounds are descriptive, not confidence intervals. Empty searches are excluded."},
            "paired_timing_effect":{"overall":summarize_timing(timing),
                "by_route":{k:summarize_timing(v) for k,v in timing_by_scope.items()},
                "interpretation":"Selected minus timetable baseline arrival time in minutes. Observed differences require two completed itinerary proxies with known arrival times (including late completions); unavailable outcomes are not imputed. Descriptive only."},
            "candidate_brier":{"scored":len(losses),"local_query_days":len(by_day),
                               "group_or_fallback":average(losses,0),"route_rate":average(losses,1),
                               "day_equal_weight_group_or_fallback":average(day_means,0),
                               "day_equal_weight_route_rate":average(day_means,1)}}


def prepare(path,month):
    planned=list(plan(month))
    days=set().union(*(required_days(q) for _,q in planned))
    schedule,inputs=read_schedule_days([path],days)
    reports=[]
    cached_day=None
    for d,q in planned:
        if cached_day!=d:
            subset=schedule.loc[schedule.service_date.isin(required_days(q))]
            timetable,audit=services(subset,q)
            cached_day=d
        reports.append(search_prepared(timetable,audit,q))
    return reports,inputs


def run(paths):
    by_name={Path(p).name:Path(p) for p in paths}
    expected={f"services-{m}.csv.gz" for m in MONTHS}
    if set(by_name)!=expected or len(paths)!=len(expected):
        raise ValueError("Supply the three exact protocol archive months")
    training=[]
    reports=[]
    for month in MONTHS[:-1]:
        path=by_name[f"services-{month}.csv.gz"]
        schedules,inputs=prepare(path,month)
        outcomes=read_endpoints([path],inputs,requested(schedules))
        scored,audit=evaluate(schedules,outcomes)
        training.extend(scored)
        reports.append({"month":month,"inputs":inputs,"endpoint_audit":audit,
                        "queries":len(scored),"outcomes":summarize([o for e in scored for o in e["outcomes"]])})
    model=fit(training,before_month=MONTHS[-1])
    path=by_name[f"services-{MONTHS[-1]}.csv.gz"]
    schedules,inputs=prepare(path,MONTHS[-1])
    # Selection is finished for EVERY replication query before opening its labels.
    locked=[select(model,r) for r in schedules]
    outcomes=read_endpoints([path],inputs,requested(schedules))
    scored,audit=evaluate(schedules,outcomes)
    return {"schema":"railnet-journey-ranking-experiment-1","source_kind":"historical_archive",
            "protocol":{"development_months":list(MONTHS[:-1]),"replication_month":MONTHS[-1],
                        "queries":[list(q) for q in QUERIES],"query_days":"Mondays and Thursdays, dates 8–28",
                        "candidate_limit":LIMIT,"minimum_known":MIN_KNOWN,"minimum_days":MIN_DAYS,
                        "minimum_completeness":MIN_COMPLETENESS,"prior_strength":PRIOR_STRENGTH,
                        "minimum_probability_gain":MIN_GAIN,"maximum_planned_arrival_penalty_minutes":MAX_PLANNED_PENALTY},
            "development":reports,"replication":{"inputs":inputs,"endpoint_audit":audit,
                "queries":len(scored),**score_locked(scored,locked)},
            "limitations":"Retrospective scheduled archives, not verified historical publication snapshots. "
                "Joint endpoint feasibility under a fixed transfer margin is not passenger ground truth. "
                "Candidate itineraries share trains and dates; scores are descriptive, not independent samples. "
                "No automatic promotion, no tuning on replication results, no live accuracy claim."}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("archives",type=Path,nargs="+")
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args(argv)
    result=run(a.archives)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open("x",encoding="utf-8") as f:
        f.write(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,separators=(",",":"),allow_nan=False))


if __name__=="__main__":
    main()
