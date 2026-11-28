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
    script.write_text("import sys\nfrom swarm_provenance_uploader.cli import app\n"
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
    from swarm_provenance_uploader.cli import app, _chain_config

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
    from swarm_provenance_uploader.chain.wallet import ChainWallet
    from swarm_provenance_uploader.exceptions import ChainConfigurationError

    monkeypatch.delenv(KEY_AS_CHAIN_KEY_NAME[2:], raising=False)
    with pytest.raises(ChainConfigurationError) as exc_info:
        ChainWallet(private_key_env=KEY_AS_CHAIN_KEY_NAME[2:])

    assert "e" * 16 not in str(exc_info.value)
    assert "CHAIN_WALLET_KEY_ENV" in str(exc_info.value)
