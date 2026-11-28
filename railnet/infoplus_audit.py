"""Bounded aggregate feed-shape diagnostics; never expose raw train identities."""
from collections import Counter

from .infoplus import DVS,RIT,local

# Fixed buckets: no arbitrary provider-supplied strings in output keys.
TYPES={"IC","SPR","ST","S","ICE","EC","INT","THA","ES","BUS"}
OPERATORS={"NS","NS Reizigers","Arriva","DB","Qbuzz","Keolis","Connexxion"}
FLAGS=("NietInstappen","RangeerBeweging","SpeciaalKaartje")


def bucket(value,allowed):
    if value is None:
        return "missing"
    return value if value in allowed else "other"


def direct(node,name):
    nodes=[c for c in node if local(c.tag)==name]
    return nodes[0] if len(nodes)==1 else None


class FeedAudit:
    def __init__(self):
        self.by_envelope=Counter()
        self.categories=Counter()
        self.flags=Counter()
        self.modifications=Counter()
        self.matching=Counter()

    def inspect(self,envelope,product):
        """Classify only whitelisted field values and structural flag scopes."""
        kind="DVS" if envelope==DVS else "RIT"
        if envelope==DVS:
            info=direct(product,"DynamischeVertrekStaat")
            node=direct(info,"Trein") if info is not None else None
        else:
            node=direct(product,"RitInfo")
        if node is None:
            self.categories[kind+":missing_service_node"]+=1
            return
        carrier=direct(node,"Vervoerder")
        service=direct(node,"TreinSoort")
        carrier=bucket((carrier.text or "").strip() if carrier is not None else None,OPERATORS)
        code=bucket(service.get("Code") if service is not None else None,TYPES)
        self.categories[f"{kind}:operator={carrier}:type={code}"]+=1
        parents={c:p for p in node.iter() for c in p}
        for f in node.iter():
            name=local(f.tag)
            if name in FLAGS:
                parent=parents.get(f)
                scope="service" if parent is node else "nested"
                if parent is not None and local(parent.tag)=="LogischeRitDeelStation":
                    departures=[c for c in parent if local(c.tag)=="VertrekTijd" and
                                c.get("InfoStatus")=="Gepland"]
                    scope="stop_with_departure" if departures else "stop_without_departure"
                v=bucket((f.text or "").strip(),{"J","N","true","false","0","1"})
                self.flags[f"{kind}:{name}:{scope}:{v}"]+=1
            elif name=="WijzigingType":
                v=(f.text or "").strip()
                # Provider enum is numeric; bound the bucket domain.
                v=v if len(v)==2 and v.isascii() and v.isdigit() else "other"
                self.modifications[f"{kind}:{v}"]+=1

    def reject(self,envelope,reason):
        name="DVS" if envelope==DVS else "RIT" if envelope==RIT else "frame"
        self.by_envelope[f"{name}:{reason}"]+=1

    def summary(self):
        return {"rejections_by_envelope":dict(sorted(self.by_envelope.items())),
                "operator_type_messages":dict(sorted(self.categories.items())),
                "flag_occurrences":dict(sorted(self.flags.items())),
                "modification_occurrences":dict(sorted(self.modifications.items())),
                "matching":dict(sorted(self.matching.items()))}
