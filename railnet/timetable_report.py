"""Render a fixed timetable search as an offline, historical journey comparison."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from .ns_snapshots import station_code
from .timetable_journeys import SCHEMA, LIMITATIONS, MAX_CANDIDATES

LOCAL = ZoneInfo("Europe/Amsterdam")
ARCHIVE = re.compile(r"services-\d{4}-(?:0[1-9]|1[0-2])\.csv\.gz")


def instant(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("Expected an offset-aware scheduled time")
    return dt.astimezone(timezone.utc)


def mins(a, b):
    return round((a - b).total_seconds() / 60, 6)


def count(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("Invalid report count")
    return value


def verify(report):
    """Check the displayed schedule relationships; not archive authentication."""
    if report["schema"] != SCHEMA or report["source_kind"] not in ("historical_archive", "synthetic"):
        raise ValueError("Unsupported timetable report or source")
    origin, destination = (report[k] for k in ("origin", "destination"))
    if any(station_code(s) != s for s in (origin, destination)) or origin == destination:
        raise ValueError("Invalid journey endpoints")
    start, deadline, latest = (instant(report[k]) for k in
        ("query_start_utc", "arrival_deadline_utc", "latest_departure_utc"))
    if not start < latest <= deadline or mins(deadline, start) > 360 or mins(latest, start) > 180:
        raise ValueError("Invalid query window")
    returned = count(report["returned_count"], 50)
    candidates = count(report["candidate_count"], MAX_CANDIDATES)
    if returned != len(report["journeys"]) or returned > candidates or bool(returned) != bool(candidates):
        raise ValueError("Candidate counts disagree")
    max_transfers = count(report["max_transfers"], 1)
    low = count(report["min_transfer_minutes"], 120)
    high = count(report["max_transfer_minutes"], 120)
    if not 1 <= low <= high:
        raise ValueError("Invalid transfer time bounds")
    inputs = report["inputs"]
    if report["source_kind"] == "historical_archive":
        names = [a["file"] for a in inputs]
        if not names or len(set(names)) != len(names) or any(
            not ARCHIVE.fullmatch(a["file"]) or not re.fullmatch(r"[a-f0-9]{64}", a["sha256"])
            for a in inputs
        ):
            raise ValueError("Invalid archive provenance")
        if set(names) != {f"services-{d[:7]}.csv.gz" for d in report["service_dates"]}:
            raise ValueError("Archive months disagree with service dates")
    elif inputs:
        raise ValueError("Synthetic data must not claim archive provenance")

    keys = []
    for j in report["journeys"]:
        legs = j["legs"]
        transfers = count(j["transfers"], max_transfers)
        if transfers + 1 != len(legs) or legs[0]["from"] != origin or legs[-1]["to"] != destination:
            raise ValueError("Itinerary endpoints or transfer count disagree")
        events = []
        for leg in legs:
            if any(station_code(leg[k]) != leg[k] for k in ("from", "to")):
                raise ValueError("Invalid leg station")
            if leg["from"] == leg["to"] or leg["operator"] != "NS" or leg["service_type"] not in ("Intercity", "Sprinter"):
                raise ValueError("Leg outside supported service scope")
            if (not re.fullmatch(r"[0-9]{1,10}", leg["train_number"]) or not leg["service_id"]
                or leg["service_date"] not in report["service_dates"]
                or not 1 <= count(leg["scheduled_stops"], 99)):
                raise ValueError("Invalid train identity or scheduled stop count")
            dep, arr = (instant(leg[k]) for k in ("scheduled_departure_utc", "scheduled_arrival_utc"))
            if not dep < arr or leg["scheduled_minutes"] != mins(arr, dep):
                raise ValueError("Leg time or duration disagrees")
            events.append((dep, arr))
        first, last = events[0][0], events[-1][1]
        if (not start <= first <= latest or not first < last <= deadline
            or instant(j["scheduled_departure_utc"]) != first or instant(j["scheduled_arrival_utc"]) != last
            or j["scheduled_travel_minutes"] != mins(last, first)
            or j["scheduled_wait_from_query_minutes"] != mins(first, start)):
            raise ValueError("Journey timing disagrees with legs or query")
        gap = None
        if transfers:
            gap = mins(events[1][0], events[0][1])
            if legs[0]["to"] != legs[1]["from"] or not low <= gap <= high:
                raise ValueError("Disconnected or out-of-bounds transfer")
        if j["scheduled_transfer_minutes"] != gap:
            raise ValueError("Transfer duration disagrees")
        keys.append((last, len(legs), -first.timestamp(), tuple(
            (l["service_date"], l["service_id"], l["from"], l["to"]) for l in legs)))
    if keys != sorted(keys) or len(set(keys)) != len(keys):
        raise ValueError("Candidate ordering or identity disagrees")


def clock(value):
    return instant(value).astimezone(LOCAL).strftime("%d %b %Y · %H:%M:%S %Z")


def duration(value):
    return f"{value:g} min"


def render(report):
    verify(report)
    synthetic = report["source_kind"] == "synthetic"
    title = f'{report["origin"]} → {report["destination"]}'
    e = escape
    parts = ['''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>RailNet | Historical timetable</title>
<style>
:root{color-scheme:light;--ink:#152b3b;--muted:#536b7a;--line:#c9d8df;--accent:#087c89;--paper:#fff;--bg:#f2f7f8}
*{box-sizing:border-box}body{font-family:system-ui,sans-serif;background:var(--bg);color:var(--ink);margin:0;line-height:1.5}
main{max-width:970px;margin:auto;padding:28px 20px 48px}h1,h2,h3,p{margin:0}h1{font-size:clamp(2rem,6vw,3rem);letter-spacing:-.04em;line-height:1.12;margin:10px 0}
h2{font-size:1.35rem;margin:26px 0 12px}h3{font-size:1.04rem}a{color:var(--accent)}
.eyebrow{font-size:.85rem;font-weight:750;letter-spacing:.04em;color:var(--accent)}
.notice{border:1px solid #bf8b29;background:#fff9e9;padding:12px 14px;border-radius:10px;margin:20px 0;color:#654500}
.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(205px,1fr));gap:10px;margin:20px 0}
.meta div{background:var(--paper);border:1px solid var(--line);border-radius:10px;padding:14px}
.meta strong{display:block;font-variant-numeric:tabular-nums}.small{font-size:.87rem;color:var(--muted)}
article{background:var(--paper);border:1px solid var(--line);border-radius:12px;margin:12px 0;padding:16px}
article:first-of-type{border-color:var(--accent);border-width:2px}
.heading,.timing,.leg{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.pill{padding:3px 9px;background:#e3f1f2;border-radius:20px;font-size:.84rem;font-weight:650;color:#075662}
.timing{margin:14px 0 8px;font-variant-numeric:tabular-nums}.timing strong{display:block;font-size:1.07rem}.arrow{color:var(--muted)}
details{margin-top:14px;border-top:1px solid var(--line);padding-top:10px}summary{font-weight:650;cursor:pointer}
.leg{margin:10px 0;padding:10px 0;border-bottom:1px dashed var(--line)}.connection{color:var(--muted);font-size:.91rem}
footer{margin-top:30px;border-top:1px solid var(--line);padding-top:12px}code{overflow-wrap:anywhere}
@media(max-width:520px){
main{padding:20px 13px 35px}article{padding:13px}
.meta{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.meta div{padding:10px}.meta strong{font-size:.92rem}
.timing{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:start;gap:10px}
.timing strong{font-size:.99rem}.timing>div:last-child{grid-column:1/-1;display:flex;align-items:baseline;gap:8px}.arrow{display:none}
}
</style></head><body><main>''',
        '<header><p class="eyebrow">RAILNET / TIMETABLE RESEARCH</p>',
        f'<h1>{e(title)}</h1><p class="small">Scheduled alternatives · Europe/Amsterdam local time</p></header>',
        '<p class="notice"><strong>' +
        ("Synthetic demonstration — invented trains and times." if synthetic else "Historical scheduled archive — not a current timetable.") +
        '</strong> No actual running status, delay predictions, or reliability estimates.</p>',
        '<div class="meta">']
    for name, val in (
        ("Query start", clock(report["query_start_utc"])),
        ("Arrival deadline", clock(report["arrival_deadline_utc"])),
        ("Alternatives returned", f'{report["returned_count"]:,} of {report["candidate_count"]:,}'),
        ("Scheduled transfer window", f'{report["min_transfer_minutes"]}–{report["max_transfer_minutes"]} min'),
    ):
        parts.append(f'<div><span class="small">{name}</span><strong>{e(val)}</strong></div>')
    parts.append('</div><section aria-labelledby="alternatives"><h2 id="alternatives">Journey alternatives</h2>'
        '<p class="small">Earliest scheduled arrival first, then fewer transfers, then later departure.</p>')
    if not report["journeys"]:
        parts.append('<article><h3>No matching scheduled journeys</h3><p class="small">This bounded historical search found no alternatives; other routes or times may exist.</p></article>')
    for i, j in enumerate(report["journeys"]):
        connection = "Direct" if not j["transfers"] else f'1 transfer · {j["scheduled_transfer_minutes"]:g} min'
        parts.append(
            f'<article><div class="heading"><h3>{"Earliest scheduled arrival" if i == 0 else "Alternative " + str(i + 1)}</h3>'
            f'<span class="pill">{connection}</span></div><div class="timing">'
            f'<div><span class="small">Depart {e(report["origin"])}</span><strong>{e(clock(j["scheduled_departure_utc"]))}</strong></div>'
            '<span class="arrow" aria-hidden="true">→</span>'
            f'<div><span class="small">Arrive {e(report["destination"])}</span><strong>{e(clock(j["scheduled_arrival_utc"]))}</strong></div>'
            f'<div><span class="small">Journey</span><strong>{duration(j["scheduled_travel_minutes"])}</strong></div></div>'
            f'<p class="small">Wait from query: {duration(j["scheduled_wait_from_query_minutes"])}.</p>'
            f'<details{" open" if i == 0 else ""}><summary>Train details</summary>')
        for k, leg in enumerate(j["legs"]):
            if k:
                parts.append(f'<p class="connection">Scheduled transfer at {e(leg["from"])} · {duration(j["scheduled_transfer_minutes"])}</p>')
            parts.append(
                f'<div class="leg"><div><strong>{e(leg["service_type"])} {e(leg["train_number"])}</strong>'
                f'<p class="small">{e(leg["from"])} → {e(leg["to"])} · {leg["scheduled_stops"]} stop(s)</p></div>'
                f'<div>{e(clock(leg["scheduled_departure_utc"]))} → {e(clock(leg["scheduled_arrival_utc"]))}</div></div>')
        parts.append('</details></article>')
    parts.append('</section><footer><h2>Source and scope</h2>')
    if synthetic:
        parts.append('<p>Generated fixture. No real train schedules or archive evidence.</p>')
    else:
        parts.append('<p>Rijden de Treinen, CC BY 4.0. <a href="https://www.rijdendetreinen.nl/en/open-data/train-archive">Train archive</a>.</p><ul>')
        for a in report["inputs"]:
            parts.append(f'<li>{e(a["file"])}: <code>{e(a["sha256"])}</code></li>')
        parts.append('</ul>')
    parts.append(f'<p class="small">{e(LIMITATIONS)} This fixed snapshot makes no automatic network requests.</p></footer></main></body></html>')
    return "\n".join(parts) + "\n"


def demo():
    import pandas as pd
    from .timetable_journeys import query, search
    rows = []
    for sid, number, origin, dest, departure, arrival, kind in (
        ("direct", "100", "LEDN", "HFD", "08:05", "08:29", "Sprinter"),
        ("first", "101", "LEDN", "SHL", "08:00", "08:12", "Intercity"),
        ("second", "102", "SHL", "HFD", "08:18", "08:24", "Sprinter"),
    ):
        row = dict(service_date="2026-03-02", service_id=sid, train_number=number,
                   operator="NS", service_type=kind)
        stamp = lambda t: f"2026-03-02T{t}:00+01:00"
        rows.extend([dict(row, station=origin, stop_id=sid+"-0", arrival="", departure=stamp(departure)),
                     dict(row, station=dest, stop_id=sid+"-1", arrival=stamp(arrival), departure="")])
    result = search(pd.DataFrame(rows), query("LEDN", "HFD", "2026-03-02T08:00:00+01:00"))
    result.update(source_kind="synthetic", inputs=[])
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path, nargs="?")
    p.add_argument("--demo", action="store_true")
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args(argv)
    if a.demo == (a.report is not None):
        p.error("Provide a timetable JSON report OR --demo")
    result = demo() if a.demo else json.loads(a.report.read_text(encoding="utf-8"))
    html = render(result)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with a.output.open("x", encoding="utf-8") as stream:
        stream.write(html)
    print(a.output)


if __name__ == "__main__":
    main()
