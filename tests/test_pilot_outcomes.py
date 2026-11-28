from datetime import datetime
import csv
import gzip
from io import BytesIO,StringIO
from pathlib import Path
from urllib.error import HTTPError

import pytest

from railnet.pilot_outcomes import ARCHIVE_BASE,ArchiveUnavailable,archive_path,fetch_month
from railnet.pilot_evaluation import month_days
from railnet.prospective_evaluation import FIELDS

MONTH="2024-02"
NOW="2024-03-01T12:00:00Z"


def archive_bytes(days=None):
    text=StringIO(newline="")
    writer=csv.DictWriter(text,fieldnames=FIELDS)
    writer.writeheader()
    for i,day in enumerate(sorted(month_days(MONTH)) if days is None else days):
        writer.writerow(dict.fromkeys(FIELDS,"")|{
            "Service:Date":day,"Service:RDT-ID":"fixture-"+str(i),
            "Stop:RDT-ID":"stop-"+str(i),"Stop:Station code":"UT"})
    return gzip.compress(text.getvalue().encode("utf-8"))


class Response(BytesIO):
    def __init__(self,url,data,*,code=200,length=None,redirect=False):
        super().__init__(data)
        self.url=url if not redirect else "https://other.invalid/file"
        self.code=code
        self.headers={"Content-Length":str(len(data) if length is None else length)}
    def getcode(self):
        return self.code
    def geturl(self):
        return self.url


class Opener:
    def __init__(self,data=None,*,error=None,**kwargs):
        self.data=data
        self.error=error
        self.kwargs=kwargs
        self.requests=[]
    def open(self,request,timeout):
        self.requests.append((request,timeout))
        if self.error is not None:
            raise self.error
        return Response(request.full_url,self.data,**self.kwargs)


def test_fetch_exact_public_url_complete_calendar_and_existing_cache(tmp_path):
    data=archive_bytes()
    transport=Opener(data)
    p,a=fetch_month(tmp_path,MONTH,now=NOW,opener=transport)
    assert p.name=="services-2024-02.csv.gz"
    assert p.read_bytes()==data
    assert a["source"]=="public_https_download" and a["rows"]==29
    assert a["bytes"]==len(data)
    req,timeout=transport.requests[0]
    assert req.full_url==ARCHIVE_BASE+p.name and timeout==30
    assert req.data is None and req.get_method()=="GET"
    assert "Authorization" not in req.headers
    offline=Opener(error=AssertionError("Must not fetch existing cache"))
    same,b=fetch_month(tmp_path,MONTH,now=NOW,opener=offline)
    assert same==p and b["source"]=="existing_local_cache"
    assert b["sha256"]==a["sha256"] and not offline.requests
    assert list(tmp_path.iterdir())==[p]


def test_month_not_ended_blocks_network_and_directory_creation(tmp_path):
    transport=Opener(error=AssertionError("Must not fetch current month"))
    cache=tmp_path/"new"
    with pytest.raises(ValueError,match="months have ended"):
        fetch_month(cache,MONTH,now="2024-02-29T22:59:59Z",opener=transport)
    assert not cache.exists() and not transport.requests
    for month in ("../2024-02","2024-13","2024-2","0000-01"):
        with pytest.raises(ValueError,match="YYYY-MM"):
            archive_path(cache,month)


def test_failed_downloads_never_install_a_partial_archive(tmp_path):
    data=archive_bytes()
    for opener,exc,match in (
        (Opener(data,length=len(data)+1),ValueError,"incomplete"),
        (Opener(data,redirect=True),ArchiveUnavailable,"redirect"),
        (Opener(data,code=206),ArchiveUnavailable,"HTTP 200"),
        (Opener(archive_bytes(["2024-02-01"])),ValueError,"missing service dates"),
        (Opener(archive_bytes(sorted(month_days(MONTH))+["2024-03-01"])),ValueError,"out-of-month"),
        (Opener(error=HTTPError(ARCHIVE_BASE+"services-2024-02.csv.gz",404,
                               "Not found",{},None)),ArchiveUnavailable,"not available")):
        with pytest.raises(exc,match=match):
            fetch_month(tmp_path,MONTH,now=NOW,opener=opener)
        assert not list(tmp_path.iterdir())


def test_size_and_deadline_limits_cleanup_temp_files(tmp_path,monkeypatch):
    import railnet.pilot_outcomes as module
    data=archive_bytes()
    with monkeypatch.context() as m:
        m.setattr(module,"MAX_COMPRESSED",len(data)-1)
        with pytest.raises(ValueError,match="oversized"):
            fetch_month(tmp_path,MONTH,now=NOW,opener=Opener(data))
        assert not list(tmp_path.iterdir())
    ticks=iter([0.,181.])
    with pytest.raises(ArchiveUnavailable,match="time bound"):
        fetch_month(tmp_path,MONTH,now=NOW,opener=Opener(data),
                    monotonic=lambda:next(ticks))
    assert not list(tmp_path.iterdir())


def test_incomplete_cached_archive_is_not_silently_overwritten(tmp_path):
    path=archive_path(tmp_path,MONTH)
    path.write_bytes(archive_bytes(["2024-02-01"]))
    original=path.read_bytes()
    transport=Opener(archive_bytes())
    with pytest.raises(ValueError,match="missing service dates"):
        fetch_month(tmp_path,MONTH,now=NOW,opener=transport)
    assert not transport.requests and path.read_bytes()==original
