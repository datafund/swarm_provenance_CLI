"""Tests for the x402 payment client module."""

import base64
import json
import os
import sys
from contextlib import contextmanager

import pytest
from unittest.mock import MagicMock, patch

from swarm_provenance_uploader.exceptions import (
    InsufficientBalanceError,
    PaymentRequiredError,
    X402ConfigurationError,
    X402NetworkError,
)
from swarm_provenance_uploader.models import (
    X402PaymentOption,
    X402PaymentRequirements,
)


# Test constants
DUMMY_PRIVATE_KEY = "0x" + "a" * 64  # 32 bytes hex
DUMMY_ADDRESS = "0x742d35Cc6634C0532925a3b844Bc9e7595f8fE00"
DUMMY_PAY_TO = "0x1234567890AbcdEF1234567890aBcDeF12345678"


# Sample 402 response
SAMPLE_402_RESPONSE = {
    "x402Version": 1,
    "accepts": [
        {
            "scheme": "exact",
            "network": "base-sepolia",
            "maxAmountRequired": "50000",  # $0.05 USDC
            "resource": "/api/v1/stamps/",
            "description": "Stamp purchase",
            "payTo": DUMMY_PAY_TO,
            "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
        }
    ],
}


@contextmanager
def _fresh_x402_deps_cache():
    """Clear x402_client's cached eth-account/web3 so this test's mocks are used.

    The module caches the lazily imported dependencies in globals. If it was
    imported outside a sys.modules patch, the cache would otherwise keep
    whatever mock an earlier test installed.
    """
    module = sys.modules.get("swarm_provenance_uploader.core.x402_client")
    if module is None:
        yield
        return
    saved = (module._eth_account, module._web3)
    module._eth_account = module._web3 = None
    try:
        yield
    finally:
        module._eth_account, module._web3 = saved


@pytest.fixture
def mock_eth_deps():
    """Mock eth-account and web3 dependencies."""
    with patch.dict(os.environ, {"X402_PRIVATE_KEY": DUMMY_PRIVATE_KEY}):
        # Mock eth_account
        mock_account = MagicMock()
        mock_account.address = DUMMY_ADDRESS
        mock_account.sign_message.return_value = MagicMock(
            signature=MagicMock(hex=lambda: "0x" + "b" * 130)
        )

        mock_account_class = MagicMock()
        mock_account_class.from_key.return_value = mock_account

        # Mock web3
        mock_web3_instance = MagicMock()
        mock_contract = MagicMock()
        mock_contract.functions.balanceOf.return_value.call.return_value = 10_000_000  # $10 USDC
        mock_web3_instance.eth.contract.return_value = mock_contract
        mock_web3_instance.to_checksum_address = lambda x: x

        mock_web3_class = MagicMock(return_value=mock_web3_instance)
        mock_web3_class.HTTPProvider = MagicMock()

        with patch.dict(
            "sys.modules",
            {
                "eth_account": MagicMock(Account=mock_account_class),
                "eth_account.messages": MagicMock(encode_typed_data=MagicMock(return_value=b"typed_data")),
                "web3": MagicMock(Web3=mock_web3_class),
            },
        ), _fresh_x402_deps_cache():
            yield {
                "account": mock_account,
                "account_class": mock_account_class,
                "web3_instance": mock_web3_instance,
                "web3_class": mock_web3_class,
                "contract": mock_contract,
            }


class TestX402ClientInit:
    """Tests for X402Client initialization."""

    def test_missing_private_key_raises_error(self, mock_eth_deps):
        """Tests that missing private key raises configuration error."""
        # Clear env vars and re-test
        with patch.dict(os.environ, {}, clear=True):
            from swarm_provenance_uploader.core.x402_client import X402Client

            with pytest.raises(X402ConfigurationError) as exc_info:
                X402Client()

            assert "private key not configured" in str(exc_info.value).lower()

    def test_unsupported_network_raises_error(self, mock_eth_deps):
        """Tests that unsupported network raises error."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        with pytest.raises(X402NetworkError) as exc_info:
            X402Client(network="ethereum-mainnet")

        assert "unsupported network" in str(exc_info.value).lower()

    def test_valid_init_with_env_key(self, mock_eth_deps):
        """Tests successful initialization with env var key."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)

        assert client.address == DUMMY_ADDRESS
        assert client.network == "base-sepolia"

    def test_valid_init_with_provided_key(self, mock_eth_deps):
        """Tests successful initialization with provided key."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(private_key=DUMMY_PRIVATE_KEY)

        assert client.address == DUMMY_ADDRESS

    def test_network_selection(self, mock_eth_deps):
        """Tests network can be specified."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base")

        assert client.network == "base"


class TestX402ClientParse402:
    """Tests for parsing 402 responses."""

    def test_parse_valid_402_response(self, mock_eth_deps):
        """Tests parsing a valid 402 response."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        requirements = client.parse_402_response(SAMPLE_402_RESPONSE)

        assert isinstance(requirements, X402PaymentRequirements)
        assert len(requirements.accepts) == 1
        assert requirements.accepts[0].network == "base-sepolia"
        assert requirements.accepts[0].maxAmountRequired == "50000"

    def test_parse_invalid_402_response(self, mock_eth_deps):
        """Tests parsing an invalid 402 response raises error."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)

        with pytest.raises(PaymentRequiredError):
            client.parse_402_response({"invalid": "data"})

    def test_parse_402_response_detail_wrapped(self, mock_eth_deps):
        """Tests parsing a 402 response wrapped in a detail object."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        wrapped_body = {"detail": SAMPLE_402_RESPONSE}
        client = X402Client(skip_domain_validation=True)
        requirements = client.parse_402_response(wrapped_body)

        assert isinstance(requirements, X402PaymentRequirements)
        assert len(requirements.accepts) == 1
        assert requirements.accepts[0].network == "base-sepolia"
        assert requirements.accepts[0].maxAmountRequired == "50000"

    def test_parse_402_response_flat_still_works(self, mock_eth_deps):
        """Tests that flat (non-wrapped) 402 format still works."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        requirements = client.parse_402_response(SAMPLE_402_RESPONSE)

        assert isinstance(requirements, X402PaymentRequirements)
        assert len(requirements.accepts) == 1
        assert requirements.accepts[0].scheme == "exact"


class TestX402ClientSelectPaymentOption:
    """Tests for selecting payment options."""

    def test_select_matching_network_option(self, mock_eth_deps):
        """Tests selecting an option matching configured network."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia")
        requirements = X402PaymentRequirements(
            accepts=[
                X402PaymentOption(
                    scheme="exact",
                    network="base-sepolia",
                    maxAmountRequired="50000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
                X402PaymentOption(
                    scheme="exact",
                    network="base",
                    maxAmountRequired="100000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
            ]
        )

        option = client.select_payment_option(requirements)

        assert option.network == "base-sepolia"
        assert option.maxAmountRequired == "50000"

    def test_no_matching_network_raises_error(self, mock_eth_deps):
        """Tests that no matching network raises error."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia")
        requirements = X402PaymentRequirements(
            accepts=[
                X402PaymentOption(
                    scheme="exact",
                    network="base",  # Different network
                    maxAmountRequired="50000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
            ]
        )

        with pytest.raises(X402NetworkError) as exc_info:
            client.select_payment_option(requirements)

        assert "base-sepolia" in str(exc_info.value)

    @staticmethod
    def _mismatch_message(client_network, gateway_network):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network=client_network)
        requirements = X402PaymentRequirements(accepts=[X402PaymentOption(
            scheme="exact", network=gateway_network, maxAmountRequired="50000",
            resource="/test", payTo=DUMMY_PAY_TO)])
        with pytest.raises(X402NetworkError) as exc_info:
            client.select_payment_option(requirements)
        return str(exc_info.value)

    @pytest.mark.parametrize("gateway_network", ["base", "eip155:8453"])
    def test_mainnet_gateway_mismatch_explains_both_ways_out(self, mock_eth_deps, gateway_network):
        """The default base-sepolia against production says how to pay or test (#250)."""
        message = self._mismatch_message("base-sepolia", gateway_network)

        assert message.startswith(
            f"No payment options for network 'base-sepolia'. Available: ['{gateway_network}']. This gateway")
        assert "real USDC on Base mainnet" in message
        assert "X402_NETWORK=base " in message
        # The copyable command keeps --x402; no second aside naming the option (#257 review)
        assert "swarm-prov-upload --x402 --x402-network base <command>" in message
        assert "(or the global option" not in message
        # --max-pay limits auto-pay only; without auto-pay the prompt is the check (#250 review)
        assert "check the amount in the payment prompt" in message
        assert "with auto-pay (--auto-pay or X402_AUTO_PAY=true), keep --max-pay small" in message
        assert "and keep --max-pay small" not in message  # the old prompt-mode wording
        assert "--gateway-url https://provenance-gateway.dev.datafund.io" in message
        assert "--free" in message

    @pytest.mark.parametrize("gateway_network", ["base-sepolia", "eip155:84532"])
    def test_testnet_gateway_mismatch_suggests_base_sepolia(self, mock_eth_deps, gateway_network):
        """A mainnet setting against staging says the gateway takes test USDC (#250)."""
        message = self._mismatch_message("base", gateway_network)

        assert f"Available: ['{gateway_network}']. This gateway takes test USDC on Base Sepolia" in message
        assert "X402_NETWORK=base-sepolia" in message
        assert "swarm-prov-upload --x402 --x402-network base-sepolia <command>" in message
        assert "(or the global option" not in message
        assert "real USDC" not in message

    @pytest.mark.parametrize("configured, available, expected", [
        ("eip155:84532", ["base"], "real USDC on Base mainnet"),
        ("eip155:8453", ["eip155:84532"], "test USDC on Base Sepolia"),
    ])
    def test_hint_normalizes_the_configured_network(self, configured, available, expected):
        """Called directly with a CAIP-2 id, the hint still matches (#250 review)."""
        from swarm_provenance_uploader.core.x402_client import _network_mismatch_hint

        assert expected in _network_mismatch_hint(configured, available)

    def test_unrelated_network_mismatch_names_the_supported_networks(self, mock_eth_deps):
        message = self._mismatch_message("base-sepolia", "polygon")

        # Not a bare "No payment options" (#257)
        assert message == ("No payment options for network 'base-sepolia'. Available: ['polygon']. "
                           "This client pays only on base-sepolia or base.")

    def test_prefers_exact_scheme(self, mock_eth_deps):
        """Tests that 'exact' scheme is preferred."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia")
        requirements = X402PaymentRequirements(
            accepts=[
                X402PaymentOption(
                    scheme="other",
                    network="base-sepolia",
                    maxAmountRequired="100000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
                X402PaymentOption(
                    scheme="exact",
                    network="base-sepolia",
                    maxAmountRequired="50000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
            ]
        )

        option = client.select_payment_option(requirements)

        assert option.scheme == "exact"


class TestX402ClientBalance:
    """Tests for balance checking."""

    def test_get_balance_success(self, mock_eth_deps):
        """Tests getting USDC balance."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        raw, usdc = client.get_usdc_balance()

        assert raw == 10_000_000  # Raw units
        assert usdc == 10.0  # USDC (6 decimals)

    def test_balance_sufficient(self, mock_eth_deps):
        """Tests balance check when sufficient."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        result = client.check_balance_sufficient("50000")  # $0.05

        assert result is True

    def test_balance_insufficient(self):
        """Tests balance check when insufficient."""
        with patch.dict(os.environ, {"X402_PRIVATE_KEY": DUMMY_PRIVATE_KEY}):
            # Mock eth_account
            mock_account = MagicMock()
            mock_account.address = DUMMY_ADDRESS

            mock_account_class = MagicMock()
            mock_account_class.from_key.return_value = mock_account

            # Mock web3 with low balance
            mock_web3_instance = MagicMock()
            mock_contract = MagicMock()
            mock_contract.functions.balanceOf.return_value.call.return_value = 10_000  # $0.01
            mock_web3_instance.eth.contract.return_value = mock_contract
            mock_web3_instance.to_checksum_address = lambda x: x

            mock_web3_class = MagicMock(return_value=mock_web3_instance)
            mock_web3_class.HTTPProvider = MagicMock()

            with patch.dict(
                "sys.modules",
                {
                    "eth_account": MagicMock(Account=mock_account_class),
                    "eth_account.messages": MagicMock(encode_typed_data=MagicMock(return_value=b"typed_data")),
                    "web3": MagicMock(Web3=mock_web3_class),
                },
            ), _fresh_x402_deps_cache():
                # Force reimport to get new mocks
                import importlib
                import swarm_provenance_uploader.core.x402_client as x402_module
                # Reset the lazy import globals
                x402_module._eth_account = None
                x402_module._web3 = None

                from swarm_provenance_uploader.core.x402_client import X402Client

                client = X402Client(skip_domain_validation=True)

                with pytest.raises(InsufficientBalanceError) as exc_info:
                    client.check_balance_sufficient("50000")  # $0.05

                assert exc_info.value.required == "50000"
                assert exc_info.value.available == "10000"


class TestX402ClientSignPayment:
    """Tests for payment signing."""

    def test_sign_payment_success(self, mock_eth_deps):
        """Tests signing a payment."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        option = X402PaymentOption(
            scheme="exact",
            network="base-sepolia",
            maxAmountRequired="50000",
            resource="/test",
            payTo=DUMMY_PAY_TO,
        )

        header = client.sign_payment(option)

        # Verify it's base64 encoded
        decoded = base64.b64decode(header)
        payload = json.loads(decoded)

        assert payload["x402Version"] == 1
        assert payload["scheme"] == "exact"
        assert payload["network"] == "base-sepolia"
        assert "signature" in payload["payload"]
        assert "authorization" in payload["payload"]


class TestX402ClientCreatePaymentHeader:
    """Tests for the main entry point."""

    def test_create_payment_header_success(self, mock_eth_deps):
        """Tests creating a complete payment header."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        header = client.create_payment_header(SAMPLE_402_RESPONSE)

        # Verify it's valid base64
        decoded = base64.b64decode(header)
        payload = json.loads(decoded)

        assert payload["x402Version"] == 1
        assert "payload" in payload

    def test_create_payment_header_with_balance_check(self, mock_eth_deps):
        """Tests payment header creation with balance check enabled."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        header = client.create_payment_header(
            SAMPLE_402_RESPONSE,
            check_balance=True,
        )

        assert header is not None

    def test_create_payment_header_insufficient_balance(self):
        """Tests payment header creation fails with insufficient balance."""
        with patch.dict(os.environ, {"X402_PRIVATE_KEY": DUMMY_PRIVATE_KEY}):
            # Mock eth_account
            mock_account = MagicMock()
            mock_account.address = DUMMY_ADDRESS

            mock_account_class = MagicMock()
            mock_account_class.from_key.return_value = mock_account

            # Mock web3 with low balance
            mock_web3_instance = MagicMock()
            mock_contract = MagicMock()
            mock_contract.functions.balanceOf.return_value.call.return_value = 10_000  # $0.01
            mock_web3_instance.eth.contract.return_value = mock_contract
            mock_web3_instance.to_checksum_address = lambda x: x

            mock_web3_class = MagicMock(return_value=mock_web3_instance)
            mock_web3_class.HTTPProvider = MagicMock()

            with patch.dict(
                "sys.modules",
                {
                    "eth_account": MagicMock(Account=mock_account_class),
                    "eth_account.messages": MagicMock(encode_typed_data=MagicMock(return_value=b"typed_data")),
                    "web3": MagicMock(Web3=mock_web3_class),
                },
            ), _fresh_x402_deps_cache():
                # Force reimport to get new mocks
                import swarm_provenance_uploader.core.x402_client as x402_module
                x402_module._eth_account = None
                x402_module._web3 = None

                from swarm_provenance_uploader.core.x402_client import X402Client

                client = X402Client(skip_domain_validation=True)

                with pytest.raises(InsufficientBalanceError):
                    client.create_payment_header(
                        SAMPLE_402_RESPONSE,
                        check_balance=True,
                    )


class TestX402ClientFormatting:
    """Tests for formatting utilities."""

    def test_format_amount_usd(self, mock_eth_deps):
        """Tests formatting amount as USD."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)

        assert client.format_amount_usd("50000") == "$0.050000"
        assert client.format_amount_usd("1000000") == "$1.000000"
        assert client.format_amount_usd("10000000") == "$10.000000"

    def test_format_amount_usd_zero(self, mock_eth_deps):
        """Tests formatting zero amount."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        assert client.format_amount_usd("0") == "$0.000000"

    def test_format_amount_usd_small(self, mock_eth_deps):
        """Tests formatting very small amounts."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        # Every smallest unit is shown: rounding to cents would hide the price (#128)
        assert client.format_amount_usd("1") == "$0.000001"
        assert client.format_amount_usd("100") == "$0.000100"
        assert client.format_amount_usd("4000") == "$0.004000"
        assert client.format_amount_usd("123456789") == "$123.456789"


class TestX402ClientCustomRPC:
    """Tests for custom RPC URL configuration."""

    def test_custom_rpc_url(self, mock_eth_deps):
        """Tests that custom RPC URL is used."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        custom_rpc = "https://custom.rpc.example.com"
        client = X402Client(rpc_url=custom_rpc)

        assert client._rpc_url == custom_rpc

    def test_default_rpc_for_base_sepolia(self, mock_eth_deps):
        """Tests default RPC for base-sepolia network."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia")
        assert client._rpc_url == "https://sepolia.base.org"

    def test_default_rpc_for_base_mainnet(self, mock_eth_deps):
        """Tests default RPC for base mainnet."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base")
        assert client._rpc_url == "https://mainnet.base.org"


class TestX402ClientNonce:
    """Tests for nonce generation."""

    def test_nonce_generation(self, mock_eth_deps):
        """Tests that nonces are generated as 32-byte values."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        nonce = client._generate_nonce()

        # Should be bytes
        assert isinstance(nonce, bytes)
        # Should be 32 bytes
        assert len(nonce) == 32

    def test_nonces_are_unique(self, mock_eth_deps):
        """Tests that each nonce is unique."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        nonces = [client._generate_nonce() for _ in range(10)]

        # All nonces should be unique
        assert len(set(nonces)) == 10


class TestX402ClientPrivateKeyFormat:
    """Tests for private key format handling."""

    def test_private_key_without_0x_prefix(self):
        """Tests that private key without 0x prefix is handled."""
        key_without_prefix = "a" * 64  # No 0x prefix

        with patch.dict(os.environ, {"X402_PRIVATE_KEY": key_without_prefix}):
            mock_account = MagicMock()
            mock_account.address = DUMMY_ADDRESS

            mock_account_class = MagicMock()
            mock_account_class.from_key.return_value = mock_account

            mock_web3_instance = MagicMock()
            mock_web3_class = MagicMock(return_value=mock_web3_instance)
            mock_web3_class.HTTPProvider = MagicMock()

            with patch.dict(
                "sys.modules",
                {
                    "eth_account": MagicMock(Account=mock_account_class),
                    "eth_account.messages": MagicMock(),
                    "web3": MagicMock(Web3=mock_web3_class),
                },
            ), _fresh_x402_deps_cache():
                import swarm_provenance_uploader.core.x402_client as x402_module
                x402_module._eth_account = None
                x402_module._web3 = None

                from swarm_provenance_uploader.core.x402_client import X402Client

                client = X402Client(skip_domain_validation=True)
                # Should have added 0x prefix internally
                assert client._private_key == "0x" + key_without_prefix


class TestX402ClientErrorHandling:
    """Tests for error handling edge cases."""

    def test_rpc_connection_failure(self):
        """Tests handling of RPC connection failures during balance check."""
        with patch.dict(os.environ, {"X402_PRIVATE_KEY": DUMMY_PRIVATE_KEY}):
            mock_account = MagicMock()
            mock_account.address = DUMMY_ADDRESS

            mock_account_class = MagicMock()
            mock_account_class.from_key.return_value = mock_account

            # Mock web3 to raise exception on balance check
            mock_web3_instance = MagicMock()
            mock_contract = MagicMock()
            mock_contract.functions.balanceOf.return_value.call.side_effect = Exception(
                "Connection refused"
            )
            mock_web3_instance.eth.contract.return_value = mock_contract
            mock_web3_instance.to_checksum_address = lambda x: x

            mock_web3_class = MagicMock(return_value=mock_web3_instance)
            mock_web3_class.HTTPProvider = MagicMock()

            with patch.dict(
                "sys.modules",
                {
                    "eth_account": MagicMock(Account=mock_account_class),
                    "eth_account.messages": MagicMock(),
                    "web3": MagicMock(Web3=mock_web3_class),
                },
            ), _fresh_x402_deps_cache():
                import swarm_provenance_uploader.core.x402_client as x402_module
                x402_module._eth_account = None
                x402_module._web3 = None

                from swarm_provenance_uploader.core.x402_client import X402Client

                client = X402Client(skip_domain_validation=True)

                with pytest.raises(X402ConfigurationError) as exc_info:
                    client.get_usdc_balance()

                assert "Failed to check USDC balance" in str(exc_info.value)

    def test_create_payment_header_without_balance_check(self, mock_eth_deps):
        """Tests creating payment header with balance check disabled."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        # Should not raise even if balance would be insufficient
        header = client.create_payment_header(
            SAMPLE_402_RESPONSE,
            check_balance=False,  # Skip balance check
        )

        assert header is not None


class TestX402ClientMultiplePaymentOptions:
    """Tests for handling multiple payment options."""

    def test_multiple_networks_same_scheme(self, mock_eth_deps):
        """Tests selecting from multiple networks with same scheme."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base")
        requirements = X402PaymentRequirements(
            accepts=[
                X402PaymentOption(
                    scheme="exact",
                    network="base-sepolia",
                    maxAmountRequired="50000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
                X402PaymentOption(
                    scheme="exact",
                    network="base",
                    maxAmountRequired="100000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
                X402PaymentOption(
                    scheme="exact",
                    network="ethereum",
                    maxAmountRequired="200000",
                    resource="/test",
                    payTo=DUMMY_PAY_TO,
                ),
            ]
        )

        option = client.select_payment_option(requirements)

        # Should select the base mainnet option
        assert option.network == "base"
        assert option.maxAmountRequired == "100000"

    def test_empty_accepts_array(self, mock_eth_deps):
        """Tests handling empty accepts array."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        requirements = X402PaymentRequirements(accepts=[])

        with pytest.raises(X402NetworkError):
            client.select_payment_option(requirements)


class TestCaip2NetworkNames:
    """CAIP-2 chain ids are accepted alongside x402 v1 network names (#143)."""

    @staticmethod
    def _option(network):
        return X402PaymentOption(
            scheme="exact", network=network, maxAmountRequired="50000",
            resource="/test", payTo=DUMMY_PAY_TO,
        )

    @pytest.mark.parametrize("name,expected", [
        ("eip155:84532", "base-sepolia"),
        ("eip155:8453", "base"),
        ("base-sepolia", "base-sepolia"),
        ("base", "base"),
        ("eip155:1", "eip155:1"),
    ])
    def test_normalize_network(self, name, expected):
        from swarm_provenance_uploader.core.x402_client import normalize_network

        assert normalize_network(name) == expected

    def test_client_accepts_caip2_name(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        assert X402Client(network="eip155:84532", skip_domain_validation=True).network == "base-sepolia"

    def test_caip2_option_matches_v1_configured_network(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia", skip_domain_validation=True)
        requirements = X402PaymentRequirements(
            accepts=[self._option("eip155:8453"), self._option("eip155:84532")])
        option = client.select_payment_option(requirements)
        assert option.network == "eip155:84532"
        assert client.refusal_reason(option) is None

    def test_unknown_caip2_network_is_refused(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia", skip_domain_validation=True)
        with pytest.raises(X402NetworkError):
            client.select_payment_option(X402PaymentRequirements(accepts=[self._option("eip155:1")]))

    def test_payload_repeats_the_option_network(self, mock_eth_deps):
        """The gateway matches the payload's network against the name it advertised."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia", skip_domain_validation=True)
        header = client.sign_payment(self._option("eip155:84532"))
        assert json.loads(base64.b64decode(header))["network"] == "eip155:84532"
        header = client.sign_payment(self._option("base-sepolia"))
        assert json.loads(base64.b64decode(header))["network"] == "base-sepolia"


# DOMAIN_SEPARATOR values read from the USDC contracts on 2026-10-07
# (eth_call DOMAIN_SEPARATOR(), name(), version() on each network).
RECORDED_DOMAIN_SEPARATORS = {
    "base": "0x02fa7265e7c5d81118673727957699e4d68f74cd74b7db77da710fe8a2c7834f",
    "base-sepolia": "0x71f17a3b2ff373b803d70a5a07c046c1a2bc8e89c09ef722fcb047abe94c9818",
}


@pytest.fixture
def real_eth_deps(monkeypatch):
    """Use the real web3/eth-account, not a cached mock from another test."""
    pytest.importorskip("web3")
    pytest.importorskip("eth_account")
    from swarm_provenance_uploader.core import x402_client

    monkeypatch.setattr(x402_client, "_eth_account", None)
    monkeypatch.setattr(x402_client, "_web3", None)
    return x402_client


def _web3_returning_separator(separator_hex):
    """A web3 stand-in whose USDC contract returns the given DOMAIN_SEPARATOR."""
    web3 = MagicMock()
    web3.to_checksum_address = lambda x: x
    web3.eth.contract.return_value.functions.DOMAIN_SEPARATOR.return_value.call.return_value = (
        bytes.fromhex(separator_hex[2:])
    )
    return web3


class TestUSDCDomainSeparators:
    """The configured EIP-712 domains must produce the on-chain DOMAIN_SEPARATOR."""

    def test_base_mainnet_domain_uses_usd_coin(self):
        from swarm_provenance_uploader.core.x402_client import USDC_PERMIT_DOMAIN

        assert USDC_PERMIT_DOMAIN["base"]["name"] == "USD Coin"
        assert USDC_PERMIT_DOMAIN["base"]["version"] == "2"
        assert USDC_PERMIT_DOMAIN["base-sepolia"]["name"] == "USDC"
        assert USDC_PERMIT_DOMAIN["base-sepolia"]["version"] == "2"

    @pytest.mark.parametrize("network", ["base", "base-sepolia"])
    def test_configured_domain_matches_recorded_separator(self, real_eth_deps, network):
        domain = real_eth_deps.USDC_PERMIT_DOMAIN[network]
        computed = real_eth_deps.compute_domain_separator(
            domain["name"], domain["version"], domain["chainId"], domain["verifyingContract"]
        )
        assert "0x" + bytes(computed).hex() == RECORDED_DOMAIN_SEPARATORS[network]

    @pytest.mark.parametrize("network", ["base", "base-sepolia"])
    def test_validate_domain_passes_against_recorded_separator(self, real_eth_deps, network):
        client = real_eth_deps.X402Client(private_key=DUMMY_PRIVATE_KEY, network=network)
        client._web3 = _web3_returning_separator(RECORDED_DOMAIN_SEPARATORS[network])

        assert client.validate_domain() is True

    def test_old_base_name_is_rejected(self, real_eth_deps):
        """'USDC' on Base mainnet is the bug from #126: it must not validate."""
        with pytest.raises(X402ConfigurationError, match="domain mismatch on base"):
            real_eth_deps.validate_domain_config(
                network="base",
                name="USDC",
                version="2",
                web3_instance=_web3_returning_separator(RECORDED_DOMAIN_SEPARATORS["base"]),
            )


class TestAdvertisedDomainCheck:
    """A 402 `extra` naming a different EIP-712 domain is refused before signing."""

    def _option(self, network, extra):
        return X402PaymentOption(
            scheme="exact",
            network=network,
            maxAmountRequired="50000",
            resource="/test",
            payTo=DUMMY_PAY_TO,
            extra=extra,
        )

    def test_mismatched_extra_name_refused(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base", skip_domain_validation=True)
        with pytest.raises(X402ConfigurationError, match="'USDC'.*'USD Coin'"):
            client.sign_payment(self._option("base", {"name": "USDC", "version": "2"}))
        mock_eth_deps["account"].sign_typed_data.assert_not_called()

    def test_mismatched_extra_version_refused(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        with pytest.raises(X402ConfigurationError, match="version"):
            client.sign_payment(self._option("base-sepolia", {"name": "USDC", "version": "1"}))

    def test_matching_or_absent_extra_signs(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base", skip_domain_validation=True)
        assert client.sign_payment(self._option("base", {"name": "USD Coin", "version": "2"}))
        assert client.sign_payment(self._option("base", None))

    @pytest.mark.parametrize("field", ["name", "version"])
    def test_advertised_value_is_escaped(self, mock_eth_deps, field):
        """The advertised value is gateway text: show it escaped, not raw (#151)."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base", skip_domain_validation=True)
        extra = {"name": "USD Coin", "version": "2"}
        extra[field] = "USD\x1b[2K\x1b[1ACoin\u202e"
        with pytest.raises(X402ConfigurationError) as exc_info:
            client.sign_payment(self._option("base", extra))
        text = str(exc_info.value)
        assert "\x1b" not in text and "\u202e" not in text
        assert "\\x1b[2K" in text

    def test_long_advertised_value_is_truncated(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base", skip_domain_validation=True)
        with pytest.raises(X402ConfigurationError) as exc_info:
            client.sign_payment(self._option("base", {"name": "N" * 5000, "version": "2"}))
        text = str(exc_info.value)
        assert "N" * 64 in text and "N" * 65 not in text
        assert len(text) < 400

    def test_numeric_extra_version_accepted(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base", skip_domain_validation=True)
        assert client.sign_payment(self._option("base", {"name": "USD Coin", "version": 2}))

    def test_advertised_mismatch_reported_before_rpc_validation(self, mock_eth_deps):
        """A mismatch must not be masked by the on-chain check (or its RPC failure)."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base")  # domain validation not skipped
        with patch.object(client, "validate_domain") as validate:
            with pytest.raises(X402ConfigurationError, match="Gateway advertises"):
                client.sign_payment(self._option("base", {"name": "USDC", "version": "2"}))
            validate.assert_not_called()


# --- Validating the 402 payment request before signing (#129) ---

USDC_SEPOLIA = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"


def _opt(**overrides):
    fields = dict(
        scheme="exact", network="base-sepolia", maxAmountRequired="50000",
        resource="/api/v1/stamps/", payTo=DUMMY_PAY_TO, asset=USDC_SEPOLIA,
    )
    fields.update(overrides)
    return X402PaymentOption(**fields)


class TestPaymentRequirementValidation:
    def _client(self, **kwargs):
        from swarm_provenance_uploader.core.x402_client import X402Client

        return X402Client(skip_domain_validation=True, **kwargs)

    def _refused(self, client, *options):
        from swarm_provenance_uploader.exceptions import PaymentRequirementsError

        with pytest.raises(PaymentRequirementsError) as exc_info:
            client.select_payment_option(X402PaymentRequirements(accepts=list(options)))
        return exc_info.value

    def test_valid_option_selected(self, mock_eth_deps):
        assert self._client().select_payment_option(X402PaymentRequirements(accepts=[_opt()])).payTo == DUMMY_PAY_TO

    def test_non_exact_scheme_refused(self, mock_eth_deps):
        err = self._refused(self._client(), _opt(scheme="upto"))
        assert "scheme 'upto'" in str(err)

    def test_exact_preferred_over_unsupported(self, mock_eth_deps):
        chosen = self._client().select_payment_option(
            X402PaymentRequirements(accepts=[_opt(scheme="upto", payTo="0x" + "1" * 40), _opt()])
        )
        assert chosen.scheme == "exact"
        assert chosen.payTo == DUMMY_PAY_TO

    def test_wrong_asset_refused(self, mock_eth_deps):
        err = self._refused(self._client(), _opt(asset="0x" + "9" * 40))
        assert "is not USDC on base-sepolia" in str(err)

    def test_asset_compared_case_insensitively(self, mock_eth_deps):
        assert self._client().select_payment_option(X402PaymentRequirements(accepts=[_opt(asset=USDC_SEPOLIA.lower())]))

    def test_absent_asset_accepted(self, mock_eth_deps):
        """No asset named: the signer only ever signs for its own USDC contract."""
        assert self._client().select_payment_option(X402PaymentRequirements(accepts=[_opt(asset=None)]))

    def test_mainnet_usdc_refused_on_sepolia(self, mock_eth_deps):
        self._refused(self._client(), _opt(asset="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"))

    @pytest.mark.parametrize("amount", ["-1", "1.5", "", "1e6", "0x10"])
    def test_malformed_amount_refused(self, mock_eth_deps, amount):
        self._refused(self._client(), _opt(maxAmountRequired=amount))

    @pytest.mark.parametrize("pay_to", ["", "0x123", "not-an-address", "0x" + "g" * 40])
    def test_malformed_pay_to_refused(self, mock_eth_deps, pay_to):
        self._refused(self._client(), _opt(payTo=pay_to))

    def test_expected_pay_to_mismatch_refused(self, mock_eth_deps):
        err = self._refused(self._client(expected_pay_to="0x" + "2" * 40), _opt())
        assert "X402_EXPECTED_PAY_TO" in str(err)

    def test_expected_pay_to_match_case_insensitive(self, mock_eth_deps):
        client = self._client(expected_pay_to=DUMMY_PAY_TO.lower())
        assert client.select_payment_option(X402PaymentRequirements(accepts=[_opt()]))

    def test_expected_pay_to_from_env(self, mock_eth_deps):
        with patch.dict(os.environ, {"X402_EXPECTED_PAY_TO": "0x" + "2" * 40}):
            client = self._client()
        assert client.expected_pay_to == "0x" + "2" * 40
        self._refused(client, _opt())

    def test_invalid_expected_pay_to_is_config_error(self, mock_eth_deps):
        with pytest.raises(X402ConfigurationError, match="not an address"):
            self._client(expected_pay_to="operator.eth")

    def test_sign_payment_refuses_invalid_option_directly(self, mock_eth_deps):
        from swarm_provenance_uploader.exceptions import PaymentRequirementsError

        client = self._client()
        with pytest.raises(PaymentRequirementsError):
            client.sign_payment(_opt(scheme="upto"))
        mock_eth_deps["account"].sign_typed_data.assert_not_called()

    def test_all_reasons_reported(self, mock_eth_deps):
        err = self._refused(self._client(), _opt(scheme="upto"), _opt(asset="0x" + "9" * 40))
        assert len(err.reasons) == 2


class TestPaymentRequirementReviewCases:
    """Cases from the #129 review."""

    def _client(self, **kwargs):
        from swarm_provenance_uploader.core.x402_client import X402Client

        return X402Client(skip_domain_validation=True, **kwargs)

    @pytest.mark.parametrize("field,value", [
        ("maxAmountRequired", "50000\n"),
        ("payTo", DUMMY_PAY_TO + "\n"),
    ])
    def test_trailing_newline_refused(self, mock_eth_deps, field, value):
        assert self._client().refusal_reason(_opt(**{field: value}))

    def test_pin_with_trailing_whitespace_is_stripped(self, mock_eth_deps):
        assert self._client(expected_pay_to=DUMMY_PAY_TO + "\n").expected_pay_to == DUMMY_PAY_TO

    def test_empty_pin_overrides_env(self, mock_eth_deps):
        with patch.dict(os.environ, {"X402_EXPECTED_PAY_TO": "0x" + "2" * 40}):
            assert self._client(expected_pay_to="").expected_pay_to is None

    def test_zero_address_refused(self, mock_eth_deps):
        assert "zero address" in self._client().refusal_reason(_opt(payTo="0x" + "0" * 40))

    @pytest.mark.parametrize("field", ["scheme", "asset", "network"])
    def test_gateway_strings_escaped_in_refusals(self, mock_eth_deps, field):
        reason = self._client().refusal_reason(_opt(**{field: "\x1b[2Jevil"}))
        assert "\x1b" not in reason
        assert "\\x1b" in reason


class TestX402ClientSettingsSources:
    """The key and RPC URL come from the same settings the status display reads (#141)."""

    KEY_VARS = ("X402_PRIVATE_KEY_ENV", "X402_PRIVATE_KEY", "SWARM_X402_PRIVATE_KEY", "MY_X402_KEY", "X402_RPC_URL")  # gitleaks:allow (variable names, not keys)
    SECRET_URL = "https://base-sepolia.g.alchemy.com/v2/Sup3rSecretApiKey42"

    @pytest.fixture
    def env(self, mock_eth_deps, monkeypatch):
        for name in self.KEY_VARS:
            monkeypatch.delenv(name, raising=False)
        return monkeypatch

    def test_signs_with_key_named_by_x402_private_key_env(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY_ENV", "MY_X402_KEY")
        env.setenv("MY_X402_KEY", "0x" + "c" * 64)
        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)

        X402Client()

        mock_eth_deps["account_class"].from_key.assert_called_once_with("0x" + "c" * 64)

    def test_custom_key_env_does_not_fall_back(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY_ENV", "MY_X402_KEY")
        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)

        with pytest.raises(X402ConfigurationError) as exc_info:
            X402Client()

        assert "MY_X402_KEY" in str(exc_info.value)
        assert "a" * 16 not in str(exc_info.value)
        mock_eth_deps["account_class"].from_key.assert_not_called()

    def test_legacy_key_still_signs(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("SWARM_X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)

        X402Client()

        mock_eth_deps["account_class"].from_key.assert_called_once_with(DUMMY_PRIVATE_KEY)

    def test_x402_rpc_url_env_used(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)
        env.setenv("X402_RPC_URL", "https://rpc.example/x402")

        client = X402Client()

        assert client._rpc_url == "https://rpc.example/x402"
        mock_eth_deps["web3_class"].HTTPProvider.assert_called_with("https://rpc.example/x402")

    def test_rpc_url_argument_overrides_env(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)
        env.setenv("X402_RPC_URL", "https://rpc.example/x402")

        client = X402Client(rpc_url="https://arg.example/rpc")

        assert client._rpc_url == "https://arg.example/rpc"

    def test_preset_rpc_when_unset(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client, RPC_ENDPOINTS

        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)
        env.setenv("X402_RPC_URL", "  ")

        client = X402Client(network="base")

        assert client._rpc_url == RPC_ENDPOINTS["base"]

    def test_balance_error_redacts_rpc_url(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)
        env.setenv("X402_RPC_URL", self.SECRET_URL)
        mock_eth_deps["contract"].functions.balanceOf.return_value.call.side_effect = RuntimeError(
            "The requested URL /v2/Sup3rSecretApiKey42 was not found")

        client = X402Client()
        with pytest.raises(X402ConfigurationError) as exc_info:
            client.get_usdc_balance()

        assert "Sup3rSecretApiKey42" not in str(exc_info.value)

    def test_domain_validation_error_redacts_rpc_url(self, env, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)
        env.setenv("X402_RPC_URL", self.SECRET_URL)
        mock_eth_deps["contract"].functions.DOMAIN_SEPARATOR.return_value.call.side_effect = RuntimeError(
            f"401 Client Error: Unauthorized for url: {self.SECRET_URL}")

        client = X402Client()
        with patch("swarm_provenance_uploader.core.x402_client.compute_domain_separator",
                   return_value=b"\x01" * 32), \
                pytest.raises(X402ConfigurationError) as exc_info:
            client.validate_domain()

        assert "Sup3rSecretApiKey42" not in str(exc_info.value)
        assert "base-sepolia.g.alchemy.com" in str(exc_info.value)

    def test_invalid_key_env_name_not_echoed_in_error(self, env, mock_eth_deps):
        """A key pasted into X402_PRIVATE_KEY_ENV is not repeated in the error."""
        from swarm_provenance_uploader.core.x402_client import X402Client

        env.setenv("X402_PRIVATE_KEY_ENV", "0x" + "d" * 64)
        env.setenv("X402_PRIVATE_KEY", DUMMY_PRIVATE_KEY)

        with pytest.raises(X402ConfigurationError) as exc_info:
            X402Client()

        assert "d" * 16 not in str(exc_info.value)
        assert "X402_PRIVATE_KEY_ENV is not a valid variable name" in str(exc_info.value)
        mock_eth_deps["account_class"].from_key.assert_not_called()


# --- The network follows the gateway (#257) ---------------------------------

class TestGatewayDefaultNetwork:
    """With no network set, the production gateway pays on base and every other gateway on base-sepolia (#257)."""

    @pytest.mark.parametrize("url", [
        "https://provenance-gateway.datafund.io",
        "https://provenance-gateway.datafund.io/",
        "https://provenance-gateway.datafund.io/api/v1",
        "https://PROVENANCE-GATEWAY.Datafund.IO",
        "http://provenance-gateway.datafund.io",
        "https://provenance-gateway.datafund.io:443",
    ])
    def test_production_gateway_pays_on_base(self, url):
        from swarm_provenance_uploader.core.x402_client import gateway_default_network

        assert gateway_default_network(url) == "base"

    @pytest.mark.parametrize("url", [
        "https://provenance-gateway.dev.datafund.io",
        "https://provenance-gateway.dev.datafund.io/",
        "https://Provenance-Gateway.dev.datafund.io",
    ])
    def test_staging_gateway_pays_on_base_sepolia(self, url):
        from swarm_provenance_uploader.core.x402_client import gateway_default_network

        assert gateway_default_network(url) == "base-sepolia"

    @pytest.mark.parametrize("url", [
        "http://localhost:8000",
        "https://my-gateway.example.com",
        "https://provenance-gateway.datafund.io.example.com",
        "https://evil-provenance-gateway.datafund.io",
        "https://example.com/provenance-gateway.datafund.io",
        "provenance-gateway.datafund.io",  # no scheme: no hostname to match
        "",
        None,
        "http://[::1",  # urlparse raises ValueError
    ])
    def test_other_gateways_fall_back_to_base_sepolia(self, url):
        from swarm_provenance_uploader.core.x402_client import gateway_default_network

        assert gateway_default_network(url) == "base-sepolia"

    def test_production_url_matches_the_default_gateway(self):
        from swarm_provenance_uploader import config
        from swarm_provenance_uploader.core.gateway_client import GatewayClient
        from swarm_provenance_uploader.core.x402_client import PRODUCTION_GATEWAY_URL

        assert PRODUCTION_GATEWAY_URL == config.GATEWAY_DEFAULT_URL == GatewayClient.DEFAULT_URL


class TestMismatchHintNamesTheOption:
    """The mismatch error names the exact global option that works (#257)."""

    def test_mainnet_offer_names_x402_network_base(self, mock_eth_deps):
        message = TestX402ClientSelectPaymentOption._mismatch_message("base-sepolia", "base")

        assert "run the command again with: swarm-prov-upload --x402 --x402-network base <command>." in message
        assert "X402_NETWORK=base works too, but only when --x402-network is not given." in message
        assert "real USDC on Base mainnet" in message
        assert "auto-pay on Base mainnet needs an explicit --max-pay or X402_MAX_AUTO_PAY_USD above 0." in message

    def test_testnet_offer_names_x402_network_base_sepolia(self, mock_eth_deps):
        message = TestX402ClientSelectPaymentOption._mismatch_message("base", "base-sepolia")

        assert "run the command again with: swarm-prov-upload --x402 --x402-network base-sepolia <command>." in message
        assert "X402_NETWORK=base-sepolia works too, but only when --x402-network is not given." in message
        assert "real USDC" not in message

    @pytest.mark.parametrize("available", [["polygon"], ["eip155:1"], []])
    def test_unsupported_offer_is_not_a_bare_error(self, available):
        from swarm_provenance_uploader.core.x402_client import _network_mismatch_hint

        assert _network_mismatch_hint("base-sepolia", available) == \
            "This client pays only on base-sepolia or base."


class TestMismatchCommandKeepsTheGateway:
    """The copyable command repeats a --gateway-url that is not the default gateway (#257 review)."""

    @pytest.mark.parametrize("configured, available, network", [
        ("base-sepolia", ["base"], "base"),
        ("base", ["base-sepolia"], "base-sepolia"),
    ])
    def test_custom_gateway_is_in_the_command(self, configured, available, network):
        from swarm_provenance_uploader.core.x402_client import _network_mismatch_hint

        hint = _network_mismatch_hint(configured, available, gateway_url="https://my-gw.example.com")
        assert (f"swarm-prov-upload --x402 --gateway-url https://my-gw.example.com "
                f"--x402-network {network} <command>.") in hint

    def test_staging_gateway_is_in_the_command(self):
        from swarm_provenance_uploader.core.x402_client import STAGING_GATEWAY_URL, _network_mismatch_hint

        hint = _network_mismatch_hint("base", ["base-sepolia"], gateway_url=STAGING_GATEWAY_URL + "/")
        assert (f"swarm-prov-upload --x402 --gateway-url {STAGING_GATEWAY_URL} "
                "--x402-network base-sepolia <command>.") in hint

    @pytest.mark.parametrize("gateway_url", [None, "https://provenance-gateway.datafund.io",
                                             "https://provenance-gateway.datafund.io/"])
    def test_default_gateway_gives_no_gateway_url(self, gateway_url):
        from swarm_provenance_uploader.core.x402_client import _network_mismatch_hint

        hint = _network_mismatch_hint("base-sepolia", ["base"], gateway_url=gateway_url)
        assert "run the command again with: swarm-prov-upload --x402 --x402-network base <command>." in hint
        assert "--x402 --gateway-url" not in hint

    def test_credentials_are_redacted(self):
        from swarm_provenance_uploader.core.x402_client import _network_mismatch_hint

        hint = _network_mismatch_hint("base-sepolia", ["base"],
                                      gateway_url="https://user:hunter2@gw.example.com/v1?api_key=s3cr3t")
        assert "hunter2" not in hint and "s3cr3t" not in hint and "user" not in hint
        assert "swarm-prov-upload --x402 --gateway-url https://gw.example.com/" in hint

    def test_select_payment_option_passes_the_gateway(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(network="base-sepolia")
        requirements = X402PaymentRequirements(accepts=[X402PaymentOption(
            scheme="exact", network="base", maxAmountRequired="50000",
            resource="/test", payTo=DUMMY_PAY_TO)])
        with pytest.raises(X402NetworkError) as exc_info:
            client.select_payment_option(requirements, gateway_url="https://my-gw.example.com")
        assert "--x402 --gateway-url https://my-gw.example.com --x402-network base" in str(exc_info.value)
