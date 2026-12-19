"""The CLI says which .env file it loaded and which payment settings came from it."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

PAYMENT_SETTINGS = ("X402_ENABLED", "X402_AUTO_PAY", "X402_MAX_AUTO_PAY_USD", "PROVENANCE_GATEWAY_URL")


def _env():
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CHAIN_", "PROVENANCE_", "X402_", "SWARM_")) and k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(ROOT)  # this checkout, not another installed copy
    return env


def _run_cli(args, cwd, env, script_dir):
    script = script_dir / "_cli_notice.py"
    script.write_text("import sys\nfrom swarm_provenance_cli.cli import app\n"
                      "sys.argv = ['swarm-prov-upload'] + %r\napp()\n" % (args,))
    return subprocess.run([sys.executable, str(script)], cwd=str(cwd), env=env,
                          capture_output=True, text=True, timeout=120)


def test_payment_settings_from_parent_dotenv_are_announced(tmp_path):
    parent = tmp_path / "parent"
    child = parent / "work"
    child.mkdir(parents=True)
    dotenv = parent / ".env"
    dotenv.write_text("X402_ENABLED=true\nX402_AUTO_PAY=true\nX402_MAX_AUTO_PAY_USD=5\n"
                      "PROVENANCE_GATEWAY_URL=https://gateway.example.invalid\n")

    result = _run_cli(["x402", "status"], child, _env(), tmp_path)

    assert result.returncode == 0, result.stderr
    assert str(dotenv) in result.stderr
    for name in PAYMENT_SETTINGS:
        assert name in result.stderr


def test_network_pay_to_pin_and_keys_from_dotenv_are_named_never_their_values(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    # Placeholder values, not keys: built here so no key-shaped literal is in the source
    x402_key = "0x" + "c1" * 32
    wallet_key = "0x" + "d2" * 32
    legacy_key = "0x" + "e3" * 32
    pay_to = "0x" + "f4" * 20
    values = {
        "X402_NETWORK": "base-sepolia",
        "X402_EXPECTED_PAY_TO": pay_to,
        "X402_PRIVATE_KEY": x402_key,
        "PROVENANCE_WALLET_KEY": wallet_key,
        "SWARM_X402_PRIVATE_KEY": legacy_key,
    }
    (work / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))

    result = _run_cli(["x402", "status"], work, _env(), tmp_path)

    assert result.returncode == 0, result.stderr
    notice = [line for line in result.stderr.splitlines() if line.startswith("Payment settings taken")]
    assert len(notice) == 1, result.stderr
    for name in values:
        assert name in notice[0]
    for secret in (x402_key, wallet_key, legacy_key):
        for text in (result.stdout, result.stderr):
            assert secret[2:18] not in text
    # The notice names settings only; the pin's value appears only where x402 status shows it
    assert pay_to not in result.stderr


@pytest.mark.parametrize("pointer_from_env", [False, True])
def test_custom_key_variables_from_dotenv_are_named_never_their_values(tmp_path, pointer_from_env):
    work = tmp_path / "work"
    work.mkdir()
    x402_key = "0x" + "a5" * 32
    chain_key = "0x" + "b6" * 32
    pointers = {"X402_PRIVATE_KEY_ENV": "MY_X402_KEY", "CHAIN_WALLET_KEY_ENV": "MY_CHAIN_KEY"}
    lines = {"MY_X402_KEY": x402_key, "MY_CHAIN_KEY": chain_key}
    env = _env()
    if pointer_from_env:
        env.update(pointers)  # the pointers come from the environment, the keys from the file
    else:
        lines.update(pointers)
    (work / ".env").write_text("".join(f"{k}={v}\n" for k, v in lines.items()))

    result = _run_cli(["x402", "status"], work, env, tmp_path)

    assert result.returncode == 0, result.stderr
    notice = [line for line in result.stderr.splitlines() if line.startswith("Payment settings taken")]
    assert len(notice) == 1, result.stderr
    assert "MY_X402_KEY" in notice[0]
    assert "MY_CHAIN_KEY" in notice[0]
    assert ("X402_PRIVATE_KEY_ENV" in notice[0]) is not pointer_from_env
    for secret in (x402_key, chain_key):
        for text in (result.stdout, result.stderr):
            assert secret[2:18] not in text


def test_custom_key_variable_already_in_environment_is_not_attributed_to_dotenv(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / ".env").write_text("X402_PRIVATE_KEY_ENV=MY_X402_KEY\nMY_X402_KEY=" + "0x" + "a5" * 32 + "\n")
    env = _env()
    env["MY_X402_KEY"] = "0x" + "c7" * 32

    result = _run_cli(["x402", "status"], work, env, tmp_path)

    assert result.returncode == 0, result.stderr
    assert "MY_X402_KEY" not in result.stderr
    assert "a5a5a5a5a5a5a5a5" not in result.stderr + result.stdout
    assert "c7c7c7c7c7c7c7c7" not in result.stderr + result.stdout


def test_key_shaped_pointer_is_never_named(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    key_as_name = "e8" * 32
    (work / ".env").write_text(f"CHAIN_WALLET_KEY_ENV={key_as_name}\n{key_as_name}=x\n")

    result = _run_cli(["x402", "status"], work, _env(), tmp_path)

    assert result.returncode == 0, result.stderr
    assert "CHAIN_WALLET_KEY_ENV" in result.stderr
    assert "e8e8e8e8e8e8e8e8" not in result.stderr + result.stdout


def test_json_command_with_dotenv_prints_one_json_document_and_the_notice_on_stderr(tmp_path):
    pytest.importorskip("web3")
    import json

    work = tmp_path / "work"
    work.mkdir()
    dotenv = work / ".env"
    # An unroutable local RPC: the command fails on the missing wallet key before any call
    dotenv.write_text("X402_MAX_AUTO_PAY_USD=0.4242\nCHAIN_RPC_URL=http://127.0.0.1:9/rpc-secret-path\n")
    env = _env()
    env.pop("PROVENANCE_WALLET_KEY", None)

    result = _run_cli(["chain", "balance", "--json"], work, env, tmp_path)

    assert result.returncode == 1, result.stderr
    document = json.loads(result.stdout)  # exactly one JSON document on stdout
    assert document["error"] == "configuration_error"
    assert f"Loaded settings from {dotenv}" in result.stderr
    assert "X402_MAX_AUTO_PAY_USD" in result.stderr
    assert "Loaded settings" not in result.stdout
    for value in ("0.4242", "rpc-secret-path"):
        assert value not in result.stdout + result.stderr


def test_setting_already_in_environment_is_not_attributed_to_dotenv(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    dotenv = work / ".env"
    dotenv.write_text("X402_AUTO_PAY=true\nFREE_TIER=false\n")
    env = _env()
    env["X402_AUTO_PAY"] = "false"

    result = _run_cli(["x402", "status"], work, env, tmp_path)

    assert result.returncode == 0, result.stderr
    assert str(dotenv) in result.stderr
    assert "X402_AUTO_PAY" not in result.stderr


# --- A key put into CHAIN_WALLET_KEY_ENV by mistake is never printed ---------

KEY_AS_CHAIN_KEY_NAME = "0x" + "e" * 64


@pytest.mark.parametrize("args", [["chain", "balance"], ["chain", "balance", "--json"]])
def test_chain_key_env_holding_a_key_is_never_printed(monkeypatch, args):
    pytest.importorskip("web3")
    from typer.testing import CliRunner
    from swarm_provenance_cli.cli import app, _chain_config

    monkeypatch.delenv("PROVENANCE_WALLET_KEY", raising=False)
    monkeypatch.delenv(KEY_AS_CHAIN_KEY_NAME, raising=False)
    monkeypatch.setitem(_chain_config, "wallet_key_env", KEY_AS_CHAIN_KEY_NAME)

    result = CliRunner().invoke(app, args)

    assert result.exit_code == 1
    assert "e" * 16 not in result.output
    assert "e" * 16 not in result.stdout
    assert "CHAIN_WALLET_KEY_ENV" in result.output


def test_chain_wallet_error_never_contains_key_shaped_env_name(monkeypatch):
    pytest.importorskip("eth_account")
    from swarm_provenance_cli.chain.wallet import ChainWallet
    from swarm_provenance_cli.exceptions import ChainConfigurationError

    monkeypatch.delenv(KEY_AS_CHAIN_KEY_NAME[2:], raising=False)
    with pytest.raises(ChainConfigurationError) as exc_info:
        ChainWallet(private_key_env=KEY_AS_CHAIN_KEY_NAME[2:])

    assert "e" * 16 not in str(exc_info.value)
    assert "CHAIN_WALLET_KEY_ENV" in str(exc_info.value)


# --- Chain settings from the settings file are named too (#290) ---------------

CHAIN_SETTINGS = ("CHAIN_NAME", "CHAIN_RPC_URL", "CHAIN_RPC_URLS", "CHAIN_CONTRACT")
CHAIN_RPC_KEY = "ab12" * 8
CHAIN_CONTRACT_VALUE = "0x" + "9c" * 20


def _write_chain_settings(folder):
    (folder / ".env").write_text(
        "CHAIN_NAME=base\n"
        f"CHAIN_RPC_URL=https://rpc-primary.example.invalid/v2/{CHAIN_RPC_KEY}\n"
        "CHAIN_RPC_URLS=https://rpc-fallback.example.invalid/key-in-path\n"
        f"CHAIN_CONTRACT={CHAIN_CONTRACT_VALUE}\n"
    )


def _chain_notice(stderr):
    lines = [line for line in stderr.splitlines() if line.startswith("Chain settings taken")]
    assert len(lines) == 1, stderr
    return lines[0]


def test_chain_settings_from_settings_file_are_named_never_their_values(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _write_chain_settings(work)

    result = _run_cli(["x402", "status"], work, _env(), tmp_path)

    assert result.returncode == 0, result.stderr
    notice = _chain_notice(result.stderr)
    for name in CHAIN_SETTINGS:
        assert name in notice
    # Chain settings are not payment settings
    assert not any(line.startswith("Payment settings taken") for line in result.stderr.splitlines())
    for value in (CHAIN_RPC_KEY, "rpc-primary", "rpc-fallback", "key-in-path", CHAIN_CONTRACT_VALUE):
        assert value not in result.stdout + result.stderr


def test_chain_setting_already_in_environment_is_not_attributed_to_settings_file(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _write_chain_settings(work)
    env = _env()
    env["CHAIN_NAME"] = "base-sepolia"
    env["CHAIN_RPC_URLS"] = "https://rpc-env.example.invalid"

    result = _run_cli(["x402", "status"], work, env, tmp_path)

    assert result.returncode == 0, result.stderr
    notice = _chain_notice(result.stderr)
    assert "CHAIN_RPC_URL," in notice or notice.endswith("CHAIN_RPC_URL")
    assert "CHAIN_CONTRACT" in notice
    assert "CHAIN_NAME" not in notice
    assert "CHAIN_RPC_URLS" not in notice
    for value in (CHAIN_RPC_KEY, "rpc-primary", "rpc-env", CHAIN_CONTRACT_VALUE):
        assert value not in result.stdout + result.stderr
