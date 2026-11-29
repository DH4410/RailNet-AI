"""Paired, outcome-free test of causal timetable-cache warm-up.

One bounded connection. Both branches receive identical evaluation messages
at the same receipt timestamp. The warm branch additionally sees a fixed
prefix; the cold branch does not. No forecasts, identifiers or raw payloads
are published. This measures match coverage, not arrival prediction accuracy.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import time

from .infoplus import DVS,RIT,ENDPOINT,MAX_COMPRESSED
from .infoplus_capture import Reconciler,subscriber_lock
from .ns_snapshots import utc_now
from .prospective import origin_key,stamp


class PairedCacheAudit:
    def __init__(self,warmup_seconds,evaluation_seconds):
        if (type(warmup_seconds) is not int or type(evaluation_seconds) is not int
            or not 1<=warmup_seconds<=600 or not 1<=evaluation_seconds<=600
            or warmup_seconds+evaluation_seconds>900):
            raise ValueError("Require positive bounded warm-up and evaluation windows totaling at most 900 seconds")
        self.warmup_seconds=warmup_seconds
        self.evaluation_seconds=evaluation_seconds
        self.warm=Reconciler()
        self.cold=Reconciler()
        self.prefix_counts=None
        self.prefix_schedule_entries=None
        self.prefix_origin_entries=None
        self.pairs=Counter()
        self.messages=0
        self.last_elapsed=0.

    def begin_evaluation(self):
        if self.prefix_counts is None:
            self.prefix_counts=Counter(self.warm.counts)
            self.prefix_schedule_entries=len(self.warm.schedules)
            self.prefix_origin_entries=len(self.warm.seen)
            # Keep all warm-up origins in the warm reconciler so repeating
            # departed messages cannot be promoted. Mirror that exclusion in
            # the cold branch, but do not transfer any schedules.
            self.cold.seen.update(self.warm.seen)

    def ingest(self,frames,received_at,elapsed):
        if (not math.isfinite(elapsed) or not self.last_elapsed<=elapsed<self.warmup_seconds+self.evaluation_seconds):
            raise ValueError("Receipt outside monotonic capture window")
        self.last_elapsed=elapsed
        self.messages+=1
        received=stamp(received_at)
        if elapsed<self.warmup_seconds:
            self.warm.ingest(frames,received)
            return
        self.begin_evaluation()
        w=self.warm.ingest(frames,received)
        c=self.cold.ingest(frames,received)
        if w is not None and c is not None:
            # No need to keep or publish the actual identity.
            if origin_key(w)!=origin_key(c):
                raise ValueError("Paired match identity differs")
            self.pairs["both_matched"]+=1
        elif w is not None:
            self.pairs["warm_only"]+=1
        elif c is not None:
            self.pairs["cold_only"]+=1
        # The denominator comes from parsed eligible DVS reports, not the
        # intersection of successful matches.

    def summary(self,elapsed):
        if not math.isfinite(elapsed) or elapsed<self.last_elapsed:
            raise ValueError("Invalid completion time")
        prefix_complete=elapsed>=self.warmup_seconds
        prefix=self.prefix_counts if self.prefix_counts is not None else self.warm.counts
        warm_eval=self.warm.counts-prefix
        cold_eval=self.cold.counts
        n=warm_eval["eligible_departure_reports"]
        if n!=cold_eval["eligible_departure_reports"]:
            raise ValueError("Paired eligible-report denominator differs")
        both=self.pairs["both_matched"]
        wo=self.pairs["warm_only"]
        co=self.pairs["cold_only"]
        if both+wo+co>n or both+wo!=warm_eval["reconciled_requests"] or both+co!=cold_eval["reconciled_requests"]:
            raise ValueError("Paired match counts do not reconcile")
        # A receipt is not a distinct departure opportunity. The bounded
        # capture can process at most 50,000 frames, no more than the origin
        # cache capacity. Verify the denominator against retained keys anyway.
        prefix_seen=(self.prefix_origin_entries if self.prefix_counts is not None
                     else len(self.warm.seen))
        unique=self.distinct_counts(prefix,warm_eval,cold_eval,prefix_seen,both,wo,co)
        observed=max(0,min(self.evaluation_seconds,elapsed-self.warmup_seconds))
        return {"schema":"railnet-paired-cache-audit-2",
                "protocol":{"warmup_seconds":self.warmup_seconds,
                            "evaluation_seconds":self.evaluation_seconds,
                            "shared_warmup_origin_exclusion":True,
                            "single_connection":True},
                "elapsed_seconds":round(elapsed,3),"messages":self.messages,
                "warmup_complete":prefix_complete,
                "evaluation_complete":observed>=self.evaluation_seconds,
                "warmup_counts":dict(sorted(prefix.items())),
                "warmup_schedule_entries":self.prefix_schedule_entries
                    if self.prefix_counts is not None else len(self.warm.schedules),
                "warmup_seen_origins":self.prefix_origin_entries
                    if self.prefix_counts is not None else len(self.warm.seen),
                "evaluation_observed_seconds":round(observed,3),
                "evaluation_messages":cold_eval["frames"],
                "eligible_departure_reports":n,
                "both_matched":both,"warm_only":wo,"cold_only":co,
                "neither_matched":n-both-wo-co,
                "warm_match_fraction":(both+wo)/n if n else None,
                "cold_match_fraction":(both+co)/n if n else None,
                "paired_match_fraction_difference":(wo-co)/n if n else None,
                "distinct_origin_coverage":unique,
                "warm_evaluation_counts":dict(sorted(warm_eval.items())),
                "cold_evaluation_counts":dict(sorted(cold_eval.items())),
                "limitations":"One bounded best-effort capture. Legacy fractions include duplicate eligible reports; distinct-origin coverage excludes repeated origin keys and includes cold-start costs. A distinct origin is not a unique train, a census of services or an accurate forecast. Matching-only counterfactuals do not include inference time or computation failures. No future schedules or historical outcomes used."}


    def distinct_counts(self,prefix,warm,cold,prefix_seen,both,wo,co):
        def first(counts):
            total=counts["eligible_departure_reports"]
            duplicates=counts["rejected:duplicate_origin"]
            if not 0<=duplicates<=total:
                raise ValueError("Invalid duplicate-origin count")
            return total-duplicates
        prefix_n=first(prefix)
        active_n=first(warm)
        if active_n!=first(cold) or warm["rejected:duplicate_origin"]!=cold["rejected:duplicate_origin"]:
            raise ValueError("Paired distinct-origin denominator differs")
        prefix_matched=prefix["reconciled_requests"]
        active_matched=both+wo
        if not 0<=prefix_matched<=prefix_n or both+wo+co>active_n:
            raise ValueError("Distinct-origin match counts do not reconcile")
        # A cache eviction could let an old origin be counted twice. Never
        # claim a deduplicated denominator if retained keys contradict it.
        reliable=(prefix_n==prefix_seen and
                  len(self.warm.seen)==prefix_n+active_n and
                  (self.prefix_counts is None or
                   self.warm.seen.keys()==self.cold.seen.keys()))
        if not reliable:
            return {"status":"unavailable_origin_cache_loss",
                    "note":"Retained origin keys do not reconcile; distinct-origin fractions withheld."}
        full_n=prefix_n+active_n
        def frac(n,d):
            return n/d if d else None
        return {"status":"verified_retained_origin_keys",
                "prefix_distinct_origins":prefix_n,
                "prefix_duplicate_receipts":prefix["rejected:duplicate_origin"],
                "prefix_matched_origins":prefix_matched,
                "evaluation_distinct_origins":active_n,
                "evaluation_duplicate_receipts":warm["rejected:duplicate_origin"],
                "both_matched":both,"warm_only":wo,"cold_only":co,
                "neither_matched":active_n-both-wo-co,
                "active_warm_match_fraction":frac(active_matched,active_n),
                "active_cold_match_fraction":frac(both+co,active_n),
                "active_paired_difference":frac(wo-co,active_n),
                "full_session_distinct_origins":full_n,
                "full_session_warmup_gated_match_fraction":frac(active_matched,full_n),
                "full_session_continuous_matching_fraction":frac(prefix_matched+active_matched,full_n),
                "suppressed_prefix_matches":prefix_matched,
                "note":"Distinct scheduled origin keys, not trains or passengers. "
                       "Continuous matching is an outcome-free same-cache comparator, not actual inference. "
                       "The warm-up-gated full-session denominator includes prefix origins."}


def capture(warmup_seconds=300,evaluation_seconds=300,max_messages=30000):
    audit=PairedCacheAudit(warmup_seconds,evaluation_seconds)
    if type(max_messages) is not int or not 1<=max_messages<=50000:
        raise ValueError("Invalid message bound")
    import zmq
    ctx=zmq.Context()
    sock=ctx.socket(zmq.SUB)
    start=time.monotonic()
    stop=start+warmup_seconds+evaluation_seconds
    try:
        sock.setsockopt(zmq.LINGER,0)
        sock.setsockopt(zmq.RCVHWM,1000)
        sock.setsockopt(zmq.MAXMSGSIZE,MAX_COMPRESSED)
        sock.setsockopt(zmq.RECONNECT_IVL,-1)
        for envelope in (DVS,RIT):
            sock.setsockopt(zmq.SUBSCRIBE,envelope)
        sock.connect(ENDPOINT)
        while time.monotonic()<stop and audit.messages<max_messages:
            if not sock.poll(timeout=max(1,min(250,int((stop-time.monotonic())*1000)))):
                continue
            frames=sock.recv_multipart()
            elapsed=time.monotonic()-start
            if elapsed>=warmup_seconds+evaluation_seconds:
                break
            audit.ingest(frames,utc_now().isoformat(),elapsed)
    finally:
        sock.close()
        ctx.term()
    return audit.summary(time.monotonic()-start)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--warmup-seconds",type=int,default=300)
    p.add_argument("--evaluation-seconds",type=int,default=300)
    p.add_argument("--max-messages",type=int,default=30000)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args(argv)
    with subscriber_lock(Path("data/infoplus-subscriber.lock")):
        result=capture(a.warmup_seconds,a.evaluation_seconds,a.max_messages)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open("x",encoding="utf-8") as f:
        f.write(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(json.dumps(result,indent=2,allow_nan=False))
    if not result["evaluation_complete"] or not result["eligible_departure_reports"]:
        p.exit(2,"Incomplete or empty paired diagnostic; inspect report.\n")


if __name__=="__main__":
    main()
