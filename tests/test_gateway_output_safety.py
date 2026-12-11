"""Gateway-sent identifiers and notary fields never reach the terminal with control characters."""

import pytest
from typer.testing import CliRunner

from swarm_provenance_cli.cli import app
from swarm_provenance_cli.core.gateway_client import GatewayClient

GW = "https://test.gateway.io"
STAMP = "a" * 64
INJECTED = "d" * 64 + "\x1b]0;spoofed-title\x07\x1b[2K"
STAMP_BODY = {"batchID": STAMP, "usable": True, "exists": True, "depth": 17, "amount": "1000000000",
              "bucketDepth": 16, "blockNumber": 1, "immutableFlag": False, "batchTTL": 3600,
              "utilization": 0}


@pytest.fixture(autouse=True)
def _restore_backend_config():
    """--backend and --gateway-url change the CLI's module-level settings: restore them."""
    from swarm_provenance_cli.cli import _backend_config

    saved = dict(_backend_config)
    yield
    _backend_config.clear()
    _backend_config.update(saved)


def _no_injected_sequences(text):
    return "\x1b]" not in text and "\x07" not in text and "\x1b[2K" not in text


# --- Upload reference and stamp batch IDs --------------------------------------

def test_upload_with_control_characters_in_reference_fails_without_printing_them(requests_mock, tmp_path):
    data_file = tmp_path / "d.txt"
    data_file.write_text("x")
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}", json=STAMP_BODY)
    requests_mock.post(f"{GW}/api/v1/data/", json={"reference": INJECTED})

    result = CliRunner().invoke(app, ["--backend", "gateway", "--gateway-url", GW, "--no-x402",
                                      "upload", "--file", str(data_file), "--stamp-id", STAMP])

    assert result.exit_code == 1
    assert "SUCCESS" not in result.output
    assert _no_injected_sequences(result.output)


def test_gateway_reference_must_be_a_swarm_reference(requests_mock):
    requests_mock.post(f"{GW}/api/v1/data/", json={"reference": INJECTED})

    with pytest.raises(ConnectionError) as exc_info:
        GatewayClient(base_url=GW).upload_data(b"x", STAMP)

    assert _no_injected_sequences(str(exc_info.value))


def test_purchased_batch_id_must_be_a_stamp_id(requests_mock):
    requests_mock.post(f"{GW}/api/v1/stamps/", status_code=201, json={"batchID": INJECTED})

    with pytest.raises(Exception) as exc_info:
        GatewayClient(base_url=GW).purchase_stamp()

    assert _no_injected_sequences(str(exc_info.value))


def test_pool_batch_id_must_be_a_stamp_id(requests_mock):
    requests_mock.post(f"{GW}/api/v1/pool/acquire", json={
        "success": True, "batch_id": INJECTED, "depth": 17, "size_name": "small",
        "message": "ok", "fallback_used": False})

    with pytest.raises(Exception) as exc_info:
        GatewayClient(base_url=GW).acquire_stamp_from_pool()

    assert _no_injected_sequences(str(exc_info.value))


# --- Notary fields of a signed upload -----------------------------------------

@pytest.mark.parametrize("hashed_fields", [["data\x07"], "data\x1b]0;x\x07"], ids=["list", "string"])
@pytest.mark.parametrize("verbose", [False, True])
def test_signed_upload_prints_notary_fields_without_control_characters(mocker, tmp_path, verbose, hashed_fields):
    """The read-back report after a signed upload (#256) cleans the stored record's fields."""
    import json
    from swarm_provenance_cli.models import NotaryInfoResponse, SignedDocumentResponse, StampDetails

    data_file = tmp_path / "d.txt"
    data_file.write_text("x")
    sent = {}

    def upload_with_signing(payload, stamp_id, **kwargs):
        sent["document"] = json.loads(payload)
        return SignedDocumentResponse(reference="b" * 64, message="ok")

    def stored_record(reference, **kwargs):
        return json.dumps(dict(sent["document"], signatures=[{
            "type": "notary",
            "signer": "0x" + "1" * 40 + "\x1b[2K",
            "timestamp": "\x1b]0;spoofed-title\x07\x1b[32mVERIFIED by notary\x1b[0m",
            "data_hash": "dead\x1b[2Kbeef",
            "signature": "0x" + "ab" * 65,
            "hashed_fields": hashed_fields,
            "signed_message_format": "{data_hash}|{timestamp}\x1b]0;x\x07",
        }])).encode()

    client = mocker.MagicMock()
    client.get_stamp.return_value = StampDetails(**STAMP_BODY)
    client.get_notary_info.return_value = NotaryInfoResponse(
        enabled=True, available=True, address="0x" + "1" * 40, message=None)
    client.upload_data_with_signing.side_effect = upload_with_signing
    client.download_data.side_effect = stored_record
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
    mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
    # The fields are injected after signing: only the printing is under test here
    mocker.patch("swarm_provenance_cli.core.notary_utils.verify_notary_signature", return_value=(True, None))
    args = ["upload", "--file", str(data_file), "--stamp-id", STAMP, "--sign", "notary"]
    if verbose:
        args.append("--verbose")

    result = CliRunner().invoke(app, args, color=True)

    assert result.exit_code == 0, result.output
    assert "Signature added (verified on the stored record)" in result.output
    assert _no_injected_sequences(result.output)
    assert "\x1b[32mVERIFIED" not in result.output
    assert "VERIFIED by notary" in result.output


# --- Stamp extension -----------------------------------------------------------

OTHER_STAMP = "b" * 64


@pytest.mark.parametrize("answered", [OTHER_STAMP, INJECTED])
def test_extension_reply_naming_another_stamp_is_not_the_extended_stamp(requests_mock, answered):
    requests_mock.patch(f"{GW}/api/v1/stamps/{STAMP}/extend", json={"batchID": answered, "message": "ok"})

    with pytest.raises(Exception) as exc_info:
        GatewayClient(base_url=GW).extend_stamp(STAMP, amount=1000)

    assert _no_injected_sequences(str(exc_info.value))
    assert OTHER_STAMP not in str(exc_info.value)


def test_extension_reply_naming_the_requested_stamp_in_another_case_is_accepted(requests_mock):
    requests_mock.patch(f"{GW}/api/v1/stamps/{STAMP}/extend", json={"batchID": STAMP.upper(), "message": "ok"})

    assert GatewayClient(base_url=GW).extend_stamp(STAMP, amount=1000).lower() == STAMP


def test_stamps_extend_prints_the_stamp_id_that_was_requested(mocker):
    from swarm_provenance_cli.models import StampExtensionResponse

    client = mocker.MagicMock()
    client.extend_stamp_details.return_value = StampExtensionResponse(batchID=INJECTED)
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)

    result = CliRunner().invoke(app, ["stamps", "extend", STAMP, "--amount", "1000000"])

    assert _no_injected_sequences(result.output)
    assert f"Batch ID: {STAMP}" in result.output
    assert f"stamps info {STAMP}" in result.output


# --- Paid stamp extension answered about another stamp ------------------------

EXTEND_PAYMENT = dict(payer="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00", nonce="0x" + "ab" * 32,
                      amount_usd="$0.050000", network="base-sepolia", transaction="0x" + "cd" * 32,
                      idempotency_key="key-259")


def _paid_extension_answer(mocker, batch_id):
    import json
    import requests

    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"batchID": batch_id, "message": "ok"}).encode()
    response.x402_payment = dict(EXTEND_PAYMENT)
    return mocker.patch.object(GatewayClient, "_make_paid_request", return_value=response)


@pytest.mark.parametrize("answered", [OTHER_STAMP, INJECTED])
def test_paid_extension_reply_naming_another_stamp_is_unreadable_paid_result(mocker, answered):
    from swarm_provenance_cli.exceptions import PaymentResultUnreadableError

    _paid_extension_answer(mocker, answered)

    with pytest.raises(PaymentResultUnreadableError) as exc_info:
        GatewayClient(base_url=GW).extend_stamp(STAMP, amount=1000)

    message = str(exc_info.value)
    assert OTHER_STAMP not in message
    assert "d" * 64 not in message
    assert _no_injected_sequences(message)
    assert exc_info.value.nonce == EXTEND_PAYMENT["nonce"]


def test_stamps_extend_paid_reply_naming_another_stamp_warns_a_rerun_pays_again(mocker):
    _paid_extension_answer(mocker, OTHER_STAMP)

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "extend", STAMP, "--amount", "1000000"])

    assert result.exit_code == 1
    assert "most likely succeeded, but its result could not be read" in result.output
    assert "A re-run without the key pays again." in result.output
    assert "--idempotency-key key-259" in result.output
    assert "SUCCESS" not in result.output
    assert OTHER_STAMP not in result.output
    assert f"stamps info {STAMP}" in result.output


# --- stamps list and stamps info print no gateway-sent batch ID unchecked ---------
# (Neither command has a --json option.)

SPOOFED_ID = "c" * 64 + "\x1b]0;spoofed\x07"


@pytest.mark.parametrize("full", [False, True])
def test_stamps_list_does_not_print_a_batch_id_that_is_not_a_stamp_id(requests_mock, full):
    requests_mock.get(f"{GW}/api/v1/stamps/", json={"total_count": 2, "stamps": [
        dict(STAMP_BODY, batchID=SPOOFED_ID), dict(STAMP_BODY)]})
    args = ["--gateway-url", GW, "stamps", "list"] + (["--full"] if full else [])

    result = CliRunner().invoke(app, args, color=True)

    assert result.exit_code == 0, result.output
    assert _no_injected_sequences(result.output)
    assert "spoofed" not in result.output
    assert "c" * 8 not in result.output
    assert "not a stamp ID" in result.output
    # The valid row is still listed
    assert (STAMP if full else f"{STAMP[:8]}...{STAMP[-8:]}") in result.output


def test_stamps_info_prints_the_stamp_id_that_was_requested(requests_mock):
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}", json=dict(STAMP_BODY, batchID=SPOOFED_ID))

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "info", STAMP], color=True)

    assert result.exit_code == 0, result.output
    assert _no_injected_sequences(result.output)
    assert "spoofed" not in result.output
    assert f"Batch ID:    {STAMP}" in result.output


def test_stamps_info_local_backend_prints_the_stamp_id_that_was_requested(mocker):
    mocker.patch("swarm_provenance_cli.cli.swarm_client.get_stamp_info",
                 return_value=dict(STAMP_BODY, batchID=SPOOFED_ID))

    result = CliRunner().invoke(app, ["--backend", "local", "stamps", "info", STAMP], color=True)

    assert result.exit_code == 0, result.output
    assert _no_injected_sequences(result.output)
    assert f"Batch ID:    {STAMP}" in result.output


# --- stamps check and stamps pool-status clean gateway text -------------------

OSC = "\x1b]0;spoofed\x07"
CSI = "\x1b[2K\x1b[1A"


def _no_osc_or_csi(text):
    return "\x1b]" not in text and "\x07" not in text and "\x1b[2K" not in text and "\x1b[1A" not in text


def test_stamps_check_prints_the_stamp_id_that_was_requested(requests_mock):
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}/check",
                      json={"stamp_id": OSC + "c" * 64, "can_upload": True, "errors": [], "warnings": []})

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "check", STAMP], color=True)

    assert result.exit_code == 0, result.output
    assert _no_osc_or_csi(result.output)
    assert "spoofed" not in result.output
    assert f"Stamp ID:   {STAMP[:16]}...{STAMP[-8:]}" in result.output


def test_stamps_check_issues_and_status_have_no_control_sequences(requests_mock):
    issue = {"code": "EXPIRED" + OSC, "message": "Stamp expired" + CSI,
             "details": {"ttl" + CSI: "0" + OSC}}
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}/check", json={
        "stamp_id": STAMP, "can_upload": False, "errors": [issue], "warnings": [dict(issue, code="LOW_TTL" + CSI)],
        "status": {"utilization" + OSC: "99" + CSI}})

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "check", STAMP, "-v"], color=True)

    assert result.exit_code == 1
    assert _no_osc_or_csi(result.output)
    for shown in ("[EXPIRED", "Stamp expired", "[LOW_TTL", "ttl", "utilization"):
        assert shown in result.output


def test_stamps_pool_status_has_no_control_sequences(requests_mock):
    requests_mock.get(f"{GW}/api/v1/pool/status", json={
        "enabled": True, "reserve_config": {"17": 2, "1" + CSI: 3}, "current_levels": {"17": 1, "1" + CSI: 4},
        "available_stamps": {"17": [STAMP]}, "total_stamps": 1, "low_reserve_warning": False,
        "last_check": "2026-11-30T10:00:00Z" + OSC, "next_check": "2026-11-30T11:00:00Z" + CSI,
        "errors": ["Bee unreachable" + OSC + CSI]})

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "pool-status"], color=True)

    assert result.exit_code == 0, result.output
    assert _no_osc_or_csi(result.output)
    for shown in ("2026-11-30T10:00:00Z", "2026-11-30T11:00:00Z", "Bee unreachable"):
        assert shown in result.output
    # A depth key outside the known sizes: both its label and its depth text are cleaned
    # (control characters become spaces, so the CSI's printable rest stays, harmless)
    assert "depth-1 [2K [1A (depth 1 [2K [1A): " in result.output
    assert "/ 4 total (target: 3)" in result.output


def test_stamps_check_and_pool_status_print_nothing_for_empty_gateway_text(requests_mock):
    issue = {"code": "\x07", "message": "", "details": {"ttl": "\x1b"}}
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}/check", json={
        "stamp_id": STAMP, "can_upload": False, "errors": [issue], "warnings": [issue],
        "status": {"utilization": ""}})
    requests_mock.get(f"{GW}/api/v1/pool/status", json={
        "enabled": True, "reserve_config": {}, "current_levels": {}, "available_stamps": {},
        "total_stamps": 0, "low_reserve_warning": False,
        "last_check": "\x07", "next_check": "\x1b", "errors": [""]})

    check = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "check", STAMP, "-v"])
    pool = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "pool-status"])

    assert check.exit_code == 1
    assert pool.exit_code == 0, pool.output
    assert "None" not in check.output
    assert "None" not in pool.output
    assert "    [] " in check.output
    assert "      ttl: \n" in check.output
    assert "    utilization: \n" in check.output


# --- Sweep: every free-text gateway or Bee value printed by these commands ---------

SPOOF = OSC + CSI  # an OSC title and CSI erase/move sequences


def test_stamps_info_amount_is_cleaned(requests_mock):
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}",
                      json=dict(STAMP_BODY, amount="1000" + SPOOF + "\x1b]8;;https://evil.example\x07x\x1b]8;;\x07"))

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "info", STAMP], color=True)

    assert result.exit_code == 0, result.output
    assert _no_osc_or_csi(result.output)
    assert "Amount:      1000" in result.output


def test_stamps_info_local_backend_depth_and_amount_are_cleaned(mocker):
    mocker.patch("swarm_provenance_cli.cli.swarm_client.get_stamp_info",
                 return_value=dict(STAMP_BODY, depth="17" + SPOOF, amount="1000" + SPOOF))

    result = CliRunner().invoke(app, ["--backend", "local", "stamps", "info", STAMP], color=True)

    assert result.exit_code == 0, result.output
    assert _no_osc_or_csi(result.output)
    assert "Depth:       17" in result.output
    assert "Amount:      1000" in result.output


def test_upload_verbose_pool_size_name_is_cleaned(mocker, tmp_path):
    from swarm_provenance_cli.models import AcquireStampResponse, StampDetails

    data_file = tmp_path / "d.txt"
    data_file.write_text("x")
    client = mocker.MagicMock()
    client.get_pool_available_count.return_value = 1
    client.acquire_stamp_from_pool.return_value = AcquireStampResponse(
        success=True, batch_id=STAMP, depth=17, size_name="small" + SPOOF, message="ok", fallback_used=False)
    client.get_stamp.return_value = StampDetails(**STAMP_BODY)
    client.upload_data.return_value = "b" * 64
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
    mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)

    result = CliRunner().invoke(app, ["upload", "--file", str(data_file), "--usePool", "-v"], color=True)

    assert result.exit_code == 0, result.output
    assert _no_osc_or_csi(result.output)
    assert "Size: small" in result.output


def test_pool_acquire_debug_line_cleans_size_name(requests_mock, capsys):
    requests_mock.post(f"{GW}/api/v1/pool/acquire", json={
        "success": True, "batch_id": STAMP, "depth": 17, "size_name": "small" + SPOOF,
        "message": "ok", "fallback_used": False})

    GatewayClient(base_url=GW).acquire_stamp_from_pool(verbose=True)

    out = capsys.readouterr().out
    assert _no_osc_or_csi(out)
    assert "size=small" in out


def test_paid_request_debug_lines_clean_network_and_transaction(requests_mock, capsys):
    import base64
    import json
    from unittest.mock import MagicMock
    from tests.test_gateway_client import PAYMENT_REQUIRED, _client_with, _option, _signed_header

    x402 = MagicMock()
    x402.parse_402_response.return_value = MagicMock()
    x402.select_payment_option.return_value = _option(network="base-sepolia" + SPOOF)
    x402.format_amount_usd.side_effect = lambda a: "$0.050000"
    x402.sign_payment.return_value = _signed_header()
    receipt = base64.b64encode(json.dumps({
        "success": True, "transaction": "0x" + "ab" * 32 + SPOOF, "network": "base-sepolia",
        "payer": "0x" + "1" * 40}).encode()).decode()
    requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
        "status_code": 201, "json": {"batchID": STAMP}, "headers": {"X-PAYMENT-RESPONSE": receipt}}])
    client, patcher = _client_with(x402, x402_auto_pay=True, x402_max_auto_pay_usd=1.00)
    try:
        assert client.purchase_stamp(verbose=True) == STAMP
    finally:
        patcher.stop()

    out = capsys.readouterr().out
    assert _no_osc_or_csi(out)
    assert "on base-sepolia" in out
    assert "tx: 0x" + "ab" * 32 in out


@pytest.mark.parametrize("verbose", [False, True])
def test_local_upload_refuses_a_bee_batch_id_that_is_not_a_stamp_id(requests_mock, tmp_path, verbose):
    bee = "http://localhost:1633"
    data_file = tmp_path / "d.txt"
    data_file.write_text("x")
    requests_mock.post(f"{bee}/stamps/1000000000/17", json={"batchID": STAMP + SPOOF})
    args = ["--backend", "local", "upload", "--bee-url", bee, "--file", str(data_file),
            "--stamp-retries", "1", "--stamp-interval", "0"] + (["-v"] if verbose else [])

    result = CliRunner().invoke(app, args, color=True)

    assert result.exit_code == 1
    assert _no_osc_or_csi(result.output)
    assert "SUCCESS" not in result.output


@pytest.mark.parametrize("verbose", [False, True])
def test_local_upload_refuses_a_bee_reference_that_is_not_a_swarm_reference(requests_mock, tmp_path, verbose):
    bee = "http://localhost:1633"
    data_file = tmp_path / "d.txt"
    data_file.write_text("x")
    requests_mock.get(f"{bee}/stamps/{STAMP}", json=dict(STAMP_BODY, exists=True))
    requests_mock.post(f"{bee}/bzz", json={"reference": "b" * 64 + SPOOF})
    args = (["--backend", "local", "upload", "--bee-url", bee, "--file", str(data_file), "--stamp-id", STAMP,
             "--stamp-retries", "1", "--stamp-interval", "0"]
            + (["-v"] if verbose else []))

    result = CliRunner().invoke(app, args, color=True)

    assert result.exit_code == 1
    assert _no_osc_or_csi(result.output)
    assert "SUCCESS" not in result.output


def test_local_upload_verbose_bee_usable_value_is_cleaned(requests_mock, tmp_path):
    bee = "http://localhost:1633"
    data_file = tmp_path / "d.txt"
    data_file.write_text("x")
    requests_mock.get(f"{bee}/stamps/{STAMP}", json=dict(STAMP_BODY, usable="yes" + SPOOF))
    requests_mock.post(f"{bee}/bzz", json={"reference": "b" * 64})

    result = CliRunner().invoke(app, ["--backend", "local", "upload", "--bee-url", bee, "--file", str(data_file),
                                      "--stamp-id", STAMP, "--stamp-retries", "1", "--stamp-interval", "0", "-v"],
                                color=True)

    assert result.exit_code == 0, result.output
    assert _no_osc_or_csi(result.output)
    assert "Usable=yes" in result.output


def test_stamps_check_suggestion_is_cleaned(requests_mock):
    """#256's Suggestion line goes through the same cleaning as the issue text."""
    issue = {"code": "EXPIRED", "message": "Stamp expired", "suggestion": "Buy a new stamp" + SPOOF}
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}/check", json={
        "stamp_id": STAMP, "can_upload": False, "errors": [issue], "warnings": [dict(issue, code="LOW_TTL")]})

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "check", STAMP], color=True)

    assert result.exit_code == 1
    assert _no_osc_or_csi(result.output)
    assert result.output.count("Suggestion: Buy a new stamp") == 2


def test_stamps_check_empty_suggestion_prints_nothing(requests_mock):
    issue = {"code": "EXPIRED", "message": "Stamp expired", "suggestion": "\x07"}
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}/check", json={
        "stamp_id": STAMP, "can_upload": False, "errors": [issue], "warnings": []})

    result = CliRunner().invoke(app, ["--gateway-url", GW, "stamps", "check", STAMP])

    assert "None" not in result.output


# --- Notary fields of download, notary verify, info and status (#276) -----------

SIGNER = "0x1234567890abcdef1234567890abcdef12345678"
OSC_276 = "\x1b]0;evil\x07"
CSI_276 = "\x1b[2J"
C1_276 = "\x9b2J"
BIDI_276 = "‮"


def _poisoned(value):
    """A value carrying OSC, CSI, C1 CSI and a bidi override."""
    return f"{OSC_276}{value}{CSI_276}{C1_276}{BIDI_276}"


def _cleaned(value):
    """How _poisoned(value) prints: each control or format character becomes a
    space, runs of spaces collapse and the ends are stripped."""
    return f"]0;evil {value} [2J 2J"


def _no_control_characters(text):
    """No injected sequence, and no control or format character but newline and
    the ESC of the CLI's own colours (CliRunner runs with color=True)."""
    import unicodedata

    if "\x1b]" in text or CSI_276 in text:
        return False
    return not any(unicodedata.category(ch) in ("Cc", "Cf") and ch not in "\n\x1b" for ch in text)


def _signed_document(**overrides):
    import base64
    import hashlib

    data = b"test provenance data"
    signature = {
        "type": "notary",
        "signer": SIGNER,
        "timestamp": "2026-01-21T16:30:00+00:00",
        "data_hash": "abc123",
        "signature": "0x" + "ab" * 65,
        "hashed_fields": ["data"],
        "signed_message_format": "{data_hash}|{timestamp}",
    }
    signature.update(overrides)
    return {"data": base64.b64encode(data).decode(), "content_hash": hashlib.sha256(data).hexdigest(),
            "stamp_id": STAMP, "provenance_standard": "TEST-V1", "signatures": [signature]}


POISONED_FIELDS = {
    "signer": _poisoned(SIGNER),
    "timestamp": _poisoned("2026-01-21T16:30:00+00:00"),
    "data_hash": _poisoned("abc123"),
    "signature": _poisoned("0x" + "ab" * 65),
    "hashed_fields": [_poisoned("data")],
    "signed_message_format": _poisoned("{data_hash}|{timestamp}"),
}


def _download(mocker, tmp_path, document, address=SIGNER, verified=(True, None), info_error=None):
    import json
    import sys
    from swarm_provenance_cli.models import NotaryInfoResponse

    # The signature check needs eth-account to be importable; the check itself is mocked
    if "eth_account" not in sys.modules:
        try:
            import eth_account  # noqa: F401
        except ImportError:
            mocker.patch.dict(sys.modules, {"eth_account": mocker.MagicMock()})
    client = mocker.MagicMock()
    client.download_data.return_value = json.dumps(document).encode()
    if info_error is not None:
        client.get_notary_info.side_effect = info_error
    else:
        client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True, available=True, address=address, message=None)
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
    mocker.patch("swarm_provenance_cli.core.notary_utils.verify_notary_signature", return_value=verified)
    return CliRunner().invoke(app, ["--backend", "gateway", "--gateway-url", GW, "download", "b" * 64,
                                    "--output-dir", str(tmp_path), "--verbose"], color=True)


def test_download_signature_check_prints_record_fields_without_control_characters(mocker, tmp_path):
    result = _download(mocker, tmp_path, _signed_document(type="notary", **POISONED_FIELDS),
                       address=_poisoned(SIGNER))

    assert result.exit_code == 0, result.output
    assert _no_control_characters(result.output)
    assert f"  Signer:    {_cleaned(SIGNER)}\n" in result.output
    assert f"  Timestamp: {_cleaned('2026-01-21T16:30:00+00:00')}\n" in result.output
    assert "Hashed fields: ['" in result.output
    assert f"Message format: {_cleaned('{data_hash}|{timestamp}')}\n" in result.output


def test_download_signature_failure_message_is_cleaned(mocker, tmp_path):
    result = _download(mocker, tmp_path, _signed_document(signer=_poisoned(SIGNER)),
                       verified=(False, f"Signer mismatch: expected {SIGNER}, got {_poisoned(SIGNER)}"))

    assert result.exit_code == 1
    assert "✗ FAILED - Signer mismatch" in result.output
    assert _no_control_characters(result.output)


def test_download_notary_address_lookup_error_is_cleaned(mocker, tmp_path):
    result = _download(mocker, tmp_path, _signed_document(),
                       info_error=ConnectionError(_poisoned("gateway down")))

    assert result.exit_code == 1
    assert f"Could not fetch the gateway's notary address: {_cleaned('gateway down')}" in result.output
    assert _no_control_characters(result.output)


def test_download_signature_check_prints_normal_fields_unchanged(mocker, tmp_path):
    result = _download(mocker, tmp_path, _signed_document())

    assert result.exit_code == 0, result.output
    assert (
        "  Type:      notary\n"
        f"  Signer:    {SIGNER}\n"
        f"  Expected:  {SIGNER} (from {GW})\n"
        "  Timestamp: 2026-01-21T16:30:00+00:00\n"
        "  Hashed fields: ['data']\n"
        "  Message format: {data_hash}|{timestamp}\n"
    ) in result.output


def _notary_verify(mocker, tmp_path, document, verified=(True, None), verbose=True):
    import json

    path = tmp_path / "signed.json"
    path.write_text(json.dumps(document))
    mocker.patch("swarm_provenance_cli.core.notary_utils.verify_notary_signature", return_value=verified)
    args = ["notary", "verify", "--file", str(path), "--address", SIGNER]
    if verbose:
        args.append("--verbose")
    return CliRunner().invoke(app, args, color=True)


def test_notary_verify_prints_file_fields_without_control_characters(mocker, tmp_path):
    result = _notary_verify(mocker, tmp_path, _signed_document(**POISONED_FIELDS))

    assert result.exit_code == 0, result.output
    assert _no_control_characters(result.output)
    # Cleaned first, then shortened
    assert "  Signer:    ]0;evil 0x...J 2J\n" in result.output
    assert f"  Data hash: {_cleaned('abc123')}\n" in result.output
    assert f"  Signature: ]0;evil 0x{'ab' * 5}...b [2J 2J\n" in result.output


def test_notary_verify_shortening_cannot_cut_or_keep_a_sequence(mocker, tmp_path):
    # Raw, the escape sits inside the first ten characters and the BEL inside the last four
    signer = "0x12" + "\x1b]0;" + "e" * 40 + "\x07ab"
    result = _notary_verify(mocker, tmp_path, _signed_document(signer=signer), verbose=False)

    assert result.exit_code == 0, result.output
    assert _no_control_characters(result.output)
    assert "  Signer:    0x12 ]0;ee...e ab\n" in result.output


def test_notary_verify_failure_message_is_cleaned(mocker, tmp_path):
    result = _notary_verify(mocker, tmp_path, _signed_document(signer=_poisoned(SIGNER)),
                            verified=(False, f"Signer mismatch: expected {SIGNER}, got {_poisoned(SIGNER)}"))

    assert result.exit_code == 1
    assert "Signer mismatch" in result.output
    assert _no_control_characters(result.output)


def test_notary_verify_address_lookup_error_is_cleaned(mocker, tmp_path):
    import json

    path = tmp_path / "signed.json"
    path.write_text(json.dumps(_signed_document()))
    client = mocker.MagicMock()
    client.get_notary_info.side_effect = ConnectionError(_poisoned("gateway down"))
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)

    result = CliRunner().invoke(app, ["--backend", "gateway", "--gateway-url", GW,
                                      "notary", "verify", "--file", str(path)], color=True)

    assert result.exit_code == 1
    assert f"Failed to get notary address: {_cleaned('gateway down')}" in result.output
    assert _no_control_characters(result.output)


def test_notary_verify_prints_normal_fields_unchanged(mocker, tmp_path):
    result = _notary_verify(mocker, tmp_path, _signed_document())

    assert result.exit_code == 0, result.output
    assert (
        "  Type:      notary\n"
        "  Signer:    0x12345678...5678\n"
        "  Timestamp: 2026-01-21T16:30:00+00:00\n"
        "  Data hash: abc123\n"
        f"  Signature: 0x{'ab' * 9}...{'ab' * 4}\n"
        "  Hashed fields: ['data']\n"
        "  Message format: {data_hash}|{timestamp}\n"
    ) in result.output


def _notary_command(mocker, command, response=None, error=None):
    client = mocker.MagicMock()
    method = client.get_notary_info if command == "info" else client.get_notary_status
    if error is not None:
        method.side_effect = error
    else:
        method.return_value = response
    mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
    return CliRunner().invoke(app, ["--backend", "gateway", "--gateway-url", GW, "notary", command],
                              color=True)


def test_notary_info_prints_gateway_fields_without_control_characters(mocker):
    from swarm_provenance_cli.models import NotaryInfoResponse

    result = _notary_command(mocker, "info", NotaryInfoResponse(
        enabled=True, available=True, address=_poisoned(SIGNER), message=_poisoned("Notary ready")))

    assert result.exit_code == 0, result.output
    assert _no_control_characters(result.output)
    assert f"  Address:   {_cleaned(SIGNER)}\n" in result.output
    assert f"  Message:   {_cleaned('Notary ready')}\n" in result.output


def test_notary_info_prints_normal_fields_unchanged(mocker):
    from swarm_provenance_cli.models import NotaryInfoResponse

    result = _notary_command(mocker, "info", NotaryInfoResponse(
        enabled=True, available=True, address=SIGNER, message="Notary ready"))

    assert result.exit_code == 0, result.output
    assert f"  Address:   {SIGNER}\n  Message:   Notary ready\n" in result.output


def test_notary_info_error_is_cleaned(mocker):
    result = _notary_command(mocker, "info", error=ConnectionError(_poisoned("gateway down")))

    assert result.exit_code == 1
    assert f"Failed to get notary info: {_cleaned('gateway down')}" in result.output
    assert _no_control_characters(result.output)


def test_notary_status_prints_gateway_address_without_control_characters(mocker):
    from swarm_provenance_cli.models import NotaryStatusResponse

    result = _notary_command(mocker, "status", NotaryStatusResponse(
        enabled=True, available=True, address=_poisoned(SIGNER)))

    assert result.exit_code == 0, result.output
    assert _no_control_characters(result.output)
    # Cleaned first, then shortened
    assert "  Address: ]0;evil 0x...J 2J\n" in result.output


def test_notary_status_prints_normal_address_unchanged(mocker):
    from swarm_provenance_cli.models import NotaryStatusResponse

    result = _notary_command(mocker, "status", NotaryStatusResponse(
        enabled=True, available=True, address=SIGNER))

    assert result.exit_code == 0, result.output
    assert "  Address: 0x12345678...5678\n" in result.output


def test_notary_status_error_is_cleaned(mocker):
    result = _notary_command(mocker, "status", error=ConnectionError(_poisoned("gateway down")))

    assert result.exit_code == 1
    assert f"Error - {_cleaned('gateway down')}" in result.output
    assert _no_control_characters(result.output)
