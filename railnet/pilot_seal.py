"""Seal a local prospective pilot for transport through a public artifact store.

Hybrid encryption: random AES-256-GCM data key, RSA-OAEP-SHA256 wrapping.
The receiver's private key never belongs in GitHub or the capture runner.
Encryption protects confidentiality/integrity; it does not authenticate the
sender or establish the authenticity of the underlying railway observations.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
from datetime import datetime,timedelta
import hashlib
from io import BytesIO
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import zipfile

from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import padding,rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .prediction_ledger import get_cohort,records
from .prospective import canonical,digest,stamp
from .capture_phases import validate_phase_counts,validate_warmup
from .origin_coverage import verify_origin_coverage

SCHEMA="railnet-sealed-pilot-1"
FILES=("plan.json","capture-summary.json","predictions.sqlite")
MAX_PLAINTEXT=32*1024*1024
MAX_ENVELOPE=48*1024*1024


def read_limited(path,limit):
    p=Path(path)
    if not p.is_file() or p.is_symlink() or p.stat().st_size>limit:
        raise ValueError("Missing, symlinked or oversized pilot file")
    with p.open("rb") as f:
        data=f.read(limit+1)
    if len(data)>limit:
        raise ValueError("Oversized pilot file")
    return data


def verify_pilot(directory):
    directory=Path(directory)
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("Expected private pilot directory")
    for f in FILES:
        p=directory/f
        if not p.is_file() or p.is_symlink():
            raise ValueError("Missing or symlinked pilot file")
    for suffix in ("-journal","-wal","-shm"):
        if (directory/("predictions.sqlite"+suffix)).exists():
            raise ValueError("Close the pilot database before sealing")
    plan=json.loads(read_limited(directory/"plan.json",MAX_PLAINTEXT))
    summary=json.loads(read_limited(directory/"capture-summary.json",MAX_PLAINTEXT))
    if (plan.get("schema")!="railnet-local-pilot-plan-1" or
        summary.get("schema")!="railnet-local-pilot-summary-1" or
        summary.get("plan_sha256")!=digest(plan) or summary.get("cohort")!=plan.get("cohort")):
        raise ValueError("Pilot plan and summary do not reconcile")
    db=directory/"predictions.sqlite"
    if db.stat().st_size>MAX_PLAINTEXT:
        raise ValueError("Pilot database exceeds package bound")
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("Pilot database integrity check failed")
        cohort=get_cohort(conn,plan["cohort"]["cohort_id"])
        if cohort!=plan["cohort"]:
            raise ValueError("Registered cohort does not match pilot plan")
        rows=list(records(conn,cohort["cohort_id"]))
        if (conn.execute("SELECT COUNT(*) FROM cohorts").fetchone()[0]!=1 or
            conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]!=len(rows)):
            raise ValueError("Unexpected extra cohort or prediction records")
    warmup=plan.get("warmup_seconds",0)
    if "warmup_seconds" in plan:
        validate_warmup(plan["duration_seconds"],warmup)
    if warmup and rows:
        started=summary.get("capture_started_at")
        if started is None:
            raise ValueError("Warm-up pilot has no capture start timestamp")
        earliest=stamp((datetime.fromisoformat(started)+timedelta(seconds=warmup)).isoformat())
        if any(stamp(r["request"]["departure"]["received_at"])<earliest for r in rows):
            raise ValueError("Prediction received during registered warm-up")
    if len(rows)!=summary.get("verified_recorded_origins"):
        raise ValueError("Pilot ledger count does not match summary")
    if summary.get("capture") is not None:
        phases=validate_phase_counts(summary["capture"],warmup)
        verify_origin_coverage(summary["capture"])
        if phases is not None and phases["total_duration_seconds"]!=plan["duration_seconds"]:
            raise ValueError("Capture duration differs from registered plan")
        count=summary["capture"]["counts"].get("recorded_origins",0)
        if count!=len(rows) or summary.get("ledger_count_matches_capture") is not True:
            raise ValueError("Pilot capture and ledger counts disagree")
    return {"recorded_origins":len(rows),"status":summary["status"],
            "plan_sha256":digest(plan),"bundle_sha256":cohort["bundle_sha256"],
            "record_digest":digest([digest(r) for r in rows])}


def fingerprint(public):
    if not isinstance(public,rsa.RSAPublicKey) or not 3072<=public.key_size<=8192:
        raise ValueError("Use a 3072–8192 bit RSA receiver key")
    der=public.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    return hashlib.sha256(der).hexdigest()


def b64(data):
    return base64.b64encode(data).decode("ascii")


def unb64(value):
    return base64.b64decode(value,validate=True)


def oaep():
    return padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),
                        algorithm=hashes.SHA256(),label=None)


def seal(directory,public_key,output):
    public=serialization.load_pem_public_key(read_limited(public_key,16384))
    key_id=fingerprint(public)
    audit=verify_pilot(directory)
    total=0
    data=BytesIO()
    with zipfile.ZipFile(data,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            raw=read_limited(Path(directory)/name,MAX_PLAINTEXT)
            total+=len(raw)
            if total>MAX_PLAINTEXT:
                raise ValueError("Pilot package exceeds size bound")
            z.writestr(name,raw)
    plain=data.getvalue()
    if len(plain)>MAX_PLAINTEXT:
        raise ValueError("Compressed pilot package exceeds size bound")
    key=secrets.token_bytes(32)
    nonce=secrets.token_bytes(12)
    header={"schema":SCHEMA,"receiver_sha256":key_id,
            "wrapped_key":b64(public.encrypt(key,oaep())),"nonce":b64(nonce)}
    encrypted=AESGCM(key).encrypt(nonce,plain,canonical(header).encode("utf-8"))
    envelope=header|{"ciphertext":b64(encrypted)}
    with Path(output).open("x",encoding="utf-8") as f:
        f.write(canonical(envelope)+"\n")
    return audit|{"receiver_sha256":key_id,"sealed_sha256":hashlib.sha256(
        Path(output).read_bytes()).hexdigest()}


def unseal(package,private_key,directory):
    private=serialization.load_pem_private_key(read_limited(private_key,32768),password=None)
    if not isinstance(private,rsa.RSAPrivateKey):
        raise ValueError("Expected RSA receiver private key")
    key_id=fingerprint(private.public_key())
    envelope=json.loads(read_limited(package,MAX_ENVELOPE))
    fields={"schema","receiver_sha256","wrapped_key","nonce","ciphertext"}
    if (set(envelope)!=fields or envelope["schema"]!=SCHEMA or envelope["receiver_sha256"]!=key_id):
        raise ValueError("Wrong pilot envelope or receiver key")
    header={k:v for k,v in envelope.items() if k!="ciphertext"}
    nonce=unb64(header["nonce"])
    if len(nonce)!=12:
        raise ValueError("Invalid nonce")
    key=private.decrypt(unb64(header["wrapped_key"]),oaep())
    if len(key)!=32:
        raise ValueError("Invalid data key")
    plain=AESGCM(key).decrypt(nonce,unb64(envelope["ciphertext"]),canonical(header).encode("utf-8"))
    if len(plain)>MAX_PLAINTEXT:
        raise ValueError("Oversized plaintext package")
    # Read a fixed allowlist instead of extracting arbitrary archive paths.
    with zipfile.ZipFile(BytesIO(plain)) as z:
        if sorted(z.namelist())!=sorted(FILES) or sum(i.file_size for i in z.infolist())>MAX_PLAINTEXT:
            raise ValueError("Unexpected pilot archive members or size")
        contents={n:z.read(n) for n in FILES}
    directory=Path(directory)
    directory.mkdir(mode=0o700,parents=False,exist_ok=False)
    try:
        for name,data in contents.items():
            p=directory/name
            with p.open("xb") as f:
                f.write(data)
            p.chmod(0o600)
        audit=verify_pilot(directory)
    except BaseException:
        shutil.rmtree(directory)
        raise
    return audit|{"receiver_sha256":key_id}


def main(argv=None):
    a=argparse.ArgumentParser(description=__doc__)
    subs=a.add_subparsers(dest="command",required=True)
    s=subs.add_parser("seal")
    s.add_argument("--directory",type=Path,required=True)
    s.add_argument("--public-key",type=Path,required=True)
    s.add_argument("--output",type=Path,required=True)
    u=subs.add_parser("unseal")
    u.add_argument("--package",type=Path,required=True)
    u.add_argument("--private-key",type=Path,required=True)
    u.add_argument("--directory",type=Path,required=True)
    args=a.parse_args(argv)
    if args.command=="seal":
        result=seal(args.directory,args.public_key,args.output)
    else:
        result=unseal(args.package,args.private_key,args.directory)
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
