"""The printed `chain wait` command repeats the chain settings of the write (#290).

It must have the same effect in a new shell, and it must never print a
secret: an RPC URL that can hold a key is named in a note instead.

No test reads a real .env: the chain settings and their sources are set
with monkeypatch.
"""

import json
import shlex

import pytest
from typer.testing import CliRunner

from swarm_provenance_cli import cli, config
from swarm_provenance_cli.cli import _chain_config, app
from swarm_provenance_cli.exceptions import (
    ChainConnectionError,
    ReceiptTimeoutError,
    TransactionOutcomeUnknownError,
)

runner = CliRunner()

TX = "0x" + "e5" * 32
DATA_HASH = "b5d4ea763a1396676771151158461f73678f1676166acd06a0a18600b85de8a4"
CONTRACT = "0x" + "cd" * 20
RPC_KEY = "WAITKEYWAITKEYWAITKEY"
RPC_WITH_KEY = f"https://base-sepolia.g.alchemy.example/v2/{RPC_KEY}"
RPC_PLAIN = "http://127.0.0.1:8545"


@pytest.fixture(autouse=True)
def chain_defaults(monkeypatch):
    """Default chain settings, whatever the environment of the test run holds."""
    for name in ("CHAIN_NAME", "CHAIN_RPC_URL", "CHAIN_RPC_URLS", "CHAIN_CONTRACT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(_chain_config, "chain", "base-sepolia")
    monkeypatch.setitem(_chain_config, "rpc_url", None)
    monkeypatch.setitem(_chain_config, "rpc_fallbacks", None)
    monkeypatch.setitem(_chain_config, "contract", None)
    monkeypatch.setitem(_chain_config, "explorer_url", None)
    monkeypatch.setitem(_chain_config, "gas_limit", None)
    monkeypatch.setitem(_chain_config, "gas_limit_error", None)
    monkeypatch.setattr(config, "DOTENV_CHAIN_SETTINGS", [], raising=False)


def _outcome_unknown():
    return TransactionOutcomeUnknownError(
        "Outcome unknown: connection reset",
        tx_hash=TX,
        event_name="DataAccessed",
        expected_count=1,
        contract_address=CONTRACT,
        explorer_url=None,
        reason="connection reset",
    )


def _receipt_timeout():
    return ReceiptTimeoutError(
        f"Not confirmed: {TX}",
        tx_hash=TX,
        event_name="DataRegistered",
        expected_count=2,
        contract_address=CONTRACT,
        explorer_url=None,
        timeout=120,
    )


def _access(mocker, args, error=None):
    client = mocker.MagicMock()
    client.access.side_effect = error or _outcome_unknown()
    mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=client)
    return runner.invoke(app, args + ["chain", "access", DATA_HASH])


def _access_json(mocker, args, error=None):
    client = mocker.MagicMock()
    client.access.side_effect = error or _outcome_unknown()
    mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=client)
    result = runner.invoke(app, args + ["chain", "access", DATA_HASH, "--json"])
    assert result.exit_code == 3, result.output
    # The default runner mixes stderr (the settings notice) into stdout
    return result, json.loads(result.stdout[result.stdout.index("{"):])


def _wait_line(output):
    lines = [line for line in output.splitlines() if "Wait for it:" in line]
    assert len(lines) == 1, output
    return lines[0].split("Wait for it:", 1)[1].strip()


# --- The chain is always pinned ---------------------------------------------

def test_default_chain_is_pinned_text_and_json(mocker):
    result = _access(mocker, [])
    assert result.exit_code == 3, result.output
    command = _wait_line(result.output)
    assert command == f"swarm-prov-upload --chain base-sepolia chain wait {TX} --event DataAccessed"
    assert "Before you run" not in result.output

    _, data = _access_json(mocker, [])
    assert data["wait_command"] == command
    assert data["wait_command_note"] is None


def test_chain_option_is_repeated(mocker):
    result = _access(mocker, ["--chain", "base"])
    assert result.exit_code == 3, result.output
    assert _wait_line(result.output).startswith("swarm-prov-upload --chain base chain wait ")


def test_chain_from_environment_is_repeated(mocker, monkeypatch):
    # CHAIN_NAME=base from the environment or a .env: a new shell elsewhere may not have it
    monkeypatch.setitem(_chain_config, "chain", "base")
    _, data = _access_json(mocker, [])
    assert data["wait_command"] == f"swarm-prov-upload --chain base chain wait {TX} --event DataAccessed"


def test_receipt_timeout_keeps_count(mocker):
    result = _access(mocker, ["--chain", "base-sepolia"], error=_receipt_timeout())
    assert result.exit_code == 3, result.output
    assert _wait_line(result.output) == (
        f"swarm-prov-upload --chain base-sepolia chain wait {TX} --event DataRegistered --count 2"
    )


# --- The RPC URL ---------------------------------------------------------------

def test_plain_chain_rpc_option_is_repeated(mocker):
    args = ["--chain", "base-sepolia", "--chain-rpc", RPC_PLAIN]
    result = _access(mocker, args)
    assert result.exit_code == 3, result.output
    command = _wait_line(result.output)
    assert command == (
        f"swarm-prov-upload --chain base-sepolia --chain-rpc {RPC_PLAIN} "
        f"chain wait {TX} --event DataAccessed"
    )
    # Copy-paste runnable: the shell gives back the same arguments
    assert shlex.split(command)[1:] == args + ["chain", "wait", TX, "--event", "DataAccessed"]

    _, data = _access_json(mocker, args)
    assert data["wait_command"] == command
    assert data["wait_command_note"] is None


def test_chain_rpc_option_with_key_is_never_printed(mocker):
    result = _access(mocker, ["--chain-rpc", RPC_WITH_KEY])
    assert result.exit_code == 3, result.output
    assert RPC_KEY not in result.output
    assert "alchemy" not in result.output
    command = _wait_line(result.output)
    # No broken command: no redacted URL in it, so it runs as printed
    assert "--chain-rpc" not in command
    assert "…" not in command
    assert command == f"swarm-prov-upload --chain base-sepolia chain wait {TX} --event DataAccessed"
    note = [line for line in result.output.splitlines() if "Before you run" in line]
    assert len(note) == 1, result.output
    assert "CHAIN_RPC_URL" in note[0]
    assert "--chain-rpc" in note[0]

    result, data = _access_json(mocker, ["--chain-rpc", RPC_WITH_KEY])
    assert RPC_KEY not in result.stdout
    assert "--chain-rpc" not in data["wait_command"]
    assert "CHAIN_RPC_URL" in data["wait_command_note"]
    assert "--chain-rpc" in data["wait_command_note"]
    assert RPC_KEY not in data["wait_command_note"]


@pytest.mark.parametrize("url", [
    "https://user:pass@rpc.example.org",
    "https://rpc.example.org/?apikey=abc123",
    "https://rpc.example.org#frag",
])
def test_rpc_url_with_credentials_query_or_fragment_is_not_printed(mocker, url):
    result, data = _access_json(mocker, ["--chain-rpc", url])
    assert "--chain-rpc" not in data["wait_command"]
    assert "CHAIN_RPC_URL" in data["wait_command_note"]
    for part in ("pass", "abc123", "frag"):
        assert part not in result.stdout


def test_rpc_url_from_environment_printable_is_added(mocker, monkeypatch):
    monkeypatch.setitem(_chain_config, "rpc_url", RPC_PLAIN)
    _, data = _access_json(mocker, [])
    assert data["wait_command"] == (
        f"swarm-prov-upload --chain base-sepolia --chain-rpc {RPC_PLAIN} "
        f"chain wait {TX} --event DataAccessed"
    )
    assert data["wait_command_note"] is None


def test_rpc_url_from_environment_with_key_names_the_environment(mocker, monkeypatch):
    monkeypatch.setitem(_chain_config, "rpc_url", RPC_WITH_KEY)
    result, data = _access_json(mocker, [])
    assert RPC_KEY not in result.stdout
    assert "--chain-rpc" not in data["wait_command"]
    assert "CHAIN_RPC_URL" in data["wait_command_note"]
    assert "the environment" in data["wait_command_note"]


def test_rpc_url_from_dotenv_with_key_names_the_file(mocker, monkeypatch, tmp_path):
    dotenv = tmp_path / ".env"  # never created or read: only its path is named
    monkeypatch.setitem(_chain_config, "rpc_url", RPC_WITH_KEY)
    monkeypatch.setattr(config, "DOTENV_PATH", str(dotenv))
    monkeypatch.setattr(config, "DOTENV_CHAIN_SETTINGS", ["CHAIN_RPC_URL"], raising=False)
    result, data = _access_json(mocker, [])
    assert RPC_KEY not in result.stdout
    assert "CHAIN_RPC_URL" in data["wait_command_note"]
    assert str(dotenv) in data["wait_command_note"]


# --- Settings that no option can express --------------------------------------

def test_contract_is_named_in_the_note(mocker, monkeypatch):
    monkeypatch.setitem(_chain_config, "contract", CONTRACT)
    result = _access(mocker, [])
    assert result.exit_code == 3, result.output
    note = [line for line in result.output.splitlines() if "Before you run" in line]
    assert len(note) == 1, result.output
    assert f"CHAIN_CONTRACT={CONTRACT}" in note[0]
    assert "the environment" in note[0]

    _, data = _access_json(mocker, [])
    assert f"CHAIN_CONTRACT={CONTRACT}" in data["wait_command_note"]


def test_preset_contract_is_not_named(mocker, monkeypatch):
    """CHAIN_CONTRACT set to the preset address: a shell without it uses the same contract."""
    from swarm_provenance_cli.chain.provider import CHAIN_PRESETS

    preset = CHAIN_PRESETS["base-sepolia"]["contract_address"]
    monkeypatch.setitem(_chain_config, "contract", preset.lower())
    result = _access(mocker, [])
    assert "CHAIN_CONTRACT" not in result.output
    _, data = _access_json(mocker, [])
    assert data["wait_command_note"] is None


def test_preset_contract_of_another_chain_is_named(mocker, monkeypatch):
    """Only the preset of the active chain is skipped: the base-sepolia address on base is named."""
    from swarm_provenance_cli.chain.provider import CHAIN_PRESETS

    other = CHAIN_PRESETS["base-sepolia"]["contract_address"]
    monkeypatch.setitem(_chain_config, "chain", "base")
    monkeypatch.setitem(_chain_config, "contract", other)
    _, data = _access_json(mocker, [])
    assert data["wait_command"].startswith("swarm-prov-upload --chain base chain wait ")
    assert f"CHAIN_CONTRACT={other}" in data["wait_command_note"]


FALLBACK_KEY = "FALLBACKKEYFALLBACK"
FALLBACKS = [f"https://fb1.example.org/v2/{FALLBACK_KEY}", "https://fb2.example.org"]


def test_fallback_rpc_urls_are_named_never_their_values(mocker, monkeypatch):
    # Explicit fallbacks replace the preset ones, so a clean shell would try other RPCs
    monkeypatch.setitem(_chain_config, "rpc_fallbacks", FALLBACKS)
    result = _access(mocker, [])
    assert result.exit_code == 3, result.output
    note = [line for line in result.output.splitlines() if "Before you run" in line]
    assert len(note) == 1, result.output
    assert "CHAIN_RPC_URLS" in note[0]
    assert "the environment" in note[0]
    for text in (FALLBACK_KEY, "fb1.example.org", "fb2.example.org"):
        assert text not in result.output

    result, data = _access_json(mocker, [])
    assert "CHAIN_RPC_URLS" in data["wait_command_note"]
    assert "--chain-rpc" not in data["wait_command"]
    for text in (FALLBACK_KEY, "fb1.example.org", "fb2.example.org"):
        assert text not in result.stdout


def test_fallback_rpc_urls_from_settings_file_name_the_file(mocker, monkeypatch, tmp_path):
    settings = tmp_path / "settings"  # never created or read: only its path is named
    monkeypatch.setitem(_chain_config, "rpc_fallbacks", FALLBACKS)
    monkeypatch.setattr(config, "DOTENV_PATH", str(settings))
    monkeypatch.setattr(config, "DOTENV_CHAIN_SETTINGS", ["CHAIN_RPC_URLS"])
    result, data = _access_json(mocker, [])
    assert "CHAIN_RPC_URLS" in data["wait_command_note"]
    assert f"the settings file {settings}" in data["wait_command_note"]
    assert FALLBACK_KEY not in result.stdout


def test_chain_name_that_chain_option_does_not_accept_is_named_in_the_note(mocker, monkeypatch):
    monkeypatch.setitem(_chain_config, "chain", "localhost")
    monkeypatch.setitem(_chain_config, "rpc_url", RPC_PLAIN)
    _, data = _access_json(mocker, [])
    assert "--chain " not in data["wait_command"]
    assert data["wait_command"] == (
        f"swarm-prov-upload --chain-rpc {RPC_PLAIN} chain wait {TX} --event DataAccessed"
    )
    assert "CHAIN_NAME=localhost" in data["wait_command_note"]


# --- chain wait itself ----------------------------------------------------------

def _wait_client(mocker, error):
    client = mocker.MagicMock()
    client.wait_for_transaction.side_effect = error
    client._provider.get_explorer_tx_url.return_value = None
    mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=client)
    return client


def test_chain_wait_connection_failure_repeats_the_settings(mocker):
    _wait_client(mocker, ChainConnectionError("refused", rpc_url=RPC_PLAIN))
    args = ["--chain", "base", "--chain-rpc", RPC_PLAIN]

    result = runner.invoke(app, args + ["chain", "wait", TX, "--event", "DataRegistered"])
    assert result.exit_code == 3, result.output
    expected = (
        f"swarm-prov-upload --chain base --chain-rpc {RPC_PLAIN} "
        f"chain wait {TX} --event DataRegistered"
    )
    assert expected in result.output

    result = runner.invoke(app, args + ["chain", "wait", TX, "--event", "DataRegistered", "--json"])
    data = json.loads(result.stdout)
    assert data["wait_command"] == expected
    assert data["wait_command_note"] is None


def test_chain_wait_connection_failure_with_key_rpc(mocker):
    _wait_client(mocker, ChainConnectionError("refused", rpc_url=RPC_WITH_KEY))

    result = runner.invoke(app, ["--chain-rpc", RPC_WITH_KEY, "chain", "wait", TX])
    assert result.exit_code == 3, result.output
    assert RPC_KEY not in result.output
    assert f"swarm-prov-upload --chain base-sepolia chain wait {TX}" in result.output
    assert "CHAIN_RPC_URL" in result.output

    result = runner.invoke(app, ["--chain-rpc", RPC_WITH_KEY, "chain", "wait", TX, "--json"])
    data = json.loads(result.stdout)
    assert RPC_KEY not in result.stdout
    assert "--chain-rpc" not in data["wait_command"]
    assert "CHAIN_RPC_URL" in data["wait_command_note"]


def test_chain_wait_receipt_timeout_repeats_the_settings(mocker):
    _wait_client(mocker, _receipt_timeout())
    result = runner.invoke(app, ["--chain", "base", "chain", "wait", TX,
                                 "--event", "DataRegistered", "--count", "2"])
    assert result.exit_code == 3, result.output
    assert _wait_line(result.output) == (
        f"swarm-prov-upload --chain base chain wait {TX} --event DataRegistered --count 2"
    )


def test_option_source_does_not_leak_into_the_next_command(mocker, monkeypatch):
    """--chain-rpc of one invocation is not named as the source in the next one."""
    _access_json(mocker, ["--chain-rpc", RPC_WITH_KEY])
    # The next command runs without the option; the value now stands for the environment
    monkeypatch.setitem(_chain_config, "rpc_url", RPC_WITH_KEY)
    _, data = _access_json(mocker, [])
    assert "--chain-rpc" not in data["wait_command_note"]
    assert "the environment" in data["wait_command_note"]


# --- The settings notice names chain settings (#290) ---------------------------

def test_notice_names_chain_settings_on_their_own_line(mocker, monkeypatch, tmp_path):
    """main() prints the chain names that config recorded; config itself is
    monkeypatched, so no settings file is created or read."""
    monkeypatch.setattr(config, "DOTENV_PATH", str(tmp_path / "settings"))
    monkeypatch.setattr(config, "DOTENV_PAYMENT_SETTINGS", ["X402_ENABLED"])
    monkeypatch.setattr(config, "DOTENV_CHAIN_SETTINGS", ["CHAIN_NAME", "CHAIN_RPC_URL"], raising=False)

    result = _access(mocker, [])

    lines = result.output.splitlines()
    assert "Payment settings taken from that file: X402_ENABLED" in lines
    assert "Chain settings taken from that file: CHAIN_NAME, CHAIN_RPC_URL" in lines


@pytest.mark.parametrize("args, listed", [
    (["--chain", "base-sepolia"], "CHAIN_RPC_URL, CHAIN_CONTRACT"),
    (["--chain-rpc", RPC_PLAIN], "CHAIN_NAME, CHAIN_CONTRACT"),
])
def test_notice_leaves_out_a_setting_that_an_option_replaces(mocker, monkeypatch, tmp_path, args, listed):
    monkeypatch.setattr(config, "DOTENV_PATH", str(tmp_path / "settings"))
    monkeypatch.setattr(config, "DOTENV_CHAIN_SETTINGS", ["CHAIN_NAME", "CHAIN_RPC_URL", "CHAIN_CONTRACT"])

    result = _access(mocker, args)

    assert f"Chain settings taken from that file: {listed}" in result.output.splitlines()


def test_no_chain_notice_when_options_replace_every_chain_setting(mocker, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DOTENV_PATH", str(tmp_path / "settings"))
    monkeypatch.setattr(config, "DOTENV_CHAIN_SETTINGS", ["CHAIN_NAME", "CHAIN_RPC_URL"])
    result = _access(mocker, ["--chain", "base", "--chain-rpc", RPC_PLAIN])
    assert "Chain settings taken" not in result.output


def test_no_chain_notice_without_chain_settings(mocker, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DOTENV_PATH", str(tmp_path / "settings"))
    result = _access(mocker, [])
    assert "Chain settings taken" not in result.output


def test_chain_setting_names_cover_the_issue():
    assert set(config.CHAIN_SETTING_NAMES) == {
        "CHAIN_NAME", "CHAIN_RPC_URL", "CHAIN_RPC_URLS", "CHAIN_CONTRACT"}


def test_wait_command_helper_without_hash():
    assert cli._wait_command(_outcome_unknown().__class__(
        "x", tx_hash=None, event_name="DataAccessed", expected_count=1,
        contract_address=CONTRACT, explorer_url=None,
    )) is None
