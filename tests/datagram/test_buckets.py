"""Pulls of a file from a bucket: from a small store on this computer, and from a real one if DATAGRAM_TEST_S3_URL names it."""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import http.client
import os
import re
import ssl
import time
import urllib.parse
import urllib.request
from dataclasses import replace
from xml.sax.saxutils import escape

import pytest

from dragdata.datagram import buckets as B
from dragdata.datagram import sources as S
from dragdata.datagram.storage import S3ObjectStore

from .test_sources import Work
from .test_web_pages import site  # noqa: F401  a fixture

CSV = b"order_id,amount\nO1,10\nO2,20\n"
AWS = "https://s3.ap-south-1.amazonaws.com"


def bucket(**kw):
    return S.Bucket.model_validate({"kind": "bucket", "url": AWS, "bucket": "acme-exports", "path": "daily/orders-*.csv", "user": "AKIDEXAMPLE", **kw})


def listing(files, more=""):
    rows = "".join(f"<Contents><Key>{escape(k)}</Key><LastModified>{at}</LastModified><Size>9</Size></Contents>" for k, at in files)
    after = f"<IsTruncated>true</IsTruncated><NextContinuationToken>{more}</NextContinuationToken>" if more else "<IsTruncated>false</IsTruncated>"
    return f'<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{after}{rows}</ListBucketResult>'.encode()


def refusal(status, code, extra=""):
    return status, {}, f"<Error><Code>{code}</Code><Message>no</Message>{extra}</Error>".encode()


@pytest.fixture
def store(site):  # noqa: F811
    """A store with these files: name -> (when it was changed, what is in it). It gives two names at a time."""
    def make(files, answer=None):
        def page(query, headers):
            if answer:
                return answer
            path = urllib.parse.unquote(urllib.parse.urlsplit(made.asked[-1]).path)
            if path != "/acme-exports/":
                return 200, {}, files[path.removeprefix("/acme-exports/")][1]
            assert query["list-type"] == "2"
            names = sorted(k for k in files if k.startswith(query["prefix"]))
            start = int(query.get("continuation-token", 0))
            return 200, {}, listing([(k, files[k][0]) for k in names[start:start + 2]], str(start + 2) if len(names) > start + 2 else "")
        made = site(page)
        made.opened = lambda host: http.client.HTTPConnection("127.0.0.1", made.server.server_address[1], timeout=5)
        return made
    return make


def test_the_newest_file_that_fits_is_read(dg, store):
    s = store({"daily/orders-1.csv": ("2026-12-29T01:00:00.000Z", b"old"), "daily/orders-2.csv": ("2026-12-30T01:00:00.5Z", CSV),
               "daily/orders-3.csv": ("2026-12-30T01:00:00Z", b"old"), "daily/orders-4.csv.tmp": ("2026-12-31T01:00:00Z", b"unfinished"),
               "daily/orders-old/a.csv": ("2026-12-31T01:00:00Z", b"deeper"), "other.csv": ("2026-12-31T01:00:00Z", b"other")})
    c = bucket()
    assert B.read(c, "secret", dg.settings, s.opened) == (CSV, "csv") and c._file == "daily/orders-2.csv"
    assert len(s.asked) == 4  # three lists of two names, and the file


def test_two_files_of_the_same_moment(dg, store):
    s = store({f"o {n}.csv": ("2026-12-30T01:00:00Z", n.encode()) for n in ("a", "b&", "ü")})
    c = bucket(path="o *.csv")
    assert B.read(c, "secret", dg.settings, s.opened)[0] == "ü".encode() and c._file == "o ü.csv"


def test_one_file_by_its_name_needs_no_list(dg, store):
    s = store({"a/b.json": ("", b"[]"), "a/b.CSV.gz": ("", gzip.compress(CSV[:9]) + gzip.compress(CSV[9:]))})
    assert B.read(bucket(path="/a/b.json"), "secret", dg.settings, s.opened) == (b"[]", "json") and len(s.asked) == 1
    assert B.read(bucket(path="a/b.CSV.gz"), "secret", dg.settings, s.opened) == (CSV, "csv")


@pytest.mark.parametrize(("body", "said"), [(gzip.compress(b"x" * 3_000_000), "larger than 2 MB"), (gzip.compress(CSV)[:-9], "not complete"), (CSV, "could not be unpacked")],
                         ids=["large", "cut off", "not packed"])
def test_a_packed_file_that_is_not_right(store, dg, body, said):
    s = store({"a.csv.gz": ("", body)})
    small = replace(dg.settings, max_file_bytes=2 * 1024 * 1024)
    with pytest.raises(S.SourceError, match=said):
        B.read(bucket(path="a.csv.gz"), "secret", small, s.opened)


@pytest.mark.parametrize(("answer", "said"), [
    (refusal(404, "NoSuchBucket"), "no bucket acme-exports"), (refusal(404, "NoSuchKey"), "no file"),
    (refusal(403, "InvalidAccessKeyId"), "does not know"), (refusal(403, "SignatureDoesNotMatch"), "secret key does not belong"),
    (refusal(403, "AccessDenied"), "allowed to list"), ((403, {}, b""), "allowed to list"),
    (refusal(400, "AuthorizationHeaderMalformed", "<Region>eu-west-1</Region>"), "in the region eu-west-1, not ap-south-1"),
    (refusal(301, "PermanentRedirect", "<Endpoint>acme.s3.amazonaws.com</Endpoint>"), "at another address: acme.s3"),
    ((302, {"location": "https://elsewhere.example.com/"}, b""), "answered 302"), (refusal(503, "SlowDown"), r"503 \(SlowDown\)"),
    ((200, {}, b"<html><p>Hi</html>"), "did not answer with a list"), ((200, {}, b"<html/>"), "did not answer with a list"),
    ((200, {}, b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'), "did not answer with a list"),
    ((200, {}, listing([("daily/orders-1.csv", "yesterday")])), "when its files were changed"),
    ((200, {}, listing([("daily/x.csv", "2026-12-30T01:00:00Z")])), "No file fits daily/orders-"),
    ((200, {}, listing([], more="again")), "More than 20,000 files begin with daily/orders-")])
def test_what_is_said_when_it_fails(dg, store, answer, said):
    s = store({}, answer)
    with pytest.raises(S.SourceError, match=said) as e:
        B.read(bucket(), "very-secret", dg.settings, s.opened)
    assert "Signature=" not in str(e.value) and not any("very-secret" in a for a in s.asked)


def test_a_file_of_another_kind_is_not_fetched(dg, store):
    s = store({})
    with pytest.raises(S.SourceError, match="by its name"):
        B.read(bucket(path="a/report.pdf"), "secret", dg.settings, s.opened)
    with pytest.raises(S.SourceError, match="secret key too"):
        B.read(bucket(), "", dg.settings, s.opened)
    assert not s.asked


@pytest.mark.parametrize("wrong", [{"path": "exports/"}, {"path": "/"}, {"url": "http://s3.amazonaws.com"}, {"url": f"{AWS}/acme-exports"},
                                   {"url": f"{AWS}?x=1"}, {"bucket": "a/b"}, {"region": "x y"}, {"user": "a b"}, {"path": "a\nb"}])
def test_a_wrong_address_is_refused(wrong):
    with pytest.raises(ValueError):
        bucket(**wrong)


@pytest.mark.parametrize(("url", "region"), [
    (AWS + "/", "ap-south-1"), ("https://s3.amazonaws.com", "us-east-1"), ("https://s3-eu-west-1.amazonaws.com", "eu-west-1"),
    ("https://s3.us-west-004.backblazeb2.com", "us-west-004"), ("https://s3.us-gov-west-1.amazonaws.com", "us-gov-west-1"),
    ("https://abc.r2.cloudflarestorage.com", "auto"), ("https://files.example.com", "us-east-1")])
def test_the_region_is_in_the_address(url, region):
    assert B.region_of(bucket(url=url)) == region and B.region_of(bucket(url=url, region="mars-1")) == "mars-1"


def test_the_signature_is_the_one_that_amazon_publishes():
    """The example in "Authenticating Requests: Using Query Parameters" of the S3 documentation, with its made-up keys."""
    s = S3ObjectStore("https://examplebucket.s3.amazonaws.com", "us-east-1", "x", "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    s.bucket = ""  # the example names it in the host
    url = s._presign("GET", "test.txt", 86400, when=dt.datetime(2013, 5, 24, tzinfo=dt.UTC))
    assert url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


def test_a_pull_says_which_file_it_read(dg, store, monkeypatch):
    files = {"daily/orders-1.csv": ("2026-12-29T01:00:00Z", CSV)}
    s = store(files)
    real = S.get
    monkeypatch.setattr(S, "get", lambda u, head, most, opener=None, seconds=None: real(u, head, most, s.opened, seconds))
    w = Work(dg)
    config = {"kind": "bucket", "url": AWS, "bucket": "acme-exports", "path": "daily/orders-*.csv", "user": "AKIDEXAMPLE"}
    seen = w.call("POST", "sources/look", {"config": config, "secret": "example-token"})
    assert seen == {"columns": ["order_id", "amount"], "rows": [["O1", "10"], ["O2", "20"]], "file": "daily/orders-1.csv", "files": 1}
    sid = w.add("Orders", config)

    def pull():
        assert S.pull_one(dg.rt.engine, dg.rt.store, dg.settings) == sid
        dg.drain()
        return w.last(sid)
    assert (pull()["status"], w.last(sid)["message"]) == ("loaded", "Read daily/orders-1.csv")
    files["daily/orders-2.csv"] = ("2026-12-30T01:00:00Z", CSV + b"O3,30\n")
    w.call("POST", f"sources/{sid}/pull", {})
    assert (pull()["rows"], w.last(sid)["message"]) == (3, "Read daily/orders-2.csv") and {"o1", "o2", "o3"} <= w.keys()
    w.call("POST", f"sources/{sid}/pull", {})
    assert pull()["message"] == "Nothing has changed since the last pull. Read daily/orders-2.csv"
    assert "example-token" not in str(w.call("GET", "sources"))


# --------------------------------------------------------------------------- every file
def _days(**more):
    return {"daily/orders-1.csv": ("2026-12-28T01:00:00Z", b"order_id,amount\nO1,10\nO2,20\n"),
            "daily/orders-3.csv": ("2026-12-29T01:00:00Z", b"amount,order_id,paid\n25,O2,yes\n30,O3,\n"), **more}


def _all(dg, s, **kw):
    """The joined rows, with every column that one of them has."""
    c = bucket(every_file=True, **kw)
    body, fmt = B.read(c, "secret", dg.settings, s.opened)
    t = S._table(body, fmt, dg.settings)
    return ",".join(t.columns) + "\n" + "".join(",".join(r[n] or "" for n in t.columns) + "\n" for r in t.rows), c


def test_every_file_is_joined_the_oldest_first(dg, store):
    s = store(_days(**{"daily/orders-2.csv": ("2026-12-30T01:00:00Z", b"")}))
    got, c = _all(dg, s)
    assert got == "order_id,amount,paid\nO1,10,\nO2,20,\nO2,25,yes\nO3,30,\n" and (c._files, c._file) == (3, "daily/orders-2.csv")
    assert _all(dg, s, key=["order_id"])[0] == "order_id,amount,paid\nO1,10,\nO2,25,yes\nO3,30,\n"
    assert _all(dg, s, key=["order_id", "amount"])[0] == got


def test_rows_without_a_key_are_all_kept(dg, store):
    s = store({"daily/orders-1.csv": ("2026-12-28T01:00:00Z", b"id,n\n,1\n,2\nA,3\n"), "daily/orders-2.csv": ("2026-12-29T01:00:00Z", b"id,n\nA,4\n,5\n")})
    assert _all(dg, s, key=["id"])[0] == "id,n\n,1\n,2\nA,4\n,5\n"


def test_a_row_that_looks_like_a_total_is_kept(dg, store):
    s = store({"d/1.json": ("2026-12-28T01:00:00Z", b'[{"id": "A", "n": 10}, {"id": "B", "n": 20}]'), "d/2.json": ("2026-12-29T01:00:00Z", b'[{"id": null, "n": 30}]')})
    assert _all(dg, s, path="d/*")[0] == "id,n\nA,10\nB,20\n,30\n", "in one CSV file the last row would be the sum of those above it"


def test_a_file_of_which_a_part_cannot_be_read_stops_the_pull(dg, store):
    s = store({"d/1.jsonl": ("2026-12-28T01:00:00Z", b'{"id": "A"}\n{"id": \n')})
    with pytest.raises(S.SourceError, match=r"d/1.jsonl: Some lines could not be parsed\. 1 line\(s\) were not valid JSON: lines 2"):
        _all(dg, s, path="d/*")


def test_files_with_columns_of_their_own_stay_small(dg, store):
    s = store({f"d/{f}.csv": ("2026-12-28T01:00:00Z", ("id," + ",".join(f"c{f}_{i}" for i in range(200)) + "\n" + "".join(f"{f}-{n}" + ",1" * 200 + "\n" for n in range(20))).encode()) for f in range(20)})
    body = B.read(bucket(every_file=True, path="d/*"), "secret", dg.settings, s.opened)[0]
    assert len(body) < 1_300_000, "400 rows with 4,001 columns, most of which they do not have"
    with pytest.raises(S.SourceError, match=r"[0-9]+ rows with [0-9,]+ different columns are too many together"):
        B.read(bucket(every_file=True, path="d/*"), "secret", replace(dg.settings, max_rows_per_file=1_000), s.opened)


def test_files_of_different_kinds(dg, store):
    s = store({"d/1.csv.gz": ("2026-12-28T01:00:00Z", gzip.compress(CSV)), "d/2.json": ("2026-12-29T01:00:00Z", b'[{"order_id": "O3", "amount": 1.5}, {"order_id": "O4", "amount": null}]')})
    assert _all(dg, s, path="d/*")[0] == "order_id,amount\nO1,10\nO2,20\nO3,1.5\nO4,\n"


@pytest.mark.parametrize(("files", "kw", "said"), [
    ({"daily/orders-4.csv": ("2026-12-30T01:00:00Z", b"id,amount\n1,2\n")}, {"key": ["order_id"]}, "orders-4.csv has no column order_id"),
    ({"daily/orders-4.csv": ("2026-12-30T01:00:00Z", b"city,name\nPune,x\n")}, {}, "orders-4.csv has none of the columns"),
    ({"daily/orders-4.csv": ("2026-12-30T01:00:00Z", b"order_id\n" + b"O9999\n" * 9)}, {}, "more than 12 rows together"),
    ({"daily/orders-4.csv": ("2026-12-30T01:00:00Z", b"order_id\n" + b"x" * 1_048_576)}, {}, "larger than 1 MB together"),
    ({"daily/notes.pdf": ("2026-12-30T01:00:00Z", b"")}, {"path": "daily/*"}, "notes.pdf is not a CSV")], ids=["key", "columns", "rows", "size", "kind"])
def test_files_that_do_not_go_together(dg, store, files, kw, said):
    s = store(_days(**files))
    few = replace(dg.settings, max_rows_per_file=12, max_file_bytes=1_048_600)
    with pytest.raises(S.SourceError, match=said):
        B.read(bucket(every_file=True, **kw), "secret", few, s.opened)


def test_too_many_files(dg, store, monkeypatch):
    monkeypatch.setattr(B, "MAX_FILES", 1)
    s = store(_days())
    with pytest.raises(S.SourceError, match="2 files fit daily/orders-.*at most 1"):
        _all(dg, s)
    assert B.read(bucket(), "secret", dg.settings, s.opened)[0].startswith(b"amount,order_id")
    s = store({"daily/orders-1.csv": ("2026-12-28T01:00:00Z", b"\n")})
    with pytest.raises(S.SourceError, match="hold no table"):
        _all(dg, s)


def test_what_makes_no_sense_together():
    for wrong in ({"every_file": True, "path": "a.csv"}, {"key": ["id"]}, {"every_file": True, "key": ["a", "b", "c", "d"]}):
        with pytest.raises(ValueError):
            bucket(**wrong)


def test_a_new_day_joins_the_others(dg, store, monkeypatch):
    files = _days()
    s = store(files)
    real = S.get
    monkeypatch.setattr(S, "get", lambda u, head, most, opener=None, seconds=None: real(u, head, most, s.opened, seconds))
    w = Work(dg)
    config = {"kind": "bucket", "url": AWS, "bucket": "acme-exports", "path": "daily/orders-*.csv", "user": "AKIDEXAMPLE", "every_file": True, "key": ["order_id"]}
    seen = w.call("POST", "sources/look", {"config": config, "secret": "example-token"})
    assert (seen["file"], seen["files"], len(seen["rows"])) == ("daily/orders-3.csv", 2, 3)
    sid = w.add("Orders", config)

    def pull():
        assert S.pull_one(dg.rt.engine, dg.rt.store, dg.settings) == sid
        dg.drain()
        return w.last(sid)
    run = pull()
    assert (run["status"], run["rows"], run["message"]) == ("loaded", 3, "Read 2 files, the newest is daily/orders-3.csv")
    files["daily/orders-4.csv"] = ("2026-12-30T01:00:00Z", b"order_id,amount,paid\nO4,40,\nO1,11,yes\n")
    w.call("POST", f"sources/{sid}/pull", {})
    assert pull()["rows"] == 4 and {"o1", "o2", "o3", "o4"} <= w.keys()
    del files["daily/orders-4.csv"]
    w.call("POST", f"sources/{sid}/pull", {})
    assert pull()["rows"] == 3 and "o4" not in w.keys()


# --------------------------------------------------------------------------- a real store
@pytest.fixture
def real(monkeypatch):
    """A new bucket on the store at DATAGRAM_TEST_S3_URL: its address with the key ID as user, the secret key as password and ?region=."""
    url = os.environ.get("DATAGRAM_TEST_S3_URL", "")
    if not url:
        pytest.skip("needs DATAGRAM_TEST_S3_URL")
    u = urllib.parse.urlsplit(url)
    region = dict(urllib.parse.parse_qsl(u.query))["region"]
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    name = "pull-" + hashlib.sha256(os.urandom(8)).hexdigest()[:12]
    at = f"https://{u.hostname}:{u.port}"
    owner = S3ObjectStore(at, region, name, u.username, u.password)

    def call(method, key, data=None):
        urllib.request.urlopen(urllib.request.Request(owner._presign(method, key, 60), data=data, method=method), context=ctx).close()
    call("PUT", "", f"<CreateBucketConfiguration><LocationConstraint>{region}</LocationConstraint></CreateBucketConfiguration>".encode())

    # The port is part of what is signed, and a source has none. So the test signs for the port, and changes nothing else.
    signs = B.S3ObjectStore
    monkeypatch.setattr(B, "S3ObjectStore", lambda url, *a: signs(at, *a))
    monkeypatch.setattr(B, "check_url", urllib.parse.urlsplit)

    class Real:
        put = staticmethod(lambda key, data: call("PUT", key, data))
        secret = u.password

        @staticmethod
        def of(**kw):
            return bucket(url=f"https://{u.hostname}", bucket=name, user=u.username, region=region, **kw)

        @staticmethod
        def opened(host):
            return http.client.HTTPSConnection(host, u.port, context=ctx, timeout=10)
    return Real


def test_a_real_store(dg, real, monkeypatch):
    def read(c, secret=real.secret):
        return B.read(c, secret, dg.settings, real.opened)[0]
    real.put("daily/a.csv", b"another")
    real.put("daily/orders 1+ü.csv", CSV)
    c = real.of(path="daily/o*.csv")
    assert read(c) == CSV and c._file == "daily/orders 1+ü.csv"
    assert read(real.of(path="daily/orders 1+ü.csv")) == CSV
    real.put("daily/orders 2.csv", b"order_id,amount\nO2,25\n")
    assert read(real.of(path="daily/o*.csv", every_file=True, key=["order_id"])).count(b'"O2"') == 1
    for i in range(1005):
        real.put(f"many/{i}.csv", str(i).encode())
    c = real.of(path="many/*.csv")
    read(c)
    assert re.fullmatch(r"many/\d+\.csv", c._file)
    time.sleep(1.1)  # a store can tell the time in whole seconds
    real.put("many/3.csv", b"newest")
    assert read(c) == b"newest" and c._file == "many/3.csv"
    for wrong, said in ((real.of(path="none.csv"), "no file"), (real.of(path="none/*.csv"), "No file fits")):
        with pytest.raises(S.SourceError, match=said):
            read(wrong)
    with pytest.raises(S.SourceError, match="secret key does not belong"):
        read(real.of(path="daily/a.csv"), "wrong")
    monkeypatch.setattr(S, "MAX_SECONDS", 0)
    with pytest.raises(S.SourceError, match="took longer"):
        read(real.of(path="daily/a.csv"))
