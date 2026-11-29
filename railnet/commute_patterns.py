"""Fixed chronological screening of recurring weekday/time disruption patterns.

Compare a scheduled local two-hour slot against other times on the same
weekday in the same archive month. Selection uses earlier months only.
Worst-case missing-outcome bounds are not sampling confidence intervals.
"""
from fractions import Fraction

WEEKDAYS=("Monday","Tuesday","Wednesday","Thursday","Friday")
PERIODS=tuple(f"{h:02d}:00-{h+2:02d}:00" for h in range(0,24,2))
MIN_KNOWN=20
MIN_DAYS=3
MIN_COMPLETENESS=Fraction(9,10)
MIN_DEVELOPMENT_EXCESS=Fraction(1,20)


def group_stats(x):
    k=x.loc[x.known]
    n=len(x)
    known=len(k)
    events=int((k.cancelled|k.delay.ge(5)).sum())
    days=k.calendar_date.nunique()
    return {"scheduled":n,"known":known,"known_local_dates":int(days),
            "disrupted":events,
            "known_fraction":known/n if n else None,
            "known_disruption_pct":round(100*events/known,2) if known else None,
            "missing_outcome_bounds_pct":
                [round(100*events/n,2),round(100*(events+n-known)/n,2)] if n else None}


def supported(s):
    return (s["known"]>=MIN_KNOWN and s["known_local_dates"]>=MIN_DAYS and
            Fraction(s["known"],s["scheduled"])>=MIN_COMPLETENESS)


def comparison(x,month,day,period):
    same=x.loc[x.archive_month.eq(month)&x.day.eq(day)]
    slot=group_stats(same.loc[same.period.eq(period)])
    other=group_stats(same.loc[~same.period.eq(period)])
    row={"archive_month":month,"slot":slot,"other_times_same_weekday":other,
         "status":"insufficient_support","known_excess_pp":None,
         "missing_outcome_excess_bounds_pp":None}
    if not supported(slot) or not supported(other):
        return row,None
    sn,sk,se=(slot[k] for k in ("scheduled","known","disrupted"))
    on,ok,oe=(other[k] for k in ("scheduled","known","disrupted"))
    lo=Fraction(se,sn)-Fraction(oe+on-ok,on)
    hi=Fraction(se+sn-sk,sn)-Fraction(oe,on)
    row.update(status="supported",
               known_excess_pp=round(100*float(Fraction(se,sk)-Fraction(oe,ok)),2),
               missing_outcome_excess_bounds_pp=[round(100*float(lo),2),round(100*float(hi),2)])
    return row,lo


def recurring_patterns(x,months):
    months=sorted(months)
    if len(months)!=len(set(months)):
        raise ValueError("Duplicate archive months")
    if set(x.archive_month.unique())-set(months):
        raise ValueError("Observation outside declared archive months")
    result={"protocol":{"minimum_known_each_group":MIN_KNOWN,
                        "minimum_known_local_dates_each_group":MIN_DAYS,
                        "minimum_known_fraction_each_group":float(MIN_COMPLETENESS),
                        "minimum_development_lower_excess_pp":5,
                        "replication_rule":"strictly positive worst-case lower excess on the last month"},
            "status":"insufficient_months","development_months":months[:-1],
            "replication_month":months[-1] if months else None,
            "candidate_count":0,"replicated_count":0,"candidates":[],
            "limitations":"Retrospective chronological descriptive screen, not an untouched model holdout, statistical significance, causal attribution or future risk. Other times can differ in service mix. No transfer or passenger data."}
    if len(months)<3:
        return result
    development=x.loc[x.archive_month.isin(months[:-1])]
    candidates=[]
    # Enumerate a fixed calendar grid; never derive slots or ordering from
    # last-month observations. Compare only disjoint groups.
    for day in WEEKDAYS:
        for period in PERIODS:
            comparisons=[comparison(development,m,day,period) for m in months[:-1]]
            if any(lo is None or lo<MIN_DEVELOPMENT_EXCESS for _,lo in comparisons):
                continue
            candidates.append((min(lo for _,lo in comparisons),day,period,
                               [r for r,_ in comparisons]))
    candidates.sort(key=lambda c:(-c[0],WEEKDAYS.index(c[1]),c[2]))
    # Freeze the candidate list and order before looking at replication data.
    replication=x.loc[x.archive_month.eq(months[-1])]
    rows=[]
    for lo,day,period,history in candidates:
        later,bound=comparison(replication,months[-1],day,period)
        status=("insufficient_replication_support" if bound is None else
                "replicated" if bound>0 else "not_replicated")
        rows.append({"weekday":day,"period":period,
                     "minimum_development_lower_excess_pp":round(100*float(lo),2),
                     "development":history,"replication":later,"status":status})
    result.update(status="screen_complete",candidate_count=len(rows),
                  replicated_count=sum(r["status"]=="replicated" for r in rows),
                  candidates=rows)
    return result
