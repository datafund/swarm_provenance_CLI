"""Every gateway request goes under the full configured gateway URL (#314).

The request URL is the gateway URL's scheme, user info, host, port and path,
then the API path, then the request's own query parameters followed by the
gateway URL's query parameters. When both have a parameter of the same name,
the request's value wins and the gateway's is left out. A fragment is
dropped. A plain gateway URL gives the same request URLs as before.
"""

import tarfile
import time
from unittest.mock import patch
from urllib.parse import urljoin

import pytest
import requests
import requests_mock as requests_mock_module

from swarm_provenance_cli.chain.redact import redact_gateway_text
from swarm_provenance_cli.core import gateway_client
from swarm_provenance_cli.core.gateway_client import GatewayClient
from swarm_provenance_cli.core.owner_proof import OwnerProof

STAMP = "a3" * 32
REFERENCE = "b4" * 32
SIGNER = "0x1234567890AbcdEF1234567890aBcdef12345678"


# --- The helper ------------------------------------------------------------------

@pytest.mark.parametrize("base, path, params, expected", [
    # Plain URLs: as before
    ("https://gw.example.org", "/", None, "https://gw.example.org/"),
    ("https://gw.example.org/", "/api/v1/wallet", None, "https://gw.example.org/api/v1/wallet"),
    ("https://gw.example.org:8443", "/api/v1/stamps/", {"wallet": "0xab", "exclusive": "true"},
     "https://gw.example.org:8443/api/v1/stamps/?wallet=0xab&exclusive=true"),
    # A path prefix, with or without a trailing slash
    ("https://gw.example.org/prefix", "/api/v1/wallet", None, "https://gw.example.org/prefix/api/v1/wallet"),
    ("https://gw.example.org/prefix/", "/api/v1/wallet", None, "https://gw.example.org/prefix/api/v1/wallet"),
    ("https://gw.example.org/prefix", "/", None, "https://gw.example.org/prefix/"),
    # A path and a query: the last path segment stays, the query is kept
    ("https://gw.example.org/prefix/key?x=1", "/api/v1/wallet", None,
     "https://gw.example.org/prefix/key/api/v1/wallet?x=1"),
    ("https://gw.example.org/prefix/key/?x=1", "/api/v1/wallet", None,
     "https://gw.example.org/prefix/key/api/v1/wallet?x=1"),
    ("https://gw.example.org/prefix/key?x=1", "/", None, "https://gw.example.org/prefix/key/?x=1"),
    ("https://gw.example.org?x=1", "/api/v1/wallet", None, "https://gw.example.org/api/v1/wallet?x=1"),
    ("https://gw.example.org/?x=1&y=2", "/api/v1/wallet", None, "https://gw.example.org/api/v1/wallet?x=1&y=2"),
    # The request's own parameters first, then the gateway's
    ("https://gw.example.org/p?key=abc", "/api/v1/data/", {"stamp_id": "s", "content_type": "text/plain"},
     "https://gw.example.org/p/api/v1/data/?stamp_id=s&content_type=text%2Fplain&key=abc"),
    # User info and port are kept
    ("https://user:pw@gw.example.org:8443/p?k=v", "/api/v1/wallet", None,
     "https://user:pw@gw.example.org:8443/p/api/v1/wallet?k=v"),
    # A fragment is dropped
    ("https://gw.example.org/p?x=1#frag", "/api/v1/wallet", None, "https://gw.example.org/p/api/v1/wallet?x=1"),
    ("https://gw.example.org/p#frag", "/api/v1/wallet", None, "https://gw.example.org/p/api/v1/wallet"),
    # An empty query adds nothing
    ("https://gw.example.org/p?", "/api/v1/wallet", None, "https://gw.example.org/p/api/v1/wallet"),
    ("https://gw.example.org/p?#f", "/api/v1/wallet", {"a": "1"}, "https://gw.example.org/p/api/v1/wallet?a=1"),
    # The gateway query is sent as written
    ("https://gw.example.org/p?tok=a%2Fb&flag&e=", "/api/v1/wallet", None,
     "https://gw.example.org/p/api/v1/wallet?tok=a%2Fb&flag&e="),
])
def test_gateway_request_url(base, path, params, expected):
    assert gateway_client.gateway_request_url(base, path, params) == expected


@pytest.mark.parametrize("base, params, expected_query", [
    # The request's value wins; every gateway occurrence of the name is left out
    ("https://gw.example.org/p?stamp_id=zzz&x=1", {"stamp_id": "s"}, "stamp_id=s&x=1"),
    ("https://gw.example.org/p?x=1&stamp_id=zzz&stamp_id=yyy", {"stamp_id": "s"}, "stamp_id=s&x=1"),
    # Names are compared percent-decoded ('+' is a space)
    ("https://gw.example.org/p?stamp%5Fid=zzz&x=1", {"stamp_id": "s"}, "stamp_id=s&x=1"),
    ("https://gw.example.org/p?a+b=zzz", {"a b": "s"}, "a+b=s"),
    # Repeated gateway names that the request does not use are all kept
    ("https://gw.example.org/p?x=1&x=2", {"stamp_id": "s"}, "stamp_id=s&x=1&x=2"),
    # A request parameter with the value None is not sent, so it does not win
    ("https://gw.example.org/p?wallet=w", {"wallet": None}, "wallet=w"),
])
def test_the_request_parameter_wins_over_the_gateway_parameter(base, params, expected_query):
    assert gateway_client.gateway_request_url(base, "/api/v1/data/", params) == \
        f"https://gw.example.org/p/api/v1/data/?{expected_query}"


PARAMS_SHAPES = [
    None,
    {},
    {"wallet": "0xab", "exclusive": "true"},
    {"stamp_id": STAMP, "content_type": "application/json"},
    {"content_type": "text/plain; charset=utf-8", "name": "ünï cödé & more", "plus": "a+b"},
    {"redundancy": "2", "skip": None, "list": ["a", "b"]},
    [("a", "1"), ("a", "2")],
    {b"bytes": b"value"},
]


@pytest.mark.parametrize("base", [
    "https://gw.example.org",
    "https://gw.example.org/",
    "http://127.0.0.1:8000",
    "https://GW.Example.org:8443/",
    "https://gw.example.org/prefix",
    "https://gw.example.org/prefix/",
])
@pytest.mark.parametrize("path", ["/", "/api/v1/stamps/", f"/api/v1/data/{REFERENCE}", "/api/v1/x?foo=1",
                                  "/api/v1/x?foo=1&bar=a%2Fb", "/api/v1/x?"])
@pytest.mark.parametrize("params", PARAMS_SHAPES)
def test_a_url_without_query_gives_the_same_request_url_as_before(base, path, params):
    """The URL requests sends is byte-identical to the one built with urljoin and params=.

    This also pins requests' parameter encoding, which gateway_request_url uses.
    """
    before = requests.Request("GET", urljoin(base.rstrip("/") + "/", path.lstrip("/")), params=params).prepare().url
    now = requests.Request("GET", gateway_client.gateway_request_url(base.rstrip("/"), path, params)).prepare().url
    assert now == before


# --- Every request path, against a stub gateway ----------------------------------

# (gateway URL, the request URL prefix it gives, the gateway query that follows the request's own)
SHAPES = [
    ("https://gw.example.org", "https://gw.example.org", ""),
    ("https://gw.example.org/prefix", "https://gw.example.org/prefix", ""),
    ("https://gw.example.org/prefix/", "https://gw.example.org/prefix", ""),
    ("https://gw.example.org/prefix/key?x=1", "https://gw.example.org/prefix/key", "x=1"),
    ("https://gw.example.org/prefix/key/?x=1&tok=a%2Fb", "https://gw.example.org/prefix/key", "x=1&tok=a%2Fb"),
    ("https://gw.example.org:8443/p?x=1#frag", "https://gw.example.org:8443/p", "x=1"),
    ("https://gw.example.org?x=1", "https://gw.example.org", "x=1"),
]


def _expected(prefix, path, own_query, gateway_query):
    query = "&".join(q for q in (own_query, gateway_query) if q)
    return f"{prefix}{path}" + (f"?{query}" if query else "")


def _fresh_proof():
    return OwnerProof(stamp_id=STAMP, timestamp=int(time.time()), signer=SIGNER, signature="0x00")


def _tar(tmp_path):
    path = tmp_path / "collection.tar"
    with tarfile.open(path, "w") as tar:
        source = tmp_path / "a.txt"
        source.write_text("a")
        tar.add(source, arcname="a.txt")
    return str(path)


# (name, call, method, API path, the request's own query)
FREE_CALLS = [
    ("health", lambda c, t: c.health_check(), "GET", "/", ""),
    ("x402 versions", lambda c, t: c.get_x402_versions(), "GET", "/", ""),
    ("list stamps", lambda c, t: c.list_stamps(), "GET", "/api/v1/stamps/", ""),
    ("list own stamps", lambda c, t: c.list_stamps(wallet="0xAB12"), "GET", "/api/v1/stamps/",
     "wallet=0xab12&exclusive=true"),
    ("purchase", lambda c, t: c.purchase_stamp(duration_hours=25), "POST", "/api/v1/stamps/", ""),
    ("get stamp", lambda c, t: c.get_stamp(STAMP), "GET", f"/api/v1/stamps/{STAMP}", ""),
    ("extend", lambda c, t: c.extend_stamp(STAMP, duration_hours=48), "PATCH", f"/api/v1/stamps/{STAMP}/extend", ""),
    ("upload", lambda c, t: c.upload_data(b"x", STAMP, content_type="text/plain"), "POST", "/api/v1/data/",
     f"stamp_id={STAMP}&content_type=text%2Fplain"),
    ("signed upload", lambda c, t: c.upload_data_with_signing(b"{}", STAMP), "POST", "/api/v1/data/",
     f"stamp_id={STAMP}&sign=notary&content_type=application%2Fjson"),
    ("collection upload", lambda c, t: c.upload_manifest(_tar(t), STAMP, redundancy=2), "POST",
     "/api/v1/data/manifest", f"stamp_id={STAMP}&redundancy=2"),
    ("download", lambda c, t: c.download_data(REFERENCE), "GET", f"/api/v1/data/{REFERENCE}", ""),
    ("wallet", lambda c, t: c.get_wallet(), "GET", "/api/v1/wallet", ""),
    ("chequebook", lambda c, t: c.get_chequebook(), "GET", "/api/v1/chequebook", ""),
    ("pool status", lambda c, t: c.get_pool_status(), "GET", "/api/v1/pool/status", ""),
    ("pool stamps", lambda c, t: c.list_pool_stamps(), "GET", "/api/v1/pool/available", ""),
    ("pool acquire", lambda c, t: c.acquire_stamp_from_pool(size="small"), "POST", "/api/v1/pool/acquire", ""),
    ("stamp check", lambda c, t: c.check_stamp_health(STAMP), "GET", f"/api/v1/stamps/{STAMP}/check", ""),
    ("notary info", lambda c, t: c.get_notary_info(), "GET", "/api/v1/notary/info", ""),
    ("notary status", lambda c, t: c.get_notary_status(), "GET", "/api/v1/notary/status", ""),
    # The owner-proof uploads (#202)
    ("upload with owner proof", lambda c, t: c.upload_data(b"x", STAMP, owner_proof=_fresh_proof()), "POST",
     "/api/v1/data/", f"stamp_id={STAMP}&content_type=application%2Fjson"),
    ("signed upload with owner proof",
     lambda c, t: c.upload_data_with_signing(b"{}", STAMP, owner_proof=_fresh_proof()), "POST", "/api/v1/data/",
     f"stamp_id={STAMP}&sign=notary&content_type=application%2Fjson"),
    ("collection upload with owner proof",
     lambda c, t: c.upload_manifest(_tar(t), STAMP, owner_proof=_fresh_proof()), "POST", "/api/v1/data/manifest",
     f"stamp_id={STAMP}"),
]


def _any(requests_mock, **answer):
    requests_mock.register_uri(requests_mock_module.ANY, requests_mock_module.ANY, **answer)


@pytest.mark.parametrize("base, prefix, gateway_query", SHAPES)
@pytest.mark.parametrize("name, call, method, path, own_query", FREE_CALLS, ids=[c[0] for c in FREE_CALLS])
def test_every_request_goes_under_the_full_gateway_url(requests_mock, tmp_path, base, prefix, gateway_query,
                                                       name, call, method, path, own_query):
    # A failure answer: the request is made once and its URL recorded
    _any(requests_mock, status_code=500, text="error", headers={"Content-Type": "text/plain"})
    client = GatewayClient(base_url=base)

    try:
        call(client, tmp_path)
    except Exception:
        pass

    sent = [(r.method, r.url) for r in requests_mock.request_history]
    assert sent, name
    assert sent[-1] == (method, _expected(prefix, path, own_query, gateway_query)), sent


@pytest.fixture
def paying_client_factory():
    """A GatewayClient that signs every 402 without a wallet or a prompt."""
    patches = []

    def make(base):
        client = GatewayClient(base_url=base, x402_enabled=True, x402_auto_pay=True)
        p = patch.object(client, "_approve_payment", return_value=("c2lnbmVk", "$0.050000", None))
        p.start()
        patches.append(p)
        return client

    yield make
    for p in patches:
        p.stop()


PAID_CALLS = [
    ("purchase", lambda c, t: c.purchase_stamp(duration_hours=25), "POST", "/api/v1/stamps/", ""),
    ("extend", lambda c, t: c.extend_stamp(STAMP, duration_hours=48), "PATCH", f"/api/v1/stamps/{STAMP}/extend", ""),
    ("upload", lambda c, t: c.upload_data(b"x", STAMP), "POST", "/api/v1/data/",
     f"stamp_id={STAMP}&content_type=application%2Fjson"),
    ("signed upload", lambda c, t: c.upload_data_with_signing(b"{}", STAMP), "POST", "/api/v1/data/",
     f"stamp_id={STAMP}&sign=notary&content_type=application%2Fjson"),
    ("collection upload", lambda c, t: c.upload_manifest(_tar(t), STAMP), "POST", "/api/v1/data/manifest",
     f"stamp_id={STAMP}"),
    ("pool acquire", lambda c, t: c.acquire_stamp_from_pool(size="small"), "POST", "/api/v1/pool/acquire", ""),
]


@pytest.mark.parametrize("base, prefix, gateway_query", SHAPES)
@pytest.mark.parametrize("name, call, method, path, own_query", PAID_CALLS, ids=[c[0] for c in PAID_CALLS])
def test_the_x402_request_and_its_retries_go_to_the_same_url(requests_mock, tmp_path, paying_client_factory,
                                                             base, prefix, gateway_query,
                                                             name, call, method, path, own_query):
    # 402, then the signed request is told to wait (same key), then answered
    _any(requests_mock, response_list=[
        {"status_code": 402, "json": {"accepts": []}},
        {"status_code": 409, "json": {"code": "IDEMPOTENCY_KEY_IN_PROGRESS", "message": "busy"},
         "headers": {"Retry-After": "0"}},
        {"status_code": 500, "text": "error", "headers": {"Content-Type": "text/plain"}},
    ])
    client = paying_client_factory(base)

    with patch.object(GatewayClient, "_wait_before_retry", lambda *a, **k: None):
        try:
            call(client, tmp_path)
        except Exception:
            pass

    expected = (method, _expected(prefix, path, own_query, gateway_query))
    sent = [(r.method, r.url) for r in requests_mock.request_history]
    assert sent == [expected] * 3, sent
    # The 2nd and 3rd requests carried the payment
    assert all("PAYMENT" in "".join(r.headers) for r in requests_mock.request_history[1:])


def test_the_request_parameter_wins_in_a_real_request(requests_mock):
    _any(requests_mock, status_code=500, text="error", headers={"Content-Type": "text/plain"})
    client = GatewayClient(base_url="https://gw.example.org/p?stamp_id=other&content_type=x&key=abc")

    with pytest.raises(Exception):
        client.upload_data(b"x", STAMP, content_type="text/plain")

    assert requests_mock.last_request.url == (
        f"https://gw.example.org/p/api/v1/data/?stamp_id={STAMP}&content_type=text%2Fplain&key=abc")


# --- Redaction of the URLs that now carry the gateway query (#275) ---------------

SECRET_GW = "https://user:secret@gw.example.org/prefix/s3cr3tseg?key=abc123secret"
LEAKS = ("secret", "user:", "prefix", "s3cr3tseg", "key=abc123secret", "abc123secret")


def _assert_no_leak(text):
    for leaked in LEAKS:
        assert leaked not in text, f"{leaked!r} shown:\n{text}"


@pytest.mark.parametrize("call", [
    lambda c: c.upload_data(b"x", STAMP, verbose=True),
    lambda c: c.list_stamps(wallet="0xab", verbose=True),
    lambda c: c.get_wallet(verbose=True),
])
@pytest.mark.parametrize("how", ["connection", "http"])
def test_debug_lines_and_errors_hide_the_query_of_a_request_url(requests_mock, capsys, call, how):
    client = GatewayClient(base_url=SECRET_GW)
    if how == "connection":
        # urllib3's text holds the request path and query as sent
        def fail(request, context):
            raise requests.exceptions.ConnectionError(
                "HTTPSConnectionPool(host='gw.example.org', port=443): Max retries exceeded with url: "
                f"{request.path_url} (Caused by NewConnectionError('{request.url}: failed'))")
        _any(requests_mock, text=fail)
    else:
        _any(requests_mock, status_code=500, text="Internal Server Error", headers={"Content-Type": "text/plain"})

    with pytest.raises(Exception) as exc_info:
        call(client)

    # The request did go under the full path, with the query
    assert "/prefix/s3cr3tseg/api/v1/" in requests_mock.last_request.url
    assert requests_mock.last_request.url.endswith("key=abc123secret")
    printed = capsys.readouterr().out
    assert "URL: " in printed
    _assert_no_leak(printed)
    _assert_no_leak(str(exc_info.value))


def test_requests_own_error_texts_for_the_new_urls_are_redacted():
    url = gateway_client.gateway_request_url(SECRET_GW, "/api/v1/data/", {"stamp_id": STAMP, "content_type": "text/plain"})
    path_url = url.split("gw.example.org", 1)[1]
    for text in (f"500 Server Error: Internal Server Error for url: {url}",
                 f"Max retries exceeded with url: {path_url} (Caused by X)",
                 f"POST {path_url}"):
        _assert_no_leak(redact_gateway_text(text, SECRET_GW))


def test_the_debug_url_line_of_a_normal_gateway_is_unchanged(requests_mock, capsys):
    """The URL: line shows the URL without the request's parameters, then a Params: line, as before."""
    gw = "https://provenance-gateway.datafund.io"
    _any(requests_mock, status_code=500, text="error", headers={"Content-Type": "text/plain"})

    with pytest.raises(Exception):
        GatewayClient(base_url=gw).upload_data(b"x", STAMP, verbose=True)

    printed = capsys.readouterr().out
    assert f"URL: POST {gw}/api/v1/data/\n" in printed
    assert f"Params: {{'stamp_id': '{STAMP}', 'content_type': 'application/json'}}\n" in printed
    assert requests_mock.last_request.url == f"{gw}/api/v1/data/?stamp_id={STAMP}&content_type=application%2Fjson"


# --- Review fixes ---------------------------------------------------------------

@pytest.mark.parametrize("base, sent", [
    # A query that ends in "/" (a base64 token can) keeps it
    ("https://gw.example.org/p?next=/a/", "https://gw.example.org/p/api/v1/wallet?next=/a/"),
    ("https://gw.example.org/p/?tok=YWJj/", "https://gw.example.org/p/api/v1/wallet?tok=YWJj/"),
    ("https://gw.example.org/p//?tok=abc//", "https://gw.example.org/p/api/v1/wallet?tok=abc//"),
    ("https://gw.example.org?tok=abc/", "https://gw.example.org/api/v1/wallet?tok=abc/"),
])
def test_a_query_that_ends_in_a_slash_is_sent_as_written(requests_mock, base, sent):
    _any(requests_mock, status_code=500, text="error", headers={"Content-Type": "text/plain"})

    with pytest.raises(Exception):
        GatewayClient(base_url=base).get_wallet()

    assert requests_mock.last_request.url == sent


@pytest.mark.parametrize("base, stored", [
    ("https://gw.example.org/", "https://gw.example.org"),
    ("https://gw.example.org/p//", "https://gw.example.org/p"),
    ("https://gw.example.org/p/?next=/a/", "https://gw.example.org/p?next=/a/"),
    ("https://gw.example.org/p?next=/a/#frag/", "https://gw.example.org/p?next=/a/#frag/"),
])
def test_only_the_path_loses_its_trailing_slashes(base, stored):
    assert GatewayClient(base_url=base).base_url == stored


@pytest.mark.parametrize("base, path, params, expected", [
    # The API path's own query first, then params, then the gateway's query
    ("https://gw.example.org/p", "/api/v1/x?foo=1", {"a": "1"}, "https://gw.example.org/p/api/v1/x?foo=1&a=1"),
    ("https://gw.example.org/p?g=2", "/api/v1/x?foo=1", {"a": "1"},
     "https://gw.example.org/p/api/v1/x?foo=1&a=1&g=2"),
    ("https://gw.example.org/p?g=2", "/api/v1/x?foo=1", None, "https://gw.example.org/p/api/v1/x?foo=1&g=2"),
    # The path's parameter also wins over the gateway's of the same name
    ("https://gw.example.org/p?foo=9&g=2", "/api/v1/x?foo=1", None, "https://gw.example.org/p/api/v1/x?foo=1&g=2"),
    ("https://gw.example.org/p", "/api/v1/x?", {"a": "1"}, "https://gw.example.org/p/api/v1/x?a=1"),
])
def test_an_api_path_with_its_own_query(base, path, params, expected):
    assert gateway_client.gateway_request_url(base, path, params) == expected


@pytest.mark.parametrize("gateway_url, echoed", [
    ("https://gw.example.org/p?token=SECRET+TOK", "SECRET TOK"),
    ("https://gw.example.org/p?a=1&token=SECRET+TOK+MORE", "SECRET TOK MORE"),
    ("https://gw.example.org/p?a=1&token=SECRET+TOK+MORE", "a=1&token=SECRET TOK MORE"),
])
def test_a_form_decoded_echo_of_a_query_value_is_redacted(requests_mock, capsys, gateway_url, echoed):
    # The gateway reads "+" as a space and echoes the decoded value
    requests_mock.register_uri(requests_mock_module.ANY, requests_mock_module.ANY, status_code=500, json={
        "detail": {"code": "INTERNAL", "message": f"bad token {echoed} (from {echoed})"}})

    with pytest.raises(Exception) as exc_info:
        GatewayClient(base_url=gateway_url).get_wallet(verbose=True)

    shown = capsys.readouterr().out + str(exc_info.value)
    assert "SECRET" not in shown, shown
    assert "TOK" not in shown, shown
    assert "bad token" in shown, shown
