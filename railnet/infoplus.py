"""Conservative raw InfoPlus DVS/RIT adapter, initially for NS IC/SPR trains.

A raw status-5 report is provider evidence of departure, not independent
sensor ground truth. Never infer a departure from elapsed scheduled time.
Unsupported shapes and route changes fail closed.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from io import BytesIO
import gzip
import hashlib
import re
import xml.etree.ElementTree as ET
import zlib

from .live_evaluation import number
from .prospective import SCHEMA, digest, normalize, stamp, seconds
from .ns_snapshots import station_code

DVS=b"/RIG/InfoPlusDVSInterface4"
RIT=b"/RIG/InfoPlusRITInterface5"
PRODUCT_NAMESPACES={DVS:"urn:ndov:cdm:trein:reisinformatie:data:4",
                    RIT:"urn:ns:cdm:reisinformatie:data:rit:5"}
ENDPOINT="tcp://pubsub.besteffort.ndovloket.nl:7664"
PROVIDER="ndov-infoplus-raw"
MAX_COMPRESSED=1_000_000
MAX_XML=4_000_000
MAX_SOURCE_AGE=120
MAX_RIT_AGE=900
# An intentionally narrow initial service family. No replacement buses.
TYPES={"IC":"Intercity","SPR":"Sprinter"}
# No unrecognized modification is accepted; route/time changes, cancellations
# and non-realtime/mixed services are excluded rather than guessed.
SAFE_CHANGES={"10","11","20","21","22","40","80","81","82","83","84","85"}
DURATION=re.compile(r"(-)?PT(?:(\d{1,3})H)?(?:(\d{1,3})M)?(?:(\d{1,5})S)?\Z")


class Rejected(ValueError):
    """Fixed reason code, never raw message contents."""


def fail(reason):
    raise Rejected(reason)


def local(tag):
    return tag.split("}",1)[-1]


def children(node,name):
    matches=[child for child in node if local(child.tag)==name]
    namespace=node.tag.split("}",1)[0][1:] if node.tag.startswith("{") else None
    if namespace in PRODUCT_NAMESPACES.values() and local(node.tag)!="PutReisInformatieBoodschapIn":
        if any(c.tag!="{"+namespace+"}"+name for c in matches):
            fail("mixed_product_namespace")
    return matches


def one(node,name,optional=False):
    items=children(node,name)
    if optional and not items:
        return None
    if len(items)!=1:
        fail("missing_or_duplicate_"+name)
    return items[0]


def value(node,name):
    n=one(node,name)
    if len(n) or not n.text or not n.text.strip():
        fail("invalid_"+name)
    return n.text.strip()


def status_value(node,name,status,optional=False):
    items=[x for x in children(node,name) if x.attrib.get("InfoStatus")==status]
    if optional and not items:
        return None
    if len(items)!=1 or len(items[0]) or not items[0].text or not items[0].text.strip():
        fail("missing_or_duplicate_"+name+"_"+status)
    return items[0].text.strip()


def parse_stamp(value):
    try:
        return stamp(value)
    except (ValueError,TypeError,OverflowError):
        fail("invalid_timestamp")


def parse_date(value):
    try:
        day=date.fromisoformat(value)
        if day.isoformat()!=value:
            fail("invalid_service_date")
        return value
    except (ValueError,TypeError):
        fail("invalid_service_date")


def train_number(value):
    n=number(value)
    if n is None:
        fail("unsupported_train_number")
    return n


def station(node):
    try:
        return station_code(value(node,"StationCode"))
    except ValueError:
        fail("invalid_station")


def category(node):
    carrier=value(node,"Vervoerder")
    type_node=one(node,"TreinSoort")
    kind=TYPES.get(type_node.attrib.get("Code"))
    if carrier!="NS" or kind is None or (type_node.text or "").strip().casefold()!=kind.casefold():
        fail("unsupported_operator_or_type")
    return carrier,kind


def flags(node, *, terminal_stop=None):
    codes=[]
    for n in node.iter():
        if local(n.tag)=="WijzigingType":
            if not n.text or n.text.strip() not in SAFE_CHANGES:
                fail("unsupported_modification")
            codes.append(n.text.strip())
    # A direct boarding prohibition at an arrival-only terminal does not
    # affect the scheduled movement or any departure forecast origin.
    # All other positive/unknown flags still fail closed.
    exempt=set(children(terminal_stop,"NietInstappen")) if terminal_stop is not None else set()
    for name in ("NietInstappen","RangeerBeweging","SpeciaalKaartje"):
        for n in node.iter():
            if local(n.tag)!=name:
                continue
            flag=(n.text or "").strip()
            if flag=="N" or (name=="NietInstappen" and n in exempt and flag=="J"):
                continue
            fail("unsupported_service_flag")
    return codes


def unpack(frames):
    if (len(frames)!=2 or frames[0] not in (DVS,RIT) or
        not isinstance(frames[1],bytes) or len(frames[1])>MAX_COMPRESSED):
        fail("unsupported_frame")
    try:
        with gzip.GzipFile(fileobj=BytesIO(frames[1])) as stream:
            raw=stream.read(MAX_XML+1)
        if len(raw)>MAX_XML:
            fail("oversized_xml")
        xml=raw.decode("utf-8-sig")
        if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
            fail("forbidden_xml_declaration")
        root=ET.fromstring(xml)
    except Rejected:
        raise
    except (OSError,EOFError,UnicodeError,ET.ParseError,ValueError,zlib.error):
        fail("invalid_compressed_xml")
    if local(root.tag)!="PutReisInformatieBoodschapIn":
        fail("unsupported_xml_root")
    tag="ReisInformatieProductDVS" if frames[0]==DVS else "ReisInformatieProductRitInfo"
    product=one(root,tag)
    if product.tag!="{"+PRODUCT_NAMESPACES[frames[0]]+"}"+tag:
        fail("unsupported_product_namespace")
    return frames[0],product,hashlib.sha256(raw).hexdigest()


def header(product,received,max_age):
    produced=parse_stamp(product.attrib.get("TimeStamp"))
    if not 0<=seconds(received,produced)<=max_age:
        fail("stale_or_future_source_timestamp")
    return produced


def duration_seconds(value):
    m=DURATION.fullmatch(value)
    if not m or not any(m.groups()[1:]):
        fail("invalid_exact_delay")
    h,minute,sec=[int(x or 0) for x in m.groups()[1:]]
    delay=(h*3600+minute*60+sec)*(-1 if m.group(1) else 1)
    if not -1800<=delay<=21600:
        fail("out_of_range_delay")
    return delay


def dvs(product,received,raw_hash):
    produced=header(product,received,MAX_SOURCE_AGE)
    info=one(product,"DynamischeVertrekStaat")
    train=one(info,"Trein")
    if value(train,"TreinStatus")!="5":
        fail("not_departed")
    flags(train)
    n=train_number(value(train,"TreinNummer"))
    if train_number(value(info,"RitId"))!=n:
        fail("renumbered_service")
    day=parse_date(value(info,"RitDatum"))
    carrier,kind=category(train)
    planned=parse_stamp(status_value(train,"VertrekTijd","Gepland"))
    reported=parse_stamp(status_value(train,"VertrekTijd","Actueel"))
    delay=duration_seconds(value(train,"ExacteVertrekVertraging"))
    event=parse_stamp((datetime.fromisoformat(planned)+timedelta(seconds=delay)).isoformat())
    if abs(seconds(event,reported))>60 or not 0<=seconds(produced,event)<=MAX_SOURCE_AGE:
        fail("inconsistent_departed_time")
    if not 0<=seconds(received,event)<=MAX_SOURCE_AGE:
        fail("stale_completed_event")
    return {"kind":"departure","service_date":day,"train_number":n,"operator":carrier,
            "service_type":kind,"station":station(one(info,"RitStation")),
            "scheduled_departure":planned,"event_time":event,"received_at":received,
            "produced_at":produced,"raw_hash":raw_hash}


def rit_identity(product):
    info=one(product,"RitInfo")
    return (parse_date(value(info,"TreinDatum")),train_number(value(info,"TreinNummer")))


def rit(product,received,raw_hash):
    produced=header(product,received,MAX_RIT_AGE)
    admin=one(product,"RIPAdministratie")
    expires=parse_stamp(value(admin,"GeldigTot"))
    if expires<=received or expires<produced:
        fail("expired_schedule")
    info=one(product,"RitInfo")
    day,n=rit_identity(product)
    carrier,kind=category(info)
    if value(info,"Reisplanner")!="J":
        fail("not_passenger_service")
    logical=one(info,"LogischeRit")
    if train_number(value(logical,"LogischeRitNummer"))!=n:
        fail("renumbered_service")
    parts=children(logical,"LogischeRitDeel")
    if len(parts)!=1 or train_number(value(parts[0],"LogischeRitDeelNummer"))!=n:
        fail("multi_part_service")
    stops=[]
    stop_nodes=[]
    for node in children(parts[0],"LogischeRitDeelStation"):
        p=status_value(node,"Stopt","Gepland")
        a=status_value(node,"Stopt","Actueel")
        if p not in {"J","N"} or p!=a:
            fail("changed_stop_pattern")
        if p=="N":
            continue
        st=station(one(node,"Station"))
        arr=status_value(node,"AankomstTijd","Gepland",optional=True)
        dep=status_value(node,"VertrekTijd","Gepland",optional=True)
        stop_nodes.append(node)
        stops.append({"station":st,"arrival":parse_stamp(arr) if arr is not None else None,
                      "departure":parse_stamp(dep) if dep is not None else None})
    if not 2<=len(stops)<=100 or len({s["station"] for s in stops})!=len(stops):
        fail("ambiguous_schedule")
    terminal=stop_nodes[-1] if stops[-1]["arrival"] is not None and stops[-1]["departure"] is None else None
    flags(info,terminal_stop=terminal)
    return {"kind":"schedule","service_date":day,"train_number":n,"operator":carrier,
            "service_type":kind,"stops":stops,"received_at":received,
            "produced_at":produced,"expires_at":expires,"raw_hash":raw_hash}


def combine(departure,schedule,*,source_kind="external_adapter"):
    for field in ("service_date","train_number","operator","service_type"):
        if departure[field]!=schedule[field]:
            fail("schedule_identity_mismatch")
    received=departure["received_at"]
    # A schedule must have been received before the event message. Never wait
    # for a future schedule then pretend it was available at first receipt.
    if (not 0<=seconds(received,schedule["received_at"])<=MAX_RIT_AGE or
        not 0<=seconds(received,schedule["produced_at"])<=MAX_RIT_AGE or
        schedule["expires_at"]<=received):
        fail("schedule_not_available")
    idx=[i for i,s in enumerate(schedule["stops"]) if s["station"]==departure["station"]
         and s["departure"]==departure["scheduled_departure"]]
    if len(idx)!=1 or idx[0]==len(schedule["stops"])-1:
        fail("ambiguous_origin_schedule")
    event_id=digest([PROVIDER,departure["service_date"],departure["train_number"],
                     departure["station"],departure["scheduled_departure"]])
    req={"schema":SCHEMA,"source_kind":source_kind,"provider":PROVIDER,
         "service_date":departure["service_date"],"train_number":departure["train_number"],
         "operator":departure["operator"],"service_type":departure["service_type"],
         "schedule_received_at":schedule["received_at"],"origin_index":idx[0],
         "stops":schedule["stops"],"departure":{"event_id":event_id,
             "status":"confirmed_departure","event_time":departure["event_time"],
             "received_at":received}}
    try:
        return normalize(req)
    except (ValueError,TypeError,OverflowError):
        fail("invalid_normalized_schedule")
