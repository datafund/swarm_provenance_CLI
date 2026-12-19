"""The live check script's safety rules and its payment report, without any payment or network call (#249, #283)."""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "x402_live_check.py"
FAKE_KEY = "0x" + "11" * 32  # not a real key; never used to sign here
TX_V2 = "0x" + "aa" * 32
TX_V1 = "0x" + "bb" * 32
ADDRESS = "0x" + "cc" * 20  # stands for the wallet address; must never be printed
BATCH = "ab" * 32


class FakeClock:
    """Stands in for the script's `time` module: sleep() moves monotonic() on, at once."""

    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class Made(list):
    """The settings of each GatewayClient made, in order; .clients holds the clients."""

    def __init__(self):
        super().__init__()
        self.clients = []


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
    """GatewayClient stand-in: records the settings, pays nothing.

    Each step pays once with a settlement transaction; the bought stamp is
    usable at once. The script's clock is a FakeClock, made.clock, so a wait
    takes no time.
    """
    made = Made()
    made.clock = FakeClock()

    def make(**kwargs):
        client = MagicMock()
        client._get_x402_client.return_value = MagicMock(
            network=kwargs["x402_network"], protocol=kwargs["x402_protocol"])
        hook = kwargs["x402_on_payment_sent"]

        def purchase(size=None, **_):
            hook({"transaction": TX_V2, "payer": ADDRESS})
            return BATCH

        def upload(data, stamp_id, content_type=None):
            hook({"transaction": TX_V1, "payer": ADDRESS})
            return "ef" * 32

        client.purchase_stamp.side_effect = purchase
        client.get_stamp.return_value = MagicMock(usable=True)
        client.upload_data.side_effect = upload
        made.append(kwargs)
        made.clients.append(client)
        return client

    monkeypatch.setattr(live_check, "GatewayClient", make)
    # raising=False: the script before #283 has no clock or wait settings, and
    # this file must still run against it (the fail-before check).
    monkeypatch.setattr(live_check, "time", made.clock, raising=False)
    monkeypatch.setattr(live_check, "STAMP_CHECK_INTERVAL", 10, raising=False)
    monkeypatch.setattr(live_check, "STAMP_WAIT_SECONDS", 600, raising=False)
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


@pytest.mark.parametrize("url", [
    "https://example.com",
    "https://provenance-gateway.datafund.io.evil.com",
    "https://provenance-gateway.dev.datafund.io.evil.com",  # staging host as a prefix
    "https://evil-provenance-gateway.dev.datafund.io",  # staging host as a suffix
    "https://x.provenance-gateway.dev.datafund.io",
    "https://provenance-gateway.dev.datafund.io:8443",
    "https://provenance-gateway.dev.datafund.io:notaport",
    "https://user@provenance-gateway.dev.datafund.io",
    "https://provenance-gateway.dev.datafund.io/api",
    "https://provenance-gateway.dev.datafund.io/?x=1",
    "https://[::1",
])
def test_refuses_any_gateway_but_staging(live_check, fake_gateway, key_file, url, capsys):
    """Only the staging host is paid: unrelated and look-alike hosts are refused (#283)."""
    assert "Refused" in _refused(live_check, [key_file, "--gateway-url", url], capsys)
    assert fake_gateway == []


@pytest.mark.parametrize("url", [
    "https://provenance-gateway.dev.datafund.io",
    "https://provenance-gateway.dev.datafund.io/",
    "https://PROVENANCE-GATEWAY.DEV.datafund.io/",
])
def test_accepts_the_staging_gateway(live_check, fake_gateway, key_file, url):
    assert live_check.main([key_file, "--gateway-url", url]) == 0
    assert [s["base_url"] for s in fake_gateway] == ["https://provenance-gateway.dev.datafund.io"] * 2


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
        f"v2 (stamp purchase): paid; transactions: {TX_V2}",
        f"v1 (upload): paid; transactions: {TX_V1}",
    ]
    assert FAKE_KEY not in out.out + out.err
    assert "cc" * 20 not in out.out + out.err  # never the wallet address


def test_v2_step_buys_a_stamp_and_v1_uploads_on_it(live_check, fake_gateway, key_file):
    """The v2 step uses a route that always charges, not the pool (#283)."""
    assert live_check.main([key_file]) == 0
    v2_client, v1_client = fake_gateway.clients
    v2_client.purchase_stamp.assert_called_once_with(size="small")
    v2_client.acquire_stamp_from_pool.assert_not_called()
    v1_client.upload_data.assert_called_once()
    assert v1_client.upload_data.call_args.args[1] == BATCH


def test_max_pay_is_the_cap_of_both_payments(live_check, fake_gateway, key_file):
    assert live_check.main([key_file, "--max-pay", "0.05"]) == 0
    assert [settings["x402_max_auto_pay_usd"] for settings in fake_gateway] == ["0.05", "0.05"]
    assert all("x402_payment_callback" not in settings for settings in fake_gateway)


def _with(live_check, monkeypatch, change):
    """Wrap the fake GatewayClient: change(client, hook) adjusts each client made."""
    original = live_check.GatewayClient

    def make(**kwargs):
        client = original(**kwargs)
        change(client, kwargs["x402_on_payment_sent"], kwargs["x402_protocol"])
        return client

    monkeypatch.setattr(live_check, "GatewayClient", make)


def test_success_without_payment_is_not_paid(live_check, fake_gateway, key_file, monkeypatch, capsys):
    """A step that succeeds without sending a payment is a failure, never "paid" (#283)."""
    def unpaid(client, hook, protocol):
        if protocol == "v2":
            client.purchase_stamp.side_effect = lambda size=None, **_: BATCH

    _with(live_check, monkeypatch, unpaid)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "v2 (stamp purchase): failed (no payment requested)"
    assert out[1] == f"v1 (upload): paid; transactions: {TX_V1}"


@pytest.mark.parametrize("label", ["v2 (stamp purchase)", "v2 (pool acquire)", "v1 (upload)"])
def test_report_success_without_payment_is_never_paid(live_check, label, capsys):
    """The rule is in _report, whatever route the step used (#283)."""
    assert live_check._report(label, True, []) is False
    assert capsys.readouterr().out == f"{label}: failed (no payment requested)\n"


def test_report_paid_needs_a_transaction_for_every_payment(live_check, capsys):
    assert live_check._report("step", True, [{"transaction": TX_V1}]) is True
    assert live_check._report("step", True, [{"transaction": TX_V1}, {"transaction": ""}]) is False
    assert live_check._report("step", True, [{}]) is False
    assert live_check._report("step", False, [{"transaction": TX_V1}]) is False
    assert capsys.readouterr().out.splitlines() == [
        f"step: paid; transactions: {TX_V1}",
        f"step: failed (payment sent; no settlement transaction reported); transactions: {TX_V1}, none reported",
        "step: failed (payment sent; no settlement transaction reported); transactions: none reported",
        f"step: failed; transactions: {TX_V1}",
    ]


def test_unpaid_v1_upload_is_not_paid(live_check, fake_gateway, key_file, monkeypatch, capsys):
    def unpaid_upload(client, hook, protocol):
        if protocol == "v1":
            client.upload_data.side_effect = lambda data, stamp_id, content_type=None: "ef" * 32

    _with(live_check, monkeypatch, unpaid_upload)
    assert live_check.main([key_file]) == 1
    assert capsys.readouterr().out.splitlines() == [
        f"v2 (stamp purchase): paid; transactions: {TX_V2}",
        "v1 (upload): failed (no payment requested)",
    ]


def test_payment_without_settlement_transaction_is_not_paid(live_check, fake_gateway, key_file,
                                                            monkeypatch, capsys):
    """A payment sent without a settlement transaction is not reported as paid (#283)."""
    def no_transaction(client, hook, protocol):
        if protocol == "v1":
            def upload(data, stamp_id, content_type=None):
                hook({"transaction": None, "payer": ADDRESS})
                return "ef" * 32
            client.upload_data.side_effect = upload

    _with(live_check, monkeypatch, no_transaction)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"v2 (stamp purchase): paid; transactions: {TX_V2}"
    assert out[1] == ("v1 (upload): failed (payment sent; no settlement transaction reported); "
                      "transactions: none reported")


def test_one_payment_without_transaction_among_several_is_not_paid(live_check, fake_gateway, key_file,
                                                                   monkeypatch, capsys):
    def two_payments(client, hook, protocol):
        if protocol == "v2":
            def purchase(size=None, **_):
                hook({"transaction": TX_V2, "payer": ADDRESS})
                hook({"transaction": None, "payer": ADDRESS})
                return BATCH
            client.purchase_stamp.side_effect = purchase

    _with(live_check, monkeypatch, two_payments)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == ("v2 (stamp purchase): failed (payment sent; no settlement transaction reported); "
                      f"transactions: {TX_V2}, none reported")


def test_v1_waits_until_the_bought_stamp_is_usable(live_check, fake_gateway, key_file, monkeypatch, capsys):
    states = [MagicMock(usable=False), None, MagicMock(usable=None), MagicMock(usable=True)]

    def slow_stamp(client, hook, protocol):
        client.get_stamp.side_effect = lambda stamp_id, **_: states.pop(0)

    _with(live_check, monkeypatch, slow_stamp)
    assert live_check.main([key_file]) == 0
    assert states == []
    assert fake_gateway.clients[1].upload_data.call_args.args[1] == BATCH


def test_v1_fails_when_the_bought_stamp_never_becomes_usable(live_check, fake_gateway, key_file,
                                                             monkeypatch, capsys):
    def never_usable(client, hook, protocol):
        client.get_stamp.return_value = MagicMock(usable=False)

    _with(live_check, monkeypatch, never_usable)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "v1 (upload): failed (stamp not usable)"
    assert all(not c.upload_data.called for c in fake_gateway.clients)
    # Checks at 0, 10, ..., 590 s: none starts at or after the 600 s deadline.
    assert sum(c.get_stamp.call_count for c in fake_gateway.clients) == 60
    assert fake_gateway.clock.slept == [10] * 59


def test_stamp_check_error_is_shown_by_type_only(live_check, fake_gateway, key_file, monkeypatch, capsys):
    def failing_check(client, hook, protocol):
        client.get_stamp.side_effect = RuntimeError(f"payer {ADDRESS} key {FAKE_KEY}")

    _with(live_check, monkeypatch, failing_check)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr()
    assert "v1 (upload): failed (RuntimeError)" in out.out
    assert ADDRESS not in out.out + out.err and FAKE_KEY not in out.out + out.err


def test_stamp_id_skips_the_wait(live_check, fake_gateway, key_file):
    stamp = "cd" * 32
    assert live_check.main([key_file, "--stamp-id", stamp]) == 0
    v2_client, v1_client = fake_gateway.clients
    v2_client.purchase_stamp.assert_called_once()  # the v2 payment is still made
    assert not v2_client.get_stamp.called and not v1_client.get_stamp.called
    assert v1_client.upload_data.call_args.args[1] == stamp


def test_error_is_shown_by_type_only(live_check, fake_gateway, key_file, monkeypatch, capsys):
    original = live_check.GatewayClient

    def failing(**kwargs):
        client = original(**kwargs)
        client.purchase_stamp.side_effect = RuntimeError("payer 0x" + "cc" * 20)
        return client

    monkeypatch.setattr(live_check, "GatewayClient", failing)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr().out
    assert "v2 (stamp purchase): failed (RuntimeError)" in out
    assert "v1 (upload): skipped" in out
    assert "cc" * 20 not in out


def test_v1_error_is_shown_by_type_only(live_check, fake_gateway, key_file, monkeypatch, capsys):
    """An error that names the payer or holds the key is shown by its type, in either step."""
    def failing_upload(client, hook, protocol):
        if protocol == "v1":
            def upload(data, stamp_id, content_type=None):
                hook({"transaction": TX_V1, "payer": ADDRESS})
                raise ValueError(f"payer {ADDRESS} key {FAKE_KEY}")
            client.upload_data.side_effect = upload

    _with(live_check, monkeypatch, failing_upload)
    assert live_check.main([key_file]) == 1
    out = capsys.readouterr()
    assert out.out.splitlines()[1] == f"v1 (upload): failed (ValueError); transactions: {TX_V1}"
    assert ADDRESS not in out.out + out.err and FAKE_KEY not in out.out + out.err


def test_refuses_a_client_not_on_base_sepolia(live_check, monkeypatch, key_file, capsys):
    client = MagicMock()
    client._get_x402_client.return_value = MagicMock(network="base", protocol="v2")
    monkeypatch.setattr(live_check, "GatewayClient", lambda **kwargs: client)
    assert "base-sepolia" in _refused(live_check, [key_file], capsys)
    client.purchase_stamp.assert_not_called()
    client.acquire_stamp_from_pool.assert_not_called()


@pytest.mark.parametrize("network,protocol", [("base", "v1"), ("base-sepolia", "v2")])
def test_refuses_a_v1_client_not_on_base_sepolia_v1(live_check, fake_gateway, key_file, monkeypatch,
                                                    capsys, network, protocol):
    """The check is made for the second client too, before its payment is sent."""
    def wrong_v1(client, hook, made_protocol):
        if made_protocol == "v1":
            client._get_x402_client.return_value = MagicMock(network=network, protocol=protocol)

    _with(live_check, monkeypatch, wrong_v1)
    assert "base-sepolia" in _refused(live_check, [key_file], capsys)
    assert not fake_gateway.clients[1].upload_data.called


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
