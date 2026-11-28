from copy import deepcopy
import json
import re

import pytest

from railnet.station_report import SCHEMA,demo_snapshot,main,render,snapshot
from test_station_arrivals import COHORT,at,item


def test_snapshot_is_as_of_and_preserves_no_future_station_or_raw_request():
    known=item(1,station="ASD",train="123")
    future=item(5,station="GVC",train="567")
    abstained=item(2,station="HFD",train="234",status="stale_input")
    known["request"]["private_fixture"]="DO-NOT-EMBED"
    data=[known,future,abstained]
    old=deepcopy(data)
    r=snapshot(COHORT,data,at(3))
    assert data==old
    assert r["known_origin_records"]==2
    assert [b["station"] for b in r["stations"]]==["ASD","HFD"]
    assert r["visible_estimates"]==1
    assert r["stations"][1]["audit"]["latest_abstained"]==1
    assert r["stations"][1]["results"]==[]
    assert "DO-NOT-EMBED" not in json.dumps(r)
    assert "GVC" not in json.dumps(r)
    assert "567" not in json.dumps(r)


def test_snapshot_counts_limit_and_later_abstention():
    rows=[item(1,train="1"),item(2,train="1",status="stale_input"),
          item(2,train="2"),item(2,train="3")]
    r=snapshot(COHORT,rows,at(3),limit=1)
    assert r["eligible_estimates_before_limit"]==2 and r["visible_estimates"]==1
    b=r["stations"][0]
    assert b["audit"]["latest_abstained"]==1
    assert b["audit"]["omitted_by_display_limit"]==1


def test_empty_snapshot_and_bounds():
    r=snapshot(COHORT,[],at(70))
    assert r["stations"]==[] and r["visible_estimates"]==0
    assert r["cohort_capture_status"]=="closed"
    with pytest.raises(ValueError,match="bounds"):
        snapshot(COHORT,[],at(3),coverage=.75)
    bad=item(1)
    bad["prediction"]["bundle_sha256"]="different"
    with pytest.raises(ValueError,match="cohort"):
        snapshot(COHORT,[bad],at(3))


def test_demo_is_labeled_and_rendering_escapes_hostile_payload():
    r=demo_snapshot()
    assert r["schema"]==SCHEMA
    assert r["source_kind"]=="synthetic"
    assert r["known_origin_records"]==8
    assert r["visible_estimates"]>0
    assert "GVC" not in [b["station"] for b in r["stations"]]
    r["limitations"]='</script><img src="https://invalid.example/x" onerror="alert(1)"> & example'
    html=render(r)
    m=re.search(r'<script id="snapshot" type="application/json">(.*?)</script>',html,re.S)
    assert m is not None
    assert json.loads(m.group(1))==r
    assert "<img src=" not in html
    assert "connect-src 'none'" in html
    assert "SYNTHETIC DEMONSTRATION" in html
    assert "innerHTML" not in html
    assert "<script src=" not in html


def test_cli_creates_offline_demo_without_overwriting(tmp_path):
    p=tmp_path/"board.html"
    main(["--demo","--coverage","0.95","--output",str(p)])
    h=p.read_text()
    assert '"coverage":0.95' in h
    assert '"source_kind":"synthetic"' in h
    assert "Local, fixed snapshot" in h
    with pytest.raises(FileExistsError):
        main(["--demo","--output",str(p)])
    with pytest.raises(SystemExit):
        main(["--demo","--cohort","pilot","--output",str(tmp_path/"bad.html")])
    assert not (tmp_path/"bad.html").exists()
