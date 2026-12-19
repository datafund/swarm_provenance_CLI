"""The CLI never prints the credentials, path or query of the gateway URL (#275).

Every command that shows the gateway URL, or an error text that embeds it, is
run with a gateway URL that carries user:password, a path and an API key in
the query. Normal gateway URLs still print exactly as given.
"""

import json
import re

import pytest
import requests
import requests_mock as requests_mock_module
from typer.testing import CliRunner

from swarm_provenance_cli.chain.redact import redact_gateway_text, redact_gateway_url
from swarm_provenance_cli.cli import app
from swarm_provenance_cli.core.gateway_client import GatewayClient

SECRET_GW = "https://user:secret@gw.example.org/prefix?key=abc"
SECRET_HTTP_GW = "http://user:secret@gw.example.org/prefix?key=abc"
LEAKS = ("secret", "user:", "prefix", "key=abc")
STAMP = "a" * 64
REFERENCE = "b" * 64
SIGNER = "0x1234567890abcdef1234567890abcdef12345678"

# What requests and urllib3 say when the gateway cannot be reached: the path
# and query of the request, and here also the full URL with its credentials
CONNECTION_ERROR = requests.exceptions.ConnectionError(
    "HTTPSConnectionPool(host='gw.example.org', port=443): Max retries exceeded with url: "
    "/prefix/api/v1/x?key=abc (Caused by NewConnectionError("
    "'https://user:secret@gw.example.org/prefix?key=abc: Failed to establish a new connection'))"
)


@pytest.fixture(autouse=True)
def _restore_backend_config():
    """--backend and --gateway-url change the CLI's module-level settings: restore them."""
    from swarm_provenance_cli.cli import _backend_config, _x402_config

    saved, saved_x402 = dict(_backend_config), dict(_x402_config)
    yield
    _backend_config.clear()
    _backend_config.update(saved)
    _x402_config.clear()
    _x402_config.update(saved_x402)


def _any_gateway_request(host="gw.example.org"):
    return re.compile(rf"https?://([^/@]*@)?{re.escape(host)}(:\d+)?/.*", re.IGNORECASE)


def _gateway_fails(requests_mock, how, host="gw.example.org"):
    """Every request to the gateway fails: no connection, or HTTP 500 with a non-JSON body."""
    matcher = _any_gateway_request(host)
    if how == "connection":
        requests_mock.register_uri(requests_mock_module.ANY, matcher, exc=CONNECTION_ERROR)
    else:
        # requests' own HTTPError: "500 Server Error: ... for url: https://user:secret@..."
        requests_mock.register_uri(requests_mock_module.ANY, matcher, status_code=500,
                                   text="Internal Server Error", headers={"Content-Type": "text/plain"})


def _invoke(args, gateway_url=SECRET_GW, x402=False):
    return CliRunner().invoke(app, ["--backend", "gateway", "--gateway-url", gateway_url,
                                    "--x402" if x402 else "--no-x402", *args])


def _assert_no_leak(output):
    for leaked in LEAKS:
        assert leaked not in output, f"{leaked!r} printed:\n{output}"


def _data_file(tmp_path):
    path = tmp_path / "data.txt"
    path.write_text("test provenance data")
    return path


def _collection_dir(tmp_path):
    directory = tmp_path / "collection"
    directory.mkdir()
    (directory / "a.txt").write_text("a")
    return directory


# Each command that prints the gateway URL or an error from a gateway request.
# shows_url: the command prints the (redacted) gateway URL in this mode.
COMMANDS = [
    ("upload -v (stamp id)", lambda t: ["upload", "--file", str(_data_file(t)), "--stamp-id", STAMP,
                                        "--stamp-retries", "1", "--stamp-interval", "0", "-v"], True),
    ("upload -v (stamp purchase)", lambda t: ["upload", "--file", str(_data_file(t)), "-v"], True),
    ("upload -v (pool)", lambda t: ["upload", "--file", str(_data_file(t)), "--usePool", "-v"], True),
    ("upload", lambda t: ["upload", "--file", str(_data_file(t))], False),
    ("download -v", lambda t: ["download", REFERENCE, "--output-dir", str(t), "-v"], True),
    ("download", lambda t: ["download", REFERENCE, "--output-dir", str(t)], True),
    ("upload-collection -v", lambda t: ["upload-collection", str(_collection_dir(t)), "--stamp-id", STAMP,
                                        "--stamp-retries", "1", "--stamp-interval", "0", "-v"], True),
    ("upload-collection --json", lambda t: ["upload-collection", str(_collection_dir(t)), "--stamp-id", STAMP,
                                            "--stamp-retries", "1", "--stamp-interval", "0", "--json"], False),
    ("stamps list -v", lambda t: ["stamps", "list", "-v"], True),
    ("stamps list", lambda t: ["stamps", "list"], False),
    ("stamps info -v", lambda t: ["stamps", "info", STAMP, "-v"], True),
    ("stamps extend -v", lambda t: ["stamps", "extend", STAMP, "--duration-hours", "24", "-v"], False),
    ("stamps pool-status -v", lambda t: ["stamps", "pool-status", "-v"], True),
    ("stamps check -v", lambda t: ["stamps", "check", STAMP, "-v"], True),
    ("wallet -v", lambda t: ["wallet", "-v"], True),
    ("chequebook -v", lambda t: ["chequebook", "-v"], True),
    ("health -v", lambda t: ["health", "-v"], True),
    ("health", lambda t: ["health"], True),
    ("x402 status", lambda t: ["x402", "status"], True),
    ("notary info -v", lambda t: ["notary", "info", "-v"], True),
    ("notary status -v", lambda t: ["notary", "status", "-v"], True),
    ("notary verify -v", lambda t: ["notary", "verify", "--file", str(_signed_file(t)), "-v"], True),
]


def _signed_document():
    import base64
    import hashlib

    data = b"test provenance data"
    return {"data": base64.b64encode(data).decode(), "content_hash": hashlib.sha256(data).hexdigest(),
            "stamp_id": STAMP, "provenance_standard": "TEST-V1",
            "signatures": [{"type": "notary", "signer": SIGNER, "timestamp": "2026-01-21T16:30:00+00:00",
                            "data_hash": "abc123", "signature": "0x" + "ab" * 65,
                            "hashed_fields": ["data"], "signed_message_format": "{data_hash}|{timestamp}"}]}


def _signed_file(tmp_path):
    path = tmp_path / "signed.json"
    path.write_text(json.dumps(_signed_document()))
    return path


@pytest.mark.parametrize("how", ["connection", "http500"])
@pytest.mark.parametrize("name, args, shows_url", COMMANDS, ids=[c[0] for c in COMMANDS])
def test_no_command_prints_the_secret_parts_of_the_gateway_url(requests_mock, tmp_path, how, name, args,
                                                                 shows_url):
    _gateway_fails(requests_mock, how)

    result = _invoke(args(tmp_path))

    _assert_no_leak(result.output)
    if shows_url:
        assert "https://gw.example.org/…" in result.output, result.output


def test_upload_collection_json_document_has_no_secret(requests_mock, tmp_path):
    _gateway_fails(requests_mock, "connection")

    # A stamp purchase, whose error the document carries
    result = _invoke(["upload-collection", str(_collection_dir(tmp_path)), "--json"])

    assert result.exit_code == 1
    document = json.loads(re.search(r"^\{\n.*?^\}$", result.stdout, re.S | re.M).group(0))
    assert document["error"] == "upload_failed"
    _assert_no_leak(json.dumps(document))


def test_x402_plain_http_warning_does_not_print_the_secret(requests_mock):
    _gateway_fails(requests_mock, "connection")

    result = _invoke(["stamps", "extend", STAMP, "--duration-hours", "24"], gateway_url=SECRET_HTTP_GW,
                     x402=True)

    assert "x402 payments over plain http (http://gw.example.org/…)" in result.output, result.output
    _assert_no_leak(result.output)


def test_health_of_a_healthy_gateway_does_not_print_the_secret(requests_mock):
    requests_mock.get(_any_gateway_request(), json={"status": "ok"})

    result = _invoke(["health", "-v"])

    assert result.exit_code == 0, result.output
    assert "✓ Backend: https://gw.example.org/…" in result.output
    _assert_no_leak(result.output)


def test_upload_with_a_stamp_purchase_does_not_print_the_secret(requests_mock, tmp_path):
    stamp = {"batchID": STAMP, "usable": True, "exists": True, "depth": 17, "amount": "1000000000",
             "bucketDepth": 16, "blockNumber": 1, "immutableFlag": False, "batchTTL": 3600, "utilization": 0}
    requests_mock.post(re.compile(r".*gw\.example\.org/prefix/api/v1/stamps/\?key=abc$"), status_code=201,
                       json={"batchID": STAMP, "message": "ok"})
    requests_mock.get(re.compile(rf".*gw\.example\.org/prefix/api/v1/stamps/{STAMP}\?key=abc$"), json=stamp)
    requests_mock.post(re.compile(r".*gw\.example\.org/prefix/api/v1/data/\?.*&key=abc$"),
                       json={"reference": REFERENCE, "message": "ok"})

    result = _invoke(["upload", "--file", str(_data_file(tmp_path)), "--stamp-interval", "0", "-v"])

    assert result.exit_code == 0, result.output
    assert "    Gateway URL: https://gw.example.org/…" in result.output
    assert "from https://gw.example.org/…)" in result.output
    _assert_no_leak(result.output)


def _download_signed(mocker, tmp_path, gateway_url):
    import sys
    from swarm_provenance_cli.models import NotaryInfoResponse

    if "eth_account" not in sys.modules:
        try:
            import eth_account  # noqa: F401
        except ImportError:
            mocker.patch.dict(sys.modules, {"eth_account": mocker.MagicMock()})
    client = mocker.MagicMock()
    client.download_data.return_value = json.dumps(_signed_document()).encode()
    client.get_notary_info.return_value = NotaryInfoResponse(enabled=True, available=True, address=SIGNER,
                                                             message=None)
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
    mocker.patch("swarm_provenance_cli.core.notary_utils.verify_notary_signature", return_value=(True, None))
    return _invoke(["download", REFERENCE, "--output-dir", str(tmp_path), "-v"], gateway_url=gateway_url)


def test_download_signature_check_does_not_print_the_secret(mocker, tmp_path):
    result = _download_signed(mocker, tmp_path, SECRET_GW)

    assert result.exit_code == 0, result.output
    assert f"Expected:  {SIGNER} (from https://gw.example.org/…)" in result.output
    assert "notary of the gateway it came from (https://gw.example.org/…)" in result.output
    _assert_no_leak(result.output)


# --- Normal gateway URLs print exactly as given ---------------------------------

NORMAL_GW = "https://GW.Example.org"


@pytest.mark.parametrize("name, args, shows_url",
                         [c for c in COMMANDS if c[2] and c[0] != "x402 status"],
                         ids=[c[0] for c in COMMANDS if c[2] and c[0] != "x402 status"])
def test_a_normal_gateway_url_prints_unchanged(requests_mock, tmp_path, name, args, shows_url):
    requests_mock.register_uri(requests_mock_module.ANY, _any_gateway_request(), exc=requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='gw.example.org', port=443): Max retries exceeded with url: /api/v1/x"))

    argv = args(tmp_path)
    result = _invoke(argv, gateway_url=NORMAL_GW)

    assert NORMAL_GW in result.output, result.output
    assert "…" not in result.output
    # The error text is not shortened either
    if "-v" in argv and not name.startswith("health"):
        assert "with url: /api/v1/x" in result.output, result.output


def test_download_signature_check_prints_a_normal_gateway_url_unchanged(mocker, tmp_path):
    result = _download_signed(mocker, tmp_path, NORMAL_GW)

    assert result.exit_code == 0, result.output
    assert f"Expected:  {SIGNER} (from {NORMAL_GW})" in result.output
    assert f"notary of the gateway it came from ({NORMAL_GW})" in result.output


# --- GatewayClient ---------------------------------------------------------------

def test_gateway_client_debug_lines_and_errors_have_no_secret(requests_mock, capsys):
    requests_mock.get(_any_gateway_request(), exc=CONNECTION_ERROR)

    with pytest.raises(ConnectionError) as exc_info:
        GatewayClient(base_url=SECRET_GW).get_wallet(verbose=True)

    printed = capsys.readouterr().out
    assert "URL: GET https://gw.example.org/…" in printed
    _assert_no_leak(printed)
    _assert_no_leak(str(exc_info.value))


def test_gateway_client_debug_lines_and_errors_are_unchanged_for_a_normal_url(requests_mock, capsys):
    gw = "https://provenance-gateway.datafund.io"
    requests_mock.get(f"{gw}/api/v1/wallet", exc=requests.exceptions.ConnectionError("refused at /api/v1/wallet"))

    with pytest.raises(ConnectionError) as exc_info:
        GatewayClient(base_url=gw).get_wallet(verbose=True)

    assert f"URL: GET {gw}/api/v1/wallet" in capsys.readouterr().out
    assert str(exc_info.value) == "Failed to get wallet info: refused at /api/v1/wallet"


def test_gateway_client_insecure_x402_warning_has_no_secret():
    from swarm_provenance_cli.exceptions import InsecureGatewayWarning

    with pytest.warns(InsecureGatewayWarning) as record:
        GatewayClient(base_url=SECRET_HTTP_GW, x402_enabled=True)

    message = str(record[0].message)
    assert "http://gw.example.org/…" in message
    _assert_no_leak(message)


# --- Helpers ---------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://provenance-gateway.datafund.io",
    "https://provenance-gateway.datafund.io/",
    "https://GW.Example.org",
    "http://127.0.0.1:8000/",
    "http://localhost:1633",
    None,
    "",
])
def test_redact_gateway_url_keeps_a_url_with_nothing_to_hide(url):
    assert redact_gateway_url(url) == url
    assert redact_gateway_text(f"at {url} with url: /api/v1/x", url) == f"at {url} with url: /api/v1/x"


@pytest.mark.parametrize("url, shown", [
    (SECRET_GW, "https://gw.example.org/…"),
    ("https://user:secret@gw.example.org", "https://gw.example.org/…"),
    ("https://gw.example.org/prefix", "https://gw.example.org/…"),
    ("https://gw.example.org/?key=abc", "https://gw.example.org/…"),
    ("https://gw.example.org:8443/a#b", "https://gw.example.org:8443/…"),
])
def test_redact_gateway_url_keeps_only_scheme_host_and_port(url, shown):
    assert redact_gateway_url(url) == shown


def test_redact_gateway_text_removes_full_and_bare_forms():
    text = ("500 for url: https://user:secret@gw.example.org/api/v1/x; POST /prefix/api/v1/data/; "
            "with url: /prefix/api?key=abc; user:secret; key%3Dabc")
    redacted = redact_gateway_text(text, SECRET_GW)

    _assert_no_leak(redacted)
    assert "key%3Dabc" not in redacted
    assert "POST /…/api/v1/data/" in redacted


def test_redact_gateway_text_keeps_the_user_name_alone():
    """The user name alone is often an ordinary word: only user:password is removed."""
    assert redact_gateway_text("the user said no", SECRET_GW) == "the user said no"


# --- Gateway messages that echo the request path (#275 review) ---------------------

# A gateway may repeat the path and query it received in its own message
ECHOED = "refused for /prefix/api/v1/x?key=abc (user:secret)"
USABLE_STAMP = {"batchID": STAMP, "usable": True, "exists": True, "depth": 17, "amount": "1000000000",
                "bucketDepth": 16, "blockNumber": 1, "immutableFlag": False, "batchTTL": 3600, "utilization": 0}


def _gateway_error_body(code):
    return {"detail": {"code": code, "message": ECHOED}}


def _json_document(output):
    return json.loads(re.search(r"^\{\n.*?^\}$", output, re.S | re.M).group(0))


PAYMENT_REQUIRED_COMMANDS = [
    ("upload -v", lambda t: ["upload", "--file", str(_data_file(t)), "-v"]),
    ("upload-collection -v", lambda t: ["upload-collection", str(_collection_dir(t)), "-v"]),
    ("upload-collection --json", lambda t: ["upload-collection", str(_collection_dir(t)), "--json"]),
    ("stamps extend", lambda t: ["stamps", "extend", STAMP, "--duration-hours", "24"]),
]


@pytest.mark.parametrize("free", [False, True], ids=["paid", "free"])
@pytest.mark.parametrize("name, args", PAYMENT_REQUIRED_COMMANDS, ids=[c[0] for c in PAYMENT_REQUIRED_COMMANDS])
def test_a_402_message_that_echoes_the_path_is_redacted(requests_mock, tmp_path, name, args, free):
    requests_mock.register_uri(requests_mock_module.ANY, _any_gateway_request(), status_code=402,
                               json=_gateway_error_body("DAILY_STAMP_ALLOWANCE_EXCEEDED"))

    result = _invoke((["--free"] if free else []) + args(tmp_path))

    assert result.exit_code == 1
    assert "DAILY_STAMP_ALLOWANCE_EXCEEDED" in result.output, result.output
    assert "refused for /…" in result.output, result.output
    _assert_no_leak(result.output)
    if "--json" in name:
        _assert_no_leak(json.dumps(_json_document(result.stdout)))


def test_an_owner_access_refusal_that_echoes_the_path_is_redacted(requests_mock, tmp_path):
    requests_mock.get(re.compile(rf".*gw\.example\.org/prefix/api/v1/stamps/{STAMP}\?key=abc$"), json=USABLE_STAMP)
    requests_mock.post(re.compile(r".*gw\.example\.org/prefix/api/v1/data/\?.*&key=abc$"), status_code=403, json={
        "detail": {"code": "STAMP_OWNERSHIP_DENIED", "message": f"stamp owned by {SIGNER}; {ECHOED}"}})

    result = _invoke(["upload", "--file", str(_data_file(tmp_path)), "--stamp-id", STAMP,
                      "--stamp-interval", "0"])

    assert result.exit_code == 1
    assert "Upload refused" in result.output, result.output
    assert "refused for /…" in result.output, result.output
    _assert_no_leak(result.output)


@pytest.mark.parametrize("output_json", [False, True], ids=["text", "json"])
@pytest.mark.parametrize("step, args", [
    ("stamp", []),
    ("upload", ["--stamp-id", STAMP, "--stamp-interval", "0"]),
    (None, ["--stamp-id", STAMP, "--stamp-interval", "0"]),
], ids=["stamp", "upload", "unexpected"])
def test_an_upload_collection_error_that_echoes_the_path_is_redacted(mocker, tmp_path, step, args, output_json):
    """An error that GatewayClient did not word itself (it redacts its own) still loses the path."""
    from swarm_provenance_cli.models import StampDetails

    client = mocker.MagicMock()
    client.get_stamp.return_value = StampDetails(**USABLE_STAMP)
    if step == "stamp":
        client.purchase_stamp.side_effect = RuntimeError(ECHOED)
    elif step == "upload":
        client.upload_manifest.side_effect = RuntimeError(ECHOED)
    else:
        # Not handled by the command: the upload-collection wrapper reports it
        mocker.patch("swarm_provenance_cli.cli._wait_for_stamp_usable", side_effect=RuntimeError(ECHOED))
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)

    result = _invoke(["upload-collection", str(_collection_dir(tmp_path)), *args]
                     + (["--json"] if output_json else []))

    assert result.exit_code == 1
    assert "refused for /…" in result.output, result.output
    expected = {"stamp": "Failed acquiring stamp:", "upload": "Failed uploading collection:",
                None: "Upload failed: RuntimeError:"}[step]
    assert expected in result.output, result.output
    _assert_no_leak(result.output)
    if output_json:
        document = _json_document(result.stdout)
        if step:
            assert document["step"] == step
        _assert_no_leak(json.dumps(document))


def test_the_verbose_traceback_removes_a_path_the_gateway_echoed(capsys):
    from swarm_provenance_cli.cli import _backend_config, _print_chain_traceback

    _backend_config["gateway_url"] = SECRET_GW
    try:
        try:
            raise ValueError(ECHOED)
        except ValueError as cause:
            raise RuntimeError("upload failed") from cause
    except RuntimeError as e:
        _print_chain_traceback(e, verbose=True)

    printed = capsys.readouterr().err
    assert "Traceback" in printed and "refused for /…" in printed
    _assert_no_leak(printed)


# --- Review round 2: --help, 402 debug body, cut messages, tracebacks -------------

# Environment variables that may hold a wallet; removed for the child process
WALLET_ENV_NAMES = [
    "X402_PRIVATE_KEY",
    "SWARM_X402_PRIVATE_KEY",
    "PROVENANCE_WALLET_KEY",
]


def test_help_does_not_show_the_secret_of_a_configured_gateway_url():
    """--help shows the PROVENANCE_GATEWAY_URL default, read at import: run in a fresh process."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    for name in WALLET_ENV_NAMES:  # the child never sees a wallet
        env.pop(name, None)
    # Typer gives Rich TERMINAL_WIDTH as the width. With GITHUB_ACTIONS set (as in CI)
    # Rich is forced to act as a colour terminal: ANSI codes are removed below, and
    # TERM must not be "dumb", which would fix the width at 80 columns
    env.update(PROVENANCE_GATEWAY_URL=SECRET_GW, PYTHONPATH=str(root), TERMINAL_WIDTH="400",
               COLUMNS="400", TERM="xterm")
    result = subprocess.run([sys.executable, "-c", "from swarm_provenance_cli.cli import app; app()", "--help"],
                            cwd=str(root), env=env, capture_output=True, text=True, timeout=120)

    assert result.returncode == 0, result.stderr
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", result.stdout + result.stderr)
    # Wrapped over lines or panel columns: the same text with whitespace and box characters removed
    joined = re.sub(r"[\s\u2500-\u257f]", "", text)
    assert "https://gw.example.org/…" in text or "https://gw.example.org/…" in joined, text
    _assert_no_leak(text)
    _assert_no_leak(joined)


def test_the_402_debug_body_does_not_show_the_resource_url(requests_mock, mocker, capsys):
    offer = {"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000",
             "resource": "https://gw.example.org/prefix/api/v1/stamps/?key=abc", "description": "Stamp purchase",
             "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678", "maxTimeoutSeconds": 300,
             "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e"}
    requests_mock.post(re.compile(r".*gw\.example\.org/prefix/api/v1/stamps/\?key=abc$"), status_code=402,
                       json={"x402Version": 1, "accepts": [offer], "error": "Payment required"})
    client = GatewayClient(base_url=SECRET_GW, x402_enabled=True, x402_auto_pay=False)
    # No key: the x402 client is a stub that stops right after the debug lines
    stub = mocker.MagicMock()
    stub.parse_402_response.side_effect = RuntimeError("stop")
    mocker.patch.object(client, "_get_x402_client", return_value=stub)

    with pytest.raises(Exception):
        client.purchase_stamp(verbose=True)

    printed = capsys.readouterr().out
    assert "DEBUG: Payment options:" in printed and "gw.example.org/…" in printed
    _assert_no_leak(printed)


# A gateway URL whose path has a long secret segment, and a gateway message
# that repeats it after 478 characters: cut to length, only part of the path
# would be left, and that part no longer matches the whole path.
LONG_SECRET_GW = "https://user:secret@gw.example.org/prefix/sk9abc12zzsecretpart?key=abc"
CUT_LEAKS = LEAKS + ("sk9abc12", "zzsecretpart")


def _long_message():
    return "e" * 478 + " GET /prefix/sk9abc12zzsecretpart/api/v1/wallet?key=abc"


@pytest.mark.parametrize("args, endpoint", [
    (["wallet", "-v"], r"/api/v1/wallet\?key=abc$"),
    (["stamps", "list", "-v"], r"/api/v1/stamps/(\?.*)?$"),
], ids=["wallet", "stamps list"])
def test_a_long_gateway_message_is_redacted_before_it_is_cut(requests_mock, args, endpoint):
    # Requests go under the full gateway path, with its query (#314)
    requests_mock.get(re.compile(r".*gw\.example\.org/prefix/sk9abc12zzsecretpart/" + endpoint.lstrip("/")), status_code=500,
                      json={"detail": {"code": "INTERNAL", "message": _long_message()}})

    result = _invoke(args, gateway_url=LONG_SECRET_GW)

    assert result.exit_code == 1
    assert "HTTP 500 INTERNAL" in result.output, result.output
    for leaked in CUT_LEAKS:
        assert leaked not in result.output, f"{leaked!r} printed:\n{result.output}"


def test_a_long_notary_message_is_redacted_before_the_cli_cuts_it(requests_mock):
    message = "e" * 180 + " GET /prefix/sk9abc12zzsecretpart/api/v1/notary?key=abc"
    requests_mock.get(re.compile(r".*gw\.example\.org/prefix/sk9abc12zzsecretpart/api/v1/notary/info\?key=abc$"),
                      json={"enabled": True, "available": True, "address": SIGNER, "message": message})

    result = _invoke(["notary", "info"], gateway_url=LONG_SECRET_GW)

    assert result.exit_code == 0, result.output
    assert "Message:" in result.output
    for leaked in CUT_LEAKS:
        assert leaked not in result.output, f"{leaked!r} printed:\n{result.output}"


def test_a_cut_path_still_loses_the_segments_of_the_gateway_path():
    cut = "GET /prefix/sk9abc12zzsecretpart/api/v1/x?key=abc"[:20] + "…"  # "GET /prefix/sk9abc12…"
    redacted = redact_gateway_text(f"{cut} and sk9abc12zzsecretpart", LONG_SECRET_GW)

    assert "prefix" not in redacted and "sk9abc12zzsecretpart" not in redacted


def test_the_read_back_error_of_a_signed_upload_loses_an_echoed_path(mocker, capsys):
    from swarm_provenance_cli import cli

    mocker.patch.dict(cli._backend_config, {"gateway_url": SECRET_GW})
    client = mocker.MagicMock()
    client.download_data.side_effect = RuntimeError(ECHOED)

    cli._report_upload_signature(client, SECRET_GW, REFERENCE, False, uploaded={"data": "x", "content_hash": "y"})

    printed = capsys.readouterr()
    output = printed.out + printed.err
    assert "could not be read back" in output and "refused for /…" in output, output
    _assert_no_leak(output)


def test_tracebacks_do_not_show_local_variables():
    from swarm_provenance_cli.cli import app

    assert app.pretty_exceptions_show_locals is False


# --- Review round 3: the gateway code, structured values, a user with no password ---

CODE_SECRET_GW = "https://user:secret@gw.example.org/prefix/s3cr3tpath?key=abc"
CODE_LEAKS = LEAKS + ("s3cr3t",)
ECHOING_CODE = "E__prefix_s3cr3tpath_api_v1_stamps_"

CODE_COMMANDS = [
    ("upload", lambda t: ["upload", "--file", str(_data_file(t))]),
    ("upload -v", lambda t: ["upload", "--file", str(_data_file(t)), "-v"]),
    ("upload-collection", lambda t: ["upload-collection", str(_collection_dir(t))]),
    ("upload-collection -v", lambda t: ["upload-collection", str(_collection_dir(t)), "-v"]),
    ("upload-collection --json", lambda t: ["upload-collection", str(_collection_dir(t)), "--json"]),
    ("stamps extend", lambda t: ["stamps", "extend", STAMP, "--duration-hours", "24"]),
    ("stamps extend -v", lambda t: ["stamps", "extend", STAMP, "--duration-hours", "24", "-v"]),
]


@pytest.mark.parametrize("name, args", CODE_COMMANDS, ids=[c[0] for c in CODE_COMMANDS])
def test_a_402_code_that_echoes_the_path_is_redacted(requests_mock, tmp_path, name, args):
    requests_mock.register_uri(requests_mock_module.ANY, _any_gateway_request(), status_code=402,
                               json={"detail": {"code": ECHOING_CODE, "message": "Daily allowance used up"}})

    result = _invoke(args(tmp_path), gateway_url=CODE_SECRET_GW)

    assert result.exit_code == 1
    assert "Payment required (E__…_…_api_v1_stamps_)" in result.output, result.output
    for leaked in CODE_LEAKS:
        assert leaked not in result.output, f"{leaked!r} printed:\n{result.output}"
    if "--json" in name:
        document = _json_document(result.stdout)
        assert document["code"] == "E__…_…_api_v1_stamps_"
        for leaked in CODE_LEAKS:
            assert leaked not in json.dumps(document)


# Values that hold the gateway path segment ("beef" or "2026") inside them: a
# hex address, hash and signature, a timestamp, an amount and a stamp ID.
HEX_SIGNER = "0x1111beef2222beef3333beef4444beef2026aaaa"
HEX_HASH = "beef2026" * 8
HEX_SIGNATURE = "0x" + "beef2026" * 16 + "1b"
TIMESTAMP = "2026-01-21T16:30:00+00:00"
AMOUNT = "2026000000beef"
BEEF_STAMP = "beef2026" * 8


def _structured_document():
    import base64
    import hashlib

    data = b"test provenance data"
    return {"data": base64.b64encode(data).decode(), "content_hash": hashlib.sha256(data).hexdigest(),
            "stamp_id": BEEF_STAMP, "provenance_standard": "TEST-V1",
            "signatures": [{"type": "notary", "signer": HEX_SIGNER, "timestamp": TIMESTAMP,
                            "data_hash": HEX_HASH, "signature": HEX_SIGNATURE, "hashed_fields": ["data"],
                            "signed_message_format": "{data_hash}|{timestamp}"}]}


def _structured_client(mocker):
    import sys
    from swarm_provenance_cli.models import NotaryInfoResponse, StampDetails, StampListResponse

    if "eth_account" not in sys.modules:
        try:
            import eth_account  # noqa: F401
        except ImportError:
            mocker.patch.dict(sys.modules, {"eth_account": mocker.MagicMock()})
    stamp = StampDetails(batchID=BEEF_STAMP, usable=True, label="beef", depth=17, amount=AMOUNT,
                         bucketDepth=16, batchTTL=3600, utilizationPercent=20.26)
    client = mocker.MagicMock()
    client.download_data.return_value = json.dumps(_structured_document()).encode()
    client.get_notary_info.return_value = NotaryInfoResponse(enabled=True, available=True, address=HEX_SIGNER,
                                                             message="Notary ready")
    client.list_stamps.return_value = StampListResponse(stamps=[stamp], total_count=1)
    client.get_stamp.return_value = stamp
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
    mocker.patch("swarm_provenance_cli.core.notary_utils.verify_notary_signature", return_value=(True, None))


STRUCTURED_COMMANDS = [
    ("notary verify --address", lambda t: ["notary", "verify", "--file", str(_structured_file(t)),
                                           "--address", HEX_SIGNER, "-v"]),
    ("notary verify", lambda t: ["notary", "verify", "--file", str(_structured_file(t)), "-v"]),
    ("notary info", lambda t: ["notary", "info", "-v"]),
    ("download", lambda t: ["download", REFERENCE, "--output-dir", str(t), "-v"]),
    ("stamps list", lambda t: ["stamps", "list", "--full", "-v"]),
    ("stamps info", lambda t: ["stamps", "info", BEEF_STAMP, "-v"]),
]


def _structured_file(tmp_path):
    path = tmp_path / "signed.json"
    path.write_text(json.dumps(_structured_document()))
    return path


# "data" stands alone between separators in the hashed fields (['data']) and the
# message format ({data_hash}): only not redacting structured values keeps them
@pytest.mark.parametrize("segment", ["beef", "2026", "data"])
@pytest.mark.parametrize("name, args", STRUCTURED_COMMANDS, ids=[c[0] for c in STRUCTURED_COMMANDS])
def test_structured_values_print_exactly_as_with_a_normal_url(mocker, tmp_path, _dirs, name, args, segment):
    """A gateway path segment inside an address, hash, signature, timestamp or amount is never replaced."""
    _structured_client(mocker)
    normal = _invoke(args(tmp_path / "normal"), gateway_url="https://gw.example.org")
    _structured_client(mocker)
    special = _invoke(args(tmp_path / "special"), gateway_url=f"https://gw.example.org/{segment}")

    assert normal.exit_code == special.exit_code == 0, special.output
    expected = normal.output.replace("https://gw.example.org", "<gateway>").replace(str(tmp_path / "normal"), "<dir>")
    shown = special.output.replace("https://gw.example.org/…", "<gateway>").replace(str(tmp_path / "special"), "<dir>")
    assert shown == expected
    assert "…" not in shown.replace("<gateway>", "")


@pytest.fixture
def _dirs(tmp_path):
    (tmp_path / "normal").mkdir()
    (tmp_path / "special").mkdir()


# In free text, "-" bounds a part like any other character that is not a
# letter or digit, so "2026" in "2026-01-21" stands alone there (#275 round 5).
# Structured values such as timestamps are never redacted at all: see
# test_structured_values_print_exactly_as_with_a_normal_url.
@pytest.mark.parametrize("text", [
    "signer 0xdeadbeef11 failed",
    "hash beef2026beef2026",
    "the word beefy and 20260",
    "stamp beef2026beef2026beef2026beef2026beef2026beef2026beef2026beef2026",
])
@pytest.mark.parametrize("segment", ["beef", "2026"])
def test_a_path_segment_inside_a_longer_value_is_not_replaced(text, segment):
    assert redact_gateway_text(text, f"https://gw.example.org/{segment}") == text


@pytest.mark.parametrize("text, gone", [
    ("GET /prefix/sk9abc12…", "prefix"),
    ("code E__prefix_x", "prefix"),
    ("at /beef/api", "beef"),
    ("value=sk9abc12zzsecretpart&x", "sk9abc12zzsecretpart"),
])
def test_a_bounded_path_segment_is_replaced(text, gone):
    assert gone not in redact_gateway_text(text, LONG_SECRET_GW.replace("/prefix/", "/prefix/beef/"))


def test_a_user_name_without_password_is_not_replaced_as_a_word():
    url = "https://user@gw.example.org"

    assert redact_gateway_text("declined by user", url) == "declined by user"
    redacted = redact_gateway_text("for https://user@gw.example.org/x and user@gw", url)
    assert "user@" not in redacted
    assert redact_gateway_url(url) == "https://gw.example.org/…"


# --- Review round 4: percent-encoded echoes, short passwords ------------------------

ENCODED_GW = "https://gw.example.org/prefixseg/key123abc"
ENCODED_LEAKS = ("prefixseg", "key123abc")


def _echo_encoded(lower):
    """A gateway that repeats the path it received, percent-encoded (optionally in lowercase)."""
    from urllib.parse import quote, urlsplit

    def answer(request, context):
        context.status_code = 500
        encoded = quote(urlsplit(request.url).path, safe="")
        return {"detail": {"code": "INTERNAL", "message": f"no route for {encoded.lower() if lower else encoded}"}}
    return answer


def _assert_no_encoded_leak(output):
    for leaked in ENCODED_LEAKS:
        assert leaked not in output.lower(), f"{leaked!r} printed:\n{output}"


@pytest.mark.parametrize("lower", [False, True], ids=["%2F", "%2f"])
@pytest.mark.parametrize("args", [["wallet", "-v"], ["stamps", "list", "-v"]], ids=["wallet", "stamps list"])
def test_a_percent_encoded_echo_of_the_request_path_is_redacted(requests_mock, args, lower):
    # The request path (/prefixseg/api/v1/...) differs from the configured one (/prefixseg/key123abc)
    requests_mock.get(_any_gateway_request(), json=_echo_encoded(lower))

    result = _invoke(args, gateway_url=ENCODED_GW)

    assert result.exit_code == 1
    assert "no route for" in result.output, result.output
    _assert_no_encoded_leak(result.output)


@pytest.mark.parametrize("lower", [False, True], ids=["%2F", "%2f"])
def test_a_percent_encoded_resource_in_the_402_debug_body_is_redacted(requests_mock, mocker, capsys, lower):
    from urllib.parse import quote

    encoded = quote("/prefixseg/api/v1/stamps/", safe="")
    encoded = encoded.lower() if lower else encoded
    offer = {"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000",
             "resource": encoded, "description": f"Stamp purchase at {encoded}",
             "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678", "maxTimeoutSeconds": 300,
             "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e"}
    requests_mock.post(_any_gateway_request(), status_code=402,
                       json={"x402Version": 1, "accepts": [offer], "error": "Payment required"})
    client = GatewayClient(base_url=ENCODED_GW, x402_enabled=True, x402_auto_pay=False)
    stub = mocker.MagicMock()
    stub.parse_402_response.side_effect = RuntimeError("stop")
    mocker.patch.object(client, "_get_x402_client", return_value=stub)

    with pytest.raises(Exception):
        client.purchase_stamp(verbose=True)

    printed = capsys.readouterr().out
    assert "DEBUG: Payment options:" in printed
    _assert_no_encoded_leak(printed)


@pytest.mark.parametrize("text", [
    "GET %2fkey123abc%2fv2%2fapi",
    "GET %2Fkey123abc%2Fv2%2Fapi",
    "GET %2Fother%2Fkey123abc%2Fapi",
    "GET %2fother%2fkey123abc%3fq%3d1",
    "q=key123abc+more",
    "x%20key123abc%20y",
])
def test_percent_encoded_and_form_encoded_separators_bound_a_segment(text):
    redacted = redact_gateway_text(text, "https://gw.example.org/key123abc/v2/")

    assert "key123abc" not in redacted.lower(), redacted


@pytest.mark.parametrize("text", ["0xkey123abcdef", "key123abcd", "%2Fkey123abcd"])
def test_an_encoded_boundary_does_not_hide_a_longer_value(text):
    assert redact_gateway_text(text, "https://gw.example.org/key123abc/v2/") == text


SHORT_PASSWORDS = ["beef", "2026", "ab", "00"]


def _short_password_gw(password):
    return f"https://user:{password}@gw.example.org:18900"


def _stand_alone_echo(password):
    return {"detail": {"code": "INTERNAL", "message": f"rejected credential {password} for this request"}}


@pytest.mark.parametrize("password", SHORT_PASSWORDS)
def test_a_short_password_does_not_change_a_stamp_id_the_status_or_the_port(requests_mock, password):
    stamp = (password * 64)[:64] if password != "ab" else "ab" * 32
    requests_mock.get(_any_gateway_request(), status_code=500, json=_stand_alone_echo(password))

    result = _invoke(["stamps", "info", stamp, "-v"], gateway_url=_short_password_gw(password))

    assert result.exit_code == 1
    assert f"Failed to get stamp {stamp}" in result.output, result.output
    assert "HTTP 500 INTERNAL" in result.output
    assert "URL: GET https://gw.example.org:18900/…" in result.output
    assert "rejected credential … for this request" in result.output
    assert f"user:{password}" not in result.output


@pytest.mark.parametrize("password", SHORT_PASSWORDS)
def test_a_short_password_does_not_change_a_reference(requests_mock, tmp_path, password):
    reference = ("ab00" * 16) + ("beef2026" * 8)
    requests_mock.get(_any_gateway_request(), status_code=500, json=_stand_alone_echo(password))

    result = _invoke(["download", reference, "--output-dir", str(tmp_path)], gateway_url=_short_password_gw(password))

    assert result.exit_code == 1
    assert f"Failed to download {reference}" in result.output, result.output
    assert "HTTP 500 INTERNAL" in result.output
    assert "rejected credential … for this request" in result.output


@pytest.mark.parametrize("password", SHORT_PASSWORDS)
def test_a_short_password_is_hidden_where_it_stands_alone(password):
    gw = _short_password_gw(password)

    assert redact_gateway_text(f"key {password}; user:{password} at :18900", gw) == "key …; … at :18900"
    assert redact_gateway_text("HTTP 500 at port 18900, stamp beef2026ab00", gw) == \
        "HTTP 500 at port 18900, stamp beef2026ab00"


def test_a_password_that_is_part_of_the_host_does_not_change_the_host(requests_mock):
    gw = "https://ops:datafund@provenance-gateway.datafund.io"
    requests_mock.get(_any_gateway_request("provenance-gateway.datafund.io"),
                      exc=requests.exceptions.ConnectionError(
                          "HTTPSConnectionPool(host='provenance-gateway.datafund.io', port=443): Max retries "
                          "exceeded (Caused by password datafund refused)"))

    result = _invoke(["wallet", "-v"], gateway_url=gw)

    assert result.exit_code == 1
    assert "Getting wallet info from https://provenance-gateway.datafund.io/…" in result.output, result.output
    assert "host='provenance-gateway.datafund.io'" in result.output
    assert "ops:datafund" not in result.output
    assert "datafund" not in result.output.replace("provenance-gateway.datafund.io", "")


@pytest.mark.parametrize("text", ["GET %2fab%2fcd%2fapi", "GET %2Fab%2Fcd%2Fapi", "GET %2fAB%2fCD%2fapi"])
def test_an_encoded_echo_of_a_short_segment_path_is_matched_in_any_case(text):
    """Segments shorter than 4 characters are no pieces: only the whole encoded path, in any case, hides them."""
    redacted = redact_gateway_text(text, "https://gw.example.org/ab/cd")

    assert "ab%2fcd" not in redacted.lower(), redacted


def test_the_host_of_another_url_is_not_changed_by_a_long_password():
    gw = "https://ops:datafund@provenance-gateway.datafund.io"

    assert redact_gateway_text("see https://www.datafund.io/docs", gw) == "see https://www.datafund.io/…"
    assert redact_gateway_text("password datafund refused", gw) == "password … refused"


# --- Review round 5: one boundary rule, long passwords, NUL in gateway text --------

KEY_GW = "https://gw.example.org/k3ysegment9/"


def test_a_path_segment_next_to_any_punctuation_is_redacted_in_wallet(requests_mock):
    message = "Unknown API key k3ysegment9. Tenant: k3ysegment9: rejected (k3ysegment9-x, k3ysegment9!)"
    requests_mock.get(_any_gateway_request(), status_code=500,
                      json={"detail": {"code": "INTERNAL", "message": message}})

    result = _invoke(["wallet", "-v"], gateway_url=KEY_GW)

    assert result.exit_code == 1
    assert "Unknown API key …. Tenant: …: rejected" in result.output, result.output
    assert "k3ysegment9" not in result.output


@pytest.mark.parametrize("text", [
    "key k3ysegment9.", "key k3ysegment9: no", "key k3ysegment9-x", "key k3ysegment9!",
    "a\\k3ysegment9\\b", "k3ysegment9@host", "%2fk3ysegment9%2f",
])
def test_a_path_segment_is_bounded_by_any_character_that_is_not_a_letter_or_digit(text):
    assert "k3ysegment9" not in redact_gateway_text(text, KEY_GW)


LONG_PASSWORDS = ["beef2026", "0123456789abcdef"]


@pytest.mark.parametrize("password", LONG_PASSWORDS)
def test_a_long_password_does_not_change_a_stamp_id(requests_mock, password):
    stamp = (password * 8)[:64]
    requests_mock.get(_any_gateway_request(), status_code=500, json=_stand_alone_echo(password))

    result = _invoke(["stamps", "info", stamp, "-v"], gateway_url=_short_password_gw(password))

    assert result.exit_code == 1
    assert f"Failed to get stamp {stamp}" in result.output, result.output
    assert "rejected credential … for this request" in result.output
    assert f"user:{password}" not in result.output


@pytest.mark.parametrize("password", LONG_PASSWORDS)
def test_a_long_password_does_not_change_a_reference(requests_mock, tmp_path, password):
    reference = (password * 8)[:64]
    requests_mock.get(_any_gateway_request(), status_code=500, json=_stand_alone_echo(password))

    result = _invoke(["download", reference, "--output-dir", str(tmp_path)], gateway_url=_short_password_gw(password))

    assert result.exit_code == 1
    assert f"Failed to download {reference}" in result.output, result.output
    assert "rejected credential … for this request" in result.output


@pytest.mark.parametrize("password", LONG_PASSWORDS)
def test_a_long_password_that_stands_alone_is_hidden(password):
    gw = _short_password_gw(password)

    assert redact_gateway_text(f"pw {password}. and user:{password}@x", gw) == "pw …. and …@x"


def test_nul_characters_in_a_gateway_message_do_not_break_the_redaction(requests_mock):
    message = "bad \u0000999\u0000 and \u00000\u0000 at /prefix/x?key=abc"
    requests_mock.get(_any_gateway_request(), status_code=500,
                      json={"detail": {"code": "INTERNAL", "message": message}})

    result = _invoke(["wallet", "-v"], gateway_url=SECRET_GW)

    assert result.exit_code == 1
    assert "list index out of range" not in result.output, result.output
    assert "HTTP 500 INTERNAL: bad" in result.output
    _assert_no_leak(result.output)


def test_a_marker_in_the_text_cannot_bring_back_a_set_aside_url():
    text = "a \x000\x00 b https://gw.example.org/x \x001\x00"

    assert redact_gateway_text(text, SECRET_GW) == "a \x000\x00 b https://gw.example.org/… \x001\x00"


# --- Review round 6: the receipt parse error, falsy gateway fields --------------------

def test_a_malformed_receipt_that_echoes_the_path_is_redacted_in_the_debug_line(mocker, capsys):
    import base64

    gw = "https://gw.example.org/prefixseg/api?key=abc123"
    # success must be a bool: the validation error repeats the value it got
    receipt = {"success": "/prefixseg/api?key=abc123", "errorReason": None}
    response = mocker.MagicMock(headers={"x-payment-response": base64.b64encode(json.dumps(receipt).encode())})

    assert GatewayClient(base_url=gw)._parse_payment_response(response, verbose=True) is None

    printed = capsys.readouterr().out
    assert "DEBUG: Failed to parse x-payment-response:" in printed
    assert "prefixseg" not in printed and "key=abc123" not in printed, printed


FALSY_VALUES = [[], {}, 0, False]


@pytest.mark.parametrize("value", FALSY_VALUES, ids=repr)
def test_a_falsy_gateway_reason_gives_the_fallback_text(mocker, value):
    from swarm_provenance_cli.exceptions import PaymentRejectedError

    response = mocker.MagicMock(status_code=402, headers={})
    response.json.return_value = {"message": value, "error": value}

    with pytest.raises(PaymentRejectedError) as exc_info:
        GatewayClient(base_url="https://provenance-gateway.datafund.io")._raise_for_paid_failure(
            response, {"idempotency_key": "k"})

    assert str(exc_info.value).endswith(": no reason given"), str(exc_info.value)


@pytest.mark.parametrize("value", FALSY_VALUES, ids=repr)
def test_a_falsy_pending_message_gives_the_fallback_text(value):
    from swarm_provenance_cli.exceptions import StampPurchasePendingError

    response = requests.Response()
    response.status_code = 202
    response._content = json.dumps({"code": "PURCHASE_PENDING", "message": value}).encode()

    with pytest.raises(StampPurchasePendingError) as exc_info:
        GatewayClient(base_url="https://provenance-gateway.datafund.io")._raise_purchase_pending(response)

    assert str(exc_info.value).startswith("Payment received, but the stamp purchase is not confirmed yet.")


# --- Final review: characters that end a URL inside a secret, a path of only "/" ----

QUOTE_GW = "http://user:pa'ss9wd@127.0.0.1:18999/pre'fix9seg/k3ysegment?key=abc123"
QUOTE_LEAKS = ("user:", "pa'ss", "ss9wd", "pre'fix", "fix9seg", "k3ysegment", "key=abc123", "abc123")


def _assert_no_quote_leak(output):
    for leaked in QUOTE_LEAKS:
        assert leaked not in output, f"{leaked!r} printed:\n{output}"


def _echo_request_url(status):
    def answer(request, context):
        context.status_code = status
        return {"detail": {"code": "NOT_FOUND" if status == 404 else "INTERNAL",
                           "message": f"no route for {request.url} (path {request.path_url})"}}
    return answer


@pytest.mark.parametrize("status", [404, 500])
@pytest.mark.parametrize("args", [["wallet", "-v"], ["stamps", "list", "-v"]], ids=["wallet", "stamps list"])
def test_an_apostrophe_in_the_password_or_path_does_not_split_the_secret(requests_mock, args, status):
    requests_mock.get(_any_gateway_request("127.0.0.1"), json=_echo_request_url(status))

    result = _invoke(args, gateway_url=QUOTE_GW)

    assert result.exit_code == 1
    assert "URL: GET http://127.0.0.1:18999/…" in result.output, result.output
    assert "no route for" in result.output
    _assert_no_quote_leak(result.output)


def test_an_apostrophe_in_the_secret_does_not_split_a_connection_error(requests_mock):
    requests_mock.get(_any_gateway_request("127.0.0.1"), exc=requests.exceptions.ConnectionError(
        "HTTPConnectionPool(host='127.0.0.1', port=18999): Max retries exceeded with url "
        "http://user:pa'ss9wd@127.0.0.1:18999/pre'fix9seg/api/v1/wallet?key=abc123"))

    result = _invoke(["wallet", "-v"], gateway_url=QUOTE_GW)

    assert result.exit_code == 1
    assert "host='127.0.0.1', port=18999" in result.output, result.output
    _assert_no_quote_leak(result.output)


@pytest.mark.parametrize("stop", ["'", '"', "<", ">", "`", " "], ids=["apostrophe", "quote", "lt", "gt", "backtick",
                                                                    "space"])
@pytest.mark.parametrize("template", [
    "GET {url}/api/v1/x",
    "url {url}/api failed",
    "<a href='{url}'>",
    "{url}",
    "path /{seg}/api and password {pw}",
])
def test_a_character_that_ends_a_url_cannot_split_a_gateway_secret(stop, template):
    password = f"pa{stop}ss9wd"
    segment = f"pre{stop}fix9seg"
    gw = f"http://user:{password}@127.0.0.1:18999/{segment}/k3ysegment?key=abc123"
    text = template.format(url=f"http://user:{password}@127.0.0.1:18999/{segment}", seg=segment, pw=password)

    redacted = redact_gateway_text(text, gw)

    for leaked in ("ss9wd", "fix9seg", f"pa{stop}ss", f"pre{stop}fix"):
        assert leaked not in redacted, redacted


@pytest.mark.parametrize("url", ["http://host//", "http://host///", "https://gw.example.org//"])
def test_a_path_of_only_slashes_has_nothing_to_hide(url):
    assert redact_gateway_url(url) == url
    text = f"500 Server Error for url: {url}api/v1/x"
    assert redact_gateway_text(text, url) == text


def test_a_gateway_url_with_a_path_of_only_slashes_prints_unchanged(requests_mock):
    requests_mock.get(_any_gateway_request("gw.example.org"), status_code=500, text="Internal Server Error")

    result = _invoke(["wallet", "-v"], gateway_url="https://gw.example.org//")

    assert "Getting wallet info from https://gw.example.org//..." in result.output, result.output
    assert "…" not in result.output


@pytest.mark.parametrize("stop", ["'", '"', "<", ">"], ids=["apostrophe", "quote", "lt", "gt"])
def test_a_secret_already_split_by_redact_urls_loses_its_tail(stop):
    """The CLI runs redact_urls before the gateway redaction in some places (_gw_err(redact_urls(...)))."""
    from swarm_provenance_cli.chain.redact import redact_urls

    gw = f"http://user:pa{stop}ss9wd@127.0.0.1:18999/pre{stop}fix9seg/k3ysegment"
    text = redact_urls(f"failed: http://user:pa{stop}ss9wd@127.0.0.1:18999/pre{stop}fix9seg/api/v1/x")

    redacted = redact_gateway_text(text, gw)

    assert "ss9wd" not in redacted and "fix9seg" not in redacted, redacted


@pytest.mark.parametrize("output_json", [False, True], ids=["text", "json"])
def test_an_apostrophe_secret_in_an_upload_collection_error_is_hidden(mocker, tmp_path, output_json):
    client = mocker.MagicMock()
    client.purchase_stamp.side_effect = RuntimeError(
        "failed at http://user:pa'ss9wd@127.0.0.1:18999/pre'fix9seg/api/v1/stamps/")
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)

    result = _invoke(["upload-collection", str(_collection_dir(tmp_path))] + (["--json"] if output_json else []),
                     gateway_url=QUOTE_GW)

    assert result.exit_code == 1
    assert "Failed acquiring stamp:" in result.output, result.output
    _assert_no_quote_leak(result.output)


# --- Review round 8: backslashes in the gateway URL, validation errors -----------------

# The user name alone is not secret (only user:password and user@ are hidden):
# with a backslash in the user info, requests reads the user name as the host
BACKSLASH_SECRET = ("us3r:", "Secr3tPw99", "k3yKEY12345")


def _backslash_url(host, userinfo="us3r:Secr3tPw99"):
    return f"http://{userinfo}@{host}/k3yKEY12345"


@pytest.mark.parametrize("url, host", [
    (_backslash_url(r"gw.example.invalid\data"), r"http://gw.example.invalid\data"),
    (_backslash_url("127.0.0.1\\" + "api:18999"), "http://127.0.0.1\\" + "api:18999"),
    (_backslash_url(r"gw\g<0>x.invalid"), r"http://gw\g<0>x.invalid"),
    (_backslash_url(r"gw\1x.invalid"), r"http://gw\1x.invalid"),
    (_backslash_url("gw.example.invalid", r"us3r\d:Secr3tPw99\g<0>"), "http://gw.example.invalid"),
    (_backslash_url("gw.example.invalid", r"us3r\1:Secr3tPw99\a"), "http://gw.example.invalid"),
], ids=["host-d", "host-a", "host-g0", "host-1", "userinfo-d-g0", "userinfo-1-a"])
class TestBackslashesInTheGatewayUrl:
    def test_the_text_redaction(self, url, host):
        text = f"GET {url}/api/v1/wallet failed; again {url} and {url.rsplit('/', 1)[0]}/api"

        redacted = redact_gateway_text(text, url)

        assert host + "/…" in redacted, redacted
        assert "\x07" not in redacted
        for leaked in BACKSLASH_SECRET:
            assert leaked not in redacted, redacted

    def test_the_real_cli(self, requests_mock, url, host):
        requests_mock.get(re.compile(r".*"), status_code=500, text="Internal Server Error")

        result = _invoke(["wallet", "-v"], gateway_url=url)

        assert not isinstance(result.exception, re.error), result.exception
        assert "bad escape" not in result.output and "Traceback" not in result.output, result.output
        assert "\x07" not in result.output
        assert f"Getting wallet info from {host}/…" in result.output, result.output
        for leaked in BACKSLASH_SECRET:
            assert leaked not in result.output, result.output


VALIDATION_SEGMENT = "tEnantXSeg9xyabcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZY12345"
VALIDATION_GW = f"https://gw.example.org/{VALIDATION_SEGMENT}/k3yKEY12345"


def test_a_validation_error_does_not_show_the_ends_of_a_secret_segment(requests_mock):
    def echo(request, context):
        context.status_code = 200
        return {"walletAddress": [request.path_url], "bzzBalance": "1"}
    requests_mock.get(_any_gateway_request(), json=echo)

    result = _invoke(["wallet", "-v"], gateway_url=VALIDATION_GW)

    assert result.exit_code == 1
    assert "WalletResponse fails validation: walletAddress (string_type)" in result.output, result.output
    for leaked in ("tEnantXSeg9", "Y12345", VALIDATION_SEGMENT, "k3yKEY12345"):
        assert leaked not in result.output, result.output


def test_a_validation_error_in_the_verbose_traceback_shows_no_values(capsys, mocker):
    from swarm_provenance_cli import cli
    from swarm_provenance_cli.models import WalletResponse

    mocker.patch.dict(cli._backend_config, {"gateway_url": VALIDATION_GW})
    try:
        WalletResponse.model_validate({"walletAddress": [f"/{VALIDATION_SEGMENT}/api/v1/wallet"]})
    except Exception as e:
        cli._print_chain_traceback(e, verbose=True)

    printed = capsys.readouterr().err
    assert "WalletResponse fails validation: walletAddress (string_type)" in printed, printed
    for leaked in ("tEnantXSeg9", "Y12345"):
        assert leaked not in printed, printed


def test_a_validation_error_prints_as_before_for_a_normal_gateway_url(requests_mock):
    requests_mock.get(_any_gateway_request(), json={"walletAddress": ["/abc/api/v1/wallet"], "bzzBalance": "1"})

    result = _invoke(["wallet", "-v"], gateway_url="https://gw.example.org")

    assert result.exit_code == 1
    assert "input_value=['/abc/api/v1/wallet']" in result.output, result.output


# --- Narrow final review: a validation error inside another error's message ----------

PR_GW = "https://gw.example.org/tenantSECRETseg9876/keyKEY12345"
PR_LEAKS = ("tenantSECRET", "SECRETseg", "seg9876", "keyKEY", "EY12345", "KEY12345")
PR_OFFER = {"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000",
            "resource": "https://gw.example.org/tenantSECRETseg9876/api/v1/stamps/" + "x" * 40,
            "description": "Stamp purchase", "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678",
            "maxTimeoutSeconds": 300, "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e"}


def _broken_402_body(missing):
    offer = {k: v for k, v in PR_OFFER.items() if k != missing}
    return {"x402Version": 1, "accepts": [offer], "error": "Payment required"}


def _assert_no_pr_leak(text):
    for leaked in PR_LEAKS:
        assert leaked not in text, f"{leaked!r} in:\n{text}"


@pytest.mark.parametrize("missing", ["scheme", "network", "payTo", "maxAmountRequired"])
def test_parse_payment_required_describes_a_broken_body_without_its_values(missing):
    from swarm_provenance_cli.core.x402_client import parse_payment_required
    from swarm_provenance_cli.exceptions import PaymentRequiredError

    with pytest.raises(PaymentRequiredError) as exc_info:
        parse_payment_required(_broken_402_body(missing), gateway_url=PR_GW)

    message = str(exc_info.value)
    assert message.startswith("Failed to parse 402 response: fails validation:"), message
    assert missing in message
    _assert_no_pr_leak(message)


@pytest.mark.parametrize("missing", ["scheme", "payTo"])
def test_parse_payment_required_is_unchanged_for_a_normal_gateway_url(missing):
    from swarm_provenance_cli.core.x402_client import parse_payment_required
    from swarm_provenance_cli.exceptions import PaymentRequiredError

    for gateway_url in (None, "https://provenance-gateway.datafund.io"):
        with pytest.raises(PaymentRequiredError) as exc_info:
            parse_payment_required(_broken_402_body(missing), gateway_url=gateway_url)
        assert "validation error for X402PaymentRequirements" in str(exc_info.value)
        assert "input_value=" in str(exc_info.value)


def _x402_stub(mocker):
    from swarm_provenance_cli.core.x402_client import parse_payment_required

    stub = mocker.MagicMock()
    # The real parser; signing is never reached, so no key is needed
    stub.parse_402_response.side_effect = (
        lambda body, headers=None, gateway_url=None: parse_payment_required(body, headers, gateway_url=gateway_url))
    stub.sign_payment.side_effect = AssertionError("must not sign")
    return stub


def test_purchase_stamp_with_a_broken_402_body_does_not_show_the_secret(requests_mock, mocker):
    from swarm_provenance_cli.exceptions import PaymentRequiredError

    requests_mock.post(_any_gateway_request(), status_code=402, json=_broken_402_body("payTo"))
    client = GatewayClient(base_url=PR_GW, x402_enabled=True, x402_auto_pay=False)
    mocker.patch.object(client, "_get_x402_client", return_value=_x402_stub(mocker))

    with pytest.raises(PaymentRequiredError) as exc_info:
        client.purchase_stamp(verbose=True)

    assert "fails validation" in str(exc_info.value)
    _assert_no_pr_leak(str(exc_info.value))


@pytest.mark.parametrize("args", [
    ["upload-collection", None],
    ["upload-collection", None, "--json"],
    ["stamps", "extend", STAMP, "--duration-hours", "24"],
], ids=["upload-collection", "upload-collection --json", "stamps extend"])
def test_the_cli_does_not_show_the_secret_of_a_broken_402_body(requests_mock, mocker, tmp_path, args):
    requests_mock.register_uri(requests_mock_module.ANY, _any_gateway_request(), status_code=402,
                               json=_broken_402_body("payTo"))
    mocker.patch.object(GatewayClient, "_get_x402_client", return_value=_x402_stub(mocker))
    argv = [str(_collection_dir(tmp_path)) if a is None else a for a in args]

    result = _invoke(argv, x402=True, gateway_url=PR_GW)

    assert result.exit_code == 1
    assert "fails validation" in result.output, result.output
    _assert_no_pr_leak(result.output)


def test_gateway_error_text_describes_a_wrapped_validation_error_without_values():
    from swarm_provenance_cli.core.gateway_client import gateway_error_text
    from swarm_provenance_cli.models import X402PaymentRequirements

    try:
        try:
            X402PaymentRequirements.model_validate(_broken_402_body("payTo"))
        except Exception as cause:
            raise RuntimeError(f"Wrapped: {cause}") from cause
    except RuntimeError as e:
        wrapped = e

    shown = gateway_error_text(wrapped, PR_GW)
    assert shown.startswith("Wrapped: X402PaymentRequirements fails validation:"), shown
    _assert_no_pr_leak(shown)
    # Through __context__ too, and unchanged for a normal gateway URL
    try:
        try:
            X402PaymentRequirements.model_validate(_broken_402_body("payTo"))
        except Exception as cause:
            raise RuntimeError(f"Implicit: {cause}")
    except RuntimeError as e:
        implicit = e
    _assert_no_pr_leak(gateway_error_text(implicit, PR_GW))
    assert gateway_error_text(wrapped, "https://provenance-gateway.datafund.io") == str(wrapped)
