"""Tests for the GatewayClient module."""

from decimal import Decimal
import pytest
import requests
from swarm_provenance_uploader.core.gateway_client import GatewayClient
from swarm_provenance_uploader.models import (
    StampDetails,
    StampListResponse,
    WalletResponse,
    ChequebookResponse,
)


# Test constants
DUMMY_STAMP = "a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3a3"
DUMMY_SWARM_REF = "b5d4ea763a1396676771151158461f73678f1676166acd06a0a18600b85de8a4"


class TestGatewayClientInit:
    """Tests for GatewayClient initialization."""

    def test_default_url(self):
        """Tests default gateway URL."""
        client = GatewayClient()
        assert client.base_url == "https://provenance-gateway.datafund.io"

    def test_custom_url(self):
        """Tests custom gateway URL."""
        client = GatewayClient(base_url="https://custom.gateway.io")
        assert client.base_url == "https://custom.gateway.io"

    def test_url_trailing_slash_stripped(self):
        """Tests trailing slash is stripped from URL."""
        client = GatewayClient(base_url="https://custom.gateway.io/")
        assert client.base_url == "https://custom.gateway.io"

    def test_api_key_stored(self):
        """Tests API key is stored."""
        client = GatewayClient(api_key="test-key")
        assert client.api_key == "test-key"


class TestGatewayClientHealth:
    """Tests for health check functionality."""

    def test_health_check_success(self, requests_mock):
        """Tests successful health check."""
        requests_mock.get("https://test.gateway.io/", json={})

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.health_check()

        assert result is True

    def test_health_check_failure(self, requests_mock):
        """Tests health check failure."""
        requests_mock.get("https://test.gateway.io/", status_code=500)

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.health_check()

        assert result is False

    def test_health_check_connection_error(self, requests_mock):
        """Tests health check with connection error."""
        requests_mock.get(
            "https://test.gateway.io/",
            exc=requests.exceptions.ConnectionError
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.health_check()

        assert result is False


class TestGatewayClientStamps:
    """Tests for stamp-related functionality."""

    def test_list_stamps_success(self, requests_mock):
        """Tests listing stamps."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/stamps/",
            json={
                "stamps": [
                    {
                        "batchID": DUMMY_STAMP,
                        "utilization": 10,
                        "usable": True,
                        "label": None,
                        "depth": 17,
                        "amount": "1000000000",
                        "bucketDepth": 16,
                        "blockNumber": 12345,
                        "immutableFlag": False,
                        "exists": True,
                        "batchTTL": 86400,
                    }
                ],
                "total_count": 1
            }
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.list_stamps()

        assert isinstance(result, StampListResponse)
        assert len(result.stamps) == 1
        assert result.stamps[0].batchID == DUMMY_STAMP
        assert result.total_count == 1

    def test_list_stamps_empty(self, requests_mock):
        """Tests listing stamps when none exist."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/stamps/",
            json={"stamps": [], "total_count": 0}
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.list_stamps()

        assert len(result.stamps) == 0
        assert result.total_count == 0

    def test_purchase_stamp_success(self, requests_mock):
        """Tests purchasing a stamp with duration_hours."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            json={"batchID": DUMMY_STAMP, "message": "Stamp purchased"},
            status_code=201
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.purchase_stamp(duration_hours=48)

        assert result == DUMMY_STAMP

    def test_purchase_stamp_with_size(self, requests_mock):
        """Tests purchasing a stamp with size preset."""
        adapter = requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            json={"batchID": DUMMY_STAMP},
            status_code=201
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.purchase_stamp(size="medium")

        # Verify size was sent in request
        assert adapter.last_request.json()["size"] == "medium"

    def test_purchase_stamp_with_label(self, requests_mock):
        """Tests purchasing a stamp with label."""
        adapter = requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            json={"batchID": DUMMY_STAMP},
            status_code=201
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.purchase_stamp(duration_hours=24, label="test-label")

        # Verify label was sent in request
        assert adapter.last_request.json()["label"] == "test-label"

    def test_purchase_stamp_legacy_amount(self, requests_mock):
        """Tests purchasing a stamp with legacy amount parameter."""
        adapter = requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            json={"batchID": DUMMY_STAMP},
            status_code=201
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.purchase_stamp(amount=1000000000, depth=17)

        # Verify legacy params were sent
        assert adapter.last_request.json()["amount"] == 1000000000
        assert adapter.last_request.json()["depth"] == 17

    def test_get_stamp_success(self, requests_mock):
        """Tests getting stamp details."""
        requests_mock.get(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP.lower()}",
            json={
                "batchID": DUMMY_STAMP,
                "utilization": 5,
                "usable": True,
                "label": "test",
                "depth": 17,
                "amount": "1000000000",
                "bucketDepth": 16,
                "blockNumber": 12345,
                "immutableFlag": False,
                "exists": True,
                "batchTTL": 3600,
            }
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.get_stamp(DUMMY_STAMP)

        assert isinstance(result, StampDetails)
        assert result.batchID == DUMMY_STAMP
        assert result.usable is True

    def test_get_stamp_not_found(self, requests_mock):
        """Tests getting non-existent stamp."""
        requests_mock.get(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP.lower()}",
            status_code=404
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.get_stamp(DUMMY_STAMP)

        assert result is None

    def test_extend_stamp_success(self, requests_mock):
        """Tests extending a stamp."""
        requests_mock.patch(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP.lower()}/extend",
            json={"batchID": DUMMY_STAMP, "message": "Stamp extended"}
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.extend_stamp(DUMMY_STAMP, amount=500000000)

        assert result == DUMMY_STAMP


class TestGatewayClientData:
    """Tests for data upload/download functionality."""

    def test_upload_data_success(self, requests_mock):
        """Tests uploading data."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            json={"reference": DUMMY_SWARM_REF, "message": "Upload successful"}
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.upload_data(
            data=b"test data",
            stamp_id=DUMMY_STAMP
        )

        assert result == DUMMY_SWARM_REF

    def test_upload_data_with_content_type(self, requests_mock):
        """Tests uploading data with custom content type."""
        adapter = requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            json={"reference": DUMMY_SWARM_REF}
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.upload_data(
            data=b"test data",
            stamp_id=DUMMY_STAMP,
            content_type="text/plain"
        )

        # Verify content_type param was sent
        assert "content_type=text" in adapter.last_request.url

    def test_download_data_success(self, requests_mock):
        """Tests downloading data."""
        test_data = b"downloaded test data"
        requests_mock.get(
            f"https://test.gateway.io/api/v1/data/{DUMMY_SWARM_REF.lower()}",
            content=test_data
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.download_data(DUMMY_SWARM_REF)

        assert result == test_data

    def test_download_data_not_found(self, requests_mock):
        """Tests downloading non-existent data."""
        requests_mock.get(
            f"https://test.gateway.io/api/v1/data/{DUMMY_SWARM_REF.lower()}",
            status_code=404
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(FileNotFoundError):
            client.download_data(DUMMY_SWARM_REF)


class TestGatewayClientWallet:
    """Tests for wallet/chequebook functionality."""

    def test_get_wallet_success(self, requests_mock):
        """Tests getting wallet info."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/wallet",
            json={
                "walletAddress": "0x1234567890abcdef1234567890abcdef12345678",
                "bzzBalance": "100.5"
            }
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.get_wallet()

        assert isinstance(result, WalletResponse)
        assert result.walletAddress == "0x1234567890abcdef1234567890abcdef12345678"
        assert result.bzzBalance == "100.5"

    def test_get_chequebook_success(self, requests_mock):
        """Tests getting chequebook info."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/chequebook",
            json={
                "chequebookAddress": "0xabcdef1234567890abcdef1234567890abcdef12",
                "availableBalance": "50.0",
                "totalBalance": "100.0"
            }
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.get_chequebook()

        assert isinstance(result, ChequebookResponse)
        assert result.availableBalance == "50.0"


class TestGatewayClientErrorHandling:
    """Tests for error handling."""

    def test_connection_error_on_list_stamps(self, requests_mock):
        """Tests connection error handling."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/stamps/",
            exc=requests.exceptions.ConnectionError
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(ConnectionError):
            client.list_stamps()

    def test_timeout_error(self, requests_mock):
        """Tests timeout error handling."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/wallet",
            exc=requests.exceptions.Timeout
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(ConnectionError):
            client.get_wallet()

    def test_api_key_in_headers(self, requests_mock):
        """Tests API key is included in headers."""
        adapter = requests_mock.get(
            "https://test.gateway.io/api/v1/stamps/",
            json={"stamps": [], "total_count": 0}
        )

        client = GatewayClient(base_url="https://test.gateway.io", api_key="secret-key")
        client.list_stamps()

        assert adapter.last_request.headers.get("Authorization") == "Bearer secret-key"


# =============================================================================
# x402 PAYMENT HANDLING TESTS
# =============================================================================

class TestGatewayClientX402:
    """Tests for x402 payment handling."""

    # Sample 402 response
    SAMPLE_402_RESPONSE = {
        "x402Version": 1,
        "accepts": [
            {
                "scheme": "exact",
                "network": "base-sepolia",
                "maxAmountRequired": "50000",
                "resource": "/api/v1/stamps/",
                "description": "Stamp purchase",
                "payTo": "0x1234567890AbcdEF1234567890aBcDeF12345678",
                "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
            }
        ],
    }

    def test_402_without_x402_enabled_raises_error(self, requests_mock):
        """Tests that 402 response raises PaymentRequiredError when x402 disabled."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            status_code=402,
            json=self.SAMPLE_402_RESPONSE,
        )

        client = GatewayClient(base_url="https://test.gateway.io", x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc_info:
            client.purchase_stamp(duration_hours=24)

        assert "x402" in str(exc_info.value).lower() or "payment required" in str(exc_info.value).lower()

    def test_402_error_includes_payment_options(self, requests_mock):
        """Tests that PaymentRequiredError includes payment options."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            status_code=402,
            json=self.SAMPLE_402_RESPONSE,
        )

        client = GatewayClient(base_url="https://test.gateway.io", x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc_info:
            client.purchase_stamp()

        # Should have payment options in the exception
        assert exc_info.value.payment_options is not None

    def test_x402_init_parameters(self):
        """Tests x402 initialization parameters are stored."""
        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
            x402_network="base",
            x402_auto_pay=True,
            x402_max_auto_pay_usd=5.00,
        )

        assert client.x402_enabled is True
        assert client._x402_network == "base"
        assert client._x402_auto_pay is True
        assert client._x402_max_auto_pay_usd == 5.00

    def test_should_auto_pay_within_limit(self):
        """Tests auto-pay check when within limit."""
        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
            x402_auto_pay=True,
            x402_max_auto_pay_usd=1.00,
        )

        assert client._should_auto_pay(0.50) is True
        assert client._should_auto_pay(1.00) is True
        assert client._should_auto_pay(1.01) is False

    def test_should_auto_pay_disabled(self):
        """Tests auto-pay check when disabled."""
        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
            x402_auto_pay=False,
            x402_max_auto_pay_usd=10.00,
        )

        assert client._should_auto_pay(0.50) is False

    def test_upload_data_402_without_x402(self, requests_mock):
        """Tests that upload_data handles 402 when x402 disabled."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            status_code=402,
            json=self.SAMPLE_402_RESPONSE,
        )

        client = GatewayClient(base_url="https://test.gateway.io", x402_enabled=False)

        with pytest.raises(PaymentRequiredError):
            client.upload_data(data=b"test", stamp_id=DUMMY_STAMP)

    def test_payment_callback_called(self, requests_mock):
        """Tests that payment callback is called for confirmation."""
        from unittest.mock import MagicMock, patch
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        # First request returns 402
        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            [
                {"status_code": 402, "json": self.SAMPLE_402_RESPONSE},
                {"status_code": 201, "json": {"batchID": DUMMY_STAMP}},
            ],
        )

        callback = MagicMock(return_value=False)  # User declines

        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
            x402_private_key="0x" + "a" * 64,
            x402_auto_pay=False,
            x402_payment_callback=callback,
        )

        # Mock the x402 client
        with patch.object(client, '_get_x402_client') as mock_get_client:
            mock_x402 = MagicMock()
            mock_x402.parse_402_response.return_value = MagicMock(accepts=[MagicMock(
                scheme="exact",
                network="base-sepolia",
                maxAmountRequired="50000",
                resource="/api/v1/stamps/",
                description="Stamp purchase",
                model_dump=lambda: {},
            )])
            mock_x402.select_payment_option.return_value = MagicMock(
                maxAmountRequired="50000",
                network="base-sepolia",
                description="Stamp purchase",
                resource="/api/v1/stamps/",
                model_dump=lambda: {},
            )
            mock_x402.format_amount_usd.return_value = "$0.05"
            mock_get_client.return_value = mock_x402

            with pytest.raises(PaymentRequiredError) as exc_info:
                client.purchase_stamp()

            # Callback should have been called
            callback.assert_called_once()
            assert "declined" in str(exc_info.value).lower()

    def test_auto_pay_skips_callback(self, requests_mock):
        """Tests that auto-pay bypasses callback when within limit."""
        from unittest.mock import MagicMock, patch

        # First request returns 402, second succeeds
        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            [
                {"status_code": 402, "json": self.SAMPLE_402_RESPONSE},
                {"status_code": 201, "json": {"batchID": DUMMY_STAMP}},
            ],
        )

        callback = MagicMock(return_value=True)

        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
            x402_private_key="0x" + "a" * 64,
            x402_auto_pay=True,
            x402_max_auto_pay_usd=1.00,  # $1 limit, payment is $0.05
            x402_payment_callback=callback,
        )

        # Mock the x402 client
        with patch.object(client, '_get_x402_client') as mock_get_client:
            mock_x402 = MagicMock()
            mock_x402.parse_402_response.return_value = MagicMock(accepts=[MagicMock(
                maxAmountRequired="50000",  # $0.05
            )])
            mock_x402.select_payment_option.return_value = MagicMock(
                maxAmountRequired="50000",
                network="base-sepolia",
                description="Stamp purchase",
            )
            mock_x402.format_amount_usd.return_value = "$0.05"
            # Return a valid string for the payment header
            mock_x402.sign_payment.return_value = "ZHVtbXlfcGF5bWVudF9oZWFkZXI="  # base64 encoded
            mock_get_client.return_value = mock_x402

            # Should succeed without calling callback (auto-pay within limit)
            result = client.purchase_stamp()

            # Callback should NOT be called since auto-pay handles it
            callback.assert_not_called()
            assert result is not None

    def test_auto_pay_exceeds_limit_calls_callback(self, requests_mock):
        """Tests that auto-pay calls callback when payment exceeds limit."""
        from unittest.mock import MagicMock, patch
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            [
                {"status_code": 402, "json": self.SAMPLE_402_RESPONSE},
            ],
        )

        callback = MagicMock(return_value=False)  # User declines

        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
            x402_private_key="0x" + "a" * 64,
            x402_auto_pay=True,
            x402_max_auto_pay_usd=0.01,  # $0.01 limit, payment is $0.05
            x402_payment_callback=callback,
        )

        with patch.object(client, '_get_x402_client') as mock_get_client:
            mock_x402 = MagicMock()
            mock_x402.parse_402_response.return_value = MagicMock(accepts=[MagicMock(
                maxAmountRequired="50000",  # $0.05 exceeds $0.01 limit
            )])
            mock_x402.select_payment_option.return_value = MagicMock(
                maxAmountRequired="50000",
                network="base-sepolia",
                description="Stamp purchase",
            )
            mock_x402.format_amount_usd.return_value = "$0.05"
            mock_get_client.return_value = mock_x402

            with pytest.raises(PaymentRequiredError):
                client.purchase_stamp()

            # Callback SHOULD be called since payment exceeds auto-pay limit
            callback.assert_called_once()

    def test_x402_disabled_by_default(self):
        """Tests that x402 is disabled by default."""
        client = GatewayClient(base_url="https://test.gateway.io")
        assert client.x402_enabled is False

    def test_x402_default_network_is_base_sepolia_for_a_custom_gateway(self):
        """With no network set, a gateway other than production pays on base-sepolia (#257)."""
        client = GatewayClient(
            base_url="https://test.gateway.io",
            x402_enabled=True,
        )
        assert client._x402_network == "base-sepolia"

    def test_402_disabled_detail_wrapped(self, requests_mock):
        """Tests that x402-disabled path extracts amounts from detail-wrapped 402."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        wrapped_response = {"detail": self.SAMPLE_402_RESPONSE}

        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            status_code=402,
            json=wrapped_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io", x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc_info:
            client.purchase_stamp(duration_hours=24)

        # Should have extracted payment options from inside detail wrapper
        assert exc_info.value.payment_options is not None
        assert len(exc_info.value.payment_options) == 1
        assert "50000" in str(exc_info.value)

    def test_402_non_json_response(self, requests_mock):
        """Tests handling of 402 with non-JSON response body."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(
            "https://test.gateway.io/api/v1/stamps/",
            status_code=402,
            text="Payment Required",
        )

        client = GatewayClient(base_url="https://test.gateway.io", x402_enabled=False)

        with pytest.raises(PaymentRequiredError):
            client.purchase_stamp()


class TestGatewayClientPool:
    """Tests for stamp pool functionality."""

    SAMPLE_POOL_STATUS = {
        "enabled": True,
        "reserve_config": {"17": 5, "20": 3, "22": 2},
        "current_levels": {"17": 4, "20": 2, "22": 1},
        "available_stamps": {
            "17": [DUMMY_STAMP, "b" * 64],
            "20": ["c" * 64],
            "22": [],
        },
        "total_stamps": 7,
        "low_reserve_warning": False,
        "last_check": "2024-01-15T10:00:00Z",
        "next_check": "2024-01-15T11:00:00Z",
        "errors": [],
    }

    SAMPLE_ACQUIRE_RESPONSE = {
        "success": True,
        "batch_id": DUMMY_STAMP,
        "depth": 17,
        "size_name": "small",
        "message": "Stamp acquired successfully",
        "fallback_used": False,
    }

    SAMPLE_HEALTH_CHECK = {
        "stamp_id": DUMMY_STAMP,
        "can_upload": True,
        "errors": [],
        "warnings": [
            {
                "code": "LOW_TTL",
                "message": "TTL is below 24 hours",
                "details": {"ttl_hours": 12},
            }
        ],
        "status": {"ttl": 43200, "depth": 17, "utilization": 25},
    }

    def test_get_pool_status_success(self, requests_mock):
        """Tests getting pool status."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/pool/status",
            json=self.SAMPLE_POOL_STATUS,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        status = client.get_pool_status()

        assert status.enabled is True
        assert status.total_stamps == 7
        assert status.low_reserve_warning is False
        assert len(status.available_stamps["17"]) == 2
        assert status.reserve_config["17"] == 5

    def test_get_pool_status_disabled(self, requests_mock):
        """Tests getting pool status when pool is disabled."""
        from swarm_provenance_uploader.exceptions import PoolNotEnabledError

        requests_mock.get(
            "https://test.gateway.io/api/v1/pool/status",
            status_code=404,
            json={"error": "Pool not enabled"},
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(PoolNotEnabledError):
            client.get_pool_status()

    def test_get_pool_available_count_by_size(self, requests_mock):
        """Tests getting available stamp count by size."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/pool/status",
            json=self.SAMPLE_POOL_STATUS,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        count = client.get_pool_available_count(size="small")

        assert count == 2  # From SAMPLE_POOL_STATUS available_stamps["17"]

    def test_get_pool_available_count_by_depth(self, requests_mock):
        """Tests getting available stamp count by depth."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/pool/status",
            json=self.SAMPLE_POOL_STATUS,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        count = client.get_pool_available_count(depth=20)

        assert count == 1  # From SAMPLE_POOL_STATUS available_stamps["20"]

    def test_get_pool_available_count_default(self, requests_mock):
        """Tests getting available stamp count with default size."""
        requests_mock.get(
            "https://test.gateway.io/api/v1/pool/status",
            json=self.SAMPLE_POOL_STATUS,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        count = client.get_pool_available_count()

        assert count == 2  # Defaults to small (depth 17)

    def test_acquire_stamp_from_pool_success(self, requests_mock):
        """Tests acquiring stamp from pool."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/pool/acquire",
            json=self.SAMPLE_ACQUIRE_RESPONSE,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.acquire_stamp_from_pool(size="small")

        assert result.success is True
        assert result.batch_id == DUMMY_STAMP
        assert result.depth == 17
        assert result.size_name == "small"
        assert result.fallback_used is False

    def test_acquire_stamp_from_pool_with_fallback(self, requests_mock):
        """Tests acquiring stamp from pool with fallback."""
        fallback_response = {
            "success": True,
            "batch_id": DUMMY_STAMP,
            "depth": 20,
            "size_name": "medium",
            "message": "Larger stamp substituted",
            "fallback_used": True,
        }
        requests_mock.post(
            "https://test.gateway.io/api/v1/pool/acquire",
            json=fallback_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.acquire_stamp_from_pool(size="small")

        assert result.success is True
        assert result.fallback_used is True
        assert result.size_name == "medium"

    def test_acquire_stamp_acquisition_fails(self, requests_mock):
        """Tests handling acquisition failure."""
        from swarm_provenance_uploader.exceptions import PoolAcquisitionError

        # Acquisition fails
        requests_mock.post(
            "https://test.gateway.io/api/v1/pool/acquire",
            json={
                "success": False,
                "batch_id": None,
                "message": "No stamps available",
                "fallback_used": False,
            },
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(PoolAcquisitionError):
            client.acquire_stamp_from_pool(size="small")

    def test_list_pool_stamps(self, requests_mock):
        """Tests listing stamps in the pool."""
        stamps_response = {
            "stamps": [
                {
                    "batch_id": DUMMY_STAMP,
                    "depth": 17,
                    "size_name": "small",
                    "created_at": "2024-01-15T08:00:00Z",
                    "ttl_at_creation": 86400,
                },
                {
                    "batch_id": "b" * 64,
                    "depth": 20,
                    "size_name": "medium",
                    "created_at": "2024-01-15T09:00:00Z",
                    "ttl_at_creation": 172800,
                },
            ],
            "count": 2,
        }
        requests_mock.get(
            "https://test.gateway.io/api/v1/pool/available",
            json=stamps_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        stamps = client.list_pool_stamps()

        assert len(stamps) == 2
        assert stamps[0].batch_id == DUMMY_STAMP
        assert stamps[0].depth == 17
        assert stamps[1].size_name == "medium"

    def test_check_stamp_health_success(self, requests_mock):
        """Tests stamp health check."""
        requests_mock.get(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP}/check",
            json=self.SAMPLE_HEALTH_CHECK,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        health = client.check_stamp_health(DUMMY_STAMP)

        assert health.stamp_id == DUMMY_STAMP
        assert health.can_upload is True
        assert len(health.errors) == 0
        assert len(health.warnings) == 1
        assert health.warnings[0].code == "LOW_TTL"

    def test_check_stamp_health_not_usable(self, requests_mock):
        """Tests stamp health check when stamp is not usable."""
        unhealthy_response = {
            "stamp_id": DUMMY_STAMP,
            "can_upload": False,
            "errors": [
                {
                    "code": "EXPIRED",
                    "message": "Stamp has expired",
                    "details": {"expired_at": "2024-01-10T00:00:00Z"},
                }
            ],
            "warnings": [],
            "status": None,
        }
        requests_mock.get(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP}/check",
            json=unhealthy_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        health = client.check_stamp_health(DUMMY_STAMP)

        assert health.can_upload is False
        assert len(health.errors) == 1
        assert health.errors[0].code == "EXPIRED"

    def test_check_stamp_health_keeps_the_suggestion(self, requests_mock):
        """An issue in the gateway's answer has code, message and suggestion."""
        requests_mock.get(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP}/check",
            json={
                "stamp_id": DUMMY_STAMP,
                "can_upload": True,
                "errors": [],
                "warnings": [{
                    "code": "NEARLY_FULL",
                    "message": "Stamp is 82% utilized.",
                    "suggestion": "Consider purchasing a new stamp soon to avoid upload failures.",
                }],
                "status": {"exists": True, "local": True, "usable": True, "utilizationPercent": 82.5},
            },
        )

        health = GatewayClient(base_url="https://test.gateway.io").check_stamp_health(DUMMY_STAMP)

        assert health.warnings[0].suggestion == "Consider purchasing a new stamp soon to avoid upload failures."
        assert health.warnings[0].details is None

    def test_check_stamp_health_not_found(self, requests_mock):
        """Tests stamp health check when stamp not found."""
        from swarm_provenance_uploader.exceptions import StampNotFoundError

        requests_mock.get(
            f"https://test.gateway.io/api/v1/stamps/{DUMMY_STAMP}/check",
            status_code=404,
            json={"error": "Stamp not found"},
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(StampNotFoundError):
            client.check_stamp_health(DUMMY_STAMP)


class TestGatewayClientNotary:
    """Tests for notary signing functionality."""

    def test_get_notary_info_enabled(self, requests_mock):
        """Tests getting notary info when enabled."""
        notary_response = {
            "enabled": True,
            "available": True,
            "address": "0x54e5e8477D2352dFBCab55B0306bA77038074670",
            "message": "Notary signing is available. Use sign=notary on upload.",
        }
        requests_mock.get(
            "https://test.gateway.io/api/v1/notary/info",
            json=notary_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        info = client.get_notary_info()

        assert info.enabled is True
        assert info.available is True
        assert info.address == "0x54e5e8477D2352dFBCab55B0306bA77038074670"
        assert "sign=notary" in info.message

    def test_get_notary_info_disabled(self, requests_mock):
        """Tests getting notary info when disabled (404)."""
        from swarm_provenance_uploader.exceptions import NotaryNotEnabledError

        requests_mock.get(
            "https://test.gateway.io/api/v1/notary/info",
            status_code=404,
            json={"error": "Not found"},
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(NotaryNotEnabledError):
            client.get_notary_info()

    def test_get_notary_info_not_configured(self, requests_mock):
        """Tests getting notary info when enabled but not configured."""
        notary_response = {
            "enabled": True,
            "available": False,
            "address": None,
            "message": "Notary is enabled but private key is not configured.",
        }
        requests_mock.get(
            "https://test.gateway.io/api/v1/notary/info",
            json=notary_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        info = client.get_notary_info()

        assert info.enabled is True
        assert info.available is False
        assert info.address is None

    def test_get_notary_status(self, requests_mock):
        """Tests getting notary status."""
        status_response = {
            "enabled": True,
            "available": True,
            "address": "0x54e5e8477D2352dFBCab55B0306bA77038074670",
        }
        requests_mock.get(
            "https://test.gateway.io/api/v1/notary/status",
            json=status_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        status = client.get_notary_status()

        assert status.enabled is True
        assert status.available is True

    def test_upload_with_signing(self, requests_mock):
        """Tests upload with sign=notary parameter."""
        # The gateway's answer to a signed upload: the reference and no signed
        # document (the signed record is stored under the reference).
        upload_response = {
            "reference": DUMMY_SWARM_REF,
            "message": "Data uploaded successfully",
            "expires_at": "2026-01-22T16:30:00Z",
        }
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            json=upload_response,
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.upload_data_with_signing(b'{"data": "test"}', DUMMY_STAMP)

        assert requests_mock.last_request.qs["sign"] == ["notary"]
        assert result.reference == DUMMY_SWARM_REF
        assert result.message == "Data uploaded successfully"
        assert result.signed_document is None

    def test_upload_with_signing_ignores_a_signed_document_in_the_answer(self, requests_mock):
        """signed_document is never read from the upload answer (#172): the record is what the reference serves."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            json={
                "reference": DUMMY_SWARM_REF,
                "message": "Data uploaded successfully",
                "signed_document": {"data": "forged", "signatures": [{"type": "notary"}]},
            },
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.upload_data_with_signing(b'{"data": "test"}', DUMMY_STAMP)

        assert result.reference == DUMMY_SWARM_REF
        assert result.signed_document is None

    def test_upload_with_signing_notary_not_enabled(self, requests_mock):
        """Tests upload when notary not enabled."""
        from swarm_provenance_uploader.exceptions import NotaryNotEnabledError

        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            status_code=400,
            json={"code": "NOTARY_NOT_ENABLED", "detail": "Notary signing is not enabled"},
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(NotaryNotEnabledError):
            client.upload_data_with_signing(b'{"data": "test"}', DUMMY_STAMP)

    def test_upload_with_signing_notary_not_configured(self, requests_mock):
        """Tests upload when notary not configured."""
        from swarm_provenance_uploader.exceptions import NotaryNotConfiguredError

        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            status_code=400,
            json={"code": "NOTARY_NOT_CONFIGURED", "detail": "Missing private key"},
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(NotaryNotConfiguredError):
            client.upload_data_with_signing(b'{"data": "test"}', DUMMY_STAMP)

    def test_upload_with_signing_invalid_document(self, requests_mock):
        """Tests upload with invalid document format."""
        from swarm_provenance_uploader.exceptions import InvalidDocumentFormatError

        requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            status_code=400,
            json={"code": "INVALID_DOCUMENT_FORMAT", "detail": "Missing 'data' field"},
        )

        client = GatewayClient(base_url="https://test.gateway.io")

        with pytest.raises(InvalidDocumentFormatError):
            client.upload_data_with_signing(b'{"invalid": "document"}', DUMMY_STAMP)


class TestGatewayClientManifest:
    """Tests for manifest/collection upload."""

    def test_upload_manifest_success(self, requests_mock, tmp_path):
        """Tests successful manifest upload."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={
                "reference": DUMMY_SWARM_REF,
                "file_count": 3,
                "message": "Manifest uploaded successfully",
            },
        )

        # Create a small tar file
        import tarfile
        tar_path = tmp_path / "test.tar"
        file1 = tmp_path / "file1.txt"
        file1.write_text("hello")
        with tarfile.open(tar_path, "w") as tar:
            tar.add(str(file1), arcname="file1.txt")

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.upload_manifest(str(tar_path), DUMMY_STAMP)

        assert result.reference == DUMMY_SWARM_REF
        assert result.file_count == 3
        assert result.message == "Manifest uploaded successfully"

    def test_upload_manifest_with_timing(self, requests_mock, tmp_path):
        """Tests manifest upload with timing info."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={
                "reference": DUMMY_SWARM_REF,
                "file_count": 2,
                "timing": {
                    "stamp_check_ms": 50,
                    "upload_ms": 1200,
                    "total_ms": 1250,
                },
            },
        )

        import tarfile
        tar_path = tmp_path / "test.tar"
        file1 = tmp_path / "f.txt"
        file1.write_text("data")
        with tarfile.open(tar_path, "w") as tar:
            tar.add(str(file1), arcname="f.txt")

        client = GatewayClient(base_url="https://test.gateway.io")
        result = client.upload_manifest(str(tar_path), DUMMY_STAMP, include_timing=True)

        assert result.reference == DUMMY_SWARM_REF
        assert result.timing is not None
        assert result.timing.total_ms == 1250
        assert result.timing.upload_ms == 1200

    def test_upload_manifest_invalid_stamp(self, requests_mock, tmp_path):
        """Tests manifest upload with invalid stamp returns error."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            status_code=400,
            json={"detail": "Invalid stamp"},
        )

        import tarfile
        tar_path = tmp_path / "test.tar"
        file1 = tmp_path / "f.txt"
        file1.write_text("data")
        with tarfile.open(tar_path, "w") as tar:
            tar.add(str(file1), arcname="f.txt")

        client = GatewayClient(base_url="https://test.gateway.io")
        with pytest.raises(Exception):
            client.upload_manifest(str(tar_path), "bad_stamp")

    def test_upload_manifest_server_error(self, requests_mock, tmp_path):
        """Tests manifest upload handles 500 error."""
        requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            status_code=500,
            json={"detail": "Internal server error"},
        )

        import tarfile
        tar_path = tmp_path / "test.tar"
        file1 = tmp_path / "f.txt"
        file1.write_text("data")
        with tarfile.open(tar_path, "w") as tar:
            tar.add(str(file1), arcname="f.txt")

        client = GatewayClient(base_url="https://test.gateway.io")
        with pytest.raises(Exception):
            client.upload_manifest(str(tar_path), DUMMY_STAMP)

    def test_upload_manifest_deferred_param(self, requests_mock, tmp_path):
        """Tests that deferred=True is sent as query parameter."""
        mock = requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={"reference": DUMMY_SWARM_REF},
        )

        import tarfile
        tar_path = tmp_path / "test.tar"
        file1 = tmp_path / "f.txt"
        file1.write_text("data")
        with tarfile.open(tar_path, "w") as tar:
            tar.add(str(file1), arcname="f.txt")

        client = GatewayClient(base_url="https://test.gateway.io")
        client.upload_manifest(str(tar_path), DUMMY_STAMP, deferred=True)

        assert mock.called
        assert "deferred=true" in mock.last_request.url.lower()

    @staticmethod
    def _tar(tmp_path):
        import tarfile
        tar_path = tmp_path / "test.tar"
        file1 = tmp_path / "f.txt"
        file1.write_text("data")
        with tarfile.open(tar_path, "w") as tar:
            tar.add(str(file1), arcname="f.txt")
        return tar_path

    @pytest.mark.parametrize("level", [0, 3, 4])
    def test_upload_manifest_redundancy_param(self, requests_mock, tmp_path, level):
        """Tests that the redundancy level is sent as an integer 0-4 (#138), including 0."""
        mock = requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={"reference": DUMMY_SWARM_REF},
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.upload_manifest(str(self._tar(tmp_path)), DUMMY_STAMP, redundancy=level)

        assert mock.called
        assert mock.last_request.qs["redundancy"] == [str(level)]

    def test_upload_manifest_no_redundancy_param_by_default(self, requests_mock, tmp_path):
        """Tests that no redundancy is sent when none is given, so the gateway default applies."""
        mock = requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={"reference": DUMMY_SWARM_REF},
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.upload_manifest(str(self._tar(tmp_path)), DUMMY_STAMP)

        assert "redundancy" not in mock.last_request.qs

    @pytest.mark.parametrize("level", [True, False, 5, -1, "2"])
    def test_upload_manifest_rejects_invalid_redundancy(self, requests_mock, tmp_path, level):
        """Tests that a bool, a string or a level outside 0-4 is refused before any request (#138)."""
        mock = requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={"reference": DUMMY_SWARM_REF},
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        with pytest.raises(ValueError, match="redundancy"):
            client.upload_manifest(str(self._tar(tmp_path)), DUMMY_STAMP, redundancy=level)

        assert not mock.called

    def test_upload_manifest_deferred_and_redundancy(self, requests_mock, tmp_path):
        """Tests both deferred and redundancy params sent together."""
        mock = requests_mock.post(
            "https://test.gateway.io/api/v1/data/manifest",
            json={"reference": DUMMY_SWARM_REF},
        )

        client = GatewayClient(base_url="https://test.gateway.io")
        client.upload_manifest(
            str(self._tar(tmp_path)), DUMMY_STAMP, deferred=True, redundancy=2
        )

        assert mock.called
        assert mock.last_request.qs["deferred"] == ["true"]
        assert mock.last_request.qs["redundancy"] == ["2"]


class TestGatewayClientFreeTier:
    """Tests for free tier header functionality."""

    def test_free_tier_constructor(self):
        """Tests that free_tier parameter is stored correctly."""
        client = GatewayClient(base_url="https://test.gateway.io", free_tier=True)
        assert client.free_tier is True

        client2 = GatewayClient(base_url="https://test.gateway.io", free_tier=False)
        assert client2.free_tier is False

    def test_free_tier_disabled_by_default(self):
        """Tests that free_tier is disabled by default."""
        client = GatewayClient(base_url="https://test.gateway.io")
        assert client.free_tier is False

    def test_free_tier_header_in_get_headers(self):
        """Tests that free_tier=True adds X-Payment-Mode: free header."""
        client = GatewayClient(base_url="https://test.gateway.io", free_tier=True)
        headers = client._get_headers()
        assert headers.get("X-Payment-Mode") == "free"

    def test_free_tier_header_not_set_by_default(self):
        """Tests that free_tier=False does not add X-Payment-Mode header."""
        client = GatewayClient(base_url="https://test.gateway.io", free_tier=False)
        headers = client._get_headers()
        assert "X-Payment-Mode" not in headers

    def test_free_tier_header_in_upload_data(self, requests_mock):
        """Tests that free tier header is sent in upload_data requests."""
        adapter = requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            json={"reference": DUMMY_SWARM_REF},
        )

        client = GatewayClient(base_url="https://test.gateway.io", free_tier=True)
        client.upload_data(data=b"test data", stamp_id=DUMMY_STAMP)

        assert adapter.last_request.headers.get("X-Payment-Mode") == "free"

    def test_free_tier_header_not_in_upload_when_disabled(self, requests_mock):
        """Tests that free tier header is NOT sent when disabled."""
        adapter = requests_mock.post(
            "https://test.gateway.io/api/v1/data/",
            json={"reference": DUMMY_SWARM_REF},
        )

        client = GatewayClient(base_url="https://test.gateway.io", free_tier=False)
        client.upload_data(data=b"test data", stamp_id=DUMMY_STAMP)

        assert "X-Payment-Mode" not in adapter.last_request.headers


# --- Payment outcome after a sent X-PAYMENT (#127) ---

PAYER = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
PAY_TO = "0x1234567890AbcdEF1234567890aBcDeF12345678"
NONCE = "0x" + "ab" * 32
TX_HASH = "0x" + "cd" * 32
GW = "https://test.gateway.io"


def _signed_header():
    """An X-PAYMENT header shaped like X402Client.sign_payment's output."""
    import base64
    import json

    payload = {
        "x402Version": 1,
        "scheme": "exact",
        "network": "base-sepolia",
        "payload": {
            "signature": "0x" + "ee" * 65,
            "authorization": {
                "from": PAYER, "to": PAY_TO, "value": "50000",
                "validAfter": "0", "validBefore": "9999999999", "nonce": NONCE,
            },
        },
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


@pytest.fixture
def paying_client():
    """A GatewayClient that answers every 402 with a signed payment, no prompt."""
    from unittest.mock import patch

    client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
    with patch.object(client, "_approve_payment", return_value=(_signed_header(), "$0.050000", None)):
        yield client


PAYMENT_REQUIRED = {"status_code": 402, "json": {"accepts": []}}

# swarm_connect's answer when facilitator.verify() raises (x402/dependency.py), before
# settlement, in the #381 envelope: not charged (#213, #215).
FACILITATOR_VERIFY_FAILED_502 = {"status_code": 502, "json": {
    "detail": {"error": "Payment verification failed",
               "detail": "Could not verify payment with facilitator. Please try again."},
    "code": "HTTP_502", "message": "Payment verification failed"}}

# swarm_connect's answer when facilitator.settle() raises (x402/settlement.py): the
# transfer may have gone through, so it stays possibly charged.
SETTLEMENT_UNAVAILABLE_502 = {"status_code": 502, "json": {
    "detail": {"code": "PAYMENT_SETTLEMENT_UNAVAILABLE",
               "message": "The payment could not be settled, so nothing was delivered.",
               "x402_status": "settlement_failed"},
    "code": "PAYMENT_SETTLEMENT_UNAVAILABLE",
    "message": "The payment could not be settled, so nothing was delivered."}}


class TestPaidRequestOutcome:
    """Failures after the payment was sent must not look like plain failures."""

    def _assert_identifies_payment(self, err):
        assert err.payer == PAYER
        assert err.nonce == NONCE
        assert err.amount == "50000"
        assert err.amount_usd == "$0.050000"
        assert err.pay_to == PAY_TO
        assert err.network == "base-sepolia"

    def test_read_timeout_after_payment_is_outcome_unknown(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"exc": requests.exceptions.ReadTimeout}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            paying_client.purchase_stamp()
        assert not exc_info.value.settled
        assert "may have been taken" in str(exc_info.value)
        self._assert_identifies_payment(exc_info.value)

    def test_dropped_connection_after_payment_is_outcome_unknown(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {"exc": requests.exceptions.ConnectionError}])
        with pytest.raises(PaymentOutcomeUnknownError):
            paying_client.upload_data(b"x", DUMMY_STAMP)

    def test_connect_timeout_after_payment_is_plain_failure(self, paying_client, requests_mock):
        """Never connected, so the payment was never sent: not an unknown outcome."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"exc": requests.exceptions.ConnectTimeout}])
        with pytest.raises(ConnectionError) as exc_info:
            paying_client.purchase_stamp()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)

    @pytest.mark.parametrize("status", [500, 502, 504])
    def test_5xx_after_payment_is_outcome_unknown(self, paying_client, requests_mock, status):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": status, "text": "Bad gateway"}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.status_code == status
        self._assert_identifies_payment(exc_info.value)

    def test_delivery_failed_after_payment_is_settled(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 500,
            "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT", "message": "Contact the operator.",
                     "transaction": TX_HASH, "x402_status": "settled_not_delivered"},
            "headers": {"X-Payment-Transaction": TX_HASH, "X-Payment-Status": "settled_not_delivered"},
        }])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.purchase_stamp()
        err = exc_info.value
        assert err.settled
        assert err.transaction == TX_HASH
        assert err.code == "DELIVERY_FAILED_AFTER_PAYMENT"
        assert "Contact the operator." in str(err)
        self._assert_identifies_payment(err)

    def test_settled_not_delivered_header_on_4xx_is_settled(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {
            "status_code": 400, "json": {"detail": "Stamp not usable"},
            "headers": {"X-Payment-Transaction": TX_HASH, "X-Payment-Status": "settled_not_delivered"},
        }])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.upload_data(b"x", DUMMY_STAMP)
        assert exc_info.value.transaction == TX_HASH

    def test_402_after_payment_is_rejected(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 402,
            "json": {"code": "PAYMENT_SETTLEMENT_FAILED", "message": "The payment could not be settled (insufficient_funds)."},
        }])
        with pytest.raises(PaymentRejectedError, match="insufficient_funds"):
            paying_client.purchase_stamp()

    def test_4xx_before_settlement_is_plain_failure(self, paying_client, requests_mock):
        """The gateway refused before collecting: an ordinary error."""
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 400, "json": {"detail": "bad depth"}}])
        with pytest.raises(ConnectionError, match="Failed to purchase stamp"):
            paying_client.purchase_stamp()

    def test_unknown_transaction_placeholder_dropped(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 500, "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT"},
            "headers": {"X-Payment-Transaction": "unknown"},
        }])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.transaction is None

    def test_success_after_payment_returns_result(self, paying_client, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 201, "json": {"batchID": DUMMY_STAMP}, "headers": {"X-Payment-Transaction": TX_HASH},
        }])
        assert paying_client.purchase_stamp() == DUMMY_STAMP

    def test_unpaid_5xx_stays_plain_failure(self, requests_mock):
        """No payment was sent, so a server error is just a server error."""
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=500)
        client = GatewayClient(base_url=GW)
        with pytest.raises(ConnectionError, match="Failed to purchase stamp"):
            client.purchase_stamp()


class TestPurchasePending:
    """202 PURCHASE_PENDING: paid, batch not confirmed yet."""

    PENDING = {
        "code": "PURCHASE_PENDING",
        "message": "Payment received, but the Bee node did not confirm the purchase in time.",
        "transaction": TX_HASH,
        "label": "x402-abc123",
        "depth": 17,
        "amount": "1000000000",
        "lookup": f"GET /api/v1/stamps/?wallet={PAYER} and look for this label.",
    }

    def test_202_raises_pending_without_validation_error(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 202, "json": self.PENDING}])
        with pytest.raises(StampPurchasePendingError) as exc_info:
            paying_client.purchase_stamp()
        err = exc_info.value
        assert err.settled
        assert err.transaction == TX_HASH
        assert err.label == "x402-abc123"
        assert err.depth == 17
        assert "wallet=" in err.lookup
        assert err.nonce == NONCE
        assert err.amount == "50000"  # the USDC payment, not the BZZ batch amount

    def test_gateway_text_is_sanitized(self, paying_client, requests_mock):
        """The pending report is printed in full: gateway text must not redraw it (#151)."""
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        body = dict(self.PENDING, message="Pending\x1b[2K\x1b[1A\u202e" + "m" * 500,
                    label="x402\x1b[8m-abc", transaction=TX_HASH + "\x1b[2J")
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 202, "json": body}])
        with pytest.raises(StampPurchasePendingError) as exc_info:
            paying_client.purchase_stamp()
        err = exc_info.value
        for text in (str(err), err.label, err.transaction):
            assert "\x1b" not in text and "\u202e" not in text
        assert str(err).startswith("Pending")
        assert len(str(err)) <= 300
        assert err.label == "x402 [8m-abc"
        assert err.transaction == TX_HASH + " [2J"

    def test_control_only_message_falls_back_to_default(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        body = dict(self.PENDING, message="\x1b\r\n\u200b")
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 202, "json": body}])
        with pytest.raises(StampPurchasePendingError, match="not confirmed yet"):
            paying_client.purchase_stamp()

    def test_non_string_transaction_is_ignored(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        body = dict(self.PENDING, transaction={"hash": "0x" + "ee" * 32})
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 202, "json": body, "headers": {"X-Payment-Transaction": TX_HASH}}])
        with pytest.raises(StampPurchasePendingError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.transaction == TX_HASH  # the client's own, from the header

    def test_header_transaction_is_sanitized(self, paying_client, requests_mock):
        """Without a body transaction, the header's is the one the report prints (#151)."""
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        body = {k: v for k, v in self.PENDING.items() if k != "transaction"}
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 202, "json": body,
            "headers": {"X-Payment-Transaction": TX_HASH + "\x1b[2K\x1b[1A"}}])
        with pytest.raises(StampPurchasePendingError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.transaction == TX_HASH + " [2K [1A"

    @pytest.mark.parametrize("depth", ["17\x1b[8m", True, 17.5, [17]])
    def test_depth_other_than_int_is_dropped(self, paying_client, requests_mock, depth):
        """The report prints Depth just before the warning: only an int is kept (#151)."""
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        body = dict(self.PENDING, depth=depth)
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 202, "json": body}])
        with pytest.raises(StampPurchasePendingError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.depth is None


class TestPaidRequestTimeouts:
    """Paid calls must wait longer than the gateway's own post-settlement work."""

    def test_paid_timeout_outlasts_gateway_work(self):
        connect, read = GatewayClient.PAID_REQUEST_TIMEOUT
        assert read >= 180
        assert connect <= 30  # an unreachable gateway was never paid; fail fast

    def _assert_paid_timeout(self, requests_mock):
        assert requests_mock.call_count >= 1
        for request in requests_mock.request_history:
            assert request.timeout == GatewayClient.PAID_REQUEST_TIMEOUT

    def test_purchase_timeout(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=201, json={"batchID": DUMMY_STAMP})
        GatewayClient(base_url=GW).purchase_stamp()
        self._assert_paid_timeout(requests_mock)

    def test_upload_timeout(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": DUMMY_SWARM_REF})
        GatewayClient(base_url=GW).upload_data(b"x", DUMMY_STAMP)
        self._assert_paid_timeout(requests_mock)

    def test_signed_upload_timeout(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": DUMMY_SWARM_REF})
        GatewayClient(base_url=GW).upload_data_with_signing(b"{}", DUMMY_STAMP)
        self._assert_paid_timeout(requests_mock)

    def test_pool_acquire_timeout(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/pool/acquire", json={
            "success": True, "batch_id": DUMMY_STAMP, "depth": 17, "size_name": "small",
            "message": "ok", "fallback_used": False,
        })
        GatewayClient(base_url=GW).acquire_stamp_from_pool()
        self._assert_paid_timeout(requests_mock)

    def test_manifest_timeout(self, requests_mock, tmp_path):
        tar = tmp_path / "c.tar"
        tar.write_bytes(b"tar")
        requests_mock.post(f"{GW}/api/v1/data/manifest", json={"reference": DUMMY_SWARM_REF})
        GatewayClient(base_url=GW).upload_manifest(str(tar), DUMMY_STAMP)
        self._assert_paid_timeout(requests_mock)


# --- Hard auto-pay cap and confirmation (#128) ---

def _option(amount="50000", network="base-sepolia"):
    from swarm_provenance_uploader.models import X402PaymentOption

    return X402PaymentOption(
        scheme="exact", network=network, maxAmountRequired=amount, resource="/api/v1/stamps/",
        description="Stamp purchase", payTo=PAY_TO,
        asset="0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    )


@pytest.fixture
def mock_x402():
    """A stand-in X402Client offering one option; signing is recorded, never real."""
    from unittest.mock import MagicMock

    x402 = MagicMock()
    x402.parse_402_response.return_value = MagicMock()
    x402.select_payment_option.return_value = _option()
    x402.format_amount_usd.side_effect = lambda a: f"${int(a) // 1_000_000}.{int(a) % 1_000_000:06d}"
    x402.sign_payment.return_value = _signed_header()
    return x402


def _client_with(mock_x402, **kwargs):
    from unittest.mock import patch

    client = GatewayClient(base_url=GW, x402_enabled=True, **kwargs)
    patcher = patch.object(client, "_get_x402_client", return_value=mock_x402)
    patcher.start()
    return client, patcher


class TestAutoPayHardCap:
    def test_above_cap_without_callback_refuses_before_signing(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="5000000")  # $5
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=1.00)
        try:
            with pytest.raises(PaymentRequiredError, match="exceeds the auto-pay limit"):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()
        assert requests_mock.call_count == 1  # never retried with a payment

    def test_just_above_cap_refused(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="1000001")  # $1.000001
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=1.00)
        try:
            with pytest.raises(PaymentRequiredError):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()

    def test_at_cap_auto_pays(self, mock_x402, requests_mock):
        mock_x402.select_payment_option.return_value = _option(amount="1000000")  # exactly $1
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=1.00)
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_called_once()

    def test_above_cap_with_callback_asks(self, mock_x402, requests_mock):
        from unittest.mock import MagicMock

        mock_x402.select_payment_option.return_value = _option(amount="5000000")
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        callback = MagicMock(return_value=True)
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=1.00,
                                       x402_payment_callback=callback)
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()
        callback.assert_called_once()

    @pytest.mark.parametrize("limit, amount", [(0.30, "300000"), (0.29, "290000"), (0.1, "100000")])
    def test_at_inexact_float_cap_auto_pays(self, mock_x402, requests_mock, limit, amount):
        """A limit binary floating point cannot hold exactly still pays that amount (#152)."""
        mock_x402.select_payment_option.return_value = _option(amount=amount)
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=limit)
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_called_once()

    def test_one_unit_above_inexact_float_cap_refused(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="290001")  # $0.290001
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=0.29)
        try:
            with pytest.raises(PaymentRequiredError, match="exceeds the auto-pay limit"):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()


class TestAutoPayHugeLimit:
    """A very large limit (people who used inf) neither crashes nor prints hundreds of digits (#152)."""

    @pytest.mark.parametrize("limit", ["1e30", "1e400"])
    def test_huge_limit_auto_pays(self, mock_x402, requests_mock, limit):
        mock_x402.select_payment_option.return_value = _option(amount="1" + "0" * 35)  # 1e29 USD
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=limit)
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_called_once()

    @pytest.mark.parametrize("limit", ["1e22", "10000000000000000000000.000000"])
    def test_one_unit_above_28_digit_limit_refused(self, mock_x402, requests_mock, limit):
        """The amount side is exact too: 10**28 + 1 units is not rounded down to the limit."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount=str(10**28 + 1))
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=limit)
        try:
            with pytest.raises(PaymentRequiredError, match="exceeds the auto-pay limit"):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()

    def test_exactly_28_digit_limit_auto_pays(self, mock_x402, requests_mock):
        mock_x402.select_payment_option.return_value = _option(amount=str(10**28))  # 1e22 USD
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd="1e22")
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_called_once()

    def test_refusal_message_with_huge_limit(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="1" + "0" * 40)  # 1e34 USD
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd="1e30")
        try:
            with pytest.raises(PaymentRequiredError, match=r"limit of \$1E\+30;"):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()

    def test_refusal_message_shows_every_limit_decimal(self, mock_x402, requests_mock):
        """0.2999999 is not shown as $0.300000 next to a $0.300000 payment."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="300000")
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd="0.2999999")
        try:
            with pytest.raises(PaymentRequiredError, match=r"limit of \$0\.2999999;"):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()

    def test_refusal_message_keeps_six_decimals(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="5000000")
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd="0.30")
        try:
            with pytest.raises(PaymentRequiredError, match=r"limit of \$0\.300000;"):
                client.purchase_stamp()
        finally:
            patcher.stop()

    def test_refusal_message_with_tiny_limit_is_short(self, mock_x402, requests_mock):
        """#236: a limit such as 1e-100000000 is shown in scientific notation, not as 100 MB of zeros."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="50000")
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True,
                                       x402_max_auto_pay_usd="1e-100000000")
        try:
            with pytest.raises(PaymentRequiredError, match=r"limit of \$1E-100000000;") as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert len(str(exc_info.value)) < 400
        mock_x402.sign_payment.assert_not_called()


class TestFormatAutoPayLimit:
    """format_auto_pay_limit keeps every digit, without very long output (#152, #235, #236)."""

    @pytest.mark.parametrize("limit,expected", [
        ("0", "0.000000"),
        ("0.30", "0.300000"),
        ("0.2999999", "0.2999999"),
        ("1e30", "1E+30"),
        ("1e-6", "0.000001"),
        ("1.5e-7", "0.00000015"),
        ("1e-15", "0.000000000000001"),
        ("1.25e-15", "0.00000000000000125"),
        ("9.99e-16", "9.99E-16"),
        ("1e-16", "1E-16"),
        ("1e-100000000", "1E-100000000"),
        ("1.2345e-40", "1.2345E-40"),
    ])
    def test_format(self, limit, expected):
        from swarm_provenance_uploader.core.gateway_client import (
            format_auto_pay_limit, parse_auto_pay_limit)

        assert format_auto_pay_limit(parse_auto_pay_limit(limit)) == expected

    @pytest.mark.parametrize("limit", ["1e-16", "3.1415926535e-20", "1e-100000000"])
    def test_scientific_form_is_exact(self, limit):
        from decimal import Decimal
        from swarm_provenance_uploader.core.gateway_client import (
            format_auto_pay_limit, parse_auto_pay_limit)

        value = parse_auto_pay_limit(limit)
        assert Decimal(format_auto_pay_limit(value)) == value


class TestAutoPayLimitValidation:
    """The auto-pay limit must be a finite, non-negative number (#152)."""

    @pytest.mark.parametrize("limit", ["0_30", "1_0.0_0", "\u0663", "0.\u0663", "\uff11",
                                       "1e", ".", "", " ", "0x10", "1/2", "Infinity", "sNaN"])
    def test_only_plain_ascii_numbers_accepted(self, limit):
        """Underscores and non-ASCII digits, which Decimal() accepts, are refused (0_30 was read as 30)."""
        from swarm_provenance_uploader.core.gateway_client import parse_auto_pay_limit

        with pytest.raises(ValueError, match="x402_max_auto_pay_usd must be a number"):
            parse_auto_pay_limit(limit)

    @pytest.mark.parametrize("limit, value", [(" 0.30 ", "0.30"), ("\t1\n", "1"), (".5", "0.5"),
                                              ("5.", "5"), ("+1", "1"), ("1e3", "1E+3"),
                                              ("2.5E-2", "0.025"), ("-0", "0")])
    def test_plain_numbers_accepted(self, limit, value):
        from swarm_provenance_uploader.core.gateway_client import parse_auto_pay_limit

        assert parse_auto_pay_limit(limit) == Decimal(value)

    @pytest.mark.parametrize("limit", [float("nan"), float("inf"), float("-inf"), -0.01, -1,
                                       "nan", "abc", None])
    def test_invalid_limit_rejected_at_init(self, limit):
        with pytest.raises(ValueError, match="x402_max_auto_pay_usd"):
            GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True,
                          x402_max_auto_pay_usd=limit)

    @pytest.mark.parametrize("limit", [0, 0.0, 1, "0.30", Decimal("0.30")])
    def test_valid_limit_accepted(self, limit):
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_max_auto_pay_usd=limit)
        assert client._x402_max_auto_pay_usd == Decimal(str(limit))

    def test_negative_zero_limit_is_zero(self):
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_max_auto_pay_usd=-0.0)
        assert str(client._x402_max_auto_pay_usd) == "0.0"

    def test_limit_beyond_28_digits_is_exact(self):
        """No rounding to the default 28-digit Decimal precision."""
        from swarm_provenance_uploader.core.gateway_client import parse_auto_pay_limit

        raw = "0.2999999999999999999999999999999"
        assert str(parse_auto_pay_limit(raw)) == raw
        with pytest.raises(ValueError):
            parse_auto_pay_limit("-" + raw)

    def test_zero_limit_auto_pays_nothing(self):
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True,
                               x402_max_auto_pay_usd=0)
        assert client._should_auto_pay(Decimal("0.000001")) is False


class TestPaymentCallbackOption:
    def test_two_argument_callback_still_supported(self, mock_x402, requests_mock):
        calls = []

        def legacy(amount_usd, description):
            calls.append((amount_usd, description))
            return True

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_payment_callback=legacy)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert calls == [("$0.050000", 'POST /api/v1/stamps/ (gateway says: "Stamp purchase")')]

    def test_callback_accepting_option_receives_it(self, mock_x402, requests_mock):
        seen = {}

        def confirm(amount_usd, description, option=None):
            seen["option"] = option
            return True

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_payment_callback=confirm)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert seen["option"].payTo == PAY_TO
        assert seen["option"].network == "base-sepolia"


class TestPaymentSentHook:
    def test_hook_called_for_sent_payment(self, mock_x402, requests_mock):
        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 201, "json": {"batchID": DUMMY_STAMP}, "headers": {"X-Payment-Transaction": TX_HASH},
        }])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert len(sent) == 1
        assert sent[0]["amount"] == "50000"
        assert sent[0]["transaction"] == TX_HASH

    def test_hook_called_when_outcome_unknown(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"exc": requests.exceptions.ReadTimeout}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(PaymentOutcomeUnknownError):
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert len(sent) == 1

    def test_hook_not_called_when_payment_rejected(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(PaymentRejectedError):
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert sent == []

    @pytest.mark.parametrize("status,body", [
        (403, {"detail": {"code": "STAMP_OWNERSHIP_DENIED", "message": "Cannot extend this stamp."},
               "code": "STAMP_OWNERSHIP_DENIED", "message": "Cannot extend this stamp."}),
        (400, {"detail": {"code": "EXTENSION_TOO_SMALL", "message": "An extension must add at least 24 hours."},
               "code": "EXTENSION_TOO_SMALL", "message": "An extension must add at least 24 hours."}),
        (400, {"detail": {"code": "STAMP_COST_EXCEEDS_LIMIT", "message": "Above the per-request limit."},
               "code": "STAMP_COST_EXCEEDS_LIMIT", "message": "Above the per-request limit."}),
        (422, {"detail": [{"loc": ["body", "depth"], "msg": "too large"}], "code": "VALIDATION_ERROR",
               "message": "The request is invalid; see detail for the fields."}),
        (400, {"detail": "Insufficient funds to extend stamp."}),
        (503, {"detail": {"code": "PURCHASE_CAPACITY", "message": "You were not charged; retry shortly."}}),
        (503, {"detail": {"code": "GATEWAY_DAILY_SPEND_CEILING", "message": "Daily limit."}}),
        (500, {"detail": "Internal server error. You were not charged."}),
        (502, {"detail": {"error": "Payment verification failed",
                          "detail": "Could not verify payment with facilitator. Please try again."},
               "code": "HTTP_502", "message": "Payment verification failed"}),
    ], ids=["403-ownership", "400-too-small", "400-cost-limit", "422", "400-funds",
            "503-capacity", "503-spend-ceiling", "500-not-charged", "502-verify-failed"])
    def test_hook_not_called_when_refused_before_settlement(self, mock_x402, requests_mock, status, body):
        """#215: an answer the gateway sends before settling was not paid for."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        sent = []
        requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend",
                            [PAYMENT_REQUIRED, {"status_code": status, "json": body}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(Exception) as exc_info:
                client.extend_stamp(DUMMY_STAMP, duration_hours=48)
        finally:
            patcher.stop()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)
        assert sent == []

    @pytest.mark.parametrize("answer,error", [
        ({"status_code": 409, "headers": {"X-Payment-Status": "settled_not_delivered",
                                          "X-Payment-Transaction": TX_HASH},
          "json": {"detail": {"message": "Stamp was acquired by another request."}}},
         "PaymentSettledNotDeliveredError"),
        ({"status_code": 400, "headers": {"X-Payment-Status": "settled_not_delivered",
                                          "X-Payment-Transaction": TX_HASH},
          "json": {"detail": "Bee refused the top-up."}},
         "PaymentSettledNotDeliveredError"),
        ({"status_code": 500, "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT", "message": "Collected.",
                                       "transaction": TX_HASH}},
         "PaymentSettledNotDeliveredError"),
        ({"status_code": 502, "text": "Bad Gateway"}, "PaymentOutcomeUnknownError"),
        ({"status_code": 503, "json": {"detail": {"code": "SOMETHING_ELSE", "message": "x"}}},
         "PaymentOutcomeUnknownError"),
        (dict(FACILITATOR_VERIFY_FAILED_502, headers={"X-Payment-Status": "settled_not_delivered",
                                                      "X-Payment-Transaction": TX_HASH}),
         "PaymentSettledNotDeliveredError"),
        (SETTLEMENT_UNAVAILABLE_502, "PaymentOutcomeUnknownError"),
        ({"status_code": 402, "headers": {"X-Payment-Status": "settled_not_delivered",
                                          "X-Payment-Transaction": TX_HASH},
          "json": {"detail": {"message": "Settled, then refused."}}},
         "PaymentSettledNotDeliveredError"),
    ], ids=["409-settled", "400-settled", "500-delivery-failed", "502", "503-other",
            "502-verify-failed-settled", "502-settlement-unavailable", "402-settled"])
    def test_hook_still_called_when_possibly_charged(self, mock_x402, requests_mock, answer, error):
        from swarm_provenance_uploader import exceptions as exc

        sent = []
        requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend", [PAYMENT_REQUIRED, answer])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(getattr(exc, error)):
                client.extend_stamp(DUMMY_STAMP, duration_hours=48)
        finally:
            patcher.stop()
        assert len(sent) == 1

    def test_failing_hook_does_not_break_request(self, mock_x402, requests_mock):
        def boom(payment):
            raise RuntimeError("hook bug")

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=boom)
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()


# --- Payment request presentation and transport (#129) ---

class TestInsecureGatewayWarning:
    @pytest.mark.parametrize("url", ["http://gateway.example.com", "http://10.0.0.5:8000"])
    def test_plain_http_with_x402_warns(self, url):
        from swarm_provenance_uploader.exceptions import InsecureGatewayWarning

        with pytest.warns(InsecureGatewayWarning):
            GatewayClient(base_url=url, x402_enabled=True)

    @pytest.mark.parametrize("url,x402", [
        ("https://gateway.example.com", True),
        ("http://localhost:8000", True),
        ("http://127.0.0.1:8000", True),
        ("http://[::1]:8000", True),
        ("http://gateway.example.com", False),
    ])
    def test_no_warning(self, url, x402):
        import warnings
        from swarm_provenance_uploader.exceptions import InsecureGatewayWarning

        with warnings.catch_warnings():
            warnings.simplefilter("error", InsecureGatewayWarning)
            GatewayClient(base_url=url, x402_enabled=x402)


class TestPaymentDescription:
    def test_leads_with_client_request_and_marks_gateway_text(self, mock_x402, requests_mock):
        seen = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_payment_callback=lambda a, d: seen.append(d) or True)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert seen == ['POST /api/v1/stamps/ (gateway says: "Stamp purchase")']

    def test_gateway_text_sanitized_and_truncated(self):
        from swarm_provenance_uploader.models import X402PaymentOption

        option = X402PaymentOption(
            scheme="exact", network="base-sepolia", maxAmountRequired="1", resource="/x",
            payTo=PAY_TO, description="Free!\x1b[2K\rPay now?\n" + "x" * 200,
        )
        described = GatewayClient._describe_request(option)
        assert "\x1b" not in described and "\r" not in described and "\n" not in described
        assert described.startswith("API request to /x")
        assert len(described) < 130

    def test_no_gateway_description(self):
        from swarm_provenance_uploader.models import X402PaymentOption

        option = X402PaymentOption(scheme="exact", network="base-sepolia", maxAmountRequired="1",
                                   resource="/x", payTo=PAY_TO)
        assert GatewayClient._describe_request(option) == "API request to /x"


class TestExpectedPayToPassedThrough:
    def test_expected_pay_to_reaches_x402_client(self):
        from unittest.mock import patch

        client = GatewayClient(base_url=GW, x402_enabled=True, x402_private_key="0x" + "a" * 64,
                               x402_expected_pay_to=PAY_TO)
        with patch("swarm_provenance_uploader.core.x402_client.X402Client") as cls:
            client._get_x402_client()
        assert cls.call_args.kwargs["expected_pay_to"] == PAY_TO


class TestPaidRequestOutcomeReviewCases:
    """Cases from the #127 review: interrupts, unreadable success, not-charged 5xx."""

    def test_keyboard_interrupt_after_payment_is_outcome_unknown(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"exc": KeyboardInterrupt}])
        with pytest.raises(PaymentOutcomeUnknownError, match="Interrupted") as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.nonce == NONCE

    def test_valid_before_extracted(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"exc": requests.exceptions.ReadTimeout}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.valid_before == 9999999999

    @pytest.mark.parametrize("body", [{"text": "<html>proxy page</html>"}, {"json": {"unexpected": True}}])
    def test_unreadable_success_after_payment_is_settled(self, paying_client, requests_mock, body):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, dict(status_code=201, **body)])
        with pytest.raises(PaymentSettledNotDeliveredError, match="could not be read") as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.nonce == NONCE

    @pytest.mark.parametrize("call", ["purchase", "extend", "pool", "upload"])
    def test_unreadable_success_after_payment_is_result_unreadable(self, paying_client, requests_mock, call):
        """#216: a paid 2xx with an unreadable body is its own case, still a settled-not-delivered one."""
        from swarm_provenance_uploader.exceptions import (
            PaymentResultUnreadableError, PaymentSettledNotDeliveredError)

        answer = {"status_code": 201, "text": "<html>proxy page</html>"}
        if call == "purchase":
            requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, answer])
            run = paying_client.purchase_stamp
        elif call == "extend":
            requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend", [PAYMENT_REQUIRED, answer])
            run = lambda: paying_client.extend_stamp(DUMMY_STAMP, duration_hours=48)  # noqa: E731
        elif call == "pool":
            requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, answer])
            run = paying_client.acquire_stamp_from_pool
        else:
            requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {"status_code": 200, "json": {}}])
            run = lambda: paying_client.upload_data(b"x", DUMMY_STAMP)  # noqa: E731
        with pytest.raises(PaymentResultUnreadableError) as exc_info:
            run()
        assert isinstance(exc_info.value, PaymentSettledNotDeliveredError)
        assert exc_info.value.settled is True
        assert exc_info.value.nonce == NONCE

    @pytest.mark.parametrize("kwargs,prefix", [
        ({}, "paid-"),
        ({"label": "mine", "depth": 20}, "mine-"),
        ({"size": "small", "depth": 20}, "paid-"),
    ])
    def test_unreadable_purchase_keeps_the_label_prefix(self, paying_client, requests_mock, kwargs, prefix):
        """#216: the gateway names a paid batch <label>-<suffix> or paid-<suffix> (swarm_connect stamps.py)."""
        from swarm_provenance_uploader.exceptions import PaymentResultUnreadableError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "text": "<html>"}])
        with pytest.raises(PaymentResultUnreadableError) as exc_info:
            paying_client.purchase_stamp(**kwargs)
        assert exc_info.value.label_prefix == prefix
        # No depth: the gateway may use a size preset over the depth asked for
        assert not hasattr(exc_info.value, "depth")

    def test_unreadable_purchase_with_label_gives_its_prefix(self, paying_client, requests_mock):
        """A library call of purchase_stamp(label=...) gets "<label>-" (swarm_connect stamps.py:813-814)."""
        from swarm_provenance_uploader.exceptions import PaymentResultUnreadableError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "text": "<html>"}])
        with pytest.raises(PaymentResultUnreadableError) as exc_info:
            paying_client.purchase_stamp(label="mine")
        assert exc_info.value.label_prefix == "mine-"
        assert not hasattr(exc_info.value, "depth")

    def test_unreadable_pool_acquire_has_no_label(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentResultUnreadableError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, {"status_code": 200, "text": "<html>"}])
        with pytest.raises(PaymentResultUnreadableError) as exc_info:
            paying_client.acquire_stamp_from_pool()
        assert exc_info.value.label_prefix is None

    def test_settled_not_delivered_answer_is_not_result_unreadable(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import (
            PaymentResultUnreadableError, PaymentSettledNotDeliveredError)

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 502, "headers": {"X-Payment-Status": "settled_not_delivered"},
            "json": {"detail": "Bee failed."}}])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.purchase_stamp()
        assert not isinstance(exc_info.value, PaymentResultUnreadableError)

    def test_unreadable_success_without_payment_stays_plain(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=201, text="<html>")
        with pytest.raises(ConnectionError):
            GatewayClient(base_url=GW).purchase_stamp()

    def test_paid_upload_without_reference_is_settled(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {"status_code": 200, "json": {"message": "ok"}}])
        with pytest.raises(PaymentSettledNotDeliveredError):
            paying_client.upload_data(b"x", DUMMY_STAMP)

    def test_paid_signed_upload_without_reference_is_settled(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {"status_code": 200, "json": {}}])
        with pytest.raises(PaymentSettledNotDeliveredError):
            paying_client.upload_data_with_signing(b"{}", DUMMY_STAMP)

    def test_paid_manifest_without_reference_is_settled(self, paying_client, requests_mock, tmp_path):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        tar = tmp_path / "c.tar"
        tar.write_bytes(b"tar")
        requests_mock.post(f"{GW}/api/v1/data/manifest", [PAYMENT_REQUIRED, {"status_code": 200, "json": {}}])
        with pytest.raises(PaymentSettledNotDeliveredError):
            paying_client.upload_manifest(str(tar), DUMMY_STAMP)

    POOL_NOT_ACQUIRED = {"status_code": 200, "json": {
        "success": False, "batch_id": None, "message": "No\x1b[2K stamp\u202e handed over",
        "fallback_used": False}}

    def test_paid_pool_acquire_success_false_is_settled(self, mock_x402, requests_mock):
        """#209: the gateway settles a paid 2xx, so success:false means paid and not delivered."""
        from swarm_provenance_uploader.exceptions import (
            PaymentResultUnreadableError, PaymentSettledNotDeliveredError, PoolAcquisitionError)

        sent = []
        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, self.POOL_NOT_ACQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
                client.acquire_stamp_from_pool()
        finally:
            patcher.stop()
        err = exc_info.value
        assert not isinstance(err, (PoolAcquisitionError, PaymentResultUnreadableError))
        assert err.nonce == NONCE
        assert err.status_code == 200
        text = str(err)
        assert "Retry may succeed" not in text
        assert "\x1b" not in text and "\u202e" not in text
        assert "No [2K stamp handed over" in text
        assert len(sent) == 1

    @pytest.mark.parametrize("message,expected", [
        ("Not acquired.", "without a stamp: Not acquired."),
        ("Not acquired", "without a stamp: Not acquired."),
        ("Not acquired. ", "without a stamp: Not acquired."),
        ("Not acquired...", "without a stamp: Not acquired."),
        ("Not acquired!", "without a stamp: Not acquired!"),
        ("Not acquired?", "without a stamp: Not acquired?"),
        ("Not acquired? ", "without a stamp: Not acquired?"),
    ])
    def test_paid_pool_acquire_success_false_message_ends_in_one_period(
            self, paying_client, requests_mock, message, expected):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        answer = {"status_code": 200, "json": {"success": False, "message": message, "fallback_used": False}}
        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, answer])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.acquire_stamp_from_pool()
        text = str(exc_info.value)
        assert text.endswith(expected)
        assert ".." not in text and "!." not in text and "?." not in text

    def test_unpaid_pool_acquire_success_false_message_ends_in_one_period(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PoolAcquisitionError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", json={
            "success": False, "message": "Not acquired.", "fallback_used": False})
        with pytest.raises(PoolAcquisitionError) as exc_info:
            GatewayClient(base_url=GW).acquire_stamp_from_pool()
        assert ".." not in str(exc_info.value)
        assert "Not acquired. Retry may succeed." in str(exc_info.value)

    def test_paid_pool_acquire_success_false_truncated_message_gets_no_period(self, paying_client, requests_mock):
        """A message cut to length ends in an ellipsis, with no period after it (#209)."""
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        answer = {"status_code": 200, "json": {"success": False, "message": "x" * 5000, "fallback_used": False}}
        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, answer])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.acquire_stamp_from_pool()
        text = str(exc_info.value)
        assert text.endswith("x\u2026")
        assert "\u2026." not in text

    def test_paid_pool_acquire_success_false_long_message_is_cut(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        answer = {"status_code": 200, "json": {"success": False, "message": "x" * 5000, "fallback_used": False}}
        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, answer])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.acquire_stamp_from_pool()
        assert len(str(exc_info.value)) < 600

    def test_unpaid_pool_acquire_success_false_message_is_sanitized(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PoolAcquisitionError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", **self.POOL_NOT_ACQUIRED)
        with pytest.raises(PoolAcquisitionError) as exc_info:
            GatewayClient(base_url=GW).acquire_stamp_from_pool()
        text = str(exc_info.value)
        assert "\x1b" not in text and "\u202e" not in text
        assert "No [2K stamp handed over" in text

    def test_pool_acquire_timeout_after_payment_is_outcome_unknown(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, {"exc": requests.exceptions.ReadTimeout}])
        with pytest.raises(PaymentOutcomeUnknownError):
            paying_client.acquire_stamp_from_pool()

    @pytest.mark.parametrize("status,body", [
        (503, {"detail": {"code": "PURCHASE_CAPACITY", "message": "You were not charged; retry shortly."}}),
        (500, {"detail": "Internal server error. You were not charged."}),
    ])
    def test_not_charged_5xx_is_plain_failure(self, paying_client, requests_mock, status, body):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": status, "json": body}])
        with pytest.raises(ConnectionError) as exc_info:
            paying_client.purchase_stamp()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)


def _gateway_503(detail):
    """A 503 as swarm_connect sends it: FastAPI's detail plus the top-level code and message (#381)."""
    if isinstance(detail, dict):
        code = detail.get("code") or "HTTP_503"
        message = detail.get("message") or detail.get("error") or detail.get("detail")
    else:
        code, message = "HTTP_503", detail
    return {"status_code": 503, "json": {"detail": detail, "code": code, "message": message}}


# The 503 answers swarm_connect sends before it settles a payment (#213).
SPEND_CEILING_503 = _gateway_503({
    "code": "GATEWAY_DAILY_SPEND_CEILING",
    "message": "The gateway has reached its daily spending limit. It resets at 2026-11-04T00:00:00Z.",
    "resets_at": "2026-11-04T00:00:00Z",
})
SPEND_BUDGET_UNAVAILABLE_503 = _gateway_503({
    "code": "SPEND_BUDGET_UNAVAILABLE",
    "message": "Stamp purchases are paused until the operator restores the gateway's spend records.",
})
BEE_PRICE_ZERO_503 = _gateway_503(
    "The Bee node has not reported a current stamp price yet. Try again shortly.")
PRICING_FAILED_503 = _gateway_503({
    "error": "Service temporarily unavailable",
    "detail": "Failed to calculate price for this operation.",
})


def _gateway_5xx(status, detail):
    """A swarm_connect error with a plain-string detail, in the #381 envelope."""
    return {"status_code": status, "json": {"detail": detail, "code": f"HTTP_{status}", "message": detail}}


# swarm_connect raises these generic answers both before and after settle_payment()
# (stamps.py and data.py exception handlers). On 00ca70c the middleware marks the
# settled ones with X-Payment-Status: settled_not_delivered, but nothing on the
# answer says the marking is in place, so a header-less one stays possibly charged.
GENERIC_5XX = [
    ("purchase", _gateway_5xx(502, "Could not purchase stamp. The Bee node may be unavailable.")),
    ("purchase", _gateway_5xx(500, "Invalid response from Swarm API. Please try again.")),
    ("purchase", _gateway_5xx(500, "An unexpected error occurred while purchasing the stamp.")),
    ("extend", _gateway_5xx(502, "Could not extend stamp. The Bee node may be unavailable.")),
    ("extend", _gateway_5xx(500, "Invalid response from Swarm API. Please try again.")),
    ("extend", _gateway_5xx(500, "An unexpected error occurred while extending the stamp.")),
    ("upload", _gateway_5xx(502, "Failed to upload data to Swarm. The Bee node may be unavailable.")),
    ("upload", _gateway_5xx(500, "Internal server error during upload")),
]
GENERIC_5XX_IDS = ["purchase-502", "purchase-500-invalid", "purchase-500-unexpected", "extend-502",
                   "extend-500-invalid", "extend-500-unexpected", "upload-502", "upload-500"]


class TestGenericGateway5xxStaysPossiblyCharged:
    """Generic 5xx texts are sent before and after settlement: only the header tells them apart."""

    def _run(self, mock_x402, requests_mock, call, answer):
        sent = []
        if call == "purchase":
            requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, answer])
        elif call == "extend":
            requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend", [PAYMENT_REQUIRED, answer])
        else:
            requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, answer])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(Exception) as exc_info:
                if call == "purchase":
                    client.purchase_stamp()
                elif call == "extend":
                    client.extend_stamp(DUMMY_STAMP, duration_hours=48)
                else:
                    client.upload_data(b"x", DUMMY_STAMP)
        finally:
            patcher.stop()
        return exc_info.value, sent

    @pytest.mark.parametrize("call,answer", GENERIC_5XX, ids=GENERIC_5XX_IDS)
    def test_without_header_is_outcome_unknown_and_counted(self, mock_x402, requests_mock, call, answer):
        from swarm_provenance_uploader.exceptions import (
            PaymentOutcomeUnknownError, PaymentSettledNotDeliveredError)

        err, sent = self._run(mock_x402, requests_mock, call, answer)
        assert isinstance(err, PaymentOutcomeUnknownError)
        assert not isinstance(err, PaymentSettledNotDeliveredError)
        assert "may have been taken" in str(err)
        assert len(sent) == 1

    @pytest.mark.parametrize("call,answer", GENERIC_5XX, ids=GENERIC_5XX_IDS)
    def test_with_settled_header_is_settled_and_counted(self, mock_x402, requests_mock, call, answer):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        answer = dict(answer, headers={"X-Payment-Status": "settled_not_delivered",
                                       "X-Payment-Transaction": TX_HASH})
        err, sent = self._run(mock_x402, requests_mock, call, answer)
        assert isinstance(err, PaymentSettledNotDeliveredError)
        assert err.transaction == TX_HASH
        assert len(sent) == 1


class TestNotChargedBeforeSettlement:
    """5xx answers that swarm_connect raises before settle_payment are not reported as possibly charged (#213)."""

    @pytest.mark.parametrize("answer", [
        SPEND_CEILING_503, SPEND_BUDGET_UNAVAILABLE_503, PRICING_FAILED_503, FACILITATOR_VERIFY_FAILED_502,
    ], ids=["spend-ceiling", "spend-budget-unavailable", "pricing-failed", "verify-failed"])
    def test_purchase_answer_is_plain_failure(self, paying_client, requests_mock, answer):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, answer])
        with pytest.raises(ConnectionError) as exc_info:
            paying_client.purchase_stamp()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)

    @pytest.mark.parametrize("answer", [
        SPEND_CEILING_503, SPEND_BUDGET_UNAVAILABLE_503, BEE_PRICE_ZERO_503, PRICING_FAILED_503,
        FACILITATOR_VERIFY_FAILED_502,
    ], ids=["spend-ceiling", "spend-budget-unavailable", "bee-price-zero", "pricing-failed", "verify-failed"])
    def test_extend_answer_is_plain_failure(self, paying_client, requests_mock, answer):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend", [PAYMENT_REQUIRED, answer])
        with pytest.raises(ConnectionError) as exc_info:
            paying_client.extend_stamp(DUMMY_STAMP, duration_hours=48)
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)

    def test_pool_allowance_unavailable_is_plain_failure(self, mock_x402, requests_mock):
        """swarm_connect pool.py raises it for a paid acquire on a test network, before settle_payment."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        sent = []
        requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, _gateway_503({
            "code": "POOL_ALLOWANCE_UNAVAILABLE",
            "message": "Free pooled stamps are paused until the operator restores the gateway's allowance records.",
        })])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(Exception) as exc_info:
                client.acquire_stamp_from_pool()
        finally:
            patcher.stop()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)
        assert "POOL_ALLOWANCE_UNAVAILABLE" in str(exc_info.value)
        assert sent == []

    def test_spend_ceiling_message_reaches_the_user(self, paying_client, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, SPEND_CEILING_503])
        with pytest.raises(ConnectionError, match="daily spending limit"):
            paying_client.purchase_stamp()

    def test_spend_ceiling_without_envelope_is_plain_failure(self, paying_client, requests_mock):
        """An older gateway sends the code only under detail."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 503, "json": {"detail": {"code": "GATEWAY_DAILY_SPEND_CEILING", "message": "x"}}}])
        with pytest.raises(ConnectionError) as exc_info:
            paying_client.purchase_stamp()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)

    @pytest.mark.parametrize("answer", [
        _gateway_503({"code": "SOMETHING_ELSE", "message": "Unavailable."}),
        _gateway_503("The Bee node is unhappy."),
        _gateway_503({"error": "Service temporarily unavailable", "detail": "Something else failed."}),
        {"status_code": 502, "text": "Bad Gateway"},
        {"status_code": 504, "text": "Gateway Timeout"},
    ], ids=["other-code", "other-text", "other-detail", "502", "504"])
    def test_other_5xx_is_still_outcome_unknown(self, paying_client, requests_mock, answer):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, answer])
        with pytest.raises(PaymentOutcomeUnknownError):
            paying_client.purchase_stamp()

    def test_not_charged_code_with_settled_header_is_settled(self, paying_client, requests_mock):
        """The gateway's own settled_not_delivered header wins over the code."""
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        answer = dict(SPEND_CEILING_503, headers={
            "X-Payment-Status": "settled_not_delivered", "X-Payment-Transaction": TX_HASH})
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, answer])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.transaction == TX_HASH


class TestHardCapReviewCases:
    """Cases from the #128 review."""

    def test_huge_amount_does_not_overflow_and_is_refused(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        mock_x402.select_payment_option.return_value = _option(amount="9" * 400)
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED])
        client, patcher = _client_with(mock_x402, x402_auto_pay=True, x402_max_auto_pay_usd=1.00)
        try:
            with pytest.raises(PaymentRequiredError, match="exceeds the auto-pay limit"):
                client.purchase_stamp()
        finally:
            patcher.stop()
        mock_x402.sign_payment.assert_not_called()

    def test_kwargs_callback_not_given_option(self, mock_x402, requests_mock):
        seen = {}

        def forwarding(amount_usd, description, **kwargs):
            seen.update(kwargs)
            return True

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_payment_callback=forwarding)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert seen == {}


class TestPresentationReviewCases:
    """Cases from the #129 review."""

    def test_description_uses_original_request_not_redirect(self, mock_x402, requests_mock):
        """A redirected 402 is never described or paid: the redirect is not followed (#265)."""
        seen = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 307, "headers": {"Location": f"{GW}/api/v1/elsewhere/"}},
            {"status_code": 402, "json": {"accepts": []}},
            {"status_code": 201, "json": {"batchID": DUMMY_STAMP}},
        ])
        elsewhere = requests_mock.post(f"{GW}/api/v1/elsewhere/", status_code=402, json={"accepts": []})
        client, patcher = _client_with(mock_x402, x402_payment_callback=lambda a, d: seen.append(d) or True)
        try:
            with pytest.raises(ConnectionError, match="not followed"):
                client.purchase_stamp()
            assert seen == [] and not elsewhere.called
            client.purchase_stamp()  # the 402 of the request itself is described as that request
        finally:
            patcher.stop()
        assert seen[0].startswith("POST /api/v1/stamps/ ")

    def test_bidi_and_zero_width_characters_stripped(self):
        from swarm_provenance_uploader.core.gateway_client import _sanitize_gateway_text

        cleaned = _sanitize_gateway_text("abc\u202eevil\u200bX\u2066y\ufeff")
        for ch in "\u202e\u200b\u2066\ufeff":
            assert ch not in cleaned

    @pytest.mark.parametrize("url", ["http://127.0.0.2:8000", "http://LOCALHOST:8000", "http://[::1]:8000"])
    def test_loopback_variants_not_insecure(self, url):
        from swarm_provenance_uploader.core.gateway_client import is_insecure_gateway_url

        assert not is_insecure_gateway_url(url)

    @pytest.mark.parametrize("url", ["http://localhost.evil.com", "HTTP://gateway.example.com", "http://128.0.0.1"])
    def test_non_loopback_insecure(self, url):
        from swarm_provenance_uploader.core.gateway_client import is_insecure_gateway_url

        assert is_insecure_gateway_url(url)


class TestListStampsWallet:
    def test_wallet_query_param(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/stamps/", json={"stamps": [], "total_count": 0})
        GatewayClient(base_url=GW).list_stamps(wallet=PAYER)
        # Lowercased (the gateway matches its lowercased owners exactly) and
        # exclusive (owned only, not shared or untracked stamps)
        assert "wallet=" + PAYER.lower() in requests_mock.last_request.url
        assert requests_mock.last_request.qs["exclusive"] == ["true"]

    def test_no_wallet_no_param(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/stamps/", json={"stamps": [], "total_count": 0})
        GatewayClient(base_url=GW).list_stamps()
        assert requests_mock.last_request.qs == {}


# --- Idempotency-Key on paid requests (#124) ---

def _header_with_nonce(nonce):
    import base64
    import json

    payload = {"x402Version": 1, "scheme": "exact", "network": "base-sepolia", "payload": {
        "signature": "0x" + "ee" * 65,
        "authorization": {"from": PAYER, "to": PAY_TO, "value": "50000",
                          "validAfter": "0", "validBefore": "9999999999", "nonce": nonce},
    }}
    return base64.b64encode(json.dumps(payload).encode()).decode()


NONCES = ["0x" + c * 64 for c in "123456789"]
CREATED = {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}


def _idem(code, status=409, **detail):
    headers = {"Retry-After": "5"} if code == "IDEMPOTENCY_KEY_IN_PROGRESS" else {}
    if "transaction" in detail:
        headers["X-Payment-Transaction"] = detail["transaction"]
    return {"status_code": status, "headers": headers,
            "json": {"detail": {"code": code, "message": f"{code} message", **detail}}}


@pytest.fixture
def idem_x402(mock_x402):
    """mock_x402 whose every signature is a new authorization (new nonce)."""
    mock_x402.sign_payment.side_effect = [_header_with_nonce(n) for n in NONCES]
    return mock_x402


@pytest.fixture
def no_sleep(mocker):
    return mocker.patch("swarm_provenance_uploader.core.gateway_client.time.sleep")


def _sent_payments(requests_mock):
    """(Idempotency-Key, X-PAYMENT) of each paid request sent."""
    return [(r.headers.get("Idempotency-Key"), r.headers["X-PAYMENT"])
            for r in requests_mock.request_history if "X-PAYMENT" in r.headers]


class TestIdempotencyKeyRetries:
    def _purchase(self, idem_x402, requests_mock, responses, **client_kwargs):
        from unittest.mock import MagicMock

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED] + responses)
        callback = MagicMock(return_value=True)
        client_kwargs.setdefault("x402_payment_callback", callback)
        client, patcher = _client_with(idem_x402, **client_kwargs)
        try:
            return client, client.purchase_stamp(), callback
        finally:
            patcher.stop()

    def test_in_progress_retries_resend_same_key_and_authorization(self, idem_x402, requests_mock, no_sleep):
        """The gateway releases an authorization it answers IN_PROGRESS: resend it, sign nothing new."""
        _, result, callback = self._purchase(idem_x402, requests_mock, [
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), CREATED,
        ])
        assert result == DUMMY_STAMP
        sent = _sent_payments(requests_mock)
        assert len(sent) == 3
        keys = {key for key, _ in sent}
        assert len(keys) == 1 and None not in keys       # one key for every attempt
        assert len({auth for _, auth in sent}) == 1      # no extra signatures
        assert idem_x402.sign_payment.call_count == 1
        callback.assert_called_once()                    # the user is asked once
        no_sleep.assert_called_with(5)                   # Retry-After honoured

    def test_retry_after_unknown_attempt_reuses_key_and_rotates_authorization(self, idem_x402, requests_mock, no_sleep):
        """An attempt whose outcome is unknown may be in use: the next one gets a new authorization."""
        _, result, _ = self._purchase(idem_x402, requests_mock, [
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, CREATED,
        ])
        assert result == DUMMY_STAMP
        sent = _sent_payments(requests_mock)
        assert len({key for key, _ in sent}) == 1
        assert sent[1][1] == sent[0][1]   # resent after IN_PROGRESS
        assert sent[2][1] != sent[1][1]   # rotated after the timeout

    def test_signatures_per_operation_capped(self, idem_x402, requests_mock, no_sleep):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        timeout = {"exc": requests.exceptions.ReadTimeout}
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            self._purchase(idem_x402, requests_mock, [_idem("IDEMPOTENCY_KEY_IN_PROGRESS")] + [timeout] * 10)
        assert idem_x402.sign_payment.call_count == GatewayClient.MAX_SIGNATURES_PER_OPERATION
        assert exc_info.value.nonce == NONCES[0]  # the first attempt that may have been collected

    def test_retry_after_floor(self, requests_mock):
        response = requests.Response()
        response.headers["Retry-After"] = "0"
        assert GatewayClient._retry_after(response) == 5

    def test_already_used_402_on_resend_signs_anew(self, idem_x402, requests_mock, no_sleep):
        used = {"status_code": 402, "json": {"detail": {
            "error": "This payment authorization has already been used. Sign a new payment.", "accepts": []}}}
        _, result, _ = self._purchase(idem_x402, requests_mock, [_idem("IDEMPOTENCY_KEY_IN_PROGRESS"), used, CREATED])
        assert result == DUMMY_STAMP
        assert idem_x402.sign_payment.call_count == 2

    @pytest.mark.parametrize("answer", [
        {"status_code": 402, "json": {"detail": {"error": "insufficient_funds", "accepts": []}}},
        {"status_code": 502, "json": {"detail": "Payment verification failed"}},
        {"status_code": 400, "json": {"detail": "bad request"}},
    ])
    def test_non_idempotency_answer_after_unknown_attempt_reports_it(self, idem_x402, requests_mock, no_sleep, answer):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        sent = []
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            self._purchase(idem_x402, requests_mock, [
                _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, answer,
            ], x402_on_payment_sent=sent.append, x402_payment_callback=lambda a, d: True)
        assert exc_info.value.nonce == NONCES[0]          # the attempt that timed out
        assert [p["nonce"] for p in sent] == [NONCES[0]]  # and it is counted

    def test_interrupt_while_waiting_reports_outstanding(self, idem_x402, requests_mock, no_sleep):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        no_sleep.side_effect = [None, KeyboardInterrupt]  # Ctrl-C during the wait after the timeout
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            self._purchase(idem_x402, requests_mock, [
                _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, CREATED,
            ])
        assert exc_info.value.nonce == NONCES[0]

    def test_replayed_answer_drops_unused_nonce(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        replay = {"status_code": 500, "headers": {"Idempotent-Replayed": "true", "X-Payment-Transaction": TX_HASH},
                  "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT", "transaction": TX_HASH}}
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            self._purchase(idem_x402, requests_mock, [replay])
        assert exc_info.value.nonce is None
        assert exc_info.value.transaction == TX_HASH

    def test_given_key_is_used(self, idem_x402, requests_mock, no_sleep):
        self._purchase(idem_x402, requests_mock, [CREATED], idempotency_key="my-key-1")
        assert _sent_payments(requests_mock)[0][0] == "my-key-1"

    def test_fresh_key_per_operation_without_given_key(self, idem_x402, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, CREATED, PAYMENT_REQUIRED, CREATED])
        client, patcher = _client_with(idem_x402, x402_auto_pay=True)
        try:
            client.purchase_stamp()
            client.purchase_stamp()
        finally:
            patcher.stop()
        first, second = _sent_payments(requests_mock)
        assert first[0] != second[0]

    def test_invalid_given_key_rejected_locally(self):
        with pytest.raises(ValueError):
            GatewayClient(base_url=GW, idempotency_key="bad\nkey")
        with pytest.raises(ValueError):
            GatewayClient(base_url=GW, idempotency_key="k" * 256)

    def test_unavailable_then_success(self, idem_x402, requests_mock, no_sleep):
        _, result, _ = self._purchase(idem_x402, requests_mock, [_idem("IDEMPOTENCY_UNAVAILABLE", 503), CREATED])
        assert result == DUMMY_STAMP

    def test_unavailable_exhausted_is_not_charged(self, idem_x402, requests_mock, no_sleep):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        retries = GatewayClient.IDEMPOTENCY_UNAVAILABLE_RETRIES
        with pytest.raises(PaymentRejectedError, match="Nothing was charged"):
            self._purchase(idem_x402, requests_mock, [_idem("IDEMPOTENCY_UNAVAILABLE", 503)] * (retries + 1))
        assert len(_sent_payments(requests_mock)) == retries + 1

    def test_in_progress_past_window_is_outcome_unknown(self, idem_x402, requests_mock, no_sleep, monkeypatch):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        monkeypatch.setattr(GatewayClient, "IDEMPOTENT_RETRY_WINDOW", 0)
        with pytest.raises(PaymentOutcomeUnknownError, match="still running") as exc_info:
            self._purchase(idem_x402, requests_mock, [_idem("IDEMPOTENCY_KEY_IN_PROGRESS")])
        assert exc_info.value.idempotency_key
        assert exc_info.value.nonce is None  # no attempt of ours is the one running

    def test_timeout_retried_once_gateway_proved_it_honours_key(self, idem_x402, requests_mock, no_sleep):
        _, result, _ = self._purchase(idem_x402, requests_mock, [
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, CREATED,
        ])
        assert result == DUMMY_STAMP
        assert len({key for key, _ in _sent_payments(requests_mock)}) == 1

    def test_first_timeout_not_retried_automatically(self, idem_x402, requests_mock, no_sleep):
        """Until the gateway shows it honours the key, a retry could pay twice."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            self._purchase(idem_x402, requests_mock, [{"exc": requests.exceptions.ReadTimeout}, CREATED])
        assert len(_sent_payments(requests_mock)) == 1
        assert exc_info.value.idempotency_key == _sent_payments(requests_mock)[0][0]
        assert exc_info.value.nonce == NONCES[0]


class TestIdempotencyStopCodes:
    """Each settled answer stops the loop at once: retrying it could pay twice."""

    def _stop(self, idem_x402, requests_mock, answer, error, **kwargs):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, answer, CREATED])
        client, patcher = _client_with(idem_x402, x402_auto_pay=True, **kwargs)
        try:
            with pytest.raises(error) as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert len(_sent_payments(requests_mock)) == 1  # no retry
        return exc_info.value

    def test_settlement_unknown_names_original_nonce(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        original = "0x" + "f" * 64
        err = self._stop(idem_x402, requests_mock,
                         _idem("IDEMPOTENCY_KEY_SETTLEMENT_UNKNOWN", nonce=original), PaymentOutcomeUnknownError)
        assert err.nonce == original
        assert err.code == "IDEMPOTENCY_KEY_SETTLEMENT_UNKNOWN"
        assert not err.settled

    def test_settled_pending_names_transaction(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        err = self._stop(idem_x402, requests_mock,
                         _idem("IDEMPOTENCY_KEY_SETTLED_PENDING", transaction=TX_HASH), PaymentSettledNotDeliveredError)
        assert err.transaction == TX_HASH
        assert err.settled

    def test_settlement_unknown_nonce_is_sanitized(self, idem_x402, requests_mock):
        """Gateway identifiers are printed in the do-not-re-run report (#151)."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        original = "0x" + "f" * 64
        err = self._stop(idem_x402, requests_mock,
                         _idem("IDEMPOTENCY_KEY_SETTLEMENT_UNKNOWN", nonce=original + "\x1b[8m\u202e"),
                         PaymentOutcomeUnknownError)
        assert err.nonce == original + " [8m"

    def test_settled_pending_transaction_is_sanitized(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        answer = _idem("IDEMPOTENCY_KEY_SETTLED_PENDING", transaction=TX_HASH + "\x1b[2J\u200b")
        answer["headers"].pop("X-Payment-Transaction")  # the body value is the one read first
        err = self._stop(idem_x402, requests_mock, answer, PaymentSettledNotDeliveredError)
        assert err.transaction == TX_HASH + " [2J"

    def test_non_string_nonce_falls_back_to_ours(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        err = self._stop(idem_x402, requests_mock,
                         _idem("IDEMPOTENCY_KEY_SETTLEMENT_UNKNOWN", nonce=["0x1"]), PaymentOutcomeUnknownError)
        assert err.nonce == NONCES[0]

    def test_delivered_not_stored_is_its_own_error(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentDeliveredNotStoredError

        err = self._stop(idem_x402, requests_mock,
                         _idem("IDEMPOTENCY_KEY_DELIVERED_NOT_STORED", transaction=TX_HASH),
                         PaymentDeliveredNotStoredError)
        assert err.transaction == TX_HASH
        assert "succeeded and was paid once" in str(err)

    def test_reused_generated_key_says_client_bug(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import IdempotencyKeyError

        err = self._stop(idem_x402, requests_mock, _idem("IDEMPOTENCY_KEY_REUSED", 422), IdempotencyKeyError)
        assert "bug" in str(err) and "not in your input" in str(err)
        assert "Nothing was charged" in str(err)

    def test_reused_key_not_chosen_by_user_says_client_bug(self, idem_x402, requests_mock):
        """The CLI always passes its own key; that alone must not blame the user."""
        from swarm_provenance_uploader.exceptions import IdempotencyKeyError

        err = self._stop(idem_x402, requests_mock, _idem("IDEMPOTENCY_KEY_REUSED", 422), IdempotencyKeyError,
                         idempotency_key="generated", idempotency_key_given=False)
        assert "bug" in str(err) and "--idempotency-key" not in str(err)

    def test_reused_given_key_names_the_option(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import IdempotencyKeyError

        err = self._stop(idem_x402, requests_mock, _idem("IDEMPOTENCY_KEY_REUSED", 422), IdempotencyKeyError,
                         idempotency_key="mine")
        assert "--idempotency-key" in str(err)

    def test_invalid_key(self, idem_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import IdempotencyKeyError

        err = self._stop(idem_x402, requests_mock, _idem("IDEMPOTENCY_KEY_INVALID", 400), IdempotencyKeyError)
        assert err.code == "IDEMPOTENCY_KEY_INVALID"


class TestIdempotencyPaymentTotal:
    def test_replay_of_earlier_run_not_counted(self, idem_x402, requests_mock):
        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 201, "json": {"batchID": DUMMY_STAMP}, "headers": {"Idempotent-Replayed": "true"},
        }])
        client, patcher = _client_with(idem_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert sent == []

    def test_in_progress_then_success_counted_once(self, idem_x402, requests_mock, no_sleep):
        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            PAYMENT_REQUIRED, _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), CREATED,
        ])
        client, patcher = _client_with(idem_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert len(sent) == 1

    def _sent_after(self, idem_x402, requests_mock, responses):
        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED] + responses)
        client, patcher = _client_with(idem_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            assert client.purchase_stamp() == DUMMY_STAMP
        finally:
            patcher.stop()
        return sent

    def test_fresh_success_after_timeout_reports_retry_nonce(self, idem_x402, requests_mock, no_sleep):
        """A fresh 2xx (not a replay) was charged to the retry, not to the attempt that timed out (#156)."""
        sent = self._sent_after(idem_x402, requests_mock, [
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, CREATED,
        ])
        assert [p["nonce"] for p in sent] == [NONCES[1]]
        assert sent[0]["amount"] == "50000"

    def test_fresh_success_after_already_used_reports_new_nonce(self, idem_x402, requests_mock, no_sleep):
        """After 'already been used', a fresh 2xx was charged to the newly signed attempt (#156)."""
        used = {"status_code": 402, "json": {"detail": {"error": "This payment authorization has already been used."}}}
        sent = self._sent_after(idem_x402, requests_mock, [_idem("IDEMPOTENCY_KEY_IN_PROGRESS"), used, CREATED])
        assert [p["nonce"] for p in sent] == [NONCES[1]]

    def test_replayed_success_after_timeout_reports_timed_out_nonce(self, idem_x402, requests_mock, no_sleep):
        """A replay answers the attempt that timed out: that attempt is the one reported (#156)."""
        replay = {"status_code": 201, "json": {"batchID": DUMMY_STAMP}, "headers": {"Idempotent-Replayed": "true"}}
        sent = self._sent_after(idem_x402, requests_mock, [
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, replay,
        ])
        assert [p["nonce"] for p in sent] == [NONCES[0]]

    @pytest.mark.parametrize("code,error_name", [
        ("IDEMPOTENCY_KEY_SETTLED_PENDING", "PaymentSettledNotDeliveredError"),
        ("IDEMPOTENCY_KEY_DELIVERED_NOT_STORED", "PaymentDeliveredNotStoredError"),
    ])
    def test_settled_answer_after_timeout_reports_timed_out_nonce(self, idem_x402, requests_mock, no_sleep,
                                                                  code, error_name):
        from swarm_provenance_uploader import exceptions

        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            PAYMENT_REQUIRED, _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout},
            _idem(code, transaction=TX_HASH),
        ])
        client, patcher = _client_with(idem_x402, x402_auto_pay=True, x402_on_payment_sent=sent.append)
        try:
            with pytest.raises(getattr(exceptions, error_name)) as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert [p["nonce"] for p in sent] == [NONCES[0]]
        assert exc_info.value.nonce == NONCES[0]
        assert exc_info.value.transaction == TX_HASH


class TestReplayAfterOutstandingAttempt:
    """A replay after an attempt that may have been collected names that attempt, not the retry (#156)."""

    def _purchase_error(self, idem_x402, requests_mock, last, error):
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            PAYMENT_REQUIRED, _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, last,
        ])
        client, patcher = _client_with(idem_x402, x402_auto_pay=True)
        try:
            with pytest.raises(error) as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        return exc_info.value

    def test_replayed_purchase_pending_names_timed_out_nonce(self, idem_x402, requests_mock, no_sleep):
        from swarm_provenance_uploader.exceptions import StampPurchasePendingError

        pending = {"status_code": 202, "headers": {"Idempotent-Replayed": "true"},
                   "json": dict(TestPurchasePending.PENDING)}
        err = self._purchase_error(idem_x402, requests_mock, pending, StampPurchasePendingError)
        assert err.nonce == NONCES[0]
        assert err.transaction == TX_HASH

    def test_replayed_unreadable_success_names_timed_out_nonce(self, idem_x402, requests_mock, no_sleep):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        unreadable = {"status_code": 201, "text": "<html>proxy page</html>",
                      "headers": {"Idempotent-Replayed": "true", "X-Payment-Transaction": TX_HASH}}
        err = self._purchase_error(idem_x402, requests_mock, unreadable, PaymentSettledNotDeliveredError)
        assert err.nonce == NONCES[0]
        assert err.transaction == TX_HASH


class TestIdempotencyVerificationCases:
    """Cases from the verification review of the retry loop."""

    def _purchase(self, idem_x402, requests_mock, responses, **kw):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED] + responses)
        client, patcher = _client_with(idem_x402, x402_auto_pay=True, **kw)
        try:
            return client.purchase_stamp()
        finally:
            patcher.stop()

    def test_already_used_402_marks_attempt_as_possibly_collected(self, idem_x402, requests_mock, no_sleep):
        sent = []
        used = {"status_code": 402, "json": {"detail": {"error": "This payment authorization has already been used."}}}
        replay = {"status_code": 201, "json": {"batchID": DUMMY_STAMP}, "headers": {"Idempotent-Replayed": "true"}}
        assert self._purchase(idem_x402, requests_mock, [_idem("IDEMPOTENCY_KEY_IN_PROGRESS"), used, replay],
                              x402_on_payment_sent=sent.append) == DUMMY_STAMP
        assert [p["nonce"] for p in sent] == [NONCES[0]]  # this run paid, via the first authorization

    def test_failed_payment_response_after_unknown_attempt_reports_it(self, idem_x402, requests_mock, no_sleep):
        import base64
        import json
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        failed = {"status_code": 200, "json": {"batchID": DUMMY_STAMP}, "headers": {
            "x-payment-response": base64.b64encode(json.dumps({"success": False, "errorReason": "x"}).encode()).decode()}}
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            self._purchase(idem_x402, requests_mock, [
                _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, failed])
        assert exc_info.value.nonce == NONCES[0]

    def test_connect_timeout_resends_without_new_signature(self, idem_x402, requests_mock, no_sleep):
        ct = {"exc": requests.exceptions.ConnectTimeout}
        assert self._purchase(idem_x402, requests_mock, [
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), {"exc": requests.exceptions.ReadTimeout}, ct, ct, CREATED,
        ]) == DUMMY_STAMP
        assert idem_x402.sign_payment.call_count == 2  # the first, and one after the read timeout

    def test_non_string_code_does_not_crash(self, idem_x402, requests_mock):
        with pytest.raises(ConnectionError):
            self._purchase(idem_x402, requests_mock, [{"status_code": 400, "json": {"code": 1}}])


# =============================================================================
# GATEWAY ERROR CODES AND MESSAGES (#139)
# =============================================================================

GW = "https://test.gateway.io"


def _envelope(code, message, **detail):
    """The gateway's error body (swarm_connect #381): detail plus top-level code and message."""
    return {"detail": {"code": code, "message": message, **detail}, "code": code, "message": message}


class TestGatewayErrorMessages:
    """Every gateway error shows the gateway's code and message (#139)."""

    def test_upload_shows_code_and_message(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/data/", status_code=403, json=_envelope(
            "STAMP_OWNERSHIP_DENIED", "This stamp belongs to another wallet."))
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.upload_data(b"x", DUMMY_STAMP)

        text = str(exc.value)
        assert "HTTP 403 STAMP_OWNERSHIP_DENIED: This stamp belongs to another wallet." in text
        assert "Client Error" not in text
        assert "for url" not in text

    def test_cause_is_http_error_that_keeps_the_response(self, requests_mock):
        from swarm_provenance_uploader.exceptions import GatewayHTTPError

        requests_mock.post(f"{GW}/api/v1/data/", status_code=403, json=_envelope(
            "STAMP_OWNERSHIP_DENIED", "Not yours."))
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.upload_data(b"x", DUMMY_STAMP)

        cause = exc.value.__cause__
        assert isinstance(cause, requests.exceptions.HTTPError)
        assert isinstance(cause, GatewayHTTPError)
        assert cause.response.status_code == 403
        assert cause.status_code == 403
        assert cause.code == "STAMP_OWNERSHIP_DENIED"
        assert cause.gateway_message == "Not yours."

    def test_extend_too_small(self, requests_mock):
        requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend", status_code=400, json=_envelope(
            "EXTENSION_TOO_SMALL", "The extension adds less than one hour."))
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError, match="HTTP 400 EXTENSION_TOO_SMALL: The extension adds less"):
            client.extend_stamp(DUMMY_STAMP, 1)

    def test_pool_allowance_exhausted(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PoolAcquisitionError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=429, json=_envelope(
            "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "Daily allowance used up.", resets_at="tomorrow"))
        client = GatewayClient(base_url=GW)

        with pytest.raises(PoolAcquisitionError,
                           match="HTTP 429 DAILY_STAMP_ALLOWANCE_EXHAUSTED: Daily allowance used up."):
            client.acquire_stamp_from_pool(size="small")

    def test_file_too_large(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/data/", status_code=413, json=_envelope(
            "FILE_TOO_LARGE", "Upload exceeds maximum size of 10 MB."))
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError, match="HTTP 413 FILE_TOO_LARGE: Upload exceeds maximum size"):
            client.upload_data(b"x", DUMMY_STAMP)

    def test_rate_limit_shows_retry_after(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/stamps/", status_code=429, headers={"Retry-After": "42"}, json={
            "error": "Rate limit exceeded",
            "detail": "Too many requests. Try again in 42 seconds.",
            "retry_after": 42,
            "code": "RATE_LIMIT_EXCEEDED",
            "message": "Too many requests. Try again in 42 seconds.",
        })
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.list_stamps()

        assert "HTTP 429 RATE_LIMIT_EXCEEDED: Too many requests." in str(exc.value)
        assert "Retry after 42 s." in str(exc.value)
        assert exc.value.__cause__.retry_after == 42

    def test_placeholder_code_not_repeated(self, requests_mock):
        """The free-tier 429 has no code of its own: the gateway sends HTTP_429.

        Body as app/x402/dependency.py sends it: the generic message at the top
        level, the specific reason in detail.detail.
        """
        generic = "Free tier rate limit exceeded. Use x402 payment for higher limits."
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=429, headers={"Retry-After": "60"}, json={
            "detail": {"error": "Rate limit exceeded",
                       "detail": "3 requests per 60 s allowed on the free tier",
                       "message": generic,
                       "payment_info": {"price_usd": "0.05", "network": "base-sepolia",
                                        "pay_to": "0x" + "1" * 40}},
            "code": "HTTP_429",
            "message": generic,
        })
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.get_wallet()

        text = str(exc.value)
        assert "HTTP 429: Free tier rate limit exceeded." in text
        assert "3 requests per 60 s allowed on the free tier" in text
        assert "HTTP_429" not in text
        assert "Retry after 60 s." in text

    def test_inner_reason_not_repeated_when_same_as_message(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=400, json={
            "detail": {"code": "X", "message": "Same text.", "detail": "Same text."},
            "code": "X", "message": "Same text."})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.get_wallet()

        assert str(exc.value).count("Same text.") == 1

    def test_inner_reason_is_sanitized_and_bounded(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=429, json={
            "detail": {"message": "Generic.", "detail": "reason\x1b[2J\u202e" + "r" * 5000},
            "code": "HTTP_429", "message": "Generic."})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.get_wallet()

        text = str(exc.value)
        assert "reason" in text
        assert "\x1b" not in text and "\u202e" not in text
        assert len(text) < 600

    def test_older_gateway_code_under_detail(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/chequebook", status_code=503, json={
            "detail": {"code": "BEE_UNAVAILABLE", "message": "The Bee node is not reachable."}})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError, match="HTTP 503 BEE_UNAVAILABLE: The Bee node is not reachable."):
            client.get_chequebook()

    def test_older_gateway_error_field_under_detail(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/chequebook", status_code=400, json={
            "detail": {"code": "SOMETHING", "error": "Something went wrong."}})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError, match="HTTP 400 SOMETHING: Something went wrong."):
            client.get_chequebook()

    def test_plain_string_detail(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=500,
                          json={"detail": "Internal server error. You were not charged."})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError, match="HTTP 500: Internal server error. You were not charged."):
            client.get_wallet()

    def test_validation_errors_list_fields_bounded(self, requests_mock):
        errors = [{"loc": ["body", f"field{i}"], "msg": f"problem {i}", "type": "value_error"}
                  for i in range(6)]
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=422, json={
            "detail": errors, "code": "VALIDATION_ERROR",
            "message": "The request is invalid; see detail for the fields."})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.purchase_stamp(duration_hours=24)

        text = str(exc.value)
        assert "HTTP 422 VALIDATION_ERROR: The request is invalid" in text
        assert "body.field0: problem 0" in text
        assert "body.field2: problem 2" in text
        assert "field3" not in text
        assert "and 3 more" in text

    def test_validation_more_suffix_survives_long_field_names(self, requests_mock):
        errors = [{"loc": ["body", "f" * 200 + str(i)], "msg": "m" * 200, "type": "value_error"}
                  for i in range(6)]
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=422, json={
            "detail": errors, "code": "VALIDATION_ERROR",
            "message": "The request is invalid; see detail for the fields."})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.purchase_stamp(duration_hours=24)

        text = str(exc.value)
        assert "The request is invalid" in text
        assert "and 3 more" in text
        assert len(text) < 600

    def test_validation_errors_without_top_level_message(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=422, json={
            "detail": [{"loc": ["body", "duration_hours"], "msg": "must be at least 24"}]})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError, match="HTTP 422: body.duration_hours: must be at least 24"):
            client.purchase_stamp(duration_hours=1)

    def test_non_json_body_keeps_requests_text(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=502, text="<html>Bad Gateway</html>")
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.get_wallet()

        assert "502 Server Error" in str(exc.value)
        assert isinstance(exc.value.__cause__, requests.exceptions.HTTPError)
        assert exc.value.__cause__.response.status_code == 502

    def test_gateway_text_is_sanitized(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=400, json={
            "code": "BAD\x1b[2J", "message": "evil\x1b[31m text\u202e here"})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.get_wallet()

        text = str(exc.value)
        assert "\x1b" not in text
        assert "\u202e" not in text
        assert "evil" in text

    def test_long_message_is_truncated(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=400, json={"code": "X", "message": "a" * 5000})
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError) as exc:
            client.get_wallet()

        assert len(str(exc.value)) < 600

    def test_special_cases_unchanged(self, requests_mock):
        """404 mappings still apply before the generic error."""
        from swarm_provenance_uploader.exceptions import NotaryNotEnabledError

        requests_mock.get(f"{GW}/api/v1/stamps/{DUMMY_STAMP}", status_code=404, json=_envelope(
            "HTTP_404", "Not Found"))
        requests_mock.get(f"{GW}/api/v1/notary/info", status_code=404, json=_envelope("HTTP_404", "Not Found"))
        client = GatewayClient(base_url=GW)

        assert client.get_stamp(DUMMY_STAMP) is None
        with pytest.raises(NotaryNotEnabledError):
            client.get_notary_info()

    def test_notary_code_mapping_unchanged(self, requests_mock):
        from swarm_provenance_uploader.exceptions import NotaryNotEnabledError

        requests_mock.post(f"{GW}/api/v1/data/", status_code=400, json=_envelope(
            "NOTARY_NOT_ENABLED", "Notary is off."))
        client = GatewayClient(base_url=GW)

        with pytest.raises(NotaryNotEnabledError):
            client.upload_data_with_signing(b'{"data": 1}', DUMMY_STAMP)

    def test_verbose_still_prints_the_url(self, requests_mock, capsys):
        requests_mock.get(f"{GW}/api/v1/wallet", status_code=400, json=_envelope("X", "Bad."))
        client = GatewayClient(base_url=GW)

        with pytest.raises(ConnectionError):
            client.get_wallet(verbose=True)

        assert f"{GW}/api/v1/wallet" in capsys.readouterr().out


class TestPaidFailureMessages:
    """Paid-path failures show the gateway code; gateway text is sanitised (#139, part of #151)."""

    def test_settlement_failed_shows_code(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 402,
            "json": {"code": "PAYMENT_SETTLEMENT_FAILED",
                     "message": "The payment could not be settled (insufficient_funds).",
                     "x402_status": "settlement_failed"},
        }])
        with pytest.raises(PaymentRejectedError) as exc:
            paying_client.purchase_stamp()

        assert str(exc.value) == ("The gateway did not accept the payment (PAYMENT_SETTLEMENT_FAILED): "
                                  "The payment could not be settled (insufficient_funds).")

    def test_rejected_without_code_keeps_old_text(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 402, "json": {"error": "authorization expired"}}])
        with pytest.raises(PaymentRejectedError) as exc:
            paying_client.purchase_stamp()

        assert str(exc.value) == "The gateway did not accept the payment: authorization expired"

    def test_rejected_text_is_sanitized(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 402,
            "json": {"code": "BAD\x1b[2J", "message": "evil\x1b[31m text\u202e here"}}])
        with pytest.raises(PaymentRejectedError) as exc:
            paying_client.purchase_stamp()

        text = str(exc.value)
        assert "\x1b" not in text and "\u202e" not in text
        assert "evil" in text and "BAD" in text

    def test_outcome_unknown_suffix_is_sanitized(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 502, "json": {"code": "X", "message": "boom\x1b[2J\u202e"}}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc:
            paying_client.purchase_stamp()

        text = str(exc.value)
        assert "Gateway: boom" in text
        assert "\x1b" not in text and "\u202e" not in text

    def test_settled_not_delivered_suffix_is_sanitized(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {
            "status_code": 500,
            "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT", "message": "lost\x1b[2J\u202e"}}])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc:
            paying_client.upload_data(b"x", DUMMY_STAMP)

        text = str(exc.value)
        assert "Gateway: lost" in text
        assert "\x1b" not in text and "\u202e" not in text

    def test_outcome_unknown_header_transaction_is_sanitized(self, paying_client, requests_mock):
        """The settlement transaction is printed in the do-not-re-run report (#151)."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 502, "json": {"code": "X", "message": "boom"},
            "headers": {"X-Payment-Transaction": TX_HASH + "\x1b[2K\x1b[1A"}}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc:
            paying_client.purchase_stamp()

        assert exc.value.transaction == TX_HASH + " [2K [1A"

    def test_settled_not_delivered_receipt_transaction_is_sanitized(self, paying_client, requests_mock):
        import base64
        import json
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        receipt = base64.b64encode(json.dumps({
            "success": True, "transaction": TX_HASH + "\x1b[2K\u202e",
            "network": "base-sepolia", "payer": PAYER}).encode()).decode()
        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {
            "status_code": 500,
            "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT", "message": "lost"},
            "headers": {"X-PAYMENT-RESPONSE": receipt}}])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc:
            paying_client.upload_data(b"x", DUMMY_STAMP)

        assert exc.value.transaction == TX_HASH + " [2K"


def _allowance_402(code="DAILY_STAMP_ALLOWANCE_EXHAUSTED", resets_at="2026-10-23T00:00:00Z"):
    """The 402 swarm_connect's pool.py _refuse_allowance sends where paying bypasses the
    allowance, after the x402 middleware lifts the payment request to the top level."""
    message = (f"The daily free allowance of 5 small stamps for this application has been used up. "
               f"It resets at {resets_at}. To continue now, pay with x402: send an X-PAYMENT header "
               "with this same request and you get a pooled stamp immediately, without drawing on "
               "the allowance.")
    detail = {
        "x402Version": 1,
        "error": message,
        "accepts": [{"scheme": "exact", "network": "base", "maxAmountRequired": "50000",
                     "resource": "/api/v1/pool/acquire", "payTo": "0x" + "1" * 40,
                     "asset": "0x" + "2" * 40}],
        "code": code, "size": "small", "allowance": 5, "used": 5, "resets_at": resets_at,
        "alternative": {"endpoint": "POST /api/v1/pool/acquire", "payment": "x402",
                        "header": "X-PAYMENT"},
        "message": message,
    }
    return {**detail, "code": code, "message": message, "detail": detail}


class TestDefaultMode402:
    """A 402 with x402 off keeps the gateway's code and message (#139)."""

    def test_allowance_exhausted_shows_code_and_message(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402, json=_allowance_402())
        client = GatewayClient(base_url=GW, x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")

        err = exc.value
        text = str(err)
        assert "DAILY_STAMP_ALLOWANCE_EXHAUSTED" in text
        assert "The daily free allowance of 5 small stamps" in text
        assert "--x402" in text
        # --free is named only for the direct purchase, not drawn from the allowance (#254)
        assert "--free for the free tier" not in text
        assert text.count("--free") == 1
        assert "buy a stamp directly with --free, without --usePool" in text
        assert err.code == "DAILY_STAMP_ALLOWANCE_EXHAUSTED"
        assert err.resets_at == "2026-10-23T00:00:00Z"
        assert err.gateway_message.startswith("The daily free allowance")
        assert err.payment_options and err.payment_options[0]["maxAmountRequired"] == "50000"

    def test_per_client_allowance_is_treated_the_same(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402,
                           json=_allowance_402(code="DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED"))
        client = GatewayClient(base_url=GW, x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")

        assert "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED" in str(exc.value)
        # --free is named only for the direct purchase, not drawn from the allowance (#254)
        assert "--free for the free tier" not in str(exc.value)
        assert str(exc.value).count("--free") == 1
        assert "buy a stamp directly with --free, without --usePool" in str(exc.value)

    def test_gateway_text_is_sanitized(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        body = _allowance_402(resets_at="soon\x1b[2J\u202e")
        body["message"] = "used up\x1b[31m\u202e"
        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402, json=body)
        client = GatewayClient(base_url=GW, x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")

        text = str(exc.value)
        assert "\x1b" not in text and "\u202e" not in text
        assert "\x1b" not in exc.value.resets_at and "\u202e" not in exc.value.resets_at

    def test_ordinary_402_keeps_generic_text(self, requests_mock):
        """The plain x402 payment request carries the placeholder code HTTP_402."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        accepts = [{"scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000"}]
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={
            "x402Version": 1, "error": "Payment required", "accepts": accepts,
            "code": "HTTP_402", "message": "Payment required",
            "detail": {"x402Version": 1, "error": "Payment required", "accepts": accepts}})
        client = GatewayClient(base_url=GW, x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc:
            client.purchase_stamp()

        assert str(exc.value) == ("Payment required (amounts: ['50000']). Use --free for the free "
                                  "tier. Paying with --x402 instead spends USDC; on Base mainnet "
                                  "that is real money.")
        assert exc.value.code is None
        assert exc.value.offers_mainnet is False


def _free_tier_disabled_402():
    """swarm_connect app/x402/dependency.py: X-Payment-Mode: free on a gateway with the free
    tier off. No code of its own, so the envelope adds the placeholder HTTP_402."""
    accepts = [{"scheme": "exact", "network": "base", "maxAmountRequired": "50000"}]
    detail = {"x402Version": 1, "error": "Free tier is not available. Payment required.",
              "accepts": accepts}
    return {**detail, "code": "HTTP_402", "message": "Free tier is not available. Payment required.",
            "detail": detail}


class TestFreeTier402:
    """A 402 to a --free request: the free tier is no way forward (#139)."""

    def test_free_tier_402_shows_gateway_message_and_no_free_hint(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/data/", status_code=402, json=_free_tier_disabled_402())
        client = GatewayClient(base_url=GW, x402_enabled=False, free_tier=True)

        with pytest.raises(PaymentRequiredError) as exc:
            client.upload_data(b"x", DUMMY_STAMP)

        text = str(exc.value)
        assert "Free tier is not available. Payment required." in text
        assert "--x402" in text
        assert "--free" not in text
        assert exc.value.free_tier_helps is False
        assert exc.value.code is None

    def test_same_402_without_free_keeps_generic_text(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/data/", status_code=402, json=_free_tier_disabled_402())
        client = GatewayClient(base_url=GW, x402_enabled=False)

        with pytest.raises(PaymentRequiredError) as exc:
            client.upload_data(b"x", DUMMY_STAMP)

        assert str(exc.value) == ("Payment required (amounts: ['50000']). Use --free for the free "
                                  "tier. Paying with --x402 instead spends real USDC on Base mainnet.")
        assert exc.value.free_tier_helps is True
        assert exc.value.offers_mainnet is True


class TestGatewayMessageLimit:
    def test_allowance_429_message_is_not_cut(self, requests_mock):
        """The testnet allowance refusal (pool.py _refuse_allowance) is about 330 characters."""
        message = ("The daily free allowance of 5 small stamps for this application has been used "
                   "up. It resets at 2026-10-23T00:00:00Z. To continue now, buy a stamp directly "
                   "with POST /api/v1/stamps/ — that is not drawn from the pool, so this limit does "
                   "not apply. It takes about a minute to become usable rather than seconds.")
        assert len(message) > 300
        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=429, json={
            "detail": {"code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "message": message},
            "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "message": message})
        client = GatewayClient(base_url=GW)

        with pytest.raises(Exception) as exc:
            client.acquire_stamp_from_pool(size="small")

        assert "rather than seconds." in str(exc.value)


# --- Paid stamp extension (#137) ---

EXTEND_URL = f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend"


class TestExtendStampPaid:
    """PATCH /stamps/{id}/extend is a paid, owner-only route on the gateway."""

    def test_402_is_paid_with_idempotency_key(self, paying_client, requests_mock):
        requests_mock.patch(EXTEND_URL, [PAYMENT_REQUIRED, {
            "status_code": 200,
            "json": {"batchID": DUMMY_STAMP, "message": "Postage stamp extended successfully"},
        }])

        assert paying_client.extend_stamp(DUMMY_STAMP, duration_hours=48) == DUMMY_STAMP

        first, paid = requests_mock.request_history
        assert first.method == paid.method == "PATCH"
        assert "X-PAYMENT" not in first.headers
        assert paid.headers["X-PAYMENT"] == _signed_header()
        assert paid.headers["Idempotency-Key"]
        assert paid.json() == {"duration_hours": 48}

    def test_402_without_x402_is_payment_required(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.patch(EXTEND_URL, status_code=402, json={"accepts": []})
        with pytest.raises(PaymentRequiredError):
            GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, duration_hours=48)

    @pytest.mark.parametrize("kwargs,body", [
        ({}, {}),
        ({"duration_hours": 24}, {"duration_hours": 24}),
        ({"amount": 5_000_000_000}, {"amount": 5_000_000_000}),
    ])
    def test_body_has_only_the_given_field(self, requests_mock, kwargs, body):
        requests_mock.patch(EXTEND_URL, json={"batchID": DUMMY_STAMP, "message": "ok"})
        GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, **kwargs)
        assert requests_mock.last_request.json() == body

    def test_amount_stays_the_second_positional_argument(self, requests_mock):
        requests_mock.patch(EXTEND_URL, json={"batchID": DUMMY_STAMP, "message": "ok"})
        GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, 7)
        assert requests_mock.last_request.json() == {"amount": 7}

    def test_amount_and_duration_together_refused_before_sending(self, requests_mock):
        with pytest.raises(ValueError, match="not both"):
            GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, amount=1, duration_hours=48)
        assert requests_mock.call_count == 0

    def test_duration_below_24_refused_before_sending(self, requests_mock):
        with pytest.raises(ValueError, match="at least 24"):
            GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, duration_hours=23)
        assert requests_mock.call_count == 0

    @pytest.mark.parametrize("amount", [0, -1])
    def test_amount_not_positive_refused_before_sending(self, requests_mock, amount):
        with pytest.raises(ValueError, match="greater than 0"):
            GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, amount=amount)
        assert requests_mock.call_count == 0

    def test_free_tier_header_sent(self, requests_mock):
        requests_mock.patch(EXTEND_URL, json={"batchID": DUMMY_STAMP, "message": "ok"})
        GatewayClient(base_url=GW, free_tier=True).extend_stamp(DUMMY_STAMP)
        assert requests_mock.last_request.headers["X-Payment-Mode"] == "free"

    def test_5xx_after_payment_is_outcome_unknown(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.patch(EXTEND_URL, [PAYMENT_REQUIRED, {"status_code": 502, "text": "Bad gateway"}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            paying_client.extend_stamp(DUMMY_STAMP, duration_hours=48)
        assert exc_info.value.nonce == NONCE
        assert exc_info.value.idempotency_key

    def test_paid_success_with_unreadable_body_is_settled_not_delivered(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.patch(EXTEND_URL, [PAYMENT_REQUIRED, {"status_code": 200, "text": "<html>proxy</html>"}])
        with pytest.raises(PaymentSettledNotDeliveredError):
            paying_client.extend_stamp(DUMMY_STAMP, duration_hours=48)

    def test_ownership_denied_shows_gateway_message(self, paying_client, requests_mock):
        requests_mock.patch(EXTEND_URL, [PAYMENT_REQUIRED, {"status_code": 403, "json": _envelope(
            "STAMP_OWNERSHIP_DENIED", "Cannot extend this stamp: it belongs to another wallet.",
            stamp_id=DUMMY_STAMP)}])
        with pytest.raises(ConnectionError,
                           match="HTTP 403 STAMP_OWNERSHIP_DENIED: Cannot extend this stamp: it belongs"):
            paying_client.extend_stamp(DUMMY_STAMP, duration_hours=48)


# --- Gateway contract hygiene (#143) ---

# A stamp as the gateway serves it (swarm_connect app/api/models/stamp.py):
# usable and immutableFlag can be null.
GATEWAY_STAMP_WITH_NULLS = {
    "batchID": DUMMY_STAMP, "amount": "303440675840", "depth": 20, "bucketDepth": 16,
    "batchTTL": 16971999, "immutableFlag": None, "usable": None, "utilization": None,
    "label": None, "expectedExpiration": "2026-10-30-10-30", "local": False,
}


def _receipt(success, error_reason=None):
    import base64
    import json

    body = {"success": success, "errorReason": error_reason, "transaction": None,
            "network": "base-sepolia", "payer": PAYER}
    return base64.b64encode(json.dumps(body).encode()).decode()


def _tar(tmp_path):
    import tarfile

    tar_path = tmp_path / "c.tar"
    f = tmp_path / "f.txt"
    f.write_text("data")
    with tarfile.open(tar_path, "w") as tar:
        tar.add(str(f), arcname="f.txt")
    return str(tar_path)


class TestNullableGatewayFields:
    """Fields the gateway can send as null must not fail validation (#143)."""

    def test_list_stamps_accepts_null_usable_and_immutable(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/stamps/", json={"stamps": [GATEWAY_STAMP_WITH_NULLS], "total_count": 1})
        result = GatewayClient(base_url=GW).list_stamps()
        assert result.stamps[0].usable is None
        assert result.stamps[0].immutableFlag is None

    def test_get_stamp_accepts_null_usable_and_immutable(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/stamps/{DUMMY_STAMP}", json=GATEWAY_STAMP_WITH_NULLS)
        stamp = GatewayClient(base_url=GW).get_stamp(DUMMY_STAMP)
        assert stamp.usable is None

    def test_wallet_accepts_null_balance(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/wallet", json={"walletAddress": PAYER, "bzzBalance": None})
        assert GatewayClient(base_url=GW).get_wallet().bzzBalance is None

    def test_chequebook_accepts_null_balances(self, requests_mock):
        requests_mock.get(f"{GW}/api/v1/chequebook", json={
            "chequebookAddress": PAY_TO, "availableBalance": None, "totalBalance": None})
        cheque = GatewayClient(base_url=GW).get_chequebook()
        assert cheque.availableBalance is None
        assert cheque.totalBalance is None

    def test_download_response_accepts_null_content_type(self):
        from swarm_provenance_uploader.models import DataDownloadResponse

        resp = DataDownloadResponse.model_validate(
            {"data": "eA==", "content_type": None, "size": 1, "reference": DUMMY_SWARM_REF})
        assert resp.content_type is None

    def test_manifest_accepts_gateway_timing(self, requests_mock, tmp_path):
        """The gateway's timing object has float milliseconds and its own field names."""
        requests_mock.post(f"{GW}/api/v1/data/manifest", json={
            "reference": DUMMY_SWARM_REF, "file_count": 1, "message": "ok",
            "timing": {"stamp_validate_ms": None, "file_read_ms": 1.25, "bee_upload_ms": 1200.5,
                       "total_ms": 1250.75, "tar_validate_ms": 0.4, "tar_count_ms": 0.1,
                       "file_count": 1, "ms_per_file": 1250.75, "files_per_second": 0.8}})
        result = GatewayClient(base_url=GW).upload_manifest(_tar(tmp_path), DUMMY_STAMP, include_timing=True)
        assert result.timing.total_ms == 1250.75
        assert result.timing.bee_upload_ms == 1200.5
        assert result.timing.file_count == 1


class TestMissingReference:
    """A success without a Swarm reference is an error, paid or not (#143)."""

    @pytest.mark.parametrize("body", [{}, {"reference": ""}, {"reference": "   "}, {"reference": None}])
    def test_upload_data_without_reference_fails(self, requests_mock, body):
        requests_mock.post(f"{GW}/api/v1/data/", json=body)
        with pytest.raises(ConnectionError, match="no Swarm reference"):
            GatewayClient(base_url=GW).upload_data(b"x", DUMMY_STAMP)

    @pytest.mark.parametrize("body", [{}, {"reference": ""}, {"reference": "  "}])
    def test_signed_upload_without_reference_fails(self, requests_mock, body):
        requests_mock.post(f"{GW}/api/v1/data/", json=body)
        with pytest.raises(ConnectionError, match="no Swarm reference"):
            GatewayClient(base_url=GW).upload_data_with_signing(b'{"data": "x"}', DUMMY_STAMP)

    @pytest.mark.parametrize("body", [{"file_count": 1}, {"reference": "", "file_count": 1}])
    def test_manifest_without_reference_fails(self, requests_mock, tmp_path, body):
        requests_mock.post(f"{GW}/api/v1/data/manifest", json=body)
        with pytest.raises(ConnectionError, match="no Swarm reference"):
            GatewayClient(base_url=GW).upload_manifest(_tar(tmp_path), DUMMY_STAMP)

    def test_paid_upload_without_reference_is_settled_not_delivered(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, {"status_code": 200, "json": {"reference": ""}}])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            paying_client.upload_data(b"x", DUMMY_STAMP)
        assert exc_info.value.nonce == NONCE

    def test_reference_is_returned_when_present(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/data/", json={"reference": DUMMY_SWARM_REF})
        assert GatewayClient(base_url=GW).upload_data(b"x", DUMMY_STAMP) == DUMMY_SWARM_REF


class TestFailedReceipt:
    def test_failed_receipt_on_first_attempt_is_outcome_unknown(self, paying_client, requests_mock):
        """A 2xx whose X-PAYMENT-RESPONSE says success:false contradicts itself (#143).

        The gateway sets the header only after a successful settlement and never
        falls back to the free tier, so the old "may have used free tier" text is gone.
        """
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 201, "json": {"batchID": DUMMY_STAMP},
            "headers": {"X-PAYMENT-RESPONSE": _receipt(False, "insufficient_funds")}}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            paying_client.purchase_stamp()
        assert exc_info.value.nonce == NONCE
        assert "free tier" not in str(exc_info.value)

    def test_successful_receipt_passes(self, paying_client, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {
            "status_code": 201, "json": {"batchID": DUMMY_STAMP},
            "headers": {"X-PAYMENT-RESPONSE": _receipt(True)}}])
        assert paying_client.purchase_stamp() == DUMMY_STAMP


class TestPoolAvailable:
    def test_list_pool_stamps_uses_available_endpoint(self, requests_mock):
        """The gateway route is GET /api/v1/pool/available, a bare list (#143)."""
        requests_mock.get(f"{GW}/api/v1/pool/available", json=[{
            "batch_id": DUMMY_STAMP, "depth": 17, "size_name": "small",
            "created_at": "2026-10-22T08:00:00+00:00", "ttl_at_creation": 86400}])
        stamps = GatewayClient(base_url=GW).list_pool_stamps()
        assert [s.batch_id for s in stamps] == [DUMMY_STAMP]


class TestNotaryErrors:
    """Notary refusals are shown as text, in every gateway body shape (#143, #194)."""

    @staticmethod
    def _bodies(code, message):
        detail = {"code": code, "message": message, "suggestion": "Do the thing."}
        return [
            {"detail": detail, "code": code, "message": message},  # current gateway (#381 envelope)
            {"detail": detail},                                     # older gateway
        ]

    @pytest.mark.parametrize("shape", [0, 1])
    def test_invalid_document_format_is_text(self, requests_mock, shape):
        from swarm_provenance_uploader.exceptions import InvalidDocumentFormatError

        body = self._bodies("INVALID_DOCUMENT_FORMAT", "Document must contain a 'data' field")[shape]
        requests_mock.post(f"{GW}/api/v1/data/", status_code=400, json=body)
        with pytest.raises(InvalidDocumentFormatError) as exc_info:
            GatewayClient(base_url=GW).upload_data_with_signing(b'{"x": 1}', DUMMY_STAMP)
        text = str(exc_info.value)
        assert "Document must contain a 'data' field" in text
        assert "{" not in text

    @pytest.mark.parametrize("shape", [0, 1])
    def test_invalid_sign_option_is_raised(self, requests_mock, shape):
        body = self._bodies("INVALID_SIGN_OPTION", "Invalid sign option: bogus")[shape]
        requests_mock.post(f"{GW}/api/v1/data/", status_code=400, json=body)
        with pytest.raises(ValueError, match="Invalid sign option: bogus") as exc_info:
            GatewayClient(base_url=GW).upload_data_with_signing(b'{"data": 1}', DUMMY_STAMP, sign="bogus")
        assert not isinstance(exc_info.value, ConnectionError)

    @pytest.mark.parametrize("code,exc_name", [
        ("NOTARY_NOT_ENABLED", "NotaryNotEnabledError"),
        ("NOTARY_NOT_CONFIGURED", "NotaryNotConfiguredError"),
    ])
    def test_older_gateway_shape_is_mapped(self, requests_mock, code, exc_name):
        from swarm_provenance_uploader import exceptions

        requests_mock.post(f"{GW}/api/v1/data/", status_code=400, json=self._bodies(code, "Off.")[1])
        with pytest.raises(getattr(exceptions, exc_name)):
            GatewayClient(base_url=GW).upload_data_with_signing(b'{"data": 1}', DUMMY_STAMP)


class TestValidationFieldMessages:
    def test_long_field_message_is_shown_in_full(self, requests_mock):
        """Each 422 field message is shown whole, not cut at 60 characters (#193)."""
        msg = "Value error, label must not be 'recovered' or start with paid-, pool-, synced-"
        assert len(msg) > 60
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=422, json={
            "detail": [{"loc": ["body", "label"], "msg": msg}], "code": "VALIDATION_ERROR",
            "message": "The request is invalid; see detail for the fields."})
        with pytest.raises(ConnectionError) as exc:
            GatewayClient(base_url=GW).purchase_stamp(duration_hours=24)
        assert f"body.label: {msg}" in str(exc.value)


class TestExtendStampDetails:
    """extend_stamp_details() returns the gateway's answer, with the expiry it reported (#217).

    The gateway reads that expiry right after the top-up: an estimate that may
    not include the extension yet.
    """

    ANSWER = {"batchID": DUMMY_STAMP, "message": "Postage stamp extended successfully",
              "expires_at": "2026-12-01T10:00:00Z"}

    def test_returns_expires_at(self, requests_mock):
        requests_mock.patch(EXTEND_URL, json=self.ANSWER)

        result = GatewayClient(base_url=GW).extend_stamp_details(DUMMY_STAMP, duration_hours=48)

        assert result.batchID == DUMMY_STAMP
        assert result.expires_at == "2026-12-01T10:00:00Z"
        assert requests_mock.last_request.json() == {"duration_hours": 48}

    @pytest.mark.parametrize("answer", [
        {"batchID": DUMMY_STAMP, "message": "ok", "expires_at": None},
        {"batchID": DUMMY_STAMP, "message": "ok"},
    ], ids=["null", "absent"])
    def test_unknown_expiry_is_none(self, requests_mock, answer):
        requests_mock.patch(EXTEND_URL, json=answer)

        assert GatewayClient(base_url=GW).extend_stamp_details(DUMMY_STAMP).expires_at is None

    def test_extend_stamp_still_returns_the_batch_id(self, requests_mock):
        """The library return type of extend_stamp() does not change (#214)."""
        requests_mock.patch(EXTEND_URL, json=self.ANSWER)

        assert GatewayClient(base_url=GW).extend_stamp(DUMMY_STAMP, duration_hours=48) == DUMMY_STAMP

    def test_extend_stamp_details_refuses_bad_input(self, requests_mock):
        with pytest.raises(ValueError, match="Not a stamp ID"):
            GatewayClient(base_url=GW).extend_stamp_details("x" * 64)
        with pytest.raises(ValueError, match="at least 24"):
            GatewayClient(base_url=GW).extend_stamp_details(DUMMY_STAMP, duration_hours=23)
        assert requests_mock.call_count == 0


class TestExtendStampExpiryTypes:
    """A non-string expires_at is None, so the extension still returns its batch ID (#217)."""

    @pytest.mark.parametrize("expires_at", [1764583200, {"at": "2026-12-01T10:00:00Z"}, ["x"], True],
                             ids=["int", "dict", "list", "bool"])
    def test_non_string_is_none(self, requests_mock, expires_at):
        requests_mock.patch(EXTEND_URL, json={"batchID": DUMMY_STAMP, "message": "ok",
                                              "expires_at": expires_at})

        client = GatewayClient(base_url=GW)
        assert client.extend_stamp(DUMMY_STAMP, duration_hours=48) == DUMMY_STAMP
        assert client.extend_stamp_details(DUMMY_STAMP, duration_hours=48).expires_at is None


class TestFreeAllowanceRefusal402:
    """#254: the exception text for a free-tier allowance 402 (also the --json message)."""

    @staticmethod
    def _body(network="base"):
        message = ("This client has used its 3 free small stamps for today. It resets at "
                   "2026-11-30T00:00:00Z. To continue now, pay with x402.")
        detail = {"x402Version": 1, "error": message,
                  "accepts": [{"scheme": "exact", "network": network, "maxAmountRequired": "50000"}],
                  "code": "DAILY_STAMP_ALLOWANCE_PER_CLIENT_EXHAUSTED", "size": "small",
                  "allowance": 3, "resets_at": "2026-11-30T00:00:00Z", "message": message}
        return {**detail, "detail": detail}

    def test_text_names_reset_and_real_money(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402, json=self._body())
        client = GatewayClient(base_url=GW, x402_enabled=False, free_tier=True)
        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")

        text = str(exc.value)
        assert "wait until the allowance resets at 2026-11-30T00:00:00Z" in text
        assert "without --usePool" in text
        assert "staging gateway" in text
        assert "Paying with --x402 instead spends real USDC on Base mainnet." in text
        assert "--free" not in text
        assert exc.value.offers_mainnet is True
        assert exc.value.free_tier_used is True

    def test_caip2_mainnet_offer_counts_as_mainnet(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402,
                           json=self._body(network="eip155:8453"))
        client = GatewayClient(base_url=GW, x402_enabled=False, free_tier=True)
        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")
        assert exc.value.offers_mainnet is True

    def test_testnet_offer_is_not_mainnet(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402,
                           json=self._body(network="base-sepolia"))
        client = GatewayClient(base_url=GW, x402_enabled=False, free_tier=True)
        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")
        assert exc.value.offers_mainnet is False
        assert "on Base mainnet that is real money" in str(exc.value)

    def test_without_free_the_direct_purchase_names_free(self, requests_mock):
        """Not sent on the free tier: a direct purchase needs --free (x402 off), so it is named."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/pool/acquire", status_code=402, json=self._body())
        client = GatewayClient(base_url=GW, x402_enabled=False)
        with pytest.raises(PaymentRequiredError) as exc:
            client.acquire_stamp_from_pool(size="small")
        text = str(exc.value)
        assert "buy a stamp directly with --free, without --usePool" in text
        assert "--free for the free tier" not in text

    def test_coded_402_where_free_helps_puts_free_first(self, requests_mock):
        """#254: --free first, --x402 only with the real-money warning."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        accepts = [{"scheme": "exact", "network": "eip155:8453", "maxAmountRequired": "50000"}]
        detail = {"x402Version": 1, "error": "Pay for this.", "accepts": accepts,
                  "code": "SOME_PAID_ONLY_OPTION", "message": "Pay for this."}
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={**detail, "detail": detail})
        client = GatewayClient(base_url=GW, x402_enabled=False)
        with pytest.raises(PaymentRequiredError) as exc:
            client.purchase_stamp()
        assert str(exc.value) == ("Payment required (SOME_PAID_ONLY_OPTION): Pay for this. Use --free "
                                  "for the free tier. Paying with --x402 instead spends real USDC on "
                                  "Base mainnet.")

    def test_402_without_body_keeps_free_first(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, text="")
        client = GatewayClient(base_url=GW, x402_enabled=False)
        with pytest.raises(PaymentRequiredError) as exc:
            client.purchase_stamp()
        assert str(exc.value) == ("Payment required. Use --free for the free tier. Paying with "
                                  "--x402 instead spends USDC; on Base mainnet that is real money.")


# --- The network follows the gateway; mainnet auto-pay needs a cap (#257) ---

class TestNetworkFollowsGateway:
    @pytest.mark.parametrize("url, network", [
        ("https://provenance-gateway.datafund.io", "base"),
        ("https://provenance-gateway.dev.datafund.io", "base-sepolia"),
        ("http://localhost:8000", "base-sepolia"),
    ])
    def test_unset_network_follows_the_gateway(self, url, network):
        assert GatewayClient(base_url=url, x402_enabled=True)._x402_network == network

    def test_default_url_pays_on_base(self, monkeypatch):
        monkeypatch.delenv("PROVENANCE_GATEWAY_URL", raising=False)
        assert GatewayClient(x402_enabled=True)._x402_network == "base"

    @pytest.mark.parametrize("url, network", [
        ("https://provenance-gateway.datafund.io", "base-sepolia"),
        ("https://provenance-gateway.dev.datafund.io", "base"),
    ])
    def test_explicit_network_wins(self, url, network):
        assert GatewayClient(base_url=url, x402_enabled=True, x402_network=network)._x402_network == network


class TestMainnetAutoPayNeedsExplicitCap:
    """On Base mainnet, auto-pay pays only with a cap set explicitly, above 0 (#257)."""

    def _purchase(self, mock_x402, requests_mock, network="base", amount="50000", **kwargs):
        mock_x402.select_payment_option.return_value = _option(amount=amount, network=network)
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, **kwargs)
        try:
            return client.purchase_stamp()
        finally:
            patcher.stop()

    @pytest.mark.parametrize("network", ["base", "eip155:8453"])
    def test_default_cap_refused_on_mainnet(self, mock_x402, requests_mock, network):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        with pytest.raises(PaymentRequiredError) as exc_info:
            self._purchase(mock_x402, requests_mock, network=network, x402_auto_pay=True)
        message = str(exc_info.value)
        assert "Base mainnet" in message and "real USDC" in message
        assert "--max-pay or X402_MAX_AUTO_PAY_USD" in message
        assert "Nothing was signed" in message
        mock_x402.sign_payment.assert_not_called()
        assert requests_mock.call_count == 1

    def test_refused_also_with_a_callback(self, mock_x402, requests_mock):
        from unittest.mock import MagicMock
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        callback = MagicMock(return_value=True)
        with pytest.raises(PaymentRequiredError, match="X402_MAX_AUTO_PAY_USD"):
            self._purchase(mock_x402, requests_mock, x402_auto_pay=True, x402_payment_callback=callback)
        callback.assert_not_called()
        mock_x402.sign_payment.assert_not_called()

    @pytest.mark.parametrize("cap", [0, "0", "0.0", -0.0])
    def test_zero_cap_does_not_count_as_set(self, mock_x402, requests_mock, cap):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        with pytest.raises(PaymentRequiredError, match="X402_MAX_AUTO_PAY_USD"):
            self._purchase(mock_x402, requests_mock, amount="0", x402_auto_pay=True, x402_max_auto_pay_usd=cap)
        mock_x402.sign_payment.assert_not_called()

    @pytest.mark.parametrize("cap", [-1, "-0.01"])
    def test_negative_cap_still_rejected(self, cap):
        with pytest.raises(ValueError, match="x402_max_auto_pay_usd"):
            GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True, x402_max_auto_pay_usd=cap)

    @pytest.mark.parametrize("cap", [1.00, "1.00", "0.05"])
    def test_explicit_cap_pays_on_mainnet(self, mock_x402, requests_mock, cap):
        assert self._purchase(mock_x402, requests_mock, x402_auto_pay=True, x402_max_auto_pay_usd=cap) == DUMMY_STAMP
        mock_x402.sign_payment.assert_called_once()

    def test_explicit_cap_still_limits_on_mainnet(self, mock_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        with pytest.raises(PaymentRequiredError, match="exceeds the auto-pay limit"):
            self._purchase(mock_x402, requests_mock, amount="60000", x402_auto_pay=True, x402_max_auto_pay_usd="0.05")
        mock_x402.sign_payment.assert_not_called()

    def test_default_cap_still_pays_on_testnet(self, mock_x402, requests_mock):
        assert self._purchase(mock_x402, requests_mock, network="base-sepolia", x402_auto_pay=True) == DUMMY_STAMP
        mock_x402.sign_payment.assert_called_once()

    def test_default_cap_is_one_dollar(self):
        from decimal import Decimal

        assert GatewayClient(base_url=GW, x402_enabled=True)._x402_max_auto_pay_usd == Decimal("1.00")

    def test_prompted_payment_works_on_mainnet(self, mock_x402, requests_mock):
        from unittest.mock import MagicMock

        callback = MagicMock(return_value=True)
        assert self._purchase(mock_x402, requests_mock, x402_payment_callback=callback) == DUMMY_STAMP
        callback.assert_called_once()
        mock_x402.sign_payment.assert_called_once()


class TestMismatchHintGetsTheGateway:
    def test_base_url_is_passed_to_the_option_selection(self, mock_x402, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 201, "json": {"batchID": DUMMY_STAMP}}])
        client, patcher = _client_with(mock_x402, x402_payment_callback=lambda *a: True)
        try:
            client.purchase_stamp()
        finally:
            patcher.stop()
        assert mock_x402.select_payment_option.call_args.kwargs["gateway_url"] == GW


# --- x402 v2: the PAYMENT-REQUIRED header (#248) ---

V1_402 = {
    "x402Version": 1,
    "error": "Payment required",
    "accepts": [{
        "scheme": "exact", "network": "base-sepolia", "maxAmountRequired": "50000",
        "resource": "/api/v1/stamps/", "description": "Stamp purchase", "mimeType": "application/json",
        "payTo": PAY_TO, "maxTimeoutSeconds": 300,
        "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        "extra": {"name": "USDC", "version": "2"},
    }],
}

V2_PAYMENT_REQUIRED = {
    "x402Version": 2,
    "error": "Payment required",
    "resource": {"url": "/api/v1/stamps/", "description": "Stamp purchase",
                 "mimeType": "application/json"},
    "accepts": [{
        "scheme": "exact", "network": "eip155:84532", "amount": "50000", "payTo": PAY_TO,
        "maxTimeoutSeconds": 300, "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        "extra": {"name": "USDC", "version": "2"},
    }],
}


def _payment_required_header(obj=V2_PAYMENT_REQUIRED):
    import base64
    import json

    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode()


# The three shapes a 402 can have: a v1 body, the dual-mode 402 the hosted
# gateways send (v1 body plus PAYMENT-REQUIRED), and a v2-only 402 (header plus
# its JSON copy as the body, X402_PROTOCOL_VERSIONS=2).
SHAPES = {
    "v1 body": dict(json=V1_402),
    "dual": dict(json=V1_402, headers={"PAYMENT-REQUIRED": _payment_required_header()}),
    "v2 only": dict(json={**V2_PAYMENT_REQUIRED, "code": "HTTP_402", "message": "Payment required"},
                    headers={"PAYMENT-REQUIRED": _payment_required_header()}),
}


def _parsing_x402_client():
    """A real X402Client for parsing and selection, without eth dependencies or a key."""
    from unittest.mock import MagicMock
    from swarm_provenance_uploader.core.x402_client import USDC_CONTRACTS, X402Client

    client = object.__new__(X402Client)
    client.network = "base-sepolia"
    client._usdc_address = USDC_CONTRACTS["base-sepolia"]
    client.expected_pay_to = None
    client.sign_payment = MagicMock(return_value=_signed_header())
    return client


class TestPaymentRequiredV2:
    """Both 402 shapes show the same price (#248); with the protocol set to v1, only v1 is paid (#249)."""

    def _disabled_error(self, requests_mock, shape, protocol=None):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, **SHAPES[shape])
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False, x402_protocol=protocol).purchase_stamp()
        return exc.value

    @pytest.mark.parametrize("shape", ["v1 body", "dual"])
    def test_x402_disabled_shows_the_same_amount(self, requests_mock, shape):
        error = self._disabled_error(requests_mock, shape)
        # --free first, --x402 only with the real-money warning (#254)
        assert str(error) == ("Payment required (amounts: ['50000']). "
                              "Use --free for the free tier. Paying with --x402 instead spends USDC; on Base mainnet "
                              "that is real money.")
        assert len(error.payment_options) == 1

    def test_x402_disabled_dual_keeps_the_raw_v1_offers(self, requests_mock):
        """With the protocol set to v1, the payment options of a dual 402 are the body's own offers."""
        error = self._disabled_error(requests_mock, "dual", protocol="v1")
        assert error.payment_options == V1_402["accepts"]

    def test_x402_disabled_dual_lists_the_v2_offer_with_auto(self, requests_mock):
        """With auto, the header's offer would be paid, so it is the one listed (#249)."""
        error = self._disabled_error(requests_mock, "dual")
        [option] = error.payment_options
        assert option["network"] == "eip155:84532"
        assert option["maxAmountRequired"] == "50000"

    @pytest.mark.parametrize("protocol, shown, prompted", [
        ("v1", "50000", "$0.050000"),     # the v1 body is paid
        ("auto", "70000", "$0.070000"),   # the header is paid (#249)
        ("v2", "70000", "$0.070000"),
    ])
    def test_x402_disabled_dual_shows_the_amount_like_the_prompt(self, requests_mock, protocol,
                                                                 shown, prompted):
        """When header and body disagree, the message shows what would be paid, as the prompt does."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        header = _payment_required_header({**V2_PAYMENT_REQUIRED, "accepts": [
            {**V2_PAYMENT_REQUIRED["accepts"][0], "amount": "70000"}]})
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json=V1_402,
                           headers={"PAYMENT-REQUIRED": header})
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False, x402_protocol=protocol).purchase_stamp()
        assert f"amounts: ['{shown}']" in str(exc.value)
        assert ({"50000", "70000"} - {shown}).pop() not in str(exc.value)

        seen = []

        def callback(amount_usd, description, option=None):
            seen.append(amount_usd)
            return False

        client = GatewayClient(base_url=GW, x402_enabled=True, x402_payment_callback=callback)
        client._x402_client = _parsing_x402_client()
        client._x402_client.protocol = protocol
        with pytest.raises(PaymentRequiredError, match="declined"):
            client.purchase_stamp()
        assert seen == [prompted]

    @pytest.mark.parametrize("protocol, shape, needed", [("v1", "v2 only", "v2"), ("v2", "v1 body", "v1")])
    def test_x402_disabled_names_the_protocol_that_pays(self, requests_mock, protocol, shape, needed):
        """With a protocol the 402 does not offer, --x402 alone would be refused (#249, round 2)."""
        error = self._disabled_error(requests_mock, shape, protocol=protocol)
        assert str(error).count(f"--x402-protocol {needed} (or auto)") == 1
        assert error.protocol_hint == f"--x402-protocol {needed} (or auto)"
        # Review round 3: one "with", no stray "flag" (#249); the setting that pays
        # it is named in the real-money line, after --free (#254)
        assert (f"Use --free for the free tier. Paying with --x402 --x402-protocol {needed} "
                "(or auto) instead spends USDC; on Base mainnet that is real money.") in str(error)
        assert "flag" not in str(error) and "with --x402 with" not in str(error)
        assert "amounts: ['50000']" in str(error)

    def test_x402_disabled_coded_402_names_the_protocol_that_pays(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={
            **V1_402, "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "message": "Used up."})
        from swarm_provenance_uploader.exceptions import PaymentRequiredError
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False, x402_protocol="v2").purchase_stamp()
        assert str(exc.value).count("--x402-protocol v1 (or auto)") == 1
        assert ("Paying with --x402 --x402-protocol v1 (or auto) instead spends USDC; "
                "on Base mainnet that is real money." in str(exc.value))
        assert "--free" not in str(exc.value).replace("with --free, without --usePool", "")

    @pytest.mark.parametrize("reason, shown", [
        ("pool spent", "pool spent. Instead:"),
        ("Used up.", "Used up. Instead:"),
        ("Really?", "Really? Instead:"),
        ("Stop!", "Stop! Instead:"),
    ])
    def test_x402_disabled_coded_reason_ends_with_a_full_stop(self, requests_mock, reason, shown):
        """Review round 3: a full stop between the gateway's reason and the hint, never two."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={
            **V1_402, "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "message": reason})
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False).purchase_stamp()
        assert shown in str(exc.value)
        assert ".." not in str(exc.value)

    @pytest.mark.parametrize("protocol, shape", [("auto", "v2 only"), ("v1", "dual"), ("v2", "dual"),
                                                 ("v1", "v1 body")])
    def test_x402_disabled_without_a_mismatch_names_no_protocol(self, requests_mock, protocol, shape):
        error = self._disabled_error(requests_mock, shape, protocol=protocol)
        assert "--x402-protocol" not in str(error)
        assert getattr(error, "protocol_hint", None) is None

    def test_x402_disabled_protocol_falls_back_to_the_env(self, requests_mock, monkeypatch):
        monkeypatch.setenv("X402_PROTOCOL", "v1")
        error = self._disabled_error(requests_mock, "dual")
        assert error.payment_options == V1_402["accepts"]

    def test_x402_disabled_plain_v2_only_starts_with_payment_required(self, requests_mock):
        """One prefix, and no v2 advice: with x402 off this client pays v2 too (#248, #249)."""
        error = self._disabled_error(requests_mock, "v2 only")
        assert str(error).startswith("Payment required (amounts: ['50000']). ")
        assert str(error).count("Payment required") == 1
        assert "pays with x402 v2" not in str(error)

    def test_x402_disabled_v2_only_says_enable_x402(self, requests_mock):
        """With x402 off nothing is paid, and this client can pay v2: --x402 or --free (#249)."""
        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError

        error = self._disabled_error(requests_mock, "v2 only")
        assert not isinstance(error, X402VersionUnsupportedError)
        assert str(error) == ("Payment required (amounts: ['50000']). "
                              "Use --free for the free tier. Paying with --x402 instead spends USDC; on Base mainnet "
                              "that is real money.")
        assert len(error.payment_options) == 1

    def test_x402_disabled_header_only_with_a_non_json_body(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, text="Payment Required",
                           headers={"PAYMENT-REQUIRED": _payment_required_header()})
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False).purchase_stamp()
        assert "amounts: ['50000']" in str(exc.value)

    def test_x402_disabled_hostile_header_is_not_shown(self, requests_mock):
        """A header that is not usable is ignored; the body's offer is shown."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        hostile = _payment_required_header({**V2_PAYMENT_REQUIRED, "x402Version": 1,
                                            "error": "\x1b[2Kevil"})
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json=V1_402,
                           headers={"PAYMENT-REQUIRED": hostile})
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False).purchase_stamp()
        assert "amounts: ['50000']" in str(exc.value)
        assert hostile not in str(exc.value) and "evil" not in str(exc.value)

    def test_x402_disabled_v2_body_copy_without_header(self, requests_mock):
        """A v2 body that does not parse strictly still shows its `amount`."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={
            "x402Version": 2, "accepts": [{"scheme": "exact", "network": "eip155:84532",
                                           "amount": "50000"}]})
        with pytest.raises(PaymentRequiredError) as exc:
            GatewayClient(base_url=GW, x402_enabled=False).purchase_stamp()
        assert "amounts: ['50000']" in str(exc.value)

    @pytest.mark.parametrize("shape", ["v1 body", "dual"])
    def test_prompt_shows_the_same_price(self, requests_mock, shape):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        seen = []

        def callback(amount_usd, description, option=None):
            seen.append((amount_usd, description, option))
            return False

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, **SHAPES[shape])
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_payment_callback=callback)
        x402 = _parsing_x402_client()
        x402.protocol = "v1"
        client._x402_client = x402

        with pytest.raises(PaymentRequiredError, match="declined"):
            client.purchase_stamp()

        [(amount_usd, description, option)] = seen
        assert amount_usd == "$0.050000"
        assert option.maxAmountRequired == "50000"
        # With the protocol set to v1, the v1 offer is the one prompted for and signed.
        assert option.network == "base-sepolia"
        assert "Stamp purchase" in description
        x402.sign_payment.assert_not_called()

    def test_dual_402_signs_the_v1_offer(self, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **SHAPES["dual"]},
            {"status_code": 201, "json": {"batchID": DUMMY_STAMP}},
        ])
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
        x402 = _parsing_x402_client()
        x402.protocol = "v1"
        client._x402_client = x402

        assert client.purchase_stamp() == DUMMY_STAMP
        [call] = x402.sign_payment.call_args_list
        assert call.args[0].network == "base-sepolia"
        assert call.args[0].maxAmountRequired == "50000"
        assert "X-PAYMENT" in requests_mock.request_history[1].headers
        assert "PAYMENT-SIGNATURE" not in requests_mock.request_history[1].headers

    def test_v2_only_402_is_refused_before_signing(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        callback_calls = []
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, **SHAPES["v2 only"])
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True,
                               x402_payment_callback=lambda *a, **k: callback_calls.append(a) or True)
        x402 = _parsing_x402_client()
        x402.protocol = "v1"
        client._x402_client = x402

        with pytest.raises(PaymentRequiredError) as exc:
            client.purchase_stamp()

        assert "x402 v2" in str(exc.value)
        assert "Nothing was signed" in str(exc.value)
        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError
        assert isinstance(exc.value, X402VersionUnsupportedError)
        x402.sign_payment.assert_not_called()
        assert callback_calls == []
        assert len(requests_mock.request_history) == 1

    def test_header_only_402_with_non_json_body_is_parsed(self, requests_mock):
        """The body is not needed to read the offer, only to pay it with v1."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, text="Payment Required",
                           headers={"PAYMENT-REQUIRED": _payment_required_header()})
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
        x402 = _parsing_x402_client()
        x402.protocol = "v1"
        client._x402_client = x402

        with pytest.raises(PaymentRequiredError) as exc:
            client.purchase_stamp()
        assert "x402 v2" in str(exc.value)
        x402.sign_payment.assert_not_called()

    def test_non_json_body_without_header_keeps_its_error(self, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, text="Payment Required")
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
        client._x402_client = _parsing_x402_client()

        with pytest.raises(PaymentRequiredError, match="Invalid 402 response"):
            client.purchase_stamp()


# --- x402 v2: signing and sending (#249) ---

V2_TEST_KEY_TEXT = "swarm_provenance_CLI gateway v2 test key (#249), never funded"
V2_ONLY = SHAPES["v2 only"]
DUAL = SHAPES["dual"]


@pytest.fixture
def signing_x402():
    """A real X402Client with a key derived in the test; no RPC, no domain check."""
    pytest.importorskip("eth_account")
    pytest.importorskip("web3")
    from eth_utils import keccak
    from swarm_provenance_uploader.core import x402_client

    x402_client._eth_account = x402_client._web3 = None  # not a mock cached by another test

    def make(protocol="auto"):
        return x402_client.X402Client(private_key="0x" + keccak(text=V2_TEST_KEY_TEXT).hex(),
                                      network="base-sepolia", skip_domain_validation=True,
                                      protocol=protocol)
    return make


def _paid_client(signing_x402, protocol="auto", **kwargs):
    kwargs.setdefault("x402_auto_pay", True)
    client = GatewayClient(base_url=GW, x402_enabled=True, x402_protocol=protocol, **kwargs)
    client._x402_client = signing_x402(protocol)
    return client


def _paid_requests(requests_mock):
    return [r for r in requests_mock.request_history
            if "X-PAYMENT" in r.headers or "PAYMENT-SIGNATURE" in r.headers]


def _v2_receipt_header(obj):
    import base64
    import json

    return base64.b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode()


V2_RECEIPT = {"success": True, "transaction": TX_HASH, "network": "eip155:84532", "amount": "50000"}


class TestV2Payments:
    """GatewayClient pays x402 v2 with PAYMENT-SIGNATURE (#249)."""

    @pytest.mark.parametrize("shape", ["dual", "v2 only"])
    def test_auto_pays_v2_in_payment_signature(self, signing_x402, requests_mock, shape):
        import base64
        import json

        requests_mock.post(f"{GW}/api/v1/stamps/", [{"status_code": 402, **SHAPES[shape]}, CREATED])
        client = _paid_client(signing_x402)

        assert client.purchase_stamp() == DUMMY_STAMP
        [paid] = _paid_requests(requests_mock)
        assert "X-PAYMENT" not in paid.headers
        assert paid.headers["Idempotency-Key"]
        payment = json.loads(base64.b64decode(paid.headers["PAYMENT-SIGNATURE"]))
        assert payment["x402Version"] == 2
        assert payment["accepted"] == V2_PAYMENT_REQUIRED["accepts"][0]
        assert payment["resource"] == V2_PAYMENT_REQUIRED["resource"]

    def test_protocol_v1_pays_a_dual_402_in_x_payment(self, signing_x402, requests_mock):
        import base64
        import json

        requests_mock.post(f"{GW}/api/v1/stamps/", [{"status_code": 402, **DUAL}, CREATED])
        client = _paid_client(signing_x402, protocol="v1")

        assert client.purchase_stamp() == DUMMY_STAMP
        [paid] = _paid_requests(requests_mock)
        assert "PAYMENT-SIGNATURE" not in paid.headers
        payment = json.loads(base64.b64decode(paid.headers["X-PAYMENT"]))
        assert (payment["x402Version"], payment["network"]) == (1, "base-sepolia")

    @pytest.mark.parametrize("protocol, shape, says", [
        ("v1", "v2 only", "accepts only x402 v2"),
        ("v2", "v1 body", "accepts only x402 v1"),
    ])
    def test_wrong_version_is_refused_before_prompt_and_signing(self, signing_x402, requests_mock,
                                                                protocol, shape, says):
        from unittest.mock import patch
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        asked = []
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, **SHAPES[shape])
        client = _paid_client(signing_x402, protocol, x402_auto_pay=False,
                              x402_payment_callback=lambda *a, **k: asked.append(a) or True)
        with patch.object(client._x402_client, "sign_payment") as sign, \
                pytest.raises(PaymentRequiredError, match=says) as exc_info:
            client.purchase_stamp()
        assert "Nothing was signed" in str(exc_info.value)
        sign.assert_not_called()
        assert asked == []
        assert len(requests_mock.request_history) == 1

    def test_protocol_setting_reaches_the_x402_client(self, mocker):
        constructor = mocker.patch("swarm_provenance_uploader.core.x402_client.X402Client")
        GatewayClient(base_url=GW, x402_enabled=True, x402_protocol="v2")._get_x402_client()
        assert constructor.call_args.kwargs["protocol"] == "v2"

    def test_payment_response_gives_the_transaction(self, signing_x402, requests_mock):
        sent = []
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY},
            {**CREATED, "headers": {"PAYMENT-RESPONSE": _v2_receipt_header(V2_RECEIPT)}},
        ])
        client = _paid_client(signing_x402, x402_on_payment_sent=sent.append)

        assert client.purchase_stamp() == DUMMY_STAMP
        [payment] = sent
        assert payment["transaction"] == TX_HASH
        # v2 has no top-level network: the report reads accepted.network.
        assert payment["network"] == "eip155:84532"
        assert payment["amount"] == "50000"
        assert payment["valid_before"] and payment["nonce"].startswith("0x")

    def test_payment_response_is_read_before_x_payment_response(self, signing_x402, requests_mock):
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY},
            {**CREATED, "headers": {
                "PAYMENT-RESPONSE": _v2_receipt_header(V2_RECEIPT),
                "X-PAYMENT-RESPONSE": _v2_receipt_header({"success": False, "errorReason": "x"})}},
        ])
        assert _paid_client(signing_x402).purchase_stamp() == DUMMY_STAMP

    def test_failed_v2_receipt_is_an_unknown_outcome(self, signing_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY},
            {**CREATED, "headers": {"PAYMENT-RESPONSE": _v2_receipt_header(
                {"success": False, "errorReason": "invalid_signature", "transaction": "",
                 "network": "eip155:84532"})}},
        ])
        with pytest.raises(PaymentOutcomeUnknownError, match="invalid_signature") as exc_info:
            _paid_client(signing_x402).purchase_stamp()
        assert exc_info.value.network == "eip155:84532"

    @pytest.mark.parametrize("value", ["not base64!", "A" * 9000,
                                       _v2_receipt_header({"success": "false", "transaction": "", "network": "n"})])
    def test_unusable_payment_response_is_ignored_and_not_quoted(self, signing_x402, requests_mock,
                                                                 value, capsys):
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY},
            {**CREATED, "headers": {"PAYMENT-RESPONSE": value,
                                    "X-Payment-Transaction": TX_HASH}},
        ])
        sent = []
        client = _paid_client(signing_x402, x402_on_payment_sent=sent.append)
        assert client.purchase_stamp(verbose=True) == DUMMY_STAMP
        assert sent[0]["transaction"] == TX_HASH
        assert value not in capsys.readouterr().out

    def test_settled_not_delivered_is_reported_for_v2(self, signing_x402, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentSettledNotDeliveredError

        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY},
            {"status_code": 500, "json": {"code": "DELIVERY_FAILED_AFTER_PAYMENT",
                                          "message": "Contact the operator."},
             "headers": {"X-Payment-Transaction": TX_HASH, "X-Payment-Status": "settled_not_delivered"}},
        ])
        with pytest.raises(PaymentSettledNotDeliveredError) as exc_info:
            _paid_client(signing_x402).purchase_stamp()
        err = exc_info.value
        assert err.transaction == TX_HASH
        assert err.network == "eip155:84532"
        assert err.nonce and err.payer

    def test_retries_keep_v2_and_the_key(self, signing_x402, requests_mock, no_sleep):
        used = {"status_code": 402, **V2_ONLY, "json": {"detail": {
            "x402Version": 1, "error": "This payment authorization has already been used. Sign a new payment.",
            "accepts": V1_402["accepts"]}}}
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY}, _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), used, CREATED])
        client = _paid_client(signing_x402)

        assert client.purchase_stamp() == DUMMY_STAMP
        paid = _paid_requests(requests_mock)
        assert len(paid) == 3
        assert all("PAYMENT-SIGNATURE" in r.headers and "X-PAYMENT" not in r.headers for r in paid)
        assert len({r.headers["Idempotency-Key"] for r in paid}) == 1
        # The resend after IN_PROGRESS is the same authorization; "already been used" signs anew.
        signatures = [r.headers["PAYMENT-SIGNATURE"] for r in paid]
        assert signatures[0] == signatures[1] != signatures[2]

    def test_v1_retries_still_use_x_payment(self, signing_x402, requests_mock, no_sleep):
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **SHAPES["v1 body"]},
            _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), CREATED])
        client = _paid_client(signing_x402)

        assert client.purchase_stamp() == DUMMY_STAMP
        paid = _paid_requests(requests_mock)
        assert len(paid) == 2
        assert all("X-PAYMENT" in r.headers and "PAYMENT-SIGNATURE" not in r.headers for r in paid)


# swarm_connect app/x402/idempotency.py (main), the version_mismatch answer: a
# v2 retry of a key first paid with x402 v1, for both values of `accepted`.
_MISMATCH_HEAD = ("The first request with this Idempotency-Key was paid once, with x402 v1, and "
                  "its result is stored. This request uses x402 v2, so it is not answered with "
                  "that result. This payment was not charged. ")
GATEWAY_MISMATCH_MESSAGES = {
    True: _MISMATCH_HEAD + ("To get the result, retry with the same key and a newly signed x402 "
                            "v1 payment in the X-PAYMENT header."),
    False: _MISMATCH_HEAD + ("This gateway no longer accepts x402 v1 payments, so the stored "
                             "result cannot be fetched with this key. Do not pay again for it: "
                             "look the result up through the resource itself, or contact the "
                             "operator."),
}


class TestIdempotencyVersionMismatch:
    """409 IDEMPOTENCY_KEY_VERSION_MISMATCH: the first run paid with the other version (#249)."""

    def _mismatch(self, **detail):
        body = {"code": "IDEMPOTENCY_KEY_VERSION_MISMATCH",
                "message": ("The first request with this Idempotency-Key was paid once, with x402 "
                            "v1, and its result is stored. This payment was not charged."),
                **detail}
        return {"status_code": 409, "json": {"detail": body}}

    def _run(self, signing_x402, requests_mock, answer):
        from swarm_provenance_uploader.exceptions import IdempotencyKeyError

        requests_mock.post(f"{GW}/api/v1/stamps/", [{"status_code": 402, **V2_ONLY}, answer, CREATED])
        client = _paid_client(signing_x402, idempotency_key="retry-123")
        with pytest.raises(IdempotencyKeyError) as exc_info:
            client.purchase_stamp()
        assert len(_paid_requests(requests_mock)) == 1  # no retry
        return exc_info.value

    def test_shows_the_gateway_message_and_the_protocol_hint(self, signing_x402, requests_mock):
        err = self._run(signing_x402, requests_mock, self._mismatch(
            original_x402_version=1, original_x402_version_accepted=True))
        message = str(err)
        assert err.code == "IDEMPOTENCY_KEY_VERSION_MISMATCH"
        assert err.idempotency_key == "retry-123"
        assert "paid once, with x402 v1, and its result is stored" in message
        assert "--x402-protocol v1" in message and "X402_PROTOCOL=v1" in message
        assert "same --idempotency-key" in message
        # The gateway's message already says it; the client does not repeat it
        assert message.count("not charged") == 1

    def test_says_not_charged_when_the_gateway_does_not(self, signing_x402, requests_mock):
        answer = {"status_code": 409, "json": {"detail": {
            "code": "IDEMPOTENCY_KEY_VERSION_MISMATCH", "message": "Paid with x402 v1.",
            "original_x402_version": 1}}}
        err = self._run(signing_x402, requests_mock, answer)
        assert str(err).count("not charged") == 1

    def test_original_version_no_longer_accepted(self, signing_x402, requests_mock):
        err = self._run(signing_x402, requests_mock, self._mismatch(
            original_x402_version=1, original_x402_version_accepted=False))
        assert "--x402-protocol" not in str(err)  # it cannot fetch the result

    @pytest.mark.parametrize("accepted", [True, False])
    def test_real_gateway_message_gives_each_advice_once(self, signing_x402, requests_mock, accepted):
        """Review round 2: the gateway's own advice is not repeated by the client."""
        answer = {"status_code": 409, "json": {"detail": {
            "code": "IDEMPOTENCY_KEY_VERSION_MISMATCH", "message": GATEWAY_MISMATCH_MESSAGES[accepted],
            "original_x402_version": 1, "original_x402_version_accepted": accepted}}}
        message = str(self._run(signing_x402, requests_mock, answer))
        assert GATEWAY_MISMATCH_MESSAGES[accepted] in message
        assert message.count("not charged") == 1
        assert message.lower().count("do not pay again") == (0 if accepted else 1)
        assert message.lower().count("repeat the command") == 0
        if accepted:
            assert message.count("retry with the same key") == 1
            assert message.count("--x402-protocol") == 1
            assert message.endswith("Use --x402-protocol v1 (or X402_PROTOCOL=v1) with the same "
                                    "--idempotency-key.")
        else:
            assert "--x402-protocol" not in message
            assert message.count("no longer accepts x402 v1") == 1

    @pytest.mark.parametrize("original", [None, "1", 3, True, [1]])
    def test_unknown_original_version_gives_a_general_hint(self, signing_x402, requests_mock, original):
        detail = {} if original is None else {"original_x402_version": original}
        err = self._run(signing_x402, requests_mock, self._mismatch(**detail))
        assert "--x402-protocol v1 or v2" in str(err)

    def test_gateway_message_is_cleaned(self, signing_x402, requests_mock):
        answer = {"status_code": 409, "json": {"detail": {
            "code": "IDEMPOTENCY_KEY_VERSION_MISMATCH", "message": "first\x1b[2K paid\nwith v1",
            "original_x402_version": 1}}}
        err = self._run(signing_x402, requests_mock, answer)
        assert "\x1b" not in str(err) and "\n" not in str(err)
        assert "first" in str(err)


class TestGatewayX402Versions:
    """get_x402_versions() reads x402.versions from the health check (#249)."""

    @pytest.mark.parametrize("x402, versions", [
        ({"enabled": True, "versions": [1]}, [1]),
        ({"enabled": True, "versions": [1, 2]}, [1, 2]),
        ({"enabled": True, "versions": [2]}, [2]),
        ({"enabled": True, "versions": [2, 1, 2]}, [1, 2]),
        ({"enabled": True, "versions": [1, 3, "2"]}, [1]),
        ({"enabled": False}, []),
        (None, []),
        ({"enabled": True}, None),
        ({"enabled": True, "versions": "1,2"}, None),
        ({"enabled": True, "versions": [True, 1.0, "\x1b[2K"]}, None),
        ({"enabled": True, "versions": []}, None),
        ("yes", None),
    ])
    def test_versions(self, requests_mock, x402, versions):
        body = {"status": "ok"} if x402 is None else {"status": "ok", "x402": x402}
        requests_mock.get(f"{GW}/", json=body)
        assert GatewayClient(base_url=GW).get_x402_versions() == versions

    @pytest.mark.parametrize("answer", [
        {"status_code": 500, "json": {"x402": {"versions": [1]}}},
        {"status_code": 200, "text": "not json"},
        {"status_code": 200, "json": [1, 2]},
        {"exc": requests.exceptions.ConnectionError},
    ])
    def test_unreadable_is_none(self, requests_mock, answer):
        requests_mock.get(f"{GW}/", **answer)
        assert GatewayClient(base_url=GW).get_x402_versions() is None


class TestPaymentRequiredV2PaidPath:
    """With x402 on, a refusal keeps the gateway's code, reason and reset time (#248).

    The protocol is set to v1, the setting that refuses a v2-only 402 (#249)."""

    RESETS_AT = "2026-11-30T00:00:00Z"

    def _refused(self, requests_mock, body, free_tier=False, header=V2_PAYMENT_REQUIRED):
        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json=body,
                           headers={"PAYMENT-REQUIRED": _payment_required_header(header)})
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True, free_tier=free_tier)
        x402 = _parsing_x402_client()
        x402.protocol = "v1"
        client._x402_client = x402
        with pytest.raises(X402VersionUnsupportedError) as exc:
            client.purchase_stamp()
        x402.sign_payment.assert_not_called()
        assert (exc.value.offered_version, exc.value.protocol) == (2, "v1")
        return exc.value

    def test_coded_v2_only_keeps_code_reason_and_reset(self, requests_mock):
        error = self._refused(requests_mock, {
            "x402Version": 2, "accepts": [], "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED",
            "message": "The daily free allowance has been used up.", "resets_at": self.RESETS_AT})

        assert error.code == "DAILY_STAMP_ALLOWANCE_EXHAUSTED"
        assert error.gateway_message == "The daily free allowance has been used up."
        assert error.resets_at == self.RESETS_AT
        assert error.free_tier_helps is False
        assert "DAILY_STAMP_ALLOWANCE_EXHAUSTED" in str(error)
        assert "--free" not in str(error)
        assert "Nothing was signed" in str(error)
        assert len(error.payment_options) == 1
        # The refusal names the protocol setting once; the real-money warning
        # follows without naming it again. A testnet offer: the general wording (#254)
        assert str(error).count("--x402-protocol") == 1
        warning = "Paying with x402 v2 spends USDC; on Base mainnet that is real money."
        assert str(error).count(warning) == 1
        # Right after the protocol advice, before the wait alternative (#254)
        assert str(error).index(warning) < str(error).index("wait until the allowance resets")
        assert "Paying with --x402" not in str(error)

    def test_mainnet_v2_offer_gets_the_mainnet_wording(self, requests_mock):
        """#254: an eip155:8453 offer in the refused 402 is Base mainnet, real USDC."""
        offer = {**V2_PAYMENT_REQUIRED["accepts"][0], "network": "eip155:8453"}
        error = self._refused(requests_mock, {"x402Version": 2, "accepts": []},
                              header={**V2_PAYMENT_REQUIRED, "accepts": [offer]})
        assert str(error).count("--x402-protocol") == 1
        assert str(error).count("Paying with x402 v2 spends real USDC on Base mainnet.") == 1
        assert "Paying that way" not in str(error)

    @pytest.mark.parametrize("free_tier", [False, True])
    def test_warning_never_follows_the_free_or_wait_alternative(self, requests_mock, free_tier):
        """#254 final review: the warning names the x402 version and comes right after the
        protocol advice, so it cannot read as the cost of --free or of waiting."""
        offer = {**V2_PAYMENT_REQUIRED["accepts"][0], "network": "eip155:8453"}
        error = self._refused(requests_mock, {"x402Version": 2, "accepts": [],
                                              "resets_at": self.RESETS_AT},
                              free_tier=free_tier, header={**V2_PAYMENT_REQUIRED, "accepts": [offer]})
        text = str(error)
        warning = "Paying with x402 v2 spends real USDC on Base mainnet."
        assert text.count(warning) == 1
        assert text.count("--x402-protocol") == 1
        assert f"wait until the allowance resets at {self.RESETS_AT}" in text
        assert ("use --free for the free tier" in text) is (not free_tier)
        assert text.index(warning) < text.index(" Or ")
        assert not text.endswith(warning)
        assert "free tier. Paying" not in text and "Z. Paying" not in text

    def test_mainnet_v1_offer_refused_by_protocol_v2_gets_the_mainnet_wording(self, requests_mock):
        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError

        offer = {**V1_402["accepts"][0], "network": "base"}
        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={**V1_402, "accepts": [offer]})
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
        x402 = _parsing_x402_client()
        x402.protocol = "v2"
        client._x402_client = x402
        with pytest.raises(X402VersionUnsupportedError) as exc:
            client.purchase_stamp()
        x402.sign_payment.assert_not_called()
        assert (exc.value.offered_version, exc.value.protocol) == (1, "v2")
        assert str(exc.value).count("--x402-protocol") == 1
        assert str(exc.value).count("Paying with x402 v1 spends real USDC on Base mainnet.") == 1

    def test_reset_time_under_detail_is_read_and_cleaned(self, requests_mock):
        detail = {"x402Version": 2, "accepts": [], "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED",
                  "message": "Used up.", "resets_at": self.RESETS_AT + "\x1b[8m"}
        error = self._refused(requests_mock, {"detail": detail})
        # The same cleaning as with x402 off: control characters become spaces
        assert error.resets_at.startswith(self.RESETS_AT)
        assert "\x1b" not in error.resets_at and "\x1b" not in str(error)

    def test_free_tier_request_is_not_told_to_use_free(self, requests_mock):
        error = self._refused(requests_mock, {"x402Version": 2, "accepts": [], "code": "HTTP_402",
                                              "message": "Free tier is not available."},
                              free_tier=True)
        assert error.free_tier_used is True
        assert error.free_tier_helps is False
        assert "--free" not in str(error)

    def test_plain_v2_only_still_offers_free(self, requests_mock):
        error = self._refused(requests_mock, {"x402Version": 2, "accepts": [], "code": "HTTP_402",
                                              "message": "Payment required"})
        assert error.code is None
        assert error.free_tier_helps is True
        assert "--free" in str(error)
        assert "Nothing was signed" in str(error)

    def test_v1_only_with_protocol_v2_keeps_the_code(self, requests_mock):
        """The other direction (#249): a v1-only 402 refused by the v2 setting."""
        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError

        requests_mock.post(f"{GW}/api/v1/stamps/", status_code=402, json={
            **V1_402, "code": "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "message": "Used up.",
            "resets_at": self.RESETS_AT})
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
        x402 = _parsing_x402_client()
        x402.protocol = "v2"
        client._x402_client = x402
        with pytest.raises(X402VersionUnsupportedError) as exc:
            client.purchase_stamp()
        error = exc.value
        assert (error.offered_version, error.protocol) == (1, "v2")
        assert (error.code, error.gateway_message, error.resets_at) == (
            "DAILY_STAMP_ALLOWANCE_EXHAUSTED", "Used up.", self.RESETS_AT)
        assert "accepts only x402 v1" in str(error)
        assert "--free" not in str(error)
        x402.sign_payment.assert_not_called()


class TestVerboseReceiptIsCleaned:
    """The verbose receipt line prints the cleaned transaction (#249, review round 1)."""

    def test_escape_in_payment_response_is_not_printed(self, signing_x402, requests_mock, capsys):
        receipt = {"success": True, "transaction": "0x" + "ab" * 32 + "\x1b[2Kevil",
                   "network": "eip155:84532"}
        requests_mock.post(f"{GW}/api/v1/stamps/", [
            {"status_code": 402, **V2_ONLY},
            {**CREATED, "headers": {"PAYMENT-RESPONSE": _v2_receipt_header(receipt)}},
        ])
        assert _paid_client(signing_x402).purchase_stamp(verbose=True) == DUMMY_STAMP
        out = capsys.readouterr().out
        assert "DEBUG: Payment successful" in out
        assert "\x1b" not in out



# --- The mainnet auto-pay cap with x402 v2 offers (#257 with #249) ---

MAINNET_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PRODUCTION_GW = "https://provenance-gateway.datafund.io"
V2_MAINNET_PAYMENT_REQUIRED = {
    **V2_PAYMENT_REQUIRED,
    "accepts": [{**V2_PAYMENT_REQUIRED["accepts"][0], "network": "eip155:8453", "asset": MAINNET_USDC,
                 "extra": {"name": "USD Coin", "version": "2"}}],
}
V2_MAINNET_ONLY = dict(json={**V2_MAINNET_PAYMENT_REQUIRED, "code": "HTTP_402", "message": "Payment required"},
                       headers={"PAYMENT-REQUIRED": _payment_required_header(V2_MAINNET_PAYMENT_REQUIRED)})


class TestMainnetCapWithV2Offers:
    """Auto-pay of a v2 offer on eip155:8453 needs an explicit limit above 0, like a v1
    offer on base: refused before anything is signed (#257, #249)."""

    @pytest.fixture
    def mainnet_x402(self):
        """A real X402Client on base with a test key; signing is recorded."""
        pytest.importorskip("eth_account")
        pytest.importorskip("web3")
        from unittest.mock import patch
        from eth_utils import keccak
        from swarm_provenance_uploader.core import x402_client

        x402_client._eth_account = x402_client._web3 = None
        client = x402_client.X402Client(private_key="0x" + keccak(text=V2_TEST_KEY_TEXT).hex(),
                                        network="base", skip_domain_validation=True)
        with patch.object(client, "sign_payment", wraps=client.sign_payment) as sign:
            yield client, sign

    def _purchase(self, requests_mock, x402, base_url=GW, shape=V2_MAINNET_ONLY, **kwargs):
        requests_mock.post(f"{base_url}/api/v1/stamps/", [{"status_code": 402, **shape}, CREATED])
        client = GatewayClient(base_url=base_url, x402_enabled=True, x402_auto_pay=True, **kwargs)
        client._x402_client = x402
        return client.purchase_stamp()

    @pytest.mark.parametrize("network_setting", [{"x402_network": "base"}, {"x402_network": "eip155:8453"}, {}])
    def test_v2_mainnet_offer_refused_without_an_explicit_limit(self, requests_mock, mainnet_x402,
                                                                network_setting):
        """With no network set, the production gateway's network (base) is followed (#257)."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        x402, sign = mainnet_x402
        base_url = PRODUCTION_GW if not network_setting else GW
        with pytest.raises(PaymentRequiredError) as exc_info:
            self._purchase(requests_mock, x402, base_url=base_url, **network_setting)
        message = str(exc_info.value)
        assert "--max-pay or X402_MAX_AUTO_PAY_USD" in message
        assert "Nothing was signed" in message
        sign.assert_not_called()
        assert len(requests_mock.request_history) == 1
        assert _paid_requests(requests_mock) == []

    def test_refused_also_with_a_prompt_callback(self, requests_mock, mainnet_x402):
        from unittest.mock import MagicMock
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        x402, sign = mainnet_x402
        callback = MagicMock(return_value=True)
        with pytest.raises(PaymentRequiredError, match="X402_MAX_AUTO_PAY_USD"):
            self._purchase(requests_mock, x402, x402_network="base", x402_payment_callback=callback)
        callback.assert_not_called()
        sign.assert_not_called()

    def test_dual_402_on_mainnet_refused_too(self, requests_mock, mainnet_x402):
        """A dual 402 pays the v2 offer with auto; the cap applies before it is signed."""
        from swarm_provenance_uploader.exceptions import PaymentRequiredError

        v1_mainnet = {**V1_402, "accepts": [{**V1_402["accepts"][0], "network": "base", "asset": MAINNET_USDC,
                                             "extra": {"name": "USD Coin", "version": "2"}}]}
        shape = dict(json=v1_mainnet,
                     headers={"PAYMENT-REQUIRED": _payment_required_header(V2_MAINNET_PAYMENT_REQUIRED)})
        x402, sign = mainnet_x402
        with pytest.raises(PaymentRequiredError, match="X402_MAX_AUTO_PAY_USD"):
            self._purchase(requests_mock, x402, shape=shape, x402_network="base")
        sign.assert_not_called()

    def test_explicit_limit_signs_the_v2_offer(self, requests_mock, mainnet_x402):
        """The control: with a limit set, the same offer is signed with x402 v2."""
        import base64
        import json

        x402, sign = mainnet_x402
        assert self._purchase(requests_mock, x402, x402_network="base",
                              x402_max_auto_pay_usd="0.10") == DUMMY_STAMP
        sign.assert_called_once()
        [paid] = _paid_requests(requests_mock)
        payment = json.loads(base64.b64decode(paid.headers["PAYMENT-SIGNATURE"]))
        assert payment["accepted"]["network"] == "eip155:8453"


# --- Redirects are not followed on a payable route (#265) ---

REDIRECT_HOST = "https://elsewhere.example"
from requests_mock import ANY as requests_mock_ANY  # every method


def _v2_signed_header():
    """A PAYMENT-SIGNATURE header shaped like X402Client.sign_payment's v2 output."""
    import base64
    import json

    payload = {
        "x402Version": 2,
        "accepted": {"scheme": "exact", "network": "eip155:84532", "amount": "50000", "payTo": PAY_TO},
        "payload": {
            "signature": "0x" + "ee" * 65,
            "authorization": {
                "from": PAYER, "to": PAY_TO, "value": "50000",
                "validAfter": "0", "validBefore": "9999999999", "nonce": NONCE,
            },
        },
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


def _v2_option():
    option = _option()
    option._x402_version = 2
    return option


def _redirect(status, path="/api/v1/stamps/"):
    return {"status_code": status, "headers": {"Location": f"{REDIRECT_HOST}{path}"}}


def _signed_requests(requests_mock):
    return [r for r in requests_mock.request_history
            if "X-PAYMENT" in r.headers or "PAYMENT-SIGNATURE" in r.headers]


def _hosts(requests_mock):
    from urllib.parse import urlparse

    return {urlparse(r.url).hostname for r in requests_mock.request_history}


class TestPaidRequestRedirectNotFollowed:
    """A 3xx answer to a signed request is not followed: the outcome is unknown (#265)."""

    @pytest.fixture(params=["v1", "v2"])
    def version_client(self, request):
        from unittest.mock import patch

        header, option, name = ((_signed_header(), None, "X-PAYMENT") if request.param == "v1"
                                else (_v2_signed_header(), _v2_option(), "PAYMENT-SIGNATURE"))
        client = GatewayClient(base_url=GW, x402_enabled=True, x402_auto_pay=True)
        with patch.object(client, "_approve_payment", return_value=(header, "$0.050000", option)):
            yield client, name

    @pytest.mark.parametrize("status", [302, 307])
    def test_paid_redirect_is_outcome_unknown_and_not_followed(self, version_client, requests_mock, status):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        client, header_name = version_client
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, _redirect(status)])
        target = requests_mock.register_uri(requests_mock_ANY, f"{REDIRECT_HOST}/api/v1/stamps/", json={"batchID": DUMMY_STAMP})

        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            client.purchase_stamp()

        assert not target.called                      # no request to the redirect target
        assert _hosts(requests_mock) == {"test.gateway.io"}
        [paid] = _signed_requests(requests_mock)
        assert header_name in paid.headers
        assert paid.url.startswith(GW)
        err = exc_info.value
        assert err.status_code == status
        assert f"HTTP {status}" in str(err)
        assert "not followed" in str(err)
        assert "may have been taken" in str(err)
        assert not err.settled
        assert err.nonce == NONCE and err.payer == PAYER and err.pay_to == PAY_TO
        assert err.idempotency_key == paid.headers["Idempotency-Key"]

    def test_location_is_redacted(self, paying_client, requests_mock):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        location = f"{REDIRECT_HOST}/secret-path/x?token=s3cr3t"
        requests_mock.post(f"{GW}/api/v1/stamps/", [PAYMENT_REQUIRED, {"status_code": 307, "headers": {"Location": location}}])
        with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
            paying_client.purchase_stamp()
        text = str(exc_info.value)
        assert "elsewhere.example" in text
        assert "secret-path" not in text and "s3cr3t" not in text

    @pytest.mark.parametrize("call", ["upload", "extend", "pool"])
    def test_every_paid_route_refuses_the_redirect(self, paying_client, requests_mock, call):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        target = requests_mock.register_uri(requests_mock_ANY, requests_mock_any_host(REDIRECT_HOST), json={})
        if call == "upload":
            requests_mock.post(f"{GW}/api/v1/data/", [PAYMENT_REQUIRED, _redirect(307, "/api/v1/data/")])
            run = lambda: paying_client.upload_data(b"x", DUMMY_STAMP)
        elif call == "extend":
            requests_mock.patch(f"{GW}/api/v1/stamps/{DUMMY_STAMP}/extend",
                                [PAYMENT_REQUIRED, _redirect(307, "/x")])
            run = lambda: paying_client.extend_stamp(DUMMY_STAMP, amount=1000)
        else:
            requests_mock.post(f"{GW}/api/v1/pool/acquire", [PAYMENT_REQUIRED, _redirect(307, "/x")])
            run = lambda: paying_client.acquire_stamp_from_pool(size="small")
        with pytest.raises(PaymentOutcomeUnknownError):
            run()
        assert not target.called

    def test_idempotency_retry_redirect_is_not_followed(self, idem_x402, requests_mock, no_sleep):
        """The resent authorization after IN_PROGRESS is not followed either."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/",
                           [PAYMENT_REQUIRED, _idem("IDEMPOTENCY_KEY_IN_PROGRESS"), _redirect(307)])
        target = requests_mock.register_uri(requests_mock_ANY, f"{REDIRECT_HOST}/api/v1/stamps/", json={})
        client, patcher = _client_with(idem_x402, x402_auto_pay=True)
        try:
            with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert not target.called
        sent = _sent_payments(requests_mock)
        assert len(sent) == 2 and len({key for key, _ in sent}) == 1
        assert exc_info.value.idempotency_key == sent[0][0]
        assert exc_info.value.status_code == 307
        assert exc_info.value.nonce == NONCES[0]

    def test_resigned_retry_redirect_is_not_followed(self, idem_x402, requests_mock, no_sleep):
        """A retry signed anew after a timeout is not followed; the timed-out attempt is reported."""
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", [
            PAYMENT_REQUIRED, _idem("IDEMPOTENCY_KEY_IN_PROGRESS"),
            {"exc": requests.exceptions.ReadTimeout}, _redirect(302),
        ])
        target = requests_mock.register_uri(requests_mock_ANY, f"{REDIRECT_HOST}/api/v1/stamps/", json={})
        client, patcher = _client_with(idem_x402, x402_auto_pay=True)
        try:
            with pytest.raises(PaymentOutcomeUnknownError) as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert not target.called
        sent = _sent_payments(requests_mock)
        assert len(sent) == 3 and sent[2][1] != sent[1][1]   # the last one was signed anew
        assert idem_x402.sign_payment.call_count == 2
        assert exc_info.value.nonce == NONCES[0]             # the attempt that may have been collected
        assert "HTTP 302" in str(exc_info.value)


def requests_mock_any_host(base):
    import re

    return re.compile(re.escape(base) + r"/.*")


class TestUnpaidRequestOnPayableRoute:
    """The first, unsigned request of a payable route is not redirected either (#265).

    Before #265 a redirected first request let another host answer with a 402
    naming its own payTo; the client signed that payment and the paid retry
    followed the same redirect to that host.
    """

    @pytest.mark.parametrize("status", [302, 307])
    def test_redirected_402_is_never_signed(self, mock_x402, requests_mock, status):
        from swarm_provenance_uploader.exceptions import PaymentOutcomeUnknownError

        requests_mock.post(f"{GW}/api/v1/stamps/", **_redirect(status))
        target = requests_mock.register_uri(
            requests_mock_ANY, f"{REDIRECT_HOST}/api/v1/stamps/",
            status_code=402, json={"accepts": [{"payTo": "0x" + "99" * 20}]})
        client, patcher = _client_with(mock_x402, x402_auto_pay=True)
        try:
            with pytest.raises(ConnectionError) as exc_info:
                client.purchase_stamp()
        finally:
            patcher.stop()
        assert not isinstance(exc_info.value, PaymentOutcomeUnknownError)  # nothing was signed
        assert not target.called
        mock_x402.sign_payment.assert_not_called()
        assert _signed_requests(requests_mock) == []
        assert f"HTTP {status}" in str(exc_info.value)
        assert "not followed" in str(exc_info.value)

    def test_free_tier_upload_redirect_is_not_followed(self, requests_mock):
        client = GatewayClient(base_url=GW, free_tier=True)
        requests_mock.post(f"{GW}/api/v1/data/", **_redirect(307, "/api/v1/data/"))
        target = requests_mock.register_uri(requests_mock_ANY, f"{REDIRECT_HOST}/api/v1/data/",
                                            json={"reference": DUMMY_SWARM_REF})
        with pytest.raises(ConnectionError, match="not followed"):
            client.upload_data(b"x", DUMMY_STAMP)
        assert not target.called

    def test_plain_get_still_follows_redirects(self, requests_mock):
        """Download is not a payable route: its redirects are followed as before."""
        client = GatewayClient(base_url=GW)
        requests_mock.get(f"{GW}/api/v1/data/{DUMMY_SWARM_REF}", status_code=302,
                          headers={"Location": f"{REDIRECT_HOST}/blob"})
        requests_mock.get(f"{REDIRECT_HOST}/blob", content=b"data")
        assert client.download_data(DUMMY_SWARM_REF) == b"data"

    def test_stamps_list_still_follows_redirects(self, requests_mock):
        client = GatewayClient(base_url=GW)
        requests_mock.get(f"{GW}/api/v1/stamps/", status_code=307,
                          headers={"Location": f"{REDIRECT_HOST}/api/v1/stamps/"})
        requests_mock.get(f"{REDIRECT_HOST}/api/v1/stamps/", json={"stamps": [], "total_count": 0})
        assert client.list_stamps().stamps == []
