"""
x402 Payment Client for pay-per-request API access.

This module handles x402 protocol payments using USDC on Base chain.
It parses 402 responses, signs payment authorizations using EIP-712,
and constructs the X-PAYMENT header for retrying requests.

Requires optional dependencies (the `x402` extra): web3 and eth-account.
"""

import base64
import json
import os
import re
import secrets
import time
from typing import Optional, Tuple
from urllib.parse import urlparse

from .._requirements import INSTALL_SIGNING_DEPS
from ..exceptions import (
    InsufficientBalanceError,
    PaymentRejectedError,
    PaymentRequiredError,
    PaymentRequirementsError,
    X402ConfigurationError,
    X402NetworkError,
)
from ..models import (
    X402PaymentOption,
    X402PaymentPayload,
    X402PaymentRequirements,
)

# Lazy imports for optional x402 dependencies
_eth_account = None
_web3 = None


def _import_x402_deps():
    """Lazily import x402 dependencies to avoid import errors when not installed."""
    global _eth_account, _web3
    if _eth_account is None:
        try:
            from eth_account import Account as _eth_account_module
            from web3 import Web3 as _web3_module
            _eth_account = _eth_account_module
            _web3 = _web3_module
        except ImportError as e:
            raise X402ConfigurationError(
                f"x402 dependencies not installed. Run: {INSTALL_SIGNING_DEPS}"
            ) from e
    return _eth_account, _web3


# USDC contract addresses by network
USDC_CONTRACTS = {
    "base-sepolia": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    "base": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
}

# Default RPC endpoints
RPC_ENDPOINTS = {
    "base-sepolia": "https://sepolia.base.org",
    "base": "https://mainnet.base.org",
}

# Where the signing key is read from (#141). See resolve_x402_private_key().
DEFAULT_PRIVATE_KEY_ENV = "X402_PRIVATE_KEY"  # gitleaks:allow (a variable name, not a key)
LEGACY_PRIVATE_KEY_ENV = "SWARM_X402_PRIVATE_KEY"  # gitleaks:allow (a variable name, not a key)


INVALID_PRIVATE_KEY_ENV_MESSAGE = "X402_PRIVATE_KEY_ENV is not a valid variable name"  # gitleaks:allow (a message, not a key)
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A value that contains an unbroken run of 32 or more hex digits anywhere
# (KEY_<key>, <key>_KEY, 0x<key>, ...) is taken to hold a key, or most of one:
# eth_account also accepts a key with leading zeros dropped. Use .search().
_HEX_KEY_RE = re.compile(r"[0-9a-fA-F]{32,}")
_ALL_HEX_RE = re.compile(r"[0-9a-fA-F]+")
KEY_ENV_PLACEHOLDER = "the variable named by X402_PRIVATE_KEY_ENV"


def x402_private_key_env_name() -> Optional[str]:
    """Return the name of the variable the user should put the key in.

    This is the value of X402_PRIVATE_KEY_ENV when it is set, otherwise
    X402_PRIVATE_KEY. Returns None when X402_PRIVATE_KEY_ENV is not a valid
    variable name, or contains a run of 32 or more hex digits: someone
    may have put the key itself there, so the value must never be printed
    (#141). Show INVALID_PRIVATE_KEY_ENV_MESSAGE instead. To print a name,
    use printable_key_env_name().
    """
    name = (os.getenv("X402_PRIVATE_KEY_ENV") or "").strip()
    if not name:
        return DEFAULT_PRIVATE_KEY_ENV
    if not _ENV_NAME_RE.fullmatch(name) or _HEX_KEY_RE.search(name):
        return None
    return name


def printable_key_env_name(name: Optional[str]) -> str:
    """Return ``name`` if it is safe to print, else a placeholder.

    The fixed names X402_PRIVATE_KEY and SWARM_X402_PRIVATE_KEY are printed.
    A custom name is printed only if it passes the same check as
    x402_private_key_env_name() and is not made only of hex digits, which
    could be part of a key (#141).
    """
    if name in (DEFAULT_PRIVATE_KEY_ENV, LEGACY_PRIVATE_KEY_ENV):
        return name
    if (name and _ENV_NAME_RE.fullmatch(name) and not _HEX_KEY_RE.search(name)
            and not _ALL_HEX_RE.fullmatch(name)):
        return name
    return KEY_ENV_PLACEHOLDER


def resolve_x402_private_key() -> Tuple[Optional[str], Optional[str]]:
    """Find the x402 signing key in the environment.

    X402Client and the CLI's ``x402 status`` and ``x402 balance`` all use
    this function, so the status display and the signer always agree.

    Precedence:

    1. If X402_PRIVATE_KEY_ENV is not a valid variable name, no key is read
       (see x402_private_key_env_name()).
       If it names a variable other than X402_PRIVATE_KEY,
       only that variable is read. There is no fallback, so a key in another
       variable is never used by surprise.
    2. Otherwise X402_PRIVATE_KEY.
    3. Otherwise the legacy SWARM_X402_PRIVATE_KEY.

    (An explicit ``private_key`` argument to X402Client comes before all of
    these.)

    Returns:
        ``(key, variable_name)``, or ``(None, None)`` if no key is set.
    """
    custom = x402_private_key_env_name()
    if custom is None:
        return None, None
    names = ([custom] if custom != DEFAULT_PRIVATE_KEY_ENV
             else [DEFAULT_PRIVATE_KEY_ENV, LEGACY_PRIVATE_KEY_ENV])
    for name in names:
        # Strip: a trailing newline or space would show "Configured" but
        # fail at signing. A value that is blank after stripping is unset.
        value = (os.getenv(name) or "").strip()
        if value:
            return value, name
    return None, None


def _redact(text: str) -> str:
    """Remove RPC URL secrets from an error text (stdlib only, no extra needed)."""
    from ..chain.redact import redact_urls

    return redact_urls(text)


# Used with fullmatch(): "$" alone would also accept a trailing newline.
_ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{40}")
_AMOUNT_RE = re.compile(r"[0-9]+")
_ZERO_ADDRESS = "0x" + "0" * 40

# Chain IDs for supported networks
CHAIN_IDS = {
    "base-sepolia": 84532,
    "base": 8453,
}

# CAIP-2 chain ids (x402 v2 style, "eip155:<chain id>") for the same networks.
CAIP2_NETWORKS = {f"eip155:{chain_id}": name for name, chain_id in CHAIN_IDS.items()}


# The staging gateway takes test USDC on Base Sepolia; the default (production)
# gateway takes real USDC on Base mainnet (#250).
STAGING_GATEWAY_URL = "https://provenance-gateway.dev.datafund.io"
PRODUCTION_GATEWAY_URL = "https://provenance-gateway.datafund.io"


def _gateway_host(url: str) -> Optional[str]:
    try:
        return urlparse(url).hostname
    except ValueError:
        return None


def gateway_default_network(gateway_url: Optional[str]) -> str:
    """
    The x402 network to use with a gateway when none is set (#257).

    The production gateway (PRODUCTION_GATEWAY_URL) charges on "base"; the
    staging gateway, and any other or unparsable URL, gets "base-sepolia"
    (test USDC), so a custom gateway never pays real USDC by default. Only
    the hostname is compared, ignoring case.
    """
    host = _gateway_host(gateway_url) if isinstance(gateway_url, str) and gateway_url else None
    if host and host == _gateway_host(PRODUCTION_GATEWAY_URL):
        return "base"
    return "base-sepolia"


def _rerun_command(network: str, gateway_url: Optional[str]) -> str:
    """The command that pays on `network`, repeating a gateway that is not the default (#257).

    The URL is redacted (no credentials, path or query), so it is safe to print.
    """
    command = "swarm-prov-upload --x402"
    if isinstance(gateway_url, str) and gateway_url.strip():
        host = _gateway_host(gateway_url.strip())
        if host != _gateway_host(PRODUCTION_GATEWAY_URL):
            from ..chain.redact import redact_url
            command += f" --gateway-url {redact_url(gateway_url.strip().rstrip('/'))}"
    return f"{command} --x402-network {network} <command>"


def _network_mismatch_hint(configured: str, available: list, gateway_url: Optional[str] = None) -> str:
    """How to fix a network mismatch between the CLI and the gateway (#250, #257).

    gateway_url: the gateway that sent the offer; a gateway other than the
    default one is repeated in the command, redacted.
    """
    configured = normalize_network(configured)
    available = {normalize_network(network) for network in available}
    if configured == "base-sepolia" and "base" in available:
        # --max-pay limits auto-pay only; without auto-pay the prompt is the check.
        return ("This gateway charges real USDC on Base mainnet. To pay there, run the command "
                f"again with: {_rerun_command('base', gateway_url)}. "
                "X402_NETWORK=base works too, but only when --x402-network is not given. "
                "Then check the amount in the payment prompt before you confirm; with auto-pay "
                "(--auto-pay or X402_AUTO_PAY=true), keep --max-pay small (for example 0.05): "
                "auto-pay on Base mainnet needs an explicit --max-pay or X402_MAX_AUTO_PAY_USD above 0. "
                f"To test with test USDC on Base Sepolia, use --gateway-url {STAGING_GATEWAY_URL}, "
                "or --free for the rate-limited free tier.")
    if configured == "base" and "base-sepolia" in available:
        return ("This gateway takes test USDC on Base Sepolia. To pay it, run the command again "
                f"with: {_rerun_command('base-sepolia', gateway_url)}. "
                "X402_NETWORK=base-sepolia works too, but only when --x402-network is not given.")
    if not available & {"base", "base-sepolia"}:
        return "This client pays only on base-sepolia or base."
    return ""


def normalize_network(network: Optional[str]) -> Optional[str]:
    """
    The x402 v1 name for a network given as a v1 name or a CAIP-2 chain id.

    "eip155:84532" becomes "base-sepolia" and "eip155:8453" becomes "base".
    Any other value is returned unchanged (stripped), so an unsupported
    network is still refused where it is checked.
    """
    if network is None:
        return None
    network = str(network).strip()
    return CAIP2_NETWORKS.get(network, network)


def compute_domain_separator(name: str, version: str, chain_id: int, contract_address: str) -> bytes:
    """
    Compute the EIP-712 DOMAIN_SEPARATOR for verification.

    This allows us to validate that our configured domain matches
    what the contract actually uses.

    Args:
        name: Token name (e.g., "USDC" or "USD Coin")
        version: Contract version (e.g., "2")
        chain_id: Chain ID (e.g., 84532 for Base Sepolia)
        contract_address: Token contract address

    Returns:
        The computed DOMAIN_SEPARATOR as bytes32
    """
    _, Web3 = _import_x402_deps()
    from eth_abi import encode

    # EIP-712 domain type hash
    type_hash = Web3.keccak(
        text="EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
    )

    # Hash name and version strings
    name_hash = Web3.keccak(text=name)
    version_hash = Web3.keccak(text=version)

    # Encode and hash to get DOMAIN_SEPARATOR
    domain_data = encode(
        ["bytes32", "bytes32", "bytes32", "uint256", "address"],
        [type_hash, name_hash, version_hash, chain_id, contract_address]
    )
    return Web3.keccak(domain_data)


def fetch_contract_domain_separator(web3_instance, contract_address: str) -> bytes:
    """
    Fetch the actual DOMAIN_SEPARATOR from a USDC contract.

    Args:
        web3_instance: Web3 instance connected to the right network
        contract_address: Token contract address

    Returns:
        The contract's DOMAIN_SEPARATOR as bytes32
    """
    abi = [{"constant": True, "inputs": [], "name": "DOMAIN_SEPARATOR",
            "outputs": [{"name": "", "type": "bytes32"}], "type": "function"}]
    contract = web3_instance.eth.contract(
        address=web3_instance.to_checksum_address(contract_address),
        abi=abi
    )
    return contract.functions.DOMAIN_SEPARATOR().call()


def validate_domain_config(
    network: str,
    name: str,
    version: str,
    web3_instance=None,
) -> bool:
    """
    Validate that a domain configuration matches the on-chain contract.

    This prevents signing with incorrect EIP-712 domains, which would
    result in invalid signatures that fail on-chain.

    Args:
        network: Network identifier (e.g., "base-sepolia")
        name: Token name to validate
        version: Token version to validate
        web3_instance: Optional Web3 instance (created if not provided)

    Returns:
        True if domain matches contract

    Raises:
        X402ConfigurationError: If domain doesn't match contract
    """
    _, Web3 = _import_x402_deps()

    contract_address = USDC_CONTRACTS.get(network)
    chain_id = CHAIN_IDS.get(network)

    if not contract_address or not chain_id:
        raise X402ConfigurationError(f"Unknown network: {network}")

    # Create web3 instance if not provided
    if web3_instance is None:
        rpc_url = RPC_ENDPOINTS.get(network)
        web3_instance = Web3(Web3.HTTPProvider(rpc_url))

    # Compute what we think DOMAIN_SEPARATOR should be
    computed = compute_domain_separator(name, version, chain_id, contract_address)

    # Fetch actual DOMAIN_SEPARATOR from contract
    try:
        actual = fetch_contract_domain_separator(web3_instance, contract_address)
    except Exception as e:
        raise X402ConfigurationError(
            f"Failed to fetch DOMAIN_SEPARATOR from contract on {network}: {_redact(str(e))}"
        ) from e

    if computed != actual:
        raise X402ConfigurationError(
            f"EIP-712 domain mismatch on {network}! "
            f"Configured name='{name}', version='{version}' produces "
            f"DOMAIN_SEPARATOR {computed.hex()}, but contract has {actual.hex()}. "
            f"Payments will fail on-chain. Check the token's actual domain name."
        )

    return True


# EIP-712 domain for USDC permit
# IMPORTANT: The domain name MUST match what the USDC contract uses for EIP-712 signing.
# The two networks differ: the Base Sepolia contract's name() is "USDC", the Base
# mainnet contract's name() is "USD Coin". Both values were read from the contracts
# and checked against their on-chain DOMAIN_SEPARATOR (pinned in tests).
# Use validate_domain_config() to verify at runtime before signing payments.
USDC_PERMIT_DOMAIN = {
    "base-sepolia": {
        "name": "USDC",  # Verified 2026-10-07: DOMAIN_SEPARATOR 0x71f17a3b...94c9818
        "version": "2",
        "chainId": 84532,
        "verifyingContract": USDC_CONTRACTS["base-sepolia"],
    },
    "base": {
        "name": "USD Coin",  # Verified 2026-10-07: DOMAIN_SEPARATOR 0x02fa7265...2c7834f
        "version": "2",
        "chainId": 8453,
        "verifyingContract": USDC_CONTRACTS["base"],
    },
}


class X402Client:
    """
    Client for handling x402 pay-per-request payments.

    This client:
    - Parses HTTP 402 responses to extract payment requirements
    - Signs payment authorizations using EIP-712 typed data
    - Constructs the X-PAYMENT header for authenticated requests
    - Checks wallet USDC balance
    """

    SUPPORTED_NETWORKS = ["base-sepolia", "base"]

    def __init__(
        self,
        private_key: Optional[str] = None,
        network: str = "base-sepolia",
        rpc_url: Optional[str] = None,
        skip_domain_validation: bool = False,
        expected_pay_to: Optional[str] = None,
    ):
        """
        Initialize the x402 payment client.

        Args:
            private_key: Ethereum private key for signing payments.
                         If None, uses resolve_x402_private_key().
            network: Network to use: 'base-sepolia' or 'base', or the CAIP-2
                     ids 'eip155:84532' and 'eip155:8453'.
            rpc_url: Custom RPC URL. If None, reads the X402_RPC_URL env var,
                     then uses the default for the network.
            skip_domain_validation: Skip runtime domain validation (for testing only).
                                    WARNING: Do not use in production as it disables
                                    protection against signing with wrong EIP-712 domain.
            expected_pay_to: Only sign payments to this address. If None, reads
                             the X402_EXPECTED_PAY_TO env var; unset means any
                             well-formed recipient the gateway names.

        Raises:
            X402ConfigurationError: If private key is missing or invalid.
            X402NetworkError: If network is not supported.
        """
        # Import dependencies
        Account, Web3 = _import_x402_deps()

        # Validate network
        network = normalize_network(network)
        if network not in self.SUPPORTED_NETWORKS:
            raise X402NetworkError(
                f"Unsupported network: {network}. Supported: {self.SUPPORTED_NETWORKS}",
                expected=", ".join(self.SUPPORTED_NETWORKS),
                actual=network,
            )
        self.network = network

        # Get private key
        self._private_key = private_key or resolve_x402_private_key()[0]
        if not self._private_key:
            key_env = x402_private_key_env_name()
            shown = printable_key_env_name(key_env)
            raise X402ConfigurationError(
                (f"x402 private key not configured. Set the {key_env} environment variable."
                 if shown == key_env else f"x402 private key not configured. Put the key in {shown}.")
                if key_env else
                f"x402 private key not configured: {INVALID_PRIVATE_KEY_ENV_MESSAGE}."
            )

        # Validate and derive address
        try:
            if not self._private_key.startswith("0x"):
                self._private_key = "0x" + self._private_key
            self._account = Account.from_key(self._private_key)
            self.address = self._account.address
        except Exception as e:
            raise X402ConfigurationError(f"Invalid private key: {e}") from e

        # Setup Web3 connection
        # Custom RPC: the argument, then X402_RPC_URL, then the network preset.
        # A custom URL can carry an API key: register it so errors drop it.
        self._rpc_url = rpc_url or (os.getenv("X402_RPC_URL") or "").strip() or RPC_ENDPOINTS.get(network)
        if self._rpc_url not in RPC_ENDPOINTS.values():
            from ..chain.redact import register_url_secrets

            register_url_secrets([self._rpc_url], public=[*RPC_ENDPOINTS.values(), *RPC_ENDPOINTS])
        self._web3 = Web3(Web3.HTTPProvider(self._rpc_url))

        # USDC contract address for this network
        self._usdc_address = USDC_CONTRACTS.get(network)

        # Optional pinned recipient
        if expected_pay_to is None:
            expected_pay_to = os.getenv("X402_EXPECTED_PAY_TO")
        self.expected_pay_to = (expected_pay_to or "").strip() or None  # "" turns the pin off
        if self.expected_pay_to and not _ADDRESS_RE.fullmatch(self.expected_pay_to):
            raise X402ConfigurationError(
                f"X402_EXPECTED_PAY_TO is not an address: {self.expected_pay_to!r}"
            )

        # Domain validation state (lazy validation on first payment)
        # If skip_domain_validation=True, mark as already validated (for testing)
        self._skip_domain_validation = skip_domain_validation
        self._domain_validated = skip_domain_validation

    @property
    def wallet_address(self) -> str:
        """Get the wallet address derived from the private key."""
        return self.address

    def validate_domain(self, force: bool = False) -> bool:
        """
        Validate that our EIP-712 domain configuration matches the on-chain contract.

        This is called automatically before signing payments to ensure signatures
        will be valid on-chain. Call with force=True to re-validate.

        Args:
            force: Re-validate even if already validated

        Returns:
            True if domain is valid

        Raises:
            X402ConfigurationError: If domain doesn't match contract
        """
        if self._domain_validated and not force:
            return True

        domain = USDC_PERMIT_DOMAIN.get(self.network)
        if not domain:
            raise X402ConfigurationError(f"No domain config for network: {self.network}")

        validate_domain_config(
            network=self.network,
            name=domain["name"],
            version=domain["version"],
            web3_instance=self._web3,
        )

        self._domain_validated = True
        return True

    def parse_402_response(self, response_body: dict) -> X402PaymentRequirements:
        """
        Parse an HTTP 402 response body to extract payment requirements.

        Args:
            response_body: The JSON body from a 402 response.

        Returns:
            X402PaymentRequirements with accepted payment options.

        Raises:
            PaymentRequiredError: If response format is invalid.
        """
        try:
            # New gateway wraps payload in {"detail": {...}}
            payload = response_body
            if "detail" in response_body and "accepts" in response_body.get("detail", {}):
                payload = response_body["detail"]
            return X402PaymentRequirements.model_validate(payload)
        except Exception as e:
            raise PaymentRequiredError(
                f"Failed to parse 402 response: {e}",
                payment_options=[],
            ) from e

    def select_payment_option(
        self, requirements: X402PaymentRequirements, gateway_url: Optional[str] = None
    ) -> X402PaymentOption:
        """
        Select a compatible payment option from requirements.

        Only options for the configured network that are safe to sign are
        considered: see refusal_reason().

        Args:
            requirements: Payment requirements from 402 response.
            gateway_url: The gateway that sent them, repeated (redacted) in
                         the network mismatch error when it is not the
                         default gateway.

        Returns:
            The selected payment option.

        Raises:
            X402NetworkError: If no option is for the configured network.
            PaymentRequirementsError: If every option for the network is refused.
        """
        # Filter for matching network
        compatible = [
            opt for opt in requirements.accepts
            if normalize_network(opt.network) == self.network
        ]

        if not compatible:
            available_networks = [opt.network for opt in requirements.accepts]
            hint = _network_mismatch_hint(self.network, available_networks, gateway_url)
            raise X402NetworkError(
                f"No payment options for network '{self.network}'. "
                f"Available: {available_networks}"
                + (f". {hint}" if hint else ""),
                expected=self.network,
                actual=", ".join(available_networks),
            )

        refusals = []
        for opt in compatible:
            reason = self.refusal_reason(opt)
            if reason is None:
                return opt
            refusals.append(reason)

        raise PaymentRequirementsError(
            "Refused the gateway's payment request; nothing was signed: "
            + "; ".join(dict.fromkeys(refusals)),
            reasons=refusals,
        )

    def refusal_reason(self, option: X402PaymentOption) -> Optional[str]:
        """
        Why a payment option must not be signed, or None if it is acceptable.

        The signer only implements EIP-3009 transfers of USDC (the 'exact'
        scheme), so anything else the gateway asks for is refused rather than
        signed as if it were that.
        """
        # Gateway values in these messages are repr()'d: the CLI prints them, and
        # repr escapes control and formatting characters (terminal escapes).
        if normalize_network(option.network) != self.network:
            return f"network {option.network!r} is not the configured '{self.network}'"
        if option.scheme != "exact":
            return f"scheme {option.scheme!r} is not supported (only 'exact')"
        if option.asset and option.asset.lower() != self._usdc_address.lower():
            return f"asset {option.asset!r} is not USDC on {self.network} ({self._usdc_address})"
        if not _AMOUNT_RE.fullmatch(option.maxAmountRequired or ""):
            return f"amount {option.maxAmountRequired!r} is not a whole number of USDC units"
        if not _ADDRESS_RE.fullmatch(option.payTo or ""):
            return f"payTo {option.payTo!r} is not an address"
        if option.payTo == _ZERO_ADDRESS:
            return "payTo is the zero address (the gateway has no pay-to address configured)"
        if self.expected_pay_to and option.payTo.lower() != self.expected_pay_to.lower():
            return (f"payTo {option.payTo} is not the expected recipient "
                    f"{self.expected_pay_to} (X402_EXPECTED_PAY_TO)")
        return None

    def get_usdc_balance(self) -> Tuple[int, float]:
        """
        Get USDC balance for the configured wallet.

        Returns:
            Tuple of (raw_balance_smallest_units, balance_in_usdc).

        Raises:
            X402ConfigurationError: If balance check fails.
        """
        # USDC ERC-20 balanceOf ABI
        balance_of_abi = [
            {
                "constant": True,
                "inputs": [{"name": "_owner", "type": "address"}],
                "name": "balanceOf",
                "outputs": [{"name": "balance", "type": "uint256"}],
                "type": "function",
            }
        ]

        try:
            contract = self._web3.eth.contract(
                address=self._web3.to_checksum_address(self._usdc_address),
                abi=balance_of_abi,
            )
            raw_balance = contract.functions.balanceOf(self.address).call()
            usdc_balance = raw_balance / 1_000_000  # USDC has 6 decimals
            return raw_balance, usdc_balance
        except Exception as e:
            raise X402ConfigurationError(f"Failed to check USDC balance: {_redact(str(e))}") from e

    def check_balance_sufficient(self, required_amount: str) -> bool:
        """
        Check if wallet has sufficient USDC for payment.

        Args:
            required_amount: Required amount in smallest units (string).

        Returns:
            True if balance is sufficient.

        Raises:
            InsufficientBalanceError: If balance is insufficient.
        """
        raw_balance, usdc_balance = self.get_usdc_balance()
        required_int = int(required_amount)

        if raw_balance < required_int:
            required_usdc = required_int / 1_000_000
            raise InsufficientBalanceError(
                f"Insufficient USDC balance. Required: ${required_usdc:.6f}, "
                f"Available: ${usdc_balance:.6f}",
                required=str(required_int),
                available=str(raw_balance),
            )
        return True

    def _check_advertised_domain(self, payment_option: X402PaymentOption) -> None:
        """
        Compare the EIP-712 domain advertised in the 402 `extra` with ours.

        Facilitators build the verification domain from `extra`, so a gateway
        advertising a different name or version would reject a signature made
        against the contract's real domain. Fail before signing with a message
        that names the mismatch instead of a generic rejection after it.

        Raises:
            X402ConfigurationError: If `extra` names a different domain.
        """
        extra = payment_option.extra or {}
        domain = USDC_PERMIT_DOMAIN.get(self.network, {})
        for field in ("name", "version"):
            advertised = extra.get(field)
            # EIP-712 name and version are strings; a gateway sending version 2
            # as a number means the same domain.
            if advertised is not None and str(advertised) != domain.get(field):
                # Gateway text: shortened, and repr() escapes its control characters (#151)
                shown = str(advertised)
                shown = shown[:64] + "…" if len(shown) > 64 else shown
                raise X402ConfigurationError(
                    f"Gateway advertises EIP-712 {field} {shown!r} for {self.network}, "
                    f"but the USDC contract uses '{domain.get(field)}'. The payment would be "
                    "rejected at verification; nothing was signed. The gateway's x402 "
                    "configuration needs updating."
                )

    def _generate_nonce(self) -> bytes:
        """Generate a random 32-byte nonce for payment authorization."""
        return secrets.token_bytes(32)

    def sign_payment(
        self,
        payment_option: X402PaymentOption,
        timeout_seconds: int = 300,
    ) -> str:
        """
        Sign a payment authorization using EIP-712.

        Args:
            payment_option: The selected payment option.
            timeout_seconds: Payment validity window in seconds.

        Returns:
            Base64-encoded X-PAYMENT header value.

        Raises:
            PaymentRejectedError: If signing fails.
            X402ConfigurationError: If EIP-712 domain doesn't match contract.
        """
        # Validate domain configuration against on-chain contract BEFORE signing
        # This prevents signing with an incorrect domain that would fail on-chain
        # Local checks run first: a refused request or a domain mismatch is
        # reported as such rather than hidden behind an RPC round-trip or error.
        reason = self.refusal_reason(payment_option)
        if reason:
            raise PaymentRequirementsError(
                f"Refused the gateway's payment request; nothing was signed: {reason}",
                reasons=[reason],
            )
        self._check_advertised_domain(payment_option)
        self.validate_domain()

        try:
            # Generate authorization data
            valid_after = int(time.time()) - 60  # 60 seconds before now
            valid_before = int(time.time()) + timeout_seconds
            nonce_bytes = self._generate_nonce()
            nonce_hex = "0x" + nonce_bytes.hex()
            amount = payment_option.maxAmountRequired

            # Build EIP-712 typed data for USDC TransferWithAuthorization
            domain = USDC_PERMIT_DOMAIN.get(self.network)
            if not domain:
                raise X402NetworkError(f"No EIP-712 domain for network: {self.network}")

            # Use sign_typed_data which handles EIP-712 properly
            message_types = {
                "TransferWithAuthorization": [
                    {"name": "from", "type": "address"},
                    {"name": "to", "type": "address"},
                    {"name": "value", "type": "uint256"},
                    {"name": "validAfter", "type": "uint256"},
                    {"name": "validBefore", "type": "uint256"},
                    {"name": "nonce", "type": "bytes32"},
                ],
            }

            message_data = {
                "from": self.address,
                "to": payment_option.payTo,
                "value": int(amount),
                "validAfter": valid_after,
                "validBefore": valid_before,
                "nonce": nonce_bytes,  # Pass as bytes for signing
            }

            # Sign using sign_typed_data (the correct API)
            signed = self._account.sign_typed_data(
                domain_data=domain,
                message_types=message_types,
                message_data=message_data,
            )
            signature = "0x" + signed.signature.hex()

            # Build the payment payload with string values for timestamps
            # The option's own network name (v1 or CAIP-2): the gateway
            # matches the payload against the requirements it sent.
            payload = X402PaymentPayload(
                x402Version=1,
                scheme=payment_option.scheme,
                network=payment_option.network,
                payload={
                    "signature": signature,
                    "authorization": {
                        "from": self.address,
                        "to": payment_option.payTo,
                        "value": amount,
                        "validAfter": str(valid_after),
                        "validBefore": str(valid_before),
                        "nonce": nonce_hex,  # Hex string in payload
                    },
                },
            )

            # Encode as base64 for X-PAYMENT header
            payload_json = payload.model_dump_json()
            return base64.b64encode(payload_json.encode()).decode()

        except Exception as e:
            raise PaymentRejectedError(
                f"Failed to sign payment: {e}",
                reason=str(e),
            ) from e

    def create_payment_header(
        self,
        response_body: dict,
        timeout_seconds: int = 300,
        check_balance: bool = True,
    ) -> str:
        """
        Create X-PAYMENT header from a 402 response.

        This is the main entry point for handling 402 responses.
        It parses requirements, selects an option, optionally checks
        balance, and signs the payment.

        Args:
            response_body: The JSON body from a 402 response.
            timeout_seconds: Payment validity window.
            check_balance: Whether to verify USDC balance first.

        Returns:
            Base64-encoded value for X-PAYMENT header.

        Raises:
            PaymentRequiredError: If 402 response is invalid.
            X402NetworkError: If no compatible network option.
            InsufficientBalanceError: If balance check fails.
            PaymentRejectedError: If signing fails.
        """
        # Parse the 402 response
        requirements = self.parse_402_response(response_body)

        # Select a compatible payment option
        option = self.select_payment_option(requirements)

        # Optionally check balance
        if check_balance:
            self.check_balance_sufficient(option.maxAmountRequired)

        # Sign and return the payment header
        return self.sign_payment(option, timeout_seconds)

    def format_amount_usd(self, amount: str) -> str:
        """
        Format a USDC amount (in smallest units) as USD string.

        Args:
            amount: Amount in smallest units (6 decimals).

        Returns:
            Formatted string with all 6 decimals, like "$0.050000". Rounding to
            cents would show a $0.004 payment as "$0.00".
        """
        raw = int(amount)
        return f"${raw // 1_000_000}.{raw % 1_000_000:06d}"
