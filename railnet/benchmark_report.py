"""Produce a transparent Markdown summary of a v0.7 network ablation JSON."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

HORIZONS=(1,2,3,5)
MODELS=("timetable_catboost","local_catboost","graph_catboost")
ALL_MODELS=("scheduled_zero","persistence","segment_adjusted")+MODELS
LABELS={"scheduled_zero":"Scheduled zero","persistence":"Delay persistence",
        "segment_adjusted":"Segment adjusted","timetable_catboost":"Timetable CatBoost",
        "local_catboost":"Local CatBoost","graph_catboost":"Graph CatBoost"}


def finite(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError("Expected finite numeric metric")
    return float(value)


def describe_interval(interval):
    if interval is None:
        return "Insufficient days"
    if len(interval)!=2:
        raise ValueError("Expected two bootstrap limits")
    a,b=map(finite,interval)
    if a>b:
        raise ValueError("Inverted bootstrap limits")
    if a>0:
        conclusion="favors candidate"
    elif b<0:
        conclusion="favors baseline"
    else:
        conclusion="inconclusive"
    return f"[{a:.5f}, {b:.5f}] ({conclusion})"


def validate(report):
    if report.get("version")!="0.7" or report.get("source_kind") not in {"synthetic","historical"}:
        raise ValueError("Expected a v0.7 network ablation report")
    if set(report["results"])!=set(map(str,HORIZONS)):
        raise ValueError("Unexpected horizons")
    expected=set(ALL_MODELS)
    total=0
    for h in HORIZONS:
        key=str(h)
        r=report["results"][key]
        val=report["validation_mae_minutes"][key]
        if set(r["test"])!=expected or set(val)!=expected:
            raise ValueError("Unexpected model candidates")
        selected=min(val,key=lambda k:(finite(val[k]),k))
        if selected!=r["selected"]:
            raise ValueError("Selection does not match validation-only rule")
        n=r["test_rows"]
        if isinstance(n,bool) or not isinstance(n,int) or n<=0:
            raise ValueError("Invalid test row count")
        total+=n
        for model in ALL_MODELS:
            for field in ("mae_minutes","rmse_minutes","bias_minutes"):
                value=finite(r["test"][model][field])
                if field!="bias_minutes" and value<0:
                    raise ValueError("Negative error metric")
        for model in (*MODELS,"selected_symmetric"):
            interval=r["intervals"][model]
            if not 0<=finite(interval["coverage"])<=1 or finite(interval["mean_width_minutes"])<0:
                raise ValueError("Invalid interval metric")
            finite(interval["interval_score"])
        for name,candidate,baseline in (
            ("graph_vs_timetable","graph_catboost","timetable_catboost"),
            ("graph_vs_local","graph_catboost","local_catboost"),
            ("local_vs_timetable","local_catboost","timetable_catboost"),
            ("selected_vs_persistence",selected,"persistence")):
            comp=r["comparisons"][name]
            actual=r["test"][baseline]["mae_minutes"]-r["test"][candidate]["mae_minutes"]
            if not math.isclose(finite(comp["mae_improvement_minutes"]),actual,abs_tol=1e-10):
                raise ValueError("Inconsistent comparison")
            describe_interval(comp["paired_block_bootstrap_95pct"])
    if total!=report["phases"]["test"]["scorable"]:
        raise ValueError("Test totals do not match horizon rows")
    return total


def render(report):
    n=validate(report)
    historical=report["source_kind"]=="historical"
    lines=["# RailNet v0.7 network context ablation",
           "",
           "**Historical public-archive evaluation.**" if historical else
           "**SYNTHETIC SMOKE TEST — not real railway performance.**",
           "",
           f"Scored test forecasts: {n:,} (not unique or independent trains).",
           "Lower MAE is better. Candidate selection is fixed by validation MAE.",
           "",
           "| Phase | From | Through | Scored forecasts |",
           "|---|---|---|---:|"]
    for phase in ("train","validation","calibration","test"):
        p=report["phases"][phase]
        lines.append(f"| {phase} | {p['from']} | {p['through']} | {p['scorable']:,} |")
    lines+=["","## Point forecasts (MAE, minutes)","",
        "| Stops ahead | Test rows | Persistence | Segment adjusted | Timetable CatBoost | Local CatBoost | Graph CatBoost | Validation-selected model |",
        "|---:|---:|---:|---:|---:|---:|---:|---|"]
    for h in HORIZONS:
        r=report["results"][str(h)]
        values=" | ".join(f"{r['test'][k]['mae_minutes']:.5f}" for k in ("persistence","segment_adjusted",*MODELS))
        lines.append(f"| {h} | {r['test_rows']:,} | {values} | {LABELS[r['selected']]} |")
    lines+=["","## Paired model comparisons","",
            "Positive improvement means the candidate has lower MAE. Intervals use a three-service-day block bootstrap and are approximate.",
            "",
            "| Stops ahead | Comparison | Improvement (min) | 95% interval |",
            "|---:|---|---:|---|"]
    for h in HORIZONS:
        r=report["results"][str(h)]
        for label in ("local_vs_timetable","graph_vs_timetable","graph_vs_local","selected_vs_persistence"):
            c=r["comparisons"][label]
            lines.append(f"| {h} | {label.replace('_',' ')} | {c['mae_improvement_minutes']:+.5f} | {describe_interval(c['paired_block_bootstrap_95pct'])} |")
    lines+=["","## Calibrated uncertainty","",
            "Empirical coverage, mean interval width and proper interval score. Nominal coverage is 90%; temporal dependence limits formal guarantees.",
            "",
            "| Stops ahead | Model | Coverage | Mean width (min) | Interval score |",
            "|---:|---|---:|---:|---:|"]
    for h in HORIZONS:
        r=report["results"][str(h)]
        for model in (*MODELS,"selected_symmetric"):
            v=r["intervals"][model]
            label="Selected symmetric" if model=="selected_symmetric" else LABELS[model]
            lines.append(f"| {h} | {label} | {v['coverage']:.2%} | {v['mean_width_minutes']:.3f} | {v['interval_score']:.3f} |")
    lines+=["","## Network context and limitations","",
            f"Training graph: {report['network']['stations']:,} stations; {report['network']['directed_neighbor_links']:,} directed neighbor links.",
            f"Context departure events: {report['network']['context_departure_events']:,}.",
            "",
            "| Test context feature | Mean support | Nonempty windows |","|---|---:|---:|"]
    for col,v in report["network"]["support"]["test"].items():
        lines.append(f"| {col} | {v['mean']:.2f} | {v['fraction_nonempty']:.2%} |")
    lines+=["","## Initially delayed trains","",
            "| Stops ahead | Test rows | Persistence MAE | Timetable CatBoost MAE | Local CatBoost MAE | Graph CatBoost MAE |",
            "|---:|---:|---:|---:|---:|---:|"]
    for h in HORIZONS:
        s=report["results"][str(h)]["slices"].get("already_late")
        if s:
            vals=" | ".join(f"{s['mae_minutes'][k]:.4f}" for k in ("persistence",*MODELS))
            lines.append(f"| {h} | {s['rows']:,} | {vals} |")
    lines+=["","This experiment conditions on known completed origin departures and valid completed target arrivals. It excludes focal-service events, uses a strict event-time buffer, and reconstructs information from finalized archives. It is not a live forecast, physical infrastructure graph, cancellation forecast or proof of generalization to future periods.",
            "",
            "Source: Rijden de Treinen, CC BY 4.0, https://www.rijdendetreinen.nl/en/open-data/train-archive." if historical else
            "Source: generated fixture. No claims about real-world accuracy are supported."]
    return "\n".join(lines)+"\n"


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("input",type=Path)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    report=json.loads(args.input.read_text(encoding="utf-8"))
    output=render(report)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(output,encoding="utf-8")
    print(output)


if __name__=="__main__":
    main()
