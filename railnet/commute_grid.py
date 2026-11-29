"""Complete historical local-time grid with explicit unsupported and empty cells."""
from .commute_patterns import PERIODS,group_stats,supported

DAYS=("Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday")


def calendar_grid(x,months):
    months=sorted(months)
    if len(months)!=len(set(months)) or set(x.archive_month.unique())-set(months):
        raise ValueError("Invalid calendar grid months")
    if set(x.day.unique())-set(DAYS) or set(x.period.unique())-set(PERIODS):
        raise ValueError("Unexpected local weekday or period")
    groups={}
    for month,frame in [(None,x)]+[(m,x.loc[x.archive_month.eq(m)]) for m in months]:
        for (day,period),g in frame.groupby(["day","period"],sort=False):
            s=group_stats(g)
            k=g.loc[g.known]
            s["cancelled"]=int(k.cancelled.sum())
            s["delay5"]=int((~k.cancelled&k.delay.ge(5)).sum())
            if s["cancelled"]+s["delay5"]!=s["disrupted"]:
                raise ValueError("Disruption counts do not reconcile")
            groups[month,day,period]=s
    rows=[]
    for month in [None]+months:
        for day in DAYS:
            for period in PERIODS:
                s=groups.get((month,day,period),{
                    "scheduled":0,"known":0,"known_local_dates":0,"disrupted":0,
                    "cancelled":0,"delay5":0,"known_fraction":None,
                    "known_disruption_pct":None,"missing_outcome_bounds_pct":None})
                status=("no_observations" if not s["scheduled"] else
                        "supported" if supported(s) else "insufficient_support")
                rows.append(dict(archive_month=month,weekday=day,period=period,status=status,**s))
    return rows
