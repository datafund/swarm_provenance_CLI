"""Gateway-sent identifiers and notary fields never reach the terminal with control characters."""

import pytest
from typer.testing import CliRunner

from swarm_provenance_uploader.cli import app
from swarm_provenance_uploader.core.gateway_client import GatewayClient

GW = "https://test.gateway.io"
STAMP = "a" * 64
INJECTED = "d" * 64 + "\x1b]0;spoofed-title\x07\x1b[2K"
STAMP_BODY = {"batchID": STAMP, "usable": True, "exists": True, "depth": 17, "amount": "1000000000",
              "bucketDepth": 16, "blockNumber": 1, "immutableFlag": False, "batchTTL": 3600,
              "utilization": 0}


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
