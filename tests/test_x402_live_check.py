"""The live check script's safety rules, without any payment or network call (#249)."""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "x402_live_check.py"
FAKE_KEY = "0x" + "11" * 32  # not a real key; never used to sign here
TX_V2 = "0x" + "aa" * 32
TX_V1 = "0x" + "bb" * 32


@pytest.fixture
def live_check():
    spec = importlib.util.spec_from_file_location("x402_live_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def key_file(tmp_path):
    path = tmp_path / "key"
    path.write_text(FAKE_KEY + "\n")
    return str(path)


@pytest.fixture
def fake_gateway(live_check, monkeypatch):
    """GatewayClient stand-in: records the settings, pays nothing."""
    made = []

    def make(**kwargs):
        client = MagicMock()
        client._get_x402_client.return_value = MagicMock(
            network=kwargs["x402_network"], protocol=kwargs["x402_protocol"])
        hook = kwargs["x402_on_payment_sent"]

        def acquire(size=None):
            hook({"transaction": TX_V2, "payer": "0x" + "cc" * 20})
            return MagicMock(success=True, batch_id="ab" * 32)

        def upload(data, stamp_id, content_type=None):
            hook({"transaction": TX_V1, "payer": "0x" + "cc" * 20})
            return "ef" * 32

        client.acquire_stamp_from_pool.side_effect = acquire
        client.upload_data.side_effect = upload
        made.append(kwargs)
        return client

    monkeypatch.setattr(live_check, "GatewayClient", make)
    return made


def _refused(live_check, argv, capsys):
    """main() exits 2, the usage-error code its docstring names, with the reason on stderr."""
    with pytest.raises(SystemExit) as exc_info:
        live_check.main(argv)
    assert exc_info.value.code == 2
    return capsys.readouterr().err


@pytest.mark.parametrize("url", [
    "https://provenance-gateway.datafund.io",
    "https://PROVENANCE-GATEWAY.datafund.io/",
    "https://provenance-gateway.datafund.io./",
    "http://provenance-gateway.dev.datafund.io",
    "provenance-gateway.dev.datafund.io",
])
def test_refuses_production_and_non_https(live_check, fake_gateway, key_file, url, capsys):
    assert "Refused" in _refused(live_check, [key_file, "--gateway-url", url], capsys)
    assert fake_gateway == []


@pytest.mark.parametrize("max_pay", ["0.11", "1", "0", "-0.05", "nan", "abc"])
def test_refuses_a_limit_above_ten_cents(live_check, fake_gateway, key_file, max_pay, capsys):
    assert "--max-pay" in _refused(live_check, [key_file, "--max-pay", max_pay], capsys)
    assert fake_gateway == []


def test_pays_v2_then_v1_capped_on_base_sepolia(live_check, fake_gateway, key_file, capsys):
    assert live_check.main([key_file]) == 0
    v2, v1 = fake_gateway
    assert (v2["x402_protocol"], v1["x402_protocol"]) == ("v2", "v1")
    for settings in (v2, v1):
        assert settings["x402_network"] == "base-sepolia"
        assert settings["x402_auto_pay"] is True
        assert settings["x402_max_auto_pay_usd"] == "0.10"
        assert "x402_payment_callback" not in settings  # the limit is a hard cap
        assert settings["base_url"] == "https://provenance-gateway.dev.datafund.io"
        assert settings["x402_private_key"] == FAKE_KEY

    out = capsys.readouterr()
    assert out.out.splitlines() == [
        f"v2 (pool acquire): paid; transactions: {TX_V2}",
        f"v1 (upload): paid; transactions: {TX_V1}",
    ]
    assert FAKE_KEY not in out.out + out.err
    assert "cc" * 20 not in out.out + out.err  # never the wallet address


def test_error_is_shown_by_type_only(live_check, fake_gateway, key_file, monkeypatch, capsys):
    original = live_check.GatewayClient

    def failing(**kwargs):
        client = original(**kwargs)
        client.acquire_stamp_from_pool.side_effect = RuntimeError("payer 0x" + "cc" * 20)
        return client

    monkeypatch.setattr(live_check, "GatewayClient", failing)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr().out
    assert "v2 (pool acquire): failed (RuntimeError)" in out
    assert "v1 (upload): skipped" in out
    assert "cc" * 20 not in out


def test_refuses_a_client_not_on_base_sepolia(live_check, monkeypatch, key_file, capsys):
    client = MagicMock()
    client._get_x402_client.return_value = MagicMock(network="base", protocol="v2")
    monkeypatch.setattr(live_check, "GatewayClient", lambda **kwargs: client)
    assert "base-sepolia" in _refused(live_check, [key_file], capsys)
    client.acquire_stamp_from_pool.assert_not_called()


def test_empty_key_file_is_refused(live_check, fake_gateway, tmp_path, capsys):
    path = tmp_path / "key"
    path.write_text("\n")
    assert "empty" in _refused(live_check, [str(path)], capsys)
    assert fake_gateway == []


def test_missing_key_file_is_refused(live_check, fake_gateway, tmp_path, capsys):
    err = _refused(live_check, [str(tmp_path / "absent")], capsys)
    assert "key file" in err and str(tmp_path) not in err
    assert fake_gateway == []


def test_argparse_usage_error_is_exit_2(live_check, capsys):
    _refused(live_check, [], capsys)
