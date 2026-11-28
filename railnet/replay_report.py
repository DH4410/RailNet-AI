"""Render a self-contained, accessible HTML view of a RailNet replay JSON."""
from __future__ import annotations

import argparse
from datetime import datetime
import html
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from .horizons import HORIZONS

LOCAL=ZoneInfo("Europe/Amsterdam")


def esc(value):
    return html.escape(str(value),quote=True)


def finite(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError("Nonfinite or invalid forecast metric")
    return float(value)


def clock(value):
    stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Timestamp must be timezone aware")
    return stamp.astimezone(LOCAL).strftime("%d %b %Y · %H:%M:%S %Z")


def delay(value):
    return f"{finite(value):+.1f} min"


def render(report):
    kind=report.get("source_kind")
    if kind not in {"historical","synthetic"}:
        raise ValueError("Expected historical or synthetic replay")
    if report.get("mode")!=("historical_archive_replay" if kind=="historical" else "synthetic_replay"):
        raise ValueError("Wrong replay mode")
    items=report["forecasts"]
    if not items:
        raise ValueError("No forecasts")
    horizons=[r["stations_ahead"] for r in items]
    if horizons!=sorted(set(horizons)) or not set(horizons)<=set(HORIZONS):
        raise ValueError("Invalid forecast horizons")
    rows=[]
    for r in items:
        status=r["status"]
        if status not in {"estimated","abstained_noncausal_point"}:
            raise ValueError("Unexpected status")
        lower,upper=map(finite,r["raw_interval_delay_minutes"])
        center=finite(r["predicted_delay_minutes"])
        if not lower<=center<=upper:
            raise ValueError("Inconsistent delay interval")
        if status=="estimated":
            first,last=r["arrival_interval"]
            prediction=esc(clock(r["predicted_arrival"]))
            interval=f"{esc(clock(first))} – {esc(clock(last))}"
            badge="Estimated"
        else:
            prediction="Not available"
            interval="Not available"
            badge="Abstained: noncausal estimate"
        support=[]
        for key,label in (("prior_departure_count","prior stops"),
                          ("origin_context_departures_60m","local departures"),
                          ("origin_neighbor_departures_60m","neighbor departures")):
            n=r[key]
            if isinstance(n,bool) or not isinstance(n,int) or n<0:
                raise ValueError("Invalid context support count")
            support.append(f"{n} {label}")
        coverage=finite(r["nominal_coverage"])
        if not 0<coverage<1:
            raise ValueError("Invalid nominal interval coverage")
        floor=" Lower arrival bound floored at issue time." if r["lower_arrival_bound_floored_at_issue"] else ""
        rows.append(f"""<tr><th scope="row"><strong>{esc(r['station'])}</strong><span>{r['stations_ahead']} stop(s) ahead</span></th>
<td>{esc(clock(r['scheduled_arrival']))}</td>
<td><strong>{prediction}</strong><span>{esc(badge)}</span></td>
<td><strong>{esc(delay(center))}</strong><span>{esc(delay(lower))} to {esc(delay(upper))}</span></td>
<td>{interval}<span>{coverage:.0%} nominal coverage.{esc(floor)}</span></td>
<td>{esc(r['selected_model'].replace('_',' '))}<span>{esc(' · '.join(support))}</span></td></tr>""")
    label="Historical archive replay" if kind=="historical" else "Synthetic demonstration"
    disclaimer=("Retrospective estimate from archived observations, not live railway information."
                if kind=="historical" else
                "Generated test fixture only. No actual Dutch train movements are shown.")
    issue=clock(report["issue_time"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>RailNet | Arrival forecast replay</title>
<style>
:root {{color-scheme:light;--ink:#172538;--muted:#576574;--line:#dce3e9;--paper:#f4f6f8;--blue:#184d79}}
* {{box-sizing:border-box}} body {{font:15px/1.55 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink);background:var(--paper);margin:0}}
main {{max-width:1320px;margin:0 auto;padding:40px 24px 64px}}
header {{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--line);padding-bottom:18px}}
.wordmark {{font-size:20px;letter-spacing:-.04em;font-weight:800}} .version {{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.08em}}
h1 {{font-size:clamp(28px,4vw,46px);line-height:1.13;margin:30px 0 8px;letter-spacing:-.04em}}
p {{margin:0 0 18px}} .secondary {{color:var(--muted)}} .eyebrow {{font-size:12px;color:var(--blue);text-transform:uppercase;letter-spacing:.09em;font-weight:700;margin:26px 0 0}}
.summary {{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin:26px 0}}
.summary div {{padding:16px;background:white}} .summary span,td span,th span {{display:block;color:var(--muted);font-size:12px;margin-top:3px}}
.summary strong {{font-size:17px;font-variant-numeric:tabular-nums}}
h2 {{font-size:20px;letter-spacing:-.02em;margin-top:30px}}
.table-wrap {{overflow-x:auto;border:1px solid var(--line);background:white;border-radius:8px}}
table {{border-collapse:collapse;width:100%;min-width:950px;text-align:left}}
thead {{background:#e8eef3}} thead th {{font-size:12px;color:#405263;font-weight:650}}
td,th {{padding:14px 15px;vertical-align:top;border-bottom:1px solid var(--line);font-size:13px;font-variant-numeric:tabular-nums}}
tbody tr:last-child>* {{border-bottom:0}} tbody th {{font-weight:500;min-width:108px}}
footer {{border-top:1px solid var(--line);margin-top:30px;padding-top:16px;color:var(--muted);font-size:13px}}
@media(max-width:600px){{main{{padding:20px 14px 40px}} header{{align-items:flex-start}}}}
</style></head>
<body><main><header><span class="wordmark">RailNet AI</span><span class="version">Research replay / v0.8</span></header>
<p class="eyebrow">{esc(label)}</p><h1>Arrival forecast from {esc(report['origin'])}</h1>
<p class="secondary">{esc(disclaimer)}</p>
<section class="summary" aria-label="Observed origin"><div><span>Service</span><strong>{esc(report['service_id'])}</strong></div>
<div><span>Observed departure (local)</span><strong>{esc(issue)}</strong></div>
<div><span>Origin delay</span><strong>{esc(delay(report['observed_origin_delay_minutes']))}</strong></div></section>
<h2>Forecasts by scheduled horizon</h2><p class="secondary">Arrival times in Europe/Amsterdam. Interval coverage is an empirical research estimate.</p>
<div class="table-wrap" role="region" aria-label="Arrival forecasts" tabindex="0"><table><thead><tr>
<th scope="col">Destination</th><th scope="col">Scheduled</th><th scope="col">Predicted arrival</th>
<th scope="col">Delay / raw interval</th><th scope="col">Arrival interval</th><th scope="col">Model / support</th>
</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<footer>{esc(report['limitations'])} No target outcomes are displayed. Not live travel advice.</footer>
</main></body></html>"""


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("input",type=Path)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    document=render(json.loads(args.input.read_text(encoding="utf-8")))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(document,encoding="utf-8")
    print(args.output)


if __name__=="__main__":
    main()
