"""Generate a self-contained, private, as-of station arrival board.

The HTML is a fixed snapshot, not a live feed. Only as-of station-query
results are embedded; no raw request, outcome, database or credentials.
Open locally, and keep real captured snapshots private.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import sqlite3

from .generalization import COVERAGES,HORIZONS
from .ns_snapshots import station_code,utc_now
from .prediction_ledger import get_cohort,records
from .prospective import stamp
from .station_arrivals import station_arrivals,arrival_stamp

SCHEMA="railnet-station-board-1"
MAX_RECORDS=50000
MAX_STATIONS=500


def snapshot(cohort,items,as_of,*,coverage=.9,max_age_seconds=300,limit=30):
    cutoff=stamp(as_of)
    # Validate bounds even if there are no captured stations.
    empty=station_arrivals(cohort,[],"UT",cutoff,coverage=coverage,
                          max_age_seconds=max_age_seconds,limit=limit)
    groups=defaultdict(list)
    known=0
    for i,item in enumerate(items):
        if i>=MAX_RECORDS:
            raise ValueError("Board snapshot exceeds the bounded record limit")
        if stamp(item["recorded_at"])>cutoff:
            continue
        p=item["prediction"]
        if (item["cohort_id"]!=cohort["cohort_id"] or
            p["bundle_sha256"]!=cohort["bundle_sha256"] or
            not cohort["start"]<=p["decision_time"]<=stamp(item["recorded_at"])<cohort["end"]):
            raise ValueError("Prediction does not belong to registered cohort")
        if [f["horizon"] for f in p["forecasts"]]!=list(HORIZONS):
            raise ValueError("Invalid forecast horizon contract")
        known+=1
        stations={station_code(f["station"]) for f in p["forecasts"] if "station" in f}
        for st in stations:
            groups[st].append(item)
        if len(groups)>MAX_STATIONS:
            raise ValueError("Board snapshot exceeds the bounded station limit")
    boards=[]
    for st,rows in sorted(groups.items()):
        r=station_arrivals(cohort,rows,st,cutoff,coverage=coverage,
                           max_age_seconds=max_age_seconds,limit=limit)
        boards.append({"station":st,"results":r["results"],"audit":r["audit"]})
    return {"schema":SCHEMA,"source_kind":cohort["source_kind"],
            "as_of":cutoff,"cohort_start":cohort["start"],"cohort_end":cohort["end"],
            "cohort_capture_status":empty["cohort_capture_status"],
            "bundle_sha256":cohort["bundle_sha256"],"coverage":coverage,
            "max_age_seconds":max_age_seconds,"known_origin_records":known,
            "visible_estimates":sum(len(b["results"]) for b in boards),
            "eligible_estimates_before_limit":sum(b["audit"].get("eligible_estimates_before_limit",0) for b in boards),
            "stations":boards,"limitations":empty["limitations"]}


def demo_snapshot(*,coverage=.9,max_age_seconds=300,limit=30):
    """Illustrative fabricated requests and predictions; never real train data."""
    start=datetime(2026,1,15,12,tzinfo=timezone.utc)
    def ts(minutes,seconds=0):
        return stamp((start+timedelta(minutes=minutes,seconds=seconds)).isoformat())
    cohort={"cohort_id":"illustrative","source_kind":"synthetic","bundle_sha256":"illustrative-not-trained",
            "start":ts(0),"end":ts(20)}
    def record(number,origin,record_min,rows):
        forecasts=[{"horizon":h,"status":"unavailable_horizon","model":"illustrative"} for h in HORIZONS]
        for h,station,scheduled,delay,status in rows:
            f=next(v for v in forecasts if v["horizon"]==h)
            f.update(station=station,scheduled_arrival=ts(scheduled),status=status)
            if status=="estimated":
                f.update(predicted_delay_minutes=delay,predicted_arrival=arrival_stamp(ts(scheduled),delay),
                         intervals_delay_minutes={"0.9":[delay-1.5,delay+2.5],"0.95":[delay-3.,delay+4.]})
        return {"cohort_id":"illustrative","recorded_at":ts(record_min),
                "request":{"service_date":"2026-01-15","train_number":str(number),
                           "operator":"NS","service_type":"Intercity" if number%2 else "Sprinter",
                           "origin_index":0,"stops":[{"station":origin}]},
                "prediction":{"bundle_sha256":cohort["bundle_sha256"],"decision_time":ts(record_min),
                              "forecasts":forecasts}}
    estimated="estimated"
    items=[
        record(99001,"LEDN",6,[(1,"HFD",12,2.4,estimated),(2,"SHL",17,1.8,estimated),(3,"ASD",28,2.1,estimated)]),
        record(99002,"SHL",7,[(1,"HFD",10,0.2,estimated),(2,"LEDN",29,-.5,estimated)]),
        record(99003,"ASS",8,[(1,"ASD",14,5.1,estimated),(3,"HFD",30,3.8,estimated)]),
        record(99004,"HLM",8,[(1,"ASD",18,0.,estimated)]),
        record(99005,"UT",9,[(2,"ASD",25,1.2,estimated),(5,"HFD",43,1.7,estimated)]),
        record(99006,"LEDN",9,[(1,"HFD",15,0.7,estimated),(2,"SHL",20,.4,estimated)]),
        record(99007,"UT",2,[(1,"ASD",33,2.,estimated)]),
        record(99008,"SHL",9,[(1,"ASD",16,0.,"stale_input")]),
        record(99009,"RTD",11,[(1,"GVC",24,0.,estimated)]),
    ]
    return snapshot(cohort,items,ts(10),coverage=coverage,max_age_seconds=max_age_seconds,limit=limit)


def render(data):
    if data.get("schema")!=SCHEMA or data.get("source_kind") not in {"synthetic","external_adapter"}:
        raise ValueError("Invalid station-board snapshot")
    # JSON inside a non-executable script element. Escape HTML delimiters,
    # including a hostile closing script tag, and JS line separators.
    payload=json.dumps(data,ensure_ascii=True,allow_nan=False,separators=(",",":"))
    payload=payload.replace("&",r"\u0026").replace("<",r"\u003c").replace(">",r"\u003e")
    return TEMPLATE.replace("<!--SNAPSHOT-->",payload,1)


TEMPLATE=r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; connect-src 'none'">
<title>RailNet | Arrival monitor</title>
<style>
:root{color-scheme:light;--ink:#172a38;--muted:#60717d;--line:#dce4e8;--nav:#122d3d;--accent:#007d84;--paper:#f0f4f6;--white:#fff}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;font-variant-numeric:tabular-nums}
header{background:var(--nav);color:white;padding:19px max(24px,calc((100vw - 1200px)/2));display:flex;align-items:center;justify-content:space-between;gap:16px}
.brand{font-size:22px;font-weight:750;letter-spacing:-.7px}.brand span{color:#7ed7d8}.kicker{font-size:11px;letter-spacing:1.6px;text-transform:uppercase;font-weight:700;color:var(--muted)}
header .kicker{color:#b8d5db}.header-right{text-align:right;font-size:12px;color:#c5dbe2}
main{max-width:1248px;margin:auto;padding:28px 24px 40px}h1{font-size:clamp(24px,3vw,34px);line-height:1.2;letter-spacing:-.8px;margin:6px 0 8px}p{margin:0}
.lede{color:var(--muted);max-width:840px}.notice{margin:22px 0;background:#fff9e9;border:1px solid #e5d7ac;border-left:4px solid #b78a28;padding:13px 15px;color:#5e4d24;font-size:13px;border-radius:4px}
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin-bottom:24px}
.metric{background:var(--white);padding:16px 18px;min-width:0}.metric .label{font-size:12px;color:var(--muted)}.metric .value{font-size:28px;font-weight:700;letter-spacing:-.8px;line-height:1.35}.metric .detail{font-size:12px;color:var(--muted)}
.board{background:white;border:1px solid var(--line);border-radius:8px;overflow:hidden}.board-head{padding:18px 20px;display:flex;flex-wrap:wrap;justify-content:space-between;gap:18px;align-items:end;border-bottom:1px solid var(--line)}.board-head h2{font-size:20px;margin:0 0 3px}.controls{display:flex;gap:12px;flex-wrap:wrap;align-items:end}
label{display:block;color:var(--muted);font-size:12px;font-weight:600;margin-bottom:5px}select,input{font:inherit;border:1px solid #bdcbd3;border-radius:4px;background:white;color:var(--ink);padding:8px 10px;max-width:100%;min-height:40px}select{min-width:122px}input{width:190px}select:focus,input:focus{outline:2px solid #007d84;outline-offset:2px}
.table-scroll{overflow:auto;max-width:100%}table{width:100%;border-collapse:collapse;min-width:790px;text-align:left}th{background:#f8fafb;color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.5px;font-weight:700;padding:12px 16px;white-space:nowrap}td{padding:14px 16px;border-top:1px solid var(--line);vertical-align:middle}tbody tr:hover{background:#f6fafb}td strong{display:block;font-weight:700}small{display:block;color:var(--muted);font-size:11px;white-space:nowrap}.arrival{font-weight:750;color:#006e75;font-size:16px}.delay-late{color:#9e4b10;font-weight:650}.delay-other{color:#415864}.interval{white-space:nowrap}.interval-line{display:flex;align-items:center;gap:0;position:relative;height:9px;width:110px;margin-top:5px}.interval-line::before{content:"";position:absolute;left:0;right:0;height:3px;border-radius:2px;background:#a5c9cc}.interval-dot{position:absolute;background:var(--accent);height:9px;width:9px;border-radius:50%;transform:translateX(-50%)}.empty{text-align:center;padding:35px 20px;color:var(--muted)}
.audit{display:flex;gap:12px;flex-wrap:wrap;padding:13px 20px;border-top:1px solid var(--line);font-size:12px;color:var(--muted)}.audit strong{color:var(--ink)}.legend{font-size:12px;color:var(--muted);margin:12px 0 22px}.footer{border-top:1px solid var(--line);padding-top:15px;color:var(--muted);font-size:12px;overflow-wrap:anywhere}.footer p+p{margin-top:7px}.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11px}
@media(max-width:750px){main{padding:22px 14px 32px}header{padding:15px 16px}.header-right{max-width:50%}.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.metric{padding:12px}.metric .value{font-size:24px}.board-head{padding:14px}.controls{width:100%}.controls>div{flex:1;min-width:120px}.controls input,.controls select{width:100%;min-width:0}.audit{padding:12px 14px}}
</style></head>
<body><header><div><div class="brand">RailNet<span> AI</span></div><div class="kicker">Arrival monitor</div></div><div class="header-right" id="source-header"></div></header>
<main><div class="kicker" id="eyebrow"></div><h1>Station arrival estimates</h1>
<p class="lede">A point-in-time view of recorded model forecasts, with scheduled arrival, predicted arrival and calibrated nominal intervals.</p>
<div class="notice" id="notice"></div>
<div class="metrics" aria-label="Snapshot summary">
<div class="metric"><div class="label">As-of time · Netherlands</div><div class="value" id="asof-time"></div><div class="detail" id="asof-date"></div></div>
<div class="metric"><div class="label">Recorded origins known</div><div class="value" id="origins"></div><div class="detail">Only records available by cutoff</div></div>
<div class="metric"><div class="label">Eligible arrival estimates</div><div class="value" id="total"></div><div class="detail" id="station-count"></div></div>
<div class="metric"><div class="label">Nominal interval</div><div class="value" id="coverage"></div><div class="detail" id="freshness"></div></div>
</div>
<section class="board"><div class="board-head"><div><h2 id="board-title">Arrivals</h2><p class="lede" id="board-description" aria-live="polite"></p></div>
<div class="controls"><div><label for="station">Station code</label><select id="station"></select></div><div><label for="search">Train / origin filter</label><input id="search" type="search" placeholder="Train number or origin" autocomplete="off"></div></div></div>
<div class="table-scroll"><table><thead><tr><th>Service</th><th>Scheduled</th><th>Estimated</th><th>Delay</th><th>Arrival interval</th><th>Last observation</th></tr></thead><tbody id="rows"></tbody></table></div>
<div class="audit" id="audit"></div></section>
<p class="legend">Times use Europe/Amsterdam. Interval marker shows the point estimate relative to its nominal lower and upper bounds. The table is sorted by estimated arrival.</p>
<footer class="footer"><p id="limitations"></p><p id="capture"></p><p class="mono" id="fingerprint"></p><p>Local, fixed snapshot. No network requests, no automatic refresh, no raw ledger embedded. Keep real captured forecasts private.</p></footer>
</main><script id="snapshot" type="application/json"><!--SNAPSHOT--></script>
<script>
"use strict";
const d=JSON.parse(document.getElementById("snapshot").textContent);
const $=id=>document.getElementById(id);
const set=(id,v)=>{$(id).textContent=String(v)};
const fmt=new Intl.DateTimeFormat("en-GB",{timeZone:"Europe/Amsterdam",hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
const dayfmt=new Intl.DateTimeFormat("en-GB",{timeZone:"Europe/Amsterdam",day:"2-digit",month:"short",year:"numeric"});
const date=s=>new Date(s), time=s=>fmt.format(date(s)), day=s=>dayfmt.format(date(s));
const full=s=>day(s)+" "+time(s);
const rel=s=>time(s)+(day(s)!==day(d.as_of)?" · "+day(s):"");
const synthetic=d.source_kind==="synthetic";
set("source-header",synthetic?"SYNTHETIC DEMONSTRATION":"RECORDED MODEL ESTIMATES");
set("eyebrow",synthetic?"Illustrative data · not a real timetable":"Private as-of snapshot · not a live board");
set("notice",synthetic?"Fabricated example services and estimates. These numbers do not describe actual trains or measured model accuracy.":"Recorded forecasts only. This snapshot is fixed at "+full(d.as_of)+"; later events, cancellations and route changes are not tracked here. It is not a complete or current railway timetable.");
set("asof-time",time(d.as_of));set("asof-date",day(d.as_of));
set("origins",d.known_origin_records);set("total",d.eligible_estimates_before_limit);
set("station-count",d.stations.length+" captured target stations");
set("coverage",Math.round(d.coverage*100)+"%");
set("freshness","Maximum age "+Math.round(d.max_age_seconds)+" s");
set("limitations",d.limitations);
set("capture","Registered capture window: "+full(d.cohort_start)+" – "+full(d.cohort_end)+". "+(d.cohort_capture_status==="closed"?"Cohort closed.":"As-of time lies within the registered window."));
set("fingerprint","Model fingerprint: "+d.bundle_sha256);
const station=$("station"),search=$("search"),body=$("rows"),audit=$("audit");
for(const b of d.stations){const o=document.createElement("option");o.value=b.station;o.textContent=b.station;station.append(o)}
if(d.stations.length){station.value=[...d.stations].sort((a,b)=>b.results.length-a.results.length||a.station.localeCompare(b.station))[0].station}
else{const o=document.createElement("option");o.textContent="No stations";o.value="";station.append(o);station.disabled=true;search.disabled=true}
function td(tr,text,cls){const t=document.createElement("td");if(cls)t.className=cls;if(text!==null)t.textContent=text;tr.append(t);return t}
function detail(t,text,sub,cls){const a=document.createElement("strong");a.textContent=text;if(cls)a.className=cls;t.append(a);const b=document.createElement("small");b.textContent=sub;t.append(b)}
function empty(text){const tr=document.createElement("tr"),t=td(tr,text,"empty");t.colSpan=6;body.append(tr)}
function auditItem(label,n){const span=document.createElement("span"),strong=document.createElement("strong");strong.textContent=String(n);span.append(strong,document.createTextNode(" "+label));audit.append(span)}
function draw(){
  const b=d.stations.find(x=>x.station===station.value);
  body.replaceChildren();audit.replaceChildren();
  if(!b){set("board-title","Arrivals");set("board-description","No captured target stations at this cutoff.");empty("No estimates available. This does not imply no train services.");return}
  const q=search.value.trim().toLowerCase();
  const rows=b.results.filter(x=>[x.train_number,x.origin_station,x.operator,x.service_type].some(v=>String(v).toLowerCase().includes(q)));
  set("board-title",b.station+" arrivals");set("board-description",rows.length+" shown · "+b.results.length+" captured eligible estimates in this view");
  if(!rows.length)empty(q?"No captured estimates match your filter.":"No eligible estimates at this station and cutoff.");
  for(const x of rows){
    const tr=document.createElement("tr");body.append(tr);
    detail(td(tr,null),x.operator+" "+x.train_number,x.service_type+" · from "+x.origin_station);
    td(tr,rel(x.scheduled_arrival));
    td(tr,rel(x.estimated_arrival),"arrival");
    const rounded=Math.round(x.estimated_delay_minutes*10)/10;
    td(tr,(rounded>0?"+":"")+rounded.toFixed(1)+" min",rounded>=5?"delay-late":"delay-other");
    const interval=td(tr,null,"interval");interval.textContent=rel(x.arrival_interval[0])+" – "+rel(x.arrival_interval[1]);
    const line=document.createElement("div");line.className="interval-line";line.setAttribute("aria-hidden","true");
    const dot=document.createElement("span");dot.className="interval-dot";
    const low=+date(x.arrival_interval[0]),high=+date(x.arrival_interval[1]),point=+date(x.estimated_arrival);
    dot.style.left=(high>low?Math.max(0,Math.min(100,100*(point-low)/(high-low))):50)+"%";line.append(dot);interval.append(line);
    detail(td(tr,null),x.stops_ahead+" stop"+(x.stops_ahead===1?"":"s")+" ahead",Math.round(x.age_seconds)+" s old");
  }
  auditItem("latest targets",b.audit.latest_target_identities||0);
  auditItem("stale",b.audit.stale_latest_estimate||0);
  auditItem("abstained",b.audit.latest_abstained||0);
  auditItem("past estimate",b.audit.point_arrival_not_future||0);
  auditItem("ambiguous",b.audit.ambiguous_latest_record||0);
  auditItem("omitted by limit",b.audit.omitted_by_display_limit||0);
}
station.addEventListener("change",()=>{search.value="";draw()});search.addEventListener("input",draw);draw();
</script></body></html>"""


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--db",type=Path)
    a.add_argument("--cohort")
    a.add_argument("--as-of")
    a.add_argument("--demo",action="store_true")
    a.add_argument("--coverage",type=float,choices=COVERAGES,default=.9)
    a.add_argument("--max-age-seconds",type=float,default=300)
    a.add_argument("--limit",type=int,default=30)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    options={"coverage":args.coverage,"max_age_seconds":args.max_age_seconds,"limit":args.limit}
    if args.demo:
        if args.db or args.cohort or args.as_of:
            a.error("Do not mix illustrative fixtures with private ledger inputs")
        result=demo_snapshot(**options)
    else:
        if not args.db or not args.db.is_file() or not args.cohort:
            a.error("Provide a private ledger and registered cohort, or --demo")
        cutoff=args.as_of or utc_now().isoformat()
        with closing(sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
            cohort=get_cohort(conn,args.cohort)
            result=snapshot(cohort,records(conn,args.cohort),cutoff,**options)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as f:
        f.write(render(result))
    if args.demo:
        print("Created illustrative offline arrival board.")
    else:
        print("Created private fixed-as-of arrival board. Do not publish the file.")


if __name__=="__main__":
    main()
