"""Fetch only required completed-month public archives and score a private pilot.

No prediction, key or ledger data is transmitted. This is a one-shot command,
not a polling service. An absent or incomplete archive is not an outcome.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
import gzip
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib.error import HTTPError,URLError
from urllib.request import Request,build_opener

from .ns_snapshots import FeedError,NoRedirect,utc_now
from .pilot_seal import verify_pilot
from .pilot_evaluation import (required_months,validate_archive_paths,
                               complete_month_rows,evaluate_pilot)
from .prediction_ledger import get_cohort,records
from .prospective import digest,stamp
from .train_only import sha256

ARCHIVE_BASE="https://opendata.rijdendetreinen.nl/public/services/"
MAX_COMPRESSED=128*1024*1024
MAX_EXPANDED=2*1024*1024*1024
MAX_ROWS=12_000_000
CHUNK=1024*1024
DEADLINE_SECONDS=180


class ArchiveUnavailable(RuntimeError):
    """Publication not available; never interpret as missing train outcomes."""


def archive_path(cache,month):
    if not isinstance(month,str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])",month):
        raise ValueError("Expected YYYY-MM archive month")
    try:
        date.fromisoformat(month+"-01")
    except ValueError:
        raise ValueError("Expected YYYY-MM archive month") from None
    return Path(cache)/f"services-{month}.csv.gz"


def validate_file(path,month):
    """Bound decompression and require the complete expected service calendar."""
    path=Path(path)
    if path.is_symlink() or not path.is_file() or not 1<=path.stat().st_size<=MAX_COMPRESSED:
        raise ValueError("Missing, symlinked or oversized monthly archive")
    size=0
    with gzip.open(path,"rb") as stream:
        while True:
            chunk=stream.read(CHUNK)
            if not chunk:
                break
            size+=len(chunk)
            if size>MAX_EXPANDED:
                raise ValueError("Expanded archive exceeds size bound")
    count=0
    for _ in complete_month_rows(path,month):
        count+=1
        if count>MAX_ROWS:
            raise ValueError("Monthly archive exceeds row bound")
    return count


def fetch_month(cache,month,*,now,opener=None,monotonic=time.monotonic):
    """Retrieve one exact public URL after its month ends; no retries/redirects."""
    path=archive_path(cache,month)
    validate_archive_paths([path],[month],now)
    url=ARCHIVE_BASE+path.name
    if os.path.lexists(path):
        rows=validate_file(path,month)
        return path,{"file":path.name,"url":url,"source":"existing_local_cache",
                     "sha256":sha256(path),"bytes":path.stat().st_size,"rows":rows}
    path.parent.mkdir(parents=True,exist_ok=True)
    opener=opener or build_opener(NoRedirect())
    request=Request(url,headers={"User-Agent":"RailNet-AI public archive evaluator/0.9",
                                 "Accept":"application/gzip, application/octet-stream, */*",
                                 "Accept-Encoding":"identity"})
    tmp=None
    started=monotonic()
    try:
        try:
            response=opener.open(request,timeout=30)
        except HTTPError as exc:
            code=exc.code
            exc.close()
            if code in (404,410):
                raise ArchiveUnavailable("Required monthly archive is not available at its published URL: "+path.name) from None
            raise ArchiveUnavailable("Public archive request failed with HTTP "+str(code)) from None
        except FeedError:
            raise ArchiveUnavailable("Unexpected public archive redirect") from None
        except (URLError,TimeoutError,OSError):
            raise ArchiveUnavailable("Public archive could not be reached") from None
        with closing(response):
            if response.getcode()!=200:
                raise ArchiveUnavailable("Public archive response is not a full HTTP 200 download")
            if response.geturl()!=url:
                raise ArchiveUnavailable("Unexpected public archive redirect")
            declared=response.headers.get("Content-Length")
            if declared is not None:
                if not declared.isascii() or not declared.isdigit() or not 1<=int(declared)<=MAX_COMPRESSED:
                    raise ValueError("Invalid or oversized archive Content-Length")
                declared=int(declared)
            with tempfile.NamedTemporaryFile(mode="wb",prefix=".railnet-download-",
                    suffix=".csv.gz",dir=path.parent,delete=False) as f:
                tmp=Path(f.name)
                count=0
                while True:
                    if monotonic()-started>DEADLINE_SECONDS:
                        raise ArchiveUnavailable("Public archive download exceeded time bound")
                    chunk=response.read(CHUNK)
                    if monotonic()-started>DEADLINE_SECONDS:
                        raise ArchiveUnavailable("Public archive download exceeded time bound")
                    if not chunk:
                        break
                    count+=len(chunk)
                    if count>MAX_COMPRESSED:
                        raise ValueError("Compressed archive exceeds size bound")
                    f.write(chunk)
                if count==0 or declared is not None and count!=declared:
                    raise ValueError("Empty or incomplete archive download")
        rows=validate_file(tmp,month)
        checksum=sha256(tmp)
        # Hard-link a closed, validated temporary file atomically, never
        # overwrite another existing download or user-provided archive.
        os.link(tmp,path)
        return path,{"file":path.name,"url":url,"source":"public_https_download",
                     "sha256":checksum,"bytes":path.stat().st_size,"rows":rows}
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def evaluate_with_fetch(directory,cache,*,now,opener=None):
    """Derive required months from the verified original cohort, not user guesses."""
    directory=Path(directory)
    now=stamp(now)
    audit=verify_pilot(directory)
    plan=json.loads((directory/"plan.json").read_text(encoding="utf-8"))
    db=directory/"predictions.sqlite"
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        cohort=get_cohort(conn,plan["cohort"]["cohort_id"])
        items=list(records(conn,cohort["cohort_id"]))
    if digest([digest(r) for r in items])!=audit["record_digest"]:
        raise ValueError("Pilot ledger changed after verification")
    if now<cohort["end"]:
        raise ValueError("Registered cohort has not ended")
    months=required_months(cohort,items)
    paths=[archive_path(cache,m) for m in months]
    # Check every month before making any network request or cache directory.
    validate_archive_paths(paths,months,now)
    fetched=[fetch_month(cache,m,now=now,opener=opener) for m in months]
    report=evaluate_pilot(directory,[p for p,_ in fetched],evaluated_at=now)
    provenance=[a for _,a in fetched]
    if (report["pilot_integrity"]["record_digest"]!=audit["record_digest"] or
        {a["file"]:a["sha256"] for a in provenance}!=
        {a["file"]:a["sha256"] for a in report["inputs"]}):
        raise ValueError("Pilot or archive changed between retrieval and evaluation")
    report["archive_retrieval"]={"sources":provenance,
        "policy":"one-shot public HTTPS download or validated local cache; no automatic retries",
        "limitations":"Calendar completeness and checksums are structural checks, not independent outcome truth or official publication finality."}
    return report


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--directory",type=Path,required=True,help="Recovered private pilot")
    a.add_argument("--cache-dir",type=Path,required=True)
    a.add_argument("--output",type=Path,required=True)
    args=a.parse_args(argv)
    if os.path.lexists(args.output):
        a.error("Output already exists; choose a new report path")
    try:
        result=evaluate_with_fetch(args.directory,args.cache_dir,now=utc_now().isoformat())
    except ArchiveUnavailable as exc:
        a.exit(2,str(exc)+"; no outcome report written.\n")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(args.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        f.write(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print("Private prospective evaluation written to "+str(args.output))


if __name__=="__main__":
    main()
