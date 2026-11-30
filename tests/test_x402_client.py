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


# --- x402 v2: the PAYMENT-REQUIRED header (#248) ---

# The v2 PaymentRequired the gateway sends for SAMPLE_402_RESPONSE's offer
# (swarm_connect app/x402/advertise_v2.py; docs/adr/x402-v2.md, Question 6).
SAMPLE_V2_PAYMENT_REQUIRED = {
    "x402Version": 2,
    "error": "Payment required",
    "resource": {
        "url": "/api/v1/stamps/",
        "description": "Stamp purchase",
        "mimeType": "application/json",
    },
    "accepts": [
        {
            "scheme": "exact",
            "network": "eip155:84532",
            "asset": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
            "amount": "50000",
            "payTo": DUMMY_PAY_TO,
            "maxTimeoutSeconds": 300,
            "extra": {"name": "USDC", "version": "2"},
        }
    ],
}


def _encode_header(obj):
    """A PAYMENT-REQUIRED value as @x402/core writes it: base64 of compact JSON."""
    text = json.dumps(obj, separators=(",", ":"))
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _nested(depth):
    obj = {}
    for _ in range(depth - 1):
        obj = {"a": obj}
    return obj


def _with(**changes):
    obj = json.loads(json.dumps(SAMPLE_V2_PAYMENT_REQUIRED))
    obj.update(changes)
    return obj


def _with_offer(**changes):
    obj = json.loads(json.dumps(SAMPLE_V2_PAYMENT_REQUIRED))
    obj["accepts"][0].update(changes)
    return obj


class TestPaymentRequiredHeader:
    """parse_payment_required reads PAYMENT-REQUIRED first, then the body (#248)."""

    def test_v1_body_parses_as_before(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        requirements = parse_payment_required(SAMPLE_402_RESPONSE)

        assert requirements.x402Version == 1
        option = requirements.accepts[0]
        assert (option.network, option.maxAmountRequired, option.resource) == (
            "base-sepolia", "50000", "/api/v1/stamps/")

    def test_v2_header_gives_the_same_offer_as_the_v1_body(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        v1 = parse_payment_required(SAMPLE_402_RESPONSE).accepts[0]
        requirements = parse_payment_required(
            None, {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)})

        assert requirements.x402Version == 2
        v2 = requirements.accepts[0]
        assert v2.maxAmountRequired == v1.maxAmountRequired == "50000"
        assert v2.resource == v1.resource == "/api/v1/stamps/"
        assert v2.description == v1.description == "Stamp purchase"
        assert v2.mimeType == "application/json"
        assert (v2.payTo, v2.asset, v2.scheme) == (v1.payTo, v1.asset, v1.scheme)
        assert v2.network == "eip155:84532"
        assert v2.maxTimeoutSeconds == 300
        assert v2.extra == {"name": "USDC", "version": "2"}
        assert requirements.resource.url == "/api/v1/stamps/"

    def test_header_wins_over_the_body(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        header = _encode_header(_with_offer(amount="70000"))
        requirements = parse_payment_required(SAMPLE_402_RESPONSE, {"PAYMENT-REQUIRED": header})

        assert requirements.x402Version == 2
        assert requirements.accepts[0].maxAmountRequired == "70000"

    @pytest.mark.parametrize("name", ["payment-required", "Payment-Required", "PAYMENT-REQUIRED"])
    def test_header_name_ignores_case(self, name):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        requirements = parse_payment_required(None, {name: _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)})
        assert requirements.x402Version == 2

    def test_requests_headers_work(self):
        import requests
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        headers = requests.structures.CaseInsensitiveDict(
            {"payment-required": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)})
        assert parse_payment_required({}, headers).x402Version == 2

    def test_no_header_uses_the_body(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        requirements = parse_payment_required({"detail": SAMPLE_402_RESPONSE}, {"Content-Type": "x"})
        assert requirements.x402Version == 1

    def test_v2_body_copy_parses(self):
        """With X402_PROTOCOL_VERSIONS=2 the gateway's body is a JSON copy of the header (D10)."""
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        body = {**SAMPLE_V2_PAYMENT_REQUIRED, "code": "HTTP_402", "message": "Payment required"}
        requirements = parse_payment_required(body)

        assert requirements.x402Version == 2
        assert requirements.accepts[0].maxAmountRequired == "50000"
        assert requirements.accepts[0].resource == "/api/v1/stamps/"

    def test_v1_offer_keeps_its_own_resource(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        body = {**SAMPLE_402_RESPONSE, "resource": {"url": "/elsewhere", "description": "other"}}
        option = parse_payment_required(body).accepts[0]
        assert (option.resource, option.description) == ("/api/v1/stamps/", "Stamp purchase")

    def test_equal_amount_and_max_amount_required_are_accepted(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        header = _encode_header(_with_offer(maxAmountRequired="50000"))
        option = parse_payment_required(None, {"PAYMENT-REQUIRED": header}).accepts[0]
        assert option.maxAmountRequired == "50000"

    def test_different_amount_and_max_amount_required_are_refused(self):
        """One offer must not name two prices: the prompt and the signer could read different ones."""
        from swarm_provenance_uploader.models import X402PaymentOption

        with pytest.raises(ValueError):
            X402PaymentOption.model_validate(
                {**SAMPLE_402_RESPONSE["accepts"][0], "amount": "1"})

    def test_unusable_header_falls_back_to_the_body(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        requirements = parse_payment_required(SAMPLE_402_RESPONSE, {"PAYMENT-REQUIRED": "%%%"})
        assert requirements.x402Version == 1
        assert requirements.accepts[0].maxAmountRequired == "50000"

    def test_unusable_header_and_body_raise(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        with pytest.raises(PaymentRequiredError) as exc_info:
            parse_payment_required({"invalid": "data"}, {"PAYMENT-REQUIRED": "%%%"})
        assert "PAYMENT-REQUIRED" in str(exc_info.value)
        assert "%%%" not in str(exc_info.value)

    def test_parse_402_response_takes_headers(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True)
        header = _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)
        requirements = client.parse_402_response(SAMPLE_402_RESPONSE, headers={"PAYMENT-REQUIRED": header})

        assert requirements.x402Version == 2
        assert client.parse_402_response(SAMPLE_402_RESPONSE).x402Version == 1

    def test_v2_offer_selected_and_checked_like_a_v1_offer(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client, parse_payment_required

        client = X402Client(network="base-sepolia", skip_domain_validation=True)
        requirements = parse_payment_required(
            None, {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)})
        option = client.select_payment_option(requirements)
        assert client.refusal_reason(option) is None
        assert client.format_amount_usd(option.maxAmountRequired) == "$0.050000"

        # An amount that is not a decimal integer string never gets this far:
        # the header is refused, as the gateway's own model refuses it.
        with pytest.raises(PaymentRequiredError, match="amount"):
            parse_payment_required(None, {"PAYMENT-REQUIRED": _encode_header(_with_offer(amount="-1"))})


ECHO_MARK = "hostile-gateway-value-marker"

HOSTILE_HEADERS = {
    "not text": 12345,
    "empty": "",
    "too long": "A" * 8193,
    "not base64": "!!!not base64!!!",
    "missing padding": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED).rstrip("="),
    "whitespace": " " + _encode_header(SAMPLE_V2_PAYMENT_REQUIRED),
    "newline inside": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)[:8] + "\n"
                      + _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)[8:],
    "url-safe alphabet": _encode_header(_with(error="?>?>?>" + ECHO_MARK)).replace("+", "-").replace("/", "_"),
    "two headers joined": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED) + ", "
                          + _encode_header(SAMPLE_V2_PAYMENT_REQUIRED),
    "not UTF-8": _b64(b"\xff\xfe" + ECHO_MARK.encode()),
    "not JSON": _b64(f"not json {ECHO_MARK}".encode()),
    "JSON array": _b64(json.dumps([ECHO_MARK]).encode()),
    "JSON string": _b64(json.dumps(ECHO_MARK).encode()),
    "JSON null": _b64(b"null"),
    "duplicate keys": _b64(('{"x402Version":2,"error":"' + ECHO_MARK + '","x402Version":2}').encode()),
    "NaN": _b64(json.dumps(_with(error=ECHO_MARK, extensions={"n": float("nan")})).encode()),
    "huge number": _b64(('{"x402Version":2,"error":"' + ECHO_MARK + '","n":1e400}').encode()),
    "too deep": _encode_header(_with(error=ECHO_MARK, extensions=_nested(40))),
    "lone surrogate": _b64(('{"x402Version":2,"error":"\\ud800' + ECHO_MARK + '"}').encode()),
    "version missing": _encode_header({k: v for k, v in _with(error=ECHO_MARK).items() if k != "x402Version"}),
    "version 1": _encode_header(_with(x402Version=1, error=ECHO_MARK)),
    "version true": _encode_header(_with(x402Version=True, error=ECHO_MARK)),
    "version string": _encode_header(_with(x402Version="2", error=ECHO_MARK)),
    "accepts not a list": _encode_header(_with(accepts={"a": ECHO_MARK})),
    "accepts empty": _encode_header(_with(accepts=[], error=ECHO_MARK)),
    "offer not an object": _encode_header(_with(accepts=[ECHO_MARK])),
    "amount a number": _encode_header(_with_offer(amount=50000, payTo=ECHO_MARK)),
    "amount missing": _encode_header({**_with_offer(payTo=ECHO_MARK),
                                      "accepts": [{k: v for k, v in _with_offer(payTo=ECHO_MARK)["accepts"][0].items()
                                                   if k != "amount"}]}),
    "network a number": _encode_header(_with_offer(network=84532, payTo=ECHO_MARK)),
    "payTo a list": _encode_header(_with_offer(payTo=[ECHO_MARK])),
    "resource missing": _encode_header({k: v for k, v in _with(error=ECHO_MARK).items() if k != "resource"}),
    "resource without url": _encode_header(_with(resource={"description": ECHO_MARK})),
    "resource a string": _encode_header(_with(resource=ECHO_MARK)),
    "two prices": _encode_header(_with_offer(maxAmountRequired="1", payTo=ECHO_MARK)),
    # What swarm_connect app/x402/models_v2.py refuses (review round 1)
    "amount negative": _encode_header(_with_offer(amount="-1", payTo=ECHO_MARK)),
    "amount empty": _encode_header(_with_offer(amount="", payTo=ECHO_MARK)),
    "amount a fraction": _encode_header(_with_offer(amount="1.5", payTo=ECHO_MARK)),
    "amount with a space": _encode_header(_with_offer(amount=" 1", payTo=ECHO_MARK)),
    "amount non-ASCII digits": _encode_header(_with_offer(amount="\uff11\uff12", payTo=ECHO_MARK)),
    "amount a hex string": _encode_header(_with_offer(amount="0x10", payTo=ECHO_MARK)),
    "asset empty": _encode_header(_with_offer(asset="", payTo=ECHO_MARK)),
    "asset missing": _encode_header({**_with(error=ECHO_MARK), "accepts": [
        {k: v for k, v in SAMPLE_V2_PAYMENT_REQUIRED["accepts"][0].items() if k != "asset"}]}),
    "payTo empty": _encode_header(_with_offer(payTo="", asset=ECHO_MARK)),
    "scheme empty": _encode_header(_with_offer(scheme="", payTo=ECHO_MARK)),
    "network empty": _encode_header(_with_offer(network="", payTo=ECHO_MARK)),
    "network not CAIP-2": _encode_header(_with_offer(network="base-sepolia", payTo=ECHO_MARK)),
    "maxTimeoutSeconds missing": _encode_header({**_with(error=ECHO_MARK), "accepts": [
        {k: v for k, v in SAMPLE_V2_PAYMENT_REQUIRED["accepts"][0].items() if k != "maxTimeoutSeconds"}]}),
    "maxTimeoutSeconds zero": _encode_header(_with_offer(maxTimeoutSeconds=0, payTo=ECHO_MARK)),
    "maxTimeoutSeconds negative": _encode_header(_with_offer(maxTimeoutSeconds=-5, payTo=ECHO_MARK)),
    "maxTimeoutSeconds true": _encode_header(_with_offer(maxTimeoutSeconds=True, payTo=ECHO_MARK)),
    "maxTimeoutSeconds a fraction": _encode_header(_with_offer(maxTimeoutSeconds=1.5, payTo=ECHO_MARK)),
    "maxTimeoutSeconds a string": _encode_header(_with_offer(maxTimeoutSeconds="300", payTo=ECHO_MARK)),
    "resource url empty": _encode_header(_with(resource={"url": "", "description": ECHO_MARK})),
    "resource url a number": _encode_header(_with(resource={"url": 5, "description": ECHO_MARK})),
    "second offer bad": _encode_header(_with(accepts=[SAMPLE_V2_PAYMENT_REQUIRED["accepts"][0],
                                                      {**SAMPLE_V2_PAYMENT_REQUIRED["accepts"][0],
                                                       "amount": "-1", "payTo": ECHO_MARK}])),
}


class TestHostilePaymentRequiredHeader:
    """The header is gateway input: every malformed value is refused, never echoed (#248)."""

    @pytest.mark.parametrize("value", list(HOSTILE_HEADERS.values()), ids=list(HOSTILE_HEADERS))
    def test_decoder_refuses_without_echoing(self, value):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        with pytest.raises(PaymentRequiredError) as exc_info:
            parse_payment_required(None, {"PAYMENT-REQUIRED": value})

        error = exc_info.value
        texts = [str(error), repr(error)]
        if error.__cause__ is not None:
            texts.append(str(error.__cause__))
        if error.__context__ is not None:
            texts.append(str(error.__context__))
        for text in texts:
            assert ECHO_MARK not in text
            if isinstance(value, str) and len(value) > 8:
                assert value not in text
        assert "PAYMENT-REQUIRED" in str(error)
        assert error.__cause__ is None and error.__context__ is None

    @pytest.mark.parametrize("value", list(HOSTILE_HEADERS.values()), ids=list(HOSTILE_HEADERS))
    def test_body_still_used_after_a_refused_header(self, value):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        requirements = parse_payment_required(SAMPLE_402_RESPONSE, {"PAYMENT-REQUIRED": value})
        assert requirements.x402Version == 1
        assert requirements.accepts[0].maxAmountRequired == "50000"

    def test_largest_allowed_header_is_read(self):
        from swarm_provenance_uploader.core.x402_client import (
            MAX_PAYMENT_REQUIRED_CHARS, parse_payment_required)

        assert MAX_PAYMENT_REQUIRED_CHARS == 8192
        base = _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)
        padding = "x" * ((MAX_PAYMENT_REQUIRED_CHARS - len(base)) * 3 // 4 - 40)
        value = _encode_header(_with(error=padding))
        assert len(value) <= MAX_PAYMENT_REQUIRED_CHARS
        assert parse_payment_required(None, {"PAYMENT-REQUIRED": value}).x402Version == 2

    def test_nesting_at_the_limit_is_read(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        value = _encode_header(_with(extensions=_nested(31)))
        assert parse_payment_required(None, {"PAYMENT-REQUIRED": value}).x402Version == 2


class TestPayableRequirements:
    """With the protocol set to v1, only x402 v1 is paid, as before #249; the choice is made in one place."""

    def test_v1_requirements_are_paid_as_they_are(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client, parse_payment_required

        client = X402Client(skip_domain_validation=True, protocol="v1")
        requirements = parse_payment_required(SAMPLE_402_RESPONSE)
        assert client.payable_requirements(requirements, SAMPLE_402_RESPONSE) is requirements

    def test_dual_402_pays_from_the_v1_body(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True, protocol="v1")
        headers = {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)}
        parsed = client.parse_402_response(SAMPLE_402_RESPONSE, headers=headers)
        payable = client.payable_requirements(parsed, SAMPLE_402_RESPONSE)

        assert parsed.x402Version == 2
        assert payable.x402Version == 1
        assert payable.accepts[0].network == "base-sepolia"
        assert payable.accepts[0].maxAmountRequired == parsed.accepts[0].maxAmountRequired

    @pytest.mark.parametrize("body", [None, {}, {"detail": "x"}, SAMPLE_V2_PAYMENT_REQUIRED])
    def test_v2_only_402_is_refused_before_signing(self, mock_eth_deps, body):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True, protocol="v1")
        headers = {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)}
        parsed = client.parse_402_response(body, headers=headers)

        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError

        with pytest.raises(X402VersionUnsupportedError) as exc_info:
            client.payable_requirements(parsed, body)
        assert isinstance(exc_info.value, PaymentRequiredError)
        assert "x402 v2" in str(exc_info.value)
        assert "Nothing was signed" in str(exc_info.value)
        assert "set to v1" in str(exc_info.value)

    def test_v1_body_without_offers_is_not_paid(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client
        from swarm_provenance_uploader.exceptions import X402VersionUnsupportedError

        client = X402Client(skip_domain_validation=True, protocol="v1")
        body = {"x402Version": 1, "accepts": []}
        parsed = client.parse_402_response(body, headers={"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)})
        with pytest.raises(X402VersionUnsupportedError):
            client.payable_requirements(parsed, body)

    def test_create_payment_header_signs_v1_for_a_dual_402(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True, protocol="v1")
        headers = {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)}
        with patch.object(client, "sign_payment", return_value="signed") as sign:
            assert client.create_payment_header(SAMPLE_402_RESPONSE, check_balance=False,
                                                headers=headers) == "signed"
        assert sign.call_args.args[0].network == "base-sepolia"

    def test_create_payment_header_refuses_a_v2_only_402(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        client = X402Client(skip_domain_validation=True, protocol="v1")
        headers = {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)}
        with patch.object(client, "sign_payment") as sign, pytest.raises(PaymentRequiredError):
            client.create_payment_header(SAMPLE_V2_PAYMENT_REQUIRED, check_balance=False, headers=headers)
        sign.assert_not_called()


# --- x402 v2: signing and sending (#249) ---

# A test-only key, derived here from a fixed text; it is not a real wallet.
GOLDEN_KEY_TEXT = "swarm_provenance_CLI x402 v2 golden test key (#249), never funded"
GOLDEN_TIME = 1_800_000_000
GOLDEN_NONCE = bytes(range(32))
SEPOLIA_USDC = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
MAINNET_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
# SHA-256 of the PAYMENT-SIGNATURE JSON for the fixed key, time and nonce.
GOLDEN_V2_SHA256 = "5ddd8b65a469635e537a95ca81616b7e242a4b8ce4a6ac2c64f4a941908786b3"


def _golden_key():
    from eth_utils import keccak

    return "0x" + keccak(text=GOLDEN_KEY_TEXT).hex()


def _decode(value):
    return json.loads(base64.b64decode(value, validate=True))


def _parsed(client, payment_required=SAMPLE_V2_PAYMENT_REQUIRED, body=SAMPLE_402_RESPONSE):
    headers = {"PAYMENT-REQUIRED": _encode_header(payment_required)} if payment_required else None
    return client.parse_402_response(body, headers=headers)


@contextmanager
def _fixed_time_and_nonce(client):
    from swarm_provenance_uploader.core import x402_client

    with patch.object(x402_client.time, "time", return_value=GOLDEN_TIME), \
            patch.object(client, "_generate_nonce", return_value=GOLDEN_NONCE):
        yield


class TestX402ProtocolSetting:
    """x402.protocol = auto | v1 | v2 (#249)."""

    def test_default_is_auto(self, mock_eth_deps, monkeypatch):
        from swarm_provenance_uploader.core.x402_client import X402Client

        monkeypatch.delenv("X402_PROTOCOL", raising=False)
        assert X402Client(skip_domain_validation=True).protocol == "auto"

    @pytest.mark.parametrize("raw, parsed", [("v1", "v1"), ("V2", "v2"), (" auto ", "auto"), ("", "auto")])
    def test_env_var_is_read(self, mock_eth_deps, monkeypatch, raw, parsed):
        from swarm_provenance_uploader.core.x402_client import X402Client

        monkeypatch.setenv("X402_PROTOCOL", raw)
        assert X402Client(skip_domain_validation=True).protocol == parsed

    def test_argument_wins_over_env(self, mock_eth_deps, monkeypatch):
        from swarm_provenance_uploader.core.x402_client import X402Client

        monkeypatch.setenv("X402_PROTOCOL", "v1")
        assert X402Client(skip_domain_validation=True, protocol="v2").protocol == "v2"

    @pytest.mark.parametrize("raw", ["v3", "two", "both", "x" * 500])
    def test_invalid_value_is_refused_without_echoing_it(self, mock_eth_deps, monkeypatch, raw):
        from swarm_provenance_uploader.core.x402_client import X402Client

        monkeypatch.setenv("X402_PROTOCOL", raw)
        with pytest.raises(X402ConfigurationError) as exc_info:
            X402Client(skip_domain_validation=True)
        assert "X402_PROTOCOL" in str(exc_info.value)
        assert "'auto', 'v1' or 'v2'" in str(exc_info.value)
        assert raw not in str(exc_info.value)

    def test_invalid_argument_names_the_argument(self, mock_eth_deps):
        from swarm_provenance_uploader.core.x402_client import X402Client

        with pytest.raises(X402ConfigurationError, match=r"\(protocol\)"):
            X402Client(skip_domain_validation=True, protocol="v9")

    @pytest.mark.parametrize("value, parsed", [(None, "auto"), ("  ", "auto"), ("AUTO", "auto"),
                                               ("v1", "v1"), ("v2", "v2"), ("1", None), ("v12", None)])
    def test_parse_protocol(self, value, parsed):
        from swarm_provenance_uploader.core.x402_client import parse_protocol

        assert parse_protocol(value) == parsed


class TestPayableRequirementsByProtocol:
    """payable_requirements() picks the version by the protocol setting (#249)."""

    V2_ONLY_BODY = {**SAMPLE_V2_PAYMENT_REQUIRED, "code": "HTTP_402"}

    def _client(self, protocol):
        from swarm_provenance_uploader.core.x402_client import X402Client

        return X402Client(private_key=DUMMY_PRIVATE_KEY, skip_domain_validation=True, protocol=protocol)

    @pytest.mark.parametrize("protocol, header, body, version", [
        ("auto", None, SAMPLE_402_RESPONSE, 1),                      # v1 body only
        ("auto", SAMPLE_V2_PAYMENT_REQUIRED, SAMPLE_402_RESPONSE, 2),  # dual: v2 preferred
        ("auto", SAMPLE_V2_PAYMENT_REQUIRED, V2_ONLY_BODY, 2),       # v2 only
        ("auto", None, V2_ONLY_BODY, 2),                             # v2 body copy, no header
        ("v1", None, SAMPLE_402_RESPONSE, 1),
        ("v1", SAMPLE_V2_PAYMENT_REQUIRED, SAMPLE_402_RESPONSE, 1),  # dual: the v1 body
        ("v2", SAMPLE_V2_PAYMENT_REQUIRED, SAMPLE_402_RESPONSE, 2),  # dual: the header
        ("v2", SAMPLE_V2_PAYMENT_REQUIRED, V2_ONLY_BODY, 2),
    ])
    def test_version_chosen(self, mock_eth_deps, protocol, header, body, version):
        client = self._client(protocol)
        payable = client.payable_requirements(_parsed(client, header, body), body)

        assert payable.x402Version == version
        assert all(option.x402_version == version for option in payable.accepts)

    def test_v1_refuses_a_v2_only_402(self, mock_eth_deps):
        client = self._client("v1")
        with pytest.raises(PaymentRequiredError) as exc_info:
            client.payable_requirements(_parsed(client, body=self.V2_ONLY_BODY), self.V2_ONLY_BODY)
        message = str(exc_info.value)
        assert "accepts only x402 v2" in message and "set to v1" in message
        assert "Nothing was signed" in message
        assert exc_info.value.payment_options[0]["maxAmountRequired"] == "50000"

    @pytest.mark.parametrize("body", [SAMPLE_402_RESPONSE, {"detail": SAMPLE_402_RESPONSE}])
    def test_v2_refuses_a_v1_only_402(self, mock_eth_deps, body):
        client = self._client("v2")
        with pytest.raises(PaymentRequiredError) as exc_info:
            client.payable_requirements(_parsed(client, None, body), body)
        message = str(exc_info.value)
        assert "accepts only x402 v1" in message and "set to v2" in message
        assert "Nothing was signed" in message

    def test_v2_refuses_when_the_header_is_unusable(self, mock_eth_deps):
        """A header that cannot be used counts as no v2 offer: the body is v1."""
        client = self._client("v2")
        headers = {"PAYMENT-REQUIRED": "not base64!"}
        parsed = client.parse_402_response(SAMPLE_402_RESPONSE, headers=headers)
        with pytest.raises(PaymentRequiredError, match="accepts only x402 v1"):
            client.payable_requirements(parsed, SAMPLE_402_RESPONSE)

    @pytest.mark.parametrize("protocol, header, body", [
        ("v1", SAMPLE_V2_PAYMENT_REQUIRED, V2_ONLY_BODY),
        ("v2", None, SAMPLE_402_RESPONSE),
    ])
    def test_refusal_signs_nothing(self, mock_eth_deps, protocol, header, body):
        client = self._client(protocol)
        headers = {"PAYMENT-REQUIRED": _encode_header(header)} if header else None
        with patch.object(client, "sign_payment") as sign, pytest.raises(PaymentRequiredError):
            client.create_payment_header(body, check_balance=False, headers=headers)
        sign.assert_not_called()
        mock_eth_deps["account"].sign_typed_data.assert_not_called()

    def test_auto_signs_v2_for_a_dual_402(self, mock_eth_deps):
        client = self._client("auto")
        headers = {"PAYMENT-REQUIRED": _encode_header(SAMPLE_V2_PAYMENT_REQUIRED)}
        with patch.object(client, "sign_payment", return_value="signed") as sign:
            client.create_payment_header(SAMPLE_402_RESPONSE, check_balance=False, headers=headers)
        option = sign.call_args.args[0]
        assert option.x402_version == 2
        assert option.network == "eip155:84532"

    def test_offer_marks_survive_a_copy(self, mock_eth_deps):
        client = self._client("auto")
        option = _parsed(client).accepts[0]
        copy = option.model_copy()
        assert (copy.x402_version, copy.v2_resource) == (2, option.v2_resource)
        # The marks are private: listed payment options do not change shape.
        assert "x402_version" not in option.model_dump()
        assert "_x402_version" not in option.model_dump()

    def test_option_built_on_its_own_is_v1(self):
        option = X402PaymentOption(scheme="exact", network="base-sepolia", maxAmountRequired="1",
                                   resource="/r", payTo=DUMMY_PAY_TO)
        assert option.x402_version == 1 and option.v2_resource is None


class TestV2PaymentSignature:
    """The x402 v2 payment payload and its PAYMENT-SIGNATURE value (#249)."""

    def _client(self, real_eth_deps, network="base-sepolia", **kwargs):
        return real_eth_deps.X402Client(private_key=_golden_key(), network=network,
                                        skip_domain_validation=True, **kwargs)

    def _option(self, client, payment_required=SAMPLE_V2_PAYMENT_REQUIRED):
        return client.select_payment_option(_parsed(client, payment_required, None))

    def test_golden_payload_matches_the_gateway_structure(self, real_eth_deps):
        """The structure of docs/adr/x402-v2.md Question 6 and the gateway's
        checks in swarm_connect app/x402/v2_payment.py (steps 1 to 4)."""
        import re

        client = self._client(real_eth_deps)
        option = self._option(client)
        with _fixed_time_and_nonce(client):
            value = client.sign_payment(option)

        # Canonical base64 (the gateway re-encodes and compares), within 8192.
        assert base64.b64encode(base64.b64decode(value, validate=True)).decode() == value
        assert len(value) <= 8192
        payment = _decode(value)

        assert set(payment) == {"x402Version", "payload", "accepted", "resource"}
        assert payment["x402Version"] == 2
        # No top-level scheme or network in v2.
        assert set(payment["payload"]) == {"signature", "authorization"}
        assert set(payment["payload"]["authorization"]) == {
            "from", "to", "value", "validAfter", "validBefore", "nonce"}
        # accepted is the offer as sent, field for field (OFFER_FIELDS).
        assert payment["accepted"] == SAMPLE_V2_PAYMENT_REQUIRED["accepts"][0]
        assert payment["resource"] == SAMPLE_V2_PAYMENT_REQUIRED["resource"]

        auth = payment["payload"]["authorization"]
        assert auth == {
            "from": client.address,
            "to": DUMMY_PAY_TO,
            "value": "50000",
            "validAfter": str(GOLDEN_TIME - 60),
            "validBefore": str(GOLDEN_TIME + 300),
            "nonce": "0x" + GOLDEN_NONCE.hex(),
        }
        # Step 2 shapes; step 4: the authorization pays the offer.
        assert re.fullmatch(r"0x[0-9a-fA-F]{40}", auth["from"])
        assert re.fullmatch(r"0x[0-9a-fA-F]{64}", auth["nonce"])
        assert re.fullmatch(r"0x(?:[0-9a-fA-F]{2}){65}", payment["payload"]["signature"])
        assert auth["to"].lower() == payment["accepted"]["payTo"].lower()
        assert auth["value"] == payment["accepted"]["amount"]
        for field in ("value", "validAfter", "validBefore"):
            assert re.fullmatch(r"[0-9]+", auth[field])

    def test_golden_signature_recovers_with_the_domain_from_extra(self, real_eth_deps):
        """Checked independently of the signer: the EIP-712 message is rebuilt here."""
        from eth_account import Account
        from eth_account.messages import encode_typed_data

        client = self._client(real_eth_deps)
        with _fixed_time_and_nonce(client):
            payment = _decode(client.sign_payment(self._option(client)))
        auth = payment["payload"]["authorization"]
        extra = payment["accepted"]["extra"]
        typed = {
            "types": {
                "EIP712Domain": [
                    {"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"},
                ],
                "TransferWithAuthorization": [
                    {"name": "from", "type": "address"}, {"name": "to", "type": "address"},
                    {"name": "value", "type": "uint256"}, {"name": "validAfter", "type": "uint256"},
                    {"name": "validBefore", "type": "uint256"}, {"name": "nonce", "type": "bytes32"},
                ],
            },
            "primaryType": "TransferWithAuthorization",
            "domain": {"name": extra["name"], "version": extra["version"], "chainId": 84532,
                       "verifyingContract": payment["accepted"]["asset"]},
            "message": {"from": auth["from"], "to": auth["to"], "value": int(auth["value"]),
                        "validAfter": int(auth["validAfter"]), "validBefore": int(auth["validBefore"]),
                        "nonce": bytes.fromhex(auth["nonce"][2:])},
        }
        recovered = Account.recover_message(encode_typed_data(full_message=typed),
                                            signature=payment["payload"]["signature"])
        assert recovered == client.address

    def test_golden_value_is_stable(self, real_eth_deps):
        """Fixed key, time and nonce: the same bytes every time (RFC 6979 signatures).

        A change here changes what the gateway receives; check it against
        the gateway before updating the pinned value."""
        import hashlib

        client = self._client(real_eth_deps)
        with _fixed_time_and_nonce(client):
            first = client.sign_payment(self._option(client))
            second = client.sign_payment(self._option(client))
        assert first == second
        text = base64.b64decode(first).decode()
        # Compact JSON, as @x402/core writes it.
        assert text == json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=False)
        assert hashlib.sha256(text.encode()).hexdigest() == GOLDEN_V2_SHA256

    def test_signature_is_the_same_as_v1_for_the_same_authorization(self, real_eth_deps):
        """One EIP-3009 signature fits both envelopes (ADR D5): only the wrapper differs."""
        client = self._client(real_eth_deps)
        v2_option = self._option(client)
        v1_option = client.select_payment_option(client.parse_402_response(SAMPLE_402_RESPONSE))
        with _fixed_time_and_nonce(client):
            v2 = _decode(client.sign_payment(v2_option))
            v1 = _decode(client.sign_payment(v1_option))
        assert v1["x402Version"] == 1 and "accepted" not in v1
        assert (v1["scheme"], v1["network"]) == ("exact", "base-sepolia")
        assert v1["payload"] == v2["payload"]

    def test_v1_payload_is_unchanged(self, real_eth_deps):
        client = self._client(real_eth_deps)
        option = client.select_payment_option(client.parse_402_response(SAMPLE_402_RESPONSE))
        with _fixed_time_and_nonce(client):
            value = client.sign_payment(option)
        payload = _decode(value)
        assert list(payload) == ["x402Version", "scheme", "network", "payload"]
        assert list(payload["payload"]["authorization"]) == [
            "from", "to", "value", "validAfter", "validBefore", "nonce"]
        # model_dump_json spacing, as before #249
        assert base64.b64decode(value).decode().startswith('{"x402Version":1,"scheme":"exact"')

    def test_mainnet_offer_signs_with_usd_coin(self, real_eth_deps):
        client = self._client(real_eth_deps, network="base")
        offer = _with_offer(network="eip155:8453", asset=MAINNET_USDC,
                            extra={"name": "USD Coin", "version": "2"})
        payment = _decode(client.sign_payment(self._option(client, offer)))
        assert payment["accepted"]["network"] == "eip155:8453"
        assert client._eip712_domain(self._option(client, offer)) == {
            "name": "USD Coin", "version": "2", "chainId": 8453, "verifyingContract": MAINNET_USDC}

    def test_offer_without_extra_uses_the_pinned_domain(self, real_eth_deps):
        offer = _with_offer()
        del offer["accepts"][0]["extra"]
        client = self._client(real_eth_deps)
        option = self._option(client, offer)
        assert client._eip712_domain(option) == {
            "name": "USDC", "version": "2", "chainId": 84532, "verifyingContract": SEPOLIA_USDC}
        payment = _decode(client.sign_payment(option))
        assert "extra" not in payment["accepted"]

    def test_numeric_version_in_extra_is_the_same_domain(self, real_eth_deps):
        client = self._client(real_eth_deps)
        option = self._option(client, _with_offer(extra={"name": "USDC", "version": 2}))
        assert client._eip712_domain(option)["version"] == "2"
        payment = _decode(client.sign_payment(option))
        # accepted repeats extra exactly as sent
        assert payment["accepted"]["extra"] == {"name": "USDC", "version": 2}

    def test_extra_keys_are_copied_into_accepted(self, real_eth_deps):
        client = self._client(real_eth_deps)
        extra = {"name": "USDC", "version": "2", "note": {"a": [1, 2]}}
        payment = _decode(client.sign_payment(self._option(client, _with_offer(extra=extra))))
        assert payment["accepted"]["extra"] == extra

    @pytest.mark.parametrize("extra, field", [
        ({"name": "USD Coin", "version": "2"}, "name"),   # mainnet name on Sepolia
        ({"name": "USDC", "version": "1"}, "version"),
    ])
    def test_unknown_domain_in_extra_is_refused(self, real_eth_deps, extra, field):
        client = self._client(real_eth_deps)
        option = self._option(client, _with_offer(extra=extra))
        with patch.object(client._account, "sign_typed_data") as sign, \
                pytest.raises(X402ConfigurationError, match=f"EIP-712 {field}"):
            client.sign_payment(option)
        sign.assert_not_called()

    @pytest.mark.parametrize("changes, reason", [
        ({"asset": MAINNET_USDC}, "is not USDC on base-sepolia"),
        ({"scheme": "upto"}, "scheme"),
        ({"payTo": "0x" + "0" * 40}, "zero address"),
    ])
    def test_offer_checks_run_before_signing(self, real_eth_deps, changes, reason):
        from swarm_provenance_uploader.exceptions import PaymentRequirementsError

        client = self._client(real_eth_deps)
        requirements = _parsed(client, _with_offer(**changes), None)
        with patch.object(client._account, "sign_typed_data") as sign, \
                pytest.raises(PaymentRequirementsError, match=reason):
            client.sign_payment(requirements.accepts[0])
        sign.assert_not_called()

    @pytest.mark.parametrize("changes, reason", [
        ({"asset": None}, "names no asset"),
        ({"maxTimeoutSeconds": None}, "no positive maxTimeoutSeconds"),
        ({"maxTimeoutSeconds": 0}, "no positive maxTimeoutSeconds"),
    ])
    def test_v2_offer_without_asset_or_timeout_is_refused(self, real_eth_deps, changes, reason):
        """The header refuses such an offer (#248); a v2 body copy is checked again before signing."""
        from swarm_provenance_uploader.exceptions import PaymentRequirementsError

        offer = _with_offer(**changes)
        offer["accepts"][0] = {k: v for k, v in offer["accepts"][0].items() if v is not None}
        client = self._client(real_eth_deps)
        requirements = client.parse_402_response(offer)  # the body copy, no header
        assert requirements.x402Version == 2
        with patch.object(client._account, "sign_typed_data") as sign, \
                pytest.raises(PaymentRequirementsError, match=reason):
            client.sign_payment(requirements.accepts[0])
        sign.assert_not_called()

    def test_domain_is_validated_on_chain_before_signing(self, real_eth_deps):
        client = real_eth_deps.X402Client(private_key=_golden_key(), network="base-sepolia")
        client._web3 = _web3_returning_separator("0x" + "00" * 32)  # not the contract's
        with patch.object(client._account, "sign_typed_data") as sign, \
                pytest.raises(X402ConfigurationError, match="domain mismatch"):
            client.sign_payment(self._option(client))
        sign.assert_not_called()

    def test_expected_pay_to_still_applies(self, real_eth_deps):
        from swarm_provenance_uploader.exceptions import PaymentRequirementsError

        client = self._client(real_eth_deps, expected_pay_to="0x" + "1" * 40)
        with pytest.raises(PaymentRequirementsError, match="X402_EXPECTED_PAY_TO"):
            self._option(client)

    def test_oversized_payment_is_not_sent(self, real_eth_deps):
        from swarm_provenance_uploader.exceptions import PaymentRejectedError

        client = self._client(real_eth_deps)
        option = self._option(client)
        option.extra["padding"] = "x" * 9000
        with pytest.raises(PaymentRejectedError, match="over the gateway's 8192 limit"):
            client.sign_payment(option)

    def test_payment_header_name(self, real_eth_deps):
        from swarm_provenance_uploader.core.x402_client import payment_header_name

        client = self._client(real_eth_deps)
        assert payment_header_name(self._option(client)) == "PAYMENT-SIGNATURE"
        v1 = client.select_payment_option(client.parse_402_response(SAMPLE_402_RESPONSE))
        assert payment_header_name(v1) == "X-PAYMENT"


class TestDecodePaymentResponse:
    """The v2 PAYMENT-RESPONSE receipt is decoded strictly (#249)."""

    def test_success_receipt(self):
        from swarm_provenance_uploader.core.x402_client import decode_payment_response

        receipt = decode_payment_response(_encode_header({
            "success": True, "transaction": "0x" + "ab" * 32, "network": "eip155:84532",
            "payer": DUMMY_ADDRESS, "amount": "50000"}))
        assert receipt.success is True
        assert receipt.transaction == "0x" + "ab" * 32
        assert receipt.network == "eip155:84532"

    def test_refusal_receipt(self):
        from swarm_provenance_uploader.core.x402_client import decode_payment_response

        receipt = decode_payment_response(_encode_header({
            "success": False, "errorReason": "invalid_signature", "transaction": "",
            "network": "eip155:84532"}))
        assert receipt.success is False and receipt.errorReason == "invalid_signature"

    @pytest.mark.parametrize("value", [
        "not base64!",
        _b64(b'{"success": true}') + "\n",
        _b64(b'{"success": true, "success": false}'),
        _b64(b'{"success": "true", "transaction": "0x1", "network": "n"}'),
        _b64(b'{"success": 1}'),
        _b64(b'[true]'),
        _b64(b"\xff\xfe"),
        _encode_header(_nested(40)),
        "A" * 8200,
        12,
    ])
    def test_unusable_value_is_none(self, value):
        from swarm_provenance_uploader.core.x402_client import decode_payment_response

        assert decode_payment_response(value) is None


class TestV2OfferKeysTheGatewayDrops:
    """A v2 offer is read as the gateway's PaymentRequirementsV2 reads it (#249).

    swarm_connect app/x402/models_v2.py drops unknown keys: an offer's own
    resource, description, mimeType and maxAmountRequired mean nothing to
    the gateway, so they must not change what is shown, signed or compared.
    """

    TOP = SAMPLE_V2_PAYMENT_REQUIRED["resource"]

    def _body_copy(self, **offer_changes):
        """The gateway's JSON copy of a v2 402 (no header): the path without the header's checks."""
        obj = _with_offer(**offer_changes)
        obj["accepts"][0] = {k: v for k, v in obj["accepts"][0].items() if v is not None}
        return obj

    @pytest.mark.parametrize("source", ["header", "body copy"])
    def test_offer_level_resource_does_not_override_the_top_level(self, source):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        offer = dict(resource="/offer-own", description="offer-own text", mimeType="text/evil")
        obj = self._body_copy(**offer)
        requirements = (parse_payment_required(None, {"PAYMENT-REQUIRED": _encode_header(obj)})
                        if source == "header" else parse_payment_required(obj))
        option = requirements.accepts[0]
        assert (option.resource, option.description, option.mimeType) == (
            self.TOP["url"], self.TOP["description"], self.TOP["mimeType"])
        assert option.v2_resource == self.TOP

    def test_v2_offer_without_amount_is_not_read_from_max_amount_required(self):
        """The gateway's price is `amount`; a v2 offer naming only maxAmountRequired has none."""
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        obj = self._body_copy(amount=None, maxAmountRequired="1")
        with pytest.raises(PaymentRequiredError):
            parse_payment_required(obj)

    def test_v1_offer_keeps_its_own_fields(self):
        from swarm_provenance_uploader.core.x402_client import parse_payment_required

        option = parse_payment_required(SAMPLE_402_RESPONSE).accepts[0]
        assert (option.resource, option.maxAmountRequired) == ("/api/v1/stamps/", "50000")

    def test_signed_payload_uses_only_gateway_fields(self, real_eth_deps):
        client = real_eth_deps.X402Client(private_key=_golden_key(), network="base-sepolia",
                                          skip_domain_validation=True)
        obj = self._body_copy(resource="/offer-own", description="offer-own text", mimeType="text/evil",
                              maxAmountRequired="50000")
        option = client.select_payment_option(client.parse_402_response(obj))
        payment = _decode(client.sign_payment(option))
        assert payment["accepted"] == SAMPLE_V2_PAYMENT_REQUIRED["accepts"][0]
        assert payment["resource"] == self.TOP
        assert payment["payload"]["authorization"]["value"] == "50000"


class TestValidBeforeCap:
    """validBefore never outlasts the offer's maxTimeoutSeconds (#249, review round 1)."""

    @pytest.mark.parametrize("source", ["v2 header", "v1 body"])
    def test_offer_timeout_caps_valid_before(self, real_eth_deps, source):
        client = real_eth_deps.X402Client(private_key=_golden_key(), network="base-sepolia",
                                          skip_domain_validation=True)
        if source == "v2 header":
            requirements = _parsed(client, _with_offer(maxTimeoutSeconds=60), None)
        else:
            requirements = client.parse_402_response(
                {**SAMPLE_402_RESPONSE, "accepts": [{**SAMPLE_402_RESPONSE["accepts"][0], "maxTimeoutSeconds": 60}]})
        with _fixed_time_and_nonce(client):
            payment = _decode(client.sign_payment(requirements.accepts[0], timeout_seconds=300))
        assert payment["payload"]["authorization"]["validBefore"] == str(GOLDEN_TIME + 60)

    def test_shorter_timeout_argument_still_wins(self, real_eth_deps):
        client = real_eth_deps.X402Client(private_key=_golden_key(), network="base-sepolia",
                                          skip_domain_validation=True)
        option = _parsed(client).accepts[0]  # maxTimeoutSeconds 300
        with _fixed_time_and_nonce(client):
            payment = _decode(client.sign_payment(option, timeout_seconds=30))
        assert payment["payload"]["authorization"]["validBefore"] == str(GOLDEN_TIME + 30)

    def test_offer_without_timeout_uses_the_argument(self, real_eth_deps):
        client = real_eth_deps.X402Client(private_key=_golden_key(), network="base-sepolia",
                                          skip_domain_validation=True)
        option = client.parse_402_response(SAMPLE_402_RESPONSE).accepts[0]  # no maxTimeoutSeconds
        with _fixed_time_and_nonce(client):
            payment = _decode(client.sign_payment(option, timeout_seconds=300))
        assert payment["payload"]["authorization"]["validBefore"] == str(GOLDEN_TIME + 300)

