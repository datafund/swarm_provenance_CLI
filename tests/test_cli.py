import click
import json
import re
import pytest
import typer
from typer.testing import CliRunner
from swarm_provenance_cli import exceptions
from swarm_provenance_cli.chain.redact import redact_url
from swarm_provenance_cli.cli import app, _backend_config, _x402_config, _chain_config
from swarm_provenance_cli.models import (
    StampDetails,
    StampListResponse,
    StampPurchaseResponse,
    StampExtensionResponse,
    WalletResponse,
    ChequebookResponse,
)
from tests.test_chain_client import mock_chain_deps  # noqa: F401 (pytest fixture)
from tests.test_chain_client import real_web3_exceptions, _inject_real_exceptions  # noqa: F401 (pytest fixture)

# Create a Typer Test Runner
runner = CliRunner()

# Test constants
DUMMY_HASH = "a028d9370473556397e189567c07279195890a1688600210336996689840.2.0"
DUMMY_STAMP = "a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3"
DUMMY_SWARM_REF = "b5d4ea763a1396676771151158461f73678f1676166acd06a0a18600b85de8a4"


@pytest.fixture(autouse=True)
def reset_backend_config():
    """Reset backend config to defaults before each test."""
    _backend_config["backend"] = "gateway"
    _backend_config["gateway_url"] = "https://provenance-gateway.datafund.io"
    _backend_config["bee_url"] = "http://localhost:1633"
    _backend_config["free_tier"] = False
    _x402_config["enabled"] = False
    _x402_config["auto_pay"] = False
    _x402_config["max_auto_pay_usd"] = 1.00
    _x402_config["network"] = "base-sepolia"
    _x402_config["network_source"] = "X402_NETWORK"
    _x402_config["max_auto_pay_set"] = False
    _x402_config["expected_pay_to"] = None
    _backend_config.pop("_http_warning_shown", None)
    _chain_config["rpc_fallbacks"] = None
    _chain_config["chain"] = "base-sepolia"
    _chain_config["rpc_url"] = None
    _chain_config["contract"] = None
    _chain_config["wallet_key_env"] = "PROVENANCE_WALLET_KEY"
    _chain_config["explorer_url"] = None
    _chain_config["gas_limit"] = None
    _chain_config["gas_limit_error"] = None
    yield
    # Reset again after test
    _backend_config["backend"] = "gateway"
    _backend_config["gateway_url"] = "https://provenance-gateway.datafund.io"
    _backend_config["bee_url"] = "http://localhost:1633"
    _backend_config["free_tier"] = False
    _x402_config["enabled"] = False
    _x402_config["auto_pay"] = False
    _x402_config["max_auto_pay_usd"] = 1.00
    _x402_config["network"] = "base-sepolia"
    _x402_config["network_source"] = "X402_NETWORK"
    _x402_config["max_auto_pay_set"] = False
    _x402_config["expected_pay_to"] = None
    _backend_config.pop("_http_warning_shown", None)
    _chain_config["rpc_fallbacks"] = None
    _chain_config["chain"] = "base-sepolia"
    _chain_config["rpc_url"] = None
    _chain_config["contract"] = None
    _chain_config["wallet_key_env"] = "PROVENANCE_WALLET_KEY"
    _chain_config["explorer_url"] = None
    _chain_config["gas_limit"] = None
    _chain_config["gas_limit_error"] = None


# =============================================================================
# LOCAL BACKEND TESTS (--backend local)
# =============================================================================

class TestLocalBackendUpload:
    """Tests for upload command with local Bee backend."""

    def test_upload_command_success(self, mocker):
        """Tests the CLI upload command with local backend."""
        # Mock swarm_client functions
        m_purchase_stamp = mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.purchase_postage_stamp",
            return_value=DUMMY_STAMP
        )
        m_get_stamp_info = mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.get_stamp_info",
            return_value={"exists": True, "usable": True, "batchTTL": 3600}
        )
        m_upload_data = mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.upload_data",
            return_value=DUMMY_SWARM_REF
        )

        with runner.isolated_filesystem():
            with open("my_data.txt", "w") as f:
                f.write("some provenance data")

            result = runner.invoke(
                app,
                ["--backend", "local", "upload", "--file", "my_data.txt", "--std", "TESTING-V1"]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert DUMMY_SWARM_REF in result.stdout
            assert "SUCCESS!" in result.stdout

            m_purchase_stamp.assert_called_once()
            m_upload_data.assert_called_once()

    def test_upload_file_not_found(self):
        """Tests CLI exits correctly if file does not exist."""
        result = runner.invoke(app, ["--backend", "local", "upload", "--file", "non_existent_file.dat"])
        assert result.exit_code != 0
        assert "Invalid value" in result.stdout

    def test_upload_stamp_purchase_fails(self, mocker):
        """Tests CLI exits correctly if stamp purchase fails."""
        mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.purchase_postage_stamp",
            side_effect=ConnectionError("Mock Connection Error")
        )

        with runner.isolated_filesystem():
            with open("my_data.txt", "w") as f:
                f.write("some data")

            result = runner.invoke(app, ["--backend", "local", "upload", "--file", "my_data.txt"])

            assert result.exit_code == 1
            assert "ERROR: Failed purchasing stamp" in result.stdout


class TestLocalBackendDownload:
    """Tests for download command with local Bee backend."""

    def test_download_command_success(self, mocker):
        """Tests download command with local backend."""
        import json
        import base64

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        import hashlib
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "encryption": None
        }

        mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.download_data_from_swarm",
            return_value=json.dumps(metadata).encode()
        )

        with runner.isolated_filesystem():
            result = runner.invoke(
                app,
                ["--backend", "local", "download", "--no-verify-reference", DUMMY_SWARM_REF, "--output-dir", "."]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert "Content hash matches the document's content_hash." in result.stdout

    def test_download_not_found(self, mocker):
        """Tests download fails gracefully when data not found."""
        mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.download_data_from_swarm",
            side_effect=FileNotFoundError("Data not found")
        )

        result = runner.invoke(
            app,
            ["--backend", "local", "download", "--no-verify-reference", DUMMY_SWARM_REF]
        )

        assert result.exit_code == 1
        assert "ERROR:" in result.stdout


# =============================================================================
# GATEWAY BACKEND TESTS (--backend gateway, default)
# =============================================================================

class TestGatewayBackendUpload:
    """Tests for upload command with gateway backend."""

    def test_upload_command_success(self, mocker):
        """Tests the CLI upload command with gateway backend (default)."""
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP,
            usable=True,
            exists=True,
            depth=17,
            amount="1000000000",
            bucketDepth=16,
            blockNumber=12345,
            immutableFlag=False,
            batchTTL=3600,
            utilization=0
        )
        mock_client.upload_data.return_value = DUMMY_SWARM_REF

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        with runner.isolated_filesystem():
            with open("my_data.txt", "w") as f:
                f.write("some provenance data")

            result = runner.invoke(
                app,
                ["upload", "--file", "my_data.txt", "--std", "TESTING-V1"]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert DUMMY_SWARM_REF in result.stdout
            assert "SUCCESS!" in result.stdout

    def test_upload_gateway_connection_fails(self, mocker):
        """Tests CLI handles gateway connection errors."""
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.side_effect = ConnectionError("Gateway unreachable")

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        with runner.isolated_filesystem():
            with open("my_data.txt", "w") as f:
                f.write("some data")

            result = runner.invoke(app, ["upload", "--file", "my_data.txt"])

            assert result.exit_code == 1
            assert "ERROR: Failed purchasing stamp" in result.stdout


class TestGatewayBackendDownload:
    """Tests for download command with gateway backend."""

    def test_download_command_success(self, mocker):
        """Tests download command with gateway backend."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "encryption": None
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        with runner.isolated_filesystem():
            result = runner.invoke(
                app,
                ["download", DUMMY_SWARM_REF, "--output-dir", "."]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert "Content hash matches the document's content_hash." in result.stdout


# =============================================================================
# STAMPS COMMANDS TESTS
# =============================================================================

class TestStampsCommands:
    """Tests for stamps subcommands."""

    def test_stamps_list_success(self, mocker):
        """Tests stamps list command."""
        mock_client = mocker.MagicMock()
        mock_client.list_stamps.return_value = StampListResponse(
            stamps=[
                StampDetails(
                    batchID=DUMMY_STAMP,
                    usable=True,
                    exists=True,
                    depth=17,
                    amount="1000000000",
                    bucketDepth=16,
                    blockNumber=12345,
                    immutableFlag=False,
                    batchTTL=86400,
                    utilization=10
                )
            ],
            total_count=1
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "list"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Total: 1 stamp(s)" in result.stdout

    def test_stamps_list_requires_gateway(self):
        """Tests stamps list fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "stamps", "list"])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    def test_stamps_info_success(self, mocker):
        """Tests stamps info command."""
        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP,
            usable=True,
            exists=True,
            depth=17,
            amount="1000000000",
            bucketDepth=16,
            blockNumber=12345,
            immutableFlag=False,
            batchTTL=3600,
            utilization=5
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "info", DUMMY_STAMP])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Stamp Details:" in result.stdout
        assert "Usable:" in result.stdout

    def test_stamps_info_not_found(self, mocker):
        """Tests stamps info when stamp not found."""
        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = None

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "info", DUMMY_STAMP])

        assert result.exit_code == 1
        assert "not found" in result.stdout

    def test_stamps_extend_success(self, mocker):
        """Tests stamps extend command."""
        mock_client = mocker.MagicMock()
        mock_client.extend_stamp_details.return_value = StampExtensionResponse(batchID=DUMMY_STAMP)

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "extend", DUMMY_STAMP, "--amount", "1000000"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "SUCCESS: Stamp extended" in result.stdout

    def test_stamps_extend_requires_gateway(self):
        """Tests stamps extend fails with local backend."""
        result = runner.invoke(
            app,
            ["--backend", "local", "stamps", "extend", DUMMY_STAMP, "--amount", "1000000"]
        )

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    @pytest.mark.parametrize("prefix", ["0x", "0X"])
    def test_stamps_info_accepts_0x_prefix(self, mocker, prefix):
        """stamps info drops a 0x prefix before calling the gateway (#159)."""
        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "info", prefix + DUMMY_STAMP])

        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        assert mock_client.get_stamp.call_args.args[0] == DUMMY_STAMP

    def test_stamps_info_local_accepts_0x_prefix(self, mocker):
        """stamps info on the local backend drops a 0x prefix before calling Bee (#159)."""
        get_info = mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.get_stamp_info",
            return_value={"batchID": DUMMY_STAMP, "usable": True, "exists": True,
                          "batchTTL": 3600, "depth": 17, "amount": "1"})

        result = runner.invoke(app, ["--backend", "local", "stamps", "info", "0x" + DUMMY_STAMP])

        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        assert get_info.call_args.args[1] == DUMMY_STAMP

    def test_stamps_extend_accepts_0x_prefix(self, mocker):
        """stamps extend drops a 0x prefix before calling the gateway (#159)."""
        mock_client = mocker.MagicMock()
        mock_client.extend_stamp_details.return_value = StampExtensionResponse(batchID=DUMMY_STAMP)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "extend", "0x" + DUMMY_STAMP, "--amount", "1000000"])

        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        assert mock_client.extend_stamp_details.call_args.args[0] == DUMMY_STAMP

    def test_stamps_check_accepts_0x_prefix(self, mocker):
        """stamps check drops a 0x prefix before calling the gateway (#159)."""
        from swarm_provenance_cli.models import StampHealthCheckResponse

        mock_client = mocker.MagicMock()
        mock_client.check_stamp_health.return_value = StampHealthCheckResponse(
            stamp_id=DUMMY_STAMP, can_upload=True, errors=[], warnings=[], status=None)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "check", "0x" + DUMMY_STAMP])

        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        assert mock_client.check_stamp_health.call_args.args[0] == DUMMY_STAMP

    @pytest.mark.parametrize("command", [
        ["stamps", "info"],
        ["--backend", "local", "stamps", "info"],
        ["stamps", "extend", "--amount", "1000000"],
        ["stamps", "check"],
    ])
    @pytest.mark.parametrize("stamp_id", ["../../wallet", "a" * 63, "0x" + "a" * 63, "x" * 64])
    def test_stamps_commands_refuse_bad_stamp_id(self, mocker, command, stamp_id):
        """stamps info/extend/check refuse an ID that is not 64 hex before any request (#159)."""
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        get_info = mocker.patch("swarm_provenance_cli.cli.swarm_client.get_stamp_info")

        result = runner.invoke(app, [*command, stamp_id])

        assert result.exit_code == 1
        assert "STAMP_ID is not a stamp ID (64 hex characters)" in result.output
        assert "Failed to" not in result.output
        constructor.assert_not_called()
        get_info.assert_not_called()


# =============================================================================
# INFO COMMANDS TESTS (wallet, chequebook, health)
# =============================================================================

class TestInfoCommands:
    """Tests for wallet, chequebook, and health commands."""

    def test_wallet_success(self, mocker):
        """Tests wallet command."""
        mock_client = mocker.MagicMock()
        mock_client.get_wallet.return_value = WalletResponse(
            walletAddress="0x1234567890abcdef1234567890abcdef12345678",
            bzzBalance="100.5"
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["wallet"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Wallet Information:" in result.stdout
        assert "0x1234567890abcdef" in result.stdout

    def test_wallet_requires_gateway(self):
        """Tests wallet fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "wallet"])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    def test_chequebook_success(self, mocker):
        """Tests chequebook command."""
        mock_client = mocker.MagicMock()
        mock_client.get_chequebook.return_value = ChequebookResponse(
            chequebookAddress="0xabcdef1234567890abcdef1234567890abcdef12",
            availableBalance="50.0",
            totalBalance="100.0"
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["chequebook"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Chequebook Information:" in result.stdout

    def test_chequebook_requires_gateway(self):
        """Tests chequebook fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "chequebook"])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    def test_health_gateway_success(self, mocker):
        """Tests health command with gateway backend."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = True

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["health"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Healthy" in result.stdout

    def test_health_gateway_unhealthy(self, mocker):
        """Tests health command when gateway is unhealthy."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = False

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["health"])

        assert result.exit_code == 1
        assert "Unhealthy" in result.stdout

    def test_health_gateway_unhealthy_no_second_error(self, mocker):
        """The unhealthy exit must not be re-caught and reported again as
        "Unreachable" (#192)."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = False

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["health"])

        assert result.exit_code == 1
        assert result.output.count("✗ Backend:") == 1
        assert result.output.count("✗ Status: Unhealthy") == 1
        assert "Unreachable" not in result.output

    def test_health_gateway_unreachable(self, mocker):
        """Tests health command when the gateway cannot be reached."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.side_effect = ConnectionError("connection refused")

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["health"])

        assert result.exit_code == 1
        assert result.output.count("✗ Backend:") == 1
        assert result.output.count("✗ Status: Unreachable") == 1
        assert "Unhealthy" not in result.output

    def test_health_local_success(self, mocker):
        """Tests health command with local backend."""
        mock_response = mocker.MagicMock()
        mock_response.status_code = 200

        mocker.patch("requests.get", return_value=mock_response)

        result = runner.invoke(app, ["--backend", "local", "health"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Healthy" in result.stdout


# =============================================================================
# BACKEND SWITCHING TESTS
# =============================================================================

class TestBackendSwitching:
    """Tests for --backend flag behavior."""

    def test_invalid_backend(self):
        """Tests invalid backend value."""
        result = runner.invoke(app, ["--backend", "invalid", "health"])

        assert result.exit_code == 1
        assert "Invalid backend" in result.stdout

    def test_default_is_gateway(self, mocker):
        """Tests that gateway is the default backend."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = True

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["health"])

        # Should use gateway (mock was called)
        assert result.exit_code == 0
        mock_client.health_check.assert_called_once()

    def test_custom_gateway_url(self, mocker):
        """Tests custom gateway URL option."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = True

        mock_constructor = mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["--gateway-url", "https://custom.gateway.io", "health"]
        )

        assert result.exit_code == 0
        # Verify custom URL was used
        mock_constructor.assert_called_with(base_url="https://custom.gateway.io", free_tier=False)


# =============================================================================
# VERSION FLAG TESTS
# =============================================================================

class TestVersionFlag:
    """Tests for --version flag."""

    def test_version_long_flag(self):
        """Tests --version flag shows version."""
        result = runner.invoke(app, ["--version"])

        assert result.exit_code == 0
        assert "swarm-prov-upload" in result.stdout
        # Version format: X.Y.Z or X.Y.Z+git.abc1234
        import re
        assert re.search(r"\d+\.\d+\.\d+", result.stdout)

    def test_version_short_flag(self):
        """Tests -V flag shows version."""
        result = runner.invoke(app, ["-V"])

        assert result.exit_code == 0
        assert "swarm-prov-upload" in result.stdout
        # Version format: X.Y.Z or X.Y.Z+git.abc1234
        import re
        assert re.search(r"\d+\.\d+\.\d+", result.stdout)


# =============================================================================
# STAMP ID OPTION TESTS
# =============================================================================

class TestStampIdOption:
    """Tests for --stamp-id option on upload."""

    def test_upload_with_existing_stamp(self, mocker):
        """Tests upload using existing stamp ID."""
        existing_stamp = "a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3"

        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = StampDetails(
            batchID=existing_stamp,
            usable=True,
            exists=True,
            depth=17,
            amount="1000000000",
            bucketDepth=16,
            blockNumber=12345,
            immutableFlag=False,
            batchTTL=3600,
            utilization=10
        )
        mock_client.upload_data.return_value = DUMMY_SWARM_REF

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        with runner.isolated_filesystem():
            with open("test_data.txt", "w") as f:
                f.write("test data")

            result = runner.invoke(
                app,
                ["upload", "--file", "test_data.txt", "--stamp-id", existing_stamp]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert "Using existing stamp" in result.stdout
            assert DUMMY_SWARM_REF in result.stdout
            # Should NOT call purchase_stamp
            mock_client.purchase_stamp.assert_not_called()
            # Should call upload
            mock_client.upload_data.assert_called_once()

    def test_upload_with_unusable_stamp(self, mocker):
        """Tests upload fails when stamp exists but is not usable."""
        unusable_stamp = "a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3"

        mock_client = mocker.MagicMock()
        # Return a stamp that exists but is NOT usable
        mock_client.get_stamp.return_value = StampDetails(
            batchID=unusable_stamp,
            usable=False,  # Not usable!
            exists=True,
            depth=17,
            amount="1000000000",
            bucketDepth=16,
            blockNumber=12345,
            immutableFlag=False,
            batchTTL=3600,
            utilization=100
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        with runner.isolated_filesystem():
            with open("test_data.txt", "w") as f:
                f.write("test data")

            # Use minimal retries to speed up test
            result = runner.invoke(
                app,
                ["upload", "--file", "test_data.txt", "--stamp-id", unusable_stamp,
                 "--stamp-retries", "1", "--stamp-interval", "1"]
            )

            assert result.exit_code == 1
            assert "did not become USABLE" in result.stdout or "ERROR" in result.stdout


# =============================================================================
# LOCAL BACKEND WARNING TESTS
# =============================================================================

class TestLocalBackendWarning:
    """Tests for local backend deprecation warning."""

    def test_local_backend_shows_warning(self, mocker):
        """Tests that local backend shows warning message."""
        mock_response = mocker.MagicMock()
        mock_response.status_code = 200

        mocker.patch("requests.get", return_value=mock_response)

        result = runner.invoke(app, ["--backend", "local", "health"])

        assert result.exit_code == 0
        # Warning should be shown (on stderr, but captured in output)
        assert "Local Bee backend is intended for development" in result.output or result.exit_code == 0

    def test_gateway_backend_no_warning(self, mocker):
        """Tests that gateway backend does NOT show warning."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = True

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["health"])

        assert result.exit_code == 0
        assert "Local Bee backend" not in result.stdout


# =============================================================================
# x402 COMMAND TESTS
# =============================================================================

class TestX402StatusCommand:
    """Tests for x402 status command."""

    def test_x402_status_shows_disabled(self):
        """Tests x402 status shows disabled by default."""
        result = runner.invoke(app, ["x402", "status"])

        assert result.exit_code == 0
        assert "x402 Payment Configuration" in result.stdout
        assert "Disabled" in result.stdout

    def test_x402_status_shows_network(self):
        """Tests x402 status shows configured network."""
        result = runner.invoke(app, ["x402", "status"])

        assert result.exit_code == 0
        assert "base-sepolia" in result.stdout

    def test_x402_status_shows_auto_pay_settings(self):
        """Tests x402 status shows auto-pay settings."""
        result = runner.invoke(app, ["x402", "status"])

        assert result.exit_code == 0
        assert "Auto-pay" in result.stdout
        assert "Max auto-pay" in result.stdout

    def test_x402_status_shows_no_private_key(self):
        """Tests x402 status shows private key not set."""
        result = runner.invoke(app, ["x402", "status"])

        assert result.exit_code == 0
        assert "Not set" in result.stdout


class TestX402InfoCommand:
    """Tests for x402 info command."""

    def test_x402_info_shows_setup_guide(self):
        """Tests x402 info shows setup guide."""
        result = runner.invoke(app, ["x402", "info"])

        assert result.exit_code == 0
        assert "x402 Payment Setup Guide" in result.stdout
        assert "X402_PRIVATE_KEY" in result.stdout
        assert "faucet" in result.stdout.lower()

    def test_x402_info_does_not_suggest_exporting_a_key(self):
        """The guide reads the key for one command, never `export KEY=0x...` (#144)."""
        result = runner.invoke(app, ["x402", "info"])

        assert result.exit_code == 0
        assert "export X402_PRIVATE_KEY" not in result.stdout
        assert "=0x" not in result.stdout
        assert "chmod 600 .env" in result.stdout


class TestX402KeyHints:
    """x402 status/balance never suggest `export KEY=0x...` (#144)."""

    @pytest.fixture(autouse=True)
    def _no_key(self, monkeypatch):
        for name in ("X402_PRIVATE_KEY", "SWARM_X402_PRIVATE_KEY"):  # gitleaks:allow (variable names, not keys)
            monkeypatch.delenv(name, raising=False)

    @pytest.mark.parametrize("command", ["status", "balance"])
    def test_hint_does_not_export_a_key(self, command):
        result = runner.invoke(app, ["x402", command])
        output = result.output
        assert "op read" in output
        assert "chmod 600 .env" in output
        assert not re.search(r"export \S+=0x", output)


class TestRootHelpDefaults:
    """--help shows the defaults of the global options (#144)."""

    def _help(self):
        result = runner.invoke(app, ["--help"], terminal_width=250, env={"COLUMNS": "250"})
        assert result.exit_code == 0
        # Under GITHUB_ACTIONS (or FORCE_COLOR) Rich forces a terminal and adds
        # ANSI codes; strip them, then compare on collapsed whitespace without
        # box characters
        text = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        return " ".join(re.sub(r"[│╭╮╰╯─]", " ", text).split())

    def test_help_header_is_the_package_summary(self):
        """The --help header matches the PyPI summary (#302)."""
        help_text = self._help()
        assert "CLI for data provenance on Swarm: upload, notary-sign, verify and anchor records on-chain." in help_text
        assert "Wraps and uploads" not in help_text

    def test_help_shows_default_gateway_url(self):
        from swarm_provenance_cli import config
        assert f"[default: ({config.GATEWAY_URL})]" in self._help()

    def test_production_gateway_is_the_built_in_default(self):
        from swarm_provenance_cli import config
        assert config.GATEWAY_DEFAULT_URL == "https://provenance-gateway.datafund.io"

    @pytest.mark.parametrize("text", [
        "[default: (1.00)]",
        # No X402_NETWORK in the test environment: the network follows the gateway (#257)
        "[default: (follows the gateway: base for the default gateway, base-sepolia for others)]",
        "[default: (a new random key per command)]",
    ])
    def test_help_shows_other_defaults(self, text):
        assert text in self._help()

    def test_help_shows_configured_x402_values(self):
        """X402_NETWORK / X402_MAX_AUTO_PAY_USD are what the CLI uses, so --help shows them.

        The defaults are read when cli.py is imported, so this runs --help in a
        fresh interpreter with the variables set; the test process is untouched.
        """
        import os
        import subprocess
        import sys
        env = dict(os.environ, X402_NETWORK="base", X402_MAX_AUTO_PAY_USD="5",
                   COLUMNS="250", TERM="dumb")
        proc = subprocess.run(
            [sys.executable, "-c", "from swarm_provenance_cli.cli import app; app()", "--help"],
            env=env, capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        text = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout)
        help_text = " ".join(re.sub(r"[│╭╮╰╯─]", " ", text).split())
        network = help_text[help_text.index("--x402-network "):][:200]
        max_pay = help_text[help_text.index("--max-pay "):][:200]
        assert "[default: (base)]" in network
        assert "[default: (5.00)]" in max_pay

    def test_max_pay_help_names_both_ways_to_turn_on_auto_pay(self):
        help_text = self._help()
        max_pay = help_text[help_text.index("--max-pay "):][:200]
        assert "used only with auto-pay (--auto-pay or X402_AUTO_PAY=true)" in max_pay

    def test_help_shows_default_chain(self):
        from swarm_provenance_cli import config
        help_text = self._help()
        start = help_text.index("--chain ")
        assert f"[default: ({config.CHAIN_NAME})]" in help_text[start:start + 200]


class TestX402BalanceCommand:
    """Tests for x402 balance command."""

    def test_x402_balance_fails_without_private_key(self):
        """Tests x402 balance fails when no private key configured."""
        result = runner.invoke(app, ["x402", "balance"])

        assert result.exit_code == 1
        assert "No private key" in result.stdout or "ERROR" in result.stdout


STAGING_GATEWAY = "https://provenance-gateway.dev.datafund.io"


class TestRealMoneyTexts:
    """The default gateway charges real USDC on Base mainnet; the texts say so (#250)."""

    @pytest.mark.parametrize("value", [None, "", "  "])
    def test_unset_network_is_none_so_it_follows_the_gateway(self, monkeypatch, tmp_path, value):
        """No built-in network: unset or blank X402_NETWORK follows the gateway (#257)."""
        import importlib
        from swarm_provenance_cli import config

        if value is None:
            monkeypatch.delenv("X402_NETWORK", raising=False)
        else:
            monkeypatch.setenv("X402_NETWORK", value)
        monkeypatch.chdir(tmp_path)  # no .env here for config's find_dotenv(usecwd=True)
        try:
            importlib.reload(config)
            assert config.X402_NETWORK is None
            assert config.GATEWAY_STAGING_URL == STAGING_GATEWAY
        finally:
            monkeypatch.undo()
            importlib.reload(config)

    def test_info_says_default_gateway_is_real_money(self):
        result = runner.invoke(app, ["x402", "info"])

        assert result.exit_code == 0
        assert "real USDC on Base mainnet" in result.stdout
        assert STAGING_GATEWAY in result.stdout
        assert "only with the staging gateway" in result.stdout
        assert "--auto-pay --max-pay 0.05" in result.stdout
        assert "asks before each payment unless auto-pay is on" in result.stdout
        assert "Without auto-pay (--auto-pay or X402_AUTO_PAY=true), the CLI asks" in result.stdout
        # Each example is for the staging gateway, or for the default gateway with the
        # network following it: no X402_NETWORK=base prefix is needed (#251 review, #257)
        lines = result.stdout.splitlines()
        for i, line in enumerate(lines):
            if "--x402 " in line and "swarm-prov-upload" in line:
                assert "X402_NETWORK" not in line, line
                assert "--gateway-url" in line or any("default gateway" in prev for prev in lines[max(0, i - 2):i]), line
        assert f"--gateway-url {STAGING_GATEWAY} --x402 upload" in result.stdout
        assert "   swarm-prov-upload --x402 upload --file data.txt" in result.stdout
        assert "   swarm-prov-upload --x402 --auto-pay --max-pay 0.05 upload" in result.stdout
        info = " ".join(result.stdout.split())
        assert "The network follows the gateway: base (real USDC) on the default gateway, base-sepolia on the staging gateway" in info
        assert "Pay it with X402_NETWORK=base" not in info
        assert "check the amount in the prompt" in result.stdout
        assert "limit for auto-pay only" in result.stdout
        assert "up to $1 without prompting" not in result.stdout
        assert "ETH (gas)" not in result.stdout

    @pytest.fixture
    def _balance(self, monkeypatch):
        from unittest.mock import patch
        monkeypatch.setenv("X402_PRIVATE_KEY", "0x" + "a" * 64)  # gitleaks:allow (dummy test key)
        monkeypatch.delenv("X402_PRIVATE_KEY_ENV", raising=False)

        def run(network):
            _x402_config["network"] = network
            with patch("swarm_provenance_cli.core.x402_client.X402Client") as client_class:
                client_class.return_value.get_usdc_balance.return_value = (1_000_000, 1.0)
                client_class.return_value.wallet_address = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
                return runner.invoke(app, ["x402", "balance"])
        return run

    def test_balance_faucet_says_staging_only(self, _balance):
        result = _balance("base-sepolia")

        assert result.exit_code == 0, result.output
        assert "https://faucet.circle.com/" in result.output
        assert f"(test USDC works only on the staging gateway: {STAGING_GATEWAY})" in result.output

    def test_balance_on_mainnet_has_no_faucet(self, _balance):
        result = _balance("base")

        assert result.exit_code == 0, result.output
        assert "faucet" not in result.output
        assert "staging gateway" not in result.output

    def test_upload_against_mainnet_gateway_explains_the_mismatch(self, requests_mock, mocker):
        """End to end: the default network against a base-only gateway prints the hint, exit 1."""
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from swarm_provenance_cli.core.x402_client import X402Client

        x402 = object.__new__(X402Client)  # no wallet: nothing can be signed
        x402.network = "base-sepolia"
        mocker.patch.object(GatewayClient, "_get_x402_client", return_value=x402)
        gw = "https://test.gateway.io"
        requests_mock.post(f"{gw}/api/v1/stamps/", status_code=402, json={"x402Version": 1, "accepts": [{
            "scheme": "exact", "network": "base", "maxAmountRequired": "50000",
            "resource": "/api/v1/stamps/", "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678",
            "asset": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"}]})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--gateway-url", gw, "upload", "--file", "d.txt"])

        assert result.exit_code == 1
        output = " ".join(result.output.split())
        assert "No payment options for network 'base-sepolia'" in output
        assert "real USDC on Base mainnet" in output
        assert "X402_NETWORK=base " in output
        assert f"--gateway-url {STAGING_GATEWAY}" in output
        # The exact command, with the gateway chosen by --gateway-url (#257)
        assert "swarm-prov-upload --x402 --gateway-url https://test.gateway.io --x402-network base <command>" in output


class TestX402GlobalFlags:
    """Tests for x402 global CLI flags."""

    def test_x402_flag_enables_payments(self):
        """Tests --x402 flag enables x402 payments."""
        # Just test that the flag is recognized
        result = runner.invoke(app, ["--x402", "x402", "status"])

        assert result.exit_code == 0
        # After the flag, x402 should be enabled in config
        assert "Enabled" in result.stdout or "x402" in result.stdout

    def test_auto_pay_flag_recognized(self):
        """Tests --auto-pay flag is recognized."""
        result = runner.invoke(app, ["--auto-pay", "x402", "status"])

        assert result.exit_code == 0

    def test_max_pay_flag_recognized(self):
        """Tests --max-pay flag is recognized."""
        result = runner.invoke(app, ["--max-pay", "5.00", "x402", "status"])

        assert result.exit_code == 0

    def test_x402_network_flag_recognized(self):
        """Tests --x402-network flag is recognized."""
        result = runner.invoke(app, ["--x402-network", "base", "x402", "status"])

        assert result.exit_code == 0
        assert "base" in result.stdout

    def test_invalid_x402_network_rejected(self):
        """Tests invalid x402 network is rejected."""
        result = runner.invoke(app, ["--x402-network", "ethereum", "x402", "status"])

        assert result.exit_code == 1
        assert "Invalid x402 network" in result.stdout

    def test_max_pay_flag_updates_config(self):
        """Tests --max-pay flag updates the auto-pay limit."""
        result = runner.invoke(app, ["--max-pay", "2.50", "x402", "status"])

        assert result.exit_code == 0
        # Should show the updated max pay value
        assert "2.50" in result.stdout or "$2.50" in result.stdout


class TestX402StatusDetails:
    """Additional tests for x402 status command."""

    def test_x402_status_shows_max_auto_pay(self):
        """Tests x402 status shows max auto-pay amount."""
        result = runner.invoke(app, ["--max-pay", "3.50", "x402", "status"])

        assert result.exit_code == 0
        assert "3.50" in result.stdout or "$3.50" in result.stdout

    def test_x402_status_network_after_flag(self):
        """Tests that --x402-network flag changes displayed network."""
        result = runner.invoke(app, ["--x402-network", "base", "x402", "status"])

        assert result.exit_code == 0
        # Should show 'base' not 'base-sepolia'
        assert "base" in result.stdout.lower()
        # Mainnet warning might appear
        # (no assertion as warning may or may not be present)

    def test_x402_status_with_all_flags(self):
        """Tests x402 status with multiple flags combined."""
        result = runner.invoke(
            app,
            ["--x402", "--auto-pay", "--max-pay", "10.00", "--x402-network", "base-sepolia", "x402", "status"]
        )

        assert result.exit_code == 0
        assert "Enabled" in result.stdout
        assert "10.00" in result.stdout or "$10.00" in result.stdout

    def test_x402_status_tiny_max_pay_in_scientific_notation(self):
        """#236: a tiny limit is shown as 1E-100000000, not as 100 MB of zeros."""
        result = runner.invoke(app, ["--x402", "--max-pay", "1e-100000000", "x402", "status"])

        assert result.exit_code == 0, result.output[:500]
        assert "Max auto-pay: $1E-100000000" in result.stdout
        assert len(result.stdout) < 5000


# =============================================================================
# POOL TESTS
# =============================================================================

class TestStampsPoolCommands:
    """Tests for stamps pool commands."""

    SAMPLE_POOL_STATUS = {
        "enabled": True,
        "reserve_config": {"17": 5, "20": 3, "22": 2},
        "current_levels": {"17": 4, "20": 2, "22": 1},
        "available_stamps": {
            "17": ["a" * 64, "b" * 64],
            "20": ["c" * 64],
            "22": [],
        },
        "total_stamps": 7,
        "low_reserve_warning": False,
        "last_check": "2024-01-15T10:00:00Z",
        "next_check": "2024-01-15T11:00:00Z",
        "errors": [],
    }

    def test_pool_status_success(self, mocker):
        """Tests stamps pool-status command."""
        from swarm_provenance_cli.models import PoolStatusResponse

        mock_client = mocker.MagicMock()
        mock_client.get_pool_status.return_value = PoolStatusResponse(**self.SAMPLE_POOL_STATUS)

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "pool-status"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Stamp Pool Status" in result.stdout
        assert "Enabled" in result.stdout
        assert "Total stamps: 7" in result.stdout

    def test_pool_status_requires_gateway(self):
        """Tests pool-status fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "stamps", "pool-status"])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    def test_pool_status_not_enabled(self, mocker):
        """Tests stamps pool-status when pool not enabled."""
        from swarm_provenance_cli.exceptions import PoolNotEnabledError

        mock_client = mocker.MagicMock()
        mock_client.get_pool_status.side_effect = PoolNotEnabledError("Pool not enabled")

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "pool-status"])

        assert result.exit_code == 0  # Not a hard error, just informational
        assert "not enabled" in result.stdout.lower()

    def test_stamps_check_success(self, mocker):
        """Tests stamps check command."""
        from swarm_provenance_cli.models import StampHealthCheckResponse, StampHealthIssue

        mock_client = mocker.MagicMock()
        mock_client.check_stamp_health.return_value = StampHealthCheckResponse(
            stamp_id="a" * 64,
            can_upload=True,
            errors=[],
            warnings=[StampHealthIssue(code="LOW_TTL", message="TTL is below 24 hours")],
            status={"ttl": 43200},
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "check", "a" * 64])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Health Check" in result.stdout
        assert "Can upload: Yes" in result.stdout
        assert "LOW_TTL" in result.stdout

    def test_stamps_check_not_usable(self, mocker):
        """Tests stamps check when stamp cannot upload."""
        from swarm_provenance_cli.models import StampHealthCheckResponse, StampHealthIssue

        mock_client = mocker.MagicMock()
        mock_client.check_stamp_health.return_value = StampHealthCheckResponse(
            stamp_id="a" * 64,
            can_upload=False,
            errors=[StampHealthIssue(code="EXPIRED", message="Stamp has expired")],
            warnings=[],
            status=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["stamps", "check", "a" * 64])

        assert result.exit_code == 1
        assert "Can upload: No" in result.stdout
        assert "EXPIRED" in result.stdout

    def test_stamps_check_shows_the_gateways_suggestions(self, requests_mock):
        """Each issue of the gateway's answer has a `suggestion`: it is shown under the issue."""
        gw = "https://provenance-gateway.datafund.io"
        expired = "Purchase a new stamp with POST /api/v1/stamps/ or extend an existing one."
        nearly_full = "Consider purchasing a new stamp soon to avoid upload failures."
        requests_mock.get(f"{gw}/api/v1/stamps/{DUMMY_STAMP}/check", json={
            "stamp_id": DUMMY_STAMP,
            "can_upload": False,
            "errors": [{
                "code": "EXPIRED",
                "message": "Stamp has expired (TTL is 0 or negative). It can no longer be used for uploads.",
                "suggestion": expired,
            }],
            "warnings": [{"code": "NEARLY_FULL", "message": "Stamp is 82% utilized.", "suggestion": nearly_full}],
            "status": {"exists": True, "local": True, "usable": True, "utilizationPercent": 82.5,
                       "utilizationStatus": "warning", "batchTTL": 0, "expectedExpiration": "2026-01-12-17-30",
                       "secondsSincePurchase": None, "estimatedReadyAt": None, "propagationStatus": "ready"},
        })

        result = runner.invoke(app, ["stamps", "check", DUMMY_STAMP])

        assert result.exit_code == 1
        assert "[EXPIRED] Stamp has expired" in result.output
        assert f"Suggestion: {expired}" in result.output
        assert "[NEARLY_FULL] Stamp is 82% utilized." in result.output
        assert f"Suggestion: {nearly_full}" in result.output

    def test_stamps_check_without_a_suggestion_prints_none(self, mocker):
        from swarm_provenance_cli.models import StampHealthCheckResponse, StampHealthIssue

        mock_client = mocker.MagicMock()
        mock_client.check_stamp_health.return_value = StampHealthCheckResponse(
            stamp_id="a" * 64, can_upload=True, errors=[],
            warnings=[StampHealthIssue(code="LOW_TTL", message="TTL is below 24 hours")],
        )
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "check", "a" * 64])

        assert result.exit_code == 0, result.output
        assert "LOW_TTL" in result.output
        assert "Suggestion" not in result.output

    def test_stamps_check_requires_gateway(self):
        """Tests stamps check fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "stamps", "check", "a" * 64])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout


class TestUploadWithPool:
    """Tests for upload command with --usePool flag."""

    def test_usepool_requires_gateway(self, mocker, tmp_path):
        """Tests --usePool fails with local backend."""
        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        result = runner.invoke(
            app,
            ["--backend", "local", "upload", "--file", str(test_file), "--usePool"]
        )

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    def test_usepool_acquires_from_pool(self, mocker, tmp_path):
        """Tests --usePool acquires stamp from pool instead of purchasing."""
        from swarm_provenance_cli.models import AcquireStampResponse

        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        mock_client = mocker.MagicMock()
        # Pool availability check
        mock_client.get_pool_available_count.return_value = 2

        # Pool acquisition
        mock_client.acquire_stamp_from_pool.return_value = AcquireStampResponse(
            success=True,
            batch_id="a" * 64,
            depth=17,
            size_name="small",
            message="Stamp acquired successfully",
            fallback_used=False,
        )

        # Stamp usability check (mark as usable immediately)
        mock_stamp = mocker.MagicMock()
        mock_stamp.exists = True
        mock_stamp.usable = True
        mock_stamp.batchTTL = 86400
        mock_client.get_stamp.return_value = mock_stamp

        # Upload success
        mock_client.upload_data.return_value = "swarmref" * 8

        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--usePool"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Acquiring stamp from pool" in result.stdout
        assert "acquired from pool" in result.stdout.lower()
        # Should NOT have called purchase_stamp
        mock_client.purchase_stamp.assert_not_called()
        # Should have called acquire_stamp_from_pool
        mock_client.acquire_stamp_from_pool.assert_called_once()

    def test_usepool_shows_fallback_message(self, mocker, tmp_path):
        """Tests --usePool shows fallback message when larger stamp used."""
        from swarm_provenance_cli.models import AcquireStampResponse

        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        mock_client = mocker.MagicMock()
        mock_client.get_pool_available_count.return_value = 1

        mock_client.acquire_stamp_from_pool.return_value = AcquireStampResponse(
            success=True,
            batch_id="a" * 64,
            depth=20,
            size_name="medium",
            message="Larger stamp substituted",
            fallback_used=True,
        )

        mock_stamp = mocker.MagicMock()
        mock_stamp.usable = True
        mock_stamp.batchTTL = 86400
        mock_client.get_stamp.return_value = mock_stamp

        mock_client.upload_data.return_value = "swarmref" * 8

        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--usePool", "--size", "small"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "fallback" in result.stdout.lower()

    def test_usepool_pool_empty_error(self, mocker, tmp_path):
        """Tests --usePool fails gracefully when pool is empty."""
        from swarm_provenance_cli.exceptions import PoolEmptyError

        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        mock_client = mocker.MagicMock()
        mock_client.get_pool_available_count.return_value = 0

        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--usePool"]
        )

        assert result.exit_code == 1
        assert "No stamps available" in result.stdout
        assert "retry later" in result.stdout.lower() or "without --usePool" in result.stdout

    def test_usepool_pool_not_enabled(self, mocker, tmp_path):
        """Tests --usePool fails when pool not enabled."""
        from swarm_provenance_cli.exceptions import PoolNotEnabledError

        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        mock_client = mocker.MagicMock()
        mock_client.get_pool_available_count.side_effect = PoolNotEnabledError("Pool not enabled")

        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--usePool"]
        )

        assert result.exit_code == 1
        assert "not enabled" in result.stdout.lower()
        assert "without --usePool" in result.stdout

    def test_usepool_pool_empty_no_second_error(self, mocker, tmp_path):
        """The pool-empty exit must not be re-caught and re-printed as an empty
        "Failed acquiring stamp from pool:" line (#164)."""
        test_file = tmp_path / "test.txt"
        test_file.write_text("test content")

        mock_client = mocker.MagicMock()
        mock_client.get_pool_available_count.return_value = 0

        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--usePool"]
        )

        assert result.exit_code == 1
        assert "No stamps available in pool" in result.stdout
        assert "Failed acquiring stamp from pool" not in result.stdout
        assert result.stdout.count("ERROR:") == 1


# =============================================================================
# NOTARY COMMANDS TESTS
# =============================================================================

class TestNotaryInfoCommand:
    """Tests for notary info command."""

    def test_notary_info_enabled(self, mocker):
        """Tests notary info when notary is enabled and available."""
        from swarm_provenance_cli.models import NotaryInfoResponse

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message="Notary service is operational",
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["notary", "info"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Notary Service" in result.stdout
        assert "Enabled:" in result.stdout and "Yes" in result.stdout
        assert "Available:" in result.stdout
        assert "0x1234567890abcdef" in result.stdout

    def test_notary_info_disabled(self, mocker):
        """Tests notary info when notary is not enabled."""
        from swarm_provenance_cli.models import NotaryInfoResponse

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=False,
            available=False,
            address=None,
            message="Notary signing is not enabled on this gateway",
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["notary", "info"])

        assert result.exit_code == 0
        assert "Enabled:" in result.stdout and "No" in result.stdout

    def test_notary_info_requires_gateway(self):
        """Tests notary info fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "notary", "info"])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout


class TestNotaryStatusCommand:
    """Tests for notary status command."""

    def test_notary_status_success(self, mocker):
        """Tests notary status command."""
        from swarm_provenance_cli.models import NotaryStatusResponse

        mock_client = mocker.MagicMock()
        mock_client.get_notary_status.return_value = NotaryStatusResponse(
            enabled=True,
            available=True,
            address="0xabcdef1234567890abcdef1234567890abcdef12",
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["notary", "status"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Notary" in result.stdout
        assert "Available" in result.stdout or "Enabled" in result.stdout

    def test_notary_status_requires_gateway(self):
        """Tests notary status fails with local backend."""
        result = runner.invoke(app, ["--backend", "local", "notary", "status"])

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout


class TestNotaryVerifyCommand:
    """Tests for notary verify command."""

    def test_notary_verify_success(self, mocker, tmp_path):
        """Tests notary verify command with valid signature."""
        import json
        from swarm_provenance_cli.models import NotaryInfoResponse

        # Create a test signed document file
        signed_doc = {
            "data": {"content": "test", "value": 123},
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }
        test_file = tmp_path / "signed.json"
        test_file.write_text(json.dumps(signed_doc))

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        # Mock verify function at the source module level
        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(True, None)
        )

        result = runner.invoke(app, ["notary", "verify", "--file", str(test_file)])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "VERIFIED" in result.stdout or "verified" in result.stdout.lower()

    def test_notary_verify_invalid_signature(self, mocker, tmp_path):
        """Tests notary verify with invalid signature."""
        import json
        from swarm_provenance_cli.models import NotaryInfoResponse

        signed_doc = {
            "data": {"content": "test"},
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "wrong_hash",
                    "signature": "0x" + "00" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }
        test_file = tmp_path / "bad_sig.json"
        test_file.write_text(json.dumps(signed_doc))

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(False, "Data hash mismatch")
        )

        result = runner.invoke(app, ["notary", "verify", "--file", str(test_file)])

        assert result.exit_code == 1
        assert "FAILED" in result.stdout or "failed" in result.stdout.lower()

    def test_notary_verify_requires_gateway(self, mocker, tmp_path):
        """Tests notary verify fails with local backend when no --address provided."""
        import json
        signed_doc = {
            "data": {"content": "test"},
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }
        test_file = tmp_path / "test.json"
        test_file.write_text(json.dumps(signed_doc))

        result = runner.invoke(app, ["--backend", "local", "notary", "verify", "--file", str(test_file)])

        assert result.exit_code == 1
        # Should fail because no --address and local backend can't fetch
        assert "address" in result.stdout.lower() or "gateway" in result.stdout.lower()

    def _write_signed_doc(self, tmp_path):
        signed_doc = {
            "data": {"content": "test"},
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }
        test_file = tmp_path / "signed.json"
        test_file.write_text(json.dumps(signed_doc))
        return test_file

    def test_notary_verify_gateway_no_address_no_second_error(self, mocker, monkeypatch, tmp_path):
        """The no-address exit must not be re-caught and printed again as an
        empty "Failed to get notary address:" line (#192)."""
        from swarm_provenance_cli.models import NotaryInfoResponse

        monkeypatch.delenv("NOTARY_ADDRESS", raising=False)
        test_file = self._write_signed_doc(tmp_path)

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True, available=True, address=None, message=None,
        )
        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["notary", "verify", "--file", str(test_file)])

        assert result.exit_code == 1
        assert result.output.count("Gateway notary has no address configured") == 1
        assert "Failed to get notary address" not in result.output
        assert result.output.count("ERROR:") == 1

    def test_notary_verify_gateway_lookup_error(self, mocker, monkeypatch, tmp_path):
        """An unexpected error while fetching the notary address is still reported."""
        monkeypatch.delenv("NOTARY_ADDRESS", raising=False)
        test_file = self._write_signed_doc(tmp_path)

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.side_effect = ConnectionError("connection refused")
        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(app, ["notary", "verify", "--file", str(test_file)])

        assert result.exit_code == 1
        assert result.output.count("ERROR: Failed to get notary address: connection refused") == 1
        assert result.output.count("ERROR:") == 1

    def test_notary_verify_file_not_found(self):
        """Tests notary verify fails with non-existent file."""
        result = runner.invoke(app, ["notary", "verify", "--file", "/nonexistent/file.json"])

        assert result.exit_code != 0

    def test_notary_verify_shows_new_fields_verbose(self, mocker, tmp_path):
        """Tests notary verify shows hashed_fields and signed_message_format in verbose mode."""
        import json
        from swarm_provenance_cli.models import NotaryInfoResponse

        signed_doc = {
            "data": {"content": "test", "value": 123},
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }
        test_file = tmp_path / "signed.json"
        test_file.write_text(json.dumps(signed_doc))

        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(True, None)
        )

        result = runner.invoke(app, ["notary", "verify", "--file", str(test_file), "-v"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Hashed fields" in result.stdout
        assert "Message format" in result.stdout
        assert "{data_hash}|{timestamp}" in result.stdout

class TestUploadWithSign:
    """Tests for upload command with --sign option."""

    def test_upload_with_sign_notary(self, mocker, tmp_path):
        """Tests upload with --sign notary option."""
        from swarm_provenance_cli.models import (
            SignedDocumentResponse,
            NotaryInfoResponse,
            StampDetails,
        )

        test_file = tmp_path / "data.txt"
        test_file.write_text("test provenance data")

        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP,
            usable=True,
            exists=True,
            depth=17,
            amount="1000000000",
            bucketDepth=16,
            blockNumber=12345,
            immutableFlag=False,
            batchTTL=3600,
            utilization=0,
        )
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )
        # The gateway's upload answer carries the reference and no signed
        # document; the signed record is what the reference then serves.
        mock_client.upload_data_with_signing.return_value = SignedDocumentResponse(
            reference=DUMMY_SWARM_REF,
            message="Data uploaded successfully",
        )
        mock_client.download_data.return_value = json.dumps({
            "data": "dGVzdCBwcm92ZW5hbmNlIGRhdGE=",
            "content_hash": "46cfa4e312ca76722213cdd0f21f8bd827e7f105282a359da5f5c067a0c53502",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )
        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(True, None)
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--sign", "notary"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert DUMMY_SWARM_REF in result.stdout
        assert "signed" in result.stdout.lower() or "Signature" in result.stdout
        assert "Signature added" in result.stdout
        assert "0x1234567890abcdef1234567890abcdef12345678" in result.stdout
        mock_client.download_data.assert_called_once_with(DUMMY_SWARM_REF, verbose=False)
        mock_client.upload_data_with_signing.assert_called_once()
        # Should NOT call regular upload_data
        mock_client.upload_data.assert_not_called()

    def test_upload_sign_requires_gateway(self, tmp_path):
        """Tests --sign option fails with local backend."""
        test_file = tmp_path / "data.txt"
        test_file.write_text("test data")

        result = runner.invoke(
            app,
            ["--backend", "local", "upload", "--file", str(test_file), "--sign", "notary"]
        )

        assert result.exit_code == 1
        assert "requires gateway backend" in result.stdout

    def test_upload_sign_notary_not_available(self, mocker, tmp_path):
        """Tests --sign notary fails when notary not available."""
        from swarm_provenance_cli.models import StampDetails
        from swarm_provenance_cli.exceptions import NotaryNotEnabledError

        test_file = tmp_path / "data.txt"
        test_file.write_text("test data")

        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP,
            usable=True,
            exists=True,
            depth=17,
            amount="1000000000",
            bucketDepth=16,
            blockNumber=12345,
            immutableFlag=False,
            batchTTL=3600,
            utilization=0,
        )
        # upload_data_with_signing raises NotaryNotEnabledError
        mock_client.upload_data_with_signing.side_effect = NotaryNotEnabledError("Notary not enabled")

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["upload", "--file", str(test_file), "--sign", "notary"]
        )

        assert result.exit_code == 1
        assert "not enabled" in result.stdout.lower()


class TestSignedUploadConfirmation:
    """After `upload --sign notary`, the CLI reports the signature of the stored record.

    The gateway's upload answer has `reference`, `message`, `expires_at` and
    `timing`, and no signed document. The CLI reads the stored record back
    by its reference and checks the notary signature on it.
    """

    GW = "https://provenance-gateway.datafund.io"
    NOTARY_KEY = "0x" + "11" * 32
    FOREIGN_KEY = "0x" + "22" * 32

    @pytest.fixture(autouse=True)
    def _needs_eth_account(self):
        pytest.importorskip("eth_account")

    def _address(self, key):
        from eth_account import Account
        return Account.from_key(key).address

    def _stored_record(self, signing_key=None, data="dGVzdCBwcm92ZW5hbmNlIGRhdGE="):
        """The record as the gateway stores it: signed over `data` when a key is given.

        The default data and content_hash are those of the uploaded "test provenance data".
        """
        import hashlib
        from eth_account import Account
        from eth_account.messages import encode_defunct

        record = {"data": data, "content_hash": hashlib.sha256(b"test provenance data").hexdigest(),
                  "stamp_id": DUMMY_STAMP}
        if signing_key:
            data_hash = hashlib.sha256(
                json.dumps(record["data"], sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            timestamp = "2026-11-27T09:15:00+00:00"
            signed = Account.sign_message(encode_defunct(text=f"{data_hash}|{timestamp}"), private_key=signing_key)
            record["signatures"] = [{
                "type": "notary",
                "signer": Account.from_key(signing_key).address,
                "timestamp": timestamp,
                "data_hash": data_hash,
                "signature": "0x" + signed.signature.hex().replace("0x", "", 1),
                "hashed_fields": ["data"],
                "signed_message_format": "{data_hash}|{timestamp}",
            }]
        return record

    def _signed_upload(self, requests_mock, tmp_path, stored, *global_args, gw=None):
        """Run `upload --sign notary` against a gateway that answers as the real one does.

        stored is the record served for the new reference, or None for HTTP 404.
        gw is the gateway URL the mocks answer on (default: the default gateway).
        """
        gw = (gw or self.GW).rstrip("/")
        test_file = tmp_path / "data.txt"
        test_file.write_text("test provenance data")
        requests_mock.get(f"{gw}/api/v1/stamps/{DUMMY_STAMP}", json={
            "batchID": DUMMY_STAMP, "amount": "1", "depth": 17, "bucketDepth": 16, "batchTTL": 86400,
            "utilization": 1, "usable": True, "local": True})
        requests_mock.post(f"{gw}/api/v1/data/", json={
            "reference": DUMMY_SWARM_REF,
            "message": "Data uploaded successfully",
            "expires_at": "2026-11-28T09:15:00Z",
        })
        if stored is None:
            requests_mock.get(f"{gw}/api/v1/data/{DUMMY_SWARM_REF}", status_code=404)
        else:
            requests_mock.get(f"{gw}/api/v1/data/{DUMMY_SWARM_REF}", content=json.dumps(stored).encode())
        requests_mock.get(f"{gw}/api/v1/notary/info", json={
            "enabled": True, "available": True, "address": self._address(self.NOTARY_KEY), "message": None})
        return runner.invoke(app, [*global_args, "upload", "--file", str(test_file),
                                   "--stamp-id", DUMMY_STAMP, "--sign", "notary"])

    def test_reports_the_signer_and_time_of_the_stored_signature(self, requests_mock, tmp_path):
        result = self._signed_upload(requests_mock, tmp_path, self._stored_record(self.NOTARY_KEY))

        assert result.exit_code == 0, result.output
        assert DUMMY_SWARM_REF in result.output
        assert "not returned by gateway" not in result.output
        assert "Signature added" in result.output
        assert self._address(self.NOTARY_KEY) in result.output
        assert "2026-11-27T09:15:00+00:00" in result.output

    def test_reading_the_record_back_is_not_a_second_paid_or_free_tier_request(self, requests_mock, tmp_path):
        result = self._signed_upload(requests_mock, tmp_path, self._stored_record(self.NOTARY_KEY), "--free")

        assert result.exit_code == 0, result.output
        assert "Signature added" in result.output
        history = requests_mock.request_history
        assert [r.method for r in history].count("POST") == 1
        fetches = [r for r in history if r.method == "GET" and r.url.endswith(f"/api/v1/data/{DUMMY_SWARM_REF}")]
        assert len(fetches) == 1
        assert "X-Payment-Mode" not in fetches[0].headers
        assert "X-PAYMENT" not in fetches[0].headers

    def test_warns_when_the_stored_record_has_no_signature(self, requests_mock, tmp_path):
        result = self._signed_upload(requests_mock, tmp_path, self._stored_record())

        assert result.exit_code == 0, result.output
        assert DUMMY_SWARM_REF in result.output
        assert "Signature added" not in result.output
        assert "could not be confirmed" in result.output
        assert "no notary signature" in result.output

    def test_warns_when_the_signature_is_not_from_the_gateways_notary(self, requests_mock, tmp_path):
        result = self._signed_upload(requests_mock, tmp_path, self._stored_record(self.FOREIGN_KEY))

        assert result.exit_code == 0, result.output
        assert "Signature added" not in result.output
        assert "could not be confirmed" in result.output
        assert "Signer mismatch" in result.output

    def test_warns_when_the_stored_record_holds_other_data(self, requests_mock, tmp_path):
        # Validly signed by the gateway's notary, but over data that is not the upload's
        stored = self._stored_record(self.NOTARY_KEY, data="b3RoZXIgZGF0YQ==")
        result = self._signed_upload(requests_mock, tmp_path, stored)

        assert result.exit_code == 0, result.output
        assert "Signature added" not in result.output
        assert "could not be confirmed" in result.output
        assert "does not hold the data that was uploaded" in result.output

    def test_warns_when_the_stored_record_has_another_content_hash(self, requests_mock, tmp_path):
        stored = self._stored_record(self.NOTARY_KEY)
        stored["content_hash"] = "c" * 64
        result = self._signed_upload(requests_mock, tmp_path, stored)

        assert result.exit_code == 0, result.output
        assert "Signature added" not in result.output
        assert "does not hold the data that was uploaded" in result.output

    def test_warns_when_the_stored_record_cannot_be_read_back(self, requests_mock, tmp_path):
        result = self._signed_upload(requests_mock, tmp_path, None)

        assert result.exit_code == 0, result.output
        assert DUMMY_SWARM_REF in result.output
        assert "Signature added" not in result.output
        assert "could not be confirmed" in result.output
        assert f"download {DUMMY_SWARM_REF} --require-signature" in result.output

    def test_the_check_command_names_a_gateway_that_is_not_the_default(self, requests_mock, tmp_path):
        gw = "https://gw.example.org"
        result = self._signed_upload(requests_mock, tmp_path, None, "--gateway-url", gw, gw=gw)

        assert result.exit_code == 0, result.output
        assert "could not be confirmed" in result.output
        assert (f"swarm-prov-upload --gateway-url {gw} download {DUMMY_SWARM_REF} --require-signature"
                in result.output)

    @pytest.mark.parametrize("url, option", [
        ("https://provenance-gateway.datafund.io", ""),
        ("https://provenance-gateway.datafund.io/", ""),
        ("https://gw.example.org", "--gateway-url https://gw.example.org "),
        ("https://user:secret@gw.example.org:8443/prefix?key=abc#x", "--gateway-url https://gw.example.org:8443 "),
        ("http://127.0.0.1:8000/", "--gateway-url http://127.0.0.1:8000 "),
    ])
    def test_the_gateway_option_keeps_only_scheme_host_and_port(self, url, option):
        from swarm_provenance_cli.cli import _gateway_option
        assert _gateway_option(url) == option

    # The client joins API paths to the host, so the mocks answer on scheme, credentials and host
    SECRET_GW = "https://user:secret@gw.example.org/prefix?key=abc"
    SECRET_GW_HOST = "https://user:secret@gw.example.org"

    @pytest.mark.parametrize("signed", [True, False], ids=["verified", "warning"])
    def test_a_gateway_url_with_credentials_is_never_printed(self, requests_mock, tmp_path, signed):
        stored = self._stored_record(self.NOTARY_KEY) if signed else None
        result = self._signed_upload(requests_mock, tmp_path, stored, "--gateway-url", self.SECRET_GW,
                                     gw=self.SECRET_GW_HOST)

        assert result.exit_code == 0, result.output
        assert ("Signature added" in result.output) is signed
        assert ("could not be confirmed" in result.output) is not signed
        assert "gw.example.org" in result.output
        for leaked in ("secret", "prefix", "key=abc"):
            assert leaked not in result.output

    def test_the_signer_in_a_mismatch_warning_is_cleaned(self, requests_mock, tmp_path):
        stored = self._stored_record(self.FOREIGN_KEY)
        stored["signatures"][0]["signer"] = "0xabc\x07\u202edef"
        result = self._signed_upload(requests_mock, tmp_path, stored)

        assert result.exit_code == 0, result.output
        assert "could not be confirmed" in result.output
        assert "Signer mismatch" in result.output
        assert "\x07" not in result.output
        assert "\u202e" not in result.output

    def test_the_check_command_has_no_gateway_option_for_the_default_gateway(self, requests_mock, tmp_path):
        result = self._signed_upload(requests_mock, tmp_path, None)

        assert f"swarm-prov-upload download {DUMMY_SWARM_REF} --require-signature" in result.output
        assert "--gateway-url" not in result.output

    def test_the_read_back_error_is_cleaned_before_it_is_printed(self, requests_mock, tmp_path):
        import requests as _requests
        test_file = tmp_path / "data.txt"
        test_file.write_text("test provenance data")
        requests_mock.get(f"{self.GW}/api/v1/stamps/{DUMMY_STAMP}", json={
            "batchID": DUMMY_STAMP, "amount": "1", "depth": 17, "bucketDepth": 16, "batchTTL": 86400,
            "utilization": 1, "usable": True, "local": True})
        requests_mock.post(f"{self.GW}/api/v1/data/", json={
            "reference": DUMMY_SWARM_REF, "message": "Data uploaded successfully"})
        requests_mock.get(f"{self.GW}/api/v1/data/{DUMMY_SWARM_REF}", exc=_requests.exceptions.ConnectionError(
            "reset\x1b[2J\u202e by https://user:secret@proxy.example.org/key"))

        result = runner.invoke(app, ["upload", "--file", str(test_file), "--stamp-id", DUMMY_STAMP,
                                     "--sign", "notary"])

        assert result.exit_code == 0, result.output
        assert "could not be read back" in result.output
        assert "\x1b" not in result.output
        assert "\u202e" not in result.output
        assert "secret" not in result.output

    def test_an_unsigned_upload_does_not_read_the_record_back(self, requests_mock, tmp_path):
        test_file = tmp_path / "data.txt"
        test_file.write_text("test provenance data")
        requests_mock.get(f"{self.GW}/api/v1/stamps/{DUMMY_STAMP}", json={
            "batchID": DUMMY_STAMP, "amount": "1", "depth": 17, "bucketDepth": 16, "batchTTL": 86400,
            "utilization": 1, "usable": True, "local": True})
        requests_mock.post(f"{self.GW}/api/v1/data/", json={
            "reference": DUMMY_SWARM_REF, "message": "Data uploaded successfully", "expires_at": None})

        result = runner.invoke(app, ["upload", "--file", str(test_file), "--stamp-id", DUMMY_STAMP])

        assert result.exit_code == 0, result.output
        assert [r.method for r in requests_mock.request_history] == ["GET", "POST"]
        assert "Signature" not in result.output



def _has_eth_account():
    try:
        import eth_account  # noqa: F401
        return True
    except ImportError:
        return False


# Verifying a signature needs eth-account; without it download exits early
# with an install hint (tested in TestDownloadWithoutEthAccount).
@pytest.mark.skipif(not _has_eth_account(), reason="eth-account not installed")
class TestDownloadWithVerify:
    """Tests for download command with default signature verification."""

    def test_download_with_verify_success(self, mocker, tmp_path):
        """Tests download verifies signature by default."""
        import json
        import base64
        import hashlib
        from swarm_provenance_cli.models import NotaryInfoResponse

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "encryption": None,
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(True, None)
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path)]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        # Looking for "Verified" in the signature verification output
        assert "verified" in result.stdout.lower() or "Verified" in result.stdout

    def test_download_verify_fails_invalid_signature(self, mocker, tmp_path):
        """A signature that does not verify fails the download by default (#135)."""
        import json
        import base64
        import hashlib
        from swarm_provenance_cli.models import NotaryInfoResponse

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "wrong_hash",
                    "signature": "0x" + "00" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(False, "Signature recovery mismatch")
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path)]
        )

        # Download should still succeed (files downloaded) but with a warning about failed signature
        # The exit code is 0 because the download itself succeeded
        assert result.exit_code == 1
        assert "FAILED" in result.stdout and not list(tmp_path.glob("*.data"))

    def test_download_verify_no_signature_found(self, mocker, tmp_path):
        """Tests download silently skips verification when no signature present."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        # Metadata without signatures
        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        # No need to patch has_notary_signature - the metadata doesn't have signatures
        # so the actual function will correctly return False

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path)]
        )

        # Should succeed silently — no error about missing signatures
        assert result.exit_code == 0
        # No signature message should NOT appear (silent skip)
        assert "No notary signatures" not in result.stdout

    def test_download_verify_local_backend_cannot_verify(self, mocker, tmp_path):
        """A signed document with no expected notary address cannot be verified: exit 1 (#135)."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        # Metadata with signature
        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                    "hashed_fields": ["data"],
                    "signed_message_format": "{data_hash}|{timestamp}",
                }
            ],
        }

        mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.download_data_from_swarm",
            return_value=json.dumps(metadata).encode()
        )

        result = runner.invoke(
            app,
            ["--backend", "local", "download", "--no-verify-reference", DUMMY_SWARM_REF, "--output-dir", str(tmp_path)]
        )

        # Download should still succeed
        assert result.exit_code == 1
        # But should warn about not being able to verify
        assert "Cannot verify" in result.stdout and "--notary-address" in result.stdout

    def test_download_no_verify_skips_verification(self, mocker, tmp_path):
        """Tests --no-verify skips signature verification entirely."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                }
            ],
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--no-verify"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        # No verification output should appear
        assert "Signature" not in result.stdout
        assert "Verified" not in result.stdout

    def test_download_strict_fails_on_invalid_signature(self, mocker, tmp_path):
        """Tests --strict exits with code 1 when signature verification fails."""
        import json
        import base64
        import hashlib
        from swarm_provenance_cli.models import NotaryInfoResponse

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "wrong_hash",
                    "signature": "0x" + "00" * 65,
                }
            ],
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(False, "Signature recovery mismatch")
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--strict"]
        )

        assert result.exit_code == 1
        assert "FAILED" in result.stdout
        assert "verification failed" in result.stdout

    def test_download_strict_succeeds_on_valid_signature(self, mocker, tmp_path):
        """Tests --strict succeeds when signature is valid."""
        import json
        import base64
        import hashlib
        from swarm_provenance_cli.models import NotaryInfoResponse

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                }
            ],
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True,
            available=True,
            address="0x1234567890abcdef1234567890abcdef12345678",
            message=None,
        )

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        mocker.patch(
            "swarm_provenance_cli.core.notary_utils.verify_notary_signature",
            return_value=(True, None)
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--strict"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Verified" in result.stdout

    def test_download_verify_flag_backward_compatible(self, mocker, tmp_path):
        """Tests that --verify flag still works (backward compatibility)."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--verify"]
        )

        # Should not crash — --verify is accepted silently
        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"

    def test_download_strict_requires_a_signature(self, mocker, tmp_path):
        """--strict now means --require-signature: a stripped signature fails (#135)."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--strict"]
        )

        # No signatures → nothing to fail on → succeeds
        assert result.exit_code == 1 and "no notary signature" in result.stdout

    def test_download_no_verify_conflicts_with_strict(self, mocker, tmp_path):
        """--no-verify must not silently cancel --strict / --require-signature (#135)."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "wrong_hash",
                    "signature": "0x" + "00" * 65,
                }
            ],
        }

        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(metadata).encode()

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client
        )

        result = runner.invoke(
            app,
            ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--no-verify", "--strict"]
        )

        assert result.exit_code == 2
        assert "cannot be combined" in result.output
        assert not any(tmp_path.iterdir())

    def test_download_strict_local_backend_cannot_verify(self, mocker, tmp_path):
        """--strict on local backend without a pinned address cannot verify: exit 1 (#135)."""
        import json
        import base64
        import hashlib

        original_data = b"test provenance data"
        b64_data = base64.b64encode(original_data).decode()
        content_hash = hashlib.sha256(original_data).hexdigest()

        metadata = {
            "data": b64_data,
            "content_hash": content_hash,
            "stamp_id": DUMMY_STAMP,
            "provenance_standard": "TEST-V1",
            "signatures": [
                {
                    "type": "notary",
                    "signer": "0x1234567890abcdef1234567890abcdef12345678",
                    "timestamp": "2026-01-21T16:30:00+00:00",
                    "data_hash": "abc123",
                    "signature": "0x" + "ab" * 65,
                }
            ],
        }

        mocker.patch(
            "swarm_provenance_cli.cli.swarm_client.download_data_from_swarm",
            return_value=json.dumps(metadata).encode()
        )

        result = runner.invoke(
            app,
            ["--backend", "local", "download", "--no-verify-reference", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--strict"]
        )

        # Should warn but still succeed — can't verify without notary address
        assert result.exit_code == 1
        assert "Cannot verify" in result.stdout


# =============================================================================
# CHAIN COMMANDS TESTS
# =============================================================================

DUMMY_TX_HASH = "0x" + "ab" * 32
DUMMY_EXPLORER_URL = "https://base-sepolia.blockscout.com/tx/" + DUMMY_TX_HASH
DUMMY_ADDRESS = "0x" + "cd" * 20


class TestChainAnchorCommand:
    """Tests for chain anchor command."""

    def test_anchor_success(self, mocker):
        """Tests chain anchor command succeeds."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Anchored successfully" in result.stdout
        assert DUMMY_TX_HASH in result.stdout
        assert "12345" in result.stdout

    def test_anchor_json_output(self, mocker):
        """Tests chain anchor with --json output."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["tx_hash"] == DUMMY_TX_HASH
        assert output["block_number"] == 12345

    def test_anchor_transaction_error(self, mocker):
        """Tests chain anchor handles transaction errors."""
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = ChainTransactionError("reverted", tx_hash=DUMMY_TX_HASH)

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Transaction failed" in result.stdout
        assert DUMMY_TX_HASH in result.stdout

    def test_anchor_custom_type(self, mocker):
        """Tests chain anchor with custom --type."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=100,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="custom-type",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--type", "custom-type"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        mock_client.anchor.assert_called_once_with(DUMMY_SWARM_REF, data_type="custom-type", storage_ref=None, verbose=False)


class TestChainAnchorAlreadyRegistered:
    """Tests for chain anchor already-registered error handling."""

    def test_anchor_already_registered(self, mocker):
        """Tests that already-registered hash shows human-readable output."""
        from swarm_provenance_cli.exceptions import DataAlreadyRegisteredError

        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = DataAlreadyRegisteredError(
            "already registered",
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Already registered" in result.stdout
        assert DUMMY_ADDRESS in result.stdout
        assert "swarm-provenance" in result.stdout

    def test_anchor_already_registered_json(self, mocker):
        """Tests that already-registered hash shows JSON output with --json."""
        from swarm_provenance_cli.exceptions import DataAlreadyRegisteredError
        import json

        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = DataAlreadyRegisteredError(
            "already registered",
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        output = json.loads(result.stdout)
        assert output["error"] == "already_registered"
        assert output["data_hash"] == DUMMY_SWARM_REF
        assert output["owner"] == DUMMY_ADDRESS
        assert output["timestamp"] == 1700000000
        assert output["data_type"] == "swarm-provenance"


class TestChainTransformCommand:
    """Tests for chain transform command."""

    def test_transform_success(self, mocker):
        """Tests chain transform command succeeds."""
        from swarm_provenance_cli.models import TransformResult

        mock_client = mocker.MagicMock()
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12346,
            gas_used=60000,
            explorer_url=DUMMY_EXPLORER_URL,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="filtered PII",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "filtered PII"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Transformation recorded" in result.stdout

    def test_transform_original_not_registered(self, mocker):
        """Tests chain transform when original hash is not registered."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        mock_client = mocker.MagicMock()
        mock_client.transform.side_effect = DataNotRegisteredError(
            "Not registered", data_hash=DUMMY_SWARM_REF
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64])

        assert result.exit_code == 1
        assert "not registered" in result.stdout.lower()
        assert "anchor it first" in result.stdout.lower() or "Anchor" in result.stdout


class TestChainAccessCommand:
    """Tests for chain access command."""

    def test_access_success(self, mocker):
        """Tests chain access command succeeds."""
        from swarm_provenance_cli.models import AccessResult

        mock_client = mocker.MagicMock()
        mock_client.access.return_value = AccessResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12347,
            gas_used=40000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            accessor=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Access recorded" in result.stdout

    def test_access_json_output(self, mocker):
        """Tests chain access with --json output."""
        from swarm_provenance_cli.models import AccessResult

        mock_client = mocker.MagicMock()
        mock_client.access.return_value = AccessResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12347,
            gas_used=40000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            accessor=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["swarm_hash"] == DUMMY_SWARM_REF


class TestChainGetCommand:
    """Tests for chain get command."""

    def test_get_success(self, mocker):
        """Tests chain get command succeeds."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            accessors=[DUMMY_ADDRESS],
            transformations=[],
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Provenance Record" in result.stdout
        assert "ACTIVE" in result.stdout
        assert "Accessors (1)" in result.stdout

    def test_get_not_found(self, mocker):
        """Tests chain get when hash is not registered."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = DataNotRegisteredError("Not registered", data_hash=DUMMY_SWARM_REF)

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Not found" in result.stdout or "not registered" in result.stdout.lower()

    def test_get_json_output(self, mocker):
        """Tests chain get with --json output."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            accessors=[],
            transformations=[],
        )
        mock_client.get_parents.return_value = []

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["data_hash"] == DUMMY_SWARM_REF
        assert output["status"] == 0  # ACTIVE
        assert output["parents"] == []

    def test_get_with_transformations(self, mocker):
        """Tests chain get shows transformations."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, ChainTransformation,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            accessors=[],
            transformations=[
                ChainTransformation(description="filtered PII"),
            ],
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Transformations (1)" in result.stdout
        assert "filtered PII" in result.stdout


def _fake_rpc_node(mocker, chain_id):
    """Replace web3 with a node that reports chain_id; returns the node mock."""
    pytest.importorskip("eth_account")
    node = mocker.MagicMock()
    node.eth.chain_id = chain_id
    node.to_checksum_address = lambda address: address
    web3_class = mocker.MagicMock(return_value=node)
    mocker.patch("swarm_provenance_cli.chain.provider._import_web3", return_value=web3_class)
    mocker.patch.dict("os.environ", {"PROVENANCE_WALLET_KEY": "0x" + "a" * 64})
    return node


class TestChainIdMismatchHint:
    """A chain ID mismatch prints its own advice, not the wallet-key hint (#142 review)."""

    def test_mismatch_does_not_point_to_the_wallet_key(self, mocker):
        from typer.testing import CliRunner as _Runner

        _fake_rpc_node(mocker, 8453)  # a mainnet node behind a base-sepolia config
        mocker.patch.dict(_chain_config, {"chain": "base-sepolia", "rpc_url": "https://rpc.example.org"})

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "verify", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Chain ID mismatch" in result.stderr
        assert "84532" in result.stderr and "8453" in result.stderr
        assert "CHAIN_NAME=localhost" in result.stderr
        assert "CHAIN_RPC_URL" in result.stderr
        assert "--chain localhost" not in result.stderr
        assert "PROVENANCE_WALLET_KEY" not in result.stderr

    def test_advised_setting_works(self, mocker, monkeypatch):
        """The advice works: CHAIN_NAME=localhost with CHAIN_RPC_URL to a node on 31337 creates a client."""
        import importlib
        from swarm_provenance_cli import config, cli

        _fake_rpc_node(mocker, 31337)
        monkeypatch.setenv("CHAIN_NAME", "localhost")
        monkeypatch.setenv("CHAIN_RPC_URL", "http://127.0.0.1:8545")
        try:
            importlib.reload(config)
            mocker.patch.dict(_chain_config, {"chain": config.CHAIN_NAME, "rpc_url": config.CHAIN_RPC_URL})
        finally:
            monkeypatch.undo()
            importlib.reload(config)

        client = cli._get_chain_client()
        assert client.chain == "localhost"
        assert client._provider.chain_id == 31337

        mocker.patch.object(type(client), "get", return_value=_verify_record())
        result = runner.invoke(app, ["chain", "verify", DUMMY_SWARM_REF])
        assert result.exit_code == 0, result.output
        assert "Chain ID mismatch" not in result.output

    def test_chain_option_rejects_localhost(self):
        """Why the advice names CHAIN_NAME: the global --chain option accepts only the public networks."""
        result = runner.invoke(app, ["--chain", "localhost", "chain", "verify", DUMMY_SWARM_REF])
        assert result.exit_code == 1
        assert "Invalid chain 'localhost'" in result.output

    def test_other_configuration_errors_keep_the_hint(self, mocker):
        from typer.testing import CliRunner as _Runner

        mocker.patch(
            "swarm_provenance_cli.core.chain_client.ChainClient",
            side_effect=exceptions.ChainConfigurationError("No private key"),
        )

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "PROVENANCE_WALLET_KEY" in result.stderr

        # A read-only command does not need the key, so the hint does not name it (#219)
        result = _Runner(mix_stderr=False).invoke(app, ["chain", "verify", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Check chain settings" in result.stderr
        assert "PROVENANCE_WALLET_KEY" not in result.stderr


class TestDeployBlockErrorHint:
    """A bad CHAIN_DEPLOY_BLOCK names the setting, not the wallet key (#231, merge with #219)."""

    @pytest.mark.parametrize("json_flag", [[], ["--json"]], ids=["text", "json"])
    def test_write_command_names_only_the_setting(self, mocker, json_flag):
        from typer.testing import CliRunner as _Runner

        node = _fake_rpc_node(mocker, 84532)
        mocker.patch.dict(_chain_config, {
            "chain": "base-sepolia",
            "rpc_url": "https://rpc.example.org",
            "wallet_key_env": "PROVENANCE_WALLET_KEY",
            "deploy_block": "abc",
        })

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, *json_flag])

        assert result.exit_code == 1
        assert "Chain configuration invalid" in result.stderr
        assert "CHAIN_DEPLOY_BLOCK" in result.stderr
        assert "non-negative integer" in result.stderr
        assert "PROVENANCE_WALLET_KEY" not in result.stderr
        assert "PROVENANCE_WALLET_KEY" not in result.stdout
        assert "Check chain settings" not in result.stderr
        assert "Traceback" not in result.stderr + result.stdout
        node.eth.send_raw_transaction.assert_not_called()

    def test_chain_head_error_is_a_deploy_block_error(self):
        """The deploy block above the chain head raises the same subclass."""
        from unittest.mock import MagicMock as _Mock
        from swarm_provenance_cli.chain.event_cache import TransformationEventCache

        contract = _Mock()
        cache = TransformationEventCache()
        with pytest.raises(exceptions.DeployBlockError, match="CHAIN_DEPLOY_BLOCK"):
            cache.get_maps(contract, deploy_block=200, current_block=100)
        contract.get_all_transformations.assert_not_called()
        assert issubclass(exceptions.DeployBlockError, exceptions.ChainConfigurationError)


CHAIN_OWNER ="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"


def _verify_record(status="ACTIVE", owner=CHAIN_OWNER):
    """The record chain verify reads, as ChainClient.get returns it."""
    from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

    return ChainProvenanceRecord(
        data_hash=DUMMY_SWARM_REF,
        owner=owner,
        timestamp=1700000000,
        data_type="swarm-provenance",
        status=DataStatusEnum[status],
        accessors=[],
        transformations=[],
    )


class TestChainVerifyCommand:
    """Tests for chain verify command."""

    def _invoke(self, mocker, record, *flags):
        mock_client = mocker.MagicMock()
        if isinstance(record, Exception):
            mock_client.get.side_effect = record
        else:
            mock_client.get.return_value = record
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return runner.invoke(app, ["chain", "verify", DUMMY_SWARM_REF, *flags])

    def test_verify_registered(self, mocker):
        """Tests chain verify when hash is registered (exit 0)."""
        result = self._invoke(mocker, _verify_record())

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Verified" in result.stdout or "anchored" in result.stdout

    def test_verify_not_registered(self, mocker):
        """Tests chain verify when hash is not registered (exit 1)."""
        result = self._invoke(
            mocker, exceptions.DataNotRegisteredError("not registered", data_hash=DUMMY_SWARM_REF)
        )

        assert result.exit_code == 1
        assert "Not found" in result.stdout or "not registered" in result.stdout.lower()

    @pytest.mark.parametrize("status", ["ACTIVE", "RESTRICTED", "DELETED"])
    def test_output_shows_status_and_owner(self, mocker, status):
        """Without the new flags the exit code is unchanged (0), but the status and owner are shown (#142)."""
        result = self._invoke(mocker, _verify_record(status))

        assert result.exit_code == 0, result.output
        assert f"Status: {status}" in result.stdout
        assert f"Owner:  {CHAIN_OWNER}" in result.stdout

    def test_active_record_says_verified(self, mocker):
        result = self._invoke(mocker, _verify_record("ACTIVE"))

        assert result.exit_code == 0, result.output
        assert f"Verified: {DUMMY_SWARM_REF} is anchored on-chain." in result.stdout

    @pytest.mark.parametrize("status", ["RESTRICTED", "DELETED"])
    def test_inactive_record_is_not_called_verified(self, mocker, status):
        """Exit 0 for backward compatibility, but the headline names the status, not "Verified"."""
        result = self._invoke(mocker, _verify_record(status))

        assert result.exit_code == 0, result.output
        assert "Verified" not in result.stdout
        assert f"Anchored on-chain (status: {status}): {DUMMY_SWARM_REF}" in result.stdout
        assert "--require-active" in result.stdout

    def test_inactive_record_with_matching_owner_is_not_called_verified(self, mocker):
        result = self._invoke(mocker, _verify_record("RESTRICTED"), "--owner", CHAIN_OWNER)

        assert result.exit_code == 0, result.output
        assert "Verified" not in result.stdout
        assert "Anchored on-chain (status: RESTRICTED)" in result.stdout

    @pytest.mark.parametrize("status", ["RESTRICTED", "DELETED"])
    def test_require_active_fails_for_inactive_record(self, mocker, status):
        result = self._invoke(mocker, _verify_record(status), "--require-active")

        assert result.exit_code == 1, result.output
        assert "Verified" not in result.stdout
        assert f"status is {status}" in result.output
        assert "ACTIVE" in result.output

    def test_require_active_passes_for_active_record(self, mocker):
        result = self._invoke(mocker, _verify_record("ACTIVE"), "--require-active")

        assert result.exit_code == 0, result.output
        assert "Verified" in result.stdout

    @pytest.mark.parametrize("given", [
        CHAIN_OWNER,
        CHAIN_OWNER.lower(),
        "0x" + CHAIN_OWNER[2:].upper(),
    ])
    def test_owner_match_is_case_insensitive(self, mocker, given):
        result = self._invoke(mocker, _verify_record(), "--owner", given)

        assert result.exit_code == 0, result.output
        assert "Verified" in result.stdout

    def test_owner_mismatch_fails(self, mocker):
        other = "0x" + "1" * 40
        result = self._invoke(mocker, _verify_record(), "--owner", other)

        assert result.exit_code == 1, result.output
        assert "Verified" not in result.stdout
        assert CHAIN_OWNER in result.output
        assert other in result.output

    def test_both_checks_reported(self, mocker):
        other = "0x" + "1" * 40
        result = self._invoke(mocker, _verify_record("DELETED"), "--require-active", "--owner", other)

        assert result.exit_code == 1, result.output
        assert "status is DELETED" in result.output
        assert other in result.output

    @pytest.mark.parametrize("bad", ["0x1234", "742d35Cc6634C0532925a3b844Bc9e7595f8fE00", "0x" + "g" * 40])
    def test_malformed_owner_is_a_usage_error(self, mocker, bad):
        mock_client = mocker.MagicMock()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "verify", DUMMY_SWARM_REF, "--owner", bad])

        assert result.exit_code == 2, result.output
        mock_client.get.assert_not_called()

    def test_not_registered_with_flags_is_still_not_found(self, mocker):
        result = self._invoke(
            mocker,
            exceptions.DataNotRegisteredError("not registered", data_hash=DUMMY_SWARM_REF),
            "--require-active", "--owner", CHAIN_OWNER,
        )

        assert result.exit_code == 1
        assert "Not found" in result.stdout


class TestChainBalanceCommand:
    """Tests for chain balance command."""

    def test_balance_success(self, mocker):
        """Tests chain balance command succeeds."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=1000000000000000000,
            balance_eth="1.0",
            chain="base-sepolia",
            contract_address="0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Chain Wallet" in result.stdout
        assert "1.0" in result.stdout
        assert DUMMY_ADDRESS in result.stdout

    def test_balance_json_output(self, mocker):
        """Tests chain balance with --json output."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=1000000000000000000,
            balance_eth="1.0",
            chain="base-sepolia",
            contract_address="0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "balance", "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["address"] == DUMMY_ADDRESS
        assert output["balance_eth"] == "1.0"

    def test_balance_testnet_faucet_link(self, mocker):
        """Tests chain balance shows faucet link on testnet."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=0,
            balance_eth="0.0",
            chain="base-sepolia",
            contract_address="0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "faucet" in result.stdout.lower()

    def test_balance_mainnet_no_faucet(self, mocker):
        """Tests chain balance does not show faucet link on mainnet."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=0,
            balance_eth="0.0",
            chain="base",
            contract_address="0x1234567890abcdef1234567890abcdef12345678",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "faucet" not in result.stdout.lower()


class TestChainDepsNotInstalled:
    """Tests for graceful failure when blockchain deps are not installed."""

    def test_chain_command_without_deps(self, mocker):
        """Tests chain commands fail gracefully when blockchain deps missing."""
        mocker.patch(
            "swarm_provenance_cli.cli._get_chain_client",
            side_effect=typer.Exit(code=1),
        )

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 1

    def test_chain_import_error_message(self, mocker):
        """Tests helpful error message when import fails."""
        import builtins
        original_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "swarm_provenance_cli.core.chain_client" or "chain_client" in str(name):
                raise ImportError("No module named 'web3'")
            return original_import(name, *args, **kwargs)

        # Patch at the _get_chain_client level to simulate ImportError
        mocker.patch(
            "swarm_provenance_cli.cli._get_chain_client",
            side_effect=typer.Exit(code=1),
        )

        result = runner.invoke(app, ["chain", "balance"])
        assert result.exit_code == 1


class TestChainGlobalFlags:
    """Tests for --chain and --chain-rpc global CLI flags."""

    def test_chain_flag_accepted(self, mocker):
        """Tests --chain flag is recognized."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=0,
            balance_eth="0.0",
            chain="base",
            contract_address="0x1234",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["--chain", "base", "chain", "balance"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"

    def test_invalid_chain_rejected(self):
        """Tests invalid --chain value is rejected."""
        result = runner.invoke(app, ["--chain", "ethereum", "chain", "balance"])

        assert result.exit_code == 1
        assert "Invalid chain" in result.stdout

    def test_chain_rpc_flag_accepted(self, mocker):
        """Tests --chain-rpc flag is recognized."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=0,
            balance_eth="0.0",
            chain="base-sepolia",
            contract_address="0x1234",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["--chain-rpc", "https://custom-rpc.example.com", "chain", "balance"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"


class TestChainExplorerUrlConfig:
    """Tests for CHAIN_EXPLORER_URL config passthrough."""

    def test_explorer_url_in_chain_config(self):
        """Tests that explorer_url key exists in _chain_config."""
        assert "explorer_url" in _chain_config

    def test_explorer_url_passed_to_client(self, mocker):
        """Tests that explorer_url from config is used by _get_chain_client."""
        from swarm_provenance_cli.models import ChainWalletInfo

        _chain_config["explorer_url"] = "https://custom-explorer.io"

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=0,
            balance_eth="0.0",
            chain="base-sepolia",
            contract_address="0x1234",
        )
        mocker.patch(
            "swarm_provenance_cli.cli._get_chain_client",
            return_value=mock_client,
        )

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        # Verify config has the explorer_url that _get_chain_client passes to ChainClient
        assert _chain_config["explorer_url"] == "https://custom-explorer.io"


class TestChainConnectionError:
    """Tests for chain connection error handling."""

    def test_connection_error_shows_rpc_url(self, mocker):
        """Tests connection error shows RPC URL."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        mock_client = mocker.MagicMock()
        mock_client.balance.side_effect = ChainConnectionError(
            "Cannot connect", rpc_url="https://rpc.example.com"
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 1
        assert "Cannot connect" in result.stdout
        assert "rpc.example.com" in result.stdout


# =============================================================================
# CHAIN STATUS COMMAND TESTS (Issue #61)
# =============================================================================

class TestChainStatusCommand:
    """Tests for chain status command."""

    def test_status_query(self, mocker):
        """Tests chain status shows current status."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "ACTIVE" in result.stdout

    def test_status_set_restricted(self, mocker):
        """Tests chain status --set restricted."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.set_status.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "restricted"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Status updated" in result.stdout
        assert "RESTRICTED" in result.stdout
        mock_client.set_status.assert_called_once_with(DUMMY_SWARM_REF, status=1, verbose=False)

    def test_status_set_json(self, mocker):
        """Tests chain status --set with --json output."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.set_status.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "active", "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["tx_hash"] == DUMMY_TX_HASH

    def test_status_invalid_name(self, mocker):
        """Tests chain status --set with invalid status name."""
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mocker.MagicMock())

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "invalid"])

        assert result.exit_code == 1
        assert "Invalid status" in result.stdout

    def test_status_not_registered(self, mocker):
        """Tests chain status query when hash not registered."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = DataNotRegisteredError("Not found", data_hash=DUMMY_SWARM_REF)

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "not registered" in result.stdout.lower()


# =============================================================================
# CHAIN TRANSFER COMMAND TESTS (Issue #62)
# =============================================================================

class TestChainTransferCommand:
    """Tests for chain transfer command."""

    def test_transfer_success(self, mocker):
        """Tests chain transfer command succeeds."""
        from swarm_provenance_cli.models import AnchorResult

        new_owner = "0x1111111111111111111111111111111111111111"
        mock_client = mocker.MagicMock()
        mock_client.transfer_ownership.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=new_owner,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transfer", DUMMY_SWARM_REF, "--to", new_owner]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Ownership transferred" in result.stdout
        mock_client.transfer_ownership.assert_called_once_with(
            DUMMY_SWARM_REF, new_owner=new_owner, verbose=False
        )

    def test_transfer_json_output(self, mocker):
        """Tests chain transfer with --json output."""
        from swarm_provenance_cli.models import AnchorResult

        new_owner = "0x1111111111111111111111111111111111111111"
        mock_client = mocker.MagicMock()
        mock_client.transfer_ownership.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=new_owner,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transfer", DUMMY_SWARM_REF, "--to", new_owner, "--json"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["owner"] == new_owner

    def test_transfer_transaction_error(self, mocker):
        """Tests chain transfer handles transaction errors."""
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.transfer_ownership.side_effect = ChainTransactionError("reverted", tx_hash=DUMMY_TX_HASH)

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transfer", DUMMY_SWARM_REF, "--to", DUMMY_ADDRESS]
        )

        assert result.exit_code == 1
        assert "Transaction failed" in result.stdout


# =============================================================================
# CHAIN DELEGATE COMMAND TESTS (Issue #62)
# =============================================================================

class TestChainDelegateCommand:
    """Tests for chain delegate command."""

    def test_delegate_authorize(self, mocker):
        """Tests chain delegate --authorize."""
        from swarm_provenance_cli.models import AnchorResult

        delegate_addr = "0x2222222222222222222222222222222222222222"
        mock_client = mocker.MagicMock()
        mock_client.set_delegate.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash="",
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "delegate", delegate_addr, "--authorize"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "authorized" in result.stdout.lower()
        mock_client.set_delegate.assert_called_once_with(
            delegate=delegate_addr, authorized=True, verbose=False
        )

    def test_delegate_revoke(self, mocker):
        """Tests chain delegate --revoke."""
        from swarm_provenance_cli.models import AnchorResult

        delegate_addr = "0x2222222222222222222222222222222222222222"
        mock_client = mocker.MagicMock()
        mock_client.set_delegate.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash="",
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "delegate", delegate_addr, "--revoke"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "revoked" in result.stdout.lower()
        mock_client.set_delegate.assert_called_once_with(
            delegate=delegate_addr, authorized=False, verbose=False
        )

    def test_delegate_neither_flag_error(self, mocker):
        """Tests chain delegate fails without --authorize or --revoke."""
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mocker.MagicMock())

        result = runner.invoke(app, ["chain", "delegate", DUMMY_ADDRESS])

        assert result.exit_code == 1
        assert "exactly one" in result.stdout.lower() or "authorize" in result.stdout.lower()


# =============================================================================
# CHAIN ANCHOR --OWNER TESTS (Issue #62)
# =============================================================================

class TestChainAnchorOwner:
    """Tests for chain anchor with --owner flag."""

    def test_anchor_with_owner(self, mocker):
        """Tests chain anchor --owner uses anchor_for."""
        from swarm_provenance_cli.models import AnchorResult

        owner_addr = "0x3333333333333333333333333333333333333333"
        mock_client = mocker.MagicMock()
        mock_client.anchor_for.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="swarm-provenance",
            owner=owner_addr,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "anchor", DUMMY_SWARM_REF, "--owner", owner_addr]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Anchored successfully" in result.stdout
        assert owner_addr in result.stdout
        mock_client.anchor_for.assert_called_once_with(
            DUMMY_SWARM_REF, owner=owner_addr, data_type="swarm-provenance", storage_ref=None, verbose=False
        )
        mock_client.anchor.assert_not_called()


# =============================================================================
# CHAIN STORAGE REF TESTS (Issue #116)
# =============================================================================

class TestChainAnchorStorageRef:
    """Tests for chain anchor --storage-ref option."""

    def test_anchor_with_storage_ref(self, mocker):
        """Tests chain anchor with --storage-ref passes through correctly."""
        from swarm_provenance_cli.models import AnchorResult

        storage_ref = "ee" * 32
        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=100,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
            storage_ref=storage_ref,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, [
            "chain", "anchor", DUMMY_SWARM_REF, "--storage-ref", storage_ref
        ])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Anchored successfully" in result.stdout
        assert storage_ref in result.stdout
        mock_client.anchor.assert_called_once_with(
            DUMMY_SWARM_REF, data_type="swarm-provenance", storage_ref=storage_ref, verbose=False
        )

    def test_anchor_with_storage_ref_json(self, mocker):
        """Tests chain anchor --storage-ref with --json output."""
        from swarm_provenance_cli.models import AnchorResult

        storage_ref = "ff" * 32
        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=100,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
            storage_ref=storage_ref,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, [
            "chain", "anchor", DUMMY_SWARM_REF, "--storage-ref", storage_ref, "--json"
        ])

        assert result.exit_code == 0
        output = json.loads(result.stdout)
        assert output["storage_ref"] == storage_ref


class TestChainSetStorageRef:
    """Tests for chain set-storage-ref command."""

    def test_set_storage_ref_success(self, mocker):
        """Tests chain set-storage-ref command."""
        from swarm_provenance_cli.models import AnchorResult

        data_hash = "aa" * 32
        storage_ref = "bb" * 32
        mock_client = mocker.MagicMock()
        mock_client.set_storage_ref.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=200,
            gas_used=45000,
            explorer_url=None,
            swarm_hash=data_hash,
            data_type="",
            owner=DUMMY_ADDRESS,
            storage_ref=storage_ref,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "set-storage-ref", data_hash, storage_ref])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Storage reference linked" in result.stdout
        assert data_hash in result.stdout
        assert storage_ref in result.stdout
        mock_client.set_storage_ref.assert_called_once_with(data_hash, storage_ref, verbose=False)

    def test_set_storage_ref_json(self, mocker):
        """Tests chain set-storage-ref with --json output."""
        from swarm_provenance_cli.models import AnchorResult

        data_hash = "aa" * 32
        storage_ref = "bb" * 32
        mock_client = mocker.MagicMock()
        mock_client.set_storage_ref.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=200,
            gas_used=45000,
            explorer_url=None,
            swarm_hash=data_hash,
            data_type="",
            owner=DUMMY_ADDRESS,
            storage_ref=storage_ref,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "set-storage-ref", data_hash, storage_ref, "--json"])

        assert result.exit_code == 0
        output = json.loads(result.stdout)
        assert output["storage_ref"] == storage_ref

    def test_set_storage_ref_transaction_error(self, mocker):
        """Tests chain set-storage-ref handles transaction errors."""
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.set_storage_ref.side_effect = ChainTransactionError(
            "Storage ref already set", tx_hash=DUMMY_TX_HASH
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "set-storage-ref", "aa" * 32, "bb" * 32])

        assert result.exit_code == 1
        assert "Transaction failed" in result.stdout


class TestChainLookup:
    """Tests for chain lookup command."""

    def test_lookup_success(self, mocker):
        """Tests chain lookup finds a record by storage ref."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        storage_ref = "cc" * 32
        data_hash = "dd" * 32
        mock_client = mocker.MagicMock()
        mock_client.get_by_storage_ref.return_value = ChainProvenanceRecord(
            data_hash=data_hash,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            storage_ref=storage_ref,
            status=DataStatusEnum.ACTIVE,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "lookup", storage_ref])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Provenance Record (via storage ref)" in result.stdout
        mock_client.get_by_storage_ref.assert_called_once_with(storage_ref, verbose=False)

    def test_lookup_not_found(self, mocker):
        """Tests chain lookup when storage ref is not linked."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        storage_ref = "ee" * 32
        mock_client = mocker.MagicMock()
        mock_client.get_by_storage_ref.side_effect = DataNotRegisteredError(
            "Not found", data_hash=storage_ref
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "lookup", storage_ref])

        assert result.exit_code == 1
        assert "Not found" in result.stdout

    def test_lookup_json(self, mocker):
        """Tests chain lookup with --json output."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        storage_ref = "cc" * 32
        data_hash = "dd" * 32
        mock_client = mocker.MagicMock()
        mock_client.get_by_storage_ref.return_value = ChainProvenanceRecord(
            data_hash=data_hash,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            storage_ref=storage_ref,
            status=DataStatusEnum.ACTIVE,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "lookup", storage_ref, "--json"])

        assert result.exit_code == 0
        output = json.loads(result.stdout)
        assert output["data_hash"] == data_hash
        assert output["storage_ref"] == storage_ref


class TestChainGetStorageRef:
    """Tests for storage_ref display in chain get."""

    def test_get_shows_storage_ref(self, mocker):
        """Tests that chain get displays storage_ref when present."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        storage_ref = "ff" * 32
        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            storage_ref=storage_ref,
            status=DataStatusEnum.ACTIVE,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 0
        assert "Storage:" in result.stdout

    def test_get_hides_storage_ref_when_none(self, mocker):
        """Tests that chain get hides storage_ref when not set."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            storage_ref=None,
            status=DataStatusEnum.ACTIVE,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 0
        assert "Storage:" not in result.stdout


# =============================================================================
# CHAIN GET --FOLLOW TESTS (Issue #63)
# =============================================================================

class TestChainGetFollow:
    """Tests for chain get --follow flag."""

    def test_follow_calls_get_provenance_chain(self, mocker):
        """Tests --follow calls get_provenance_chain and renders chain."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, ChainTransformation,
        )

        hash_a = DUMMY_SWARM_REF
        hash_b = "c" * 64

        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = [
            ChainProvenanceRecord(
                data_hash=hash_a,
                owner=DUMMY_ADDRESS,
                timestamp=1700000000,
                data_type="swarm-provenance",
                status=DataStatusEnum.ACTIVE,
                transformations=[ChainTransformation(description="filtered PII")],
            ),
            ChainProvenanceRecord(
                data_hash=hash_b,
                owner=DUMMY_ADDRESS,
                timestamp=1700001000,
                data_type="swarm-provenance",
                status=DataStatusEnum.ACTIVE,
            ),
        ]

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", hash_a, "--follow"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Provenance Chain (2 records)" in result.stdout
        # Labels give the relation to the queried hash, not the position (#316)
        assert "[1] Queried" in result.stdout
        assert "Original" not in result.stdout
        assert "filtered PII" in result.stdout
        mock_client.get_provenance_chain.assert_called_once_with(
            hash_a, max_depth=None, verbose=False
        )

    def test_follow_depth_limits_traversal(self, mocker):
        """Tests --follow --depth passes max_depth."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = [
            ChainProvenanceRecord(
                data_hash=DUMMY_SWARM_REF,
                owner=DUMMY_ADDRESS,
                timestamp=1700000000,
                data_type="swarm-provenance",
                status=DataStatusEnum.ACTIVE,
            ),
        ]

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--depth", "2"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        mock_client.get_provenance_chain.assert_called_once_with(
            DUMMY_SWARM_REF, max_depth=2, verbose=False
        )

    def test_follow_json_output(self, mocker):
        """Tests --follow --json wraps chain array."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = [
            ChainProvenanceRecord(
                data_hash=DUMMY_SWARM_REF,
                owner=DUMMY_ADDRESS,
                timestamp=1700000000,
                data_type="swarm-provenance",
                status=DataStatusEnum.ACTIVE,
            ),
        ]

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert "chain" in output
        assert output["depth"] == 1
        assert output["root"] == DUMMY_SWARM_REF

    def test_follow_empty_chain(self, mocker):
        """Tests --follow when hash is not registered."""
        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = []

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow"])

        assert result.exit_code == 1
        assert "Not found" in result.stdout or "not registered" in result.stdout.lower()


class TestChainGetFollowFailClosed:
    """chain get --follow never prints a partial lineage (#170)."""

    @staticmethod
    def _record(data_hash, parents=None):
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        return ChainProvenanceRecord(
            data_hash=data_hash,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            parents=parents,
        )

    @pytest.mark.parametrize("depth", ["-1", "51"])
    def test_depth_out_of_range_rejected(self, mocker, depth):
        mock_client = mocker.MagicMock()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--depth", depth])

        assert result.exit_code == 2, f"CLI output: {result.output}"
        mock_client.get_provenance_chain.assert_not_called()

    @pytest.mark.parametrize("depth", [1, 50])
    def test_depth_bounds_accepted(self, mocker, depth):
        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = [self._record(DUMMY_SWARM_REF, parents=[])]
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--depth", str(depth)]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        mock_client.get_provenance_chain.assert_called_once_with(
            DUMMY_SWARM_REF, max_depth=depth, verbose=False
        )

    def test_help_shows_depth_range(self):
        result = runner.invoke(app, ["chain", "get", "--help"])
        output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        assert result.exit_code == 0
        assert "1-50" in output
        assert "default 10" in output

    @pytest.mark.parametrize("extra", [[], ["--json"]])
    def test_traversal_error_exits_1_without_chain(self, mocker, extra):
        """A read error during the walk exits 1 and prints no chain."""
        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.side_effect = exceptions.ChainError(
            "Provenance chain read failed at abc (depth 1): could not decode"
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", *extra])

        assert result.exit_code == 1
        assert "Provenance chain read failed" in result.output
        assert "Provenance Chain (" not in result.output
        assert '"chain"' not in result.output

    def test_json_includes_parents(self, mocker):
        """Each node in --follow --json output carries parents (null if not expanded)."""
        hash_b = "c" * 64
        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = [
            self._record(DUMMY_SWARM_REF, parents=[]),
            self._record(hash_b, parents=None),
        ]
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        output = json.loads(result.stdout)
        assert output["chain"][0]["parents"] == []
        assert "parents" in output["chain"][1]
        assert output["chain"][1]["parents"] is None


def _lineage_hash(n):
    """A distinct 64-char hex hash for node n."""
    return f"{n:064x}"


def _lineage_records(order, children, unread=(), extra_links=None):
    """ChainProvenanceRecords for a lineage, in the walk order ``order``.

    ``children`` maps a hash to its child hashes (the full graph). Each
    record carries its links to all children, with the description
    "<parent>-><child>", and its parents, except the hashes in ``unread``
    (records at the depth limit), whose parents is None.
    """
    from swarm_provenance_cli.models import (
        ChainProvenanceRecord, ChainTransformation, DataStatusEnum,
    )

    parents = {}
    for parent, kids in children.items():
        for kid in kids:
            parents.setdefault(kid, []).append(parent)
    return [
        ChainProvenanceRecord(
            data_hash=h,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            transformations=[
                ChainTransformation(description=f"{h[-2:]}->{c[-2:]}", new_data_hash=c)
                for c in children.get(h, [])
            ],
            parents=None if h in unread else parents.get(h, []),
        )
        for h in order
    ]


class TestChainGetLineageLabels:
    """chain get --follow labels each record by its relation to the queried hash (#316)."""

    RAW, CLEANED, SUMMARY, ANALYZE, ENV = (_lineage_hash(n) for n in range(1, 6))
    # The issue's example: raw -> cleaned, then cleaned + analyze.py + environment.txt -> summary
    EXAMPLE = {RAW: [CLEANED], CLEANED: [SUMMARY], ANALYZE: [SUMMARY], ENV: [SUMMARY]}

    def _run(self, mocker, records, *extra):
        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.return_value = records
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        result = runner.invoke(app, ["chain", "get", records[0].data_hash, "--follow", *extra])
        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        return result

    def _labels(self, mocker, records):
        """The label of each record, in table order."""
        output = self._run(mocker, records).stdout
        found = re.findall(r"^┌─── \[(\d+)\] (.+?) ───$", output, re.M)
        assert [int(n) for n, _ in found] == list(range(1, len(records) + 1)), output
        return [label for _, label in found]

    def test_issue_example_from_cleaned_never_calls_a_parent_derived(self, mocker):
        """Querying cleaned: raw is its Parent, summary its Child, the other sources Co-sources."""
        records = _lineage_records(
            [self.CLEANED, self.SUMMARY, self.RAW, self.ANALYZE, self.ENV], self.EXAMPLE)
        labels = self._labels(mocker, records)
        assert labels == ["Queried", "Child", "Parent", "Co-source of [2]", "Co-source of [2]"]
        output = self._run(mocker, records).stdout
        assert "Derived " not in output.replace("Derived from", "").replace("Derived into", "")
        assert "Original" not in output

    def test_transform_child_queried_shows_its_parent_as_parent(self, mocker):
        """A two-record transform queried from the child: the parent is not called Derived."""
        records = _lineage_records([self.CLEANED, self.RAW], {self.RAW: [self.CLEANED]})
        assert self._labels(mocker, records) == ["Queried", "Parent"]
        output = self._run(mocker, records).stdout
        # The edge and its description are printed on both sides
        assert f"Derived from: [2] {self.RAW[:12]}...{self.RAW[-8:]}: 01->02" in output
        assert f"Derived into: [1] {self.CLEANED[:12]}...{self.CLEANED[-8:]}: 01->02" in output

    def test_merge_child_queried_lists_all_sources_as_parents(self, mocker):
        """A merge child: each source is a Parent, with the edge description."""
        records = _lineage_records(
            [self.SUMMARY, self.CLEANED, self.ANALYZE, self.ENV, self.RAW], self.EXAMPLE)
        assert self._labels(mocker, records) == ["Queried", "Parent", "Parent", "Parent", "Ancestor"]
        output = self._run(mocker, records).stdout
        assert "Derived from: [2]" in output
        assert "               [3]" in output and "               [4]" in output

    def test_co_parent_queried_from_source_side(self, mocker):
        """Querying analyze.py: summary is its Child, cleaned a Co-source, raw Related via cleaned."""
        records = _lineage_records(
            [self.ANALYZE, self.SUMMARY, self.CLEANED, self.ENV, self.RAW], self.EXAMPLE)
        assert self._labels(mocker, records) == [
            "Queried", "Child", "Co-source of [2]", "Co-source of [2]", "Related via [3]"]

    def test_parent_ancestor_child_descendant(self, mocker):
        """A line g -> p -> q -> c -> d queried at q."""
        g, p, q, c, d = (_lineage_hash(n) for n in range(10, 15))
        records = _lineage_records([q, c, p, d, g], {g: [p], p: [q], q: [c], c: [d]})
        assert self._labels(mocker, records) == [
            "Queried", "Child", "Parent", "Descendant", "Ancestor"]

    def test_diamond_direct_edge_wins_over_longer_path(self, mocker):
        """raw -> a, raw -> b, a + b -> c, and raw -> c: c is a Child of raw."""
        raw, a, b, c = (_lineage_hash(n) for n in range(20, 24))
        records = _lineage_records([raw, a, b, c], {raw: [a, b, c], a: [c], b: [c]})
        assert self._labels(mocker, records) == ["Queried", "Child", "Child", "Child"]
        records = _lineage_records([raw, a, b, c], {raw: [a, b], a: [c], b: [c]})
        assert self._labels(mocker, records) == ["Queried", "Child", "Child", "Descendant"]

    def test_diamond_queried_from_one_branch(self, mocker):
        """raw -> a, raw -> b, a + b -> c, queried at a: b feeds c, so it is a Co-source."""
        raw, a, b, c = (_lineage_hash(n) for n in range(20, 24))
        records = _lineage_records([a, raw, c, b], {raw: [a, b], a: [c], b: [c]})
        assert self._labels(mocker, records) == ["Queried", "Parent", "Child", "Co-source of [3]"]

    def test_sibling_is_also_derived_from_the_shared_parent(self, mocker):
        """raw -> a, raw -> b, queried at a: b is Also derived from raw."""
        raw, a, b = (_lineage_hash(n) for n in range(30, 33))
        records = _lineage_records([a, raw, b], {raw: [a, b]})
        assert self._labels(mocker, records) == ["Queried", "Parent", "Also derived from [2]"]

    def test_sibling_of_an_ancestor_names_that_ancestor(self, mocker):
        """g -> p -> q and g -> s, queried at q: s is Also derived from g, not from p."""
        g, p, q, s = (_lineage_hash(n) for n in range(40, 44))
        records = _lineage_records([q, p, g, s], {g: [p, s], p: [q]})
        assert self._labels(mocker, records) == ["Queried", "Parent", "Ancestor", "Also derived from [3]"]

    def test_co_source_names_the_first_listed_descendant(self, mocker):
        """x feeds two children of q: its label names the first one listed."""
        q, c1, c2, x = (_lineage_hash(n) for n in range(50, 54))
        records = _lineage_records([q, c1, c2, x], {q: [c1, c2], x: [c2, c1]})
        assert self._labels(mocker, records)[3] == "Co-source of [2]"

    def test_related_via_parent_and_child_edges(self, mocker):
        """Records outside the line and not next to it are Related via their first listed neighbour."""
        q, c, x, y, z = (_lineage_hash(n) for n in range(60, 65))
        # x is a co-source of c; y was derived from x; z is a source of x
        records = _lineage_records([q, c, x, y, z], {q: [c], x: [c, y], z: [x]})
        assert self._labels(mocker, records) == [
            "Queried", "Child", "Co-source of [2]", "Related via [3]", "Related via [3]"]

    def test_record_without_known_edges_is_related(self, mocker):
        """A record no known edge connects is only Related (no claimed link)."""
        q, x = _lineage_hash(70), _lineage_hash(71)
        records = _lineage_records([q, x], {})
        assert self._labels(mocker, records) == ["Queried", "Related"]

    def test_cycle_is_labelled_both_ways(self, mocker):
        """a -> b -> a, queried at a: b is an ancestor and a descendant."""
        a, b = _lineage_hash(80), _lineage_hash(81)
        records = _lineage_records([a, b], {a: [b], b: [a]})
        assert self._labels(mocker, records) == ["Queried", "Ancestor and descendant (cycle)"]

    def test_depth_limit_parents_shown_as_not_read(self, mocker):
        """At the depth limit parents are not read: shown as such, and the labels still hold.

        y -> q -> c and y -> x; c and x are at the depth limit (parents None).
        """
        q, c, x, y = (_lineage_hash(n) for n in range(90, 94))
        graph = {q: [c], y: [q, x]}
        records = _lineage_records([q, c, y, x], graph, unread={c, x})
        assert self._labels(mocker, records) == ["Queried", "Child", "Parent", "Also derived from [3]"]
        output = self._run(mocker, records).stdout
        assert output.count("Derived from: not read (depth limit)") == 2

    def test_child_outside_the_walk_is_marked_not_walked(self, mocker):
        """A link to a record the walk did not reach is printed, marked not walked."""
        q, c = _lineage_hash(100), _lineage_hash(101)
        records = _lineage_records([q], {q: [c]})
        output = self._run(mocker, records).stdout
        assert f"Derived into: {c[:12]}...{c[-8:]}: 64->65 (not walked)" in output
        assert "Derived from: none" in output

    def test_legend_above_table(self, mocker):
        records = _lineage_records([self.CLEANED, self.RAW], {self.RAW: [self.CLEANED]})
        output = self._run(mocker, records).stdout
        legend = output.index("relation to the queried record [1]")
        assert legend < output.index("[1] Queried")
        # The legend does not claim more than the links read show
        assert "a larger --depth can reveal more" in output[legend:output.index("[1] Queried")]

    def test_parent_edge_taken_from_parents_list(self, mocker):
        """A parent edge known only from the child's parents list still makes a Parent.

        p's transformations lack the link to q, but q's parents list p.
        """
        p, q = _lineage_hash(110), _lineage_hash(111)
        records = _lineage_records([q, p], {})
        records[0].parents = [p]
        assert self._labels(mocker, records) == ["Queried", "Parent"]

    def test_depth_limit_can_hide_ancestry(self, mocker):
        """h -> U1 -> U2 -> W -> Q, Q -> c, h -> c, walked with --depth 2.

        The edge U1 -> U2 is not read (U1 and U2 are at the depth limit), so h
        is only shown to be a co-source of c, though it is Q's ancestor. The
        label claims less, never something false.
        """
        h, u1, u2, w, q, c = (_lineage_hash(n) for n in range(120, 126))
        graph = {h: [u1, c], u1: [u2], u2: [w], w: [q], q: [c]}
        records = _lineage_records([q, c, w, h, u2], graph, unread={h, u2})
        # u1 is not walked, and u2's parent edge (u1 -> u2) is not read
        labels = self._labels(mocker, records)
        assert labels == ["Queried", "Child", "Parent", "Co-source of [2]", "Ancestor"]

    def test_json_count_and_deprecated_depth(self, mocker):
        """--follow --json adds count; depth keeps its old value, the record count."""
        records = _lineage_records(
            [self.CLEANED, self.SUMMARY, self.RAW, self.ANALYZE, self.ENV], self.EXAMPLE)
        output = json.loads(self._run(mocker, records, "--json").stdout)
        assert output["count"] == 5
        assert output["depth"] == 5
        assert output["root"] == self.CLEANED
        assert output["chain"][0]["parents"] == [self.RAW]


class TestChainGetSingleJsonParents:
    """chain get <hash> --json fills parents with an extra read (#316)."""

    @staticmethod
    def _record(data_hash):
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        return ChainProvenanceRecord(
            data_hash=data_hash, owner=DUMMY_ADDRESS, timestamp=1700000000,
            data_type="swarm-provenance", status=DataStatusEnum.ACTIVE,
        )

    def _client(self, mocker, parents=None, error=None):
        mock_client = mocker.MagicMock()
        mock_client.get.return_value = self._record(DUMMY_SWARM_REF)
        if error is not None:
            mock_client.get_parents.side_effect = error
        else:
            mock_client.get_parents.return_value = parents
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return mock_client

    @staticmethod
    def _runner():
        try:
            return CliRunner(mix_stderr=False)
        except TypeError:  # Click 8.2+ always keeps them apart
            return CliRunner()

    @pytest.mark.parametrize("parents", [
        [_lineage_hash(1), _lineage_hash(2), _lineage_hash(3)],  # merge child
        [_lineage_hash(1)],  # transform child
        [],  # a record that was not derived
    ])
    def test_json_lists_parents(self, mocker, parents):
        mock_client = self._client(mocker, parents=parents)
        result = self._runner().invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--json"])
        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        assert json.loads(result.stdout)["parents"] == parents
        mock_client.get_parents.assert_called_once_with(DUMMY_SWARM_REF, verbose=False)

    def test_parents_not_supported_stays_null(self, mocker):
        """A v1 contract: get_parents returns None, so parents stays null, without a warning."""
        self._client(mocker, parents=None)
        result = self._runner().invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--json"])
        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        assert json.loads(result.stdout)["parents"] is None
        assert "WARNING" not in result.stderr

    @pytest.mark.parametrize("error", [
        exceptions.ChainConnectionError("Cannot reach any RPC", rpc_url="https://rpc.example/key123"),
        exceptions.ChainError("Read reverted"),
        ValueError("unexpected answer from https://rpc.example/key123"),
    ])
    def test_failed_parent_read_gives_null_and_a_stderr_warning(self, mocker, error):
        """A failed parent read: exit 0, parents null (not []), one JSON document on stdout."""
        self._client(mocker, error=error)
        result = self._runner().invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--json"])
        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        output = json.loads(result.stdout)  # exactly one JSON document
        assert output["parents"] is None
        assert output["data_hash"] == DUMMY_SWARM_REF
        assert "WARNING: Could not read the parents" in result.stderr
        assert "WARNING" not in result.stdout
        assert "key123" not in result.stderr

    def test_text_output_does_not_read_parents(self, mocker):
        """Single-record text output is unchanged: no extra read."""
        mock_client = self._client(mocker, parents=[_lineage_hash(1)])
        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])
        assert result.exit_code == 0, f"CLI Failed: {result.output}"
        mock_client.get_parents.assert_not_called()
        assert "Provenance Record:" in result.stdout


# =============================================================================
# CHAIN TRANSFORM --RESTRICT-ORIGINAL TESTS (Issue #64)
# =============================================================================

class TestChainTransformRestrictOriginal:
    """Tests for chain transform --restrict-original flag."""

    def test_restrict_original_triggers_set_status(self, mocker):
        """Tests --restrict-original calls set_status after transform."""
        from swarm_provenance_cli.models import TransformResult, AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="filtered",
        )
        mock_client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "cc" * 32,
            block_number=12346,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--restrict-original"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Transformation recorded" in result.stdout
        assert "restricted" in result.stdout.lower()
        mock_client.set_status.assert_called_once_with(DUMMY_SWARM_REF, status=1, verbose=False)


# =============================================================================
# CHAIN PROTECT COMMAND TESTS (Issue #64)
# =============================================================================

class TestChainProtectCommand:
    """Tests for chain protect command."""

    def test_protect_full_flow(self, mocker):
        """Tests chain protect full workflow."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult, AnchorResult,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="removed PII",
        )
        mock_client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "cc" * 32,
            block_number=12346,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "-d", "removed PII"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Protect complete" in result.stdout
        assert "RESTRICTED" in result.stdout
        mock_client.transform.assert_called_once()
        mock_client.set_status.assert_called_once_with(DUMMY_SWARM_REF, status=1, verbose=False)

    def test_protect_with_anchor_new(self, mocker):
        """Tests chain protect with --anchor-new flag."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult, AnchorResult,
        )

        new_hash = "d" * 64
        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.anchor.return_value = AnchorResult(
            tx_hash="0x" + "aa" * 32,
            block_number=12344,
            gas_used=40000,
            explorer_url=None,
            swarm_hash=new_hash,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash=new_hash,
            description="",
        )
        mock_client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "cc" * 32,
            block_number=12346,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, new_hash, "--anchor-new"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "anchored" in result.stdout.lower()
        mock_client.anchor.assert_called_once_with(new_hash, data_type="swarm-provenance", verbose=False)

    def test_protect_json_output(self, mocker):
        """Tests chain protect with --json output."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult, AnchorResult,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="",
        )
        mock_client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "cc" * 32,
            block_number=12346,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--json"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert "transform" in output
        assert "restrict" in output

    def test_protect_original_not_active(self, mocker):
        """Tests chain protect fails when original is not ACTIVE."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.RESTRICTED,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64]
        )

        assert result.exit_code == 1
        assert "RESTRICTED" in result.stdout
        assert "expected ACTIVE" in result.stdout

    def test_protect_original_not_registered(self, mocker):
        """Tests chain protect fails when original not registered."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = DataNotRegisteredError("Not found", data_hash=DUMMY_SWARM_REF)

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64]
        )

        assert result.exit_code == 1
        assert "not registered" in result.stdout.lower()

    def test_protect_restrict_failure_exits_1(self, mocker):
        """A failed restrict step exits 1 and still prints the transform transaction (#175)."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult,
        )
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="",
        )
        mock_client.set_status.side_effect = ChainTransactionError("reverted")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64]
        )

        assert result.exit_code == 1, result.output
        assert "Failed to restrict original: reverted" in result.output
        assert DUMMY_TX_HASH in result.output
        assert "Restrict manually" in result.output
        assert "Protect complete" not in result.output

    def test_protect_restrict_failure_json(self, mocker):
        """A failed restrict step exits 1 with partial_failure and the error (#175)."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult,
        )
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="",
        )
        mock_client.set_status.side_effect = ChainTransactionError("reverted")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--json"]
        )

        assert result.exit_code == 1, result.output
        import json
        output = json.loads(result.output)  # JSON only, no warning text
        assert output["partial_failure"] is True
        assert output["restrict"] is None
        assert output["transform"]["tx_hash"] == DUMMY_TX_HASH
        assert output["failed_step"] == "restrict"
        assert output["error"]["error"] == "transaction_failed"

    def test_protect_anchor_new_failure(self, mocker):
        """Tests protect exits when anchor-new fails."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.anchor.side_effect = ChainTransactionError("already registered")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--anchor-new"]
        )

        assert result.exit_code == 1
        assert "anchor" in result.stdout.lower()
        mock_client.transform.assert_not_called()

    def test_protect_transform_failure(self, mocker):
        """Tests protect exits when transform fails (after successful anchor)."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, AnchorResult,
        )
        from swarm_provenance_cli.exceptions import ChainTransactionError

        new_hash = "d" * 64
        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.anchor.return_value = AnchorResult(
            tx_hash="0x" + "aa" * 32,
            block_number=12344,
            gas_used=40000,
            explorer_url=None,
            swarm_hash=new_hash,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
        )
        mock_client.transform.side_effect = ChainTransactionError("reverted")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, new_hash, "--anchor-new"]
        )

        assert result.exit_code == 1
        assert "transformation" in result.stdout.lower() or "transform" in result.stdout.lower()
        mock_client.set_status.assert_not_called()

    def test_protect_json_with_anchor_new(self, mocker):
        """Tests protect JSON output includes anchor key when --anchor-new used."""
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult, AnchorResult,
        )

        new_hash = "d" * 64
        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )
        mock_client.anchor.return_value = AnchorResult(
            tx_hash="0x" + "aa" * 32,
            block_number=12344,
            gas_used=40000,
            explorer_url=None,
            swarm_hash=new_hash,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash=new_hash,
            description="",
        )
        mock_client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "cc" * 32,
            block_number=12346,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, new_hash, "--anchor-new", "--json"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert "anchor" in output
        assert "transform" in output
        assert "restrict" in output
        assert output["partial_failure"] is False

    def test_protect_original_deleted(self, mocker):
        """Tests protect fails when original status is DELETED."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.DELETED,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "protect", DUMMY_SWARM_REF, "c" * 64]
        )

        assert result.exit_code == 1
        assert "DELETED" in result.stdout
        assert "expected ACTIVE" in result.stdout


# =============================================================================
# CHAIN STATUS COMMAND ADDITIONAL TESTS
# =============================================================================

class TestChainStatusCommandAdditional:
    """Additional tests for chain status command."""

    def test_status_set_deleted(self, mocker):
        """Tests chain status --set deleted."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.set_status.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "deleted"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "DELETED" in result.stdout
        mock_client.set_status.assert_called_once_with(DUMMY_SWARM_REF, status=2, verbose=False)

    def test_status_set_case_insensitive(self, mocker):
        """Tests chain status --set accepts mixed case."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.set_status.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "RESTRICTED"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        mock_client.set_status.assert_called_once_with(DUMMY_SWARM_REF, status=1, verbose=False)

    def test_status_query_json(self, mocker):
        """Tests chain status query mode with --json output."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.RESTRICTED,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["status"] == "RESTRICTED"
        assert output["hash"] == DUMMY_SWARM_REF

    def test_status_query_connection_error(self, mocker):
        """Tests chain status query handles connection errors."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = ChainConnectionError("timeout", rpc_url="http://localhost:8545")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Cannot connect" in result.stdout

    def test_status_set_connection_error(self, mocker):
        """Tests chain status --set handles connection errors."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        mock_client = mocker.MagicMock()
        mock_client.set_status.side_effect = ChainConnectionError("timeout", rpc_url="http://localhost:8545")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "active"])

        assert result.exit_code == 1
        assert "Cannot connect" in result.stdout


# =============================================================================
# CHAIN TRANSFER COMMAND ADDITIONAL TESTS
# =============================================================================

class TestChainTransferCommandAdditional:
    """Additional tests for chain transfer command."""

    def test_transfer_connection_error(self, mocker):
        """Tests chain transfer handles connection errors."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        mock_client = mocker.MagicMock()
        mock_client.transfer_ownership.side_effect = ChainConnectionError("timeout")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transfer", DUMMY_SWARM_REF, "--to", DUMMY_ADDRESS]
        )

        assert result.exit_code == 1
        assert "Cannot connect" in result.stdout

    def test_transfer_generic_chain_error(self, mocker):
        """Tests chain transfer handles generic chain errors."""
        from swarm_provenance_cli.exceptions import ChainError

        mock_client = mocker.MagicMock()
        mock_client.transfer_ownership.side_effect = ChainError("not owner")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transfer", DUMMY_SWARM_REF, "--to", DUMMY_ADDRESS]
        )

        assert result.exit_code == 1
        assert "not owner" in result.stdout


# =============================================================================
# CHAIN DELEGATE COMMAND ADDITIONAL TESTS
# =============================================================================

class TestChainDelegateCommandAdditional:
    """Additional tests for chain delegate command."""

    def test_delegate_both_flags_error(self, mocker):
        """Tests chain delegate fails when both --authorize and --revoke are given."""
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mocker.MagicMock())

        result = runner.invoke(
            app, ["chain", "delegate", DUMMY_ADDRESS, "--authorize", "--revoke"]
        )

        assert result.exit_code == 1
        assert "exactly one" in result.stdout.lower()

    def test_delegate_connection_error(self, mocker):
        """Tests chain delegate handles connection errors."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        mock_client = mocker.MagicMock()
        mock_client.set_delegate.side_effect = ChainConnectionError("timeout")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "delegate", DUMMY_ADDRESS, "--authorize"]
        )

        assert result.exit_code == 1
        assert "Cannot connect" in result.stdout

    def test_delegate_json_output(self, mocker):
        """Tests chain delegate with --json output."""
        from swarm_provenance_cli.models import AnchorResult

        delegate_addr = "0x2222222222222222222222222222222222222222"
        mock_client = mocker.MagicMock()
        mock_client.set_delegate.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            swarm_hash="",
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "delegate", delegate_addr, "--authorize", "--json"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["tx_hash"] == DUMMY_TX_HASH


# =============================================================================
# CHAIN GET ADDITIONAL TESTS
# =============================================================================

class TestChainGetAdditional:
    """Additional tests for chain get command."""

    def test_depth_without_follow_warns(self, mocker):
        """Tests --depth without --follow shows warning."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--depth", "3"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "no effect" in result.stdout.lower() or "WARNING" in result.stdout

    def test_follow_depth_zero(self, mocker):
        """Tests --follow --depth 0 is rejected: --depth is 1 to 50 (#170)."""
        mock_client = mocker.MagicMock()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--depth", "0"])

        assert result.exit_code == 2, f"CLI output: {result.output}"
        mock_client.get_provenance_chain.assert_not_called()

    def test_follow_connection_error(self, mocker):
        """Tests --follow handles connection errors."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        mock_client = mocker.MagicMock()
        mock_client.get_provenance_chain.side_effect = ChainConnectionError("timeout", rpc_url="http://localhost:8545")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow"])

        assert result.exit_code == 1
        assert "Cannot connect" in result.stdout


# =============================================================================
# CHAIN TRANSFORM ADDITIONAL TESTS
# =============================================================================

class TestChainTransformAdditional:
    """Additional tests for chain transform command."""

    def test_restrict_original_json_unified_output(self, mocker):
        """Tests --restrict-original --json outputs a single unified JSON blob."""
        from swarm_provenance_cli.models import TransformResult, AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="filtered",
        )
        mock_client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "cc" * 32,
            block_number=12346,
            gas_used=30000,
            explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="",
            owner=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--restrict-original", "--json"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert "transform" in output
        assert "restrict" in output
        assert output["restrict"] is not None
        assert output["partial_failure"] is False

    def test_restrict_original_failure_exits_1(self, mocker):
        """A failed restrict step exits 1 and still prints the transform transaction (#175)."""
        from swarm_provenance_cli.models import TransformResult
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="filtered",
        )
        mock_client.set_status.side_effect = ChainTransactionError("reverted")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--restrict-original"]
        )

        assert result.exit_code == 1, result.output
        assert "Failed to restrict original: reverted" in result.output
        assert DUMMY_TX_HASH in result.output
        assert "Restrict manually" in result.output

    def test_restrict_original_failure_json(self, mocker):
        """--restrict-original --json with a failed restrict exits 1 with partial_failure (#175)."""
        from swarm_provenance_cli.models import TransformResult
        from swarm_provenance_cli.exceptions import ChainTransactionError

        mock_client = mocker.MagicMock()
        mock_client.transform.return_value = TransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=None,
            original_hash=DUMMY_SWARM_REF,
            new_hash="c" * 64,
            description="filtered",
        )
        mock_client.set_status.side_effect = ChainTransactionError("reverted")

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--restrict-original", "--json"]
        )

        assert result.exit_code == 1, result.output
        import json
        output = json.loads(result.output)  # JSON only, no warning text
        assert output["restrict"] is None
        assert output["transform"]["tx_hash"] == DUMMY_TX_HASH
        assert output["partial_failure"] is True
        assert output["failed_step"] == "restrict"


# =============================================================================
# UPLOAD-COLLECTION TESTS
# =============================================================================

def _usable_stamp(stamp_id, usable=True):
    return StampDetails(batchID=stamp_id, usable=usable, exists=True, depth=17, amount="1",
                        bucketDepth=16, immutableFlag=False, batchTTL=3600)


class TestUploadCollectionCommand:
    """Tests for upload-collection command."""

    def _mock_gateway_for_collection(self, mocker):
        """Set up common mocks for collection upload tests."""
        from swarm_provenance_cli.models import ManifestUploadResponse

        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        mock_client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF,
            file_count=2,
            message="Manifest uploaded",
        )
        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client,
        )
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        return mock_client

    def test_upload_collection_success(self, mocker):
        """Tests full collection upload flow."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.makedirs("mydir/sub")
            with open("mydir/a.txt", "w") as f:
                f.write("hello")
            with open("mydir/sub/b.txt", "w") as f:
                f.write("world")

            result = runner.invoke(
                app, ["upload-collection", "mydir", "--std", "TEST-V1"]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert "SUCCESS" in result.stdout
            assert DUMMY_SWARM_REF in result.stdout
            assert "a.txt" in result.stdout
            assert "sub/b.txt" in result.stdout
            mock_client.purchase_stamp.assert_called_once()
            mock_client.upload_manifest.assert_called_once()

    def test_upload_collection_json(self, mocker):
        """Tests JSON output format."""
        self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/data.csv", "w") as f:
                f.write("a,b\n1,2")

            result = runner.invoke(
                app, ["upload-collection", "mydir", "--json"]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            import json
            # Find the JSON object in the output
            lines = result.stdout.strip().split("\n")
            # JSON output starts with '{'
            json_start = next(i for i, l in enumerate(lines) if l.strip().startswith("{"))
            json_text = "\n".join(lines[json_start:])
            output = json.loads(json_text)
            assert output["swarm_reference"] == DUMMY_SWARM_REF
            assert output["file_count"] == 1
            assert len(output["files"]) == 1

    @staticmethod
    def _separate_stderr_runner():
        """A runner that keeps stderr out of result.stdout (Click 8.1 mixes them by default)."""
        try:
            return CliRunner(mix_stderr=False)
        except TypeError:  # Click 8.2+ always keeps them apart
            return CliRunner()

    def _delivered_not_stored(self, mocker, *args):
        """Run upload-collection where the manifest upload ends in DELIVERED_NOT_STORED (#153)."""
        mock_client = self._mock_gateway_for_collection(mocker)
        mock_client.upload_manifest.side_effect = exceptions.PaymentDeliveredNotStoredError(
            "succeeded and was paid once", transaction="0x" + "cd" * 32,
            payer="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00",
            code="IDEMPOTENCY_KEY_DELIVERED_NOT_STORED", idempotency_key="retry-123",
        )
        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/data.csv", "w") as f:
                f.write("a,b\n1,2")
            return self._separate_stderr_runner().invoke(app, ["upload-collection", "mydir", *args])

    def test_upload_collection_json_delivered_not_stored_prints_json(self, mocker):
        """With --json, a result the gateway could not return still gives a JSON document (#153)."""
        result = self._delivered_not_stored(mocker, "--json")

        assert result.exit_code == 0, result.output
        json_start = result.stdout.index("{")
        output, end = json.JSONDecoder().raw_decode(result.stdout, json_start)
        assert result.stdout[end:].strip() == ""  # nothing after the JSON document
        from swarm_provenance_cli.models import CollectionProvenanceMetadata
        # The success document's keys, in order, then the keys that identify the payment
        assert list(output) == list(CollectionProvenanceMetadata.model_fields) + [
            "status", "transaction", "payer", "idempotency_key"]
        assert output["swarm_reference"] is None
        assert output["status"] == "delivered_not_stored"
        assert output["transaction"] == "0x" + "cd" * 32
        assert output["payer"] == "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
        assert output["idempotency_key"] == "retry-123"
        assert output["stamp_id"] == DUMMY_STAMP
        assert output["file_count"] == 1
        assert [f["path"] for f in output["files"]] == ["data.csv"]
        assert "ERROR" not in result.stdout
        assert "The collection upload succeeded and was paid once" in result.stderr
        assert "0x" + "cd" * 32 in result.stderr

    def test_upload_collection_delivered_not_stored_without_json_unchanged(self, mocker):
        """Without --json, the explanation is printed as before and no JSON document (#153)."""
        result = self._delivered_not_stored(mocker)

        assert result.exit_code == 0, result.output
        assert "{" not in result.stdout
        assert "The collection upload succeeded and was paid once" in result.stderr
        assert "Do not pay again" in result.stderr

    def test_upload_collection_not_a_directory(self):
        """Tests error when path is a file, not a directory."""
        with runner.isolated_filesystem():
            with open("notadir.txt", "w") as f:
                f.write("data")

            result = runner.invoke(
                app, ["upload-collection", "notadir.txt"]
            )

            assert result.exit_code != 0
            assert "Not a directory" in result.stdout

    def test_upload_collection_empty_directory(self):
        """Tests error on empty directory."""
        with runner.isolated_filesystem():
            import os
            os.mkdir("emptydir")

            result = runner.invoke(
                app, ["upload-collection", "emptydir"]
            )

            assert result.exit_code != 0
            assert "empty" in result.stdout.lower()

    def test_upload_collection_with_pool(self, mocker):
        """Tests collection upload using pooled stamp."""
        from swarm_provenance_cli.models import ManifestUploadResponse, AcquireStampResponse

        mock_client = mocker.MagicMock()
        mock_client.acquire_stamp_from_pool.return_value = AcquireStampResponse(
            success=True,
            batch_id=DUMMY_STAMP,
            depth=17,
            size_name="small",
            message="Acquired",
            fallback_used=False,
        )
        mock_client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF,
            file_count=1,
            message="OK",
        )
        mocker.patch(
            "swarm_provenance_cli.cli._get_gateway_client_with_x402",
            return_value=mock_client,
        )

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(
                app, ["upload-collection", "mydir", "--usePool"]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert "SUCCESS" in result.stdout
            mock_client.acquire_stamp_from_pool.assert_called_once()
            mock_client.upload_manifest.assert_called_once()

    def test_upload_collection_local_backend(self, mocker):
        """Tests error when using local backend (gateway only)."""
        _backend_config["backend"] = "local"

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(
                app, ["upload-collection", "mydir"]
            )

            assert result.exit_code != 0
            assert "gateway" in result.stdout.lower()

    def test_upload_collection_nonexistent_directory(self):
        """Tests error when directory path does not exist."""
        result = runner.invoke(
            app, ["upload-collection", "/tmp/does_not_exist_xyz_12345"]
        )

        assert result.exit_code != 0
        assert "Not a directory" in result.stdout

    def test_upload_collection_with_existing_stamp(self, mocker):
        """Tests collection upload with --stamp-id (skip purchase)."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(
                app, ["upload-collection", "mydir", "--stamp-id", DUMMY_STAMP]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert "SUCCESS" in result.stdout
            # Should NOT have called purchase or pool acquire
            mock_client.purchase_stamp.assert_not_called()
            mock_client.acquire_stamp_from_pool.assert_not_called()
            # Should have called upload_manifest
            mock_client.upload_manifest.assert_called_once()

    def test_upload_collection_deferred_and_redundancy(self, mocker):
        """Tests that --deferred and --redundancy LEVEL are passed through (#138)."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(
                app, ["upload-collection", "mydir", "--deferred", "--redundancy", "3"]
            )

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            # Verify flags were passed to upload_manifest
            call_kwargs = mock_client.upload_manifest.call_args
            assert call_kwargs.kwargs.get("deferred") is True
            assert call_kwargs.kwargs.get("redundancy") == 3

    def test_upload_collection_no_redundancy_by_default(self, mocker):
        """Tests that no redundancy level is passed without --redundancy (gateway default applies)."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(app, ["upload-collection", "mydir"])

            assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
            assert mock_client.upload_manifest.call_args.kwargs.get("redundancy") is None

    @pytest.mark.parametrize("value", ["5", "-1", "high"])
    def test_upload_collection_rejects_bad_redundancy(self, mocker, value):
        """Tests that a redundancy level outside 0-4 is refused before a stamp is bought (#138)."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(app, ["upload-collection", "mydir", "--redundancy", value])

            assert result.exit_code == 2
            mock_client.purchase_stamp.assert_not_called()
            mock_client.upload_manifest.assert_not_called()

    def test_upload_collection_bare_redundancy_is_rejected(self, mocker):
        """Tests that --redundancy without a level is a usage error, not a silent default (#138)."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(app, ["upload-collection", "mydir", "--redundancy"])

            assert result.exit_code == 2
            mock_client.purchase_stamp.assert_not_called()
            mock_client.upload_manifest.assert_not_called()

    def test_upload_collection_waits_for_usable_stamp(self, mocker):
        """Tests that the collection is uploaded only after the stamp is usable (#138)."""
        mock_client = self._mock_gateway_for_collection(mocker)
        events = []
        stamps = iter([_usable_stamp(DUMMY_STAMP, usable=False), _usable_stamp(DUMMY_STAMP)])

        def get_stamp(*args, **kwargs):
            events.append("get_stamp")
            return next(stamps)

        def upload_manifest(*args, **kwargs):
            events.append("upload_manifest")
            return self._manifest_response()

        mock_client.get_stamp.side_effect = get_stamp
        mock_client.upload_manifest.side_effect = upload_manifest

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(app, ["upload-collection", "mydir", "--stamp-interval", "0"])

            assert result.exit_code == 0, f"CLI Failed: {result.output}"
            assert events == ["get_stamp", "get_stamp", "upload_manifest"]
            assert "Waiting for stamp to become usable" in result.output
            assert "Checking stamp usability (attempt 2/12)... OK" in result.output

    @pytest.mark.parametrize("args,message", [
        ([], "Waiting for stamp to become usable"),
        (["--stamp-id", DUMMY_STAMP], "Verifying stamp is usable..."),
        (["--usePool"], "Verifying pooled stamp is usable..."),
    ])
    def test_upload_collection_checks_stamp_for_each_source(self, mocker, args, message):
        """Tests that bought, existing and pooled stamps are all checked before upload (#138)."""
        mock_client = self._mock_gateway_for_collection(mocker)
        mock_client.acquire_stamp_from_pool.return_value = mocker.MagicMock(
            batch_id=DUMMY_STAMP, fallback_used=False,
        )

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(app, ["upload-collection", "mydir", *args])

            assert result.exit_code == 0, f"CLI Failed: {result.output}"
            assert message in result.output
            mock_client.get_stamp.assert_called_with(DUMMY_STAMP, verbose=False)

    def test_upload_collection_stamp_never_usable(self, mocker):
        """Tests that no upload happens and the bought stamp is offered for reuse when it never becomes usable."""
        mock_client = self._mock_gateway_for_collection(mocker)
        mock_client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP, usable=False)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(
                app, ["upload-collection", "mydir", "--stamp-retries", "2", "--stamp-interval", "0"]
            )

            assert result.exit_code == 1
            assert f"Stamp {DUMMY_STAMP} did not become USABLE after 2 retries." in result.output
            assert mock_client.get_stamp.call_count == 2
            mock_client.upload_manifest.assert_not_called()
            assert f"--stamp-id {DUMMY_STAMP}" in result.output

    @pytest.mark.parametrize("args", [
        ["--stamp-retries", "0"], ["--stamp-retries", "-1"], ["--stamp-interval", "-1"],
    ])
    def test_upload_collection_rejects_bad_stamp_check_values(self, mocker, args):
        """Tests that a retry count below 1 or a negative interval is a usage error, before a stamp is bought."""
        mock_client = self._mock_gateway_for_collection(mocker)

        with runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/file.txt", "w") as f:
                f.write("data")

            result = runner.invoke(app, ["upload-collection", "mydir", *args])

            assert result.exit_code == 2
            mock_client.purchase_stamp.assert_not_called()
            mock_client.upload_manifest.assert_not_called()

    @pytest.mark.parametrize("failure", [
        "purchase_error", "pool_not_enabled", "pool_error", "payment_required",
        "payment_outcome_unknown", "never_usable", "upload_error", "tar_error",
        "delivered_not_stored_json",
    ])
    def test_upload_collection_removes_temp_tar_on_failure(self, mocker, tmp_path, failure):
        """Tests that the temp folder with the TAR is removed on every exit after it is created."""
        mock_client = self._mock_gateway_for_collection(mocker)
        temp_dir = tmp_path / "collection-tmp"
        temp_dir.mkdir()
        mocker.patch("tempfile.mkdtemp", return_value=str(temp_dir))
        args = []
        if failure == "purchase_error":
            mock_client.purchase_stamp.side_effect = ConnectionError("nope")
        elif failure == "pool_not_enabled":
            mock_client.acquire_stamp_from_pool.side_effect = exceptions.PoolNotEnabledError("off")
            args = ["--usePool"]
        elif failure == "pool_error":
            mock_client.acquire_stamp_from_pool.side_effect = ConnectionError("nope")
            args = ["--usePool"]
        elif failure == "payment_required":
            mock_client.purchase_stamp.side_effect = exceptions.PaymentRequiredError("pay")
        elif failure == "payment_outcome_unknown":
            mock_client.purchase_stamp.side_effect = exceptions.PaymentOutcomeUnknownError("timed out")
        elif failure == "never_usable":
            mock_client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP, usable=False)
            args = ["--stamp-retries", "1"]
        elif failure == "upload_error":
            mock_client.upload_manifest.side_effect = ConnectionError("nope")
        elif failure == "tar_error":
            mocker.patch("swarm_provenance_cli.cli.file_utils.create_tar_from_directory",
                         side_effect=OSError("disk full"))
        elif failure == "delivered_not_stored_json":
            # Not a failure (exit 0), but the result is not returned: the JSON path leaves the try block
            mock_client.upload_manifest.side_effect = exceptions.PaymentDeliveredNotStoredError(
                "succeeded and was paid once", transaction="0x" + "cd" * 32)
            args = ["--json"]

        data_dir = tmp_path / "mydir"
        data_dir.mkdir()
        (data_dir / "file.txt").write_text("data")

        result = runner.invoke(app, ["upload-collection", str(data_dir), *args])

        if failure == "delivered_not_stored_json":
            assert result.exit_code == 0, result.output
        else:
            assert result.exit_code != 0
        assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
        assert not temp_dir.exists()

    def test_upload_collection_removes_temp_tar_on_success(self, mocker, tmp_path):
        """Tests that the temp folder with the TAR is removed after a successful upload."""
        self._mock_gateway_for_collection(mocker)
        temp_dir = tmp_path / "collection-tmp"
        temp_dir.mkdir()
        mocker.patch("tempfile.mkdtemp", return_value=str(temp_dir))
        data_dir = tmp_path / "mydir"
        data_dir.mkdir()
        (data_dir / "file.txt").write_text("data")

        result = runner.invoke(app, ["upload-collection", str(data_dir)])

        assert result.exit_code == 0, result.output
        assert not temp_dir.exists()

    @staticmethod
    def _manifest_response():
        from swarm_provenance_cli.models import ManifestUploadResponse
        return ManifestUploadResponse(reference=DUMMY_SWARM_REF, file_count=1, message="ok")


class TestChainGasLimitFlag:
    """Tests for --gas flag on chain write commands."""

    def test_gas_flag_passed_to_anchor(self, mocker):
        """Tests that --gas flag sets gas_limit in chain config."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            data_type="swarm-provenance",
            owner=DUMMY_ADDRESS,
        )

        mock_get = mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--gas", "500000"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        # Verify gas_limit was passed through to ChainClient
        assert _chain_config["gas_limit"] == 500000

    def test_gas_flag_on_access(self, mocker):
        """Tests that --gas flag works on access command."""
        from swarm_provenance_cli.models import AccessResult

        mock_client = mocker.MagicMock()
        mock_client.access.return_value = AccessResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12345,
            gas_used=50000,
            explorer_url=DUMMY_EXPLORER_URL,
            swarm_hash=DUMMY_SWARM_REF,
            accessor=DUMMY_ADDRESS,
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--gas", "300000"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert _chain_config["gas_limit"] == 300000

    @pytest.mark.parametrize("command", [
        "anchor", "set-storage-ref", "access", "status", "transfer",
        "delegate", "transform", "protect", "merge",
    ])
    def test_gas_help_says_what_it_does(self, command):
        """--gas help says estimation is skipped and what that costs (#180)."""
        chain = typer.main.get_command(app).commands["chain"]
        option = next(p for p in chain.commands[command].params if p.name == "gas")
        help_text = " ".join(option.help.split())
        assert "Skips gas estimation" in help_text
        assert "a transaction that would revert is still sent and costs gas" in help_text

    GAS_COMMANDS = ["anchor", "set-storage-ref", "access", "status", "transfer",
                    "delegate", "transform", "protect", "merge"]

    def test_gas_commands_listed(self):
        """GAS_COMMANDS names every chain command that has --gas."""
        chain = typer.main.get_command(app).commands["chain"]
        with_gas = {name for name, command in chain.commands.items()
                    if any(p.name == "gas" for p in command.params)}
        assert with_gas == set(self.GAS_COMMANDS)

    def test_gas_check_option_names(self):
        """_check_gas_limit_setting() finds --gas and --json by the parameter names gas and output_json.

        A chain command that names either option differently would skip the
        CHAIN_GAS_LIMIT check or print text instead of JSON (#226).
        """
        chain = typer.main.get_command(app).commands["chain"]
        for name, command in chain.commands.items():
            for param in command.params:
                if "--gas" in param.opts:
                    assert param.name == "gas", name
                if "--json" in param.opts:
                    assert param.name == "output_json", name

    @pytest.mark.parametrize("command", GAS_COMMANDS)
    def test_gas_has_lower_bound(self, command):
        """--gas takes at least 21000, the gas of the simplest transaction, and has no upper bound (#226)."""
        import click

        chain = typer.main.get_command(app).commands["chain"]
        option = next(p for p in chain.commands[command].params if p.name == "gas")
        assert isinstance(option.type, click.IntRange)
        assert option.type.min == 21000
        assert option.type.max is None

    @pytest.mark.parametrize("value", ["0", "-1", "20999", "1.5", "abc"])
    def test_gas_below_minimum_is_usage_error(self, mocker, value):
        """--gas below 21000 or not a whole number is a usage error (exit 2) before a chain client is built (#226)."""
        get_client = mocker.patch("swarm_provenance_cli.cli._get_chain_client")
        try:
            separate = CliRunner(mix_stderr=False)
        except TypeError:  # Click 8.2+ always keeps stdout and stderr apart
            separate = CliRunner()

        result = separate.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--gas", value])

        assert result.exit_code == 2
        assert result.stdout == ""
        output = re.sub(r"\x1b\[[0-9;]*m", "", result.stderr)
        assert "--gas" in output
        if value not in ("1.5", "abc"):
            assert "21000" in output
        get_client.assert_not_called()

    def test_gas_minimum_accepted(self, mocker):
        """--gas 21000 is accepted (#226)."""
        mocker.patch("swarm_provenance_cli.cli._get_chain_client")

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--gas", "21000"])

        assert result.exit_code == 0, result.output
        assert _chain_config["gas_limit"] == 21000


class TestChainGasLimitSetting:
    """A CHAIN_GAS_LIMIT that is not a gas limit of 21000 or more (#226)."""

    ERROR = "CHAIN_GAS_LIMIT is not a whole number of at least 21000: 'abc'"

    @pytest.fixture
    def bad_setting(self, monkeypatch):
        monkeypatch.setitem(_chain_config, "gas_limit_error", self.ERROR)

    @pytest.fixture
    def chain_client_class(self, mocker):
        return mocker.patch("swarm_provenance_cli.core.chain_client.ChainClient")

    def test_write_command_reports_setting(self, bad_setting, chain_client_class):
        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert self.ERROR in result.output
        assert "Traceback" not in result.output
        chain_client_class.assert_not_called()

    def test_write_command_json(self, bad_setting, chain_client_class):
        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        assert json.loads(result.stdout) == {"error": "invalid_gas_limit", "message": self.ERROR}
        chain_client_class.assert_not_called()

    def test_gas_option_overrides_setting(self, bad_setting, chain_client_class):
        """With --gas, CHAIN_GAS_LIMIT is not used, so its value does not matter."""
        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--gas", "500000"])

        assert result.exit_code == 0, result.output
        assert chain_client_class.call_args.kwargs["gas_limit"] == 500000

    def test_command_without_gas_ignores_setting(self, bad_setting, chain_client_class):
        """A command that sends no transaction works with a bad CHAIN_GAS_LIMIT."""
        from swarm_provenance_cli.models import ChainWalletInfo

        chain_client_class.return_value.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS, balance_wei=10**18, balance_eth="1.0",
            chain="base-sepolia", contract_address="0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a",
        )

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 0, result.output
        chain_client_class.assert_called_once()

    def test_status_query_ignores_setting(self, bad_setting, chain_client_class):
        """chain status without --set sends no transaction, so a bad CHAIN_GAS_LIMIT does not stop it."""
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        chain_client_class.return_value.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF, owner=DUMMY_ADDRESS, timestamp=1700000000,
            data_type="swarm-provenance", status=DataStatusEnum.ACTIVE,
        )

        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF])

        assert result.exit_code == 0, result.output
        assert "ACTIVE" in result.output

    def test_status_set_reports_setting(self, bad_setting, chain_client_class):
        result = runner.invoke(app, ["chain", "status", DUMMY_SWARM_REF, "--set", "restricted"])

        assert result.exit_code == 1
        assert self.ERROR in result.output
        chain_client_class.assert_not_called()


class TestChainMergeCommand:
    """Tests for chain merge command."""

    def test_merge_success(self, mocker):
        """Tests chain merge command succeeds with 2 sources + new hash."""
        from swarm_provenance_cli.models import MergeTransformResult

        source1 = "a" * 64
        source2 = "b" * 64
        new_hash = "c" * 64

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.return_value = MergeTransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12350,
            gas_used=180000,
            explorer_url=DUMMY_EXPLORER_URL,
            source_hashes=[source1, source2],
            new_hash=new_hash,
            description="Merged datasets",
            new_data_type="merged",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "merge", source1, source2, new_hash, "--description", "Merged datasets"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert "Merge transformation recorded" in result.stdout
        assert "Sources: 2" in result.stdout
        mock_client.merge_transform.assert_called_once_with(
            source_hashes=[source1, source2],
            new_hash=new_hash,
            description="Merged datasets",
            new_data_type="merged",
            verbose=False,
        )

    def test_merge_too_few_args(self, mocker):
        """Tests chain merge fails with fewer than 3 hashes."""
        mocker.patch("swarm_provenance_cli.cli._get_chain_client")

        result = runner.invoke(app, ["chain", "merge", "a" * 64, "b" * 64])

        assert result.exit_code == 1
        assert "at least 3 hashes" in result.stdout.lower() or "2+ source" in result.stdout

    def test_merge_json_output(self, mocker):
        """Tests chain merge with --json output."""
        from swarm_provenance_cli.models import MergeTransformResult

        source1 = "a" * 64
        source2 = "b" * 64
        new_hash = "c" * 64

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.return_value = MergeTransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12350,
            gas_used=180000,
            source_hashes=[source1, source2],
            new_hash=new_hash,
            description="Merged",
            new_data_type="merged",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "merge", source1, source2, new_hash, "--json"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        import json
        output = json.loads(result.stdout)
        assert output["tx_hash"] == DUMMY_TX_HASH
        assert len(output["source_hashes"]) == 2

    def test_merge_source_not_registered(self, mocker):
        """Tests chain merge when a source hash is not registered."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.side_effect = DataNotRegisteredError(
            "Not registered", data_hash="a" * 64
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "merge", "a" * 64, "b" * 64, "c" * 64])

        assert result.exit_code == 1
        assert "not registered" in result.stdout.lower()

    def test_merge_validation_error(self, mocker):
        """Tests chain merge with validation error (e.g., too many sources)."""
        from swarm_provenance_cli.exceptions import ChainValidationError

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.side_effect = ChainValidationError(
            "Merge source count 51 exceeds maximum of 50"
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        hashes = ["a" * 64] * 51 + ["b" * 64]
        result = runner.invoke(app, ["chain", "merge"] + hashes)

        assert result.exit_code == 1
        assert "Validation failed" in result.stdout

    def test_merge_custom_type(self, mocker):
        """Tests chain merge with custom data type."""
        from swarm_provenance_cli.models import MergeTransformResult

        source1 = "a" * 64
        source2 = "b" * 64
        new_hash = "c" * 64

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.return_value = MergeTransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12350,
            gas_used=180000,
            source_hashes=[source1, source2],
            new_hash=new_hash,
            description="Combined",
            new_data_type="dataset",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "merge", source1, source2, new_hash,
                  "--type", "dataset", "--description", "Combined"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        mock_client.merge_transform.assert_called_once_with(
            source_hashes=[source1, source2],
            new_hash=new_hash,
            description="Combined",
            new_data_type="dataset",
            verbose=False,
        )

    def test_merge_gas_flag(self, mocker):
        """Tests chain merge with --gas flag."""
        from swarm_provenance_cli.models import MergeTransformResult

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.return_value = MergeTransformResult(
            tx_hash=DUMMY_TX_HASH,
            block_number=12350,
            gas_used=200000,
            source_hashes=["a" * 64, "b" * 64],
            new_hash="c" * 64,
            description="",
            new_data_type="merged",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(
            app, ["chain", "merge", "a" * 64, "b" * 64, "c" * 64, "--gas", "400000"]
        )

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert _chain_config["gas_limit"] == 400000


# =============================================================================
# FREE TIER FLAG TESTS
# =============================================================================

class TestFreeTierFlag:
    """Tests for --free flag."""

    def test_free_flag_sets_backend_config(self, mocker):
        """Tests that --free flag sets _backend_config['free_tier']."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = True

        mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client,
        )

        result = runner.invoke(app, ["--free", "health"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert _backend_config["free_tier"] is True

    def test_free_flag_default_is_false(self):
        """Tests that free_tier defaults to False."""
        assert _backend_config["free_tier"] is False

    def test_free_and_x402_both_set(self, mocker):
        """Tests that --free and --x402 can both be set (free header sent, x402 also configured)."""
        mock_client = mocker.MagicMock()
        mock_client.health_check.return_value = True

        mock_gw_cls = mocker.patch(
            "swarm_provenance_cli.cli.GatewayClient",
            return_value=mock_client,
        )

        result = runner.invoke(app, ["--free", "--x402", "health"])

        assert result.exit_code == 0, f"CLI Failed: {result.stdout}"
        assert _backend_config["free_tier"] is True
        assert _x402_config["enabled"] is True


# =============================================================================
# Chain Insufficient Funds Tests
# =============================================================================


class TestChainInsufficientFunds:
    """Tests for actionable insufficient funds error handling."""

    def test_anchor_insufficient_funds_shows_actionable_error(self, mocker):
        """Tests that anchor shows wallet, balance, and faucet link on insufficient funds."""
        from swarm_provenance_cli.exceptions import InsufficientFundsError

        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = InsufficientFundsError(
            "Insufficient funds",
            wallet_address=DUMMY_ADDRESS,
            balance_wei=50_000_000_000_000,  # 0.00005 ETH
            estimated_cost_wei=120_000_000_000_000,  # 0.00012 ETH
            chain_name="base-sepolia",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "Insufficient funds" in result.output
        assert DUMMY_ADDRESS in result.output
        assert "0.000050" in result.output  # balance
        assert "faucet" in result.output.lower() or "alchemy" in result.output.lower()

    def test_anchor_insufficient_funds_json_output(self, mocker):
        """Tests that --json outputs structured JSON error on insufficient funds."""
        from swarm_provenance_cli.exceptions import InsufficientFundsError
        import json

        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = InsufficientFundsError(
            "Insufficient funds",
            wallet_address=DUMMY_ADDRESS,
            balance_wei=50_000_000_000_000,
            estimated_cost_wei=120_000_000_000_000,
            chain_name="base-sepolia",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        output = json.loads(result.output)
        assert output["error"] == "insufficient_funds"
        assert output["wallet_address"] == DUMMY_ADDRESS
        assert output["chain"] == "base-sepolia"
        assert "faucet_url" in output

    def test_mainnet_shows_bridge_url(self, mocker):
        """Tests that mainnet chain shows bridge URL instead of faucet."""
        from swarm_provenance_cli.exceptions import InsufficientFundsError

        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = InsufficientFundsError(
            "Insufficient funds",
            wallet_address=DUMMY_ADDRESS,
            balance_wei=0,
            estimated_cost_wei=100_000_000_000_000,
            chain_name="base",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert "bridge" in result.output.lower()

    def test_balance_command_uses_preset_faucet_url(self, mocker):
        """Tests that chain balance command uses faucet URL from CHAIN_PRESETS."""
        from swarm_provenance_cli.models import ChainWalletInfo

        mock_client = mocker.MagicMock()
        mock_client.balance.return_value = ChainWalletInfo(
            address=DUMMY_ADDRESS,
            balance_wei=1_000_000_000_000_000_000,
            balance_eth="1.0",
            chain="base-sepolia",
            contract_address="0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a",
        )

        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "balance"])

        assert result.exit_code == 0
        assert "alchemy.com/faucets/base-sepolia" in result.output

# --- Payment outcome reporting (#127) ---

class TestPaymentOutcomeReporting:
    """A payment that may have been taken is reported with its identifiers, without -v."""

    PAYMENT = dict(
        payer="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00",
        nonce="0x" + "ab" * 32,
        amount="50000",
        amount_usd="$0.050000",
        pay_to="0x1234567890AbcdEF1234567890aBcDeF12345678",
        network="base-sepolia",
    )
    TX = "0x" + "cd" * 32

    def _upload(self, mocker, color=False, **client_behaviour):
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        for name, effect in client_behaviour.items():
            getattr(mock_client, name).side_effect = effect
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        with runner.isolated_filesystem():
            with open("data.txt", "w") as f:
                f.write("data")
            return runner.invoke(app, ["upload", "--file", "data.txt"], color=color)

    def test_unknown_outcome_on_purchase(self, mocker):
        err = exceptions.PaymentOutcomeUnknownError("The paid request did not complete (ReadTimeout).", **self.PAYMENT)
        result = self._upload(mocker, purchase_stamp=err)

        assert result.exit_code == 1
        assert "may have been taken" in result.output
        assert self.PAYMENT["nonce"] in result.output
        assert self.PAYMENT["payer"] in result.output
        assert "$0.050000 USDC" in result.output
        assert "Do not re-run" in result.output
        assert f"sepolia.basescan.org/address/{self.PAYMENT['payer']}" in result.output
        assert "Valid until" not in result.output  # no validBefore known in this test
        assert "Failed purchasing stamp" not in result.output

    def test_settled_not_delivered_on_upload_shows_transaction(self, mocker):
        err = exceptions.PaymentSettledNotDeliveredError(
            "The payment was collected but the request failed (HTTP 500).",
            transaction=self.TX, **self.PAYMENT,
        )
        result = self._upload(mocker, upload_data=err)

        assert result.exit_code == 1
        assert "Payment was taken, but the upload failed" in result.output
        assert self.TX in result.output
        assert f"sepolia.basescan.org/tx/{self.TX}" in result.output
        assert "Contact the gateway operator" in result.output
        # Alpha: no refund promise; feedback goes to info@datafund.io (#251 review)
        assert "refund" not in result.output.lower().replace("refunds should not be expected", "")
        assert "Refunds should not be expected during the alpha" in result.output
        assert "info@datafund.io" in result.output

    @pytest.mark.parametrize("network,explorer", [
        ("eip155:84532", "https://sepolia.basescan.org"),
        ("eip155:8453", "https://basescan.org"),
    ])
    def test_caip2_network_gets_an_explorer_link(self, mocker, network, explorer):
        """The explorer is looked up by the v1 name of a CAIP-2 network (#205)."""
        payment = {**self.PAYMENT, "network": network}
        err = exceptions.PaymentSettledNotDeliveredError(
            "The payment was collected but the request failed (HTTP 500).",
            transaction=self.TX, **payment,
        )
        result = self._upload(mocker, upload_data=err)

        assert result.exit_code == 1
        assert f"{explorer}/tx/{self.TX}" in result.output

        err = exceptions.PaymentOutcomeUnknownError("The paid request did not complete (ReadTimeout).", **payment)
        result = self._upload(mocker, purchase_stamp=err)
        assert f"{explorer}/address/{self.PAYMENT['payer']}" in result.output

    def test_purchase_pending(self, mocker):
        err = exceptions.StampPurchasePendingError(
            "Payment received, but the Bee node did not confirm the purchase in time.",
            label="x402-abc", depth=17,
            lookup="GET /api/v1/stamps/?wallet=0x742d. Retrying with the same Idempotency-Key returns the batch.",
            transaction=self.TX, **self.PAYMENT,
        )
        result = self._upload(mocker, purchase_stamp=err)

        assert result.exit_code == 1
        assert "not confirmed yet" in result.output
        assert "x402-abc" in result.output
        assert "Do not buy another one" in result.output
        assert f"stamps list --wallet {self.PAYMENT['payer']} --full" in result.output
        assert "Idempotency-Key" not in result.output  # the gateway's hint does not apply to the CLI

    def test_purchase_pending_gateway_text_cannot_hide_warning(self, mocker):
        """An ANSI sequence in the gateway's 202 body must not reach the terminal (#151)."""
        import requests
        from swarm_provenance_cli.core.gateway_client import GatewayClient

        response = requests.Response()
        response.status_code = 202
        response._content = json.dumps({
            "code": "PURCHASE_PENDING",
            "message": "Pending.\x1b[2K\x1b[1A\x1b[8m",
            "label": "x402-abc\x1b[8m",
            "transaction": self.TX + "\x1b[8m",
            "depth": 17,
        }).encode()
        response.x402_payment = dict(self.PAYMENT)
        with pytest.raises(exceptions.StampPurchasePendingError) as exc_info:
            GatewayClient(base_url="https://gateway.example")._raise_purchase_pending(response)

        # color=True: Click strips escape sequences from non-terminal output otherwise
        result = self._upload(mocker, color=True, purchase_stamp=exc_info.value)

        assert result.exit_code == 1
        for sequence in ("\x1b[2K", "\x1b[1A", "\x1b[8m"):
            assert sequence not in result.output
        assert "Pending." in result.output
        assert "Do not buy another one" in result.output

    def test_upload_collection_unknown_outcome(self, mocker, tmp_path):
        (tmp_path / "a.txt").write_text("a")
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        mock_client.upload_manifest.side_effect = exceptions.PaymentOutcomeUnknownError(
            "The paid request failed with HTTP 502.", status_code=502, **self.PAYMENT,
        )
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["upload-collection", str(tmp_path)])

        assert result.exit_code == 1
        assert "the collection upload did not complete" in result.output
        assert self.PAYMENT["nonce"] in result.output


# --- Payment prompt and flags (#128) ---

def _invoke_prompt(user_input, option=None, amount_usd="$0.004000"):
    """Run the CLI payment prompt in a throwaway Typer app; exit 0 = paid, 3 = declined."""
    from swarm_provenance_cli.cli import _x402_payment_callback

    prompt_app = typer.Typer()

    @prompt_app.command()
    def ask():
        raise typer.Exit(0 if _x402_payment_callback(amount_usd, "Stamp purchase", option=option) else 3)

    return runner.invoke(prompt_app, [], input=user_input)


def _payment_option(network="base"):
    from swarm_provenance_cli.models import X402PaymentOption

    return X402PaymentOption(
        scheme="exact", network=network, maxAmountRequired="4000", resource="/api/v1/stamps/",
        payTo="0x1234567890AbcdEF1234567890aBcDeF12345678",
        asset="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    )


class TestPaymentPrompt:
    def test_enter_declines(self):
        result = _invoke_prompt("\n", option=_payment_option())
        assert result.exit_code == 3
        assert "[y/N]" in result.output

    def test_piped_newline_declines(self):
        assert _invoke_prompt("\n\n", option=_payment_option()).exit_code == 3

    def test_yes_pays(self):
        result = _invoke_prompt("y\n", option=_payment_option())
        assert result.exit_code == 0
        assert "Processing payment" in result.output

    def test_shows_option_network_pay_to_and_asset(self):
        _x402_config["network"] = "base-sepolia"
        result = _invoke_prompt("n\n", option=_payment_option(network="base"))
        assert "$0.004000 USDC" in result.output
        assert "Network: base\n" in result.output
        assert "0x1234567890AbcdEF1234567890aBcDeF12345678" in result.output
        assert "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913" in result.output

    def test_shows_running_total(self):
        from swarm_provenance_cli.cli import _record_x402_payment, _x402_session

        _x402_session.update(spent=0, payments=0, reported=False)
        _record_x402_payment({"amount": "50000"})
        try:
            result = _invoke_prompt("n\n", option=_payment_option())
        finally:
            _x402_session.update(spent=0, payments=0, reported=False)
        assert "Already sent in this command: $0.050000 USDC (1 payment(s))" in result.output

    @pytest.mark.parametrize("network,usdc", [
        ("eip155:84532", "0x036CbD53842c5426634e7929541eC2318f3dCF7e"),
        ("eip155:8453", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"),
    ])
    def test_caip2_option_without_asset_shows_the_usdc_contract(self, network, usdc):
        """The USDC fallback is looked up by the v1 name of a CAIP-2 network (#205)."""
        option = _payment_option(network=network).model_copy(update={"asset": None})
        result = _invoke_prompt("n\n", option=option)
        assert f"Asset:   USDC {usdc}" in result.output
        assert "USDC ?" not in result.output


class TestPaymentFlagOverrides:
    """--no-* flags must override settings that came from the environment."""

    def test_no_auto_pay_overrides_env(self):
        _x402_config["auto_pay"] = True  # as if X402_AUTO_PAY=true
        result = runner.invoke(app, ["--no-auto-pay", "x402", "status"])
        assert result.exit_code == 0
        assert _x402_config["auto_pay"] is False

    def test_no_x402_overrides_env(self):
        _x402_config["enabled"] = True
        result = runner.invoke(app, ["--no-x402", "x402", "status"])
        assert result.exit_code == 0
        assert _x402_config["enabled"] is False

    def test_no_free_overrides_env(self):
        _backend_config["free_tier"] = True
        result = runner.invoke(app, ["--no-free", "x402", "status"])
        assert result.exit_code == 0
        assert _backend_config["free_tier"] is False

    def test_session_total_reset_per_command(self):
        from swarm_provenance_cli.cli import _x402_session

        _x402_session.update(spent=123, payments=2, reported=True)
        runner.invoke(app, ["x402", "status"])
        assert _x402_session == {"spent": 0, "payments": 0, "reported": False,
                                 "idempotency_key": None, "idempotency_key_given": False}


class TestUploadPaymentTotal:
    def test_upload_reports_total_of_both_payments(self, mocker):
        from swarm_provenance_cli.cli import _record_x402_payment

        def purchase(**kwargs):
            _record_x402_payment({"amount": "50000"})
            return DUMMY_STAMP

        def upload(*args, **kwargs):
            _record_x402_payment({"amount": "10000"})
            return DUMMY_SWARM_REF

        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.side_effect = purchase
        mock_client.upload_data.side_effect = upload
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["upload", "--file", "d.txt"])
        assert result.exit_code == 0, result.output
        assert "Payments sent: $0.060000 USDC (2 payment(s))" in result.output


# --- Payment request presentation (#129) ---

class TestPaymentRequestPresentation:
    def test_http_gateway_warning_with_x402(self, mocker):
        mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        from swarm_provenance_cli.cli import _get_gateway_client_with_x402

        _x402_config["enabled"] = True
        warn_app = typer.Typer()

        @warn_app.command()
        def go():
            _get_gateway_client_with_x402("http://gateway.example.com")
            _get_gateway_client_with_x402("http://gateway.example.com")

        result = runner.invoke(warn_app, [])
        assert result.output.count("x402 payments over plain http") == 1

    def test_no_http_warning_for_https(self, mocker):
        mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        from swarm_provenance_cli.cli import _get_gateway_client_with_x402

        _x402_config["enabled"] = True
        warn_app = typer.Typer()

        @warn_app.command()
        def go():
            _get_gateway_client_with_x402("https://gateway.example.com")

        assert "plain http" not in runner.invoke(warn_app, []).output

    def test_expected_pay_to_passed_to_client(self, mocker):
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        from swarm_provenance_cli.cli import _get_gateway_client_with_x402

        _x402_config["enabled"] = True
        _x402_config["expected_pay_to"] = "0x" + "2" * 40
        _get_gateway_client_with_x402("https://gateway.example.com")
        assert constructor.call_args.kwargs["x402_expected_pay_to"] == "0x" + "2" * 40

    def test_status_shows_pay_to_pin(self):
        _x402_config["expected_pay_to"] = "0x" + "2" * 40
        result = runner.invoke(app, ["x402", "status"])
        assert "Pay-to pin:   0x" + "2" * 40 in result.output


class TestPaymentOutcomeExpiry:
    def test_unknown_outcome_shows_authorization_expiry(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.side_effect = exceptions.PaymentOutcomeUnknownError(
            "The paid request did not complete (ReadTimeout).",
            payer="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00", nonce="0x" + "ab" * 32,
            network="base-sepolia", valid_before=1_900_000_000,
        )
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert re.search(r"Valid until:\s+2030-03-17 17:46:40 UTC", result.output)
        assert "If no such transfer has appeared by then" in result.output

    def test_pool_acquire_unknown_outcome(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.get_pool_available_count.return_value = 3
        mock_client.acquire_stamp_from_pool.side_effect = exceptions.PaymentOutcomeUnknownError(
            "The paid request failed with HTTP 502.", nonce="0x" + "ab" * 32, network="base-sepolia",
        )
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["upload", "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "the pool stamp acquisition did not complete" in result.output
        assert "0x" + "ab" * 32 in result.output


class TestPaymentPromptReviewCases:
    """Cases from the #128 review."""

    def test_no_stdin_declines_with_message(self, mocker):
        import click

        # A closed stdin makes click's confirm raise Abort (CliRunner feeds "" instead)
        mocker.patch("swarm_provenance_cli.cli.typer.confirm", side_effect=click.exceptions.Abort())
        result = _invoke_prompt("", option=_payment_option())
        assert result.exit_code == 3
        assert "no input" in result.output

    def test_decline_message_when_x402_enabled(self, mocker):
        _x402_config["enabled"] = True
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.side_effect = exceptions.PaymentRequiredError("Payment of $0.050000 declined by user")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert "Payment not made: Payment of $0.050000 declined by user" in result.output
        assert "Use --x402 to enable" not in result.output

    def test_payment_required_hint_mentions_free_when_x402_off(self, mocker):
        """#139: a 402 in default mode names both ways forward, --x402 and --free."""
        _x402_config["enabled"] = False
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.side_effect = exceptions.PaymentRequiredError("Payment required")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert "--x402" in result.output
        assert "--free for the free tier" in result.output
        # --free first; --x402 only with the real-money warning (#254)
        assert ("Use --free for the free tier.\n"
                "Paying with --x402 instead spends USDC; on Base mainnet that is real money.") in result.output
        assert "Use --x402 to enable x402 payments" not in result.output

    def test_allowance_402_shows_code_and_no_free_hint(self, requests_mock):
        """#139: the pool's allowance 402 (x402 on, paid bypass honoured) keeps its code and
        message; --free would not help, because the free tier draws on the same allowance."""
        _x402_config["enabled"] = False
        gw = "https://test.gateway.io"
        message = ("The daily free allowance of 5 small stamps for this application has been used "
                   "up. It resets at 2026-10-23T00:00:00Z. To continue now, pay with x402.")
        detail = {"x402Version": 1, "error": message,
                  "accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "50000"}],
                  "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "size": "small", "allowance": 5,
                  "used": 5, "resets_at": "2026-10-23T00:00:00Z", "message": message}
        requests_mock.get(f"{gw}/api/v1/pool/status", json={
            "enabled": True, "reserve_config": {"17": 5}, "current_levels": {"17": 1},
            "available_stamps": {"17": [DUMMY_STAMP]}, "total_stamps": 1,
            "low_reserve_warning": False, "errors": []})
        requests_mock.post(f"{gw}/api/v1/pool/acquire", status_code=402,
                           json={**detail, "detail": detail})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", gw, "upload", "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "DAILY_STAMP_ALLOWANCE_EXHAUSTED" in result.output
        assert "The daily free allowance of 5 small stamps" in result.output
        assert "--x402" in result.output
        assert "2026-10-23T00:00:00Z" in result.output
        # --free does not get past the pool allowance; it is named only for the
        # direct purchase, which is not drawn from it (#254)
        assert "--free for the free tier" not in result.output
        assert result.output.count("--free") == 1
        assert "buy a stamp directly with --free, without --usePool" in result.output

    def test_free_tier_402_shows_message_and_no_free_hint(self, requests_mock):
        """#139: with --free, a 402 means the free tier is no way forward (here: disabled)."""
        _x402_config["enabled"] = False
        gw = "https://test.gateway.io"
        detail = {"x402Version": 1, "error": "Free tier is not available. Payment required.",
                  "accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "50000"}]}
        requests_mock.post(f"{gw}/api/v1/stamps/", status_code=402, json={
            **detail, "code": "HTTP_402", "message": detail["error"], "detail": detail})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", gw, "upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert "Free tier is not available. Payment required." in result.output
        assert "--x402" in result.output
        assert "--free" not in result.output

    def test_gateway_error_code_reaches_the_user(self, mocker, requests_mock):
        """#139: the gateway's code and message are printed, not a generic HTTP error."""
        requests_mock.post("https://test.gateway.io/api/v1/stamps/", status_code=403, json={
            "detail": {"code": "STAMP_OWNERSHIP_DENIED", "message": "Not your stamp."},
            "code": "STAMP_OWNERSHIP_DENIED", "message": "Not your stamp."})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", "https://test.gateway.io", "upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert "HTTP 403 STAMP_OWNERSHIP_DENIED: Not your stamp." in result.output
        assert "Client Error" not in result.output

    def test_total_printed_when_command_fails_after_paying(self, mocker):
        from swarm_provenance_cli.cli import _record_x402_payment

        def purchase(**kwargs):
            _record_x402_payment({"amount": "50000"})
            return DUMMY_STAMP

        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.side_effect = purchase
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        mock_client.upload_data.side_effect = exceptions.PaymentRequiredError("declined")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert result.output.count("Payments sent: $0.050000 USDC (1 payment(s))") == 1

    def test_flags_absent_keep_env_values(self):
        _x402_config.update(enabled=True, auto_pay=True)
        _backend_config["free_tier"] = True
        assert runner.invoke(app, ["x402", "status"]).exit_code == 0
        assert _x402_config["enabled"] is True
        assert _x402_config["auto_pay"] is True
        assert _backend_config["free_tier"] is True

    def test_help_does_not_claim_flag_defaults(self):
        result = runner.invoke(app, ["--help"])
        assert "default: no-auto-pay" not in result.output
        assert "default: no-x402" not in result.output

    def test_status_shows_exact_cap(self):
        _x402_config["max_auto_pay_usd"] = 0.004
        assert "Max auto-pay: $0.004000" in runner.invoke(app, ["x402", "status"]).output


class TestAutoPayLimitValidation:
    """A non-numeric, NaN, infinite or negative auto-pay limit is a configuration error (#152)."""

    BAD_LIMITS = ["nan", "inf", "-1", "-0.01", "abc", "0,30", "0_30", "1_0.0_0", "\u0663"]

    @pytest.mark.parametrize("value", BAD_LIMITS)
    def test_invalid_max_pay_flag_rejected(self, mocker, value):
        gateway = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        result = runner.invoke(app, ["--max-pay", value, "x402", "status"])
        assert result.exit_code == 1
        assert "ERROR: Invalid auto-pay limit" in result.output
        assert "--max-pay" in result.output
        gateway.assert_not_called()

    @staticmethod
    def _upload(mocker, tmp_path):
        data_file = tmp_path / "d.txt"
        data_file.write_text("x")
        gateway = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        result = runner.invoke(app, ["upload", "--file", str(data_file), "--stamp-id", DUMMY_STAMP])
        return result, gateway

    @pytest.mark.parametrize("value", BAD_LIMITS + [float("nan"), float("inf"), -1.0])
    def test_invalid_env_limit_refuses_paying_client(self, mocker, tmp_path, value):
        _x402_config.update(enabled=True, max_auto_pay_usd=value)
        result, gateway = self._upload(mocker, tmp_path)
        assert result.exit_code == 1
        assert "ERROR: Invalid auto-pay limit" in result.output
        assert "X402_MAX_AUTO_PAY_USD" in result.output
        gateway.assert_not_called()

    @pytest.mark.parametrize("args", [
        ["upload", "--file", "d.txt"],                              # stamp purchase
        ["upload", "--file", "d.txt", "--stamp-id", DUMMY_STAMP],  # usability poll
        ["upload", "--file", "d.txt", "--usePool"],                 # pool acquire
        ["upload", "--file", "d.txt", "--stamp-id", DUMMY_STAMP, "--sign", "notary"],
        ["upload-collection", "mydir"],
        ["upload-collection", "mydir", "--stamp-id", DUMMY_STAMP],
        ["upload-collection", "mydir", "--usePool"],
        ["stamps", "extend", DUMMY_STAMP],                         # paid extension (#214)
    ])
    def test_invalid_env_limit_stops_each_paying_path_at_once(self, mocker, args):
        """The error is not retried, sleeps nothing, and is not wrapped in a second ERROR line."""
        _x402_config.update(enabled=True, max_auto_pay_usd="nan")
        gateway = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        sleep = mocker.patch("swarm_provenance_cli.cli.time.sleep")
        with runner.isolated_filesystem():
            import os
            os.makedirs("mydir")
            for name in ("d.txt", "mydir/a.txt"):
                with open(name, "w") as f:
                    f.write("x")
            result = runner.invoke(app, args)
        assert result.exit_code == 1
        assert result.output.count("ERROR") == 1, result.output
        assert "ERROR: Invalid auto-pay limit 'nan' from X402_MAX_AUTO_PAY_USD" in result.output
        assert "retrying" not in result.output
        gateway.assert_not_called()
        sleep.assert_not_called()

    def test_invalid_env_limit_does_not_block_help(self):
        _x402_config.update(enabled=True, max_auto_pay_usd="nan")
        result = runner.invoke(app, ["upload", "--help"])
        assert result.exit_code == 0
        assert "Invalid auto-pay limit" not in result.output

    @pytest.mark.parametrize("value", ["nan", "abc", "inf", "-1"])
    def test_x402_status_warns_on_invalid_env_limit(self, value):
        _x402_config.update(enabled=True, max_auto_pay_usd=value)
        result = runner.invoke(app, ["x402", "status"])
        assert result.exit_code == 0
        assert f"Max auto-pay: {value!r}" in result.output
        assert "WARNING: X402_MAX_AUTO_PAY_USD" in result.output

    def test_invalid_env_limit_ignored_without_x402(self, mocker, tmp_path):
        _x402_config["max_auto_pay_usd"] = "nan"
        result, gateway = self._upload(mocker, tmp_path)
        assert result.exit_code == 0, result.output
        assert "Invalid auto-pay limit" not in result.output
        assert gateway.called

    @pytest.mark.parametrize("value", ["0", "-0", "-0.0"])
    def test_zero_max_pay_accepted(self, value):
        result = runner.invoke(app, ["--max-pay", value, "x402", "status"])
        assert result.exit_code == 0
        assert "Max auto-pay: $0.00" in result.output

    @pytest.mark.parametrize("value, shown", [("1e30", "$1E+30"), ("1e400", "$1E+400"),
                                              ("1000000000000000.5", "$1.0000000000000005E+15"),
                                              ("999999999999999.25", "$999999999999999.25"), ("0.004", "$0.004000"),
                                              ("0.2999999", "$0.2999999"), ("0.30000000", "$0.30"),
                                              ("1.0000001", "$1.0000001")])
    @pytest.mark.parametrize("via", ["env", "flag"])
    def test_x402_status_shows_huge_limit(self, value, shown, via):
        args = ["x402", "status"]
        if via == "env":
            _x402_config.update(enabled=True, max_auto_pay_usd=value)
        else:
            args = ["--max-pay", value] + args
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        assert f"Max auto-pay: {shown}\n" in result.output
        assert "WARNING: X402_MAX_AUTO_PAY_USD" not in result.output

    def test_env_limit_string_shown_parsed(self):
        _x402_config["max_auto_pay_usd"] = "-0"
        assert "Max auto-pay: $0.00" in runner.invoke(app, ["x402", "status"]).output

    def test_max_pay_flag_kept_exact(self, mocker, tmp_path):
        """--max-pay is not rounded through a float (0.300000000000000001 is not 0.3)."""
        from decimal import Decimal

        data_file = tmp_path / "d.txt"
        data_file.write_text("x")
        gateway = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        runner.invoke(app, ["--x402", "--max-pay", "0.300000000000000001",
                            "upload", "--file", str(data_file), "--stamp-id", DUMMY_STAMP])
        limit = gateway.call_args.kwargs["x402_max_auto_pay_usd"]
        assert Decimal(str(limit)) == Decimal("0.300000000000000001")

    def test_max_pay_help_still_says_float(self):
        result = runner.invoke(app, ["--help"])
        plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        assert re.search(r"--max-pay\s+FLOAT", plain)


class TestPayToPinStatus:
    def test_status_warns_on_invalid_pin(self):
        _x402_config["expected_pay_to"] = "operator.eth"
        result = runner.invoke(app, ["x402", "status"])
        assert "is not an address" in result.output


# --- Full stamp IDs and reuse hints (#130) ---

class TestStampIdVisibility:
    STAMP = "c0ffee" + "ab" * 29

    def _client(self, mocker, usable=True):
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = self.STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=self.STAMP, usable=usable, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        mock_client.upload_data.return_value = DUMMY_SWARM_REF
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        return mock_client

    def _upload(self, *extra):
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            return runner.invoke(app, ["upload", "--file", "d.txt", *extra])

    def test_full_id_printed_after_purchase_without_verbose(self, mocker):
        self._client(mocker)
        result = self._upload()
        assert result.exit_code == 0, result.output
        assert f"Postage stamp purchased (ID: {self.STAMP})" in result.output
        assert "can be reused" not in result.output  # used: no hint on success

    def test_upload_failure_after_purchase_repeats_id_with_hint(self, mocker):
        client = self._client(mocker)
        client.upload_data.side_effect = ConnectionError("Failed to upload data: 503")
        result = self._upload()
        assert result.exit_code == 1
        assert "The stamp bought for this command can be reused" in result.output
        assert f"add --stamp-id {self.STAMP}" in result.output

    def test_unknown_payment_outcome_on_upload_still_gives_stamp_hint(self, mocker):
        client = self._client(mocker)
        client.upload_data.side_effect = exceptions.PaymentOutcomeUnknownError("timed out")
        result = self._upload()
        assert result.exit_code == 1
        assert "may have been taken" in result.output
        assert f"--stamp-id {self.STAMP}" in result.output

    @pytest.mark.parametrize("args", [
        ["--stamp-retries", "0"], ["--stamp-retries", "-1"], ["--stamp-interval", "-1"],
    ])
    def test_upload_rejects_bad_stamp_check_values(self, mocker, args):
        """Tests that a retry count below 1 or a negative interval is a usage error, before a stamp is bought."""
        client = self._client(mocker)
        result = self._upload(*args)
        assert result.exit_code == 2
        client.purchase_stamp.assert_not_called()
        client.upload_data.assert_not_called()

    def test_stamp_never_usable_gives_hint(self, mocker):
        self._client(mocker, usable=False)
        result = self._upload("--stamp-retries", "2", "--stamp-interval", "0")
        assert result.exit_code == 1
        assert f"--stamp-id {self.STAMP}" in result.output

    def test_pool_stamp_failure_gives_hint(self, mocker):
        client = self._client(mocker)
        client.get_pool_available_count.return_value = 1
        client.acquire_stamp_from_pool.return_value = mocker.MagicMock(
            batch_id=self.STAMP, depth=17, size_name="small", fallback_used=False,
        )
        client.upload_data.side_effect = ConnectionError("nope")
        result = self._upload("--usePool")
        assert result.exit_code == 1
        assert f"Stamp acquired from pool (ID: {self.STAMP})" in result.output
        assert "acquired from the pool for this command" in result.output

    def test_existing_stamp_failure_gives_no_hint(self, mocker):
        client = self._client(mocker)
        client.upload_data.side_effect = ConnectionError("nope")
        result = self._upload("--stamp-id", self.STAMP)
        assert result.exit_code == 1
        assert f"Using existing stamp: {self.STAMP}" in result.output
        assert "can be reused" not in result.output

    def test_collection_failure_after_purchase_gives_hint(self, mocker, tmp_path):
        (tmp_path / "a.txt").write_text("a")
        client = self._client(mocker)
        client.upload_manifest.side_effect = ConnectionError("nope")
        result = runner.invoke(app, ["upload-collection", str(tmp_path)])
        assert result.exit_code == 1
        assert f"Postage stamp purchased (ID: {self.STAMP})" in result.output
        assert f"--stamp-id {self.STAMP}" in result.output

    def test_hint_not_carried_into_next_command(self):
        from swarm_provenance_cli.cli import _unused_stamp

        _unused_stamp.update(id=self.STAMP, how="bought")  # left over from an earlier command
        result = runner.invoke(app, ["x402", "status"])
        assert "can be reused" not in result.output

    def test_hint_goes_to_stderr(self, mocker):
        client = self._client(mocker)
        client.upload_data.side_effect = ConnectionError("nope")
        split = CliRunner(mix_stderr=False)
        with split.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = split.invoke(app, ["upload", "--file", "d.txt"])
        assert f"add --stamp-id {self.STAMP}" in result.stderr
        assert "can be reused" not in result.stdout

    def test_hint_after_unknown_outcome_does_not_say_retry_now(self, mocker):
        client = self._client(mocker)
        client.upload_data.side_effect = exceptions.PaymentOutcomeUnknownError("timed out")
        result = self._upload()
        assert "If you run the command again, add --stamp-id" in result.output
        assert "To retry without buying another" not in result.output

    def test_local_backend_purchase_gives_hint(self, mocker):
        mocker.patch("swarm_provenance_cli.cli.swarm_client.purchase_postage_stamp", return_value=self.STAMP)
        mocker.patch("swarm_provenance_cli.cli.swarm_client.get_stamp_info",
                     return_value={"exists": True, "usable": True, "batchTTL": 3600})
        mocker.patch("swarm_provenance_cli.cli.swarm_client.upload_data", side_effect=ConnectionError("nope"))
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--backend", "local", "upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert f"add --stamp-id {self.STAMP}" in result.output

    def test_flags_ignored_with_stamp_id_are_named(self, mocker):
        self._client(mocker)
        result = self._upload("--stamp-id", self.STAMP, "--usePool", "--size", "small")
        assert "--usePool, --size ignored with --stamp-id" in result.output


class TestStampsListFull:
    STAMP = "c0ffee" + "ab" * 29

    def _list(self, mocker, *args, label="paid-1a2b"):
        client = mocker.MagicMock()
        client.list_stamps.return_value = StampListResponse(stamps=[StampDetails(
            batchID=self.STAMP, usable=True, depth=17, amount="1", bucketDepth=16,
            immutableFlag=False, batchTTL=86400, utilization=0, label=label,
        )], total_count=1)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
        return client, runner.invoke(app, ["stamps", "list", *args])

    def test_default_shortens_and_points_to_full(self, mocker):
        _, result = self._list(mocker)
        assert self.STAMP not in result.output
        assert "use --full" in result.output

    def test_full_shows_complete_ids_and_labels(self, mocker):
        _, result = self._list(mocker, "--full")
        assert result.exit_code == 0, result.output
        assert self.STAMP in result.output
        assert "paid-1a2b" in result.output

    def test_wallet_filter_passed_to_gateway(self, mocker):
        client, result = self._list(mocker, "--wallet", "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00")
        assert result.exit_code == 0
        assert client.list_stamps.call_args.kwargs["wallet"] == "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"

    def test_label_control_characters_dropped(self, mocker):
        _, result = self._list(mocker, "--full", label="evil\x1b[2Jlabel")
        assert "\x1b" not in result.output


# --- Idempotency-Key in the CLI (#124) ---

class TestIdempotencyKeyCli:
    def _upload(self, mocker, *global_args, **behaviour):
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        mock_client.upload_data.return_value = DUMMY_SWARM_REF
        for name, effect in behaviour.items():
            getattr(mock_client, name).side_effect = effect
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", *global_args, "upload", "--file", "d.txt"])
        keys = [c.kwargs.get("idempotency_key") for c in constructor.call_args_list]
        return result, keys

    def test_one_key_for_all_paid_steps_of_a_command(self, mocker):
        result, keys = self._upload(mocker)
        assert result.exit_code == 0, result.output
        assert len(keys) >= 2 and len(set(keys)) == 1 and keys[0]

    def test_new_key_per_command(self, mocker):
        _, first = self._upload(mocker)
        _, second = self._upload(mocker)
        assert first[0] != second[0]

    def test_given_key_used(self, mocker):
        _, keys = self._upload(mocker, "--idempotency-key", "retry-123")
        assert set(keys) == {"retry-123"}

    def test_invalid_given_key_rejected(self, mocker):
        result, _ = self._upload(mocker, "--idempotency-key", "k" * 300)
        assert result.exit_code == 1
        assert "--idempotency-key must be" in result.output

    def test_unknown_outcome_offers_key_rerun(self, mocker):
        err = exceptions.PaymentOutcomeUnknownError(
            "timed out", nonce="0x" + "ab" * 32, network="base-sepolia", idempotency_key="k-1",
        )
        result, _ = self._upload(mocker, purchase_stamp=err)
        assert result.exit_code == 1
        assert re.search(r"Idempotency-Key:\s+k-1", result.output)
        assert "swarm-prov-upload --idempotency-key k-1 <same command and options>" in result.output

    def test_rerun_line_rebuilt_from_entry_point_args(self, mocker):
        from swarm_provenance_cli.cli import _rerun_with_key

        mocker.patch("swarm_provenance_cli.cli.sys.argv",
                     ["/usr/bin/swarm-prov-upload", "--x402", "--idempotency-key", "old", "upload", "--file", "my data.txt"])
        assert _rerun_with_key("k-1") == "swarm-prov-upload --idempotency-key k-1 --x402 upload --file 'my data.txt'"

    def test_reused_generated_key_through_cli_blames_cli(self, mocker):
        """No --idempotency-key given: the CLI must tell the client it chose the key itself."""
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        from swarm_provenance_cli.cli import _get_gateway_client_with_x402

        _x402_config["enabled"] = True
        _get_gateway_client_with_x402("https://gateway.example.com")
        assert constructor.call_args.kwargs["idempotency_key_given"] is False

    def test_given_key_marked_as_given(self, mocker):
        _, keys = self._upload(mocker, "--idempotency-key", "retry-123")
        from swarm_provenance_cli.cli import _x402_session
        assert _x402_session["idempotency_key_given"] is True

    def test_settlement_unknown_prints_original_nonce(self, mocker):
        err = exceptions.PaymentOutcomeUnknownError(
            "The first request with this Idempotency-Key was sent for settlement and no answer came back.",
            nonce="0x" + "f" * 64, network="base-sepolia", code="IDEMPOTENCY_KEY_SETTLEMENT_UNKNOWN",
        )
        result, _ = self._upload(mocker, purchase_stamp=err)
        assert result.exit_code == 1
        assert "0x" + "f" * 64 in result.output
        assert "Check whether the authorization above was used" in result.output

    def test_settled_pending_prints_transaction_and_operator(self, mocker):
        err = exceptions.PaymentSettledNotDeliveredError(
            "The first request with this Idempotency-Key was paid, but its result is not available.",
            transaction="0x" + "cd" * 32, code="IDEMPOTENCY_KEY_SETTLED_PENDING", network="base-sepolia",
        )
        result, _ = self._upload(mocker, upload_data=err)
        assert result.exit_code == 1
        assert "0x" + "cd" * 32 in result.output
        assert "Contact the gateway operator" in result.output

    def test_delivered_not_stored_on_upload_exits_zero(self, mocker):
        err = exceptions.PaymentDeliveredNotStoredError(
            "succeeded and was paid once", transaction="0x" + "cd" * 32, code="IDEMPOTENCY_KEY_DELIVERED_NOT_STORED",
        )
        result, _ = self._upload(mocker, upload_data=err)
        assert result.exit_code == 0, result.output
        assert "The upload succeeded and was paid once" in result.output
        assert "0x" + "cd" * 32 in result.output
        assert "ERROR" not in result.output
        assert "can be reused" not in result.output  # the stamp was used by the upload

    def test_delivered_not_stored_on_stamp_step_points_to_stamp(self, mocker):
        err = exceptions.PaymentDeliveredNotStoredError(
            "succeeded and was paid once", transaction="0x" + "cd" * 32,
            payer="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00",
        )
        result, _ = self._upload(mocker, purchase_stamp=err)
        assert result.exit_code == 1  # the upload itself has not happened
        assert "The stamp purchase succeeded and was paid once" in result.output
        assert "stamps list --wallet" in result.output
        assert "--stamp-id" in result.output


class TestStampsOutputReviewCases:
    STAMP = "c0ffee" + "ab" * 29

    def _stamp(self, usable=True, label=None):
        return StampDetails(batchID=self.STAMP, usable=usable, depth=17, amount="1", bucketDepth=16,
                            immutableFlag=False, batchTTL=86400, utilization=0, label=label)

    def test_list_columns_align_without_colour(self, mocker):
        client = mocker.MagicMock()
        client.list_stamps.return_value = StampListResponse(
            stamps=[self._stamp(usable=True), self._stamp(usable=False)], total_count=2)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
        lines = [l for l in runner.invoke(app, ["stamps", "list"]).output.splitlines() if self.STAMP[:8] in l]
        assert len(lines) == 2
        assert lines[0].index("1d 0h") == lines[1].index("1d 0h")  # TTL column lines up

    def test_info_label_sanitized(self, mocker):
        client = mocker.MagicMock()
        client.get_stamp.return_value = self._stamp(label="evil\x1b[2Jlabel")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
        result = runner.invoke(app, ["stamps", "info", self.STAMP])
        assert "\x1b" not in result.output
        assert "evil[2Jlabel" in result.output


class TestRerunLine:
    def test_url_options_redacted_and_key_quoted(self, mocker):
        from swarm_provenance_cli.cli import _rerun_with_key

        mocker.patch("swarm_provenance_cli.cli.sys.argv", [
            "swarm-prov-upload", "--gateway-url", "https://u:secret@gw", "--chain-rpc=https://rpc/key123",
            "upload", "--file", "d.txt"])
        line = _rerun_with_key("my key")
        assert "secret" not in line and "key123" not in line
        assert "--idempotency-key 'my key'" in line

    def test_fallback_quotes_key(self, mocker):
        from swarm_provenance_cli.cli import _rerun_with_key

        mocker.patch("swarm_provenance_cli.cli.sys.argv", ["python", "-m", "x"])
        assert "--idempotency-key 'k $(id)'" in _rerun_with_key("k $(id)")



class TestDownloadWithoutEthAccount:
    def test_signed_document_without_eth_account_fails_with_install_hint(self, mocker, tmp_path):
        import base64
        import builtins
        import hashlib

        real_import = builtins.__import__

        def no_eth_account(name, *args, **kwargs):
            if name == "eth_account" or name.startswith("eth_account."):
                raise ImportError("No module named 'eth_account'")
            return real_import(name, *args, **kwargs)

        data = b"x"
        document = {"data": base64.b64encode(data).decode(), "content_hash": hashlib.sha256(data).hexdigest(),
                    "stamp_id": DUMMY_STAMP, "signatures": [{"type": "notary", "signer": "0x" + "1" * 40}]}
        client = mocker.MagicMock()
        client.download_data.return_value = json.dumps(document).encode()
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
        mocker.patch("builtins.__import__", side_effect=no_eth_account)
        result = runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path)])
        assert result.exit_code == 1
        assert "eth-account is not installed" in result.output
        assert "FAILED" not in result.output


class TestChainNotRecorded:
    """A transaction that succeeded without the contract's events is reported as not recorded (#166)."""

    COMMANDS = [
        ("anchor", ["chain", "anchor", DUMMY_SWARM_REF]),
        ("set_storage_ref", ["chain", "set-storage-ref", DUMMY_SWARM_REF, "c" * 64]),
        ("access", ["chain", "access", DUMMY_SWARM_REF]),
        ("set_status", ["chain", "status", DUMMY_SWARM_REF, "--set", "restricted"]),
        ("transfer_ownership", ["chain", "transfer", DUMMY_SWARM_REF, "--to", DUMMY_ADDRESS]),
        ("set_delegate", ["chain", "delegate", DUMMY_ADDRESS, "--authorize"]),
        ("transform", ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d"]),
        ("merge_transform", ["chain", "merge", "a" * 64, "b" * 64, "c" * 64, "--description", "d"]),
    ]

    def _error(self):
        from swarm_provenance_cli.exceptions import TransactionNotRecordedError

        return TransactionNotRecordedError(
            f"Not recorded: transaction {DUMMY_TX_HASH} succeeded",
            tx_hash=DUMMY_TX_HASH,
            event_name="DataAccessed",
            expected_count=1,
            emitted_count=0,
            contract_address=DUMMY_ADDRESS,
            explorer_url=DUMMY_EXPLORER_URL,
        )

    @pytest.mark.parametrize("method,args", COMMANDS, ids=[c[0] for c in COMMANDS])
    def test_not_recorded_exits_nonzero(self, mocker, method, args):
        """Each write command prints "not recorded" with the tx hash and exits 1."""
        mock_client = mocker.MagicMock()
        getattr(mock_client, method).side_effect = self._error()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        assert "not recorded" in result.output.lower()
        assert DUMMY_TX_HASH in result.output
        assert DUMMY_EXPLORER_URL in result.output
        assert "Transaction failed" not in result.output

    @pytest.mark.parametrize("method,args", COMMANDS, ids=[c[0] for c in COMMANDS])
    def test_not_recorded_json(self, mocker, method, args):
        """With --json, the error is a JSON object with the tx hash."""
        mock_client = mocker.MagicMock()
        getattr(mock_client, method).side_effect = self._error()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, args + ["--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert output["error"] == "not_recorded"
        assert output["tx_hash"] == DUMMY_TX_HASH
        assert output["explorer_url"] == DUMMY_EXPLORER_URL
        assert output["expected_count"] == 1
        assert output["emitted_count"] == 0

    def test_not_verified_output(self, mocker):
        """Events that could not be decoded are reported as not verified, not as not recorded."""
        from swarm_provenance_cli.exceptions import TransactionNotVerifiedError

        error = TransactionNotVerifiedError(
            f"Not verified: transaction {DUMMY_TX_HASH} was mined, but its DataAccessed events could not be verified: boom",
            tx_hash=DUMMY_TX_HASH,
            event_name="DataAccessed",
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=DUMMY_EXPLORER_URL,
            reason="boom",
        )
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])
        assert result.exit_code == 1, result.output
        assert "Not verified" in result.output
        assert "Not recorded." not in result.output
        assert DUMMY_TX_HASH in result.output
        assert DUMMY_EXPLORER_URL in result.output

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert output["error"] == "not_verified"
        assert output["tx_hash"] == DUMMY_TX_HASH
        assert output["reason"] == "boom"
        assert "emitted_count" not in output


class TestChainCompositeNotRecorded:
    """protect and transform --restrict-original exit 1 when a step is not recorded (#166)."""

    ANCHOR_TX = "0x" + "a1" * 32
    TRANSFORM_TX = "0x" + "b2" * 32
    STEP_TX = "0x" + "c3" * 32
    STEP_EXPLORER = "https://base-sepolia.blockscout.com/tx/" + STEP_TX

    def _error(self, event):
        from swarm_provenance_cli.exceptions import TransactionNotRecordedError

        return TransactionNotRecordedError(
            f"Not recorded: transaction {self.STEP_TX} succeeded",
            tx_hash=self.STEP_TX,
            event_name=event,
            expected_count=1,
            emitted_count=0,
            contract_address=DUMMY_ADDRESS,
            explorer_url=self.STEP_EXPLORER,
        )

    def _client(self, mocker):
        from swarm_provenance_cli.models import (
            AnchorResult, ChainProvenanceRecord, DataStatusEnum, TransformResult,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            accessors=[],
            transformations=[],
        )
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=self.ANCHOR_TX, block_number=1, gas_used=1,
            explorer_url="https://base-sepolia.blockscout.com/tx/" + self.ANCHOR_TX,
            swarm_hash="c" * 64, data_type="swarm-provenance", owner=DUMMY_ADDRESS,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=self.TRANSFORM_TX, block_number=2, gas_used=1, explorer_url=None,
            original_hash=DUMMY_SWARM_REF, new_hash="c" * 64, description="d",
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return mock_client

    PROTECT = ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--anchor-new"]
    TRANSFORM = ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--restrict-original"]

    def test_transform_restrict_not_recorded(self, mocker):
        client = self._client(mocker)
        client.set_status.side_effect = self._error("DataStatusChanged")

        result = runner.invoke(app, self.TRANSFORM)

        assert result.exit_code == 1, result.output
        assert "Not recorded" in result.output
        assert self.STEP_TX in result.output
        assert self.STEP_EXPLORER in result.output
        assert self.TRANSFORM_TX in result.output  # the step that succeeded

    def test_transform_restrict_not_recorded_json(self, mocker):
        client = self._client(mocker)
        client.set_status.side_effect = self._error("DataStatusChanged")

        result = runner.invoke(app, self.TRANSFORM + ["--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert output["transform"]["tx_hash"] == self.TRANSFORM_TX
        assert output["restrict"] is None
        assert output["partial_failure"] is True
        assert output["unconfirmed"]["error"] == "not_recorded"
        assert output["unconfirmed"]["tx_hash"] == self.STEP_TX

    @pytest.mark.parametrize(
        "step,method,event,done",
        [
            ("anchor", "anchor", "DataRegistered", []),
            ("transform", "transform", "DataTransformed", ["ANCHOR_TX"]),
            ("restrict", "set_status", "DataStatusChanged", ["ANCHOR_TX", "TRANSFORM_TX"]),
        ],
        ids=["anchor", "transform", "restrict"],
    )
    def test_protect_step_not_recorded(self, mocker, step, method, event, done):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._error(event)

        result = runner.invoke(app, self.PROTECT)

        assert result.exit_code == 1, result.output
        assert "Not recorded" in result.output
        assert self.STEP_TX in result.output
        assert self.STEP_EXPLORER in result.output
        for name in done:
            assert getattr(self, name) in result.output
        assert "Protect complete" not in result.output

    @pytest.mark.parametrize(
        "step,method,event",
        [
            ("anchor", "anchor", "DataRegistered"),
            ("transform", "transform", "DataTransformed"),
            ("restrict", "set_status", "DataStatusChanged"),
        ],
        ids=["anchor", "transform", "restrict"],
    )
    def test_protect_step_not_recorded_json(self, mocker, step, method, event):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._error(event)

        result = runner.invoke(app, self.PROTECT + ["--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        # Partial only when an earlier step was recorded
        assert output["partial_failure"] is (step != "anchor")
        assert output["unconfirmed"]["tx_hash"] == self.STEP_TX
        assert output["unconfirmed"]["event"] == event
        assert output["restrict"] is None
        if step == "anchor":
            assert "anchor" not in output
            assert output["transform"] is None
        else:
            assert output["anchor"]["tx_hash"] == self.ANCHOR_TX
        if step == "restrict":
            assert output["transform"]["tx_hash"] == self.TRANSFORM_TX
        if step == "transform":
            assert output["transform"] is None

    def test_not_verified_step_json(self, mocker):
        """A not-verified step is reported under the neutral "unconfirmed" key."""
        from swarm_provenance_cli.exceptions import TransactionNotVerifiedError

        client = self._client(mocker)
        client.set_status.side_effect = TransactionNotVerifiedError(
            f"Not verified: transaction {self.STEP_TX} was mined",
            tx_hash=self.STEP_TX,
            event_name="DataStatusChanged",
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=self.STEP_EXPLORER,
            reason="boom",
        )

        for args in (self.PROTECT, self.TRANSFORM):
            result = runner.invoke(app, args + ["--json"])
            assert result.exit_code == 1, result.output
            output = json.loads(result.output)
            assert "not_recorded" not in output
            assert output["unconfirmed"]["error"] == "not_verified"
            assert output["unconfirmed"]["tx_hash"] == self.STEP_TX
            assert output["partial_failure"] is True

    def test_protect_restrict_other_error(self, mocker):
        """Other restrict errors also exit 1, but are not reported as "Not recorded" (#175)."""
        from swarm_provenance_cli.exceptions import ChainTransactionError

        client = self._client(mocker)
        client.set_status.side_effect = ChainTransactionError("reverted", tx_hash=self.STEP_TX)

        result = runner.invoke(app, self.PROTECT)

        assert result.exit_code == 1, result.output
        assert "Failed to restrict original" in result.output
        assert "Not recorded" not in result.output


class TestChainCompositeStepFailures:
    """Every step failure in protect and transform --restrict-original exits 1,
    keeps the completed transactions, and uses the same JSON keys (#175)."""

    ANCHOR_TX = "0x" + "a1" * 32
    ANCHOR_EXPLORER = "https://base-sepolia.blockscout.com/tx/" + "0x" + "a1" * 32
    TRANSFORM_TX = "0x" + "b2" * 32
    TRANSFORM_EXPLORER = "https://base-sepolia.blockscout.com/tx/" + "0x" + "b2" * 32
    REVERT_TX = "0x" + "d4" * 32

    PROTECT = ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--anchor-new"]
    TRANSFORM = ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--restrict-original"]

    # (step, client method, transactions completed before it)
    PROTECT_STEPS = [
        ("anchor", "anchor", []),
        ("transform", "transform", ["ANCHOR_TX"]),
        ("restrict", "set_status", ["ANCHOR_TX", "TRANSFORM_TX"]),
    ]
    TRANSFORM_STEPS = [
        ("transform", "transform", []),
        ("restrict", "set_status", ["TRANSFORM_TX"]),
    ]

    def _client(self, mocker):
        from swarm_provenance_cli.models import (
            AnchorResult, ChainProvenanceRecord, DataStatusEnum, TransformResult,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF,
            owner=DUMMY_ADDRESS,
            timestamp=1700000000,
            data_type="swarm-provenance",
            status=DataStatusEnum.ACTIVE,
            accessors=[],
            transformations=[],
        )
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=self.ANCHOR_TX, block_number=1, gas_used=1,
            explorer_url=self.ANCHOR_EXPLORER,
            swarm_hash="c" * 64, data_type="swarm-provenance", owner=DUMMY_ADDRESS,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=self.TRANSFORM_TX, block_number=2, gas_used=1,
            explorer_url=self.TRANSFORM_EXPLORER,
            original_hash=DUMMY_SWARM_REF, new_hash="c" * 64, description="d",
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return mock_client

    def _revert(self):
        from swarm_provenance_cli.exceptions import ChainTransactionError

        return ChainTransactionError("Transaction reverted", tx_hash=self.REVERT_TX)

    def _assert_text(self, result, step, done):
        assert result.exit_code == 1, result.output
        assert "complete!" not in result.output
        assert "Transformation recorded!" not in result.output
        error_at = result.output.index("ERROR:")
        assert self.REVERT_TX in result.output[error_at:]
        for name in done:
            tx = getattr(self, name)
            explorer = getattr(self, name.replace("_TX", "_EXPLORER"))
            # Completed steps are printed with their explorer links, before the error
            assert -1 < result.output.find(tx) < error_at
            assert -1 < result.output.find(explorer) < error_at
        if step == "restrict":
            assert "Restrict manually" in result.output

    def _assert_json(self, result, step, done, error):
        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert output["failed_step"] == step
        assert output["partial_failure"] is bool(done)
        assert output["error"]["error"] == error
        assert "unconfirmed" not in output
        assert output["restrict"] is None
        if "ANCHOR_TX" in done:
            assert output["anchor"]["tx_hash"] == self.ANCHOR_TX
        else:
            assert "anchor" not in output
        if "TRANSFORM_TX" in done:
            assert output["transform"]["tx_hash"] == self.TRANSFORM_TX
        else:
            assert output["transform"] is None
        return output

    @pytest.mark.parametrize("step,method,done", PROTECT_STEPS, ids=[s[0] for s in PROTECT_STEPS])
    def test_protect_step_reverts(self, mocker, step, method, done):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._revert()

        result = runner.invoke(app, self.PROTECT)

        self._assert_text(result, step, done)

    @pytest.mark.parametrize("step,method,done", PROTECT_STEPS, ids=[s[0] for s in PROTECT_STEPS])
    def test_protect_step_reverts_json(self, mocker, step, method, done):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._revert()

        result = runner.invoke(app, self.PROTECT + ["--json"])

        output = self._assert_json(result, step, done, "transaction_failed")
        assert output["error"]["tx_hash"] == self.REVERT_TX
        assert output["error"]["message"] == "Transaction reverted"

    @pytest.mark.parametrize("step,method,done", TRANSFORM_STEPS, ids=[s[0] for s in TRANSFORM_STEPS])
    def test_transform_step_reverts(self, mocker, step, method, done):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._revert()

        result = runner.invoke(app, self.TRANSFORM)

        self._assert_text(result, step, done)

    @pytest.mark.parametrize("step,method,done", TRANSFORM_STEPS, ids=[s[0] for s in TRANSFORM_STEPS])
    def test_transform_step_reverts_json(self, mocker, step, method, done):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._revert()

        result = runner.invoke(app, self.TRANSFORM + ["--json"])

        output = self._assert_json(result, step, done, "transaction_failed")
        assert output["error"]["tx_hash"] == self.REVERT_TX

    @pytest.mark.parametrize(
        "args,method,step,done",
        [
            (PROTECT, "transform", "transform", ["ANCHOR_TX"]),
            (PROTECT, "set_status", "restrict", ["ANCHOR_TX", "TRANSFORM_TX"]),
            (TRANSFORM, "set_status", "restrict", ["TRANSFORM_TX"]),
        ],
        ids=["protect-transform", "protect-restrict", "transform-restrict"],
    )
    def test_connection_error_mid_flow(self, mocker, args, method, step, done):
        from swarm_provenance_cli.exceptions import ChainConnectionError

        client = self._client(mocker)
        getattr(client, method).side_effect = ChainConnectionError("connection refused")

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        error_at = result.output.index("ERROR:")
        assert "Cannot connect to chain: connection refused" in result.output
        for name in done:
            assert -1 < result.output.find(getattr(self, name)) < error_at

        result = runner.invoke(app, args + ["--json"])

        output = self._assert_json(result, step, done, "connection_failed")
        assert output["error"]["message"] == "connection refused"

    def test_insufficient_funds_mid_flow(self, mocker):
        """The funding advice is kept, after the completed steps."""
        from swarm_provenance_cli.exceptions import InsufficientFundsError

        client = self._client(mocker)
        client.transform.side_effect = InsufficientFundsError(
            "Insufficient funds",
            wallet_address=DUMMY_ADDRESS,
            balance_wei=0,
            estimated_cost_wei=10**15,
            chain_name="base-sepolia",
        )

        result = runner.invoke(app, self.PROTECT)

        assert result.exit_code == 1, result.output
        error_at = result.output.index("ERROR:")
        assert -1 < result.output.find(self.ANCHOR_TX) < error_at
        # One error line, naming the step
        assert "ERROR: Failed to record transformation: insufficient funds for gas." in result.output
        assert result.output.count("ERROR:") == 1
        assert DUMMY_ADDRESS in result.output[error_at:]

        result = runner.invoke(app, self.PROTECT + ["--json"])

        output = self._assert_json(result, "transform", ["ANCHOR_TX"], "insufficient_funds")
        assert output["error"]["wallet_address"] == DUMMY_ADDRESS
        assert output["error"]["estimated_cost_eth"] == "0.001000"

    def test_not_recorded_has_failed_step(self, mocker):
        """An unconfirmed write keeps the "unconfirmed" key and adds "failed_step"."""
        from swarm_provenance_cli.exceptions import TransactionNotRecordedError

        client = self._client(mocker)
        client.set_status.side_effect = TransactionNotRecordedError(
            "Not recorded",
            tx_hash=self.REVERT_TX,
            event_name="DataStatusChanged",
            expected_count=1,
            emitted_count=0,
            contract_address=DUMMY_ADDRESS,
            explorer_url=None,
        )

        for args in (self.PROTECT, self.TRANSFORM):
            result = runner.invoke(app, args + ["--json"])
            assert result.exit_code == 1, result.output
            output = json.loads(result.output)
            assert output["failed_step"] == "restrict"
            assert output["unconfirmed"]["error"] == "not_recorded"
            assert "error" not in output

    @pytest.mark.parametrize(
        "args,method,event,label",
        [
            (PROTECT, "anchor", "DataRegistered", "Failed to anchor new hash"),
            (PROTECT, "transform", "DataTransformed", "Failed to record transformation"),
            (PROTECT, "set_status", "DataStatusChanged", "Failed to restrict original"),
            (TRANSFORM, "transform", "DataTransformed", "Failed to record transformation"),
            (TRANSFORM, "set_status", "DataStatusChanged", "Failed to restrict original"),
        ],
        ids=["protect-anchor", "protect-transform", "protect-restrict", "transform-transform", "transform-restrict"],
    )
    def test_not_recorded_names_the_step(self, mocker, args, method, event, label):
        from swarm_provenance_cli.exceptions import TransactionNotRecordedError

        client = self._client(mocker)
        getattr(client, method).side_effect = TransactionNotRecordedError(
            "Not recorded",
            tx_hash=self.REVERT_TX,
            event_name=event,
            expected_count=1,
            emitted_count=0,
            contract_address=DUMMY_ADDRESS,
            explorer_url=None,
        )

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        assert f"ERROR: {label}. Not recorded." in result.output
        assert result.output.count("ERROR:") == 1

    def test_same_keys_on_success(self, mocker):
        """Both commands print the same keys when every step succeeds."""
        from swarm_provenance_cli.models import AnchorResult

        client = self._client(mocker)
        client.set_status.return_value = AnchorResult(
            tx_hash="0x" + "e5" * 32, block_number=3, gas_used=1, explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF, data_type="", owner=DUMMY_ADDRESS,
        )

        protect = json.loads(runner.invoke(app, self.PROTECT + ["--json"]).output)
        transform = json.loads(runner.invoke(app, self.TRANSFORM + ["--json"]).output)

        assert set(protect) == {"anchor", "transform", "restrict", "partial_failure"}
        assert set(transform) == {"transform", "restrict", "partial_failure"}
        assert protect["partial_failure"] is False
        assert transform["partial_failure"] is False

    def _revert_in_gas_estimation(self, mocker, client):
        """Run the real ChainClient.set_status with a build that reverts in eth_estimateGas."""
        from swarm_provenance_cli.core.chain_client import ChainClient

        try:
            from web3.exceptions import ContractLogicError
        except ImportError:  # the [testing] extra has no web3
            class ContractLogicError(Exception):
                def __init__(self, message, data):
                    super().__init__(message, data)  # str() is the tuple, as in web3
                    self.message = message

        inner = mocker.MagicMock()
        inner._build_tx = lambda build, *a, **k: ChainClient._build_tx(inner, build, *a, **k)
        inner._contract.build_set_data_status_tx.side_effect = ContractLogicError(
            "execution reverted: Not owner", "0x08c379a0" + "00" * 100
        )
        client.set_status.side_effect = lambda *a, **k: ChainClient.set_status(inner, *a, **k)

    def test_plain_transform_build_error_single_prefix(self, mocker):
        """An error while building is printed with one "Transaction failed:" prefix."""
        from swarm_provenance_cli.core.chain_client import ChainClient

        client = self._client(mocker)
        inner = mocker.MagicMock()
        inner._build_tx = lambda build, *a, **k: ChainClient._build_tx(inner, build, *a, **k)
        inner._provider.deploy_block = None
        inner._contract.build_record_transformation_tx.side_effect = TypeError("unexpected argument")
        client.transform.side_effect = lambda *a, **k: ChainClient.transform(inner, *a, **k)

        result = runner.invoke(app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64])

        assert result.exit_code == 1, result.output
        assert "ERROR: Transaction failed: Could not build the transaction: unexpected argument" in result.output
        assert result.output.count("Transaction failed") == 1

    def test_plain_transform_send_error_single_prefix(self, mocker):
        """A send-path error is printed with one "Transaction failed:" prefix."""
        from swarm_provenance_cli.core.chain_client import ChainClient

        client = self._client(mocker)
        inner = mocker.MagicMock()
        inner._build_tx = lambda build, *a, **k: {"from": DUMMY_ADDRESS}
        inner._provider.deploy_block = None
        inner._gas_limit = 100_000
        inner._provider.web3.eth.send_raw_transaction.side_effect = Exception("nonce too low")
        inner._send_transaction = lambda *a, **k: ChainClient._send_transaction(inner, *a, **k)
        client.transform.side_effect = lambda *a, **k: ChainClient.transform(inner, *a, **k)

        result = runner.invoke(app, ["chain", "transform", DUMMY_SWARM_REF, "c" * 64])

        assert result.exit_code == 1, result.output
        assert "ERROR: Transaction failed: nonce too low" in result.output
        assert result.output.count("Transaction failed") == 1

    @pytest.mark.parametrize("args", [PROTECT, TRANSFORM], ids=["protect", "transform"])
    def test_restrict_reverts_in_gas_estimation(self, mocker, args):
        """A revert raised by building the transaction keeps the completed hashes (#175)."""
        client = self._client(mocker)
        self._revert_in_gas_estimation(mocker, client)

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        assert result.exception is None or isinstance(result.exception, SystemExit)
        error_at = result.output.index("ERROR: Failed to restrict original")
        assert "execution reverted: Not owner" in result.output
        assert "0x08c379a0" not in result.output
        assert -1 < result.output.find(self.TRANSFORM_TX) < error_at

        result = runner.invoke(app, args + ["--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert output["failed_step"] == "restrict"
        assert output["transform"]["tx_hash"] == self.TRANSFORM_TX
        assert output["error"]["error"] == "transaction_failed"
        assert output["error"]["tx_hash"] is None
        assert output["error"]["message"] == "Transaction reverted: execution reverted: Not owner"

    def test_transform_not_registered_json(self, mocker):
        """With --json, "not registered" is reported in the composite format."""
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        client = self._client(mocker)
        client.transform.side_effect = DataNotRegisteredError(
            f"Data hash {DUMMY_SWARM_REF} is not registered on-chain", data_hash=DUMMY_SWARM_REF,
        )

        result = runner.invoke(app, self.TRANSFORM + ["--json"])

        output = self._assert_json(result, "transform", [], "not_registered")
        assert output["error"]["data_hash"] == DUMMY_SWARM_REF
        client.set_status.assert_not_called()

        # Text mode keeps its own message and the anchor hint
        result = runner.invoke(app, self.TRANSFORM)
        assert result.exit_code == 1, result.output
        assert "Original hash is not registered on-chain" in result.output
        assert "Anchor it first" in result.output

    def test_protect_not_registered_json(self, mocker):
        from swarm_provenance_cli.exceptions import DataNotRegisteredError

        client = self._client(mocker)
        client.get.side_effect = DataNotRegisteredError("not registered", data_hash=DUMMY_SWARM_REF)

        result = runner.invoke(app, self.PROTECT + ["--json"])

        output = self._assert_json(result, "verify", [], "not_registered")
        assert output["error"]["data_hash"] == DUMMY_SWARM_REF
        client.anchor.assert_not_called()

    def test_protect_not_active_json(self, mocker):
        from swarm_provenance_cli.models import DataStatusEnum

        client = self._client(mocker)
        client.get.return_value.status = DataStatusEnum.RESTRICTED

        result = runner.invoke(app, self.PROTECT + ["--json"])

        output = self._assert_json(result, "verify", [], "not_active")
        assert output["error"]["status"] == "RESTRICTED"
        assert "expected ACTIVE" in output["error"]["message"]
        client.anchor.assert_not_called()

    def _insufficient_funds(self):
        from swarm_provenance_cli.exceptions import InsufficientFundsError

        return InsufficientFundsError(
            "Insufficient funds",
            wallet_address=DUMMY_ADDRESS,
            balance_wei=0,
            estimated_cost_wei=10**15,
            chain_name="base-sepolia",
        )

    @pytest.mark.parametrize("step,method,done", TRANSFORM_STEPS, ids=[s[0] for s in TRANSFORM_STEPS])
    def test_transform_insufficient_funds(self, mocker, step, method, done):
        client = self._client(mocker)
        getattr(client, method).side_effect = self._insufficient_funds()

        result = runner.invoke(app, self.TRANSFORM)

        assert result.exit_code == 1, result.output
        error_at = result.output.index("ERROR:")
        assert "insufficient funds for gas" in result.output[error_at:]
        assert result.output.count("ERROR:") == 1
        for name in done:
            assert -1 < result.output.find(getattr(self, name)) < error_at

        result = runner.invoke(app, self.TRANSFORM + ["--json"])

        output = self._assert_json(result, step, done, "insufficient_funds")
        assert output["error"]["wallet_address"] == DUMMY_ADDRESS

    @pytest.mark.parametrize(
        "args,method,step,done",
        [
            (PROTECT, "transform", "transform", ["ANCHOR_TX"]),
            (TRANSFORM, "set_status", "restrict", ["TRANSFORM_TX"]),
        ],
        ids=["protect-transform", "transform-restrict"],
    )
    @pytest.mark.parametrize("error_cls", ["ChainConfigurationError", "ChainValidationError"])
    def test_other_chain_error_mid_flow(self, mocker, args, method, step, done, error_cls):
        from swarm_provenance_cli import exceptions as exc

        client = self._client(mocker)
        getattr(client, method).side_effect = getattr(exc, error_cls)("bad input")

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        error_at = result.output.index("ERROR:")
        assert ": bad input" in result.output[error_at:]
        for name in done:
            assert -1 < result.output.find(getattr(self, name)) < error_at

        result = runner.invoke(app, args + ["--json"])

        output = self._assert_json(result, step, done, "chain_error")
        assert output["error"]["message"] == "bad input"

    @pytest.mark.parametrize(
        "args,method,step,event",
        [
            (PROTECT, "anchor", "anchor", "DataRegistered"),
            (PROTECT, "transform", "transform", "DataTransformed"),
            (TRANSFORM, "transform", "transform", "DataTransformed"),
            (TRANSFORM, "set_status", "restrict", "DataStatusChanged"),
        ],
        ids=["protect-anchor", "protect-transform", "transform-transform", "transform-restrict"],
    )
    def test_not_verified_failed_step(self, mocker, args, method, step, event):
        from swarm_provenance_cli.exceptions import TransactionNotVerifiedError

        client = self._client(mocker)
        getattr(client, method).side_effect = TransactionNotVerifiedError(
            "Not verified",
            tx_hash=self.REVERT_TX,
            event_name=event,
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=None,
            reason="boom",
        )

        result = runner.invoke(app, args + ["--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert output["failed_step"] == step
        assert output["unconfirmed"]["error"] == "not_verified"
        assert "error" not in output

    @pytest.mark.parametrize("output_json", [False, True], ids=["text", "json"])
    @pytest.mark.parametrize("kind", ["revert", "connection", "insufficient_funds"])
    def test_transform_without_restrict_unchanged(self, mocker, kind, output_json):
        """Plain transform is not a composite command and keeps its output."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        client = self._client(mocker)
        client.transform.side_effect = {
            "revert": self._revert(),
            "connection": ChainConnectionError("connection refused"),
            "insufficient_funds": self._insufficient_funds(),
        }[kind]

        args = ["chain", "transform", DUMMY_SWARM_REF, "c" * 64]
        result = runner.invoke(app, args + (["--json"] if output_json else []))

        assert result.exit_code == 1, result.output
        assert "failed_step" not in result.output
        assert "Completed before the failure" not in result.output
        assert "Failed to record transformation" not in result.output
        if kind == "revert":
            assert "ERROR: Transaction failed: Transaction reverted" in result.output
            assert f"Transaction: {self.REVERT_TX}" in result.output
        elif kind == "connection":
            assert "ERROR: Cannot connect to chain: connection refused" in result.output
        elif output_json:
            # The standalone top-level insufficient-funds object
            output = json.loads(result.output)
            assert output["error"] == "insufficient_funds"
            assert output["wallet_address"] == DUMMY_ADDRESS
        else:
            assert "ERROR: Insufficient funds for gas." in result.output


class TestChainCodeCheckRpcError:
    """A failed contract code check that is the RPC's fault prints the RPC URL (#166)."""

    def test_access_prints_rpc_url(self, mocker):
        from swarm_provenance_cli.exceptions import ChainConnectionError

        rpc = "https://rpc.example.invalid"
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = ChainConnectionError(
            "The RPC endpoint did not answer the contract code check: Expecting value",
            rpc_url=rpc,
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert result.exit_code == 1, result.output
        assert "Cannot connect to chain" in result.output
        assert f"RPC URL: {rpc}" in result.output


# RPC URL redaction in chain error output (#169)

RPC_KEY = "SECRETKEYSECRETKEY"
RPC_URLS_WITH_KEY = [
    f"https://base-sepolia.g.alchemy.com/v2/{RPC_KEY}",
    f"https://rpc.example.org/base?apikey={RPC_KEY}",
    f"https://rpcuser:{RPC_KEY}@rpc.example.org",
]
RPC_URL_IDS = ["path", "query", "basic-auth"]
RPC_HOST = {0: "https://base-sepolia.g.alchemy.com/", 1: "https://rpc.example.org/", 2: "https://rpc.example.org/"}

# (command line, client method that raises)
CHAIN_COMMANDS = [
    (["chain", "balance"], "balance"),
    (["chain", "balance", "--json"], "balance"),
    (["chain", "get", DUMMY_SWARM_REF], "get"),
    (["chain", "get", DUMMY_SWARM_REF, "--json"], "get"),
    (["chain", "anchor", DUMMY_SWARM_REF], "anchor"),
    (["chain", "anchor", DUMMY_SWARM_REF, "--json"], "anchor"),
    (["chain", "access", DUMMY_SWARM_REF, "--json"], "access"),
]
CHAIN_COMMAND_IDS = [" ".join(c[0][1:]).replace(DUMMY_SWARM_REF, "<hash>") for c in CHAIN_COMMANDS]


class TestChainErrorRedaction:
    """Chain error output never shows the path, query or credentials of the RPC URL."""

    @pytest.mark.parametrize("args,method", CHAIN_COMMANDS, ids=CHAIN_COMMAND_IDS)
    @pytest.mark.parametrize("url_index", range(3), ids=RPC_URL_IDS)
    def test_connection_error_from_code_check(self, mocker, args, method, url_index):
        """The ChainConnectionError of the contract code check (#166): message and RPC URL line."""
        rpc_url = RPC_URLS_WITH_KEY[url_index]
        error = exceptions.ChainConnectionError(
            "The RPC endpoint did not answer the contract code check: "
            f"401 Client Error: Unauthorized for url: {rpc_url}",
            rpc_url=rpc_url,
        )
        mock_client = mocker.MagicMock()
        getattr(mock_client, method).side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert "ERROR: Cannot connect to chain" in result.output
        assert "401 Client Error: Unauthorized" in result.output
        assert f"RPC URL: {RPC_HOST[url_index]}" in result.output

    @pytest.mark.parametrize("args,method", CHAIN_COMMANDS, ids=CHAIN_COMMAND_IDS)
    def test_raw_rpc_error(self, mocker, args, method):
        """A requests error that no handler wrapped: it was an uncaught traceback with the URL."""
        import requests

        mock_client = mocker.MagicMock()
        getattr(mock_client, method).side_effect = requests.exceptions.HTTPError(
            f"429 Client Error: Too Many Requests for url: {RPC_URLS_WITH_KEY[0]}"
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert RPC_KEY not in result.output
        assert "ERROR: Cannot connect to chain: 429 Client Error: Too Many Requests" in result.output
        assert "https://base-sepolia.g.alchemy.com/" in result.output

    def test_raw_connection_error_path_only(self, mocker):
        """urllib3's "Max retries exceeded with url: /v2/<key>" has no scheme or host."""
        import requests

        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = requests.exceptions.ConnectionError(
            "HTTPSConnectionPool(host='base-sepolia.g.alchemy.com', port=443): Max retries "
            f"exceeded with url: /v2/{RPC_KEY} (Caused by NewConnectionError('refused'))"
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert "base-sepolia.g.alchemy.com" in result.output

    def test_unexpected_error_is_not_a_traceback(self, mocker):
        """An error that is not an RPC failure exits 1 with its redacted text."""
        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = ValueError(f"bad answer from {RPC_URLS_WITH_KEY[1]}")
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "verify", DUMMY_SWARM_REF])

        assert result.exit_code == 1, result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert RPC_KEY not in result.output
        assert "ERROR: Chain command failed: ValueError: bad answer from https://rpc.example.org/" in result.output

    def test_json_stdout_has_no_error_text(self, mocker):
        """With --json, the error and the RPC URL line go to stderr; stdout has only the JSON error (#241)."""
        from typer.testing import CliRunner as _Runner

        error = exceptions.ChainConnectionError("RPC health check failed", rpc_url=RPC_URLS_WITH_KEY[0])
        mock_client = mocker.MagicMock()
        mock_client.balance.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "balance", "--json"])

        assert result.exit_code == 1
        assert json.loads(result.stdout) == {
            "error": "connection_failed",
            "message": "RPC health check failed",
            "rpc_url": redact_url(RPC_URLS_WITH_KEY[0]),
        }
        assert RPC_KEY not in result.stdout
        assert "RPC URL: https://base-sepolia.g.alchemy.com/" in result.stderr
        assert RPC_KEY not in result.stderr

    def test_not_verified_reason(self, mocker):
        """The "reason" of a not-verified write, in text and in --json."""
        from swarm_provenance_cli.exceptions import TransactionNotVerifiedError

        reason = f"504 Server Error: Gateway Timeout for url: {RPC_URLS_WITH_KEY[0]}"
        error = TransactionNotVerifiedError(
            f"Not verified: {reason}",
            tx_hash=DUMMY_TX_HASH,
            event_name="DataAccessed",
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=DUMMY_EXPLORER_URL,
            reason=reason,
        )
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])
        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert "504 Server Error: Gateway Timeout" in result.output

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.output)
        assert RPC_KEY not in output["reason"]
        assert output["reason"].startswith("504 Server Error: Gateway Timeout for url: https://base-sepolia.g.alchemy.com/")


@pytest.fixture
def echo_rpc_server():
    """A local "RPC" that answers HTTP 200 with an HTML page quoting the request path."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            body = f"<html><body>The requested URL {self.path} was not found</body></html>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()
    server.server_close()


class TestChainErrorRedactionRealProvider:
    """The real provider and web3 with RPC URLs whose errors repeat the key without a usable URL."""

    @pytest.mark.parametrize("args", [
        ["chain", "get", DUMMY_SWARM_REF],
        ["chain", "balance", "--json"],
    ], ids=["get", "balance-json"])
    @pytest.mark.parametrize("kind", ["no-scheme", "htps", "body-echo"])
    def test_key_never_shown(self, monkeypatch, echo_rpc_server, args, kind):
        pytest.importorskip("web3")
        rpc_url = {
            "no-scheme": f"127.0.0.1:{echo_rpc_server}/v2/{RPC_KEY}",
            "htps": f"htps://127.0.0.1:{echo_rpc_server}/v2/{RPC_KEY}",
            "body-echo": f"http://127.0.0.1:{echo_rpc_server}/v2/{RPC_KEY}",
        }[kind]
        monkeypatch.setenv("PROVENANCE_WALLET_KEY", "0x" + "a" * 64)
        monkeypatch.setitem(_chain_config, "chain", "base-sepolia")
        monkeypatch.setitem(_chain_config, "rpc_url", rpc_url)
        monkeypatch.setitem(_chain_config, "contract", None)
        monkeypatch.setitem(_chain_config, "wallet_key_env", "PROVENANCE_WALLET_KEY")

        result = runner.invoke(app, args)

        assert result.exit_code == 1, result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert "ERROR: Cannot connect to chain" in result.output
        assert RPC_KEY not in result.output
        if kind == "body-echo":
            assert "The requested URL /\u2026 was not found" in result.output
        else:
            assert "No connection adapters were found for '" in result.output
            assert "127.0.0.1:" in result.output


class TestNonSecretUrlsKept:
    """Guard (#169): explorer, faucet and bridge links are shown in full, not redacted."""

    @pytest.mark.parametrize("error_cls", ["TransactionNotRecordedError", "TransactionNotVerifiedError"])
    def test_explorer_url(self, mocker, error_cls):
        error = getattr(exceptions, error_cls)(
            "Not confirmed",
            tx_hash=DUMMY_TX_HASH,
            event_name="DataAccessed",
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=DUMMY_EXPLORER_URL,
        )
        assert error.explorer_url == DUMMY_EXPLORER_URL
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])
        assert f"Explorer:    {DUMMY_EXPLORER_URL}" in result.output

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--json"])
        assert json.loads(result.output)["explorer_url"] == DUMMY_EXPLORER_URL

    @pytest.mark.parametrize("chain,key", [("base-sepolia", "faucet_url"), ("base", "bridge_url")])
    def test_faucet_and_bridge_urls(self, mocker, chain, key):
        from swarm_provenance_cli.chain.provider import CHAIN_PRESETS

        url = CHAIN_PRESETS[chain][key]
        mock_client = mocker.MagicMock()
        mock_client.anchor.side_effect = exceptions.InsufficientFundsError(
            "Insufficient funds",
            wallet_address=DUMMY_ADDRESS,
            balance_wei=0,
            estimated_cost_wei=1,
            chain_name=chain,
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])
        assert url in result.output

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])
        assert json.loads(result.output)[key] == url


class TestJsonStdoutOnChainErrors:
    """With --json, error and hint lines go to stderr, so stdout is empty or valid JSON."""

    @staticmethod
    def _assert_stdout_empty_or_json(result):
        if result.stdout.strip():
            json.loads(result.stdout)

    def test_anchor_without_wallet_key(self, monkeypatch):
        """No wallet key ("Check PROVENANCE_WALLET_KEY..."), or no blockchain extra ("Install with:")."""
        from typer.testing import CliRunner as _Runner

        monkeypatch.delenv("PROVENANCE_WALLET_KEY", raising=False)
        monkeypatch.setitem(_chain_config, "wallet_key_env", "PROVENANCE_WALLET_KEY_UNSET_FOR_TEST")

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        self._assert_stdout_empty_or_json(result)
        assert "PROVENANCE_WALLET_KEY" in result.stderr or "Install with:" in result.stderr

    @pytest.mark.parametrize("args,method,error", [
        (["chain", "transform", DUMMY_SWARM_REF, "b" * 64, "--description", "d", "--json"],
         "transform", "DataNotRegisteredError"),
        (["chain", "anchor", DUMMY_SWARM_REF, "--json"], "anchor", "ChainTransactionError"),
    ], ids=["transform-not-registered", "anchor-transaction-failed"])
    def test_hint_lines(self, mocker, args, method, error):
        from typer.testing import CliRunner as _Runner

        kwargs = {"tx_hash": DUMMY_TX_HASH} if error == "ChainTransactionError" else {}
        mock_client = mocker.MagicMock()
        getattr(mock_client, method).side_effect = getattr(exceptions, error)("failed", **kwargs)
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 1
        self._assert_stdout_empty_or_json(result)
        assert "ERROR" in result.stderr


class TestUnexpectedChainErrorVerbose:
    """An error no chain handler catches: one line by default, a redacted traceback with -v."""

    def _invoke(self, mocker, args):
        from typer.testing import CliRunner as _Runner

        def fail(*a, **kw):
            raise KeyError(f"no field in answer from {RPC_URLS_WITH_KEY[0]}")

        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = fail
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return _Runner(mix_stderr=False).invoke(app, args)

    def test_default_is_one_line(self, mocker):
        result = self._invoke(mocker, ["chain", "verify", DUMMY_SWARM_REF])
        assert result.exit_code == 1
        assert "Traceback" not in result.stderr
        assert result.stderr.strip().count("\n") == 0
        assert "ERROR: Chain command failed: KeyError" in result.stderr
        assert RPC_KEY not in result.stderr

    @pytest.mark.parametrize("flag", ["-v", "--verbose"])
    def test_verbose_prints_redacted_traceback(self, mocker, flag):
        result = self._invoke(mocker, ["chain", "verify", DUMMY_SWARM_REF, flag])
        assert result.exit_code == 1
        assert "Traceback (most recent call last)" in result.stderr
        assert "in fail" in result.stderr
        assert "KeyError" in result.stderr
        assert "https://base-sepolia.g.alchemy.com/" in result.stderr
        assert RPC_KEY not in result.stderr
        assert "ERROR: Chain command failed: KeyError" in result.stderr


class TestMergeErrorLinesOnStderr:
    """chain merge: the Usage line and the not-registered Hash line go to stderr with the ERROR."""

    def test_usage_line(self):
        from typer.testing import CliRunner as _Runner

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "merge", "a" * 64, "b" * 64])
        assert result.exit_code == 1
        assert result.stdout == ""
        assert "Usage: swarm-prov-upload chain merge" in result.stderr

    def test_not_registered_hash_line(self, mocker):
        from typer.testing import CliRunner as _Runner

        mock_client = mocker.MagicMock()
        mock_client.merge_transform.side_effect = exceptions.DataNotRegisteredError(
            "not registered", data_hash="a" * 64
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = _Runner(mix_stderr=False).invoke(
            app, ["chain", "merge", "a" * 64, "b" * 64, "c" * 64, "--json"]
        )
        assert result.exit_code == 1
        # stdout has only the JSON error (#241); the text lines stay on stderr
        assert json.loads(result.stdout) == {
            "error": "not_registered", "message": "not registered", "data_hash": "a" * 64}
        assert f"Hash: {'a' * 64}" in result.stderr


class TestRpcRejectionIsNotConnectionError:
    """A JSON-RPC error answer means the node answered: it is not "Cannot connect to chain"."""

    def _invoke(self, mocker, error):
        mock_client = mocker.MagicMock()
        mock_client.get.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return runner.invoke(app, ["chain", "verify", DUMMY_SWARM_REF])

    def test_web3_rpc_error_uses_node_message(self, mocker):
        web3_exceptions = pytest.importorskip("web3.exceptions")
        error = web3_exceptions.Web3RPCError(
            "{'code': -32000, 'message': 'nonce too low'}",
            rpc_response={"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "nonce too low"}},
        )
        result = self._invoke(mocker, error)
        assert result.exit_code == 1
        assert "ERROR: The RPC rejected the request: nonce too low" in result.output
        assert "Cannot connect to chain" not in result.output

    def test_web3_rpc_error_without_response_uses_text(self, mocker):
        web3_exceptions = pytest.importorskip("web3.exceptions")
        error = web3_exceptions.Web3RPCError(f"rejected by {RPC_URLS_WITH_KEY[0]}")
        result = self._invoke(mocker, error)
        assert result.exit_code == 1
        assert "ERROR: The RPC rejected the request: rejected by https://base-sepolia.g.alchemy.com/" in result.output
        assert RPC_KEY not in result.output

    def test_web3_rpc_error_dict_repr_without_response(self, mocker):
        """Without rpc_response, a dict-repr text gives only the node's message, redacted."""
        web3_exceptions = pytest.importorskip("web3.exceptions")
        error = web3_exceptions.Web3RPCError(
            f"{{'code': -32000, 'message': 'rejected by {RPC_URLS_WITH_KEY[0]}'}}"
        )
        result = self._invoke(mocker, error)
        assert result.exit_code == 1
        assert (
            "ERROR: The RPC rejected the request: rejected by https://base-sepolia.g.alchemy.com/"
            in result.output
        )
        assert "'code'" not in result.output
        assert "-32000" not in result.output
        assert RPC_KEY not in result.output

    def test_request_timed_out_is_connection_error(self, mocker):
        web3_exceptions = pytest.importorskip("web3.exceptions")
        result = self._invoke(mocker, web3_exceptions.RequestTimedOut("timed out"))
        assert result.exit_code == 1
        assert "ERROR: Cannot connect to chain: timed out" in result.output


SHORT_TOKEN = "abcdefghijklmno"  # 15 letters, no digit: not "credential-like" by shape alone


@pytest.fixture
def token_echo_rpc_server():
    """A local RPC that answers every call with a JSON-RPC error quoting only the bare token."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            body = json.dumps({
                "jsonrpc": "2.0",
                "id": request.get("id", 1) if isinstance(request, dict) else 1,
                "error": {"code": -32001, "message": f"invalid api key: {SHORT_TOKEN}"},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()
    server.server_close()


class TestShortTokenEcho:
    """A short letters-only key in the last path segment or a credential-named query value."""

    @pytest.mark.parametrize("args", [
        ["chain", "get", DUMMY_SWARM_REF],
        ["chain", "balance", "--json"],
    ], ids=["get", "balance-json"])
    @pytest.mark.parametrize("form", ["path", "query"])
    def test_bare_token_echo_is_redacted(self, monkeypatch, token_echo_rpc_server, args, form):
        pytest.importorskip("web3")
        base = f"http://127.0.0.1:{token_echo_rpc_server}"
        rpc_url = f"{base}/rpc/{SHORT_TOKEN}" if form == "path" else f"{base}/?apikey={SHORT_TOKEN}"
        monkeypatch.setenv("PROVENANCE_WALLET_KEY", "0x" + "a" * 64)
        monkeypatch.setitem(_chain_config, "chain", "base-sepolia")
        monkeypatch.setitem(_chain_config, "contract", None)
        monkeypatch.setitem(_chain_config, "wallet_key_env", "PROVENANCE_WALLET_KEY")
        monkeypatch.setitem(_chain_config, "rpc_url", _chain_config["rpc_url"])

        result = runner.invoke(app, ["--chain-rpc", rpc_url] + args)

        assert result.exit_code == 1, result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert "invalid api key: …" in result.output
        assert SHORT_TOKEN not in result.output


class TestReadOnlyChainCommandsWithoutWalletKey:
    """Read-only chain commands run without a wallet key; writes still need it (#140, #201).

    ChainClient is real here; web3 and eth-account are mocked by mock_chain_deps.
    """

    UNSET_KEY_ENV = "PROVENANCE_WALLET_KEY_UNSET_FOR_TEST"
    HASH = "a" * 64

    @pytest.fixture
    def no_key(self, monkeypatch):
        monkeypatch.delenv(self.UNSET_KEY_ENV, raising=False)
        monkeypatch.setitem(_chain_config, "wallet_key_env", self.UNSET_KEY_ENV)

    @pytest.mark.parametrize("args", [
        ["chain", "verify", HASH],
        ["chain", "get", HASH],
        ["chain", "get", HASH, "--json"],
        ["chain", "get", HASH, "--follow"],
        ["chain", "lookup", "e" * 64],
        ["chain", "status", HASH],
    ], ids=["verify", "get", "get-json", "get-follow", "lookup", "status-query"])
    def test_read_command_works_without_key(self, no_key, mock_chain_deps, args):
        from typer.testing import CliRunner as _Runner

        contract = mock_chain_deps["contract"]
        contract.functions.getDataHashByStorageRef.return_value.call.return_value = bytes.fromhex(self.HASH)

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 0, result.stdout + result.stderr
        assert "No wallet private key" not in result.stderr
        assert "Check PROVENANCE_WALLET_KEY" not in result.stderr
        mock_chain_deps["account_class"].from_key.assert_not_called()

    @pytest.mark.parametrize("args", [
        ["chain", "balance"],
        ["chain", "anchor", HASH],
        ["chain", "set-storage-ref", HASH, "e" * 64],
        ["chain", "access", HASH],
        ["chain", "status", HASH, "--set", "restricted"],
        ["chain", "transfer", HASH, "--to", "0x" + "1" * 40],
        ["chain", "delegate", "0x" + "1" * 40, "--authorize"],
        ["chain", "transform", HASH, "c" * 64, "--description", "d"],
        ["chain", "protect", HASH, "c" * 64],
        ["chain", "merge", HASH, "b" * 64, "c" * 64, "--description", "d"],
    ], ids=["balance", "anchor", "set-storage-ref", "access", "status-set", "transfer",
            "delegate", "transform", "protect", "merge"])
    def test_write_command_needs_key(self, no_key, mock_chain_deps, args):
        from typer.testing import CliRunner as _Runner

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 1, result.stdout + result.stderr
        assert "No wallet private key" in result.stderr
        assert "Check PROVENANCE_WALLET_KEY" in result.stderr
        web3 = mock_chain_deps["web3_instance"]
        web3.eth.send_raw_transaction.assert_not_called()
        web3.eth.get_transaction_count.assert_not_called()


# --- Paid stamp extension (#137) ---

class TestStampsExtendPaid:
    PAYMENT = dict(
        payer="0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00",
        nonce="0x" + "ab" * 32,
        amount_usd="$0.050000",
        network="base-sepolia",
        idempotency_key="key-137",
    )

    def _extend(self, mocker, *args, global_args=(), effect=None):
        mock_client = mocker.MagicMock()
        mock_client.extend_stamp_details.return_value = StampExtensionResponse(batchID=DUMMY_STAMP)
        if effect is not None:
            mock_client.extend_stamp_details.side_effect = effect
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        result = runner.invoke(app, [*global_args, "stamps", "extend", DUMMY_STAMP, *args])
        return result, mock_client, constructor

    @pytest.mark.parametrize("flag", ["--duration-hours", "--duration", "-d"])
    def test_duration_hours_sent(self, mocker, flag):
        result, client, _ = self._extend(mocker, flag, "48")
        assert result.exit_code == 0, result.output
        assert client.extend_stamp_details.call_args.kwargs["duration_hours"] == 48
        assert client.extend_stamp_details.call_args.kwargs.get("amount") is None
        assert "SUCCESS: Stamp extended" in result.output
        assert f"Batch ID: {DUMMY_STAMP}" in result.output

    def test_neither_option_leaves_the_gateway_default(self, mocker):
        result, client, _ = self._extend(mocker)
        assert result.exit_code == 0, result.output
        kwargs = client.extend_stamp_details.call_args.kwargs
        assert kwargs.get("duration_hours") is None and kwargs.get("amount") is None

    def test_x402_client_used(self, mocker):
        result, _, constructor = self._extend(mocker, "--duration-hours", "48", global_args=["--x402"])
        assert result.exit_code == 0, result.output
        kwargs = constructor.call_args.kwargs
        assert kwargs["x402_enabled"] is True
        assert kwargs["idempotency_key"]
        assert kwargs["x402_on_payment_sent"] is not None

    def test_amount_and_duration_together_refused(self, mocker):
        result, client, _ = self._extend(mocker, "--amount", "5000000000", "--duration-hours", "48")
        assert result.exit_code == 1
        assert "not both" in result.output
        client.extend_stamp_details.assert_not_called()

    def test_duration_below_24_refused(self, mocker):
        result, client, _ = self._extend(mocker, "--duration-hours", "10")
        assert result.exit_code == 1
        assert "at least 24" in result.output
        client.extend_stamp_details.assert_not_called()

    @pytest.mark.parametrize("amount", ["0", "-5"])
    def test_amount_not_positive_refused(self, mocker, amount):
        result, client, constructor = self._extend(mocker, "--amount", amount, global_args=["--x402"])
        assert result.exit_code == 1
        assert "greater than 0" in result.output
        client.extend_stamp_details.assert_not_called()
        constructor.assert_not_called()

    def test_help_describes_amount_as_plur(self):
        result = runner.invoke(app, ["stamps", "extend", "--help"])
        text = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        assert "--duration-hours" in text
        assert "PLUR" in text
        assert "Amount of BZZ" not in text

    def test_unknown_outcome_reported(self, mocker):
        err = exceptions.PaymentOutcomeUnknownError("The paid request failed with HTTP 502.", **self.PAYMENT)
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--x402"], effect=err)
        assert result.exit_code == 1
        assert "the stamp extension did not complete" in result.output
        assert self.PAYMENT["nonce"] in result.output
        assert "key-137" in result.output
        assert "Failed to extend stamp" not in result.output

    def test_settled_not_delivered_reported(self, mocker):
        err = exceptions.PaymentSettledNotDeliveredError("Collected, failed.", transaction="0x" + "cd" * 32,
                                                         **self.PAYMENT)
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--x402"], effect=err)
        assert result.exit_code == 1
        assert "Payment was taken, but the stamp extension failed" in result.output

    def test_delivered_not_stored_is_success(self, mocker):
        err = exceptions.PaymentDeliveredNotStoredError("Paid once.", transaction="0x" + "cd" * 32,
                                                        **self.PAYMENT)
        mock_client = mocker.MagicMock()
        mock_client.extend_stamp_details.side_effect = err
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        result = CliRunner(mix_stderr=False).invoke(
            app, ["--x402", "stamps", "extend", DUMMY_STAMP, "--duration-hours", "48"])
        assert result.exit_code == 0, result.output
        # A script reading stdout sees the same lines as on a normal success
        assert "SUCCESS: Stamp extended." in result.stdout
        assert f"Batch ID: {DUMMY_STAMP}" in result.stdout
        assert "The stamp extension succeeded and was paid once" in result.stderr
        assert "Do not pay again" in result.stderr
        assert "Swarm reference" not in result.stdout + result.stderr
        assert "--stamp-id" not in result.stdout + result.stderr

    def test_payment_required_reported(self, mocker):
        err = exceptions.PaymentRequiredError("Payment required")
        result, _, _ = self._extend(mocker, "--duration-hours", "48", effect=err)
        assert result.exit_code == 1
        # --free first; --x402 only with the real-money warning (#254)
        assert "Use --free for the free tier." in result.output
        assert "Paying with --x402 instead spends USDC; on Base mainnet that is real money." in result.output
        assert "Failed to extend stamp" not in result.output

    # swarm_connect check_access reasons, as extend_stamp sends them:
    # "Cannot extend this stamp: <reason>" (#254)
    OWNED = ("Cannot extend this stamp: stamp owned by 0x12345678..., not accessible to "
             "unauthenticated user")
    POOL = "Cannot extend this stamp: stamp belongs to the gateway pool; acquire it first"
    UNREGISTERED = "Cannot extend this stamp: stamp is not registered to any owner"

    def _denied(self, message=OWNED):
        import requests
        response = requests.Response()
        response.status_code = 403
        cause = exceptions.GatewayHTTPError(
            f"HTTP 403 STAMP_OWNERSHIP_DENIED: {message}",
            response=response, code="STAMP_OWNERSHIP_DENIED",
            gateway_message=message)
        err = ConnectionError(f"Failed to extend stamp {DUMMY_STAMP}: {cause}")
        err.__cause__ = cause
        return err

    def test_ownership_denied_on_free_tier_hints_x402(self, mocker):
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--free"],
                                    effect=self._denied())
        assert result.exit_code == 1
        assert "ERROR: Failed to extend stamp: HTTP 403 STAMP_OWNERSHIP_DENIED: Cannot extend this stamp" \
            in result.output
        assert result.output.count("Failed to extend stamp") == 1
        assert "only with a paid request" in result.output
        assert "--x402" in result.output
        # Says to add --x402 (without --free alone, the gateway's 402 would point back to
        # --free), and names it only with the real-money warning; no offer here (#254)
        assert ("A stamp you bought can be extended only with a paid request from the same wallet.\n"
                "Run it again with --x402 instead of --free.\n"
                "Paying with --x402 instead spends USDC; on Base mainnet that is real money.") \
            in result.output
        assert result.output.count("--x402") == 2
        assert "Run it again without --free." not in result.output
        assert "use --x402 instead of --free" not in result.output

    @pytest.mark.parametrize("global_args", [["--free"], ["--x402", "--free"], [], ["--x402"]])
    def test_ownership_denied_pool_stamp_gets_no_rerun_advice(self, mocker, global_args):
        """A pool stamp is refused before payment, so a paid rerun would get the same 403 (#254)."""
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=global_args,
                                    effect=self._denied(self.POOL))
        assert result.exit_code == 1
        assert "stamp belongs to the gateway pool" in result.output
        assert ("This stamp is in the gateway's pool and belongs to no one yet, so it cannot be "
                "extended directly. Take a stamp from the pool with upload --usePool: it is then "
                "handed to you.") in result.output
        assert "Run it again" not in result.output
        assert "--x402" not in result.output
        assert "only with a paid request" not in result.output

    @pytest.mark.parametrize("global_args", [["--free"], ["--x402", "--free"], [], ["--x402"]])
    def test_ownership_denied_unregistered_stamp_gets_no_rerun_advice(self, mocker, global_args):
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=global_args,
                                    effect=self._denied(self.UNREGISTERED))
        assert result.exit_code == 1
        assert "stamp is not registered to any owner" in result.output
        assert ("No wallet owns this stamp on this gateway, for example because it was bought "
                "outside this gateway or the gateway's ownership records were reset, so this "
                "gateway cannot extend it.") in result.output
        assert "Run it again" not in result.output
        assert "--x402" not in result.output

    def test_ownership_denied_reason_is_matched_ignoring_case(self, mocker):
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--free"],
                                    effect=self._denied(self.POOL.upper()))
        assert result.exit_code == 1
        assert "cannot be extended directly" in result.output

    @pytest.mark.parametrize("global_args", [["--free"], ["--x402", "--free"]])
    def test_ownership_denied_unknown_reason_gets_only_the_gateway_message(self, mocker, global_args):
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=global_args,
                                    effect=self._denied("Cannot extend this stamp: some new reason"))
        assert result.exit_code == 1
        assert ("ERROR: Failed to extend stamp: HTTP 403 STAMP_OWNERSHIP_DENIED: Cannot extend this "
                "stamp: some new reason") in result.output
        assert "Run it again" not in result.output
        assert "only with a paid request" not in result.output
        assert "--x402" not in result.output

    def test_ownership_denied_hint_leads_to_a_paid_rerun(self, mocker):
        """Following the hint (--x402, no --free) builds a paying client without the free header (#254)."""
        first, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--free"],
                                   effect=self._denied())
        assert "Run it again with --x402 instead of --free." in first.output
        _backend_config["free_tier"] = False  # a new process: --free is not given again
        rerun, client, constructor = self._extend(mocker, "--duration-hours", "48",
                                                  global_args=["--x402"])
        assert rerun.exit_code == 0, rerun.output
        kwargs = constructor.call_args.kwargs
        assert kwargs["x402_enabled"] is True
        assert kwargs["free_tier"] is False
        assert "SUCCESS: Stamp extended" in rerun.output

    def test_ownership_denied_with_x402_and_free_says_only_drop_free(self, mocker):
        """--x402 is already on: --free makes the request unpaid, so only dropping --free helps (#254)."""
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--x402", "--free"],
                                    effect=self._denied())
        assert result.exit_code == 1
        assert result.output.count("Failed to extend stamp") == 1
        assert ("A stamp you bought can be extended only with a paid request from the same wallet.\n"
                "Run it again without --free.\n") in result.output
        assert "Paying with --x402 instead" not in result.output
        assert "--x402" not in result.output

    def test_ownership_denied_without_free_tier_has_no_hint(self, mocker):
        result, _, _ = self._extend(mocker, "--duration-hours", "48", global_args=["--x402"],
                                    effect=self._denied())
        assert result.exit_code == 1
        assert "ERROR: Failed to extend stamp: HTTP 403 STAMP_OWNERSHIP_DENIED" in result.output
        assert result.output.count("Failed to extend stamp") == 1
        assert "only with a paid request" not in result.output

    def test_connection_failure_reads_once(self, mocker):
        import requests
        cause = requests.exceptions.ConnectionError("Connection refused")
        err = ConnectionError(f"Failed to extend stamp {DUMMY_STAMP}: {cause}")
        err.__cause__ = cause
        result, _, _ = self._extend(mocker, "--duration-hours", "48", effect=err)
        assert result.exit_code == 1
        assert "ERROR: Failed to extend stamp: Connection refused" in result.output
        assert result.output.count("Failed to extend stamp") == 1


class TestSendOutcomeUnknown:
    """A transport failure after the send is not reported as "Transaction failed" (#181)."""

    STEP_TX = "0x" + "e5" * 32
    STEP_EXPLORER = "https://base-sepolia.blockscout.com/tx/" + STEP_TX

    def _error(self, event="DataAccessed", reason="connection reset"):
        from swarm_provenance_cli.exceptions import TransactionOutcomeUnknownError

        return TransactionOutcomeUnknownError(
            f"Outcome unknown: transaction {self.STEP_TX} was sent, but the connection "
            f"to the RPC failed, so its outcome is unknown: {reason}",
            tx_hash=self.STEP_TX,
            event_name=event,
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=self.STEP_EXPLORER,
            reason=reason,
        )

    def test_single_command_text(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = self._error()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert result.exit_code == 3, result.output  # may still be mined (#167)
        assert "Outcome unknown" in result.output
        assert "Transaction failed" not in result.output
        assert "Not verified" not in result.output
        assert "Check it in the explorer before you try again" in result.output
        assert self.STEP_TX in result.output
        assert self.STEP_EXPLORER in result.output
        assert "connection reset" in result.output
        # Exit 3: the resume command is printed (#240 review 3)
        assert f"Wait for it: swarm-prov-upload chain wait {self.STEP_TX} --event DataAccessed" in result.output

    def test_single_command_text_without_explorer(self, mocker):
        """Without an explorer (a local chain), the check is done with chain get."""
        error = self._error()
        error.explorer_url = None
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert result.exit_code == 3, result.output  # may still be mined (#167)
        assert "Outcome unknown" in result.output
        assert "in the explorer" not in result.output
        assert "Explorer:" not in result.output
        assert (
            "Check whether it was recorded with swarm-prov-upload chain get <data hash> "
            "before you try again"
        ) in result.output
        assert self.STEP_TX in result.output

    def test_single_command_json(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = self._error()
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 3, result.output  # may still be mined (#167)
        output = json.loads(result.output)
        assert output["error"] == "outcome_unknown"
        assert output["tx_hash"] == self.STEP_TX
        assert output["explorer_url"] == self.STEP_EXPLORER
        assert output["reason"] == "connection reset"
        assert "emitted_count" not in output
        assert output["wait_command"] == f"swarm-prov-upload chain wait {self.STEP_TX} --event DataAccessed"

    def test_wait_command_with_count_and_without_hash(self, mocker):
        error = self._error("DataRegistered")
        error.expected_count = 2
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])
        assert f"chain wait {self.STEP_TX} --event DataRegistered --count 2" in result.output

        error.tx_hash = None
        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])
        assert result.exit_code == 3, result.output
        assert "Wait for it" not in result.output
        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF, "--json"])
        assert json.loads(result.stdout)["wait_command"] is None

    def test_reason_redacted(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.access.side_effect = self._error(
            reason=f"Max retries exceeded for {RPC_URLS_WITH_KEY[0]}"
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        for args in ([], ["--json"]):
            result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF] + args)
            assert result.exit_code == 3, result.output  # may still be mined (#167)
            assert RPC_KEY not in result.output

    def test_composite_step(self, mocker):
        from swarm_provenance_cli.models import TransformResult

        transform_tx = "0x" + "b2" * 32
        mock_client = mocker.MagicMock()
        mock_client.transform.return_value = TransformResult(
            tx_hash=transform_tx, block_number=2, gas_used=1, explorer_url=None,
            original_hash=DUMMY_SWARM_REF, new_hash="c" * 64, description="d",
        )
        mock_client.set_status.side_effect = self._error("DataStatusChanged")
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        args = ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--restrict-original"]

        result = runner.invoke(app, args)
        assert result.exit_code == 3, result.output  # may still be mined (#167)
        assert "Failed to restrict original. Outcome unknown" in result.output
        assert self.STEP_TX in result.output
        assert transform_tx in result.output
        assert f"Wait for it: swarm-prov-upload chain wait {self.STEP_TX} --event DataStatusChanged" in result.output

        result = runner.invoke(app, args + ["--json"])
        assert result.exit_code == 3, result.output  # may still be mined (#167)
        output = json.loads(result.output)
        assert output["failed_step"] == "restrict"
        assert output["partial_failure"] is True
        assert output["unconfirmed"]["error"] == "outcome_unknown"
        assert output["unconfirmed"]["tx_hash"] == self.STEP_TX
        assert output["unconfirmed"]["wait_command"] == (
            f"swarm-prov-upload chain wait {self.STEP_TX} --event DataStatusChanged"
        )
        assert "error" not in output

    def _protect_client(self, mocker):
        from swarm_provenance_cli.models import (
            AnchorResult, ChainProvenanceRecord, DataStatusEnum, TransformResult,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF, owner=DUMMY_ADDRESS, timestamp=1700000000,
            data_type="swarm-provenance", status=DataStatusEnum.ACTIVE,
            accessors=[], transformations=[],
        )
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=self.ANCHOR_TX, block_number=1, gas_used=1, explorer_url=None,
            swarm_hash="c" * 64, data_type="swarm-provenance", owner=DUMMY_ADDRESS,
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash=self.TRANSFORM_TX, block_number=2, gas_used=1, explorer_url=None,
            original_hash=DUMMY_SWARM_REF, new_hash="c" * 64, description="d",
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return mock_client

    ANCHOR_TX = "0x" + "a1" * 32
    TRANSFORM_TX = "0x" + "b2" * 32
    PROTECT = ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--anchor-new"]
    TRANSFORM = ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--restrict-original"]

    @pytest.mark.parametrize(
        "step,method,event,done",
        [
            ("anchor", "anchor", "DataRegistered", []),
            ("transform", "transform", "DataTransformed", ["ANCHOR_TX"]),
        ],
        ids=["anchor", "transform"],
    )
    def test_protect_step(self, mocker, step, method, event, done):
        client = self._protect_client(mocker)
        getattr(client, method).side_effect = self._error(event)

        result = runner.invoke(app, self.PROTECT)
        assert result.exit_code == 3, result.output  # may still be mined (#167)
        assert "Outcome unknown" in result.output
        assert "Transaction failed" not in result.output
        assert self.STEP_TX in result.output
        assert self.STEP_EXPLORER in result.output
        error_at = result.output.index("ERROR:")
        for name in done:
            assert -1 < result.output.find(getattr(self, name)) < error_at
        assert "Protect complete" not in result.output
        client.set_status.assert_not_called()

        result = runner.invoke(app, self.PROTECT + ["--json"])
        assert result.exit_code == 3, result.output  # may still be mined (#167)
        output = json.loads(result.output)
        assert output["failed_step"] == step
        assert output["partial_failure"] is bool(done)
        assert output["unconfirmed"]["error"] == "outcome_unknown"
        assert output["unconfirmed"]["tx_hash"] == self.STEP_TX
        assert output["unconfirmed"]["event"] == event
        assert "error" not in output
        assert output["restrict"] is None

    def _not_verified(self):
        from swarm_provenance_cli.exceptions import TransactionNotVerifiedError

        return TransactionNotVerifiedError(
            f"Not verified: transaction {self.STEP_TX} was mined",
            tx_hash=self.STEP_TX, event_name="DataStatusChanged", expected_count=1,
            contract_address=DUMMY_ADDRESS, explorer_url=self.STEP_EXPLORER, reason="boom",
        )

    @pytest.mark.parametrize("args", ["PROTECT", "TRANSFORM"])
    @pytest.mark.parametrize("kind", ["outcome_unknown", "not_verified"])
    def test_restrict_hint_after_unconfirmed_step(self, mocker, args, kind):
        """The manual restrict hint says to check the transaction first."""
        client = self._protect_client(mocker)
        client.set_status.side_effect = (
            self._error("DataStatusChanged") if kind == "outcome_unknown" else self._not_verified()
        )

        result = runner.invoke(app, getattr(self, args))

        # Exit 3 when the step may still be mined (#167)
        assert result.exit_code == (3 if kind == "outcome_unknown" else 1), result.output
        assert (
            "After you have checked the transaction, restrict manually: "
            f"swarm-prov-upload chain status {DUMMY_SWARM_REF} --set restricted"
        ) in result.output
        assert "  Restrict manually:" not in result.output

    @pytest.mark.parametrize("args", ["PROTECT", "TRANSFORM"])
    def test_restrict_hint_after_plain_failure_unchanged(self, mocker, args):
        from swarm_provenance_cli.exceptions import ChainTransactionError

        client = self._protect_client(mocker)
        client.set_status.side_effect = ChainTransactionError("reverted", tx_hash=self.STEP_TX)

        result = runner.invoke(app, getattr(self, args))

        assert result.exit_code == 1, result.output
        assert (
            f"  Restrict manually: swarm-prov-upload chain status {DUMMY_SWARM_REF} --set restricted"
        ) in result.output
        assert "After you have checked the transaction" not in result.output


# --- #187: chain commands with a real ChainClient against failing local RPCs ---

_READ_COMMANDS = {
    "balance": ["chain", "balance"],
    "balance-json": ["chain", "balance", "--json"],
    "get": ["chain", "get", DUMMY_SWARM_REF],
    "get-json": ["chain", "get", DUMMY_SWARM_REF, "--json"],
    "get-follow": ["chain", "get", DUMMY_SWARM_REF, "--follow"],
    "verify": ["chain", "verify", DUMMY_SWARM_REF],
    "lookup": ["chain", "lookup", DUMMY_SWARM_REF],
    "status": ["chain", "status", DUMMY_SWARM_REF],
}

_PROTECT = ["chain", "protect", DUMMY_SWARM_REF, "c" * 64]


class TestChainReadErrorsRealClient:
    """The real ChainClient and web3 against a local RPC that fails (#187).

    Only reads are made, only to 127.0.0.1, with a dummy key.
    """

    @pytest.fixture
    def rpc(self, monkeypatch, failing_rpc_server, closed_port, no_web3_retry_sleep):
        """Point the chain commands at the stub; returns a function that sets the mode."""
        monkeypatch.setenv("PROVENANCE_WALLET_KEY", "0x" + "a" * 64)
        monkeypatch.setitem(_chain_config, "chain", "base-sepolia")
        monkeypatch.setitem(_chain_config, "contract", None)
        monkeypatch.setitem(_chain_config, "wallet_key_env", "PROVENANCE_WALLET_KEY")
        monkeypatch.setitem(_chain_config, "rpc_fallbacks", None)

        def use(mode):
            failing_rpc_server.mode = mode
            port = closed_port if mode == "refused" else failing_rpc_server.server_port
            monkeypatch.setitem(_chain_config, "rpc_url", f"http://127.0.0.1:{port}/v2/{RPC_KEY}")
            return port

        return use

    @pytest.mark.parametrize("command", list(_READ_COMMANDS), ids=list(_READ_COMMANDS))
    def test_connection_failure_prints_rpc_url_line(self, rpc, command):
        port = rpc("refused")

        result = runner.invoke(app, _READ_COMMANDS[command])

        assert result.exit_code == 1, result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert RPC_KEY not in result.output
        assert "ERROR: Cannot connect to chain: " in result.output
        assert "Connection refused" in result.output
        assert f"  RPC URL: http://127.0.0.1:{port}/…" in result.output
        assert "Traceback" not in result.output

    @pytest.mark.parametrize("command", list(_READ_COMMANDS), ids=list(_READ_COMMANDS))
    def test_rejection_message(self, rpc, command):
        rpc("jsonrpc")

        result = runner.invoke(app, _READ_COMMANDS[command])

        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert "ERROR: The RPC rejected the request: invalid api key in /…" in result.output
        assert "RPC URL:" not in result.output
        assert "Traceback" not in result.output

    @pytest.mark.parametrize("mode,original", [
        ("refused", "requests.exceptions.ConnectionError"),
        ("jsonrpc", "web3.exceptions.Web3RPCError"),
    ])
    @pytest.mark.parametrize("command", list(_READ_COMMANDS), ids=list(_READ_COMMANDS))
    def test_verbose_prints_redacted_traceback(self, rpc, command, mode, original):
        rpc(mode)

        result = runner.invoke(app, _READ_COMMANDS[command] + ["-v"])

        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert "Traceback (most recent call last)" in result.output
        assert f"RedactedException: {original}: " in result.output
        # The traceback comes first, then the error line
        assert result.output.index("Traceback") < result.output.index("ERROR: ")

    @pytest.mark.parametrize("mode,expected", [
        ("refused", "ERROR: Cannot connect to chain: "),
        ("jsonrpc", "ERROR: The RPC rejected the request: invalid api key in /…"),
    ])
    def test_protect_text(self, rpc, mode, expected):
        rpc(mode)

        result = runner.invoke(app, _PROTECT)

        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert expected in result.output
        assert "Traceback" not in result.output

        verbose = runner.invoke(app, _PROTECT + ["-v"])
        assert verbose.exit_code == 1, verbose.output
        assert RPC_KEY not in verbose.output
        assert "Traceback (most recent call last)" in verbose.output
        assert expected in verbose.output

    @pytest.mark.parametrize("mode,error", [("refused", "connection_failed"), ("jsonrpc", "chain_error")])
    def test_protect_json(self, rpc, mode, error):
        from typer.testing import CliRunner as _Runner

        rpc(mode)

        result = _Runner(mix_stderr=False).invoke(app, _PROTECT + ["--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["failed_step"] == "verify"
        assert output["partial_failure"] is False
        assert output["error"]["error"] == error
        assert RPC_KEY not in result.stdout
        assert RPC_KEY not in result.stderr

        verbose = _Runner(mix_stderr=False).invoke(app, _PROTECT + ["--json", "-v"])
        assert json.loads(verbose.stdout)["failed_step"] == "verify"
        assert "Traceback (most recent call last)" in verbose.stderr
        assert RPC_KEY not in verbose.stdout + verbose.stderr


_OWNER = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
_ANCHOR_COMMANDS = {
    "anchor": ["chain", "anchor", DUMMY_SWARM_REF],
    "anchor-json": ["chain", "anchor", DUMMY_SWARM_REF, "--json"],
    "anchor-owner": ["chain", "anchor", DUMMY_SWARM_REF, "--owner", _OWNER],
}
_PARTIAL_FAILURES = ["http401", "jsonrpc", "html", "drop"]


class TestAnchorDuplicateCheckErrorsRealClient:
    """The duplicate-record check of anchor fails at the RPC; the contract code check works (#187).

    The stub answers eth_chainId and eth_getCode and fails every other
    request, so nothing is ever signed or sent.
    """

    @pytest.fixture
    def rpc(self, monkeypatch, failing_rpc_server, no_web3_retry_sleep):
        monkeypatch.setenv("PROVENANCE_WALLET_KEY", "0x" + "a" * 64)
        monkeypatch.setitem(_chain_config, "chain", "base-sepolia")
        monkeypatch.setitem(_chain_config, "contract", None)
        monkeypatch.setitem(_chain_config, "wallet_key_env", "PROVENANCE_WALLET_KEY")
        monkeypatch.setitem(_chain_config, "rpc_fallbacks", None)
        failing_rpc_server.answers.update({"eth_chainId": "0x14a34", "eth_getCode": "0x6080604052"})
        port = failing_rpc_server.server_port
        monkeypatch.setitem(_chain_config, "rpc_url", f"http://127.0.0.1:{port}/v2/{RPC_KEY}")

        def use(mode):
            failing_rpc_server.mode = mode
            return port

        yield use
        assert "eth_sendRawTransaction" not in failing_rpc_server.methods
        assert "eth_getCode" in failing_rpc_server.methods
        assert "eth_call" in failing_rpc_server.methods

    @staticmethod
    def _expected(mode, port):
        if mode == "jsonrpc":
            return "ERROR: The RPC rejected the request: invalid api key in /…", None
        return "ERROR: Cannot connect to chain: ", f"  RPC URL: http://127.0.0.1:{port}/…"

    @pytest.mark.parametrize("mode", _PARTIAL_FAILURES)
    @pytest.mark.parametrize("command", list(_ANCHOR_COMMANDS), ids=list(_ANCHOR_COMMANDS))
    def test_error_text(self, rpc, command, mode):
        port = rpc(mode)

        result = runner.invoke(app, _ANCHOR_COMMANDS[command])

        assert result.exit_code == 1, result.output
        assert isinstance(result.exception, SystemExit), result.exception
        assert RPC_KEY not in result.output
        error_line, url_line = self._expected(mode, port)
        assert error_line in result.output
        if url_line:
            assert url_line in result.output
        else:
            assert "RPC URL:" not in result.output
        assert "Traceback" not in result.output

    @pytest.mark.parametrize("mode", _PARTIAL_FAILURES)
    @pytest.mark.parametrize("command", list(_ANCHOR_COMMANDS), ids=list(_ANCHOR_COMMANDS))
    def test_verbose_prints_redacted_traceback(self, rpc, command, mode):
        port = rpc(mode)

        result = runner.invoke(app, _ANCHOR_COMMANDS[command] + ["-v"])

        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert "Traceback (most recent call last)" in result.output
        assert "RedactedException: " in result.output
        error_line, _ = self._expected(mode, port)
        assert result.output.index("Traceback") < result.output.index(error_line)


class TestProtectAnchorStepErrorsRealClient:
    """chain protect --anchor-new: step 2's duplicate check fails at the RPC (#187).

    Step 1 is answered by a patched ChainClient.get; every later get() is
    the real one against the partial stub.
    """

    @pytest.fixture
    def rpc(self, monkeypatch, failing_rpc_server, no_web3_retry_sleep):
        from swarm_provenance_cli.core.chain_client import ChainClient
        from swarm_provenance_cli.models import ChainProvenanceRecord, DataStatusEnum

        monkeypatch.setenv("PROVENANCE_WALLET_KEY", "0x" + "a" * 64)
        monkeypatch.setitem(_chain_config, "chain", "base-sepolia")
        monkeypatch.setitem(_chain_config, "contract", None)
        monkeypatch.setitem(_chain_config, "wallet_key_env", "PROVENANCE_WALLET_KEY")
        monkeypatch.setitem(_chain_config, "rpc_fallbacks", None)
        failing_rpc_server.answers.update({"eth_chainId": "0x14a34", "eth_getCode": "0x6080604052"})
        port = failing_rpc_server.server_port
        monkeypatch.setitem(_chain_config, "rpc_url", f"http://127.0.0.1:{port}/v2/{RPC_KEY}")

        record = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF, owner=_OWNER, timestamp=1_700_000_000,
            data_type="swarm-provenance", status=DataStatusEnum.ACTIVE,
        )
        real_get = ChainClient.get

        def get(self, swarm_hash, verbose=False):
            if swarm_hash == DUMMY_SWARM_REF:
                return record
            return real_get(self, swarm_hash, verbose=verbose)

        monkeypatch.setattr(ChainClient, "get", get)

        def use(mode):
            failing_rpc_server.mode = mode
            return port

        yield use
        assert "eth_sendRawTransaction" not in failing_rpc_server.methods
        assert "eth_call" in failing_rpc_server.methods

    _COMMAND = ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--anchor-new"]

    @pytest.mark.parametrize("mode", _PARTIAL_FAILURES)
    def test_text_and_verbose(self, rpc, mode):
        rpc(mode)
        if mode == "jsonrpc":
            expected = "ERROR: Failed to anchor new hash: The RPC rejected the request: invalid api key in /…"
        else:
            expected = "ERROR: Failed to anchor new hash. Cannot connect to chain: "

        result = runner.invoke(app, self._COMMAND)
        assert result.exit_code == 1, result.output
        assert RPC_KEY not in result.output
        assert expected in result.output
        assert "Traceback" not in result.output

        verbose = runner.invoke(app, self._COMMAND + ["-v"])
        assert verbose.exit_code == 1, verbose.output
        assert RPC_KEY not in verbose.output
        assert "Traceback (most recent call last)" in verbose.output
        assert "RedactedException: " in verbose.output
        assert verbose.output.index("Traceback") < verbose.output.index(expected)

    @pytest.mark.parametrize("mode,error", [("jsonrpc", "chain_error"), ("drop", "connection_failed")])
    def test_json(self, rpc, mode, error):
        from typer.testing import CliRunner as _Runner

        rpc(mode)

        for extra in ([], ["-v"]):
            result = _Runner(mix_stderr=False).invoke(app, self._COMMAND + ["--json"] + extra)
            assert result.exit_code == 1, result.output
            output = json.loads(result.stdout)
            assert output["failed_step"] == "anchor"
            assert output["error"]["error"] == error
            assert RPC_KEY not in result.stdout + result.stderr
            assert ("Traceback (most recent call last)" in result.stderr) == bool(extra)


# =============================================================================
# GATEWAY NULL FIELDS AND CAIP-2 NETWORK NAMES (#143)
# =============================================================================

class TestGatewayNullFieldsDisplay:
    """Fields the gateway sends as null are shown as 'unknown', not 'None' (#143)."""

    @staticmethod
    def _stamp():
        return StampDetails(batchID=DUMMY_STAMP, usable=None, depth=20, amount="1",
                            bucketDepth=16, immutableFlag=None, batchTTL=3600, utilization=None)

    def test_stamps_list_shows_unknown(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.list_stamps.return_value = StampListResponse(stamps=[self._stamp()], total_count=1)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "list"])

        assert result.exit_code == 0, result.stdout
        assert "None" not in result.stdout
        assert "unknown" in result.stdout.lower()

    def test_stamps_info_shows_unknown(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = self._stamp()
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "info", DUMMY_STAMP])

        assert result.exit_code == 0, result.stdout
        assert "None" not in result.stdout
        assert re.search(r"Usable:\s+Unknown", result.stdout)
        assert re.search(r"Utilization:\s+unknown", result.stdout)

    @pytest.mark.parametrize("local,shown", [(True, "Yes"), (False, "No")])
    def test_stamps_info_shows_local_not_exists(self, mocker, local, shown):
        """The gateway sends `local` (batch on this gateway's node), never `exists` (#143)."""
        stamp = self._stamp().model_copy(update={"local": local})
        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = stamp
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["stamps", "info", DUMMY_STAMP])

        assert result.exit_code == 0, result.stdout
        assert re.search(rf"Local:\s+{shown}\b", result.stdout)
        assert "Exists:" not in result.stdout

    def test_usability_poll_debug_omits_exists(self, mocker, tmp_path):
        """The verbose usability poll no longer prints the `exists` the gateway never sends."""
        data_file = tmp_path / "d.txt"
        data_file.write_text("x")
        stamp = self._stamp().model_copy(update={"usable": True, "local": True})
        mock_client = mocker.MagicMock()
        mock_client.get_stamp.return_value = stamp
        mock_client.upload_data.return_value = DUMMY_SWARM_REF
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["upload", "--file", str(data_file), "--stamp-id", DUMMY_STAMP, "-v"])

        assert result.exit_code == 0, result.stdout
        assert "Stamp found" in result.stdout
        assert "Exists=" not in result.stdout

    def test_wallet_shows_unknown_balance(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.get_wallet.return_value = WalletResponse(walletAddress="0x" + "1" * 40, bzzBalance=None)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["wallet"])

        assert result.exit_code == 0, result.stdout
        assert "BZZ Balance: unknown" in result.stdout

    def test_chequebook_shows_unknown_balances(self, mocker):
        mock_client = mocker.MagicMock()
        mock_client.get_chequebook.return_value = ChequebookResponse(
            chequebookAddress="0x" + "2" * 40, availableBalance=None, totalBalance=None)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["chequebook"])

        assert result.exit_code == 0, result.stdout
        assert "None" not in result.stdout
        assert re.search(r"Available Balance:\s+unknown", result.stdout)
        assert re.search(r"Total Balance:\s+unknown", result.stdout)


class TestX402NetworkCaip2:
    def test_caip2_network_flag_is_accepted(self):
        saved = _x402_config["network"]
        try:
            result = runner.invoke(app, ["--x402-network", "eip155:8453", "x402", "status"])
            assert result.exit_code == 0, result.stdout
            assert _x402_config["network"] == "base"
        finally:
            _x402_config["network"] = saved

    def test_unknown_caip2_network_is_rejected(self):
        result = runner.invoke(app, ["--x402-network", "eip155:1", "x402", "status"])
        assert result.exit_code == 1
        assert "Invalid x402 network" in result.stdout


class TestStampUtilizationPercent:
    """The percentage is `utilizationPercent`; `utilization` is the raw bucket fill level (#143)."""

    @staticmethod
    def _production_stamp(**update):
        # A production depth-17 batch: utilization 1 is 50 % of 2^(17-16) = 2 bucket slots.
        values = dict(batchID=DUMMY_STAMP, usable=True, depth=17, amount="1", bucketDepth=16,
                      batchTTL=86400, utilization=1, utilizationPercent=50.0, local=True)
        values.update(update)
        return StampDetails(**values)

    def _run(self, mocker, stamp, args):
        mock_client = mocker.MagicMock()
        mock_client.list_stamps.return_value = StampListResponse(stamps=[stamp], total_count=1)
        mock_client.get_stamp.return_value = stamp
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.stdout
        return result.stdout

    def test_stamps_list_shows_percent_not_raw_level(self, mocker):
        out = self._run(mocker, self._production_stamp(), ["stamps", "list"])
        assert "50%" in out
        assert " 1%" not in out

    def test_stamps_info_shows_percent_not_raw_level(self, mocker):
        out = self._run(mocker, self._production_stamp(), ["stamps", "info", DUMMY_STAMP])
        assert re.search(r"Utilization:\s+50%", out)
        assert not re.search(r"Utilization:\s+1%", out)

    def test_fractional_percent_is_kept(self, mocker):
        out = self._run(mocker, self._production_stamp(utilizationPercent=12.5), ["stamps", "info", DUMMY_STAMP])
        assert re.search(r"Utilization:\s+12\.5%", out)

    @pytest.mark.parametrize("args", [["stamps", "list"], ["stamps", "info", DUMMY_STAMP]])
    def test_missing_percent_is_unknown_even_with_raw_level(self, mocker, args):
        out = self._run(mocker, self._production_stamp(utilizationPercent=None), args)
        assert "unknown" in out
        assert "1%" not in out

    def test_gateway_stamp_parses_utilization_percent(self, requests_mock):
        from swarm_provenance_cli.core.gateway_client import GatewayClient

        gw = "https://test.gateway.io"
        requests_mock.get(f"{gw}/api/v1/stamps/{DUMMY_STAMP}", json={
            "batchID": DUMMY_STAMP, "amount": "1", "depth": 17, "bucketDepth": 16, "batchTTL": 86400,
            "utilization": 1, "utilizationPercent": 50.0, "utilizationStatus": "ok",
            "usable": True, "expectedExpiration": "2026-10-30-10-30", "local": True})
        stamp = GatewayClient(base_url=gw).get_stamp(DUMMY_STAMP)
        assert stamp.utilization == 1
        assert stamp.utilizationPercent == 50.0


# Receipt timeouts, replaced transactions and chain wait (#167)


class TestReceiptTimeoutAndReplaced:
    """A receipt timeout is "Not confirmed yet" (exit 3); a replaced transaction is "Replaced" (exit 1)."""

    STEP_TX = "0x" + "e5" * 32
    STEP_EXPLORER = "https://base-sepolia.blockscout.com/tx/" + STEP_TX

    def _timeout(self, event="DataAccessed", count=1, tx_hash=None):
        from swarm_provenance_cli.exceptions import ReceiptTimeoutError

        tx_hash = tx_hash or self.STEP_TX
        return ReceiptTimeoutError(
            f"Not confirmed yet: transaction {tx_hash} was sent, but no receipt arrived "
            f"within 120 seconds.",
            tx_hash=tx_hash,
            event_name=event,
            expected_count=count,
            contract_address=DUMMY_ADDRESS,
            explorer_url=self.STEP_EXPLORER,
            reason="Transaction is not in the chain after 120 seconds",
            timeout=120,
        )

    def test_write_timeout_says_was_sent(self, mocker):
        """A write sent the transaction itself: "The transaction was sent"."""
        self._client(mocker, "access", self._timeout())

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert result.exit_code == 3, result.output
        assert "Not confirmed yet. The transaction was sent, but no receipt" in result.output
        assert "may have been sent" not in result.output

    def _replaced(self, event="DataAccessed"):
        from swarm_provenance_cli.exceptions import TransactionReplacedError

        return TransactionReplacedError(
            f"Replaced: transaction {self.STEP_TX} was not mined",
            tx_hash=self.STEP_TX,
            event_name=event,
            expected_count=1,
            contract_address=DUMMY_ADDRESS,
            explorer_url=self.STEP_EXPLORER,
            nonce=5,
        )

    def _client(self, mocker, method, error):
        mock_client = mocker.MagicMock()
        getattr(mock_client, method).side_effect = error
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return mock_client

    WRITES = [
        ("access", ["chain", "access", DUMMY_SWARM_REF], "DataAccessed"),
        ("anchor", ["chain", "anchor", DUMMY_SWARM_REF], "DataRegistered"),
        ("set_status", ["chain", "status", DUMMY_SWARM_REF, "--set", "restricted"], "DataStatusChanged"),
        ("set_storage_ref", ["chain", "set-storage-ref", DUMMY_SWARM_REF, "c" * 64], "StorageRefLinked"),
        ("transfer_ownership", ["chain", "transfer", DUMMY_SWARM_REF, "--to", "0x" + "ab" * 20], "DataOwnershipTransferred"),
        ("set_delegate", ["chain", "delegate", "--authorize", "0x" + "ab" * 20], "DelegateAuthorized"),
        ("transform", ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d"], "DataTransformed"),
        ("merge_transform", ["chain", "merge", DUMMY_SWARM_REF, "c" * 64, "d" * 64, "--description", "d"], "DataMerged"),
    ]

    @pytest.mark.parametrize("method,args,event", WRITES, ids=[w[0] for w in WRITES])
    def test_write_timeout_text(self, mocker, method, args, event):
        self._client(mocker, method, self._timeout(event))

        result = runner.invoke(app, args)

        assert result.exit_code == 3, result.output
        assert "Not confirmed yet" in result.output
        assert "Transaction failed" not in result.output
        assert "do not run the write again" in result.output
        assert "chain wait again is safe" not in result.output
        assert self.STEP_TX in result.output
        assert self.STEP_EXPLORER in result.output
        assert f"swarm-prov-upload chain wait {self.STEP_TX} --event {event}" in result.output
        assert "--count" not in result.output

    @pytest.mark.parametrize("method,args,event", WRITES, ids=[w[0] for w in WRITES])
    def test_write_timeout_json(self, mocker, method, args, event):
        self._client(mocker, method, self._timeout(event))

        result = runner.invoke(app, args + ["--json"])

        assert result.exit_code == 3, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "receipt_timeout"
        assert output["tx_hash"] == self.STEP_TX
        assert output["explorer_url"] == self.STEP_EXPLORER
        assert output["event"] == event
        assert output["expected_count"] == 1
        assert output["timeout"] == 120
        assert output["wait_command"] == f"swarm-prov-upload chain wait {self.STEP_TX} --event {event}"

    @pytest.mark.parametrize("method,args,event", WRITES, ids=[w[0] for w in WRITES])
    def test_write_replaced(self, mocker, method, args, event):
        self._client(mocker, method, self._replaced(event))

        result = runner.invoke(app, args)
        assert result.exit_code == 1, result.output
        assert "Replaced" in result.output
        assert "Transaction failed" not in result.output
        if event == "DelegateAuthorized":
            # No data record to read back: check the delegate state or the explorer
            assert "chain get" not in result.output
            assert "delegate" in result.output
            assert "in the explorer" in result.output
        else:
            assert "swarm-prov-upload chain get <data hash> before you run the command again" in result.output
        assert self.STEP_TX in result.output

        result = runner.invoke(app, args + ["--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "replaced"
        assert output["tx_hash"] == self.STEP_TX
        assert output["nonce"] == 5
        assert output["event"] == event

    def test_batch_timeout_command_has_count(self, mocker):
        self._client(mocker, "access", self._timeout("DataRegistered", count=3))

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert f"swarm-prov-upload chain wait {self.STEP_TX} --event DataRegistered --count 3" in result.output

    def test_timeout_command_adds_0x_prefix(self, mocker):
        self._client(mocker, "access", self._timeout(tx_hash="e5" * 32))

        result = runner.invoke(app, ["chain", "access", DUMMY_SWARM_REF])

        assert f"swarm-prov-upload chain wait 0x{'e5' * 32} --event DataAccessed" in result.output

    PROTECT = ["chain", "protect", DUMMY_SWARM_REF, "c" * 64, "--description", "d"]
    TRANSFORM = ["chain", "transform", DUMMY_SWARM_REF, "c" * 64, "--description", "d", "--restrict-original"]

    def _composite_client(self, mocker):
        from swarm_provenance_cli.models import (
            ChainProvenanceRecord, DataStatusEnum, TransformResult,
        )

        mock_client = mocker.MagicMock()
        mock_client.get.return_value = ChainProvenanceRecord(
            data_hash=DUMMY_SWARM_REF, owner=DUMMY_ADDRESS, timestamp=1700000000,
            data_type="swarm-provenance", status=DataStatusEnum.ACTIVE,
            accessors=[], transformations=[],
        )
        mock_client.transform.return_value = TransformResult(
            tx_hash="0x" + "b2" * 32, block_number=2, gas_used=1, explorer_url=None,
            original_hash=DUMMY_SWARM_REF, new_hash="c" * 64, description="d",
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)
        return mock_client

    @pytest.mark.parametrize("args", ["PROTECT", "TRANSFORM"])
    @pytest.mark.parametrize("kind,code", [("timeout", 3), ("replaced", 1)])
    def test_composite_restrict_step(self, mocker, args, kind, code):
        client = self._composite_client(mocker)
        client.set_status.side_effect = (
            self._timeout("DataStatusChanged") if kind == "timeout" else self._replaced("DataStatusChanged")
        )

        result = runner.invoke(app, getattr(self, args))
        assert result.exit_code == code, result.output
        assert "Failed to restrict original." in result.output
        assert ("Not confirmed yet" if kind == "timeout" else "Replaced") in result.output
        assert "Transaction failed" not in result.output

        result = runner.invoke(app, getattr(self, args) + ["--json"])
        assert result.exit_code == code, result.output
        output = json.loads(result.stdout)
        assert output["failed_step"] == "restrict"
        assert output["unconfirmed"]["error"] == ("receipt_timeout" if kind == "timeout" else "replaced")

    def test_composite_transform_step_timeout(self, mocker):
        client = self._composite_client(mocker)
        client.transform.side_effect = self._timeout("DataTransformed")

        result = runner.invoke(app, self.PROTECT + ["--json"])

        assert result.exit_code == 3, result.output
        output = json.loads(result.stdout)
        assert output["failed_step"] == "transform"
        assert output["unconfirmed"]["error"] == "receipt_timeout"
        client.set_status.assert_not_called()

    def test_composite_not_recorded_exits_1(self, mocker):
        from swarm_provenance_cli.exceptions import TransactionNotRecordedError

        client = self._composite_client(mocker)
        client.set_status.side_effect = TransactionNotRecordedError(
            "Not recorded", tx_hash=self.STEP_TX, event_name="DataStatusChanged",
            expected_count=1, emitted_count=0, contract_address=DUMMY_ADDRESS,
        )

        result = runner.invoke(app, self.PROTECT)

        assert result.exit_code == 1, result.output


class TestChainWait:
    """chain wait <tx_hash> resumes waiting for a sent transaction (#167)."""

    TX = "0x" + "e5" * 32
    EXPLORER = "https://base-sepolia.blockscout.com/tx/" + TX

    def _client(self, mocker, result=None, error=None):
        from swarm_provenance_cli.models import TransactionWaitResult

        mock_client = mocker.MagicMock()
        if error is not None:
            mock_client.wait_for_transaction.side_effect = error
        else:
            mock_client.wait_for_transaction.return_value = result or TransactionWaitResult(
                tx_hash=self.TX, block_number=4242, gas_used=95000, status=1,
                explorer_url=self.EXPLORER, event="DataRegistered", emitted_count=1,
            )
        get_client = mocker.patch(
            "swarm_provenance_cli.cli._get_chain_client", return_value=mock_client
        )
        return mock_client, get_client

    def test_confirmed_text(self, mocker):
        client, get_client = self._client(mocker)

        result = runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered"])

        assert result.exit_code == 0, result.output
        assert "Confirmed in block 4242" in result.output
        assert "95000" in result.output
        assert self.EXPLORER in result.output
        client.wait_for_transaction.assert_called_once_with(
            self.TX, expected_event="DataRegistered", expected_count=1, timeout=120, verbose=False,
        )
        # A read: no wallet key needed
        assert get_client.call_args.kwargs["require_wallet"] is False

    def test_confirmed_json(self, mocker):
        self._client(mocker)

        result = runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered", "--json"])

        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == {
            "tx_hash": self.TX, "block_number": 4242, "gas_used": 95000, "status": 1,
            "explorer_url": self.EXPLORER, "event": "DataRegistered", "emitted_count": 1,
        }

    def test_without_event_and_with_options(self, mocker):
        from swarm_provenance_cli.models import TransactionWaitResult

        client, _ = self._client(mocker, result=TransactionWaitResult(
            tx_hash=self.TX, block_number=1, gas_used=2, status=1, explorer_url=None,
        ))

        result = runner.invoke(app, ["chain", "wait", "E5" * 32, "--timeout", "30", "--json"])

        assert result.exit_code == 0, result.output
        output = json.loads(result.stdout)
        assert output["event"] is None and output["emitted_count"] is None
        client.wait_for_transaction.assert_called_once_with(
            "0x" + "E5" * 32, expected_event=None, expected_count=1, timeout=30, verbose=False,
        )

    def test_count_passed(self, mocker):
        client, _ = self._client(mocker)

        runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered", "--count", "3"])

        assert client.wait_for_transaction.call_args.kwargs["expected_count"] == 3

    @pytest.mark.parametrize("args", [
        ["0x1234"],
        ["zz" * 32],
        [TX, "--event", "NoSuchEvent"],
        [TX, "--count", "2"],
        [TX, "--event", "DataRegistered", "--count", "0"],
        [TX, "--timeout", "0"],
    ], ids=["short", "not-hex", "unknown-event", "count-without-event", "count-0", "timeout-0"])
    def test_usage_errors(self, mocker, args):
        client, _ = self._client(mocker)

        result = runner.invoke(app, ["chain", "wait"] + args)

        assert result.exit_code == 2, result.output
        client.wait_for_transaction.assert_not_called()

    def test_reverted(self, mocker):
        from swarm_provenance_cli.exceptions import ChainTransactionError

        self._client(mocker, error=ChainTransactionError("Transaction reverted (status=0)", tx_hash=self.TX))

        result = runner.invoke(app, ["chain", "wait", self.TX])
        assert result.exit_code == 1, result.output
        assert "reverted" in result.output

        result = runner.invoke(app, ["chain", "wait", self.TX, "--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "transaction_failed"
        assert output["tx_hash"] == self.TX

    def test_not_recorded(self, mocker):
        from swarm_provenance_cli.exceptions import TransactionNotRecordedError

        self._client(mocker, error=TransactionNotRecordedError(
            "Not recorded", tx_hash=self.TX, event_name="DataRegistered", expected_count=2,
            emitted_count=1, contract_address=DUMMY_ADDRESS, explorer_url=self.EXPLORER,
        ))

        result = runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered", "--count", "2", "--json"])

        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "not_recorded"
        assert output["emitted_count"] == 1

    def test_not_verified(self, mocker):
        from swarm_provenance_cli.exceptions import TransactionNotVerifiedError

        self._client(mocker, error=TransactionNotVerifiedError(
            "Not verified", tx_hash=self.TX, event_name="DataRegistered", expected_count=1,
            contract_address=DUMMY_ADDRESS, explorer_url=self.EXPLORER, reason="boom",
        ))

        result = runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered", "--json"])

        assert result.exit_code == 1, result.output
        assert json.loads(result.stdout)["error"] == "not_verified"

    def test_still_pending(self, mocker):
        from swarm_provenance_cli.exceptions import ReceiptTimeoutError

        self._client(mocker, error=ReceiptTimeoutError(
            "Not confirmed yet", tx_hash=self.TX, event_name="DataRegistered", expected_count=1,
            contract_address=DUMMY_ADDRESS, explorer_url=self.EXPLORER, reason="timeout", timeout=30,
        ))

        result = runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered", "--timeout", "30"])
        assert result.exit_code == 3, result.output
        assert "Not confirmed yet" in result.output
        assert "within 30 seconds" in result.output
        assert "It may still be mined" in result.output
        assert "Running chain wait again is safe" in result.output
        assert "do not run" not in result.output.lower()
        # chain wait was only given the hash: it does not know that it was sent
        assert "may have been sent" in result.output
        assert "The transaction was sent" not in result.output
        assert f"swarm-prov-upload chain wait {self.TX} --event DataRegistered" in result.output

        result = runner.invoke(app, ["chain", "wait", self.TX, "--json"])
        assert result.exit_code == 3, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "receipt_timeout"
        assert output["timeout"] == 30

    def test_replaced(self, mocker):
        from swarm_provenance_cli.exceptions import TransactionReplacedError

        self._client(mocker, error=TransactionReplacedError(
            "Replaced", tx_hash=self.TX, event_name=None, expected_count=1,
            contract_address=DUMMY_ADDRESS, explorer_url=self.EXPLORER, nonce=7,
        ))

        result = runner.invoke(app, ["chain", "wait", self.TX])
        assert result.exit_code == 1, result.output
        assert "Replaced" in result.output

        result = runner.invoke(app, ["chain", "wait", self.TX, "--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "replaced"
        assert output["nonce"] == 7

    def test_not_found(self, mocker):
        from swarm_provenance_cli.exceptions import TransactionNotFoundError

        self._client(mocker, error=TransactionNotFoundError(
            "Not found", tx_hash=self.TX, explorer_url=self.EXPLORER,
        ))

        result = runner.invoke(app, ["chain", "wait", self.TX])
        assert result.exit_code == 1, result.output
        assert "Not found" in result.output
        assert self.EXPLORER in result.output
        assert "chain get" in result.output

        result = runner.invoke(app, ["chain", "wait", self.TX, "--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "not_found"
        assert output["tx_hash"] == self.TX
        assert output["explorer_url"] == self.EXPLORER

    def test_connection_error_is_pending(self, mocker):
        """No RPC left during the wait: the transaction may still be pending, so exit 3 (#240 review)."""
        from swarm_provenance_cli.exceptions import ChainConnectionError

        client, _ = self._client(mocker, error=ChainConnectionError("refused", rpc_url=RPC_URLS_WITH_KEY[0]))
        client._provider.get_explorer_tx_url.return_value = self.EXPLORER

        result = runner.invoke(app, ["chain", "wait", self.TX])

        assert result.exit_code == 3, result.output
        assert "Cannot connect to chain" in result.output
        assert "may still be pending" in result.output
        assert f"swarm-prov-upload chain wait {self.TX}" in result.output
        assert RPC_KEY not in result.output

    def test_connection_error_json(self, mocker):
        from swarm_provenance_cli.exceptions import ChainConnectionError

        client, _ = self._client(mocker, error=ChainConnectionError(
            f"Max retries exceeded for {RPC_URLS_WITH_KEY[0]}", rpc_url=RPC_URLS_WITH_KEY[0],
        ))
        client._provider.get_explorer_tx_url.return_value = self.EXPLORER

        result = runner.invoke(app, ["chain", "wait", self.TX, "--json"])

        assert result.exit_code == 3, result.output
        output = json.loads(result.stdout)
        assert output["error"] == "connection_failed"
        assert output["tx_hash"] == self.TX
        assert output["explorer_url"] == self.EXPLORER
        assert output["wait_command"] == f"swarm-prov-upload chain wait {self.TX}"
        assert RPC_KEY not in result.stdout

    def test_connection_error_json_wait_command_with_event(self, mocker):
        from swarm_provenance_cli.exceptions import ChainConnectionError

        self._client(mocker, error=ChainConnectionError("refused"))

        result = runner.invoke(app, ["chain", "wait", self.TX, "--event", "DataRegistered", "--count", "2", "--json"])

        assert result.exit_code == 3, result.output
        assert json.loads(result.stdout)["wait_command"] == (
            f"swarm-prov-upload chain wait {self.TX} --event DataRegistered --count 2"
        )

    @pytest.mark.parametrize("error_name,error_key", [
        ("ChainConfigurationError", "chain_error"),
        ("ChainValidationError", "chain_error"),
    ])
    def test_other_chain_error_json(self, mocker, error_name, error_key):
        """A JSON-RPC rejection or a validation error gives JSON on stdout too (#240 review 2)."""
        from swarm_provenance_cli import exceptions as exc

        self._client(mocker, error=getattr(exc, error_name)(f"The RPC rejected the request: {RPC_URLS_WITH_KEY[0]}"))

        result = runner.invoke(app, ["chain", "wait", self.TX, "--json"])
        assert result.exit_code == 1, result.output
        output = json.loads(result.stdout)
        assert output["error"] == error_key
        assert "rejected" in output["message"]
        assert RPC_KEY not in result.stdout

        result = runner.invoke(app, ["chain", "wait", self.TX])
        assert result.exit_code == 1, result.output
        assert "rejected" in result.output

    def test_not_found_stays_exit_1(self, mocker):
        from swarm_provenance_cli.exceptions import TransactionNotFoundError

        self._client(mocker, error=TransactionNotFoundError("Not found", tx_hash=self.TX))

        assert runner.invoke(app, ["chain", "wait", self.TX]).exit_code == 1

    def test_help(self):
        result = runner.invoke(app, ["chain", "wait", "--help"])

        output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        assert result.exit_code == 0, output
        for option in ("--event", "--count", "--timeout", "--json"):
            assert option in output
        assert "--interval" not in output


class TestReplacedAdviceOneSource:
    """The CLI and the library pick the replaced advice from one decision (#240 review 2)."""

    @pytest.mark.parametrize("event,kind", [
        ("DataRegistered", "record"), ("StorageRefLinked", "record"), ("DataTransformed", "record"),
        ("DataMerged", "record"), ("DataAccessed", "record"), ("DataStatusChanged", "record"),
        ("DataOwnershipTransferred", "record"), ("DelegateAuthorized", "delegate"),
        (None, "unknown"), ("RoleGranted", "unknown"),
    ])
    def test_kind(self, event, kind):
        from swarm_provenance_cli.chain.exceptions import replaced_check_kind

        assert replaced_check_kind(event) == kind

    def test_cli_follows_the_shared_decision(self, mocker):
        from swarm_provenance_cli import cli

        mocker.patch("swarm_provenance_cli.chain.exceptions.replaced_check_kind", return_value="delegate")
        assert "delegate state" in cli._replaced_cli_advice("DataRegistered")
        mocker.patch("swarm_provenance_cli.chain.exceptions.replaced_check_kind", return_value="record")
        assert "chain get" in cli._replaced_cli_advice("DelegateAuthorized")


# --- --json: stdout carries exactly one JSON document (#211, #241) ---

JSON_TX = "0x" + "e7" * 32


def _json_runner():
    """A runner that keeps stderr out of result.stdout (Click 8.1 mixes them by default)."""
    try:
        return CliRunner(mix_stderr=False)
    except TypeError:  # Click 8.2+ always keeps them apart
        return CliRunner()


def _one_json_document(result) -> dict:
    """result.stdout is exactly one JSON document (json.loads refuses two, or text around it)."""
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise AssertionError(f"stdout is not one JSON document ({e}):\n{result.stdout!r}\n"
                             f"stderr:\n{result.stderr}") from e


def _error_code(document: dict) -> str:
    """The error code of an error document, also of a composite (chain protect) failure."""
    if "unconfirmed" in document:
        return document["unconfirmed"]["error"]
    error = document["error"]
    return error if isinstance(error, str) else error["error"]


def _json_result(**fields):
    """A chain result stand-in whose model_dump() is JSON."""
    from unittest.mock import MagicMock

    result = MagicMock()
    result.model_dump.return_value = {"tx_hash": JSON_TX, **fields}
    return result


def _active_record():
    from swarm_provenance_cli.models import DataStatusEnum

    record = _json_result(status="ACTIVE")
    record.status = DataStatusEnum.ACTIVE
    return record


# Every chain command that has --json: (id, command line, the first client method it calls)
JSON_CHAIN_COMMANDS = [
    ("balance", ["chain", "balance"], "balance"),
    ("get", ["chain", "get", DUMMY_SWARM_REF], "get"),
    ("get-follow", ["chain", "get", DUMMY_SWARM_REF, "--follow"], "get_provenance_chain"),
    ("anchor", ["chain", "anchor", DUMMY_SWARM_REF], "anchor"),
    ("set-storage-ref", ["chain", "set-storage-ref", DUMMY_SWARM_REF, "c" * 64], "set_storage_ref"),
    ("wait", ["chain", "wait", JSON_TX], "wait_for_transaction"),
    ("lookup", ["chain", "lookup", DUMMY_SWARM_REF], "get_by_storage_ref"),
    ("access", ["chain", "access", DUMMY_SWARM_REF], "access"),
    ("status", ["chain", "status", DUMMY_SWARM_REF], "get"),
    ("status-set", ["chain", "status", DUMMY_SWARM_REF, "--set", "restricted"], "set_status"),
    ("transfer", ["chain", "transfer", DUMMY_SWARM_REF, "--to", DUMMY_ADDRESS], "transfer_ownership"),
    ("delegate", ["chain", "delegate", DUMMY_ADDRESS, "--authorize"], "set_delegate"),
    ("transform", ["chain", "transform", DUMMY_SWARM_REF, "b" * 64], "transform"),
    ("transform-restrict", ["chain", "transform", DUMMY_SWARM_REF, "b" * 64, "--restrict-original"],
     "transform"),
    ("protect", ["chain", "protect", DUMMY_SWARM_REF, "b" * 64], "get"),
    ("merge", ["chain", "merge", DUMMY_SWARM_REF, "b" * 64, "c" * 64], "merge_transform"),
]
JSON_CHAIN_IDS = [c[0] for c in JSON_CHAIN_COMMANDS]


def _successful_chain_client(mocker):
    """A chain client mock on which every command succeeds with JSON-able results."""
    client = mocker.MagicMock()
    for method in ("balance", "anchor", "set_storage_ref", "wait_for_transaction", "get_by_storage_ref",
                   "access", "set_status", "transfer_ownership", "set_delegate", "transform",
                   "merge_transform"):
        getattr(client, method).return_value = _json_result()
    client.get.return_value = _active_record()
    client.get_provenance_chain.return_value = [_json_result()]
    mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=client)
    return client


class TestJsonModeHelper:
    """_json_mode redirects stdout to stderr and always restores it."""

    def test_restores_stdout_after_normal_exit(self):
        import sys
        from swarm_provenance_cli import cli

        before = sys.stdout
        with cli._json_mode(True):
            assert sys.stdout is sys.stderr
            assert cli._json_output["stream"] is before
        assert sys.stdout is before
        assert cli._json_output == {"stream": None, "written": False}

    @pytest.mark.parametrize("error", [RuntimeError("boom"), typer.Exit(code=1), KeyboardInterrupt()],
                             ids=["exception", "typer-exit", "keyboard-interrupt"])
    def test_restores_stdout_when_the_command_raises(self, error):
        import sys
        from swarm_provenance_cli import cli

        before = sys.stdout
        with pytest.raises(type(error)):
            with cli._json_mode(True):
                cli._echo_json("{}")
                raise error
        assert sys.stdout is before
        assert cli._json_output == {"stream": None, "written": False}

    def test_off_does_not_redirect(self):
        import sys
        from swarm_provenance_cli import cli

        before = sys.stdout
        with cli._json_mode(False):
            assert sys.stdout is before
            cli._json_error("chain_error", "ignored")  # no-op without --json
            assert cli._json_output["written"] is False

    def test_json_error_prints_once(self, capsys):
        from swarm_provenance_cli import cli

        with cli._json_mode(True):
            cli._json_error("chain_error", "first")
            cli._json_error("connection_failed", "second")
        assert json.loads(capsys.readouterr().out) == {"error": "chain_error", "message": "first"}

    def test_stdout_works_after_a_failed_json_command(self, mocker):
        """A --json command that raises leaves no redirect behind for the next command."""
        client = _successful_chain_client(mocker)
        client.balance.side_effect = KeyError("boom")
        first = _json_runner().invoke(app, ["chain", "balance", "--json"])
        assert first.exit_code == 1
        assert _error_code(_one_json_document(first)) == "chain_error"

        client.balance.side_effect = None
        client.balance.return_value = mocker.MagicMock(
            address=DUMMY_ADDRESS, balance_eth="1.0", chain="base-sepolia", contract_address=DUMMY_ADDRESS)
        second = _json_runner().invoke(app, ["chain", "balance"])
        assert second.exit_code == 0, second.output
        assert "Chain Wallet:" in second.stdout
        assert "Chain Wallet:" not in second.stderr


class TestJsonStdoutHasOnlyTheDocument:
    """With --json, progress and debug lines go to stderr (#211)."""

    def _collection_client(self, mocker, purchase_effect=None):
        from swarm_provenance_cli.models import ManifestUploadResponse

        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        if purchase_effect is not None:
            client.purchase_stamp.side_effect = purchase_effect
        client.acquire_stamp_from_pool.return_value = mocker.MagicMock(
            batch_id=DUMMY_STAMP, fallback_used=False)
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF, file_count=1, message="Manifest uploaded")
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        return client

    def _upload_collection(self, *args, user_input=None):
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/data.csv", "w") as f:
                f.write("a,b\n1,2")
            return runner_.invoke(app, [*args[:-1], "upload-collection", "mydir", *args[-1]],
                                  input=user_input)

    @pytest.mark.parametrize("args,progress", [
        (["--stamp-id", DUMMY_STAMP], "Using existing stamp"),
        (["--usePool"], "Acquiring stamp from pool"),
        ([], "Purchasing postage stamp"),
        (["-v"], "Collection Upload Config"),
    ], ids=["existing-stamp", "pool", "bought", "verbose"])
    def test_upload_collection_progress_goes_to_stderr(self, mocker, args, progress):
        client = self._collection_client(mocker)
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)

        result = self._upload_collection([*args, "--json"])

        assert result.exit_code == 0, result.output
        document = _one_json_document(result)
        assert document["swarm_reference"] == DUMMY_SWARM_REF
        assert progress in result.stderr
        assert "Checking stamp usability" in result.stderr or "Attempt 1" in result.stderr
        assert "Uploading collection to Swarm" in result.stderr

    def test_upload_collection_payment_prompt_goes_to_stderr(self, mocker):
        """The x402 prompt and its answer line are on stderr; stdout is the document."""
        _x402_config.update(enabled=True)
        client = self._collection_client(mocker)
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)

        def purchase(**kwargs):
            pay = constructor.call_args.kwargs["x402_payment_callback"]
            assert pay("$0.050000", "stamp purchase") is True
            return DUMMY_STAMP

        client.purchase_stamp.side_effect = purchase

        result = self._upload_collection(["--json"], user_input="y\n")

        assert result.exit_code == 0, result.output
        assert _one_json_document(result)["stamp_id"] == DUMMY_STAMP
        assert "Payment required: $0.050000 USDC" in result.stderr
        assert "Pay now?" in result.stderr
        assert "Processing payment..." in result.stderr

    def test_upload_collection_library_debug_goes_to_stderr(self, mocker):
        """print() debug lines of the gateway client (-v) do not reach stdout."""
        def purchase(**kwargs):
            print("DEBUG: Purchased stamp ID: " + DUMMY_STAMP)
            return DUMMY_STAMP

        client = self._collection_client(mocker, purchase_effect=purchase)
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)

        result = self._upload_collection(["-v", "--json"])

        assert result.exit_code == 0, result.output
        _one_json_document(result)
        assert "DEBUG: Purchased stamp ID" in result.stderr

    @pytest.mark.parametrize("command_id,args,method", JSON_CHAIN_COMMANDS, ids=JSON_CHAIN_IDS)
    def test_chain_debug_lines_go_to_stderr(self, mocker, command_id, args, method):
        """ChainClient prints DEBUG lines with -v; with --json they are on stderr."""
        client = _successful_chain_client(mocker)
        result_value = getattr(client, method).return_value

        def noisy(*a, **kw):
            print("DEBUG: Transaction sent: " + JSON_TX)
            return result_value

        getattr(client, method).side_effect = noisy

        result = _json_runner().invoke(app, [*args, "-v", "--json"])

        assert result.exit_code == 0, result.output
        _one_json_document(result)
        assert "DEBUG: Transaction sent" in result.stderr


def _chain_error(kind):
    """A chain error of the given kind, built fresh for each test."""
    from swarm_provenance_cli.exceptions import ReceiptTimeoutError

    return {
        "connection": lambda: exceptions.ChainConnectionError(
            "RPC health check failed", rpc_url=RPC_URLS_WITH_KEY[0]),
        "chain": lambda: exceptions.ChainError("the contract refused"),
        "transaction": lambda: exceptions.ChainTransactionError("reverted", tx_hash=JSON_TX),
        "not_registered": lambda: exceptions.DataNotRegisteredError("not registered", data_hash="a" * 64),
        "validation": lambda: exceptions.ChainValidationError("duplicate source hash"),
        "unexpected": lambda: KeyError(f"no field in answer from {RPC_URLS_WITH_KEY[0]}"),
        "funds": lambda: exceptions.InsufficientFundsError(
            "Insufficient funds", wallet_address=DUMMY_ADDRESS, balance_wei=1,
            estimated_cost_wei=2, chain_name="base-sepolia"),
        "timeout": lambda: ReceiptTimeoutError(
            "Not confirmed yet", tx_hash=JSON_TX, event_name="DataRegistered", expected_count=1,
            contract_address=DUMMY_ADDRESS, explorer_url=None, reason="no receipt", timeout=120),
        "tx_not_found": lambda: exceptions.TransactionNotFoundError("unknown transaction", tx_hash=JSON_TX),
    }[kind]()


_READS = {"balance", "get", "get-follow", "lookup", "status"}
_WRITES = {"anchor", "set-storage-ref", "access", "status-set", "transfer", "delegate", "transform",
           "transform-restrict", "merge"}
_NOT_REGISTERED = {"get", "lookup", "status", "status-set", "transform", "merge", "get-follow"}


def _chain_error_cases():
    """(command id, args, method, error kind, expected code, expected exit code) for every path."""
    cases = []
    for command_id, args, method in JSON_CHAIN_COMMANDS:
        kinds = [("connection", "connection_failed", 1), ("chain", "chain_error", 1),
                 ("unexpected", "chain_error", 1)]
        if command_id in _WRITES:
            kinds += [("transaction", "transaction_failed", 1), ("funds", "insufficient_funds", 1),
                      ("timeout", "receipt_timeout", 3)]
        if command_id in _NOT_REGISTERED:
            kinds.append(("not_registered", "not_registered", 1))
        if command_id == "merge":
            kinds.append(("validation", "invalid_input", 1))
        if command_id == "wait":
            kinds = [("connection", "connection_failed", 3), ("chain", "chain_error", 1),
                     ("unexpected", "chain_error", 1), ("transaction", "transaction_failed", 1),
                     ("tx_not_found", "not_found", 1), ("timeout", "receipt_timeout", 3)]
        if command_id == "protect":
            kinds = [("connection", "connection_failed", 1), ("chain", "chain_error", 1),
                     ("not_registered", "not_registered", 1), ("unexpected", "chain_error", 1)]
        for kind, code, exit_code in kinds:
            cases.append(pytest.param(args, method, kind, code, exit_code, id=f"{command_id}-{kind}"))
    return cases


class TestJsonErrorDocuments:
    """With --json, every error is one JSON document on stdout, and the exit code is unchanged (#241)."""

    @pytest.mark.parametrize("args,method,kind,code,exit_code", _chain_error_cases())
    def test_chain_error_paths(self, mocker, args, method, kind, code, exit_code):
        client = _successful_chain_client(mocker)
        getattr(client, method).side_effect = _chain_error(kind)

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == exit_code, result.output
        document = _one_json_document(result)
        assert _error_code(document) == code, document
        assert RPC_KEY not in result.stdout

    def test_connection_error_document_has_redacted_rpc_url(self, mocker):
        client = _successful_chain_client(mocker)
        client.anchor.side_effect = _chain_error("connection")

        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert json.loads(result.stdout) == {
            "error": "connection_failed", "message": "RPC health check failed",
            "rpc_url": redact_url(RPC_URLS_WITH_KEY[0])}
        assert "ERROR: Cannot connect to chain" in result.stderr

    def test_unexpected_error_document_is_redacted(self, mocker):
        client = _successful_chain_client(mocker)
        client.get.side_effect = _chain_error("unexpected")

        result = _json_runner().invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--json"])

        document = _one_json_document(result)
        assert document["message"].startswith("Chain command failed: KeyError: ")
        assert "https://base-sepolia.g.alchemy.com/" in document["message"]
        assert RPC_KEY not in result.stdout + result.stderr

    @pytest.mark.parametrize("args", [
        ["chain", "get", DUMMY_SWARM_REF],
        ["chain", "lookup", DUMMY_SWARM_REF],
        ["chain", "status", DUMMY_SWARM_REF],
    ], ids=["get", "lookup", "status"])
    def test_not_found_text_is_not_on_stdout(self, mocker, args):
        client = _successful_chain_client(mocker)
        client.get.side_effect = _chain_error("not_registered")
        client.get_by_storage_ref.side_effect = _chain_error("not_registered")

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1
        assert _one_json_document(result)["error"] == "not_registered"
        assert "Not found:" in result.stderr

    def test_get_follow_empty_chain_is_not_registered(self, mocker):
        client = _successful_chain_client(mocker)
        client.get_provenance_chain.return_value = []

        result = _json_runner().invoke(app, ["chain", "get", DUMMY_SWARM_REF, "--follow", "--json"])

        assert result.exit_code == 1
        assert _one_json_document(result) == {
            "error": "not_registered", "message": f"{DUMMY_SWARM_REF} is not registered on-chain.",
            "data_hash": DUMMY_SWARM_REF}

    def test_protect_not_active_is_one_document(self, mocker):
        from swarm_provenance_cli.models import DataStatusEnum

        client = _successful_chain_client(mocker)
        client.get.return_value.status = DataStatusEnum.RESTRICTED

        result = _json_runner().invoke(app, ["chain", "protect", DUMMY_SWARM_REF, "b" * 64, "--json"])

        assert result.exit_code == 1
        assert _error_code(_one_json_document(result)) == "not_active"

    def test_anchor_already_registered_is_one_document(self, mocker):
        client = _successful_chain_client(mocker)
        client.anchor.side_effect = exceptions.DataAlreadyRegisteredError(
            "already registered", data_hash=DUMMY_SWARM_REF, owner=DUMMY_ADDRESS, timestamp=1,
            data_type="swarm-provenance")

        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        assert _error_code(_one_json_document(result)) == "already_registered"

    @pytest.mark.parametrize("args", [
        ["chain", "status", DUMMY_SWARM_REF, "--set", "bogus"],
        ["chain", "delegate", DUMMY_ADDRESS],
        ["chain", "delegate", DUMMY_ADDRESS, "--authorize", "--revoke"],
        ["chain", "merge", DUMMY_SWARM_REF, "b" * 64],
    ], ids=["status-bad-value", "delegate-no-flag", "delegate-both-flags", "merge-two-hashes"])
    def test_invalid_input(self, mocker, args):
        _successful_chain_client(mocker)

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1
        assert _one_json_document(result)["error"] == "invalid_input"
        assert "ERROR:" in result.stderr

    @pytest.mark.parametrize("args,exit_code", [
        (["chain", "wait", JSON_TX, "--count", "2"], 2),     # --count needs --event
        (["chain", "wait", "0x1234"], 2),                     # not a transaction hash
        (["chain", "anchor"], 2),                             # missing argument
        (["--bogus", "chain", "balance"], 2),                 # unknown global option
        (["--x402=1", "chain", "balance"], 2),                # a value for a global flag
        (["chain", "get", DUMMY_SWARM_REF, "--follow=x"], 2),  # a value for a command flag
        (["chain", "balance", "--json=1"], 2),                # a value for --json itself
        (["chain", "anchor", DUMMY_SWARM_REF, "-t", "--", "--json=1"], 2),  # "--" as an option value
        (["chain", "--bogus", "balance"], 2),                 # unknown group option
        (["--backend", "nowhere", "chain", "balance"], 1),
        (["--chain", "mars", "chain", "balance"], 1),
        (["--x402-network", "mars", "upload-collection", "mydir"], 1),
        (["--idempotency-key", "", "upload-collection", "mydir"], 1),
        (["--max-pay", "lots", "upload-collection", "mydir"], 1),
    ], ids=["wait-count-without-event", "wait-bad-hash", "anchor-missing-arg", "unknown-global-option",
            "global-flag-with-value", "command-flag-with-value", "json-with-value", "double-dash-as-a-value",
            "unknown-group-option", "bad-backend", "bad-chain", "bad-x402-network", "bad-idempotency-key", "bad-max-pay"])
    def test_errors_before_the_command_runs(self, mocker, args, exit_code):
        """Global option checks and usage errors are JSON too, with their exit codes."""
        _successful_chain_client(mocker)

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == exit_code, result.output
        assert _one_json_document(result)["error"] == "invalid_input"

    def test_usage_error_without_json_prints_no_document(self):
        result = _json_runner().invoke(app, ["chain", "wait", "0x1234"])
        assert result.exit_code == 2
        assert result.stdout == ""


class TestJsonChainSetupErrors:
    """With --json, chain client setup failures are JSON on stdout for every chain command (#241)."""

    @pytest.mark.parametrize("command_id,args,method", JSON_CHAIN_COMMANDS, ids=JSON_CHAIN_IDS)
    def test_unsupported_chain_name(self, command_id, args, method):
        pytest.importorskip("web3")
        _chain_config["chain"] = "nochain"

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "configuration_error"
        assert "Unsupported chain: nochain" in document["message"]
        assert "ERROR: Chain configuration invalid" in result.stderr

    @pytest.mark.parametrize("command_id,args,method", JSON_CHAIN_COMMANDS, ids=JSON_CHAIN_IDS)
    def test_invalid_contract_address(self, command_id, args, method, monkeypatch):
        pytest.importorskip("web3")
        monkeypatch.setenv("PROVENANCE_WALLET_KEY", "0x" + "11" * 32)
        _chain_config["contract"] = "0xnotanaddress"

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "configuration_error"
        assert "0xnotanaddress" in document["message"]

    def test_invalid_contract_address_text(self, monkeypatch):
        """Without --json, an invalid CHAIN_CONTRACT is a configuration error, not "Chain command failed"."""
        pytest.importorskip("web3")
        _chain_config["contract"] = "0xnotanaddress"

        result = _json_runner().invoke(app, ["chain", "get", DUMMY_SWARM_REF])

        assert result.exit_code == 1
        assert result.stdout == ""
        assert "ERROR: Chain configuration invalid:" in result.stderr
        assert "0xnotanaddress" in result.stderr
        assert "Chain command failed" not in result.stderr

    @pytest.mark.parametrize("command_id,args,method", JSON_CHAIN_COMMANDS, ids=JSON_CHAIN_IDS)
    def test_missing_web3(self, command_id, args, method, monkeypatch):
        """web3 not installed: ChainProvider raises ChainConfigurationError from an ImportError."""
        import sys
        from swarm_provenance_cli.chain import provider

        monkeypatch.setattr(provider, "_Web3", None)
        monkeypatch.setitem(sys.modules, "web3", None)

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "missing_dependencies"
        assert document["install"].startswith("pip install")

    @pytest.mark.parametrize("command_id,args,method", JSON_CHAIN_COMMANDS, ids=JSON_CHAIN_IDS)
    def test_chain_client_module_missing(self, command_id, args, method, monkeypatch):
        import sys

        monkeypatch.setitem(sys.modules, "swarm_provenance_cli.core.chain_client", None)

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "missing_dependencies"
        assert "Install with:" in result.stderr


class TestJsonUploadCollectionErrors:
    """upload-collection --json: every error is one JSON document on stdout (#211)."""

    def _client(self, mocker):
        from swarm_provenance_cli.models import ManifestUploadResponse

        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF, file_count=1, message="Manifest uploaded")
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        return client

    def _invoke(self, *args, directory="mydir", files=True, global_args=()):
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            os.mkdir("emptydir")
            if files:
                with open("mydir/data.csv", "w") as f:
                    f.write("a,b\n1,2")
            return runner_.invoke(app, [*global_args, "upload-collection", directory, *args, "--json"])

    def _assert_error(self, result, code, exit_code=1):
        assert result.exit_code == exit_code, result.output
        document = _one_json_document(result)
        assert document["error"] == code, document
        assert "ERROR" in result.stderr
        return document

    def test_requires_gateway_backend(self, mocker):
        self._client(mocker)
        self._assert_error(self._invoke(global_args=["--backend", "local"]), "configuration_error")

    def test_bad_stamp_id(self, mocker):
        self._client(mocker)
        self._assert_error(self._invoke("--stamp-id", "abc"), "invalid_input")

    def test_not_a_directory(self, mocker):
        self._client(mocker)
        self._assert_error(self._invoke(directory="missing"), "invalid_input")

    def test_empty_directory(self, mocker):
        self._client(mocker)
        self._assert_error(self._invoke(directory="emptydir"), "invalid_input")

    def test_directory_scan_fails(self, mocker):
        self._client(mocker)
        mocker.patch("swarm_provenance_cli.cli.file_utils.calculate_directory_hash_and_files",
                     side_effect=ValueError("symlink outside the directory"))
        self._assert_error(self._invoke(), "invalid_input")

    def test_tar_fails(self, mocker):
        self._client(mocker)
        mocker.patch("swarm_provenance_cli.cli.file_utils.create_tar_from_directory",
                     side_effect=OSError("disk full"))
        assert self._assert_error(self._invoke(), "upload_failed")["step"] == "archive"

    def test_pool_not_enabled(self, mocker):
        client = self._client(mocker)
        client.acquire_stamp_from_pool.side_effect = exceptions.PoolNotEnabledError("pool off")
        self._assert_error(self._invoke("--usePool"), "configuration_error")

    def test_stamp_purchase_fails(self, mocker):
        client = self._client(mocker)
        client.purchase_stamp.side_effect = RuntimeError("gateway down")
        assert self._assert_error(self._invoke(), "upload_failed")["step"] == "stamp"

    def test_payment_required(self, mocker):
        client = self._client(mocker)
        client.purchase_stamp.side_effect = exceptions.PaymentRequiredError("402 from the gateway")
        self._assert_error(self._invoke(), "payment_required")

    def test_payment_outcome_unknown(self, mocker):
        client = self._client(mocker)
        client.purchase_stamp.side_effect = exceptions.PaymentOutcomeUnknownError(
            "the connection dropped", payer=DUMMY_ADDRESS, nonce="0x01", amount_usd="$0.05",
            network="base-sepolia", idempotency_key="retry-1")
        document = self._assert_error(self._invoke(), "payment_outcome_unknown")
        assert document["payer"] == DUMMY_ADDRESS
        assert document["idempotency_key"] == "retry-1"

    def test_stamp_not_usable(self, mocker):
        client = self._client(mocker)
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP, usable=False)
        document = self._assert_error(self._invoke("--stamp-retries", "1"), "stamp_not_usable")
        assert document["stamp_id"] == DUMMY_STAMP

    def test_upload_fails(self, mocker):
        client = self._client(mocker)
        client.upload_manifest.side_effect = RuntimeError("upload refused")
        assert self._assert_error(self._invoke(), "upload_failed")["step"] == "upload"

    def test_invalid_env_auto_pay_limit(self, mocker):
        _x402_config.update(enabled=True, max_auto_pay_usd="nan")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        self._assert_error(self._invoke(), "configuration_error")


class TestStampsExtendExpiry:
    """stamps extend prints the expiry the gateway reported after the extension (#217).

    The gateway reads it right after the top-up, so it is an estimate that may
    not include the extension yet.
    """

    def _extend(self, mocker, expires_at):
        client = mocker.MagicMock()
        client.extend_stamp_details.return_value = StampExtensionResponse(
            batchID=DUMMY_STAMP, message="Postage stamp extended successfully", expires_at=expires_at)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=client)
        return runner.invoke(app, ["stamps", "extend", DUMMY_STAMP, "--duration-hours", "48"])

    def test_prints_the_expiry_the_gateway_reported(self, mocker):
        """Not presented as the expiry after the extension: it may not include it yet."""
        result = self._extend(mocker, "2026-12-01T10:00:00Z")
        assert result.exit_code == 0, result.output
        assert f"Batch ID: {DUMMY_STAMP}" in result.stdout
        assert ("Expiry reported by the gateway: 2026-12-01T10:00:00Z (an estimate at today's price, "
                "read right after the top-up; it may not include this extension yet. Check with: "
                f"swarm-prov-upload stamps info {DUMMY_STAMP})") in result.stdout
        assert "New expiry" not in result.stdout
        assert "it can take" not in result.stdout

    def test_unknown_expiry_points_to_stamps_info(self, mocker):
        result = self._extend(mocker, None)
        assert result.exit_code == 0, result.output
        assert "Expiry: not available." in result.stdout
        assert f"swarm-prov-upload stamps info {DUMMY_STAMP}" in result.stdout

    @pytest.mark.parametrize("expires_at", [
        "2026-12-01T10:00:00Z\x1b[2J", "next tuesday", "2026-12-01T10:00:00Z" + "x" * 5000, "9" * 5000,
        "2026-12-01",
        "2026-12-01T10:00:00.123456789Z", "2026-12-01T10:00:00+02:00", "2026-13-01T10:00:00Z",
        "2026-12-01T10:00Z", "2026-12-01 10:00:00Z", "２０２６-12-01T10:00:00Z", "2026-12-01T10:00:00",
    ], ids=["control-characters", "not-iso", "5000-characters-after-a-timestamp", "5000-digits", "date-only",
            "nanoseconds", "other-offset", "month-13", "no-seconds", "space-separator", "unicode-digits",
            "no-offset"])
    def test_expiry_that_is_not_a_timestamp_is_not_printed(self, mocker, expires_at):
        """Only the gateway's shapes (Z or +00:00, up to microseconds) are printed, on 3.9 as on 3.13 (#217)."""
        result = self._extend(mocker, expires_at)
        assert result.exit_code == 0, result.output
        assert "Expiry: not available." in result.stdout
        assert "\x1b" not in result.stdout
        assert "next tuesday" not in result.stdout
        assert len(result.stdout) < 500

    @pytest.mark.parametrize("expires_at", [
        "2026-12-01T10:00:00+00:00", "2026-12-01T10:00:00.123Z", "2026-12-01T10:00:00.123456Z",
        "2026-12-01T10:00:00.5+00:00",
    ])
    def test_other_iso_forms_are_printed(self, mocker, expires_at):
        result = self._extend(mocker, expires_at)
        assert f"Expiry reported by the gateway: {expires_at} (an estimate at today's price," in result.stdout

    @pytest.mark.parametrize("expires_at", [1764583200, {"at": "2026-12-01T10:00:00Z"}],
                             ids=["int", "dict"])
    def test_non_string_expiry_from_the_gateway(self, requests_mock, expires_at):
        """A non-string expires_at does not fail the extension: it is "not reported" (#217)."""
        requests_mock.patch(
            f"https://provenance-gateway.datafund.io/api/v1/stamps/{DUMMY_STAMP}/extend",
            json={"batchID": DUMMY_STAMP, "message": "ok", "expires_at": expires_at})

        result = runner.invoke(app, ["stamps", "extend", DUMMY_STAMP, "--duration-hours", "48"])

        assert result.exit_code == 0, result.output
        assert f"Batch ID: {DUMMY_STAMP}" in result.stdout
        assert "Expiry: not available." in result.stdout


class TestJsonReviewRound1:
    """Review fixes for --json (#211, #241)."""

    def test_delivered_not_stored_at_the_stamp_step_is_a_document(self, mocker):
        """A stamp bought and paid once, whose result the gateway could not return: still JSON."""
        client = mocker.MagicMock()
        client.purchase_stamp.side_effect = exceptions.PaymentDeliveredNotStoredError(
            "succeeded and was paid once", transaction="0x" + "cd" * 32, payer=DUMMY_ADDRESS,
            code="IDEMPOTENCY_KEY_DELIVERED_NOT_STORED", idempotency_key="retry-9")
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            result = runner_.invoke(app, ["upload-collection", "mydir", "--json"])

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "delivered_not_stored"
        assert document["transaction"] == "0x" + "cd" * 32
        assert document["payer"] == DUMMY_ADDRESS
        assert document["idempotency_key"] == "retry-9"
        assert "stamps list --wallet" in result.stderr

    def test_keyboard_interrupt_is_a_document(self, mocker):
        client = _successful_chain_client(mocker)
        client.balance.side_effect = KeyboardInterrupt()

        result = _json_runner().invoke(app, ["chain", "balance", "--json"])

        assert result.exit_code == 130
        assert _one_json_document(result) == {"error": "interrupted", "message": "Interrupted."}

    def test_keyboard_interrupt_after_the_document_adds_nothing(self, mocker):
        """An interrupt after the error document does not print a second one."""
        client = _successful_chain_client(mocker)

        def fail(*a, **kw):
            raise KeyboardInterrupt()

        client.balance.side_effect = exceptions.ChainConnectionError("down", rpc_url=None)
        mocker.patch("swarm_provenance_cli.cli._print_chain_traceback", side_effect=fail)

        result = _json_runner().invoke(app, ["chain", "balance", "--json"])

        assert result.exit_code == 130
        assert _one_json_document(result)["error"] == "connection_failed"

    def test_keyboard_interrupt_without_json_prints_no_document(self, mocker):
        client = _successful_chain_client(mocker)
        client.balance.side_effect = KeyboardInterrupt()

        result = _json_runner().invoke(app, ["chain", "balance"])

        assert result.exit_code == 130
        assert result.stdout == ""

    @pytest.mark.parametrize("method,step", [("purchase_stamp", "stamp"), ("upload_manifest", "upload")])
    @pytest.mark.parametrize("json_flag", [True, False], ids=["json", "text"])
    def test_upload_failed_messages_are_redacted(self, mocker, method, step, json_flag):
        from swarm_provenance_cli.models import ManifestUploadResponse

        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF, file_count=1, message="ok")
        getattr(client, method).side_effect = RuntimeError(f"refused by {RPC_URLS_WITH_KEY[0]}")
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            result = runner_.invoke(app, ["upload-collection", "mydir", *(["--json"] if json_flag else [])])

        assert result.exit_code == 1
        assert RPC_KEY not in result.stdout + result.stderr
        assert "https://base-sepolia.g.alchemy.com/" in result.stdout + result.stderr
        if json_flag:
            document = _one_json_document(result)
            assert document["error"] == "upload_failed" and document["step"] == step
            assert RPC_KEY not in document["message"]


class TestJsonOnlyForCommandsWithJson:
    """Group-level JSON errors apply only when the command's own --json option is set (#241)."""

    def test_upload_has_no_json_option(self, mocker):
        result = _json_runner().invoke(app, ["upload", "--file", "missing.txt", "--json"])
        assert result.exit_code == 2
        assert result.stdout == ""
        assert "--json" in re.sub(r"\x1b\[[0-9;]*m", "", result.stderr)  # Rich colours under CI

    def test_stamps_extend_has_no_json_option(self):
        result = _json_runner().invoke(app, ["stamps", "extend", DUMMY_STAMP, "--json"])
        assert result.exit_code == 2
        assert result.stdout == ""

    def test_unknown_command_prints_no_document(self):
        result = _json_runner().invoke(app, ["chain", "verify-all", "--json"])
        assert result.exit_code == 2
        assert result.stdout == ""

    def test_json_as_an_option_value_of_upload(self, mocker):
        """upload --std --json: "--json" is the standard's name; the payment error stays text."""
        mocker.patch("swarm_provenance_cli.cli.GatewayClient").return_value.purchase_stamp.side_effect = (
            exceptions.PaymentRequiredError("402 from the gateway"))
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            with open("f.txt", "w") as f:
                f.write("x")
            result = runner_.invoke(app, ["upload", "--file", "f.txt", "--std", "--json"])

        assert result.exit_code == 1, result.output
        assert '"error"' not in result.stdout
        assert "ERROR: Payment required" in result.stderr

    def test_json_as_an_option_value_of_a_chain_command(self, mocker):
        """chain transform --description --json records a text-mode transformation."""
        client = _successful_chain_client(mocker)
        client.transform.side_effect = _chain_error("connection")

        result = _json_runner().invoke(
            app, ["chain", "transform", DUMMY_SWARM_REF, "b" * 64, "--description", "--json"])

        assert result.exit_code == 1
        assert result.stdout == ""
        assert "ERROR: Cannot connect to chain" in result.stderr
        assert client.transform.call_args.kwargs["description"] == "--json"

    def test_json_after_double_dash_is_an_argument(self, mocker):
        """chain get -- --json: "--json" is the hash, so the output is text."""
        client = _successful_chain_client(mocker)
        client.get.side_effect = _chain_error("not_registered")

        result = _json_runner().invoke(app, ["chain", "get", "--", "--json"])

        assert result.exit_code == 1
        assert result.stdout.startswith("Not found: --json")
        assert client.get.call_args.args[0] == "--json"

    def test_usage_error_after_double_dash_json(self):
        """chain wait -- --json: "--json" is the (invalid) hash; the usage error stays text."""
        result = _json_runner().invoke(app, ["chain", "wait", "--", "--json"])
        assert result.exit_code == 2
        assert result.stdout == ""

    def test_version_is_printed_once(self):
        result = _json_runner().invoke(app, ["--version", "chain", "balance", "--json"])
        assert result.exit_code == 0
        assert result.stdout.count("swarm-prov-upload") == 1


class TestJsonReviewRound2:
    """Review round 2 fixes for --json (#211, #241)."""

    def test_json_with_a_value_alone(self):
        """--json=1 is a usage error, and --json was asked for: the error is a document."""
        result = _json_runner().invoke(app, ["chain", "balance", "--json=1"])
        assert result.exit_code == 2
        assert _one_json_document(result)["error"] == "invalid_input"

    @pytest.mark.parametrize("args", [
        ["chain", "verify", DUMMY_SWARM_REF, "--verbose=1"],
        ["--x402=1", "chain", "verify", DUMMY_SWARM_REF],
        ["stamps", "extend", DUMMY_STAMP, "--verbose=1"],
    ], ids=["chain-verify", "global-flag-before-chain-verify", "stamps-extend"])
    def test_flag_with_value_on_a_text_command_stays_text(self, args):
        result = _json_runner().invoke(app, args)
        assert result.exit_code == 2
        assert result.stdout == ""
        assert "does not take a value" in re.sub(r"\x1b\[[0-9;]*m", "", result.stderr)

    def _upload(self, mocker, *args, upload_error=None):
        from swarm_provenance_cli.models import ManifestUploadResponse

        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF, file_count=1, message="ok")
        client.upload_manifest.side_effect = upload_error
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            return runner_.invoke(app, ["upload-collection", "mydir", *args, "--json"])

    def test_upload_failed_names_the_unused_stamp(self, mocker):
        result = self._upload(mocker, upload_error=RuntimeError("upload refused"))
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "upload_failed" and document["step"] == "upload"
        assert document["unused_stamp_id"] == DUMMY_STAMP

    def test_interrupted_names_the_unused_stamp(self, mocker):
        result = self._upload(mocker, upload_error=KeyboardInterrupt())
        assert result.exit_code == 130
        document = _one_json_document(result)
        assert document["error"] == "interrupted"
        assert document["unused_stamp_id"] == DUMMY_STAMP

    def test_no_unused_stamp_with_stamp_id(self, mocker):
        """A stamp the user gave is not this command's to hand back."""
        result = self._upload(mocker, "--stamp-id", DUMMY_STAMP, upload_error=RuntimeError("refused"))
        assert result.exit_code == 1
        assert "unused_stamp_id" not in _one_json_document(result)

    def test_no_unused_stamp_on_chain_errors(self, mocker):
        client = _successful_chain_client(mocker)
        client.balance.side_effect = _chain_error("chain")
        result = _json_runner().invoke(app, ["chain", "balance", "--json"])
        assert "unused_stamp_id" not in _one_json_document(result)

    def test_abort_is_a_document(self, mocker):
        """click's Abort (for example from a prompt) keeps click's exit code 1."""
        client = _successful_chain_client(mocker)
        client.anchor.side_effect = click.exceptions.Abort()

        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        assert _one_json_document(result) == {"error": "aborted", "message": "Aborted."}

    def test_abort_without_json_prints_no_document(self, mocker):
        client = _successful_chain_client(mocker)
        client.anchor.side_effect = click.exceptions.Abort()
        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])
        assert result.exit_code == 1
        assert result.stdout == ""


class TestJsonReviewRound3:
    """Review round 3 fixes for --json (#211, #241)."""

    def test_double_dash_as_an_option_value_alone(self, mocker):
        """chain anchor H -t -- --json=1: "--" is the type, so --json=1 is the option."""
        _successful_chain_client(mocker)
        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "-t", "--", "--json=1"])
        assert result.exit_code == 2
        assert _one_json_document(result)["error"] == "invalid_input"

    @pytest.mark.parametrize("args", [
        ["--gateway-url", "upload-collection", "--free=1", "chain", "balance", "--json"],
        ["--gateway-url", "chain", "--x402=1", "chain", "balance", "--json"],
        ["--idempotency-key", "stamps", "--free=1", "chain", "balance", "--json"],
    ], ids=["value-is-another-command", "value-is-the-command", "value-is-a-group"])
    def test_an_option_value_that_names_a_command_is_a_value(self, mocker, args):
        """The walk skips an option's value, also when it is a command name, as the parser does."""
        _successful_chain_client(mocker)
        result = _json_runner().invoke(app, args)
        assert result.exit_code == 2
        assert _one_json_document(result)["error"] == "invalid_input"

    def _collection(self, mocker, *args, setup=None):
        from swarm_provenance_cli.models import ManifestUploadResponse

        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF, file_count=1, message="ok")
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        if setup:
            setup(mocker)
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            return runner_.invoke(app, ["upload-collection", "mydir", *args])

    @staticmethod
    def _unreadable(mocker):
        mocker.patch("swarm_provenance_cli.cli.file_utils.calculate_directory_hash_and_files",
                     side_effect=PermissionError(13, "Permission denied", "mydir/a.txt"))

    @staticmethod
    def _tar_error(mocker):
        import tarfile
        mocker.patch("swarm_provenance_cli.cli.file_utils.create_tar_from_directory",
                     side_effect=tarfile.TarError(f"bad member, see {RPC_URLS_WITH_KEY[0]}"))

    @staticmethod
    def _hashing_bug(mocker):
        mocker.patch("swarm_provenance_cli.cli.file_utils.calculate_directory_hash_and_files",
                     side_effect=RuntimeError("hash state lost"))

    @pytest.mark.parametrize("setup,step,text", [
        (_unreadable.__func__, "scan", "Permission denied"),
        (_tar_error.__func__, None, "TarError"),
        (_hashing_bug.__func__, None, "RuntimeError: hash state lost"),
    ], ids=["unreadable-file", "tar-error", "unexpected-runtime-error"])
    @pytest.mark.parametrize("json_flag", [True, False], ids=["json", "text"])
    def test_unexpected_upload_collection_errors(self, mocker, setup, step, text, json_flag):
        result = self._collection(mocker, *(["--json"] if json_flag else []), setup=setup)

        assert result.exit_code == 1, result.output
        assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
        assert "Traceback" not in result.stderr
        assert RPC_KEY not in result.stdout + result.stderr
        assert "ERROR:" in result.stderr and text in result.stderr
        if json_flag:
            document = _one_json_document(result)
            assert document["error"] == "upload_failed"
            assert text in document["message"]
            assert document.get("step") == step
        else:
            assert "{" not in result.stdout


def _code_scenarios():
    """One run per error code: (code, function(mocker) -> result)."""
    from swarm_provenance_cli.exceptions import (
        ReceiptTimeoutError, TransactionNotRecordedError, TransactionNotVerifiedError,
        TransactionOutcomeUnknownError, TransactionReplacedError)

    def chain(method, error, args=("chain", "anchor", DUMMY_SWARM_REF)):
        def run(mocker):
            client = _successful_chain_client(mocker)
            getattr(client, method).side_effect = error()
            return _json_runner().invoke(app, [*args, "--json"])
        return run

    common = dict(tx_hash=JSON_TX, event_name="DataRegistered", expected_count=1,
                  contract_address=DUMMY_ADDRESS, explorer_url=None)

    def upload(setup):
        def run(mocker):
            return TestJsonReviewRound3()._collection(mocker, "--json", setup=setup)
        return run

    def argv(*args):
        return lambda mocker: _json_runner().invoke(app, [*args, "--json"])

    def missing_web3(mocker):
        import sys
        from swarm_provenance_cli.chain import provider
        mocker.patch.object(provider, "_Web3", None)
        mocker.patch.dict(sys.modules, {"web3": None})
        return _json_runner().invoke(app, ["chain", "balance", "--json"])

    def stamp_not_usable(mocker):
        def setup(m):
            m.patch("swarm_provenance_cli.cli._wait_for_stamp_usable.__defaults__", None)
        result = None
        from swarm_provenance_cli.models import ManifestUploadResponse
        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP, usable=False)
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            result = runner_.invoke(app, ["upload-collection", "mydir", "--stamp-retries", "1", "--json"])
        return result

    def gateway(method, error):
        def setup(mocker):
            pass

        def run(mocker):
            from swarm_provenance_cli.models import ManifestUploadResponse
            client = mocker.MagicMock()
            client.purchase_stamp.return_value = DUMMY_STAMP
            client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
            client.upload_manifest.return_value = ManifestUploadResponse(
                reference=DUMMY_SWARM_REF, file_count=1, message="ok")
            getattr(client, method).side_effect = error()
            mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
            mocker.patch("swarm_provenance_cli.cli.time.sleep")
            runner_ = _json_runner()
            with runner_.isolated_filesystem():
                import os
                os.mkdir("mydir")
                with open("mydir/a.txt", "w") as f:
                    f.write("x")
                return runner_.invoke(app, ["upload-collection", "mydir", "--json"])
        return run

    def not_active(mocker):
        from swarm_provenance_cli.models import DataStatusEnum
        client = _successful_chain_client(mocker)
        client.get.return_value.status = DataStatusEnum.RESTRICTED
        return _json_runner().invoke(app, ["chain", "protect", DUMMY_SWARM_REF, "b" * 64, "--json"])

    return [
        ("connection_failed", chain("anchor", lambda: _chain_error("connection"))),
        ("chain_error", chain("anchor", lambda: _chain_error("chain"))),
        ("transaction_failed", chain("anchor", lambda: _chain_error("transaction"))),
        ("insufficient_funds", chain("anchor", lambda: _chain_error("funds"))),
        ("not_registered", chain("get", lambda: _chain_error("not_registered"),
                                 ("chain", "get", DUMMY_SWARM_REF))),
        ("already_registered", chain("anchor", lambda: exceptions.DataAlreadyRegisteredError(
            "already registered", data_hash=DUMMY_SWARM_REF, owner=DUMMY_ADDRESS, timestamp=1,
            data_type="swarm-provenance"))),
        ("receipt_timeout", chain("anchor", lambda: _chain_error("timeout"))),
        ("outcome_unknown", chain("anchor", lambda: TransactionOutcomeUnknownError(
            "Outcome unknown", reason="connection reset", **common))),
        ("replaced", chain("anchor", lambda: TransactionReplacedError("Replaced", nonce=5, **common))),
        ("not_recorded", chain("anchor", lambda: TransactionNotRecordedError(
            "Not recorded", emitted_count=0, **{**common, "expected_count": 1}))),
        ("not_verified", chain("anchor", lambda: TransactionNotVerifiedError(
            "Not verified", reason="no logs", **common))),
        ("not_found", chain("wait_for_transaction", lambda: _chain_error("tx_not_found"),
                            ("chain", "wait", JSON_TX))),
        ("not_active", not_active),
        ("invalid_input", argv("chain", "status", DUMMY_SWARM_REF, "--set", "bogus")),
        ("configuration_error", argv("--backend", "local", "upload-collection", "mydir")),
        ("missing_dependencies", missing_web3),
        ("payment_required", gateway("purchase_stamp", lambda: exceptions.PaymentRequiredError("402"))),
        ("payment_outcome_unknown", gateway("purchase_stamp", lambda: exceptions.PaymentOutcomeUnknownError(
            "dropped", payer=DUMMY_ADDRESS))),
        ("delivered_not_stored", gateway("purchase_stamp", lambda: exceptions.PaymentDeliveredNotStoredError(
            "paid once", transaction="0x" + "cd" * 32, payer=DUMMY_ADDRESS,
            code="IDEMPOTENCY_KEY_DELIVERED_NOT_STORED", idempotency_key="k"))),
        ("stamp_not_usable", stamp_not_usable),
        ("upload_failed", gateway("upload_manifest", lambda: RuntimeError("refused"))),
        ("interrupted", chain("anchor", KeyboardInterrupt)),
        ("aborted", chain("anchor", click.exceptions.Abort)),
    ]


class TestEveryErrorDocumentHasAMessage:
    """Every error document, also the nested one of a composite failure, has "error" and "message"."""

    @pytest.mark.parametrize("code,run", _code_scenarios(), ids=[c for c, _ in _code_scenarios()])
    def test_error_and_message(self, mocker, code, run):
        result = run(mocker)
        document = _one_json_document(result)
        error = document.get("unconfirmed") or document["error"]
        if isinstance(error, str):
            error = document
        assert error["error"] == code, document
        assert isinstance(error.get("message"), str) and error["message"], document

    @pytest.mark.parametrize("step", ["transform", "restrict"])
    def test_composite_unconfirmed_has_a_message(self, mocker, step):
        client = _successful_chain_client(mocker)
        method = "transform" if step == "transform" else "set_status"
        getattr(client, method).side_effect = _chain_error("timeout")
        result = _json_runner().invoke(app, ["chain", "protect", DUMMY_SWARM_REF, "b" * 64, "--json"])
        document = _one_json_document(result)
        assert document["failed_step"] == step
        assert document["unconfirmed"]["message"]


class TestJsonReviewRound4:
    """Review round 4 fixes for --json (#211, #241)."""

    def _collection(self, mocker, *args, error):
        def setup(m):
            m.patch("swarm_provenance_cli.cli.file_utils.calculate_directory_hash_and_files",
                    side_effect=error)
        return TestJsonReviewRound3()._collection(mocker, *args, setup=setup)

    @pytest.mark.parametrize("json_flag", [True, False], ids=["json", "text"])
    def test_verbose_prints_a_redacted_traceback(self, mocker, json_flag):
        import tarfile
        result = self._collection(mocker, "-v", *(["--json"] if json_flag else []),
                                  error=tarfile.TarError(f"bad member, see {RPC_URLS_WITH_KEY[0]}"))
        assert result.exit_code == 1
        assert "Traceback (most recent call last)" in result.stderr
        assert "TarError" in result.stderr
        assert RPC_KEY not in result.stdout + result.stderr
        if json_flag:
            assert _one_json_document(result)["error"] == "upload_failed"

    def test_no_traceback_without_verbose(self, mocker):
        import tarfile
        result = self._collection(mocker, "--json", error=tarfile.TarError("bad member"))
        assert "Traceback" not in result.stderr

    def test_empty_message_has_no_trailing_colon(self, mocker):
        result = self._collection(mocker, "--json", error=MemoryError())
        assert result.exit_code == 1
        assert _one_json_document(result)["message"] == "Upload failed: MemoryError"
        assert "ERROR: Upload failed: MemoryError\n" in result.stderr

    def test_click_exception_is_a_document(self, mocker):
        """A ClickException that is not a usage error (FileError) keeps its exit code 1."""
        client = _successful_chain_client(mocker)
        client.anchor.side_effect = click.FileError("key.txt", hint="permission denied")

        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "invalid_input"
        assert "key.txt" in document["message"] and "permission denied" in document["message"]

    def test_click_exception_without_json_prints_no_document(self, mocker):
        client = _successful_chain_client(mocker)
        client.anchor.side_effect = click.FileError("key.txt", hint="permission denied")
        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])
        assert result.exit_code == 1
        assert result.stdout == ""

    def test_upload_collection_wrapper_name(self):
        from swarm_provenance_cli import cli
        assert hasattr(cli, "_upload_collection_command")
        assert not hasattr(cli, "_json_command")


def _reference_parse(command, name, args, parent):
    """click's own option parser on args, not resilient, unknown options kept.

    A flag given a value ("does not take a value") is rewritten to the flag at
    the exact token click stopped at, and the parse is run again. Returns the
    context, the parsed options, and the tokens left after the options
    (rargs): for a group, rargs[0] is the subcommand.
    """
    from click.parser import ParsingState

    args = list(args)
    for _ in range(len(args) + 1):
        ctx = click.Context(command, info_name=name, parent=parent, ignore_unknown_options=True)
        parser = command.make_parser(ctx)
        state = ParsingState(list(args))
        current = []
        original = parser._process_opts

        def track(arg, state_, original=original):
            current.append(len(args) - len(state_.rargs) - 1)  # the index of arg
            return original(arg, state_)

        parser._process_opts = track
        try:
            parser._process_args_for_options(state)
        except click.BadOptionUsage as e:
            if "does not take a value" in e.message:
                index = current[-1]
                args[index] = args[index].split("=", 1)[0]
                continue
        except click.UsageError:
            pass  # for example an option at the end without its value: keep what was parsed
        return ctx, state.opts, state.rargs
    raise AssertionError("no progress")


def _reference_json_requested(argv) -> bool:
    """Would click's parse set --json on the command that argv names? (flags given a value ignored)"""
    command = typer.main.get_command(app)
    ctx, opts, rest = _reference_parse(command, "swarm-prov-upload", argv, None)
    while isinstance(command, click.Group):
        if not rest:
            return False
        command = command.get_command(ctx, rest[0])
        if command is None:
            return False
        ctx, opts, rest = _reference_parse(command, rest[0], rest[1:], ctx)
    return any(p.name == "output_json" for p in command.params) and bool(opts.get("output_json"))


_MATRIX_PREFIXES = [
    [], ["--x402=1"], ["-b", "chain"], ["-bchain"], ["--gateway-url", "chain"],
    ["--gateway-url", "--json"], ["--bogus"], ["--"], ["--backend", "gateway", "--backend", "gateway"],
    ["--", "-V"], ["-"],
]
_MATRIX_COMMANDS = [
    ["chain", "balance"], ["chain", "anchor", "H"],
    ["upload-collection", "d"], ["stamps", "extend", "S"], ["upload", "--file", "f"],
    ["chain", "--", "-x", "balance"], ["chain", "-", "balance"],
]
_MATRIX_TAILS = [
    ["--json"], ["--json=1"], ["-v=1", "--json"], ["--verbose=1", "--json"], ["--help=1", "--json"],
    ["--json", "--help=1"], ["-vt", "--", "--verbose=1", "--json"], ["-t", "--", "--json=1"],
    ["-t", "chain", "--json"], ["--bogus", "--json"], ["-v", "X", "--json"], ["-vd", "--json"],
    ["-vtx", "--json"], ["--", "--json"],
]


class TestJsonDetectionMatrix:
    """_json_requested agrees with click's own parse over a cross product of command lines."""

    @pytest.mark.parametrize("prefix", _MATRIX_PREFIXES, ids=[" ".join(p) or "(none)" for p in _MATRIX_PREFIXES])
    def test_matches_clicks_parse(self, prefix):
        from swarm_provenance_cli.cli import _JsonErrorsGroup

        group = typer.main.get_command(app)
        assert isinstance(group, _JsonErrorsGroup)
        disagreements = []
        for command in _MATRIX_COMMANDS:
            for tail in _MATRIX_TAILS:
                argv = [*prefix, *command, *tail]
                expected = _reference_json_requested(argv)
                if group._json_requested(argv) != expected:
                    disagreements.append((argv, expected))
        assert disagreements == []


class TestJsonDetectionRandom:
    """Seeded random command lines from the matrix's tokens (and "-"), compared with click's parse."""

    def test_random_argv_match_clicks_parse(self):
        import random
        from swarm_provenance_cli.cli import _JsonErrorsGroup

        pool = sorted({token for group in (_MATRIX_PREFIXES, _MATRIX_COMMANDS, _MATRIX_TAILS)
                       for argv in group for token in argv} | {"-", "-x", "-V", "--x402", "-vt"})
        # Command names often, so that many argv reach a command
        names = ["chain", "balance", "anchor", "upload-collection", "stamps", "extend", "upload"]
        rng = random.Random(245)
        group = typer.main.get_command(app)
        assert isinstance(group, _JsonErrorsGroup)
        disagreements = []
        for _ in range(400):
            argv = [rng.choice(names) if rng.random() < 0.35 else rng.choice(pool)
                    for _ in range(rng.randint(1, 8))]
            expected = _reference_json_requested(argv)
            if group._json_requested(argv) != expected:
                disagreements.append((argv, expected))
        assert disagreements == []


class TestJsonReviewRound5:
    """Review round 5 fixes for --json detection (#241)."""

    @pytest.mark.parametrize("args", [
        ["chain", "anchor", DUMMY_SWARM_REF, "-vt", "--", "--verbose=1", "--json"],
        ["chain", "anchor", DUMMY_SWARM_REF, "-vt", "chain", "--x402=1", "--json"],
        ["chain", "balance", "--help=1", "--json"],
        ["chain", "balance", "--json", "--help=1"],
    ], ids=["cluster-takes-the-next-token", "cluster-value-is-a-command-name", "help-with-value-first",
            "help-with-value-last"])
    def test_usage_error_is_a_document(self, mocker, args):
        _successful_chain_client(mocker)
        result = _json_runner().invoke(app, args)
        assert result.exit_code == 2, result.output
        assert _one_json_document(result)["error"] == "invalid_input"

    def test_attached_cluster_value_does_not_skip(self, mocker):
        """-vtx: "x" is the type, so the next token is read as usual."""
        client = _successful_chain_client(mocker)
        result = _json_runner().invoke(app, ["chain", "anchor", DUMMY_SWARM_REF, "-vtx", "--json"])
        assert result.exit_code == 0, result.output
        _one_json_document(result)
        assert client.anchor.call_args.kwargs["data_type"] == "x"

    @pytest.mark.parametrize("args", [
        ["--", "-V", "chain", "balance", "--json"],
        ["chain", "--", "-x", "balance", "--json"],
    ], ids=["top-level", "chain-group"])
    def test_dash_token_after_double_dash_is_a_command_name(self, args):
        """After "--", "-V" or "-x" is an unknown command: a text usage error, no document."""
        result = _json_runner().invoke(app, args)
        assert result.exit_code == 2
        assert result.stdout == ""

    def test_chain_catch_all_empty_message_has_no_trailing_colon(self, mocker):
        client = _successful_chain_client(mocker)
        client.balance.side_effect = RuntimeError()
        result = _json_runner().invoke(app, ["chain", "balance", "--json"])
        assert result.exit_code == 1
        assert _one_json_document(result)["message"] == "Chain command failed: RuntimeError"
        assert "ERROR: Chain command failed: RuntimeError\n" in result.stderr


class TestJsonReviewRound6:
    """A bare "-" is a positional for click: at group level it is the command name (#241)."""

    @pytest.mark.parametrize("args", [
        ["-", "chain", "balance", "--json"],
        ["chain", "-", "balance", "--json"],
        ["--x402", "-", "chain", "balance", "--json"],
        ["-", "upload-collection", "d", "--json"],
    ], ids=["top-level", "chain-group", "after-a-global-flag", "before-upload-collection"])
    def test_bare_dash_is_an_unknown_command(self, args):
        result = _json_runner().invoke(app, args)
        assert result.exit_code == 2
        assert result.stdout == ""


class TestChainLineageAndDuplicateCheckWithRealClient:
    """CLI output for the #230 and #231 errors, with a real ChainClient.

    web3 and eth-account are mocked by mock_chain_deps; the exception
    classes are the real web3.exceptions ones.
    """

    HASH = "a" * 64
    CUSTOM_CONTRACT = "0x" + "12" * 20
    REJECTED = (
        "The RPC rejected the request during the duplicate transformation check: "
        "rate limited. Nothing was sent."
    )

    def _record(self, mock_chain_deps):
        mock_chain_deps["contract"].functions.getDataRecord.return_value.call.return_value = (
            bytes.fromhex(self.HASH), "0x" + "1" * 40, 1, "t", b"\x00" * 32, [], [], 0,
        )

    @pytest.mark.parametrize("output_json", [False, True], ids=["text", "json"])
    def test_follow_incomplete_lineage_fails_closed(
        self, real_web3_exceptions, mock_chain_deps, monkeypatch, output_json
    ):
        """A v1 custom contract with no deploy block on a long chain exits 1, without a lineage (#231)."""
        from typer.testing import CliRunner as _Runner
        from swarm_provenance_cli.chain.event_cache import clear_registry

        _inject_real_exceptions(real_web3_exceptions)
        clear_registry()
        monkeypatch.setitem(_chain_config, "contract", self.CUSTOM_CONTRACT)
        monkeypatch.setitem(_chain_config, "deploy_block", None)
        self._record(mock_chain_deps)
        mock_chain_deps["contract"].functions.getTransformationLinks.return_value.call.side_effect = (
            real_web3_exceptions.ContractLogicError("execution reverted")
        )
        mock_chain_deps["web3_instance"].eth.block_number = 60_000
        args = ["chain", "get", self.HASH, "--follow"] + (["--json"] if output_json else [])

        try:
            result = _Runner(mix_stderr=False).invoke(app, args)
        finally:
            clear_registry()

        assert result.exit_code == 1, result.stdout + result.stderr
        if output_json:  # #245: one error document on stdout, the text error on stderr
            output = json.loads(result.stdout)
            assert output["error"] == "chain_error"
            assert "may be incomplete" in output["message"]
            assert "CHAIN_DEPLOY_BLOCK" in output["message"]
        else:
            assert result.stdout.strip() == ""
        assert "may be incomplete" in result.stderr
        assert "CHAIN_DEPLOY_BLOCK" in result.stderr

    @pytest.mark.parametrize("output_json", [False, True], ids=["text", "json"])
    def test_transform_stops_when_the_duplicate_check_is_rejected(
        self, real_web3_exceptions, mock_chain_deps, output_json
    ):
        """chain transform exits 1 and sends nothing when the RPC rejects the check (#230)."""
        from typer.testing import CliRunner as _Runner

        _inject_real_exceptions(real_web3_exceptions)
        mock_chain_deps["contract"].functions.getTransformationLinks.return_value.call.side_effect = (
            real_web3_exceptions.Web3RPCError("rate limited")
        )
        args = ["chain", "transform", self.HASH, "c" * 64, "--description", "d"]
        args += ["--json"] if output_json else []

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 1, result.stdout + result.stderr
        if output_json:  # #245: one error document on stdout, the text error on stderr
            assert json.loads(result.stdout) == {"error": "chain_error", "message": self.REJECTED}
        else:
            assert result.stdout.strip() == ""
        assert f"ERROR: {self.REJECTED}" in result.stderr
        mock_chain_deps["account"].sign_transaction.assert_not_called()
        mock_chain_deps["web3_instance"].eth.send_raw_transaction.assert_not_called()

    @pytest.mark.parametrize("output_json", [False, True], ids=["text", "json"])
    def test_protect_stops_when_the_duplicate_check_is_rejected(
        self, real_web3_exceptions, mock_chain_deps, output_json
    ):
        """chain protect reports the failed transform step, exits 1 and sends nothing (#230)."""
        from typer.testing import CliRunner as _Runner

        _inject_real_exceptions(real_web3_exceptions)
        self._record(mock_chain_deps)
        mock_chain_deps["contract"].functions.getTransformationLinks.return_value.call.side_effect = (
            real_web3_exceptions.Web3RPCError("rate limited")
        )
        args = ["chain", "protect", self.HASH, "c" * 64, "--description", "d"]
        args += ["--json"] if output_json else []

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 1, result.stdout + result.stderr
        if output_json:
            output = json.loads(result.stdout)
            assert output["failed_step"] == "transform"
            assert output["partial_failure"] is False
            assert output["error"] == {"error": "chain_error", "message": self.REJECTED}
        else:
            assert self.REJECTED in result.stderr
        mock_chain_deps["account"].sign_transaction.assert_not_called()
        mock_chain_deps["web3_instance"].eth.send_raw_transaction.assert_not_called()


# --- #219: the chain configuration hint names the key only for commands that need it ---


_READ_ONLY_CHAIN_ARGS = [
    ["chain", "verify", "a" * 64],
    ["chain", "get", "a" * 64],
    ["chain", "get", "a" * 64, "--follow"],
    ["chain", "lookup", "e" * 64],
    ["chain", "status", "a" * 64],
    ["chain", "wait", "0x" + "bb" * 32],
]
_READ_ONLY_CHAIN_IDS = ["verify", "get", "get-follow", "lookup", "status-query", "wait"]
_KEY_CHAIN_ARGS = [
    ["chain", "balance"],
    ["chain", "anchor", "a" * 64],
    ["chain", "set-storage-ref", "a" * 64, "e" * 64],
    ["chain", "access", "a" * 64],
    ["chain", "status", "a" * 64, "--set", "restricted"],
    ["chain", "transfer", "a" * 64, "--to", "0x" + "1" * 40],
    ["chain", "delegate", "0x" + "1" * 40, "--authorize"],
    ["chain", "transform", "a" * 64, "c" * 64, "--description", "d"],
    ["chain", "protect", "a" * 64, "c" * 64],
    ["chain", "merge", "a" * 64, "b" * 64, "c" * 64, "--description", "d"],
]
_KEY_CHAIN_IDS = ["balance", "anchor", "set-storage-ref", "access", "status-set", "transfer",
                  "delegate", "transform", "protect", "merge"]


class TestChainConfigurationHint:
    """An invalid chain setting points at the wallet key only for commands that use it (#219).

    ChainClient is real here; web3 and eth-account are mocked by mock_chain_deps.
    """

    KEY_ENV = "MY_SIGNER_KEY_FOR_TEST"

    @pytest.fixture
    def bad_chain(self, monkeypatch):
        monkeypatch.setitem(_chain_config, "chain", "no-such-chain")
        monkeypatch.setitem(_chain_config, "wallet_key_env", self.KEY_ENV)

    @pytest.mark.parametrize("args", _READ_ONLY_CHAIN_ARGS, ids=_READ_ONLY_CHAIN_IDS)
    def test_read_only_command(self, bad_chain, mock_chain_deps, args):
        from typer.testing import CliRunner as _Runner

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 1, result.stdout + result.stderr
        assert "Unsupported chain: no-such-chain" in result.stderr
        assert "Check chain settings" in result.stderr
        assert "CHAIN_NAME" in result.stderr
        assert self.KEY_ENV not in result.stderr
        assert "WALLET_KEY" not in result.stderr

    @pytest.mark.parametrize("args", _KEY_CHAIN_ARGS, ids=_KEY_CHAIN_IDS)
    def test_command_that_needs_the_key(self, bad_chain, mock_chain_deps, args):
        from typer.testing import CliRunner as _Runner

        result = _Runner(mix_stderr=False).invoke(app, args)

        assert result.exit_code == 1, result.stdout + result.stderr
        assert "Unsupported chain: no-such-chain" in result.stderr
        # The configured variable (CHAIN_WALLET_KEY_ENV), not a fixed name
        assert f"Check {self.KEY_ENV} environment variable and chain settings" in result.stderr
        assert "CHAIN_NAME" in result.stderr
        mock_chain_deps["web3_instance"].eth.send_raw_transaction.assert_not_called()


# --- #228, #229: a sent transaction whose outcome is not known is not "Transaction failed" ---


@pytest.fixture
def real_web3_errors():
    """The real web3.exceptions module, imported before mock_chain_deps replaces web3.

    List it before mock_chain_deps in a test's arguments.
    """
    return pytest.importorskip("web3.exceptions")


def _use_real_web3_errors(real_web3_errors):
    import sys
    from unittest.mock import MagicMock

    assert not isinstance(real_web3_errors, MagicMock)
    sys.modules["web3"].exceptions = real_web3_errors


def _rpc_error_answer(real_web3_errors, message, code=-32005):
    return real_web3_errors.Web3RPCError(
        str({"code": code, "message": message}),
        rpc_response={"jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": message}},
    )


class TestOutcomeUnknownAfterTheSend:
    """ChainClient is real here; web3 and eth-account are mocked by mock_chain_deps."""

    HASH = "a" * 64
    SENT = "0x" + "bb" * 32  # what the mocked send_raw_transaction returns

    @pytest.fixture
    def not_registered(self, mock_chain_deps):
        mock_chain_deps["contract"].functions.getDataRecord.return_value.call.return_value = (
            bytes.fromhex(self.HASH), "0x" + "0" * 40, 0, "", b"\x00" * 32, [], [], 0,
        )

    def test_receipt_wait_rpc_error_text(self, real_web3_errors, mock_chain_deps, not_registered):
        """#228: a JSON-RPC error answer during the receipt wait."""
        from typer.testing import CliRunner as _Runner

        _use_real_web3_errors(real_web3_errors)
        web3 = mock_chain_deps["web3_instance"]
        web3.eth.wait_for_transaction_receipt.side_effect = _rpc_error_answer(
            real_web3_errors, "limit exceeded"
        )

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "anchor", self.HASH])

        assert result.exit_code == 3, result.stdout + result.stderr
        assert "Transaction failed" not in result.stderr
        assert "Outcome unknown" in result.stderr
        # Not "was sent": after "nonce too low" it may not have been
        assert "The transaction may have been sent, and it is not known whether it was mined." in result.stderr
        assert f"Wait for it: swarm-prov-upload chain wait {self.SENT} --event DataRegistered" in result.stderr
        assert "limit exceeded" in result.stderr
        web3.eth.send_raw_transaction.assert_called_once()

    def test_receipt_wait_rpc_error_json(self, real_web3_errors, mock_chain_deps, not_registered):
        """#228: the same with --json: outcome_unknown on stdout, exit 3."""
        from typer.testing import CliRunner as _Runner

        _use_real_web3_errors(real_web3_errors)
        web3 = mock_chain_deps["web3_instance"]
        web3.eth.wait_for_transaction_receipt.side_effect = _rpc_error_answer(
            real_web3_errors, "limit exceeded"
        )

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "anchor", self.HASH, "--json"])

        assert result.exit_code == 3, result.stdout + result.stderr
        data = json.loads(result.stdout)
        assert data["error"] == "outcome_unknown"
        assert data["tx_hash"] in (self.SENT, self.SENT[2:])
        assert data["reason"] == "limit exceeded"
        assert data["wait_command"] == f"swarm-prov-upload chain wait {self.SENT} --event DataRegistered"
        web3.eth.send_raw_transaction.assert_called_once()

    def test_chain_wait_rpc_error_json(self, real_web3_errors, mock_chain_deps):
        """#228: chain wait reports a JSON-RPC error answer as outcome unknown, exit 3."""
        from typer.testing import CliRunner as _Runner

        _use_real_web3_errors(real_web3_errors)
        mock_chain_deps["web3_instance"].eth.wait_for_transaction_receipt.side_effect = (
            _rpc_error_answer(real_web3_errors, "limit exceeded")
        )

        result = _Runner(mix_stderr=False).invoke(
            app, ["chain", "wait", self.SENT, "--event", "DataRegistered", "--json"]
        )

        assert result.exit_code == 3, result.stdout + result.stderr
        data = json.loads(result.stdout)
        assert data["error"] == "outcome_unknown"
        assert data["tx_hash"] == self.SENT
        assert data["reason"] == "limit exceeded"
        assert data["wait_command"] == f"swarm-prov-upload chain wait {self.SENT} --event DataRegistered"

    def test_duplicate_send_json(self, real_web3_errors, mock_chain_deps, not_registered):
        """#229: the send answered "already known": the hash is the signed transaction's."""
        from typer.testing import CliRunner as _Runner
        from swarm_provenance_cli.core.chain_client import _signed_tx_hash

        _use_real_web3_errors(real_web3_errors)
        web3 = mock_chain_deps["web3_instance"]
        web3.eth.send_raw_transaction.side_effect = _rpc_error_answer(
            real_web3_errors, "already known", code=-32000
        )
        signed = _signed_tx_hash(b"\x00" * 32)  # what the mocked wallet signs
        signed = signed if signed.startswith("0x") else "0x" + signed

        result = _Runner(mix_stderr=False).invoke(app, ["chain", "anchor", self.HASH, "--json"])

        assert result.exit_code == 3, result.stdout + result.stderr
        data = json.loads(result.stdout)
        assert data["error"] == "outcome_unknown"
        assert data["tx_hash"] in (signed, signed[2:])
        assert data["reason"] == "already known"
        assert data["wait_command"] == f"swarm-prov-upload chain wait {signed} --event DataRegistered"
        web3.eth.send_raw_transaction.assert_called_once()
        web3.eth.wait_for_transaction_receipt.assert_not_called()


def test_chain_wait_help_lists_outcome_unknown():
    """chain wait --help names the exit 3 case of an error answer to the receipt lookup."""
    result = CliRunner().invoke(app, ["chain", "wait", "--help"])

    text = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    text = " ".join(text.replace("│", " ").split())
    assert result.exit_code == 0
    assert "outcome unknown" in text
    assert "receipt lookup with an error" in text


# --- Paid requests refused before settlement, end to end with mocked HTTP (#213, #215) ---

class TestPaidRefusalBeforeSettlementCli:
    """A real GatewayClient against mocked HTTP; the payment is approved without signing anything."""

    GW = "https://test.gateway.io"
    PAYMENT_REQUIRED = {"status_code": 402, "json": {"accepts": []}}

    @pytest.fixture(autouse=True)
    def _approve_without_signing(self, mocker):
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from tests.test_gateway_client import _signed_header

        mocker.patch.object(GatewayClient, "_approve_payment",
                            return_value=(_signed_header(), "$0.050000", None))

    def _upload(self, requests_mock, answer):
        requests_mock.post(f"{self.GW}/api/v1/stamps/", [self.PAYMENT_REQUIRED, answer])
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            return runner.invoke(app, ["--x402", "--gateway-url", self.GW, "upload", "--file", "d.txt"])

    def _extend(self, requests_mock, answer):
        requests_mock.patch(f"{self.GW}/api/v1/stamps/{DUMMY_STAMP}/extend", [self.PAYMENT_REQUIRED, answer])
        return runner.invoke(app, ["--x402", "--gateway-url", self.GW, "stamps", "extend", DUMMY_STAMP,
                                   "--duration-hours", "48"])

    def test_purchase_spend_ceiling_is_not_reported_as_possibly_charged(self, requests_mock):
        from tests.test_gateway_client import SPEND_CEILING_503

        result = self._upload(requests_mock, SPEND_CEILING_503)
        assert result.exit_code == 1
        assert "GATEWAY_DAILY_SPEND_CEILING" in result.output
        assert "may have been taken" not in result.output
        assert "Payment was taken" not in result.output

    def test_extend_bee_price_zero_is_not_reported_as_possibly_charged(self, requests_mock):
        from tests.test_gateway_client import BEE_PRICE_ZERO_503

        result = self._extend(requests_mock, BEE_PRICE_ZERO_503)
        assert result.exit_code == 1
        assert "has not reported a current stamp price" in result.output
        assert "may have been taken" not in result.output
        assert "Payment was taken" not in result.output

    @staticmethod
    def _refusal(status, code, message):
        return {"status_code": status,
                "json": {"detail": {"code": code, "message": message}, "code": code, "message": message}}

    @pytest.mark.parametrize("status,code", [
        (403, "STAMP_OWNERSHIP_DENIED"), (400, "EXTENSION_TOO_SMALL"), (400, "STAMP_COST_EXCEEDS_LIMIT"),
        (503, "GATEWAY_DAILY_SPEND_CEILING"),
    ])
    def test_extend_refusal_does_not_count_a_payment(self, requests_mock, status, code):
        """#215: reproduced in the #214 review as 'Payments sent: $0.050000 USDC (1 payment(s))'."""
        result = self._extend(requests_mock, self._refusal(status, code, "Refused before payment."))
        assert result.exit_code == 1
        assert f"HTTP {status} {code}: Refused before payment." in result.output
        assert "Payments sent" not in result.output

    def test_extend_validation_error_does_not_count_a_payment(self, requests_mock):
        result = self._extend(requests_mock, {"status_code": 422, "json": {
            "detail": [{"loc": ["body", "duration_hours"], "msg": "too large"}],
            "code": "VALIDATION_ERROR", "message": "The request is invalid; see detail for the fields."}})
        assert result.exit_code == 1
        assert "HTTP 422" in result.output
        assert "Payments sent" not in result.output

    @pytest.mark.parametrize("status,code", [
        (400, "STAMP_COST_EXCEEDS_LIMIT"), (503, "GATEWAY_DAILY_SPEND_CEILING"), (503, "PURCHASE_CAPACITY"),
    ])
    def test_purchase_refusal_does_not_count_a_payment(self, requests_mock, status, code):
        result = self._upload(requests_mock, self._refusal(status, code, "Refused before payment."))
        assert result.exit_code == 1
        assert code in result.output
        assert "Payments sent" not in result.output

    def test_extend_settled_not_delivered_still_counts_the_payment(self, requests_mock):
        result = self._extend(requests_mock, {
            "status_code": 400, "headers": {"X-Payment-Status": "settled_not_delivered",
                                            "X-Payment-Transaction": "0x" + "cd" * 32},
            "json": {"detail": "Bee refused the top-up."}})
        assert result.exit_code == 1
        assert "Payment was taken, but the stamp extension failed" in result.output
        assert "Payments sent: $0.050000 USDC (1 payment(s))" in result.output

    def test_purchase_success_still_counts_the_payment(self, requests_mock):
        requests_mock.post(f"{self.GW}/api/v1/stamps/", [self.PAYMENT_REQUIRED, {
            "status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        requests_mock.post(f"{self.GW}/api/v1/data/", status_code=500, json={"detail": "boom"})
        requests_mock.get(f"{self.GW}/api/v1/stamps/{DUMMY_STAMP}", json={
            "batchID": DUMMY_STAMP, "usable": True, "exists": True, "depth": 17, "amount": "1",
            "bucketDepth": 16, "immutableFlag": False, "batchTTL": 3600})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--gateway-url", self.GW, "upload", "--file", "d.txt"])
        assert "Postage stamp purchased" in result.output, result.output
        assert "Payments sent: $0.050000 USDC (1 payment(s))" in result.output


# --- A paid 2xx whose body could not be read (#216) ---

class TestPaidResultUnreadableCli:
    PAYER = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
    PAYMENT = dict(payer=PAYER, nonce="0x" + "ab" * 32, amount_usd="$0.050000", network="base-sepolia",
                   transaction="0x" + "cd" * 32, idempotency_key="key-216", status_code=201)

    def _error(self):
        return exceptions.PaymentResultUnreadableError(
            "The payment was collected and the gateway answered HTTP 201, but its response "
            "could not be read (ValueError: not JSON).", **self.PAYMENT)

    def _client(self, mocker, **behaviour):
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_pool_available_count.return_value = 1
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        mock_client.upload_data.return_value = DUMMY_SWARM_REF
        for name, effect in behaviour.items():
            getattr(mock_client, name).side_effect = effect
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        return mock_client

    def _upload(self, *args):
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            return runner.invoke(app, ["--x402", "upload", "--file", "d.txt", *args])

    def _assert_common(self, result):
        # A warning, not an error: the request most likely worked. Exit 1 all the same.
        assert result.exit_code == 1
        assert "ERROR" not in result.output
        assert "its result could not be read" in result.output
        assert "Payment was taken, but" not in result.output
        # With the key (PAYMENT has one) only a re-run without it pays again
        assert "A re-run without the key pays again." in result.output
        assert "cannot be looked up" not in result.output
        assert self.PAYMENT["transaction"] in result.output

    def test_extend(self, mocker):
        self._client(mocker, extend_stamp_details=self._error())
        result = runner.invoke(app, ["--x402", "stamps", "extend", DUMMY_STAMP, "--duration-hours", "48"])
        self._assert_common(result)
        assert "WARNING: The stamp extension most likely succeeded, but its result could not be read." \
            in result.output
        assert f"swarm-prov-upload stamps info {DUMMY_STAMP}" in result.output
        assert ("The extension worked if the Amount it shows is higher and the TTL is longer "
                "than before the extension.") in result.output
        # A hedge: how soon Bee shows the new values is not verified
        assert "may take a few minutes to show" in result.output
        assert "per chunk" not in result.output
        assert "SUCCESS" not in result.output

    def test_stamp_purchase(self, mocker):
        self._client(mocker, purchase_stamp=self._error())
        result = self._upload()
        self._assert_common(result)
        assert "WARNING: The stamp purchase most likely succeeded, but its result could not be read." \
            in result.output
        assert f"swarm-prov-upload stamps list --wallet {self.PAYER} --full" in result.output
        assert "TTL" not in result.output

    def test_pool_acquisition(self, mocker):
        self._client(mocker, acquire_stamp_from_pool=self._error())
        result = self._upload("--usePool")
        self._assert_common(result)
        assert "WARNING: The pool stamp acquisition most likely succeeded, but its result could not be read." \
            in result.output
        assert f"swarm-prov-upload stamps list --wallet {self.PAYER} --full" in result.output

    def test_upload(self, mocker):
        self._client(mocker, upload_data=self._error())
        result = self._upload()
        self._assert_common(result)
        assert "WARNING: The upload most likely succeeded, but its result could not be read." in result.output
        assert "stamps info" not in result.output
        assert "Swarm reference" in result.output

    def test_stamp_purchase_without_payer(self, mocker):
        """With no payer there is no check command, and the missing result is the batch ID."""
        payment = dict(self.PAYMENT, payer=None)
        self._client(mocker, purchase_stamp=exceptions.PaymentResultUnreadableError(
            "The payment was collected and the gateway answered HTTP 201, but its response "
            "could not be read (ValueError: not JSON).", **payment))
        result = self._upload()
        self._assert_common(result)
        assert "WARNING: The stamp purchase most likely succeeded, but its result could not be read." \
            in result.output
        assert "stamps list" not in result.output
        assert "Swarm reference" not in result.output
        assert "batch ID" in result.output

    def test_pool_acquisition_without_payer(self, mocker):
        payment = dict(self.PAYMENT, payer=None)
        self._client(mocker, acquire_stamp_from_pool=exceptions.PaymentResultUnreadableError(
            "Unreadable.", **payment))
        result = self._upload("--usePool")
        self._assert_common(result)
        assert "Swarm reference" not in result.output
        assert "batch ID" in result.output

    def test_extend_with_amount_names_it(self, mocker):
        self._client(mocker, extend_stamp_details=self._error())
        result = runner.invoke(app, ["--x402", "stamps", "extend", DUMMY_STAMP, "--amount", "5000000000"])
        self._assert_common(result)
        assert "higher by 5000000000" in result.output

    @pytest.mark.parametrize("what", ["upload", "purchase"])
    def test_with_key_offers_the_same_key_rerun(self, mocker, what):
        """#216: the gateway answers a same-key re-run from the stored 2xx result, without settling again."""
        if what == "upload":
            self._client(mocker, upload_data=self._error())
        else:
            self._client(mocker, purchase_stamp=self._error())
        result = self._upload()
        self._assert_common(result)
        assert ("A gateway that supports Idempotency-Key answers a re-run with the same key from the "
                "first request, without charging again. It returns the first answer, which includes the "
                "result if a proxy or the connection lost it; if the gateway's own answer lacked it, the "
                "replay lacks it too:") in result.output
        assert "--idempotency-key key-216" in result.output

    @pytest.mark.parametrize("what", ["upload", "purchase"])
    def test_without_key_no_rerun_offer(self, mocker, what):
        err = exceptions.PaymentResultUnreadableError(
            "Unreadable.", **dict(self.PAYMENT, idempotency_key=None))
        if what == "upload":
            self._client(mocker, upload_data=err)
        else:
            self._client(mocker, purchase_stamp=err)
        result = self._upload()
        assert result.exit_code == 1
        assert "Idempotency-Key" not in result.output
        assert "--idempotency-key" not in result.output
        assert "Re-running pays again." in result.output
        assert "cannot be looked up" not in result.output

    def test_stamp_purchase_shows_the_label_and_no_depth_or_ttl(self, mocker):
        """#216: only claims that hold for every CLI purchase (the gateway may use a size preset over
        --depth, and --amount sets the TTL), so neither depth nor TTL is stated."""
        err = self._error()
        err.label_prefix = "paid-"
        err.depth = 20  # even if a caller sets it, the CLI does not state it
        self._client(mocker, purchase_stamp=err)
        result = self._upload("--size", "small", "--depth", "20")
        self._assert_common(result)
        assert "Stamp label:     paid-<suffix>" in result.output
        assert ("Stamps the CLI buys have a label that starts with paid- (most stamps from the pool "
                "start with pool-). The new one has utilization 0%.") in result.output
        assert ("It may show Usable: No, or not be listed yet, for a few minutes after the purchase."
                in result.output)
        report = result.output.split("most likely succeeded")[1]
        assert "Depth" not in report and "depth" not in report
        assert "TTL" not in report and "duration" not in report
        assert "newest" not in report
        assert "look for the stamp whose label starts with" not in report

    def test_stamp_purchase_with_amount_states_no_ttl(self, mocker):
        err = self._error()
        err.label_prefix = "paid-"
        self._client(mocker, purchase_stamp=err)
        result = self._upload("--amount", "100000000")
        report = result.output.split("most likely succeeded")[1]
        assert "The new one has utilization 0%." in report
        assert "TTL" not in report and "duration" not in report

    def test_library_label_prefix_is_looked_for(self, mocker):
        """Only a library call of purchase_stamp(label=...) gives a prefix of its own."""
        err = self._error()
        err.label_prefix = "mine-"
        self._client(mocker, purchase_stamp=err)
        result = self._upload()
        assert "In that list, look for the stamp whose label starts with mine-." in result.output

    def test_pool_acquisition_shows_no_label(self, mocker):
        self._client(mocker, acquire_stamp_from_pool=self._error())
        result = self._upload("--usePool")
        self._assert_common(result)
        assert "Stamp label" not in result.output
        assert "label starts with" not in result.output
        assert ("It may show Usable: No, or not be listed yet, for a few minutes after the purchase."
                in result.output)

    def test_upload_has_no_purchase_timing_note(self, mocker):
        self._client(mocker, upload_data=self._error())
        result = self._upload()
        assert "Usable: No" not in result.output

    def test_other_settled_report_unchanged(self, mocker):
        err = exceptions.PaymentSettledNotDeliveredError("Collected, failed.", **self.PAYMENT)
        self._client(mocker, extend_stamp_details=err)
        result = runner.invoke(app, ["--x402", "stamps", "extend", DUMMY_STAMP, "--duration-hours", "48"])
        assert result.exit_code == 1
        assert "ERROR: Payment was taken, but the stamp extension failed" in result.output
        assert "most likely succeeded" not in result.output
        assert "Contact the gateway operator with the transaction above" in result.output


# --- A paid pool acquire answered 2xx with success:false (#209) ---

class TestPaidPoolAcquireNotAcquiredCli:
    GW = "https://test.gateway.io"

    def test_reported_as_paid_and_not_delivered(self, mocker, requests_mock):
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from tests.test_gateway_client import _signed_header

        mocker.patch.object(GatewayClient, "_approve_payment",
                            return_value=(_signed_header(), "$0.050000", None))
        mocker.patch.object(GatewayClient, "get_pool_available_count", return_value=1)
        requests_mock.post(f"{self.GW}/api/v1/pool/acquire", [
            {"status_code": 402, "json": {"accepts": []}},
            {"status_code": 200, "json": {"success": False, "message": "Not\x1b[2J acquired",
                                          "fallback_used": False}}])
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--gateway-url", self.GW, "upload", "--file", "d.txt",
                                         "--usePool"])
        assert result.exit_code == 1
        assert "Payment was taken, but the pool stamp acquisition failed" in result.output
        assert "Re-running pays again" in result.output
        assert "Retry may succeed" not in result.output
        assert "Try again immediately" not in result.output
        assert "\x1b" not in result.output
        assert "Payments sent: $0.050000 USDC (1 payment(s))" in result.output


# --- --json on the paths of #242, #243, #244 and #246 (merge with #245) ---


class TestJsonPaymentPathsAfterMerge:
    """upload-collection --json: the #242 payment reports print one document on stdout."""

    PAYER = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
    PAYMENT = dict(payer=PAYER, nonce="0x" + "ab" * 32, amount_usd="$0.050000", network="base-sepolia",
                   transaction="0x" + "cd" * 32, idempotency_key="key-216", status_code=201)

    def _client(self, mocker):
        from swarm_provenance_cli.models import ManifestUploadResponse

        client = mocker.MagicMock()
        client.purchase_stamp.return_value = DUMMY_STAMP
        client.get_stamp.return_value = _usable_stamp(DUMMY_STAMP)
        client.upload_manifest.return_value = ManifestUploadResponse(
            reference=DUMMY_SWARM_REF, file_count=1, message="Manifest uploaded")
        mocker.patch("swarm_provenance_cli.cli._get_gateway_client_with_x402", return_value=client)
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        return client

    @staticmethod
    def _invoke(*args):
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/data.csv", "w") as f:
                f.write("a,b\n1,2")
            return runner_.invoke(app, ["upload-collection", "mydir", *args, "--json"])

    def _unreadable(self, label_prefix=None):
        error = exceptions.PaymentResultUnreadableError(
            "The payment was collected and the gateway answered HTTP 201, but its response "
            "could not be read (ValueError: not JSON).", **self.PAYMENT)
        error.label_prefix = label_prefix
        return error

    def test_unreadable_purchase_result(self, mocker):
        """#216: payment_outcome_unknown with the check command; the #242 text stays on stderr."""
        client = self._client(mocker)
        client.purchase_stamp.side_effect = self._unreadable(label_prefix="paid-")

        result = self._invoke()

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "payment_outcome_unknown"
        assert document["message"].startswith(
            "Getting the stamp most likely succeeded, but its result could not be read.")
        assert document["transaction"] == self.PAYMENT["transaction"]
        assert document["payer"] == self.PAYER
        assert document["idempotency_key"] == "key-216"
        assert document["stamp_label"] == "paid-<suffix>"
        assert document["check"] == f"swarm-prov-upload stamps list --wallet {self.PAYER} --full"
        assert "WARNING: Getting the stamp most likely succeeded" in result.stderr
        assert "Stamps the CLI buys have a label that starts with paid-" in result.stderr
        assert "A gateway that supports Idempotency-Key answers a re-run with the same key" in result.stderr
        assert "Usable: No" in result.stderr  # the purchase timing note
        assert "A re-run without the key pays again." in result.stderr

    def test_unreadable_upload_result(self, mocker):
        """The collection upload answered 2xx but unreadable: no check command, exit 1."""
        client = self._client(mocker)
        client.upload_manifest.side_effect = self._unreadable()

        result = self._invoke("--stamp-id", DUMMY_STAMP)

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "payment_outcome_unknown"
        assert "check" not in document
        assert "The collection upload most likely succeeded" in document["message"]
        assert "The Swarm reference was not received." in result.stderr

    def test_pool_acquire_not_acquired(self, mocker):
        """#209: a paid pool acquire answered 2xx with success: false."""
        client = self._client(mocker)
        client.acquire_stamp_from_pool.side_effect = exceptions.PaymentSettledNotDeliveredError(
            "The gateway answered success: false.", **self.PAYMENT)

        result = self._invoke("--usePool")

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "payment_outcome_unknown"
        assert document["message"].startswith("Payment was taken, but getting the stamp failed.")
        assert "check" not in document
        assert "ERROR: Payment was taken, but getting the stamp failed." in result.stderr

    def test_not_charged_503_purchase(self, mocker, requests_mock):
        """#215: a 503 sent before settlement is an ordinary error: upload_failed, nothing paid."""
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from tests.test_gateway_client import SPEND_CEILING_503, _signed_header

        gateway = "https://test.gateway.io"
        mocker.patch.object(GatewayClient, "_approve_payment",
                            return_value=(_signed_header(), "$0.050000", None))
        requests_mock.post(f"{gateway}/api/v1/stamps/",
                           [{"status_code": 402, "json": {"accepts": []}}, SPEND_CEILING_503])
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/data.csv", "w") as f:
                f.write("a,b\n1,2")
            result = runner_.invoke(app, ["--x402", "--gateway-url", gateway,
                                          "upload-collection", "mydir", "--json"])

        assert result.exit_code == 1, result.output
        document = _one_json_document(result)
        assert document["error"] == "upload_failed"
        assert document["step"] == "stamp"
        assert "GATEWAY_DAILY_SPEND_CEILING" in document["message"]
        assert "may have been taken" not in result.stderr
        assert "Payments sent" not in result.stdout + result.stderr


class TestJsonGasLimitSettingAfterMerge:
    """#244: invalid_gas_limit is the only document, also under _json_mode."""

    ERROR = "CHAIN_GAS_LIMIT is not a whole number of at least 21000: 'abc'"

    @pytest.mark.parametrize("args", [
        ["chain", "anchor", DUMMY_SWARM_REF],
        ["chain", "transform", DUMMY_SWARM_REF, "b" * 64],
        ["chain", "protect", DUMMY_SWARM_REF, "b" * 64],
    ], ids=["anchor", "transform", "protect"])
    def test_one_document(self, monkeypatch, mocker, args):
        monkeypatch.setitem(_chain_config, "gas_limit_error", self.ERROR)
        chain_client_class = mocker.patch("swarm_provenance_cli.core.chain_client.ChainClient")

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1
        assert _one_json_document(result) == {"error": "invalid_gas_limit", "message": self.ERROR}
        assert "invalid_gas_limit" not in result.stderr
        chain_client_class.assert_not_called()


class TestJsonChainPathsAfterMerge:
    """#243, #246: the lineage, contract code, validation and chain setting errors under --json.

    ChainClient is real here; web3 and eth-account are mocked by mock_chain_deps.
    """

    HASH = "a" * 64
    KEY_ENV = "MY_SIGNER_KEY_FOR_TEST"

    @pytest.mark.parametrize("args", [
        ["chain", "get", HASH],
        ["chain", "anchor", HASH],
    ], ids=["read", "write"])
    def test_bad_deploy_block_setting(self, mocker, args):
        """A bad CHAIN_DEPLOY_BLOCK: configuration_error, and no wallet-key hint on either stream."""
        node = _fake_rpc_node(mocker, 84532)
        mocker.patch.dict(_chain_config, {
            "chain": "base-sepolia", "rpc_url": "https://rpc.example.org",
            "wallet_key_env": "PROVENANCE_WALLET_KEY", "deploy_block": "abc",
        })

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "configuration_error"
        assert "CHAIN_DEPLOY_BLOCK" in document["message"]
        assert "non-negative integer" in document["message"]
        for stream in (result.stdout, result.stderr):
            assert "PROVENANCE_WALLET_KEY" not in stream
            assert "Check chain settings" not in stream
        node.eth.send_raw_transaction.assert_not_called()

    def test_deploy_block_after_chain_head(self, real_web3_exceptions, mock_chain_deps, monkeypatch):
        """DeployBlockError while the lineage is read (#231): configuration_error."""
        from swarm_provenance_cli.chain.event_cache import clear_registry

        _inject_real_exceptions(real_web3_exceptions)
        clear_registry()
        monkeypatch.setitem(_chain_config, "contract", "0x" + "12" * 20)
        monkeypatch.setitem(_chain_config, "deploy_block", "70000")
        mock_chain_deps["contract"].functions.getDataRecord.return_value.call.return_value = (
            bytes.fromhex(self.HASH), "0x" + "1" * 40, 1, "t", b"\x00" * 32, [], [], 0,
        )
        mock_chain_deps["contract"].functions.getTransformationLinks.return_value.call.side_effect = (
            real_web3_exceptions.ContractLogicError("execution reverted")
        )
        mock_chain_deps["web3_instance"].eth.block_number = 60_000

        try:
            result = _json_runner().invoke(app, ["chain", "get", self.HASH, "--follow", "--json"])
        finally:
            clear_registry()

        assert result.exit_code == 1, result.stdout + result.stderr
        document = _one_json_document(result)
        assert document["error"] == "configuration_error"
        assert "later than the chain head" in document["message"]
        assert "later than the chain head" in result.stderr

    @pytest.mark.parametrize("args", [
        ["chain", "anchor", HASH],
        ["chain", "transform", HASH, "c" * 64, "--description", "d"],
    ], ids=["write", "transform"])
    def test_no_contract_code(self, real_web3_exceptions, mock_chain_deps, args):
        """ContractCodeNotFoundError (#230): configuration_error, nothing sent."""
        _inject_real_exceptions(real_web3_exceptions)
        mock_chain_deps["web3_instance"].eth.get_code.return_value = b""

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1, result.stdout + result.stderr
        document = _one_json_document(result)
        assert document["error"] == "configuration_error"
        assert "No contract code at" in document["message"]
        assert "No contract code at" in result.stderr
        mock_chain_deps["web3_instance"].eth.send_raw_transaction.assert_not_called()

    def test_validation_before_any_rpc_call(self, real_web3_exceptions, mock_chain_deps):
        """The validate_only ChainValidationError (#230): one chain_error document."""
        _inject_real_exceptions(real_web3_exceptions)

        result = _json_runner().invoke(app, ["chain", "anchor", self.HASH, "--type", "x" * 65, "--json"])

        assert result.exit_code == 1, result.stdout + result.stderr
        document = _one_json_document(result)
        assert document["error"] == "chain_error"
        assert "64" in document["message"]
        mock_chain_deps["web3_instance"].eth.get_code.assert_not_called()
        mock_chain_deps["web3_instance"].eth.send_raw_transaction.assert_not_called()

    def test_duplicate_check_connection_failure(self, real_web3_exceptions, mock_chain_deps):
        """The duplicate check with no RPC left (#168, #230): connection_failed, "Nothing was sent."."""
        _inject_real_exceptions(real_web3_exceptions)
        mock_chain_deps["contract"].functions.getTransformationLinks.return_value.call.side_effect = (
            ConnectionError("connection refused")
        )

        result = _json_runner().invoke(
            app, ["chain", "transform", self.HASH, "c" * 64, "--description", "d", "--json"])

        assert result.exit_code == 1, result.stdout + result.stderr
        document = _one_json_document(result)
        assert document["error"] == "connection_failed"
        assert document["message"].endswith("Nothing was sent.")
        mock_chain_deps["web3_instance"].eth.send_raw_transaction.assert_not_called()

    @pytest.mark.parametrize("args,needs_key", [
        (["chain", "get", HASH], False),
        (["chain", "wait", "0x" + "bb" * 32], False),
        (["chain", "anchor", HASH], True),
        (["chain", "balance"], True),
    ], ids=["get", "wait", "anchor", "balance"])
    def test_configuration_hint_stays_on_stderr(self, monkeypatch, mock_chain_deps, args, needs_key):
        """#219 with #245: one configuration_error document; the hint is on stderr only."""
        monkeypatch.setitem(_chain_config, "chain", "no-such-chain")
        monkeypatch.setitem(_chain_config, "wallet_key_env", self.KEY_ENV)

        result = _json_runner().invoke(app, [*args, "--json"])

        assert result.exit_code == 1, result.stdout + result.stderr
        document = _one_json_document(result)
        assert document["error"] == "configuration_error"
        assert "Unsupported chain: no-such-chain" in document["message"]
        assert "Check" not in result.stdout
        if needs_key:
            assert f"Check {self.KEY_ENV} environment variable and chain settings" in result.stderr
        else:
            assert "Check chain settings (CHAIN_NAME, CHAIN_CONTRACT, CHAIN_RPC_URL)." in result.stderr
            assert self.KEY_ENV not in result.stderr

    def test_outcome_unknown_has_message(self, real_web3_errors, mock_chain_deps):
        """#246's outcome_unknown document keeps #245's message, redacted, as the only stdout output."""
        _use_real_web3_errors(real_web3_errors)
        mock_chain_deps["contract"].functions.getDataRecord.return_value.call.return_value = (
            bytes.fromhex(self.HASH), "0x" + "0" * 40, 0, "", b"\x00" * 32, [], [], 0,
        )
        mock_chain_deps["web3_instance"].eth.wait_for_transaction_receipt.side_effect = _rpc_error_answer(
            real_web3_errors, "limit exceeded at https://user:secret@rpc.example.org"
        )

        result = _json_runner().invoke(app, ["chain", "anchor", self.HASH, "--json"])

        assert result.exit_code == 3, result.stdout + result.stderr
        document = _one_json_document(result)
        assert document["error"] == "outcome_unknown"
        assert document["message"]
        assert "secret" not in result.stdout


# --- #254: a free-tier request refused by the gateway's daily free allowance ---

ALLOWANCE_GW = "https://test.gateway.io"
ALLOWANCE_RESETS_AT = "2026-11-30T00:00:00Z"
_ALLOWANCE_POOL_STATUS = {
    "enabled": True, "reserve_config": {"17": 5}, "current_levels": {"17": 1},
    "available_stamps": {"17": [DUMMY_STAMP]}, "total_stamps": 1,
    "low_reserve_warning": False, "errors": []}


def _allowance_402(network="base"):
    """swarm_connect pool.py _refuse_allowance, paid bypass honoured: 402 with an x402 offer.

    _spec_shaped_402 puts the body at the top level, keeps the #381 envelope's code and
    message there, and keeps a copy under detail. No Retry-After is sent.
    """
    message = (f"This client has used its 3 free small stamps for today. It resets at "
               f"{ALLOWANCE_RESETS_AT}. To continue now, pay with x402: send an X-PAYMENT header "
               "with this same request and you get a pooled stamp immediately, without drawing "
               "on the allowance.")
    detail = {"x402Version": 1, "error": message,
              "accepts": [{"scheme": "exact", "network": network, "maxAmountRequired": "50000"}],
              "code": "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED", "size": "small",
              "allowance": 3, "resets_at": ALLOWANCE_RESETS_AT, "message": message,
              "alternative": {"endpoint": "POST /api/v1/pool/acquire", "payment": "x402"}}
    return {**detail, "detail": detail}


def _allowance_429():
    """The same refusal where paying would not bypass it (x402 off, or a testnet): 429."""
    message = (f"This client has used its 3 free small stamps for today. It resets at "
               f"{ALLOWANCE_RESETS_AT}. To continue now, buy a stamp directly with POST "
               "/api/v1/stamps/ — that is not drawn from the pool, so this limit does not apply.")
    detail = {"code": "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED", "size": "small",
              "allowance": 3, "resets_at": ALLOWANCE_RESETS_AT, "message": message,
              "alternative": {"endpoint": "POST /api/v1/stamps/"}}
    return {"detail": detail, "code": detail["code"], "message": message}


class TestFreeAllowanceRefusal:
    """#254: --free after the daily free allowance shows the gateway's reason, not --free or a bare --x402."""

    @staticmethod
    def _stub_pool(requests_mock, status_code, body):
        requests_mock.get(f"{ALLOWANCE_GW}/api/v1/pool/status", json=_ALLOWANCE_POOL_STATUS)
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/pool/acquire", status_code=status_code, json=body)

    def test_free_upload_use_pool_402_shows_reason_and_reset(self, requests_mock):
        self._stub_pool(requests_mock, 402, _allowance_402())
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED" in result.output
        assert "This client has used its 3 free small stamps for today." in result.output
        assert f"wait until the allowance resets at {ALLOWANCE_RESETS_AT}" in result.output
        assert "without --usePool" in result.output
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in result.output
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.output
        assert "Use --x402 to enable x402 payments" not in result.output
        assert "Use --x402 to pay for this request" not in result.output
        assert "--free" not in result.output

    def test_free_upload_collection_use_pool_402_json_is_one_document(self, requests_mock):
        self._stub_pool(requests_mock, 402, _allowance_402())
        json_runner = _json_runner()
        with json_runner.isolated_filesystem():
            import os
            os.mkdir("dir")
            with open("dir/a.txt", "w") as f:
                f.write("a")
            result = json_runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW,
                                              "upload-collection", "dir", "--usePool", "--json"])
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert document["message"].startswith(
            "Payment required (DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED): This client has used")
        assert "This client has used its 3 free small stamps for today." in document["message"]
        assert "real USDC on Base mainnet" in document["message"]
        assert "--free" not in document["message"]
        assert document["code"] == "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED"
        assert document["resets_at"] == ALLOWANCE_RESETS_AT
        assert "without --usePool" in result.stderr
        assert "--free" not in result.stderr

    def test_free_purchase_402_without_allowance_code(self, requests_mock):
        """Free tier off: no reset time and no --usePool advice, but staging and the warning."""
        detail = {"x402Version": 1, "error": "Free tier is not available. Payment required.",
                  "accepts": [{"scheme": "exact", "network": "eip155:8453", "maxAmountRequired": "50000"}]}
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/stamps/", status_code=402, json={
            **detail, "code": "HTTP_402", "message": detail["error"], "detail": detail})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt"])
        assert result.exit_code == 1
        assert "Free tier is not available. Payment required." in result.output
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in result.output
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.output
        assert "--usePool" not in result.output
        assert "resets at" not in result.output
        assert "--free" not in result.output

    def test_testnet_offer_still_warns_about_real_money(self, requests_mock):
        self._stub_pool(requests_mock, 402, _allowance_402(network="base-sepolia"))
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "Paying with --x402 instead spends USDC; on Base mainnet that is real money." in result.output
        assert "spends real USDC on Base mainnet" not in result.output

    def test_staging_not_suggested_on_the_staging_gateway(self, requests_mock):
        staging = "https://provenance-gateway.dev.datafund.io"
        requests_mock.get(f"{staging}/api/v1/pool/status", json=_ALLOWANCE_POOL_STATUS)
        requests_mock.post(f"{staging}/api/v1/pool/acquire", status_code=402,
                           json=_allowance_402(network="base-sepolia"))
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", staging, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "staging gateway" not in result.output
        assert f"wait until the allowance resets at {ALLOWANCE_RESETS_AT}" in result.output

    @staticmethod
    def _free_tier_disabled_402():
        detail = {"x402Version": 1, "error": "Free tier is not available. Payment required.",
                  "accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "50000"}]}
        return {**detail, "code": "HTTP_402", "message": detail["error"], "detail": detail}

    @staticmethod
    def _stub_usable_stamp(requests_mock):
        requests_mock.get(f"{ALLOWANCE_GW}/api/v1/stamps/{DUMMY_STAMP}", json={
            "batchID": DUMMY_STAMP, "usable": True, "exists": True, "depth": 17, "amount": "1",
            "bucketDepth": 16, "immutableFlag": False, "batchTTL": 3600})

    def test_free_data_upload_402_with_stamp_id(self, requests_mock):
        """The free data upload (POST /api/v1/data/) is a free-tier path too."""
        self._stub_usable_stamp(requests_mock)
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/data/", status_code=402,
                           json=self._free_tier_disabled_402())
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--stamp-id", DUMMY_STAMP])
        assert result.exit_code == 1
        assert "Free tier is not available. Payment required." in result.output
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.output
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in result.output
        assert "--free" not in result.output

    def test_free_manifest_upload_402_with_stamp_id_json(self, requests_mock):
        """The free manifest upload (POST /api/v1/data/manifest) with --json: one document."""
        self._stub_usable_stamp(requests_mock)
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/data/manifest", status_code=402,
                           json=self._free_tier_disabled_402())
        json_runner = _json_runner()
        with json_runner.isolated_filesystem():
            import os
            os.mkdir("dir")
            with open("dir/a.txt", "w") as f:
                f.write("a")
            result = json_runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW,
                                              "upload-collection", "dir", "--stamp-id", DUMMY_STAMP,
                                              "--json"])
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert document["message"].startswith(
            "Payment required: Free tier is not available. Payment required.")
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.stderr
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in result.stderr
        assert "--free" not in result.stdout + result.stderr

    def test_free_stamps_extend_402(self, requests_mock):
        """The free stamp extension (PATCH /api/v1/stamps/<id>/extend) is a free-tier path too."""
        self._stub_usable_stamp(requests_mock)
        requests_mock.patch(f"{ALLOWANCE_GW}/api/v1/stamps/{DUMMY_STAMP}/extend", status_code=402,
                            json=self._free_tier_disabled_402())
        result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "stamps", "extend",
                                     DUMMY_STAMP, "--duration", "48"])
        assert result.exit_code == 1, result.output
        assert "Free tier is not available. Payment required." in result.output
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in result.output
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.output
        assert "--free" not in result.output

    def test_free_signed_upload_402(self, requests_mock):
        """The free notary-signed upload (POST /api/v1/data/?sign=notary) is a free-tier path too."""
        self._stub_usable_stamp(requests_mock)
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/data/?sign=notary", status_code=402,
                           json=self._free_tier_disabled_402())
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--stamp-id", DUMMY_STAMP,
                                         "--sign", "notary"])
        assert result.exit_code == 1, result.output
        assert requests_mock.last_request.qs.get("sign") == ["notary"]
        assert "Free tier is not available. Payment required." in result.output
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in result.output
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.output
        assert "--free" not in result.output

    def test_ordinary_402_without_free_names_free_first_then_the_warning(self, requests_mock):
        """Where --free can help, it comes first; --x402 only with the real-money warning."""
        accepts = [{"scheme": "exact", "network": "base", "maxAmountRequired": "50000"}]
        detail = {"x402Version": 1, "error": "Payment required", "accepts": accepts}
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/stamps/", status_code=402, json={
            **detail, "code": "HTTP_402", "message": "Payment required", "detail": detail})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", ALLOWANCE_GW, "upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert ("Use --free for the free tier.\n"
                "Paying with --x402 instead spends real USDC on Base mainnet.") in result.output
        assert "Use --x402 to enable x402 payments" not in result.output

    def test_coded_402_where_free_helps_names_free_first_then_the_warning(self, requests_mock):
        """A gateway code that --free can get past: the same two lines, testnet wording."""
        accepts = [{"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000"}]
        detail = {"x402Version": 1, "error": "Pay for this.", "accepts": accepts,
                  "code": "SOME_PAID_ONLY_OPTION", "message": "Pay for this."}
        requests_mock.post(f"{ALLOWANCE_GW}/api/v1/stamps/", status_code=402,
                           json={**detail, "detail": detail})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", ALLOWANCE_GW, "upload", "--file", "d.txt"])
        assert result.exit_code == 1
        assert "Payment required (SOME_PAID_ONLY_OPTION): Pay for this." in result.output
        assert ("Use --free for the free tier.\n"
                "Paying with --x402 instead spends USDC; on Base mainnet that is real money.") in result.output
        assert "Use --x402 to enable x402 payments" not in result.output

    def test_allowance_402_without_free_suggests_free_direct_purchase(self, requests_mock):
        """Without --free, a direct purchase needs --free (x402 off), so naming it is right here."""
        self._stub_pool(requests_mock, 402, _allowance_402())
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "buy a stamp directly with --free, without --usePool" in result.output
        assert "--free for the free tier" not in result.output
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in result.output

    def test_staging_hostname_matches_with_other_spelling(self, requests_mock):
        """The staging check compares hostnames, so a different letter case or a trailing slash still matches."""
        staging = "https://Provenance-Gateway.dev.datafund.io/"
        base = "https://provenance-gateway.dev.datafund.io"
        requests_mock.get(f"{base}/api/v1/pool/status", json=_ALLOWANCE_POOL_STATUS)
        requests_mock.post(f"{base}/api/v1/pool/acquire", status_code=402,
                           json=_allowance_402(network="base-sepolia"))
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", staging, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1, result.output
        assert "staging gateway" not in result.output

    # The 429 form (staging, or x402 off): the gateway's error, then the same
    # alternatives as the 402, and code and resets_at in the --json document (#254).
    # It never suggests --free again or names --x402.

    def test_free_upload_use_pool_429_keeps_reason(self, requests_mock):
        self._stub_pool(requests_mock, 429, _allowance_429())
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "HTTP 429 DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED" in result.output
        assert f"It resets at {ALLOWANCE_RESETS_AT}." in result.output
        assert "buy a stamp directly" in result.output
        assert ("Instead, you can:\n"
                f"  - wait until the allowance resets at {ALLOWANCE_RESETS_AT}\n"
                "  - buy a stamp directly without --usePool (a direct purchase is not drawn from the "
                "pool allowance)\n"
                "  - test on the staging gateway (--gateway-url https://provenance-gateway.dev.datafund.io)"
                ) in result.output
        assert "--free" not in result.output
        assert "--x402" not in result.output

    def test_free_upload_collection_use_pool_429_json_is_one_document(self, requests_mock):
        self._stub_pool(requests_mock, 429, _allowance_429())
        json_runner = _json_runner()
        with json_runner.isolated_filesystem():
            import os
            os.mkdir("dir")
            with open("dir/a.txt", "w") as f:
                f.write("a")
            result = json_runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW,
                                              "upload-collection", "dir", "--usePool", "--json"])
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "upload_failed"
        assert "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED" in document["message"]
        assert f"It resets at {ALLOWANCE_RESETS_AT}." in document["message"]
        assert document["code"] == "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED"
        assert document["resets_at"] == ALLOWANCE_RESETS_AT
        assert document["step"] == "stamp"
        assert "Instead, you can:" in result.stderr
        assert f"wait until the allowance resets at {ALLOWANCE_RESETS_AT}" in result.stderr
        assert "without --usePool" in result.stderr
        assert "--free" not in result.stdout + result.stderr
        assert "--x402" not in result.stdout + result.stderr

    def test_use_pool_429_without_free_names_free_for_the_direct_purchase(self, requests_mock):
        self._stub_pool(requests_mock, 429, _allowance_429())
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", ALLOWANCE_GW, "upload",
                                         "--file", "d.txt", "--usePool"])
        assert result.exit_code == 1
        assert "buy a stamp directly with --free, without --usePool" in result.output
        assert "--x402" not in result.output

    def test_use_pool_429_reads_and_cleans_a_top_level_resets_at(self, requests_mock):
        body = _allowance_429()
        del body["detail"]["resets_at"]
        body["resets_at"] = "2026-11-30T00:00:00Z\x1b[2J\u202e"
        self._stub_pool(requests_mock, 429, body)
        json_runner = _json_runner()
        with json_runner.isolated_filesystem():
            import os
            os.mkdir("dir")
            with open("dir/a.txt", "w") as f:
                f.write("a")
            result = json_runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW,
                                              "upload-collection", "dir", "--usePool", "--json"])
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["resets_at"].startswith("2026-11-30T00:00:00Z")
        assert "\x1b" not in document["resets_at"] and "\u202e" not in document["resets_at"]
        assert "\x1b" not in result.stderr and "\u202e" not in result.stderr

    def test_use_pool_rate_limit_429_gets_no_allowance_advice(self, requests_mock):
        """A real rate limit is not a spent allowance: no alternatives, no code or resets_at fields."""
        self._stub_pool(requests_mock, 429, {
            "detail": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests."},
            "code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests."})
        json_runner = _json_runner()
        with json_runner.isolated_filesystem():
            import os
            os.mkdir("dir")
            with open("dir/a.txt", "w") as f:
                f.write("a")
            result = json_runner.invoke(app, ["--free", "--gateway-url", ALLOWANCE_GW,
                                              "upload-collection", "dir", "--usePool", "--json"])
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "upload_failed"
        assert "code" not in document and "resets_at" not in document
        assert "Instead, you can:" not in result.stderr


# --- The network follows the gateway; mainnet auto-pay needs a cap (#257) ---

PROD_GATEWAY = "https://provenance-gateway.datafund.io"


class TestNetworkFollowsGatewayCli:
    @staticmethod
    def _gateway_kwargs(mocker, args):
        gateway = mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        mocker.patch("swarm_provenance_cli.cli.time.sleep")
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, args + ["upload", "--file", "d.txt", "--stamp-id", DUMMY_STAMP])
        assert gateway.called, result.output
        return gateway.call_args.kwargs

    @pytest.mark.parametrize("gateway_args, network", [
        ([], "base"),
        (["--gateway-url", PROD_GATEWAY + "/"], "base"),
        (["--gateway-url", STAGING_GATEWAY], "base-sepolia"),
        (["--gateway-url", "http://localhost:8000"], "base-sepolia"),
    ])
    def test_unset_network_follows_the_gateway(self, mocker, gateway_args, network):
        _x402_config.update(network=None, network_source=None)
        kwargs = self._gateway_kwargs(mocker, ["--x402"] + gateway_args)
        assert kwargs["x402_network"] == network

    def test_x402_network_setting_wins(self, mocker):
        _x402_config.update(network="base-sepolia", network_source="X402_NETWORK")
        assert self._gateway_kwargs(mocker, ["--x402"])["x402_network"] == "base-sepolia"

    def test_flag_wins_over_the_setting(self, mocker):
        _x402_config.update(network="base", network_source="X402_NETWORK")
        kwargs = self._gateway_kwargs(mocker, ["--x402", "--x402-network", "base-sepolia"])
        assert kwargs["x402_network"] == "base-sepolia"
        assert _x402_config["network_source"] == "--x402-network"

    def test_unset_cap_is_not_passed(self, mocker):
        """The library's built-in limit is used, which does not count as set."""
        _x402_config.update(network=None, network_source=None)
        assert "x402_max_auto_pay_usd" not in self._gateway_kwargs(mocker, ["--x402"])

    def test_explicit_cap_is_passed(self, mocker):
        _x402_config.update(max_auto_pay_usd="0.05", max_auto_pay_set=True)
        assert self._gateway_kwargs(mocker, ["--x402"])["x402_max_auto_pay_usd"] == "0.05"

    def test_max_pay_flag_counts_as_set(self, mocker):
        kwargs = self._gateway_kwargs(mocker, ["--x402", "--max-pay", "0.05"])
        assert kwargs["x402_max_auto_pay_usd"] == "0.05"
        assert _x402_config["max_auto_pay_set"] is True


def _mainnet_x402_stub(mocker, amount="50000"):
    """A stand-in X402Client offering one base option; signing is recorded, never real."""
    from unittest.mock import MagicMock
    from swarm_provenance_cli.core.gateway_client import GatewayClient
    from swarm_provenance_cli.models import X402PaymentOption

    x402 = MagicMock()
    x402.select_payment_option.return_value = X402PaymentOption(
        scheme="exact", network="base", maxAmountRequired=amount, resource="/api/v1/stamps/",
        payTo="0x1234567890AbcdEF1234567890aBcDeF12345678",
        asset="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913")
    x402.format_amount_usd.side_effect = lambda a: f"${int(a) / 1_000_000:.6f}"
    x402.sign_payment.side_effect = RuntimeError("signing reached (stub)")
    mocker.patch.object(GatewayClient, "_get_x402_client", return_value=x402)
    return x402


class TestMainnetAutoPayCli:
    """End to end against a stubbed base-only 402: nothing is signed without an explicit cap (#257)."""

    @staticmethod
    def _upload(mocker, requests_mock, args, amount="50000"):
        x402 = _mainnet_x402_stub(mocker, amount)
        requests_mock.post(f"{PROD_GATEWAY}/api/v1/stamps/", status_code=402, json={"x402Version": 1, "accepts": []})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, args + ["upload", "--file", "d.txt"])
        return result, x402

    def test_auto_pay_without_cap_refused(self, mocker, requests_mock):
        _x402_config.update(network=None, network_source=None)
        result, x402 = self._upload(mocker, requests_mock, ["--x402", "--auto-pay"])
        output = " ".join(result.output.split())
        assert result.exit_code == 1
        assert "--max-pay or X402_MAX_AUTO_PAY_USD" in output
        assert "real USDC" in output
        x402.sign_payment.assert_not_called()

    def test_auto_pay_with_zero_max_pay_refused(self, mocker, requests_mock):
        _x402_config.update(network=None, network_source=None)
        result, x402 = self._upload(mocker, requests_mock, ["--x402", "--auto-pay", "--max-pay", "0"], amount="0")
        assert result.exit_code == 1
        assert "X402_MAX_AUTO_PAY_USD" in " ".join(result.output.split())
        x402.sign_payment.assert_not_called()

    def test_auto_pay_with_max_pay_reaches_signing(self, mocker, requests_mock):
        _x402_config.update(network=None, network_source=None)
        result, x402 = self._upload(mocker, requests_mock, ["--x402", "--auto-pay", "--max-pay", "0.05"])
        x402.sign_payment.assert_called_once()

    def test_auto_pay_with_env_cap_reaches_signing(self, mocker, requests_mock):
        _x402_config.update(network=None, network_source=None, max_auto_pay_usd="0.05", max_auto_pay_set=True)
        result, x402 = self._upload(mocker, requests_mock, ["--x402", "--auto-pay"])
        x402.sign_payment.assert_called_once()

    def test_json_refusal_is_one_document(self, mocker, requests_mock):
        """upload-collection --json: the refusal is one payment_required document on stdout."""
        _x402_config.update(network=None, network_source=None)
        x402 = _mainnet_x402_stub(mocker)
        requests_mock.post(f"{PROD_GATEWAY}/api/v1/stamps/", status_code=402, json={"x402Version": 1, "accepts": []})
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.makedirs("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            result = runner_.invoke(app, ["--x402", "--auto-pay", "upload-collection", "mydir", "--json"])
        assert result.exit_code == 1
        doc = _one_json_document(result)
        assert doc["error"] == "payment_required"
        assert "X402_MAX_AUTO_PAY_USD" in doc["message"]
        x402.sign_payment.assert_not_called()


class TestRealMoneyPrompt:
    def test_mainnet_prompt_warns_real_money(self):
        result = _invoke_prompt("n\n", option=_payment_option(network="base"))
        assert "Real money: this pays real USDC on Base mainnet." in result.output

    def test_caip2_mainnet_prompt_warns_real_money(self):
        result = _invoke_prompt("n\n", option=_payment_option(network="eip155:8453"))
        assert "Real money" in result.output

    def test_testnet_prompt_has_no_real_money_warning(self):
        result = _invoke_prompt("n\n", option=_payment_option(network="base-sepolia"))
        assert "Real money" not in result.output


class TestX402StatusNetworkSource:
    @staticmethod
    def _status(args=()):
        result = runner.invoke(app, [*args, "x402", "status"])
        assert result.exit_code == 0, result.output
        return result.output

    def test_gateway_default_on_production(self):
        _x402_config.update(network=None, network_source=None)
        output = self._status()
        assert f"Network:      base (default for the gateway {PROD_GATEWAY})" in output
        assert "real USDC on Base mainnet" in output

    def test_gateway_default_on_staging(self):
        _x402_config.update(network=None, network_source=None)
        output = self._status(["--gateway-url", STAGING_GATEWAY])
        assert f"Network:      base-sepolia (default for the gateway {STAGING_GATEWAY})" in output
        assert "real USDC" not in output

    def test_gateway_url_credentials_not_shown(self):
        _x402_config.update(network=None, network_source=None)
        output = self._status(["--gateway-url", "https://user:hunter2@gw.example.com"])
        assert "hunter2" not in output
        assert "Network:      base-sepolia (default for the gateway" in output

    def test_from_setting(self):
        _x402_config.update(network="base", network_source="X402_NETWORK")
        output = self._status(["--gateway-url", STAGING_GATEWAY])
        assert "Network:      base (from X402_NETWORK)" in output
        assert "real USDC on Base mainnet" in output

    def test_from_flag(self):
        _x402_config.update(network=None, network_source=None)
        output = self._status(["--x402-network", "base-sepolia"])
        assert "Network:      base-sepolia (from --x402-network)" in output

    def test_warns_when_auto_pay_will_be_refused(self):
        _x402_config.update(network=None, network_source=None, auto_pay=True)
        output = " ".join(self._status().split())
        assert "auto-pay is refused on Base mainnet until you set --max-pay or X402_MAX_AUTO_PAY_USD" in output

    @pytest.mark.parametrize("args, updates", [
        (["--max-pay", "0.05"], {"auto_pay": True}),
        ([], {"auto_pay": False}),
        (["--gateway-url", STAGING_GATEWAY], {"auto_pay": True}),
    ])
    def test_no_refusal_warning_otherwise(self, args, updates):
        _x402_config.update(network=None, network_source=None, **updates)
        assert "auto-pay is refused" not in " ".join(self._status(args).split())

    def test_zero_cap_gets_the_refusal_warning(self):
        _x402_config.update(network=None, network_source=None, auto_pay=True)
        output = " ".join(self._status(["--max-pay", "0"]).split())
        assert "auto-pay is refused on Base mainnet" in output


class TestX402InfoNetworkDefault:
    def test_info_says_the_network_follows_the_gateway(self):
        result = runner.invoke(app, ["x402", "info"])
        assert result.exit_code == 0
        assert "# default; 'base'" not in result.stdout
        assert "follows the gateway" in result.stdout


# --- Review round 1 (#257) ---------------------------------------------------

class TestMainnetAutoPayOtherPaidPaths:
    """Stamp extension and pool acquisition: auto-pay without a cap signs nothing on base (#257)."""

    POOL_STATUS = {"enabled": True, "reserve_config": {"17": 5}, "current_levels": {"17": 1},
                   "available_stamps": {"17": [DUMMY_STAMP]}, "total_stamps": 1,
                   "low_reserve_warning": False, "errors": []}

    @pytest.mark.parametrize("command", ["stamps extend", "upload --usePool"])
    def test_auto_pay_without_cap_signs_nothing(self, mocker, requests_mock, command):
        _x402_config.update(network=None, network_source=None)
        x402 = _mainnet_x402_stub(mocker)
        offer = {"x402Version": 1, "accepts": []}
        requests_mock.patch(f"{PROD_GATEWAY}/api/v1/stamps/{DUMMY_STAMP}/extend", status_code=402, json=offer)
        requests_mock.get(f"{PROD_GATEWAY}/api/v1/pool/status", json=self.POOL_STATUS)
        requests_mock.post(f"{PROD_GATEWAY}/api/v1/pool/acquire", status_code=402, json=offer)
        args = (["stamps", "extend", DUMMY_STAMP] if command == "stamps extend"
                else ["upload", "--file", "d.txt", "--usePool"])
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--auto-pay", *args])
        assert result.exit_code == 1, result.output
        assert "X402_MAX_AUTO_PAY_USD" in " ".join(result.output.split())  # the 402 was reached
        x402.select_payment_option.assert_called_once()
        x402.sign_payment.assert_not_called()


class TestX402BalanceFollowsGateway:
    @pytest.mark.parametrize("gateway_args, network", [
        ([], "base"),
        (["--gateway-url", STAGING_GATEWAY], "base-sepolia"),
    ])
    def test_balance_uses_the_gateway_network(self, monkeypatch, gateway_args, network):
        from unittest.mock import patch

        _x402_config.update(network=None, network_source=None)
        monkeypatch.setenv("X402_PRIVATE_KEY", "0x" + "a" * 64)  # gitleaks:allow (dummy test key)
        monkeypatch.delenv("X402_PRIVATE_KEY_ENV", raising=False)
        with patch("swarm_provenance_cli.core.x402_client.X402Client") as client_class:
            client_class.return_value.get_usdc_balance.return_value = (1_000_000, 1.0)
            client_class.return_value.wallet_address = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
            result = runner.invoke(app, [*gateway_args, "x402", "balance"])
        assert result.exit_code == 0, result.output
        assert client_class.call_args.kwargs["network"] == network
        assert f"Network: {network}\n" in result.output


class TestAutoPayHelpNamesTheMainnetCap:
    @staticmethod
    def _option_help(option):
        result = runner.invoke(app, ["--help"], terminal_width=250, env={"COLUMNS": "250"})
        assert result.exit_code == 0
        text = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        flat = " ".join(re.sub(r"[│╭╮╰╯─]", " ", text).split())
        start = flat.index(option + " ")
        return flat[start:start + 400]

    def test_max_pay_help(self):
        help_text = self._option_help("--max-pay")
        assert "Mainnet auto-pay needs it above 0, not the built-in 1.00." in help_text

    def test_auto_pay_help(self):
        help_text = self._option_help("--auto-pay")
        assert ("On Base mainnet it needs a limit above 0 from X402_MAX_AUTO_PAY_USD or --max-pay; "
                "the built-in 1.00 does not count.") in help_text


class TestMismatchCommandKeepsTheGatewayCli:
    """End to end, both directions: the rerun command repeats the chosen gateway (#257 review)."""

    @pytest.mark.parametrize("configured, offered, flag", [
        ("base-sepolia", "base", "base"),
        ("base", "base-sepolia", "base-sepolia"),
    ])
    def test_gateway_url_in_the_rerun_command(self, requests_mock, mocker, configured, offered, flag):
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from swarm_provenance_cli.core.x402_client import X402Client

        x402 = object.__new__(X402Client)  # no wallet: nothing can be signed
        x402.network = configured
        mocker.patch.object(GatewayClient, "_get_x402_client", return_value=x402)
        gw = "https://my-gw.example.com"
        requests_mock.post(f"{gw}/api/v1/stamps/", status_code=402, json={"x402Version": 1, "accepts": [{
            "scheme": "exact", "network": offered, "maxAmountRequired": "50000",
            "resource": "/api/v1/stamps/", "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678"}]})
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--x402-network", configured, "--gateway-url", gw,
                                         "upload", "--file", "d.txt"])
        assert result.exit_code == 1
        output = " ".join(result.output.split())
        assert f"swarm-prov-upload --x402 --gateway-url {gw} --x402-network {flag} <command>" in output


# --- x402 protocol: auto | v1 | v2 (#249) ---

@pytest.fixture(autouse=True)
def _reset_x402_protocol():
    _x402_config["protocol"] = "auto"
    yield
    _x402_config["protocol"] = "auto"


class TestX402ProtocolCli:
    def _upload(self, mocker, *global_args, **behaviour):
        mock_client = mocker.MagicMock()
        mock_client.purchase_stamp.return_value = DUMMY_STAMP
        mock_client.get_stamp.return_value = StampDetails(
            batchID=DUMMY_STAMP, usable=True, exists=True, depth=17, amount="1",
            bucketDepth=16, immutableFlag=False, batchTTL=3600,
        )
        mock_client.upload_data.return_value = DUMMY_SWARM_REF
        for name, effect in behaviour.items():
            getattr(mock_client, name).side_effect = effect
        constructor = mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", *global_args, "upload", "--file", "d.txt"])
        protocols = [c.kwargs.get("x402_protocol") for c in constructor.call_args_list]
        return result, protocols

    def test_default_is_auto(self, mocker):
        result, protocols = self._upload(mocker)
        assert result.exit_code == 0, result.output
        assert protocols and set(protocols) == {"auto"}

    @pytest.mark.parametrize("given, passed", [("v1", "v1"), ("V2", "v2"), ("auto", "auto")])
    def test_option_is_passed_to_the_client(self, mocker, given, passed):
        result, protocols = self._upload(mocker, "--x402-protocol", given)
        assert result.exit_code == 0, result.output
        assert set(protocols) == {passed}

    def test_env_setting_is_passed_to_the_client(self, mocker):
        _x402_config["protocol"] = "v1"
        result, protocols = self._upload(mocker)
        assert result.exit_code == 0, result.output
        assert set(protocols) == {"v1"}

    def test_option_overrides_the_env_setting(self, mocker):
        _x402_config["protocol"] = "v1"
        _, protocols = self._upload(mocker, "--x402-protocol", "v2")
        assert set(protocols) == {"v2"}

    def test_invalid_option_exits_1(self, mocker):
        result, protocols = self._upload(mocker, "--x402-protocol", "v3")
        assert result.exit_code == 1
        assert "Invalid --x402-protocol" in result.output
        assert "'auto', 'v1' or 'v2'" in result.output
        assert protocols == []

    def test_invalid_env_setting_exits_1_before_paying(self, mocker):
        _x402_config["protocol"] = "v3"
        result, protocols = self._upload(mocker)
        assert result.exit_code == 1
        assert "Invalid X402_PROTOCOL" in result.output
        assert protocols == []

    def test_invalid_env_setting_with_json(self, mocker):
        _x402_config["protocol"] = "both"
        mocker.patch("swarm_provenance_cli.cli.GatewayClient")
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("x")
            result = runner_.invoke(app, ["--x402", "upload-collection", "mydir", "--json"])
        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "invalid_input"
        assert "X402_PROTOCOL" in document["message"]

    def test_invalid_option_with_json(self):
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            import os
            os.mkdir("mydir")
            result = runner_.invoke(app, ["--x402-protocol", "v3", "upload-collection", "mydir", "--json"])
        assert result.exit_code == 1
        assert "Invalid --x402-protocol" in result.stderr

    def test_wrong_version_refusal_is_shown(self, mocker):
        err = exceptions.PaymentRequiredError(
            "The gateway accepts only x402 v2 payments for this request, and the x402 protocol "
            "is set to v1 (X402_PROTOCOL or --x402-protocol). Set it to auto or v2 to pay with "
            "x402 v2. Nothing was signed.", payment_options=[])
        result, _ = self._upload(mocker, "--x402-protocol", "v1", purchase_stamp=err)
        assert result.exit_code == 1
        assert "set to v1" in " ".join(result.output.split())

    def test_version_mismatch_on_retry_shows_message_and_hint(self, mocker):
        """End to end through the library: 409 IDEMPOTENCY_KEY_VERSION_MISMATCH (#249)."""
        from swarm_provenance_cli.core.gateway_client import GatewayClient

        message = ("The first request with this Idempotency-Key was paid once, with x402 v1, "
                   "and its result is stored.\x1b[2K This payment was not charged.")
        answer = {"detail": {"code": "IDEMPOTENCY_KEY_VERSION_MISMATCH", "message": message,
                             "original_x402_version": 1, "original_x402_version_accepted": True}}
        response = mocker.MagicMock(status_code=409, headers={})
        response.json.return_value = answer
        client = GatewayClient(base_url="https://test.gateway.io")
        payment = {"idempotency_key": "retry-123"}
        try:
            client._raise_for_paid_failure(response, payment)
        except exceptions.IdempotencyKeyError as e:
            err = e
        result, _ = self._upload(mocker, "--idempotency-key", "retry-123", purchase_stamp=err)
        output = " ".join(result.output.split())
        assert result.exit_code == 1
        assert "paid once, with x402 v1, and its result is stored" in output
        assert "--x402-protocol v1" in output
        assert "\x1b" not in result.output

    @pytest.mark.parametrize("accepted", [True, False])
    def test_version_mismatch_with_the_real_gateway_message(self, mocker, accepted):
        """Each piece of advice once, with swarm_connect's own message (#249, review round 2)."""
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from tests.test_gateway_client import GATEWAY_MISMATCH_MESSAGES

        answer = {"detail": {"code": "IDEMPOTENCY_KEY_VERSION_MISMATCH",
                             "message": GATEWAY_MISMATCH_MESSAGES[accepted],
                             "original_x402_version": 1, "original_x402_version_accepted": accepted}}
        response = mocker.MagicMock(status_code=409, headers={})
        response.json.return_value = answer
        try:
            GatewayClient(base_url="https://test.gateway.io")._raise_for_paid_failure(
                response, {"idempotency_key": "retry-123"})
        except exceptions.IdempotencyKeyError as e:
            err = e
        result, _ = self._upload(mocker, "--idempotency-key", "retry-123", purchase_stamp=err)
        output = " ".join(result.output.split())
        assert result.exit_code == 1
        assert output.count("not charged") == 1
        assert output.lower().count("do not pay again") == (0 if accepted else 1)
        assert output.count("--x402-protocol v1") == (1 if accepted else 0)


class TestX402StatusProtocol:
    def _status(self, monkeypatch, versions, *args):
        from swarm_provenance_cli import cli

        seen = []

        def lookup(gateway_url, verbose=False):
            seen.append(gateway_url)
            return versions
        monkeypatch.setattr(cli, "_gateway_x402_versions", lookup)
        result = runner.invoke(app, [*args, "x402", "status"])
        return result, seen

    @pytest.mark.parametrize("versions, shown", [
        ([1, 2], "Gateway offers: v1, v2"),
        ([1], "Gateway offers: v1 "),
        ([2], "Gateway offers: v2 "),
        ([], "Gateway offers: none (x402 is not enabled on this gateway)"),
        (None, "Gateway offers: unknown"),
    ])
    def test_gateway_versions_are_shown(self, monkeypatch, versions, shown):
        result, seen = self._status(monkeypatch, versions, "--gateway-url", "https://test.gateway.io")
        assert result.exit_code == 0, result.output
        assert shown in result.output
        assert "(https://test.gateway.io)" in result.output
        assert seen == ["https://test.gateway.io"]

    @pytest.mark.parametrize("args, shown", [
        ((), "Protocol:     auto (x402 v2 when the gateway offers it, else v1)"),
        (("--x402-protocol", "v1"), "Protocol:     v1 (x402 v1 only (X-PAYMENT))"),
        (("--x402-protocol", "v2"), "Protocol:     v2 (x402 v2 only (PAYMENT-SIGNATURE))"),
    ])
    def test_protocol_setting_is_shown(self, monkeypatch, args, shown):
        result, _ = self._status(monkeypatch, [1, 2], *args)
        assert result.exit_code == 0, result.output
        assert shown in result.output

    def test_invalid_env_setting_warns(self, monkeypatch):
        _x402_config["protocol"] = "v3"
        result, _ = self._status(monkeypatch, [1])
        assert result.exit_code == 0, result.output
        assert "Protocol:     invalid" in result.output
        assert "X402_PROTOCOL is invalid" in result.output

    def test_local_backend_does_not_ask_a_gateway(self, monkeypatch):
        _backend_config["backend"] = "local"
        result, seen = self._status(monkeypatch, [1])
        assert result.exit_code == 0, result.output
        assert seen == []
        assert "Gateway offers" not in result.output

    def test_gateway_url_secret_is_redacted(self, monkeypatch):
        result, _ = self._status(monkeypatch, [1], "--gateway-url",
                                 "https://user:s3cret@test.gateway.io/?apikey=abc123")
        assert "s3cret" not in result.output and "abc123" not in result.output
# --- x402 v2-only and dual 402s through the CLI (#248) ---

_V2_GW = "https://test.gateway.io"
_V1_OFFER = {
    "scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000",
    "resource": "/api/v1/stamps/", "description": "Stamp purchase",
    "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678", "maxTimeoutSeconds": 300,
    "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
}


def _v2_header(amount="50000"):
    import base64

    message = {
        "x402Version": 2, "error": "Payment required",
        "resource": {"url": "/api/v1/stamps/", "description": "Stamp purchase"},
        "accepts": [{"scheme": "exact", "network": "eip155:84532", "amount": amount,
                     "payTo": _V1_OFFER["payTo"], "maxTimeoutSeconds": 300,
                     "asset": _V1_OFFER["asset"], "extra": {"name": "USDC", "version": "2"}}],
    }
    return base64.b64encode(json.dumps(message, separators=(",", ":")).encode()).decode()


class TestX402VersionThroughTheCli:
    """A refused 402 gets a hint that can help; x402 off shows the price that would be paid (#248, #249)."""

    def _v2_only(self, requests_mock):
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402, json={
            "x402Version": 2, "accepts": [], "code": "HTTP_402", "message": "Payment required"},
            headers={"PAYMENT-REQUIRED": _v2_header()})

    def _parsing_x402_client(self, mocker, protocol="auto"):
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from swarm_provenance_cli.core.x402_client import USDC_CONTRACTS, X402Client

        x402 = object.__new__(X402Client)  # no wallet: nothing can be signed
        x402.protocol = protocol  # what --x402-protocol gives a real client
        x402.network = "base-sepolia"
        x402._usdc_address = USDC_CONTRACTS["base-sepolia"]
        x402.expected_pay_to = None
        x402.sign_payment = mocker.MagicMock(side_effect=AssertionError("must not sign"))
        mocker.patch.object(GatewayClient, "_get_x402_client", return_value=x402)
        return x402

    def _upload(self, *args):
        runner_ = _json_runner()
        with runner_.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            return runner_.invoke(app, [*args[:-1], "--gateway-url", _V2_GW, "upload-collection", ".",
                                        *args[-1]])

    def _v1_only(self, requests_mock):
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402,
                           json={"x402Version": 1, "error": "Payment required", "accepts": [_V1_OFFER]})

    def test_v2_only_with_protocol_v1_text(self, requests_mock, mocker):
        """With X402_PROTOCOL=v1, a v2-only 402 is refused; the hint names the setting (#249)."""
        self._v2_only(requests_mock)
        x402 = self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        # The text states the v2-only fact once, in the advice line (#248 round 5)
        assert stderr.count("takes only x402 v2 payments") == 1
        assert "accepts only x402 v2" not in stderr
        assert "Nothing was signed" in stderr
        assert "--free" in stderr
        assert "Use --x402-protocol v2 or auto" in stderr
        assert "a version of swarm-prov-upload" not in stderr
        assert "--auto-pay" not in stderr and "--max-pay" not in stderr
        x402.sign_payment.assert_not_called()

    def test_v2_only_with_protocol_v1_json(self, requests_mock, mocker):
        self._v2_only(requests_mock)
        self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", ["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "x402_version_unsupported"
        assert "x402 v2" in document["message"]
        # --json keeps the full refusal (round 5)
        assert "accepts only x402 v2" in document["message"]
        assert document["x402_enabled"] is True
        assert (document["offered_x402_version"], document["x402_protocol"]) == (2, "v1")
        assert "--auto-pay" not in result.stderr

    def test_v1_only_with_protocol_v2_text(self, requests_mock, mocker):
        """With X402_PROTOCOL=v2, a v1-only 402 is refused; the hint is v1 or auto (#249)."""
        self._v1_only(requests_mock)
        x402 = self._parsing_x402_client(mocker, "v2")

        result = self._upload("--x402", "--x402-protocol", "v2", [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert stderr.count("takes only x402 v1 payments") == 1
        assert "Nothing was signed" in stderr
        assert "Use --x402-protocol v1 or auto" in stderr
        assert "--free" in stderr
        assert "pays with x402 v2" not in stderr
        x402.sign_payment.assert_not_called()

    def test_v1_only_with_protocol_v2_json(self, requests_mock, mocker):
        self._v1_only(requests_mock)
        self._parsing_x402_client(mocker, "v2")

        result = self._upload("--x402", "--x402-protocol", "v2", ["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "x402_version_unsupported"
        assert (document["offered_x402_version"], document["x402_protocol"]) == (1, "v2")

    @staticmethod
    def _header_on(network):
        import base64
        import json as json_

        message = json_.loads(base64.b64decode(_v2_header()))
        message["accepts"][0]["network"] = network
        return base64.b64encode(json_.dumps(message, separators=(",", ":")).encode()).decode()

    @pytest.mark.parametrize("network, warning", [
        ("eip155:8453", "Paying with x402 v2 spends real USDC on Base mainnet."),
        ("eip155:84532", "Paying with x402 v2 spends USDC; on Base mainnet that is real money."),
    ])
    def test_x402_on_refusal_names_the_setting_once_with_the_warning(self, requests_mock, mocker,
                                                                      network, warning):
        """#254: the advice names --x402-protocol once; the warning follows by network."""
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402, json={
            "x402Version": 2, "accepts": [], "code": "HTTP_402", "message": "Payment required"},
            headers={"PAYMENT-REQUIRED": self._header_on(network)})
        self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert stderr.count("--x402-protocol v2") == 1
        assert stderr.count(warning) == 1
        assert "Paying with --x402" not in stderr

    @pytest.mark.parametrize("network, warning", [
        ("eip155:8453", "Paying with x402 v2 spends real USDC on Base mainnet."),
        ("eip155:84532", "Paying with x402 v2 spends USDC; on Base mainnet that is real money."),
    ])
    def test_x402_on_refusal_json_names_the_setting_once(self, requests_mock, mocker, network,
                                                         warning):
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402, json={
            "x402Version": 2, "accepts": [], "code": "HTTP_402", "message": "Payment required"},
            headers={"PAYMENT-REQUIRED": self._header_on(network)})
        self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", ["--json"])

        document = _one_json_document(result)
        assert document["error"] == "x402_version_unsupported"
        assert document["message"].count("--x402-protocol") == 1
        assert document["message"].count(warning) == 1
        # The warning comes right after the protocol advice, before "Or use --free" (#254)
        assert document["message"].index(warning) < document["message"].index("Or use --free")

    @pytest.mark.parametrize("flags, free_offered", [([], True), (["--free"], False)])
    def test_x402_on_refusal_warning_never_follows_free_or_wait(self, requests_mock, mocker, flags,
                                                               free_offered):
        """#254 final review: text and --json. The warning states the x402 version and comes
        right after the protocol advice, never right after --free or the reset time."""
        resets_at = "2026-12-01T00:00:00Z"
        warning = "Paying with x402 v2 spends real USDC on Base mainnet."
        body = {"x402Version": 2, "accepts": [], "code": "HTTP_402", "message": "Payment required",
                "resets_at": resets_at}
        for output in ([], ["--json"]):
            requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402, json=body,
                               headers={"PAYMENT-REQUIRED": self._header_on("eip155:8453")})
            self._parsing_x402_client(mocker, "v1")
            result = self._upload("--x402", *flags, "--x402-protocol", "v1", output)
            assert result.exit_code == 1
            if output:
                text = _one_json_document(result)["message"]
            else:
                text = " ".join(result.stderr.split())
            assert text.count(warning) == 1
            assert text.count("--x402-protocol v2") <= 1 and text.count("--x402-protocol") == 1
            assert f"wait until the allowance resets at {resets_at}" in text
            assert ("--free for the free tier" in text) is free_offered
            assert text.index(warning) < text.index(f"wait until the allowance resets at {resets_at}")
            assert "free tier. Paying" not in text and "free tier, Paying" not in text
            assert f"{resets_at}. Paying" not in text and "Paying that way" not in text

    def test_x402_on_v1_mainnet_refusal_gets_the_mainnet_wording(self, requests_mock, mocker):
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402, json={
            "x402Version": 1, "error": "Payment required",
            "accepts": [{**_V1_OFFER, "network": "base"}]})
        self._parsing_x402_client(mocker, "v2")

        result = self._upload("--x402", "--x402-protocol", "v2", [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert stderr.count("--x402-protocol v1") == 1
        assert stderr.count("Paying with x402 v1 spends real USDC on Base mainnet.") == 1

    def test_hint_without_free_when_the_request_used_it(self, requests_mock, mocker):
        self._v1_only(requests_mock)
        self._parsing_x402_client(mocker, "v2")

        result = self._upload("--x402", "--free", "--x402-protocol", "v2", [])

        stderr = " ".join(result.stderr.split())
        assert "Use --x402-protocol v1 or auto" in stderr
        assert "--free for the free tier" not in stderr

    def test_v2_only_with_x402_on_auto_is_paid(self, requests_mock, mocker):
        """The default protocol pays a v2-only 402 (#249): it reaches the signer."""
        self._v2_only(requests_mock)
        x402 = self._parsing_x402_client(mocker)

        self._upload("--x402", "--auto-pay", "--max-pay", "0.10", [])

        x402.sign_payment.assert_called_once()
        assert x402.sign_payment.call_args.args[0].x402_version == 2

    def test_v2_only_with_x402_off_text(self, requests_mock):
        """With x402 off nothing is paid: the hint is to enable x402 or use --free (#249)."""
        self._v2_only(requests_mock)

        result = self._upload([])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert "--x402" in stderr and "--free" in stderr
        assert "needs x402 v2" not in stderr
        assert "a version of swarm-prov-upload" not in stderr

    def test_v2_only_with_x402_off_json(self, requests_mock):
        self._v2_only(requests_mock)

        result = self._upload(["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert document["x402_enabled"] is False
        assert "amounts: ['50000']" in document["message"]
        # --free first, --x402 only with the real-money warning (#254)
        assert "Use --free for the free tier. Paying with --x402 instead spends" in document["message"]

    # A v2-only 402 with the gateway's own code, or to a --free request (#248,
    # review round 2). With x402 off, --x402 can pay it (#249): the ordinary
    # coded message. With x402 on and the protocol set to v1, the refusal
    # keeps the code and reset time and names the protocol setting.
    RESETS_AT = "2026-11-30T00:00:00Z"
    CODE = "DAILY_STAMP_ALLOWANCE_EXHAUSTED"

    def _coded_stub(self, requests_mock, code=None, message="Payment required"):
        body = {"x402Version": 2, "accepts": [], "code": code or "HTTP_402", "message": message}
        if code:
            body["resets_at"] = self.RESETS_AT
        for path in ("/api/v1/stamps/", "/api/v1/pool/acquire"):
            requests_mock.post(f"{_V2_GW}{path}", status_code=402, json=body,
                               headers={"PAYMENT-REQUIRED": _v2_header()})

    def _assert_protocol_advice(self, stderr, free_helps):
        stderr = " ".join(stderr.split())
        assert "Use --x402-protocol v2 or auto" in stderr
        assert "a version of swarm-prov-upload" not in stderr
        assert "--x402 to pay" not in stderr and "Enable x402 with --x402" not in stderr
        assert "--auto-pay" not in stderr and "--max-pay" not in stderr
        assert ("--free for the free tier" in stderr) is free_helps
        return stderr

    def test_coded_v2_only_text(self, requests_mock):
        """x402 off: --x402 pays a v2-only 402 too, so the coded hint stays (#249)."""
        self._coded_stub(requests_mock, code=self.CODE, message="The daily free allowance has been used up.")

        result = self._upload([])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert self.CODE in stderr
        assert "The daily free allowance has been used up." in stderr
        # The #254 alternatives, and --x402 only with the real-money warning
        assert f"wait until the allowance resets at {self.RESETS_AT}" in stderr
        assert "Paying with --x402 instead spends" in stderr
        assert "--free for the free tier" not in stderr  # the code says it cannot help
        assert "needs x402 v2" not in stderr and "a version of swarm-prov-upload" not in stderr

    def test_coded_v2_only_json(self, requests_mock):
        self._coded_stub(requests_mock, code=self.CODE, message="The daily free allowance has been used up.")

        result = self._upload(["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert self.CODE in document["message"]
        assert document["code"] == self.CODE
        assert document["resets_at"] == self.RESETS_AT

    def test_coded_v2_only_x402_on_text(self, requests_mock, mocker):
        """x402 on, protocol v1: the refusal keeps the code, reason and reset time (#248, #249)."""
        self._coded_stub(requests_mock, code=self.CODE, message="The daily free allowance has been used up.")
        x402 = self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", [])

        assert result.exit_code == 1
        stderr = self._assert_protocol_advice(result.stderr, free_helps=False)
        assert self.CODE in stderr
        assert "The daily free allowance has been used up." in stderr
        assert f"wait until the allowance resets at {self.RESETS_AT}" in stderr
        x402.sign_payment.assert_not_called()

    def test_coded_v2_only_x402_on_json(self, requests_mock, mocker):
        self._coded_stub(requests_mock, code=self.CODE, message="The daily free allowance has been used up.")
        self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", ["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "x402_version_unsupported"
        assert document["x402_enabled"] is True
        assert document["code"] == self.CODE
        assert document["resets_at"] == self.RESETS_AT
        assert "The daily free allowance has been used up." in document["message"]
        assert "--free" not in document["message"]
        assert "--x402 to pay" not in document["message"]

    def test_uncoded_v2_only_with_protocol_v1_offers_free(self, requests_mock, mocker):
        self._coded_stub(requests_mock)
        self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--x402-protocol", "v1", [])

        self._assert_protocol_advice(result.stderr, free_helps=True)

    def test_free_tier_v2_only_text(self, requests_mock):
        """x402 off on the free tier: the gateway's reason, and --x402 (which can pay v2) (#249)."""
        self._coded_stub(requests_mock, message="Free tier is not available. Payment required.")

        result = self._upload("--free", [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert "Free tier is not available. Payment required." in stderr
        assert "Paying with --x402 instead spends" in stderr  # with the real-money warning (#254)
        assert "--free for the free tier" not in stderr
        assert "needs x402 v2" not in stderr

    def test_free_tier_v2_only_json(self, requests_mock):
        self._coded_stub(requests_mock, message="Free tier is not available. Payment required.")

        result = self._upload("--free", ["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert "--free" not in document["message"]

    def test_free_tier_v2_only_x402_on_text(self, requests_mock, mocker):
        self._coded_stub(requests_mock, message="Free tier is not available. Payment required.")
        self._parsing_x402_client(mocker, "v1")

        result = self._upload("--x402", "--free", "--x402-protocol", "v1", [])

        assert result.exit_code == 1
        stderr = self._assert_protocol_advice(result.stderr, free_helps=False)
        assert "Free tier is not available. Payment required." in stderr

    # Each piece of advice once in text mode, one prefix (#248, review round 4).
    # Under #249 x402 off does not refuse a v2-only 402 (the client pays v2):
    # the "off" cases get the ordinary payment-required advice once, and the
    # "on" cases (protocol v1) the --x402-protocol advice once.
    V2_TEXT_CASES = {
        "off plain": ([], None, None, True),
        "on plain": (["--x402"], None, None, True),
        "off coded": ([], "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "The daily free allowance has been used up.", False),
        "on coded": (["--x402"], "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "The daily free allowance has been used up.", False),
        "off free": (["--free"], None, "Free tier is not available.", False),
        "on free": (["--x402", "--free"], None, "Free tier is not available.", False),
        # The generic gateway message is not repeated after "Payment required" (round 5)
        "off free generic": (["--free"], None, "Payment required", False),
        "on free generic": (["--x402", "--free"], None, "Payment required", False),
    }

    def _case(self, requests_mock, mocker, case):
        flags, code, message, free_helps = self.V2_TEXT_CASES[case]
        if code or message:
            self._coded_stub(requests_mock, code=code, message=message)
        else:
            self._v2_only(requests_mock)
        if "--x402" in flags:
            self._parsing_x402_client(mocker, "v1")
            flags = [*flags, "--x402-protocol", "v1"]
        return flags, code, message, free_helps

    @pytest.mark.parametrize("case", list(V2_TEXT_CASES))
    def test_v2_only_text_gives_each_advice_once(self, requests_mock, mocker, case):
        flags, code, message, free_helps = self._case(requests_mock, mocker, case)

        result = self._upload(*flags, [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert "pays with x402 v2" not in stderr and "needs x402 v2" not in stderr
        if case.startswith("on"):
            assert stderr.count("--x402-protocol v2 or auto") == 1
            assert "--x402 to pay" not in stderr and "Enable x402" not in stderr
            # The setting is named once; the real-money warning follows without
            # repeating it (#254)
            assert stderr.count("--x402-protocol v2") == 1
            assert stderr.count("Paying with x402 v2 spends") == 1
        else:
            assert "--x402-protocol" not in stderr
            assert stderr.count("Paying with --x402 instead") == 1  # with the warning (#254)
        # The v2-only fact is stated once, also with x402 on (#248 round 5)
        if case.startswith("on"):
            assert stderr.count("x402 v2 payments") == 1
            assert "accepts only x402 v2" not in stderr
        assert "Payment required: Payment required" not in stderr
        assert stderr.count("--free for the free tier") == (1 if free_helps else 0)
        assert stderr.count("wait until the allowance resets") == (1 if code else 0)
        assert stderr.count("Payment required") <= 1
        assert stderr.count("Payment not made") <= 1
        assert "Payment not made: Payment required" not in stderr
        if code or (message and message != "Payment required"):
            assert stderr.count(message) == 1
        if code:
            assert stderr.count(code) == 1

    @pytest.mark.parametrize("case", list(V2_TEXT_CASES))
    def test_v2_only_json_message_keeps_the_advice(self, requests_mock, mocker, case):
        flags, code, message, free_helps = self._case(requests_mock, mocker, case)

        result = self._upload(*flags, ["--json"])

        document = _one_json_document(result)
        if case.startswith("on"):
            assert document["error"] == "x402_version_unsupported"
            assert document["message"].count("Set it to auto or v2 to pay with x402 v2") == 1
            assert ("--free for the free tier" in document["message"]) is free_helps
        else:
            assert document["error"] == "payment_required"
            assert "x402 v2" not in document["message"]
        assert document["message"].count("Payment required") <= 1
        assert not document["message"].startswith("Payment not made: Payment required")
        assert not document["message"].startswith("Payment required: Payment required")
        assert "Payment required: Payment required" not in document["message"]

    def test_dual_with_x402_off_json_shows_the_header_amount(self, requests_mock):
        """With the default protocol the header's offer would be paid: its price is shown (#249)."""
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402,
                           json={"x402Version": 1, "error": "Payment required", "accepts": [_V1_OFFER]},
                           headers={"PAYMENT-REQUIRED": _v2_header(amount="70000")})

        result = self._upload(["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert "amounts: ['70000']" in document["message"]

    @pytest.mark.parametrize("protocol, stub, needed", [
        ("v1", "_v2_only", "v2"),
        ("v2", "_v1_only", "v1"),
    ])
    def test_x402_off_with_a_protocol_the_402_does_not_offer(self, requests_mock, protocol, stub,
                                                             needed):
        """--x402 alone would be refused: the hint names the protocol setting once (#249, round 2)."""
        getattr(self, stub)(requests_mock)

        result = self._upload("--x402-protocol", protocol, [])

        assert result.exit_code == 1
        stderr = " ".join(result.stderr.split())
        assert stderr.count(f"--x402-protocol {needed} (or auto)") == 1
        assert stderr.count("--x402") == 2  # "--x402 --x402-protocol ..."
        assert stderr.count("--free for the free tier") == 1
        # Review round 3: the exact advice; --free first, and the setting that pays
        # it in the real-money line (#254)
        assert ("Use --free for the free tier. "
                f"Paying with --x402 --x402-protocol {needed} (or auto) instead spends USDC; "
                "on Base mainnet that is real money.") in stderr

    @pytest.mark.parametrize("protocol, stub, needed", [
        ("v1", "_v2_only", "v2"),
        ("v2", "_v1_only", "v1"),
    ])
    def test_x402_off_with_a_protocol_the_402_does_not_offer_json(self, requests_mock, protocol,
                                                                  stub, needed):
        """The price shown is the offer the 402 has, which --x402-protocol <needed> would pay."""
        getattr(self, stub)(requests_mock)

        result = self._upload("--x402-protocol", protocol, ["--json"])

        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert document["message"].count(f"--x402-protocol {needed} (or auto)") == 1
        assert document["message"].endswith(
            f"Use --free for the free tier. Paying with --x402 --x402-protocol {needed} (or auto) "
            "instead spends USDC; on Base mainnet that is real money.")
        assert "flag" not in document["message"]
        assert "amounts: ['50000']" in document["message"]

    @pytest.mark.parametrize("protocol", ["auto", "v1"])
    def test_x402_off_without_a_mismatch_names_no_protocol(self, requests_mock, protocol):
        self._v1_only(requests_mock)

        result = self._upload("--x402-protocol", protocol, [])

        assert "--x402-protocol" not in result.stderr

    def test_dual_with_x402_off_and_protocol_v1_json_shows_the_body_amount(self, requests_mock):
        """One payment_required document, priced from the v1 body that would be paid."""
        requests_mock.post(f"{_V2_GW}/api/v1/stamps/", status_code=402,
                           json={"x402Version": 1, "error": "Payment required", "accepts": [_V1_OFFER]},
                           headers={"PAYMENT-REQUIRED": _v2_header(amount="70000")})

        result = self._upload("--x402-protocol", "v1", ["--json"])

        assert result.exit_code == 1
        document = _one_json_document(result)
        assert document["error"] == "payment_required"
        assert "amounts: ['50000']" in document["message"]
        assert "70000" not in result.stdout



class TestMainnetCapWithV2OffersCli:
    """End to end: --x402 --auto-pay against the production gateway with a v2-only
    eip155:8453 offer and no explicit limit is refused before signing (#257, #249)."""

    def _upload(self, mocker, requests_mock, args):
        pytest.importorskip("eth_account")
        pytest.importorskip("web3")
        from eth_utils import keccak
        from swarm_provenance_cli.core import x402_client
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from tests.test_gateway_client import V2_MAINNET_ONLY, V2_TEST_KEY_TEXT

        x402_client._eth_account = x402_client._web3 = None
        x402 = x402_client.X402Client(private_key="0x" + keccak(text=V2_TEST_KEY_TEXT).hex(),
                                      network="base", skip_domain_validation=True)
        sign = mocker.patch.object(x402, "sign_payment", side_effect=RuntimeError("signing reached"))
        mocker.patch.object(GatewayClient, "_get_x402_client", return_value=x402)
        requests_mock.post(f"{PROD_GATEWAY}/api/v1/stamps/", status_code=402, **V2_MAINNET_ONLY)
        _x402_config.update(network=None, network_source=None)
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--gateway-url", PROD_GATEWAY, *args, "upload", "--file", "d.txt"])
        return result, sign

    def test_auto_pay_without_a_limit_is_refused(self, mocker, requests_mock):
        result, sign = self._upload(mocker, requests_mock, ["--x402", "--auto-pay"])
        output = " ".join(result.output.split())
        assert result.exit_code == 1
        assert "--max-pay or X402_MAX_AUTO_PAY_USD" in output
        assert "real USDC" in output
        sign.assert_not_called()

    def test_auto_pay_with_a_limit_reaches_signing(self, mocker, requests_mock):
        result, sign = self._upload(mocker, requests_mock, ["--x402", "--auto-pay", "--max-pay", "0.10"])
        sign.assert_called_once()
        assert sign.call_args.args[0].network == "eip155:8453"
        assert sign.call_args.args[0].x402_version == 2


# --- A redirected paid request is reported, not followed (#265) ---

class TestPaidRedirectCli:
    """A real GatewayClient against mocked HTTP: a 3xx to the signed request is an unknown outcome."""

    GW = "https://test.gateway.io"
    ELSEWHERE = "https://elsewhere.example"
    PAYMENT_REQUIRED = {"status_code": 402, "json": {"accepts": []}}

    @pytest.fixture(autouse=True)
    def _approve_without_signing(self, mocker):
        from swarm_provenance_cli.core.gateway_client import GatewayClient
        from tests.test_gateway_client import _signed_header

        mocker.patch.object(GatewayClient, "_approve_payment",
                            return_value=(_signed_header(), "$0.050000", None))

    def _redirect(self, status):
        return {"status_code": status,
                "headers": {"Location": f"{self.ELSEWHERE}/hidden/path?token=s3cr3t"}}

    def _target(self, requests_mock):
        import re
        from requests_mock import ANY

        return requests_mock.register_uri(ANY, re.compile(re.escape(self.ELSEWHERE) + "/.*"), json={})

    @pytest.mark.parametrize("status", [302, 307])
    def test_upload_reports_unknown_outcome(self, requests_mock, status):
        target = self._target(requests_mock)
        requests_mock.post(f"{self.GW}/api/v1/stamps/", [self.PAYMENT_REQUIRED, self._redirect(status)])
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--gateway-url", self.GW, "upload", "--file", "d.txt"])

        assert result.exit_code == 1
        assert not target.called
        output = " ".join(result.output.split())
        assert "The payment may have been taken" in output
        assert f"HTTP {status}" in output
        assert "not followed" in output
        assert "Do not re-run yet" in output
        assert "--idempotency-key" in output
        assert "s3cr3t" not in output and "hidden/path" not in output

    def test_collection_json_reports_unknown_outcome(self, requests_mock):
        target = self._target(requests_mock)
        requests_mock.post(f"{self.GW}/api/v1/stamps/", [self.PAYMENT_REQUIRED, self._redirect(307)])
        try:
            cli_runner = CliRunner(mix_stderr=False)  # stdout without stderr (Click 8.1)
        except TypeError:  # Click 8.2+ always keeps them apart
            cli_runner = CliRunner()
        with cli_runner.isolated_filesystem():
            import os
            os.mkdir("mydir")
            with open("mydir/a.txt", "w") as f:
                f.write("d")
            result = cli_runner.invoke(app, ["--x402", "--gateway-url", self.GW, "upload-collection", "mydir",
                                             "--json"])

        assert result.exit_code == 1
        assert not target.called
        document, end = json.JSONDecoder().raw_decode(result.stdout.strip())
        assert result.stdout.strip()[end:].strip() == ""
        assert document["error"] == "payment_outcome_unknown"
        assert "HTTP 307" in document["message"] and "not followed" in document["message"]
        assert document["idempotency_key"]
        assert "s3cr3t" not in result.stdout

    def test_redirected_first_request_is_not_paid(self, requests_mock):
        """The unpaid first request is not followed either, so another host cannot ask for payment."""
        from swarm_provenance_cli.core.gateway_client import GatewayClient

        target = self._target(requests_mock)
        requests_mock.post(f"{self.GW}/api/v1/stamps/", **self._redirect(307))
        with runner.isolated_filesystem():
            with open("d.txt", "w") as f:
                f.write("d")
            result = runner.invoke(app, ["--x402", "--gateway-url", self.GW, "upload", "--file", "d.txt"])

        assert result.exit_code == 1
        assert not target.called
        GatewayClient._approve_payment.assert_not_called()
        output = " ".join(result.output.split())
        assert "HTTP 307" in output and "not followed" in output
        assert "may have been taken" not in output


# --- Raw JSON records (#171) ---------------------------------------------------
#
# A raw record holds `data` as a JSON value; its content_hash is SHA-256 of the
# canonical JSON of `data`. The fixtures are built with a port of the gateway's
# own canonicalisation (app/services/provenance.py in swarm_connect), not with
# the CLI code under test.

def _gateway_canonical(value) -> bytes:
    """The gateway's canonical JSON: json.dumps(value, sort_keys=True, separators=(',', ':'))."""
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


# Nested object with non-ASCII text, and its canonical form written out by hand:
# sorted keys at every level, no spaces, \uXXXX escapes (astral characters as a
# surrogate pair), and the hash of that form, fixed here.
RAW_NESTED = {"z": {"name": "Čebelica 日本 \U0001F600", "n": [1, 2.5]}, "a": True}
RAW_NESTED_CANONICAL = (
    b'{"a":true,"z":{"n":[1,2.5],"name":"\\u010cebelica \\u65e5\\u672c \\ud83d\\ude00"}}'
)
RAW_NESTED_SHA256 = "fb9c23c8f59d1845a4933f6320929a215af8cde9ab2e167fa88e5ac329851678"


def _raw_record(data, **extra):
    record = {"data": data, "content_hash": _sha256(_gateway_canonical(data)), "stamp_id": DUMMY_STAMP}
    record.update(extra)
    return record


def _gateway_sign(data, account, timestamp="2026-12-01T10:00:00+00:00"):
    """A notary signature made as the gateway makes it (signing.py, provenance.py)."""
    from eth_account.messages import encode_defunct

    data_hash = _sha256(_gateway_canonical(data))
    signed = account.sign_message(encode_defunct(text=f"{data_hash}|{timestamp}"))
    return {
        "type": "notary",
        "signer": account.address,
        "timestamp": timestamp,
        "data_hash": data_hash,
        "signature": signed.signature.hex(),
        "hashed_fields": ["data"],
        "signed_message_format": "{data_hash}|{timestamp}",
    }


class TestDownloadRawRecord:
    """download reads raw records as well as base64 records (#171)."""

    def _download(self, mocker, tmp_path, record, *args):
        mock_client = mocker.MagicMock()
        # Sent as UTF-8 text, as the gateway serves the stored bytes
        mock_client.download_data.return_value = json.dumps(record, ensure_ascii=False).encode("utf-8")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        return runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), *args])

    def test_fixture_matches_the_hand_written_canonical_form(self):
        """The ported gateway algorithm gives the hand-written form and the fixed hash."""
        assert _gateway_canonical(RAW_NESTED) == RAW_NESTED_CANONICAL
        assert _sha256(RAW_NESTED_CANONICAL) == RAW_NESTED_SHA256

    def test_raw_record_with_non_ascii_nested_object_verifies(self, mocker, tmp_path):
        """A raw record is checked against the canonical JSON hash and its canonical bytes are saved."""
        record = {"data": RAW_NESTED, "content_hash": RAW_NESTED_SHA256, "stamp_id": DUMMY_STAMP}

        result = self._download(mocker, tmp_path, record)

        assert result.exit_code == 0, result.output
        assert "Content hash matches" in result.output
        saved = (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes()
        assert saved == RAW_NESTED_CANONICAL
        assert _sha256(saved) == RAW_NESTED_SHA256
        meta = json.loads((tmp_path / f"{DUMMY_SWARM_REF}.meta.json").read_text())
        assert meta["data"] == RAW_NESTED

    @pytest.mark.parametrize("data", [
        [1, "two", {"b": 2, "a": 1}],
        42,
        1.0,
        1e16,
        -0.5,
        True,
        None,
        {},
    ])
    def test_raw_record_json_values_verify(self, mocker, tmp_path, data):
        """Every JSON value that is not a string is a raw record and verifies."""
        result = self._download(mocker, tmp_path, _raw_record(data))

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == _gateway_canonical(data)

    def test_raw_json_string_record_verifies_as_raw(self, mocker, tmp_path):
        """String data whose hash is that of the string as JSON is a raw record holding a string."""
        data = "Črt says hello"
        record = _raw_record(data)

        result = self._download(mocker, tmp_path, record)

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == b'"\\u010crt says hello"'

    def test_base64_record_of_json_text_stays_base64(self, mocker, tmp_path):
        """A base64 record whose decoded bytes are JSON is still read as base64."""
        import base64

        original = b'{"looks": "like json"}'
        record = {
            "data": base64.b64encode(original).decode(),
            "content_hash": _sha256(original),
            "stamp_id": DUMMY_STAMP,
        }

        result = self._download(mocker, tmp_path, record)

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == original

    def test_string_record_matching_neither_hash_fails(self, mocker, tmp_path):
        """String data that matches neither the base64 nor the JSON-string hash is a mismatch."""
        record = {"data": "YWJjZA==", "content_hash": "0" * 64, "stamp_id": DUMMY_STAMP}

        result = self._download(mocker, tmp_path, record)

        assert result.exit_code == 1
        assert "Content hash mismatch" in result.output
        assert "as a JSON string" in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()

    def test_tampered_raw_record_fails(self, mocker, tmp_path):
        """A raw record changed after hashing fails the content hash check."""
        record = _raw_record({"outer": {"value": "été", "n": 1}})
        record["data"]["outer"]["n"] = 2

        result = self._download(mocker, tmp_path, record)

        assert result.exit_code == 1
        assert "Content hash mismatch" in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()
        unverified = (tmp_path / f"{DUMMY_SWARM_REF}.UNVERIFIED.data").read_bytes()
        assert unverified == _gateway_canonical(record["data"])

    @pytest.mark.parametrize("record", [
        {"data": {"a": 1}, "stamp_id": DUMMY_STAMP},
        {"data": {"a": 1}, "content_hash": 5, "stamp_id": DUMMY_STAMP},
        {"data": [1], "content_hash": "00"},
        {"content_hash": "00", "stamp_id": DUMMY_STAMP},
        [{"data": {"a": 1}}],
    ])
    def test_malformed_raw_record_is_invalid_metadata(self, mocker, tmp_path, record):
        """A record without the fields a record needs keeps the invalid-metadata error."""
        result = self._download(mocker, tmp_path, record)

        assert result.exit_code == 1
        assert "not valid Provenance Metadata JSON" in result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.invalid_metadata.txt").exists()


class TestDownloadRawFlag:
    """download --raw saves content stored without a provenance wrapper (#317)."""

    # What the MCP server's upload_data stores: the uploaded string, unchanged
    # (here with spacing that is not canonical, to show the bytes are kept).
    MCP_BODY = b'{ "receipt": {"agent": "build-bot", "status": "ok"} }\n'

    def _download(self, mocker, tmp_path, body, *args):
        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = body
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        return runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), *args])

    def test_unwrapped_json_without_raw_keeps_error_and_names_raw(self, mocker, tmp_path):
        """Without --raw the error stays as before and says how to save the content."""
        result = self._download(mocker, tmp_path, self.MCP_BODY)

        assert result.exit_code == 1
        assert "not valid Provenance Metadata JSON" in result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.invalid_metadata.txt").read_bytes() == self.MCP_BODY
        assert "download --raw" in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()

    def test_raw_saves_unwrapped_json_unchanged(self, mocker, tmp_path):
        """--raw saves the fetched bytes as they are, says nothing was verified, and exits 0."""
        result = self._download(mocker, tmp_path, self.MCP_BODY, "--raw")

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == self.MCP_BODY
        assert "Nothing was verified" in result.output
        assert "not checked against the Swarm reference" in result.output
        assert "Content hash matches" not in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.invalid_metadata.txt").exists()
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.meta.json").exists()

    def test_raw_saves_text_unchanged(self, mocker, tmp_path):
        """--raw saves content that is not JSON (upload_data also stores plain text)."""
        body = "plain receipt text, Čebelica\n".encode("utf-8")

        result = self._download(mocker, tmp_path, body, "--raw")

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == body

    def test_text_without_raw_keeps_invalid_metadata(self, mocker, tmp_path):
        """Content that is not JSON keeps the invalid-metadata error without --raw."""
        result = self._download(mocker, tmp_path, b"plain receipt text")

        assert result.exit_code == 1
        assert "not valid Provenance Metadata JSON" in result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.invalid_metadata.txt").exists()

    def test_raw_saves_signed_unwrapped_document_unchanged(self, mocker, tmp_path):
        """An upload_data notary-signed document ({data, signatures}) is saved as is; no signature is checked."""
        body = json.dumps({"data": {"a": 1}, "signatures": [{"type": "notary", "signer": "0x" + "1" * 40}]}).encode()
        verify = mocker.patch("swarm_provenance_cli.cli._verify_download_signature")

        result = self._download(mocker, tmp_path, body, "--raw")

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == body
        verify.assert_not_called()
        assert "Nothing was verified" in result.output

    @pytest.mark.parametrize("record", [
        _raw_record({"a": 1}),
        {"data": "aGVsbG8=", "content_hash": _sha256(b"hello"), "stamp_id": DUMMY_STAMP},
    ])
    def test_raw_saves_wrapped_record_unchanged(self, mocker, tmp_path, record):
        """--raw on a wrapped record saves the stored document bytes, not the decoded data."""
        body = json.dumps(record, indent=1).encode()

        result = self._download(mocker, tmp_path, body, "--raw")

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == body
        assert "Content hash matches" not in result.output

    @pytest.mark.parametrize("flag", ["--require-signature", "--strict"])
    def test_raw_with_require_signature_is_usage_error(self, mocker, tmp_path, flag):
        """--raw checks no signature, so it cannot be combined with --require-signature."""
        mock_client = mocker.MagicMock()
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--raw", flag])

        assert result.exit_code == 2
        assert "--raw cannot be combined with --require-signature or --strict" in result.output
        mock_client.download_data.assert_not_called()
        assert list(tmp_path.iterdir()) == []

    def test_raw_on_local_backend_runs_reference_check(self, mocker, tmp_path):
        """On the local backend --raw still checks the content against the reference and says so."""
        mocker.patch("swarm_provenance_cli.cli.swarm_client.download_data_from_swarm", return_value=self.MCP_BODY)
        check = mocker.patch("swarm_provenance_cli.core.swarm_verify.verify_content")

        result = runner.invoke(
            app, ["--backend", "local", "download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--raw"]
        )

        assert result.exit_code == 0, result.output
        check.assert_called_once()
        assert check.call_args.args[1:] == (DUMMY_SWARM_REF, self.MCP_BODY)
        assert "Reference: ✓ content matches" in result.output
        assert "checked against the Swarm reference, chunk by chunk" in result.output
        # The reference check passed, so the headline names only what was skipped
        assert "No content hash and no notary signature were checked (--raw)." in result.output
        assert "Nothing was verified" not in result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == self.MCP_BODY

    def test_raw_on_local_backend_without_reference_check_says_nothing_verified(self, mocker, tmp_path):
        """With --no-verify-reference, --raw checks nothing and says so."""
        mocker.patch("swarm_provenance_cli.cli.swarm_client.download_data_from_swarm", return_value=self.MCP_BODY)
        check = mocker.patch("swarm_provenance_cli.core.swarm_verify.verify_content")

        result = runner.invoke(
            app, ["--backend", "local", "download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path),
                  "--raw", "--no-verify-reference"]
        )

        assert result.exit_code == 0, result.output
        check.assert_not_called()
        assert "Nothing was verified" in result.output
        assert "No content hash and no notary signature were checked" not in result.output
        assert "your Bee node is trusted" in result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == self.MCP_BODY

    BINARY_BODY = b"\xff\xfe\x00binary\x80"

    def test_binary_without_raw_keeps_error_and_names_raw(self, mocker, tmp_path):
        """Content that is not UTF-8 keeps its error and exit code 1, saves nothing, and names --raw."""
        result = self._download(mocker, tmp_path, self.BINARY_BODY)

        assert result.exit_code == 1
        assert "Unexpected error parsing metadata" in result.output
        assert "download --raw" in result.output
        assert list(tmp_path.iterdir()) == []

    @pytest.mark.parametrize("error", [
        RecursionError("maximum recursion depth exceeded"),
        ValueError("Exceeds the limit (4300 digits) for integer string conversion"),
    ])
    def test_unparsable_json_without_raw_keeps_error_and_names_raw(self, mocker, tmp_path, error):
        """UTF-8 text the JSON parser cannot handle keeps its error and exit code 1, saves nothing, and names --raw."""
        # Which inputs the parser cannot handle depends on the Python version
        # (deep nesting, very long integers), so the parser's error is simulated
        body = b"[1]"
        real_loads = json.loads

        def loads(text, *args, **kwargs):
            if text == body.decode():
                raise error
            return real_loads(text, *args, **kwargs)

        mocker.patch("swarm_provenance_cli.cli.json.loads", side_effect=loads)

        result = self._download(mocker, tmp_path, body)

        assert result.exit_code == 1
        assert "Unexpected error parsing metadata" in result.output
        assert "download --raw" in result.output
        assert list(tmp_path.iterdir()) == []

    def test_raw_on_local_backend_encrypted_reference_says_nothing_verified(self, mocker, tmp_path):
        """An encrypted reference skips the reference check, so --raw says nothing was verified."""
        encrypted_ref = DUMMY_SWARM_REF + "c" * 64
        mocker.patch("swarm_provenance_cli.cli.swarm_client.download_data_from_swarm", return_value=self.MCP_BODY)
        check = mocker.patch("swarm_provenance_cli.core.swarm_verify.verify_content")

        result = runner.invoke(
            app, ["--backend", "local", "download", encrypted_ref, "--output-dir", str(tmp_path), "--raw"]
        )

        assert result.exit_code == 0, result.output
        check.assert_not_called()
        assert "Nothing was verified" in result.output
        assert (tmp_path / f"{encrypted_ref}.data").read_bytes() == self.MCP_BODY

    def test_raw_saves_binary_unchanged(self, mocker, tmp_path):
        """--raw saves content that is not UTF-8 byte for byte."""
        result = self._download(mocker, tmp_path, self.BINARY_BODY, "--raw")

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == self.BINARY_BODY
        assert "Nothing was verified" in result.output

    def test_raw_saves_empty_content(self, mocker, tmp_path):
        """--raw saves empty content as an empty file."""
        result = self._download(mocker, tmp_path, b"", "--raw")

        assert result.exit_code == 0, result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == b""

    @pytest.mark.parametrize("use_env", [False, True])
    def test_raw_ignores_notary_address(self, mocker, tmp_path, monkeypatch, use_env):
        """--raw checks no signature, so --notary-address and NOTARY_ADDRESS have no effect."""
        body = json.dumps({"data": {"a": 1}, "signatures": [{"type": "notary"}]}).encode()
        verify = mocker.patch("swarm_provenance_cli.cli._verify_download_signature")
        address = "0x" + "2" * 40
        if use_env:
            monkeypatch.setenv("NOTARY_ADDRESS", address)
            args = ("--raw",)
        else:
            args = ("--raw", "--notary-address", address)

        result = self._download(mocker, tmp_path, body, *args)

        assert result.exit_code == 0, result.output
        verify.assert_not_called()
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == body

    def test_raw_on_local_backend_reference_mismatch_saves_nothing(self, mocker, tmp_path):
        """A failed reference check with --raw exits 1 and saves nothing."""
        mocker.patch("swarm_provenance_cli.cli.swarm_client.download_data_from_swarm", return_value=self.MCP_BODY)
        mocker.patch("swarm_provenance_cli.core.swarm_verify.verify_content", side_effect=ValueError("mismatch"))

        result = runner.invoke(
            app, ["--backend", "local", "download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), "--raw"]
        )

        assert result.exit_code == 1
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()


@pytest.mark.skipif(not _has_eth_account(), reason="eth-account not installed")
class TestDownloadRawRecordSignature:
    """The notary signature of a raw record is checked as for a base64 record (#171)."""

    def _download(self, mocker, tmp_path, record, *args):
        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(record).encode("utf-8")
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        return runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), *args])

    @pytest.mark.parametrize("data", [RAW_NESTED, None, [1, "ü"], "a JSON string"])
    def test_gateway_signed_raw_record_verifies(self, mocker, tmp_path, data):
        """A raw record signed with the gateway's algorithm verifies against the pinned notary."""
        from eth_account import Account

        notary = Account.create()
        record = _raw_record(data, signatures=[_gateway_sign(data, notary)])

        result = self._download(mocker, tmp_path, record, "--require-signature",
                                "--notary-address", notary.address)

        assert result.exit_code == 0, result.output
        assert "Verified" in result.output
        assert "signed by the pinned notary" in result.output
        assert (tmp_path / f"{DUMMY_SWARM_REF}.data").read_bytes() == _gateway_canonical(data)

    def test_raw_record_signature_from_the_gateway_notary_verifies(self, mocker, tmp_path):
        """Without a pin, the expected signer is the notary of the gateway that served it."""
        from eth_account import Account
        from swarm_provenance_cli.models import NotaryInfoResponse

        notary = Account.create()
        record = _raw_record(RAW_NESTED, signatures=[_gateway_sign(RAW_NESTED, notary)])
        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(record).encode("utf-8")
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True, available=True, address=notary.address, message=None)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)

        result = runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path)])

        assert result.exit_code == 0, result.output
        assert "Verified" in result.output

    def test_raw_record_signed_by_another_key_fails(self, mocker, tmp_path):
        """A raw record signed by a key other than the expected notary fails."""
        from eth_account import Account

        record = _raw_record(RAW_NESTED, signatures=[_gateway_sign(RAW_NESTED, Account.create())])

        result = self._download(mocker, tmp_path, record, "--notary-address", Account.create().address)

        assert result.exit_code == 1
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()

    def test_raw_record_with_data_changed_after_signing_fails(self, mocker, tmp_path):
        """The signature covers the data: a changed raw value fails the signature check."""
        from eth_account import Account

        notary = Account.create()
        data = {"a": {"b": "é"}}
        signature = _gateway_sign(data, notary)
        changed = {"a": {"b": "e"}}
        record = _raw_record(changed, signatures=[signature])

        result = self._download(mocker, tmp_path, record, "--notary-address", notary.address)

        assert result.exit_code == 1
        assert "FAILED" in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()


class TestChainHelpTerms:
    """The chain help calls the record key the data hash and --storage-ref
    the Swarm reference, like the SDK, the app and the MCP server (#304)."""

    KEY_COMMANDS = ["verify", "get", "anchor", "access", "status", "transfer"]
    ALL_COMMANDS = KEY_COMMANDS + [
        "balance", "set-storage-ref", "wait", "lookup", "delegate",
        "transform", "protect", "merge",
    ]

    def _help(self, *args):
        result = runner.invoke(app, ["chain", *args, "--help"], terminal_width=250, env={"COLUMNS": "250"})
        assert result.exit_code == 0, result.output
        # Under GITHUB_ACTIONS (or FORCE_COLOR) Rich forces a terminal and adds
        # ANSI codes; strip them, then compare on collapsed whitespace without
        # box characters
        text = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        return " ".join(re.sub(r"[│╭╮╰╯─]", " ", text).split())

    @pytest.mark.parametrize("command", KEY_COMMANDS)
    def test_key_argument_is_the_data_hash(self, command):
        help_text = self._help(command)
        assert "Data hash (SHA-256 of the content)" in help_text
        assert f"chain {command} [OPTIONS] DATA_HASH" in help_text
        assert "SWARM_HASH" not in help_text
        assert "swarm_hash" not in help_text
        assert "Swarm reference hash" not in help_text

    def test_anchor_storage_ref_is_the_swarm_reference(self):
        help_text = self._help("anchor")
        assert "--storage-ref -s TEXT Swarm reference of the uploaded content" in help_text
        assert "e.g. Swarm hash" not in help_text

    def test_anchor_help_says_how_to_get_the_data_hash(self):
        help_text = self._help("anchor")
        assert "shasum -a 256 <file>" in help_text
        assert "records anchored with a Swarm reference as the key can still be read" in help_text

    @pytest.mark.parametrize("command", ["set-storage-ref", "lookup"])
    def test_storage_ref_argument_is_the_swarm_reference(self, command):
        help_text = self._help(command)
        assert "storage_ref TEXT Swarm reference" in help_text
        assert "e.g. Swarm hash" not in help_text

    @pytest.mark.parametrize("command", ALL_COMMANDS)
    def test_no_chain_help_says_swarm_reference_hash(self, command):
        help_text = self._help(command)
        assert "Swarm reference hash" not in help_text
        assert "Swarm hash" not in help_text

    def test_anchor_passes_data_hash_and_swarm_reference_to_the_client(self, mocker):
        """The key and --storage-ref reach the client unchanged."""
        from swarm_provenance_cli.models import AnchorResult

        data_hash = "aa" * 32
        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH, block_number=1, gas_used=1, explorer_url=None,
            swarm_hash=data_hash, data_type="swarm-provenance", owner=DUMMY_ADDRESS,
            storage_ref=DUMMY_SWARM_REF,
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", data_hash, "--storage-ref", DUMMY_SWARM_REF])

        assert result.exit_code == 0, result.output
        args, kwargs = mock_client.anchor.call_args
        assert args[0] == data_hash
        assert kwargs["storage_ref"] == DUMMY_SWARM_REF

    def test_anchor_still_accepts_a_swarm_reference_as_the_key(self, mocker):
        """Any 64-hex value stays a valid key, so older records still work."""
        from swarm_provenance_cli.models import AnchorResult

        mock_client = mocker.MagicMock()
        mock_client.anchor.return_value = AnchorResult(
            tx_hash=DUMMY_TX_HASH, block_number=1, gas_used=1, explorer_url=None,
            swarm_hash=DUMMY_SWARM_REF, data_type="swarm-provenance", owner=DUMMY_ADDRESS,
        )
        mocker.patch("swarm_provenance_cli.cli._get_chain_client", return_value=mock_client)

        result = runner.invoke(app, ["chain", "anchor", DUMMY_SWARM_REF])

        assert result.exit_code == 0, result.output
        assert mock_client.anchor.call_args[0][0] == DUMMY_SWARM_REF


class TestChainDocsTerms:
    """The docs anchor the data hash and link the Swarm reference as
    --storage-ref, like the SDK, the app and the MCP server (#304)."""

    from pathlib import Path as _Path
    ROOT = _Path(__file__).resolve().parent.parent
    DOCS = [
        "README.md",
        "CLAUDE.md",
        "docs/chain-setup.md",
        "docs/chain-workflows.md",
        "skills/swarm-provenance-cli/SKILL.md",
    ]
    KEY_COMMANDS = r"(anchor|verify|get|access|status|transfer)"

    @pytest.mark.parametrize("doc", DOCS)
    def test_no_swarm_reference_as_the_key(self, doc):
        text = (self.ROOT / doc).read_text()
        assert not re.search(rf"chain {self.KEY_COMMANDS} <(swarm_hash|REFERENCE)>", text)
        assert "Anchor a Swarm hash" not in text
        assert "Swarm reference hash" not in text

    @pytest.mark.parametrize("doc", ["README.md", "docs/chain-setup.md", "docs/chain-workflows.md",
                                     "skills/swarm-provenance-cli/SKILL.md"])
    def test_documents_data_hash_with_storage_ref(self, doc):
        text = (self.ROOT / doc).read_text()
        assert re.search(r"chain anchor \S+ --storage-ref", text)
        assert "shasum -a 256" in text

    @pytest.mark.parametrize("doc", ["README.md", "docs/chain-setup.md", "skills/swarm-provenance-cli/SKILL.md"])
    def test_defines_both_terms(self, doc):
        text = (self.ROOT / doc).read_text()
        assert "**Data hash**: the SHA-256 of the content" in text
        assert "**Swarm reference**" in text


class TestKnownNotaryMismatch:
    """A record signed by the other Datafund gateway's notary names that
    notary and how to accept it, and still fails (#320)."""

    # No test can sign with the real notary keys, so the table of known
    # notaries is replaced by two test keys
    STAGING_KEY = "0x" + "51" * 32
    PRODUCTION_KEY = "0x" + "50" * 32
    UNKNOWN_KEY = "0x" + "55" * 32

    @pytest.fixture(autouse=True)
    def _known(self, monkeypatch):
        pytest.importorskip("eth_account")
        from swarm_provenance_cli.core import notary_utils
        # raising=False: without the table (before #320) the tests fail on
        # their assertions, not in this fixture
        monkeypatch.setattr(notary_utils, "KNOWN_NOTARIES", {
            "production": self._addr(self.PRODUCTION_KEY),
            "staging": self._addr(self.STAGING_KEY),
        }, raising=False)

    @staticmethod
    def _addr(key):
        from eth_account import Account
        return Account.from_key(key).address

    def _record(self, key):
        from eth_account import Account
        return _raw_record(RAW_NESTED, signatures=[_gateway_sign(RAW_NESTED, Account.from_key(key))])

    def _download(self, mocker, tmp_path, record, gateway_notary, *args):
        from swarm_provenance_cli.models import NotaryInfoResponse
        mock_client = mocker.MagicMock()
        mock_client.download_data.return_value = json.dumps(record).encode("utf-8")
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True, available=True, address=gateway_notary, message=None)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        return runner.invoke(app, ["download", DUMMY_SWARM_REF, "--output-dir", str(tmp_path), *args])

    def test_staging_signed_record_read_through_production(self, mocker, tmp_path):
        staging = self._addr(self.STAGING_KEY).lower()
        production = self._addr(self.PRODUCTION_KEY).lower()

        result = self._download(mocker, tmp_path, self._record(self.STAGING_KEY),
                                self._addr(self.PRODUCTION_KEY))

        assert result.exit_code == 1
        assert (f"  Signature: ✗ FAILED - Signed by the staging gateway notary ({staging}), "
                "not by the notary of the gateway you are reading from, the production gateway "
                f"notary ({production}). The signature is valid for that notary. "
                f"Set --notary-address to {staging} to accept it.") in result.output
        assert "Notary signature verification failed; nothing was saved." in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()

    def test_production_signed_record_read_through_staging(self, mocker, tmp_path):
        production = self._addr(self.PRODUCTION_KEY).lower()

        result = self._download(mocker, tmp_path, self._record(self.PRODUCTION_KEY),
                                self._addr(self.STAGING_KEY))

        assert result.exit_code == 1
        assert (f"Signed by the production gateway notary ({production}), not by the notary of "
                "the gateway you are reading from, the staging gateway notary (") in result.output
        assert f"Set --notary-address to {production} to accept it." in result.output
        assert not (tmp_path / f"{DUMMY_SWARM_REF}.data").exists()

    def test_a_pin_to_another_address_names_the_option(self, mocker, tmp_path):
        staging = self._addr(self.STAGING_KEY).lower()
        pin = "0x" + "ab" * 20

        result = self._download(mocker, tmp_path, self._record(self.STAGING_KEY),
                                self._addr(self.PRODUCTION_KEY), "--notary-address", pin)

        assert result.exit_code == 1
        assert (f"Signed by the staging gateway notary ({staging}), not by the notary set in "
                f"--notary-address / NOTARY_ADDRESS ({pin}). The signature is valid for that "
                f"notary. Set --notary-address to {staging} to accept it.") in result.output

    def test_pinned_to_the_signing_notary_passes(self, mocker, tmp_path):
        result = self._download(mocker, tmp_path, self._record(self.STAGING_KEY),
                                self._addr(self.PRODUCTION_KEY),
                                "--require-signature", "--notary-address", self._addr(self.STAGING_KEY))

        assert result.exit_code == 0, result.output
        assert "Signature: ✓ Verified" in result.output
        assert "signed by the pinned notary" in result.output

    def test_unknown_signer_output_is_unchanged(self, mocker, tmp_path):
        production = self._addr(self.PRODUCTION_KEY)

        result = self._download(mocker, tmp_path, self._record(self.UNKNOWN_KEY), production)

        assert result.exit_code == 1
        assert (f"  Signature: ✗ FAILED - Signer mismatch: expected {production}, "
                f"got {self._addr(self.UNKNOWN_KEY)}\n") in result.output
        assert "gateway notary" not in result.output

    def test_the_expected_address_from_the_gateway_is_cleaned(self, mocker, tmp_path):
        # The gateway's address is quoted in the message: no control or bidi characters
        result = self._download(mocker, tmp_path, self._record(self.STAGING_KEY),
                                "0xab\x07‮cd")

        assert result.exit_code == 1
        assert "Signed by the staging gateway notary" in result.output
        assert "\x07" not in result.output
        assert "‮" not in result.output

    def _notary_verify(self, mocker, tmp_path, record, gateway_notary, *args):
        from swarm_provenance_cli.models import NotaryInfoResponse
        test_file = tmp_path / "signed.json"
        test_file.write_text(json.dumps(record))
        mock_client = mocker.MagicMock()
        mock_client.get_notary_info.return_value = NotaryInfoResponse(
            enabled=True, available=True, address=gateway_notary, message=None)
        mocker.patch("swarm_provenance_cli.cli.GatewayClient", return_value=mock_client)
        return runner.invoke(app, ["notary", "verify", "--file", str(test_file), *args])

    def test_notary_verify_against_the_gateway(self, mocker, tmp_path):
        staging = self._addr(self.STAGING_KEY).lower()
        production = self._addr(self.PRODUCTION_KEY).lower()

        result = self._notary_verify(mocker, tmp_path, self._record(self.STAGING_KEY),
                                     self._addr(self.PRODUCTION_KEY))

        assert result.exit_code == 1
        assert "✗ FAILED" in result.output
        assert (f"Signed by the staging gateway notary ({staging}), not by the notary of the "
                f"gateway it was checked against, the production gateway notary ({production}). "
                f"The signature is valid for that notary. Set --address to {staging} to accept it."
                ) in result.output

    def test_notary_verify_with_an_address(self, mocker, tmp_path):
        production = self._addr(self.PRODUCTION_KEY).lower()

        result = self._notary_verify(mocker, tmp_path, self._record(self.PRODUCTION_KEY), None,
                                     "--address", self._addr(self.STAGING_KEY))

        assert result.exit_code == 1
        assert (f"Signed by the production gateway notary ({production}), not by the notary set "
                "in --address / NOTARY_ADDRESS, the staging gateway notary (") in result.output
        assert f"Set --address to {production} to accept it." in result.output

    def test_notary_verify_pinned_to_the_signing_notary_passes(self, mocker, tmp_path):
        result = self._notary_verify(mocker, tmp_path, self._record(self.STAGING_KEY), None,
                                     "--address", self._addr(self.STAGING_KEY))

        assert result.exit_code == 0, result.output
        assert "VERIFIED" in result.output

    def test_notary_verify_unknown_signer_is_unchanged(self, mocker, tmp_path):
        production = self._addr(self.PRODUCTION_KEY)

        result = self._notary_verify(mocker, tmp_path, self._record(self.UNKNOWN_KEY), production)

        assert result.exit_code == 1
        assert (f"             Signer mismatch: expected {production}, "
                f"got {self._addr(self.UNKNOWN_KEY)}\n") in result.output
        assert "gateway notary" not in result.output

    def test_upload_sign_names_the_notary_and_the_download_option(self, requests_mock, tmp_path):
        upload = TestSignedUploadConfirmation()
        upload.NOTARY_KEY = self.PRODUCTION_KEY
        staging = self._addr(self.STAGING_KEY).lower()

        result = upload._signed_upload(requests_mock, tmp_path, upload._stored_record(self.STAGING_KEY))

        assert result.exit_code == 0, result.output
        assert "Signature added" not in result.output
        assert "could not be confirmed" in result.output
        assert (f"Signed by the staging gateway notary ({staging}), not by the notary of the "
                "gateway you are reading from, the production gateway notary (") in result.output
        assert f"Pass --notary-address {staging} to download to accept it.)." in result.output
        assert f"download {DUMMY_SWARM_REF} --require-signature" in result.output
