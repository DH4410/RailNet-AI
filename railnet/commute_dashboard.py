"""Self-contained historical reliability report; no live data or passenger records."""
from __future__ import annotations

import argparse
from fractions import Fraction
from html import escape
import json
from pathlib import Path
import re

from .commute_grid import DAYS
from .commute_patterns import PERIODS, supported

SCHEMA="railnet-commute-audit-4"
SCOPES=("Hoofddorp departures","Hoofddorp arrivals","Hoofddorp to Leiden","Leiden to Hoofddorp")
COUNTS=("scheduled","known","known_local_dates","disrupted","cancelled","delay5")
LIMITATIONS=("Historical completed-month archive observations only. Not a current timetable, "
             "live forecast, guarantee of future performance or explanation of disruption causes. "
             "Counts are planned train events, not passengers. Cancelled or 5+ minutes late "
             "means cancellation or a completed arrival/departure at least five minutes late. "
             "Unknown outcomes are excluded from known-outcome rates. Bounds assign all unknown "
             "outcomes to either extreme; they are not statistical confidence intervals. "
             "A missing cell does not establish that a service will never operate.")


def count(row,k):
    n=row[k]
    if type(n) is not int or n<0:
        raise ValueError("Invalid count: "+k)
    return n


def percentage(n,d):
    return round(100*n/d,2) if d else None


def validate_cell(row):
    n,k,d,e,c,l=(count(row,col) for col in COUNTS)
    if not 0<=d<=k<=n or (k>0)!=(d>0) or not 0<=c+l==e<=k:
        raise ValueError("Calendar cell counts do not reconcile")
    expected="no_observations" if not n else "supported" if supported(row) else "insufficient_support"
    if row["status"]!=expected:
        raise ValueError("Calendar cell support differs from counts")
    if row["known_disruption_pct"]!=percentage(e,k) or row["known_fraction"]!=(k/n if n else None):
        raise ValueError("Calendar cell rate differs from counts")
    bounds=[percentage(e,n),percentage(e+n-k,n)] if n else None
    if row["missing_outcome_bounds_pct"]!=bounds:
        raise ValueError("Calendar cell bounds differ from counts")
    return row


def verify(report):
    """Fail closed on incomplete grids or inconsistent aggregate denominators."""
    if report["schema"]!=SCHEMA or set(report["results"])!=set(SCOPES):
        raise ValueError("Unsupported audit schema or scope")
    months=[]
    for a in report["archives"]:
        m=re.fullmatch(r"services-([0-9]{4}-(?:0[1-9]|1[0-2]))\.csv\.gz",a["file"])
        if m is None or not re.fullmatch(r"[a-f0-9]{64}",a["sha256"]):
            raise ValueError("Invalid archive provenance")
        months.append(m[1])
    months=sorted(months)
    if not months or len(months)!=len(set(months)):
        raise ValueError("Invalid archive calendar")
    expected={(m,d,p) for m in [None]+months for d in DAYS for p in PERIODS}
    lookups={}
    for name in SCOPES:
        result=report["results"][name]
        cells={}
        for row in result["calendar_grid"]:
            key=(row["archive_month"],row["weekday"],row["period"])
            if key not in expected or key in cells:
                raise ValueError("Unexpected or duplicate grid cell")
            cells[key]=validate_cell(row)
        if set(cells)!=expected:
            raise ValueError("Missing calendar grid cells")
        totals=result["total"]
        for col in ("scheduled","known","cancelled","delay5"):
            if sum(cells[None,d,p][col] for d in DAYS for p in PERIODS)!=count(totals,col):
                raise ValueError("Pooled grid disagrees with audit totals")
            for d in DAYS:
                for p in PERIODS:
                    if cells[None,d,p][col]!=sum(cells[m,d,p][col] for m in months):
                        raise ValueError("Pooled grid disagrees with monthly cells")
        by_month={}
        for m in result["by_archive_month"]:
            key=m["archive_month"]
            if key in by_month or key not in months:
                raise ValueError("Duplicate or unexpected monthly summary")
            by_month[key]=m
        for m in months:
            for col in ("scheduled","known","cancelled","delay5"):
                n=count(by_month[m],col) if m in by_month else 0
                if sum(cells[m,d,p][col] for d in DAYS for p in PERIODS)!=n:
                    raise ValueError("Monthly grid disagrees with audit totals")
        lookups[name]=cells
    return months,lookups


def pct(n):
    return "—" if n is None else f"{n:.2f}%"


def status(row):
    return {"supported":"Supported","insufficient_support":"Insufficient sample",
            "no_observations":"No observations"}[row["status"]]


def bounds_text(row):
    b=row["missing_outcome_bounds_pct"]
    return "—" if b is None else pct(b[0])+"–"+pct(b[1])


def cell_rate(row):
    return pct(row["known_disruption_pct"]) if row["status"]=="supported" else "—"


def render(report):
    months,lookups=verify(report)
    parts=['<!doctype html><html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<title>RailNet | Historical reliability</title>',
           '''<style>
:root{color-scheme:light dark;--line:#8795a4;--accent:#1767a6}
body{font-family:system-ui,sans-serif;max-width:1180px;margin:0 auto;padding:24px;line-height:1.55}
h1,h2,h3{line-height:1.2} h1{font-size:clamp(1.7rem,4vw,2.4rem)}
nav{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}
a{color:inherit;text-underline-offset:3px}
section{margin:36px 0} details{border:1px solid var(--line);border-radius:8px;margin:12px 0;padding:12px}
summary{font-weight:600;cursor:pointer} .table-wrap{overflow-x:auto;margin:12px 0}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:.9rem;white-space:nowrap}
caption{text-align:left;font-weight:600;padding:8px 0} th,td{border-bottom:1px solid var(--line);padding:8px;text-align:right}
th:first-child,td:first-child{text-align:left} thead th{vertical-align:bottom}
.note{max-width:88ch} .muted{opacity:.85} .supported{font-weight:650}
code{overflow-wrap:anywhere;white-space:normal} footer{border-top:1px solid var(--line);margin-top:32px;padding-top:16px}
</style></head><body>''',
           '<header><p>RAILNET / RESEARCH</p><h1>Historical reliability</h1>',
           '<p>Complete archive months: '+escape(", ".join(months))+'</p>',
           '<p class="note">'+escape(LIMITATIONS)+'</p>',
           '<p class="note">Select a direction and expand a weekday. Pooled rates appear only when '
           'at least 20 known outcomes, three distinct local dates and 90% completeness are available. '
           'Monthly cells follow the same support rule. No ranking or recommendation is made.</p></header>',
           '<nav aria-label="Report sections">']
    for i,name in enumerate(SCOPES):
        parts.append(f'<a href="#scope-{i}">{escape(name)}</a>')
    parts.append('</nav>')
    for i,name in enumerate(SCOPES):
        r=report["results"][name]
        cells=lookups[name]
        t=r["total"]
        n,k,c,l=(count(t,col) for col in ("scheduled","known","cancelled","delay5"))
        parts.append(f'<section id="scope-{i}"><h2>{escape(name)}</h2>')
        parts.append(f'<p>{n:,} planned events; {k:,} known; {c:,} cancelled; {l:,} completed 5+ min late. '
                     f'Historical known-outcome disruption: <strong>{pct(percentage(c+l,k))}</strong>.</p>')
        for day in DAYS:
            parts.append(f'<details><summary>{escape(day)}</summary><div class="table-wrap"><table>')
            parts.append('<caption>Local scheduled time · Europe/Amsterdam</caption><thead><tr>'
                         '<th scope="col">Window</th><th scope="col">Pooled support</th>'
                         '<th scope="col">Known / planned</th><th scope="col">Cancelled</th>'
                         '<th scope="col">5+ min late</th><th scope="col">Disrupted</th>'
                         '<th scope="col">Missing-outcome bounds</th>')
            for month in months:
                parts.append(f'<th scope="col">{escape(month)}<br>rate (known)</th>')
            parts.append('</tr></thead><tbody>')
            for period in PERIODS:
                row=cells[None,day,period]
                s=status(row)
                parts.append(f'<tr><th scope="row">{escape(period)}</th><td>{s}</td>'
                             f'<td>{row["known"]:,} / {row["scheduled"]:,}</td>'
                             f'<td>{row["cancelled"]:,}</td><td>{row["delay5"]:,}</td>'
                             f'<td class="supported">{cell_rate(row)}</td>'
                             f'<td>{bounds_text(row)}</td>')
                for month in months:
                    m=cells[month,day,period]
                    parts.append(f'<td>{cell_rate(m)} ({m["known"]:,})<br>'
                                 f'<small>{status(m)}</small></td>')
                parts.append('</tr>')
            parts.append('</tbody></table></div></details>')
        parts.append('</section>')
    parts.append('<footer><h2>Source and scope</h2><p>Rijden de Treinen, CC BY 4.0. '
                 '<a href="https://www.rijdendetreinen.nl/en/open-data/train-archive">Train archive</a>. '
                 'Complete calendar checks and archive SHA-256 values:</p><ul>')
    for a in sorted(report["archives"],key=lambda a:a["file"]):
        parts.append(f'<li>{escape(a["file"])}: <code>{escape(a["sha256"])}</code></li>')
    parts.append('</ul><p>Open this fixed local HTML snapshot. It makes no automatic network requests.</p></footer></body></html>')
    return "\n".join(parts)+"\n"


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("audit",type=Path)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args(argv)
    html=render(json.loads(a.audit.read_text(encoding="utf-8")))
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open("x",encoding="utf-8") as f:
        f.write(html)


if __name__=="__main__":
    main()
