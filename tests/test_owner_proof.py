"""Owner proofs for uploads to a stamp you own (#202).

The gateway (swarm_connect, app/services/signed_auth.py) accepts an upload to
an owned stamp on the free tier when X-Owner-Timestamp and X-Owner-Signature
prove that the owner sent it. The signature is EIP-191 personal_sign of
"swarm-connect-owner-upload:<stamp_id lowercase>:<timestamp>", and the
timestamp must be within 300 seconds of the gateway's clock.
"""
import hashlib
import json
import time
from email.utils import formatdate

import pytest
from typer.testing import CliRunner

from swarm_provenance_uploader import exceptions
from swarm_provenance_uploader.cli import app, _backend_config, _x402_config

GW = "https://test.gateway.io"
STAMP = "AB" * 32  # mixed case is not needed: upper case shows the lowercasing
STAMP_LOWER = STAMP.lower()
REF = "b5d4ea763a1396676771151158461f73678f1676166acd06a0a18600b85de8a4"

# A key made in the test, never a real wallet. Its signature over the golden
# message below is fixed, because EIP-191 signing is deterministic (RFC 6979).
TEST_KEY = hashlib.sha256(b"swarm-provenance-owner-proof-test").hexdigest()
TEST_ADDRESS = "0x2ccf1d1dd1618A87aa7F39c658bd154Ad961f0EA"
GOLDEN_TS = 1700000000
GOLDEN_MESSAGE = f"swarm-connect-owner-upload:{'ab' * 32}:{GOLDEN_TS}"
GOLDEN_SIGNATURE = (
    "0x15a710d11d89e17393568d627cb159fdda1628abb86f5c1a28f5ec6cfe5f7bbf"
    "5a79d12e318fd944654452223db6b3a8b30e3705461fd7e9ee845a68018065f11c"
)

KEY_VARIABLES = ("X402_PRIVATE_KEY", "X402_PRIVATE_KEY_ENV", "SWARM_X402_PRIVATE_KEY")  # gitleaks:allow (variable names, not keys)


def _runner():
    """A runner that keeps stderr out of result.stdout (Click 8.1 mixes them by default)."""
    try:
        return CliRunner(mix_stderr=False)
    except TypeError:  # Click 8.2+ always keeps them apart
        return CliRunner()


def _error_body(status, code, message):
    """An error answer exactly as swarm_connect sends it (#381 envelope)."""
    return {"detail": {"code": code, "message": message, "stamp_id": STAMP_LOWER},
            "code": code, "message": message}


@pytest.fixture(autouse=True)
def reset_config(monkeypatch):
    for name in KEY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    saved_backend, saved_x402 = dict(_backend_config), dict(_x402_config)
    _backend_config.update(backend="gateway", gateway_url=GW, free_tier=False)
    _backend_config.pop("_http_warning_shown", None)
    _x402_config.update(enabled=False, auto_pay=False, max_auto_pay_usd=1.00,
                        network="base-sepolia", expected_pay_to=None)
    yield
    _backend_config.clear()
    _backend_config.update(saved_backend)
    _x402_config.clear()
    _x402_config.update(saved_x402)


@pytest.fixture
def eth():
    return pytest.importorskip("eth_account")


@pytest.fixture
def with_key(monkeypatch, eth):
    monkeypatch.setenv("X402_PRIVATE_KEY", TEST_KEY)


def _recover(message, signature):
    from eth_account import Account
    from eth_account.messages import encode_defunct

    return Account.recover_message(encode_defunct(text=message), signature=signature)


# --- The message and the signature -------------------------------------------

class TestMessage:
    def test_message_format(self):
        from swarm_provenance_uploader.core.owner_proof import owner_proof_message

        assert owner_proof_message(STAMP, GOLDEN_TS) == GOLDEN_MESSAGE

    @pytest.mark.parametrize("stamp", ["0x" + "ab" * 32, "ab" * 31, "zz" * 32, "", None])
    def test_invalid_stamp_id_is_refused(self, stamp):
        from swarm_provenance_uploader.core.owner_proof import owner_proof_message

        with pytest.raises(ValueError):
            owner_proof_message(stamp, GOLDEN_TS)

    @pytest.mark.parametrize("ts", [-1, 1.5, "1700000000", True, None])
    def test_invalid_timestamp_is_refused(self, ts):
        from swarm_provenance_uploader.core.owner_proof import owner_proof_message

        with pytest.raises(ValueError):
            owner_proof_message(STAMP, ts)


class TestSigning:
    def test_golden_signature(self, eth):
        """The signature matches a fixed value, and the gateway's check recovers the signer."""
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        proof = sign_owner_proof(TEST_KEY, STAMP, timestamp=GOLDEN_TS)
        assert proof.signature == GOLDEN_SIGNATURE
        assert proof.stamp_id == STAMP_LOWER
        assert proof.timestamp == GOLDEN_TS
        assert proof.signer == TEST_ADDRESS
        # What swarm_connect's verify_owner_proof does with the two headers
        headers = proof.headers()
        assert headers == {"X-Owner-Timestamp": str(GOLDEN_TS), "X-Owner-Signature": GOLDEN_SIGNATURE}
        message = f"swarm-connect-owner-upload:{STAMP_LOWER}:{int(headers['X-Owner-Timestamp'])}"
        assert _recover(message, headers["X-Owner-Signature"]) == TEST_ADDRESS

    def test_key_with_0x_prefix_gives_the_same_signature(self, eth):
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        assert sign_owner_proof("0x" + TEST_KEY, STAMP, timestamp=GOLDEN_TS).signature == GOLDEN_SIGNATURE

    def test_fresh_key_recovers(self, eth):
        from eth_account import Account
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        account = Account.create()
        before = int(time.time())
        proof = sign_owner_proof(account.key.hex(), STAMP)
        assert before <= proof.timestamp <= int(time.time())
        message = f"swarm-connect-owner-upload:{STAMP_LOWER}:{proof.timestamp}"
        assert _recover(message, proof.signature) == account.address

    def test_repr_hides_the_signature(self, eth):
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        proof = sign_owner_proof(TEST_KEY, STAMP, timestamp=GOLDEN_TS)
        assert GOLDEN_SIGNATURE not in repr(proof)
        assert GOLDEN_SIGNATURE[2:] not in repr(proof)

    def test_invalid_key_does_not_show_the_key(self, eth):
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        bad = "12" * 31  # too short to be a key
        with pytest.raises(exceptions.OwnerProofError) as info:
            sign_owner_proof(bad, STAMP, key_name="X402_PRIVATE_KEY")
        assert bad not in str(info.value)
        assert "X402_PRIVATE_KEY" in str(info.value)
        assert info.value.__cause__ is None and info.value.__suppress_context__

    def test_missing_eth_account_gives_install_hint(self, monkeypatch):
        import builtins
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        real_import = builtins.__import__

        def no_eth_account(name, *args, **kwargs):
            if name.startswith("eth_account"):
                raise ImportError("No module named 'eth_account'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_eth_account)
        with pytest.raises(exceptions.OwnerProofError) as info:
            sign_owner_proof(TEST_KEY, STAMP)
        assert info.value.install and "eth-account" in info.value.install


class TestWindow:
    """The gateway accepts abs(now - ts) <= 300; the client keeps a margin for reuse."""

    def _proof(self, ts):
        from swarm_provenance_uploader.core.owner_proof import OwnerProof

        return OwnerProof(stamp_id=STAMP_LOWER, timestamp=ts, signer=TEST_ADDRESS, signature="0x00")

    def test_constants_match_the_gateway(self):
        from swarm_provenance_uploader.core import owner_proof

        assert owner_proof.OWNER_PROOF_WINDOW_SECONDS == 300
        assert owner_proof.OWNER_PROOF_PREFIX == "swarm-connect-owner-upload:"

    @pytest.mark.parametrize("offset, fresh", [
        (0, True),
        (300 - 15, True),        # the last second with the default margin
        (300 - 15 + 1, False),
        (-(300 - 15), True),     # a proof from a clock ahead: symmetric, as the gateway
        (-(300 - 15 + 1), False),
    ])
    def test_edges_with_default_margin(self, offset, fresh):
        now = 1_800_000_000
        assert self._proof(now - offset).is_fresh(now=now) is fresh

    @pytest.mark.parametrize("offset, fresh", [(300, True), (301, False), (-300, True), (-301, False)])
    def test_edges_without_margin_are_the_gateway_window(self, offset, fresh):
        now = 1_800_000_000
        assert self._proof(now - offset).is_fresh(now=now, margin=0) is fresh


# --- GatewayClient ------------------------------------------------------------

def _client(**kwargs):
    from swarm_provenance_uploader.core.gateway_client import GatewayClient

    return GatewayClient(base_url=kwargs.pop("base_url", GW), **kwargs)


def _signed(timestamp=None):
    from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

    return sign_owner_proof(TEST_KEY, STAMP, timestamp=timestamp)


class TestGatewayClientSigning:
    def test_signs_with_the_configured_x402_key(self, eth):
        proof = _client(x402_private_key=TEST_KEY).sign_owner_proof(STAMP)
        assert proof.signer == TEST_ADDRESS

    def test_explicit_key_comes_first(self, eth):
        from eth_account import Account

        other = Account.create()
        proof = _client(x402_private_key=TEST_KEY).sign_owner_proof(STAMP, private_key=other.key.hex())
        assert proof.signer == other.address

    def test_reads_the_key_from_the_environment(self, with_key):
        assert _client().sign_owner_proof(STAMP).signer == TEST_ADDRESS

    def test_custom_key_variable(self, monkeypatch, eth):
        monkeypatch.setenv("X402_PRIVATE_KEY_ENV", "MY_OWNER_KEY")
        monkeypatch.setenv("MY_OWNER_KEY", TEST_KEY)
        assert _client().sign_owner_proof(STAMP).signer == TEST_ADDRESS

    def test_signer_checks_the_key_without_signing(self, with_key, mocker):
        from swarm_provenance_uploader.core import owner_proof

        sign = mocker.spy(owner_proof, "sign_owner_proof")
        assert _client().owner_proof_signer() == TEST_ADDRESS
        sign.assert_not_called()

    def test_signer_without_key_raises(self):
        with pytest.raises(exceptions.OwnerProofError, match="X402_PRIVATE_KEY"):
            _client().owner_proof_signer()

    def test_signer_with_invalid_key_raises(self, monkeypatch, eth):
        monkeypatch.setenv("X402_PRIVATE_KEY", "12" * 31)
        with pytest.raises(exceptions.OwnerProofError, match="not a valid private key") as info:
            _client().owner_proof_signer()
        assert "12" * 31 not in str(info.value)

    def test_no_key_names_the_variable(self):
        with pytest.raises(exceptions.OwnerProofError) as info:
            _client().sign_owner_proof(STAMP)
        assert "X402_PRIVATE_KEY" in str(info.value)

    def test_no_key_in_custom_variable_names_it(self, monkeypatch):
        monkeypatch.setenv("X402_PRIVATE_KEY_ENV", "MY_OWNER_KEY")
        with pytest.raises(exceptions.OwnerProofError) as info:
            _client().sign_owner_proof(STAMP)
        assert "MY_OWNER_KEY" in str(info.value)

    def test_key_in_key_env_variable_is_never_printed(self, monkeypatch):
        monkeypatch.setenv("X402_PRIVATE_KEY_ENV", TEST_KEY)
        with pytest.raises(exceptions.OwnerProofError) as info:
            _client().sign_owner_proof(STAMP)
        assert TEST_KEY not in str(info.value)


UPLOADS = {
    "upload_data": ("/api/v1/data/", {"json": {"reference": REF}},
                    lambda c, p: c.upload_data(b"{}", STAMP, owner_proof=p)),
    "upload_data_with_signing": ("/api/v1/data/", {"json": {"reference": REF}},
                                 lambda c, p: c.upload_data_with_signing(b"{}", STAMP, owner_proof=p)),
    "upload_manifest": ("/api/v1/data/manifest", {"json": {"reference": REF, "file_count": 1}},
                        None),
}


def _call(name, client, proof, tmp_path):
    if name == "upload_manifest":
        tar = tmp_path / "c.tar"
        tar.write_bytes(b"tar")
        return client.upload_manifest(str(tar), STAMP, owner_proof=proof)
    return UPLOADS[name][2](client, proof)


@pytest.mark.parametrize("name", list(UPLOADS))
class TestOwnerProofUploads:
    def test_sends_free_tier_and_proof_headers(self, name, requests_mock, tmp_path, eth):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", **answer)
        proof = _signed()
        _call(name, _client(), proof, tmp_path)
        request = requests_mock.request_history[0]
        assert request.headers["X-Payment-Mode"] == "free"
        assert request.headers["X-Owner-Timestamp"] == str(proof.timestamp)
        assert request.headers["X-Owner-Signature"] == proof.signature
        assert "X-PAYMENT" not in request.headers
        assert request.qs["stamp_id"] == [STAMP_LOWER]

    def test_without_proof_no_owner_headers(self, name, requests_mock, tmp_path):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", **answer)
        _call(name, _client(), None, tmp_path)
        request = requests_mock.request_history[0]
        assert "X-Owner-Timestamp" not in request.headers
        assert "X-Owner-Signature" not in request.headers
        assert "X-Payment-Mode" not in request.headers

    def test_402_is_never_paid(self, name, requests_mock, tmp_path, eth, mocker):
        """x402 on with auto-pay: a 402 to a proof upload signs no payment and sends nothing else."""
        path, _, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", status_code=402, json={
            "x402Version": 1, "error": "Free tier is not available. Payment required.",
            "accepts": [{"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "1000"}]})
        client = _client(x402_enabled=True, x402_private_key=TEST_KEY, x402_auto_pay=True)
        sign = mocker.patch("swarm_provenance_uploader.core.x402_client.X402Client.sign_payment")
        with pytest.raises(exceptions.PaymentRequiredError) as info:
            _call(name, client, _signed(), tmp_path)
        assert info.value.free_tier_used
        sign.assert_not_called()
        assert requests_mock.call_count == 1

    def test_same_proof_can_be_reused_after_a_refusal(self, name, requests_mock, tmp_path, eth):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", [
            {"status_code": 404, "json": _error_body(404, "STAMP_NOT_FOUND", "Stamp not found")},
            {"status_code": 200, **answer}])
        proof = _signed()
        with pytest.raises(Exception):
            _call(name, _client(), proof, tmp_path)
        _call(name, _client(), proof, tmp_path)
        first, second = requests_mock.request_history
        assert first.headers["X-Owner-Signature"] == second.headers["X-Owner-Signature"]
        assert first.headers["X-Owner-Timestamp"] == second.headers["X-Owner-Timestamp"]

    def test_stale_proof_is_refused_before_sending(self, name, requests_mock, tmp_path, eth):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", **answer)
        with pytest.raises(exceptions.OwnerProofError, match="sign a new one"):
            _call(name, _client(), _signed(timestamp=int(time.time()) - 400), tmp_path)
        assert requests_mock.call_count == 0

    def test_proof_for_another_stamp_is_refused(self, name, requests_mock, tmp_path, eth):
        from swarm_provenance_uploader.core.owner_proof import sign_owner_proof

        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", **answer)
        with pytest.raises(exceptions.OwnerProofError, match="another stamp"):
            _call(name, _client(), sign_owner_proof(TEST_KEY, "cd" * 32), tmp_path)
        assert requests_mock.call_count == 0

    def test_plain_http_gateway_is_refused(self, name, requests_mock, tmp_path, eth):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"http://gateway.example{path}", **answer)
        with pytest.raises(exceptions.OwnerProofError, match="https"):
            _call(name, _client(base_url="http://gateway.example"), _signed(), tmp_path)
        assert requests_mock.call_count == 0

    def test_loopback_http_is_allowed(self, name, requests_mock, tmp_path, eth):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"http://localhost:8000{path}", **answer)
        _call(name, _client(base_url="http://localhost:8000"), _signed(), tmp_path)
        assert requests_mock.call_count == 1

    def test_loopback_http_ignores_proxy_settings(self, name, requests_mock, tmp_path, eth, monkeypatch):
        """A plain-http proof to this machine never goes to an HTTP_PROXY in cleartext."""
        monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
        monkeypatch.setenv("http_proxy", "http://proxy.example:3128")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"http://127.0.0.1:8000{path}", **answer)
        _call(name, _client(base_url="http://127.0.0.1:8000"), _signed(), tmp_path)
        assert not requests_mock.request_history[0].proxies

    def test_https_keeps_proxy_and_ca_settings(self, name, requests_mock, tmp_path, eth, monkeypatch):
        """Over https the environment applies: a proxy sees only a tunnel, and a custom CA bundle is used."""
        bundle = tmp_path / "ca.pem"
        bundle.write_text("")
        monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
        monkeypatch.setenv("https_proxy", "http://proxy.example:3128")
        monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(bundle))
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", **answer)
        _call(name, _client(), _signed(), tmp_path)
        request = requests_mock.request_history[0]
        assert request.proxies.get("https") == "http://proxy.example:3128"
        assert request.verify == str(bundle)

    def test_redirect_is_not_followed(self, name, requests_mock, tmp_path, eth):
        path, _, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", status_code=307,
                           headers={"Location": f"https://elsewhere.example{path}"})
        requests_mock.post(f"https://elsewhere.example{path}", json={"reference": REF})
        with pytest.raises(ConnectionError, match="redirect"):
            _call(name, _client(), _signed(), tmp_path)
        assert [r.hostname for r in requests_mock.request_history] == ["test.gateway.io"]

    def test_owner_proof_invalid_keeps_code_and_message(self, name, requests_mock, tmp_path, eth):
        path, _, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", status_code=401, json=_error_body(
            401, "OWNER_PROOF_INVALID", "Owner proof rejected: timestamp is stale or in the future"))
        with pytest.raises(ConnectionError) as info:
            _call(name, _client(), _signed(), tmp_path)
        cause = info.value.__cause__
        assert isinstance(cause, exceptions.GatewayHTTPError)
        assert cause.code == "OWNER_PROOF_INVALID"
        assert cause.gateway_message == "Owner proof rejected: timestamp is stale or in the future"

    def test_verbose_does_not_print_the_signature(self, name, requests_mock, tmp_path, eth, capsys):
        path, answer, _ = UPLOADS[name]
        requests_mock.post(f"{GW}{path}", **answer)
        proof = _signed()
        client = _client()
        if name == "upload_manifest":
            tar = tmp_path / "c.tar"
            tar.write_bytes(b"tar")
            client.upload_manifest(str(tar), STAMP, owner_proof=proof, verbose=True)
        elif name == "upload_data":
            client.upload_data(b"{}", STAMP, owner_proof=proof, verbose=True)
        else:
            client.upload_data_with_signing(b"{}", STAMP, owner_proof=proof, verbose=True)
        out = capsys.readouterr()
        assert proof.signature not in out.out + out.err
        assert proof.signature[2:] not in out.out + out.err
        assert proof.signer in out.out


# --- CLI ------------------------------------------------------------------------

def _stamp_details():
    return {"batchID": STAMP_LOWER, "amount": "1", "depth": 17, "bucketDepth": 16, "batchTTL": 86400,
            "utilization": 0, "utilizationPercent": 0.0, "usable": True,
            "expectedExpiration": "2026-12-30-10-30", "local": True, "accessMode": "owned"}


def _mock_stamp(requests_mock):
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}", json=_stamp_details())
    requests_mock.get(f"{GW}/api/v1/stamps/{STAMP_LOWER}", json=_stamp_details())


def _upload(*args, global_args=()):
    runner = _runner()
    with runner.isolated_filesystem():
        with open("d.txt", "w") as f:
            f.write("data")
        return runner.invoke(app, [*global_args, "upload", "--file", "d.txt", "--stamp-id", STAMP,
                                   "--stamp-interval", "0", *args])


def _collection(*args, global_args=(), stamp=True):
    import os

    runner = _runner()
    with runner.isolated_filesystem():
        os.mkdir("mydir")
        with open("mydir/a.txt", "w") as f:
            f.write("data")
        extra = ["--stamp-id", STAMP] if stamp else []
        return runner.invoke(app, [*global_args, "upload-collection", "mydir", *extra,
                                   "--stamp-interval", "0", *args])


def _out(result):
    """Everything the command printed, stdout and stderr."""
    return result.stdout + result.stderr


def _json_document(result):
    document, end = json.JSONDecoder().raw_decode(result.stdout.strip())
    assert result.stdout.strip()[end:].strip() == ""
    return document


def _data_requests(requests_mock):
    return [r for r in requests_mock.request_history if r.method == "POST"]


class TestCliSuccess:
    def test_upload_with_owner_proof(self, requests_mock, with_key):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": REF})
        result = _upload("--owner-proof")
        assert result.exit_code == 0, _out(result)
        assert REF in result.stdout
        (post,) = _data_requests(requests_mock)
        assert post.headers["X-Payment-Mode"] == "free"
        assert post.headers["X-Owner-Signature"].startswith("0x")
        assert _recover(f"swarm-connect-owner-upload:{STAMP_LOWER}:{post.headers['X-Owner-Timestamp']}",
                        post.headers["X-Owner-Signature"]) == TEST_ADDRESS
        assert TEST_ADDRESS in _out(result)
        assert post.headers["X-Owner-Signature"] not in _out(result)

    def test_upload_with_signing_and_owner_proof(self, requests_mock, with_key):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": REF})
        result = _upload("--owner-proof", "--sign", "notary")
        assert result.exit_code == 0, _out(result)
        (post,) = _data_requests(requests_mock)
        assert post.qs["sign"] == ["notary"]
        assert "X-Owner-Signature" in post.headers

    def test_collection_with_owner_proof_json(self, requests_mock, with_key):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/manifest", json={"reference": REF, "file_count": 1})
        result = _collection("--owner-proof", "--json")
        assert result.exit_code == 0, _out(result)
        assert _json_document(result)["swarm_reference"] == REF
        (post,) = _data_requests(requests_mock)
        assert post.headers["X-Payment-Mode"] == "free"
        assert "X-Owner-Signature" in post.headers

    def test_without_flag_no_proof_is_sent(self, requests_mock, with_key):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": REF})
        result = _upload(global_args=["--free"])
        assert result.exit_code == 0, _out(result)
        (post,) = _data_requests(requests_mock)
        assert "X-Owner-Signature" not in post.headers
        assert "X-Owner-Timestamp" not in post.headers

    @pytest.mark.parametrize("command", ["upload", "collection"])
    def test_with_x402_nothing_is_paid(self, requests_mock, with_key, mocker, command):
        """--x402 with --owner-proof: the upload goes on the free tier, no payment is signed."""
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": REF})
        requests_mock.post(f"{GW}/api/v1/data/manifest", json={"reference": REF, "file_count": 1})
        sign = mocker.patch("swarm_provenance_uploader.core.x402_client.X402Client.sign_payment")
        global_args = ["--x402", "--auto-pay", "--max-pay", "1"]
        if command == "upload":
            result = _upload("--owner-proof", global_args=global_args)
        else:
            result = _collection("--owner-proof", global_args=global_args)
        assert result.exit_code == 0, _out(result)
        sign.assert_not_called()
        (post,) = _data_requests(requests_mock)
        assert post.headers["X-Payment-Mode"] == "free"
        assert "X-PAYMENT" not in post.headers
        assert "free tier" in _out(result) and "nothing is paid" in _out(result)

    def test_with_x402_a_402_is_not_paid(self, requests_mock, with_key, mocker):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/", status_code=402, json={
            "x402Version": 1, "error": "Free tier is not available. Payment required.",
            "accepts": [{"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "1000"}]})
        sign = mocker.patch("swarm_provenance_uploader.core.x402_client.X402Client.sign_payment")
        result = _upload("--owner-proof", global_args=["--x402", "--auto-pay", "--max-pay", "1"])
        assert result.exit_code == 1
        sign.assert_not_called()
        assert len(_data_requests(requests_mock)) == 1
        assert "Free tier is not available" in _out(result)
        assert "--owner-proof" in _out(result)
        assert "No payment was signed or made." in _out(result)
        assert "Nothing was signed" not in _out(result)  # the owner proof was signed and sent
        # The hint names --x402 once, with the real-money warning on the same line (#254)
        (hint,) = [line for line in _out(result).splitlines() if "without --owner-proof" in line]
        assert hint.endswith("run the command with --x402 and without --owner-proof. "
                             "Paying that way spends USDC; on Base mainnet that is real money.")
        assert hint.count("--x402") == 1 and "instead" not in hint

    def test_402_with_a_mainnet_offer_names_real_usdc(self, requests_mock, with_key):
        _mock_stamp(requests_mock)
        accepts = [{"scheme": "exact", "network": "eip155:8453", "maxAmountRequired": "1000"}]
        detail = {"x402Version": 1, "error": "Free tier is not available. Payment required.",
                  "accepts": accepts}
        requests_mock.post(f"{GW}/api/v1/data/", status_code=402, json={**detail, "detail": detail})
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert "--x402 and without --owner-proof" in _out(result)
        assert _out(result).count("Paying that way spends real USDC on Base mainnet.") == 1

    def test_402_with_a_header_only_mainnet_offer_names_real_usdc(self, requests_mock, with_key):
        """#254: a v2 PAYMENT-REQUIRED header offer counts, also when the body has none."""
        import base64
        import json as json_

        _mock_stamp(requests_mock)
        offer = {"scheme": "exact", "network": "eip155:8453", "amount": "1000",
                 "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678", "maxTimeoutSeconds": 300,
                 "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                 "extra": {"name": "USD Coin", "version": "2"}}
        header = base64.b64encode(json_.dumps({
            "x402Version": 2, "error": "Payment required",
            "resource": {"url": "/api/v1/data/"}, "accepts": [offer]},
            separators=(",", ":")).encode()).decode()
        requests_mock.post(f"{GW}/api/v1/data/", status_code=402,
                           json={"code": "HTTP_402", "message": "Payment required"},
                           headers={"PAYMENT-REQUIRED": header})
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert _out(result).count("Paying that way spends real USDC on Base mainnet.") == 1


class TestCliValidation:
    def test_needs_stamp_id(self, requests_mock, with_key):
        result = _collection("--owner-proof", "--json", stamp=False)
        assert result.exit_code == 1
        assert _json_document(result)["error"] == "invalid_input"
        assert "--stamp-id" in _out(result)
        assert requests_mock.call_count == 0

    def test_upload_needs_stamp_id(self, requests_mock, with_key):
        runner = _runner()
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("data")
            result = runner.invoke(app, ["upload", "--file", "d.txt", "--owner-proof"])
        assert result.exit_code == 1
        assert "--stamp-id" in _out(result)
        assert requests_mock.call_count == 0

    def test_local_backend_is_refused(self, requests_mock, with_key):
        result = _upload("--owner-proof", global_args=["--backend", "local"])
        assert result.exit_code == 1
        assert "gateway" in _out(result)
        assert requests_mock.call_count == 0

    def test_no_key(self, requests_mock):
        _mock_stamp(requests_mock)
        result = _collection("--owner-proof", "--json")
        assert result.exit_code == 1
        document = _json_document(result)
        assert document["error"] == "configuration_error"
        assert "X402_PRIVATE_KEY" in document["message"]
        assert requests_mock.call_count == 0  # not even the stamp check

    def test_upload_no_key_sends_nothing(self, requests_mock):
        _mock_stamp(requests_mock)
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert "X402_PRIVATE_KEY" in _out(result)
        assert requests_mock.call_count == 0  # not even the stamp check

    @pytest.mark.parametrize("command", ["upload", "collection"])
    def test_invalid_key_sends_nothing(self, requests_mock, monkeypatch, eth, command):
        bad = "12" * 31  # too short to be a key
        monkeypatch.setenv("X402_PRIVATE_KEY", bad)
        _mock_stamp(requests_mock)
        if command == "upload":
            result = _upload("--owner-proof")
        else:
            result = _collection("--owner-proof", "--json")
            document = _json_document(result)
            assert document["error"] == "configuration_error"
            assert bad not in document["message"]
        assert result.exit_code == 1
        assert "not a valid private key" in _out(result)
        assert bad not in _out(result)
        assert requests_mock.call_count == 0

    @pytest.mark.parametrize("command", ["upload", "collection"])
    def test_key_checked_before_stamp_check_signed_after(self, requests_mock, with_key, mocker, command):
        """The key is read before the stamp check; the proof is still signed just before the upload."""
        from swarm_provenance_uploader.core import owner_proof

        events = []
        real_sign = owner_proof.sign_owner_proof
        mocker.patch.object(owner_proof, "sign_owner_proof",
                            side_effect=lambda *a, **k: events.append("sign") or real_sign(*a, **k))
        requests_mock.get(f"{GW}/api/v1/stamps/{STAMP}", json=_stamp_details())
        requests_mock.get(f"{GW}/api/v1/stamps/{STAMP_LOWER}", json=_stamp_details())
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": REF})
        requests_mock.post(f"{GW}/api/v1/data/manifest", json={"reference": REF, "file_count": 1})
        result = _upload("--owner-proof") if command == "upload" else _collection("--owner-proof")
        assert result.exit_code == 0, _out(result)
        assert events == ["sign"]
        methods = [r.method for r in requests_mock.request_history]
        assert methods[0] == "GET" and methods[-1] == "POST"

    def test_plain_http_gateway_is_refused(self, requests_mock, with_key):
        result = _upload("--owner-proof", global_args=["--gateway-url", "http://gateway.example"])
        assert result.exit_code == 1
        assert "https" in _out(result)
        assert requests_mock.call_count == 0


class TestCliErrors:
    STALE = "Owner proof rejected: timestamp is stale or in the future"

    def _refuse(self, requests_mock, status, code, message, path="/api/v1/data/", headers=None):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}{path}", status_code=status, json=_error_body(status, code, message),
                           headers=headers or {})

    def test_stale_proof_text_and_clock_hint(self, requests_mock, with_key):
        ahead = formatdate(time.time() + 600, usegmt=True)
        self._refuse(requests_mock, 401, "OWNER_PROOF_INVALID", self.STALE, headers={"Date": ahead})
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert "OWNER_PROOF_INVALID" in _out(result)
        assert self.STALE in _out(result)
        assert "clock" in _out(result)
        assert "ahead" in _out(result)  # the measured offset from the Date header

    def test_signed_upload_stale_proof(self, requests_mock, with_key):
        self._refuse(requests_mock, 401, "OWNER_PROOF_INVALID", self.STALE)
        result = _upload("--owner-proof", "--sign", "notary")
        assert result.exit_code == 1
        assert "Owner proof refused" in _out(result)
        assert self.STALE in _out(result)
        assert "clock" in _out(result)
        (post,) = _data_requests(requests_mock)
        assert post.qs["sign"] == ["notary"]

    def test_stale_proof_without_date_header(self, requests_mock, with_key):
        self._refuse(requests_mock, 401, "OWNER_PROOF_INVALID", self.STALE)
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert "clock" in _out(result)
        assert "ahead" not in _out(result) and "behind" not in _out(result)

    @pytest.mark.parametrize("reason", [
        "owner proof has already been used; sign a new one",
        "proof was signed before the gateway restarted; sign a new one",
        "owner proof is in use by another request; wait for it or sign a new one",
    ])
    def test_used_proof_says_run_again(self, requests_mock, with_key, reason):
        self._refuse(requests_mock, 401, "OWNER_PROOF_INVALID", f"Owner proof rejected: {reason}")
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert reason in _out(result)
        assert "again" in _out(result)

    def test_invalid_proof_json(self, requests_mock, with_key):
        self._refuse(requests_mock, 401, "OWNER_PROOF_INVALID",
                     "Owner proof rejected: signature is not valid\x1b[2J‮",
                     path="/api/v1/data/manifest")
        result = _collection("--owner-proof", "--json")
        assert result.exit_code == 1
        document = _json_document(result)
        assert document["error"] == "upload_failed"
        assert document["step"] == "upload"
        assert document["code"] == "OWNER_PROOF_INVALID"
        assert document["status"] == 401
        assert "signature is not valid" in document["message"]
        assert "\x1b" not in document["message"] and "‮" not in document["message"]
        assert "proxy" in document["hint"] and "again" in document["hint"]
        assert "x402 key" not in document["hint"]

    @pytest.mark.parametrize("reason", [
        "signature is not valid",
        "both X-Owner-Timestamp and X-Owner-Signature are required",
        "timestamp is not a unix time in seconds",
    ])
    def test_unreadable_proof_says_headers_may_be_changed(self, requests_mock, with_key, reason):
        """A wrong key gives 403, not 401: these 401s mean the headers did not arrive intact."""
        self._refuse(requests_mock, 401, "OWNER_PROOF_INVALID", f"Owner proof rejected: {reason}")
        result = _upload("--owner-proof")
        assert result.exit_code == 1
        assert reason in _out(result)
        assert "X-Owner-" in _out(result) and "again" in _out(result)
        assert "x402 key" not in _out(result)

    @pytest.mark.parametrize("extra", [[], ["--sign", "notary"]])
    def test_denied_with_proof_names_the_signer(self, requests_mock, with_key, extra):
        message = "Access denied: stamp owned by 0x12345678..., not accessible to wallet 0x2ccf1d1d..."
        self._refuse(requests_mock, 403, "STAMP_OWNERSHIP_DENIED", message)
        result = _upload("--owner-proof", *extra)
        assert result.exit_code == 1
        assert "STAMP_OWNERSHIP_DENIED" in _out(result)
        assert message in _out(result)
        assert TEST_ADDRESS in _out(result)
        assert "paid for it" in _out(result)

    # The three reasons of swarm_connect StampOwnershipManager.check_access, as
    # _check_stamp_access sends them: "Access denied: <reason>".
    OWNED = "Access denied: stamp owned by 0x12345678..., not accessible to wallet 0x2ccf1d1d..."
    OWNED_NO_WALLET = "Access denied: stamp owned by 0x12345678..., not accessible to unauthenticated user"
    POOL = "Access denied: stamp belongs to the gateway pool; acquire it first"
    UNREGISTERED = "Access denied: stamp is not registered to any owner"

    def _denied(self, requests_mock, message, proof, as_json):
        path = "/api/v1/data/manifest" if as_json else "/api/v1/data/"
        self._refuse(requests_mock, 403, "STAMP_OWNERSHIP_DENIED", message, path=path)
        args = ["--owner-proof"] if proof else []
        global_args = [] if proof else ["--free"]
        if as_json:
            result = _collection(*args, "--json", global_args=global_args)
            assert result.exit_code == 1
            document = _json_document(result)
            assert document["error"] == "upload_failed"
            assert document["code"] == "STAMP_OWNERSHIP_DENIED"
            assert document["status"] == 403
            assert message in document["message"]
            return document["hint"]
        result = _upload(*args, global_args=global_args)
        assert result.exit_code == 1
        assert "STAMP_OWNERSHIP_DENIED" in _out(result)
        assert message in _out(result)
        return _out(result)

    @pytest.mark.parametrize("as_json", [False, True])
    def test_owned_by_another_wallet_with_proof(self, requests_mock, with_key, as_json):
        hint = self._denied(requests_mock, self.OWNED, proof=True, as_json=as_json)
        assert TEST_ADDRESS in hint and "paid for it" in hint
        assert "--usePool" not in hint

    @pytest.mark.parametrize("as_json", [False, True])
    def test_owned_without_proof_suggests_the_flag(self, requests_mock, as_json):
        hint = self._denied(requests_mock, self.OWNED_NO_WALLET, proof=False, as_json=as_json)
        assert "--owner-proof" in hint

    @pytest.mark.parametrize("proof", [True, False])
    @pytest.mark.parametrize("as_json", [False, True])
    def test_pool_stamp(self, requests_mock, monkeypatch, eth, proof, as_json):
        if proof:
            monkeypatch.setenv("X402_PRIVATE_KEY", TEST_KEY)
        hint = self._denied(requests_mock, self.POOL, proof=proof, as_json=as_json)
        assert "pool" in hint and "--usePool" in hint
        assert "--owner-proof" not in hint
        assert "set the x402 key" not in hint

    @pytest.mark.parametrize("proof", [True, False])
    @pytest.mark.parametrize("as_json", [False, True])
    def test_unregistered_stamp(self, requests_mock, monkeypatch, eth, proof, as_json):
        if proof:
            monkeypatch.setenv("X402_PRIVATE_KEY", TEST_KEY)
        hint = self._denied(requests_mock, self.UNREGISTERED, proof=proof, as_json=as_json)
        assert "No wallet owns this stamp" in hint
        assert "expired" in hint
        assert "--owner-proof" not in hint
        assert "set the x402 key" not in hint

    @pytest.mark.parametrize("as_json", [False, True])
    def test_unknown_reason_with_proof(self, requests_mock, with_key, as_json):
        hint = self._denied(requests_mock, "Access denied: something new", proof=True, as_json=as_json)
        assert TEST_ADDRESS in hint
        assert "set the x402 key" not in hint and "--usePool" not in hint

    def test_unknown_reason_without_proof_suggests_nothing(self, requests_mock):
        self._refuse(requests_mock, 403, "STAMP_OWNERSHIP_DENIED", "Access denied: something new")
        result = _upload(global_args=["--free"])
        assert result.exit_code == 1
        assert "HTTP 403 STAMP_OWNERSHIP_DENIED: Access denied: something new" in _out(result)
        assert "--owner-proof" not in _out(result)

    @pytest.mark.parametrize("as_json", [False, True])
    def test_owned_on_paid_upload_does_not_suggest_the_flag(self, requests_mock, mocker, as_json):
        """A paid upload already identifies the payer: --owner-proof would not help, so it is not suggested."""
        path = "/api/v1/data/manifest" if as_json else "/api/v1/data/"
        self._refuse(requests_mock, 403, "STAMP_OWNERSHIP_DENIED", self.OWNED, path=path)
        sign = mocker.patch("swarm_provenance_uploader.core.x402_client.X402Client.sign_payment")
        global_args = ["--x402", "--auto-pay", "--max-pay", "1"]
        if as_json:
            result = _collection("--json", global_args=global_args)
            document = _json_document(result)
            assert document["code"] == "STAMP_OWNERSHIP_DENIED"
            assert document["status"] == 403
            assert "--owner-proof" not in json.dumps(document)
        else:
            result = _upload(global_args=global_args)
        assert result.exit_code == 1
        assert self.OWNED in _out(result)
        assert "--owner-proof" not in _out(result)
        sign.assert_not_called()


class TestCliJsonGatewayErrors:
    """upload-collection --json carries the gateway's code and status for every refusal, hint or not."""

    def _json(self, requests_mock, status, code, message, args=(), global_args=("--free",)):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/manifest", status_code=status,
                           json=_error_body(status, code, message))
        result = _collection(*args, "--json", global_args=list(global_args))
        assert result.exit_code == 1
        document = _json_document(result)
        assert document["error"] == "upload_failed"
        assert document["step"] == "upload"
        assert document["code"] == code
        assert document["status"] == status
        assert message in document["message"]
        return document

    def test_401_without_proof(self, requests_mock):
        document = self._json(requests_mock, 401, "OWNER_PROOF_INVALID",
                              "Owner proof rejected: signature is not valid")
        assert "hint" not in document

    def test_403_unknown_reason_without_proof(self, requests_mock):
        document = self._json(requests_mock, 403, "STAMP_OWNERSHIP_DENIED", "Access denied: something new")
        assert "hint" not in document

    def test_other_gateway_error(self, requests_mock):
        document = self._json(requests_mock, 413, "FILE_TOO_LARGE", "The upload is too large.")
        assert "hint" not in document

    def test_error_without_code_has_status_only(self, requests_mock):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/manifest", status_code=500, json={"detail": "Bee is down"})
        result = _collection("--json", global_args=["--free"])
        assert result.exit_code == 1
        document = _json_document(result)
        assert document["error"] == "upload_failed"
        assert document["status"] == 500
        assert "code" not in document

    def test_html_error_page_has_status_only(self, requests_mock):
        """A proxy page (not the gateway's JSON) still gives the HTTP status."""
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/manifest", status_code=502,
                           text="<html><body>502 Bad Gateway</body></html>",
                           headers={"Content-Type": "text/html"})
        result = _collection("--json", global_args=["--free"])
        assert result.exit_code == 1
        document = _json_document(result)
        assert document["error"] == "upload_failed"
        assert document["status"] == 502
        assert "code" not in document

    def test_owner_proof_redirect_has_status(self, requests_mock, with_key):
        _mock_stamp(requests_mock)
        requests_mock.post(f"{GW}/api/v1/data/manifest", status_code=307,
                           headers={"Location": "https://elsewhere.example/api/v1/data/manifest"})
        result = _collection("--owner-proof", "--json")
        assert result.exit_code == 1
        document = _json_document(result)
        assert document["error"] == "upload_failed"
        assert document["status"] == 307
        assert "code" not in document
        assert "redirect" in document["message"]


class TestOwnerProofSignedUploadConfirmation:
    """`upload --owner-proof --sign notary` also confirms the stored signature (#256), without paying."""

    @pytest.mark.parametrize("global_args", [[], ["--x402", "--auto-pay", "--max-pay", "1"]])
    def test_read_back_after_owner_proof_upload(self, requests_mock, with_key, mocker, global_args):
        from tests.test_cli import DUMMY_STAMP, TestSignedUploadConfirmation

        helper = TestSignedUploadConfirmation()
        stored = helper._stored_record(helper.NOTARY_KEY)
        requests_mock.get(f"{GW}/api/v1/stamps/{DUMMY_STAMP}", json={
            **_stamp_details(), "batchID": DUMMY_STAMP})
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": REF, "message": "ok"})
        requests_mock.get(f"{GW}/api/v1/data/{REF}", content=json.dumps(stored).encode())
        requests_mock.get(f"{GW}/api/v1/notary/info", json={
            "enabled": True, "available": True, "address": helper._address(helper.NOTARY_KEY), "message": None})
        sign = mocker.patch("swarm_provenance_uploader.core.x402_client.X402Client.sign_payment")
        runner = _runner()
        with runner.isolated_filesystem():
            with open("data.txt", "w") as f:
                f.write("test provenance data")
            result = runner.invoke(app, [*global_args, "--gateway-url", GW, "upload", "--file", "data.txt",
                                         "--stamp-id", DUMMY_STAMP, "--sign", "notary", "--owner-proof",
                                         "--stamp-interval", "0"])
        assert result.exit_code == 0, _out(result)
        assert "Signature added (verified on the stored record)" in _out(result)
        assert helper._address(helper.NOTARY_KEY) in _out(result)
        sign.assert_not_called()
        history = requests_mock.request_history
        (post,) = [r for r in history if r.method == "POST"]
        assert "X-Owner-Signature" in post.headers and post.headers["X-Payment-Mode"] == "free"
        (fetch,) = [r for r in history if r.method == "GET" and r.url.endswith(f"/api/v1/data/{REF}")]
        for request in [r for r in history if r.method == "GET"]:
            # The read-back and the notary lookup are plain GETs: no payment, no proof
            assert "X-PAYMENT" not in request.headers and "PAYMENT-SIGNATURE" not in request.headers
            assert "X-Owner-Signature" not in request.headers
        assert "X-Payment-Mode" not in fetch.headers
