"""
x402 Payment Client for pay-per-request API access.

This module handles x402 protocol payments using USDC on Base chain.
It parses 402 responses, signs payment authorizations using EIP-712,
and constructs the payment header for retrying requests: X-PAYMENT for
x402 v1, PAYMENT-SIGNATURE for x402 v2 (#249).

Requires optional dependencies (the `x402` extra): web3 and eth-account.
"""

import base64
import binascii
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
    X402VersionUnsupportedError,
    X402NetworkError,
)
from ..models import (
    ValidationError,
    X402PaymentOption,
    X402PaymentPayload,
    X402PaymentPayloadV2,
    X402PaymentRequirements,
    X402PaymentResponse,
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


# --- Which x402 version pays (#249) ---

# "auto": x402 v2 when the gateway offers it, else v1. "v1" or "v2": only that
# version; a 402 that does not offer it is refused before anything is signed.
X402_PROTOCOLS = ("auto", "v1", "v2")
DEFAULT_X402_PROTOCOL = "auto"
X_PAYMENT_HEADER = "X-PAYMENT"
PAYMENT_SIGNATURE_HEADER = "PAYMENT-SIGNATURE"
PAYMENT_RESPONSE_HEADER = "PAYMENT-RESPONSE"
X_PAYMENT_RESPONSE_HEADER = "X-PAYMENT-RESPONSE"


def parse_protocol(value: Optional[str]) -> Optional[str]:
    """The x402 protocol setting for a value ("auto", "v1" or "v2", any case),
    "auto" for None or blank, or None when the value is not one of them."""
    if value is None:
        return DEFAULT_X402_PROTOCOL
    text = str(value).strip().lower()
    if not text:
        return DEFAULT_X402_PROTOCOL
    return text if text in X402_PROTOCOLS else None


INVALID_PROTOCOL_MESSAGE = "x402 protocol must be 'auto', 'v1' or 'v2'"


def payment_header_name(option: X402PaymentOption) -> str:
    """The request header a signed payment for `option` is sent in."""
    return PAYMENT_SIGNATURE_HEADER if option.x402_version == 2 else X_PAYMENT_HEADER


def v2_accepted(option: X402PaymentOption) -> dict:
    """The `accepted` of an x402 v2 payment: the offer's fields as the gateway sent them.

    These are the fields the gateway compares with its own offer, exactly
    (swarm_connect app/x402/v2_payment.py OFFER_FIELDS). `amount` is the
    offer's price (read into maxAmountRequired) and `extra` is copied whole.
    """
    accepted = {
        "scheme": option.scheme,
        "network": option.network,
        "asset": option.asset,
        "amount": option.maxAmountRequired,
        "payTo": option.payTo,
        "maxTimeoutSeconds": option.maxTimeoutSeconds,
    }
    if option.extra is not None:
        accepted["extra"] = dict(option.extra)
    return accepted


# --- x402 v2: the PAYMENT-REQUIRED header (#248) ---

PAYMENT_REQUIRED_HEADER = "PAYMENT-REQUIRED"
# The gateway never sends a longer value (swarm_connect app/x402/codec_v2.py
# MAX_HEADER_CHARS), and its largest real header is about 956 characters.
MAX_PAYMENT_REQUIRED_CHARS = 8192
# The real shapes nest 3 or 4 levels; free-form `extra` and `extensions` stay
# under 10. The gateway's decoder uses the same limit.
MAX_PAYMENT_REQUIRED_DEPTH = 32


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate key")
        obj[key] = value
    return obj


def _no_constant(_name):
    raise ValueError("NaN or Infinity")


def _finite_float(text):
    value = float(text)  # 1e400 reads as infinity without parse_constant
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("non-finite number")
    return value


def _json_depth(obj) -> int:
    """Nesting depth of objects and arrays (the outer one is 1), without recursion."""
    deepest, stack = 0, [(obj, 1)]
    while stack:
        node, level = stack.pop()
        if isinstance(node, (dict, list)):
            deepest = max(deepest, level)
            if level > MAX_PAYMENT_REQUIRED_DEPTH:
                break
            stack.extend((child, level + 1) for child in (node.values() if isinstance(node, dict) else node))
    return deepest


def _header_json_failure(value) -> Tuple[Optional[dict], Optional[str]]:
    """(decoded object, None) for a value that is base64 of a JSON object, else (None, why).

    The checks follow the gateway's own decoder (swarm_connect
    app/x402/codec_v2.py), for PAYMENT-REQUIRED and PAYMENT-RESPONSE alike.
    The reason never contains the value or anything decoded from it: the
    header is gateway input.
    """
    if not isinstance(value, str):
        return None, "is not text"
    if len(value) > MAX_PAYMENT_REQUIRED_CHARS:
        return None, f"is {len(value)} characters, over the {MAX_PAYMENT_REQUIRED_CHARS} limit"
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None, "is not valid base64"
    if base64.b64encode(raw).decode("ascii") != value:
        return None, "is not canonical base64"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "is not base64 of UTF-8 text"
    try:
        obj = json.loads(text, object_pairs_hook=_no_duplicate_keys,
                         parse_constant=_no_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):
        return None, "is not base64 of valid JSON"
    if not isinstance(obj, dict):
        return None, "is not base64 of a JSON object"
    if _json_depth(obj) > MAX_PAYMENT_REQUIRED_DEPTH:
        return None, f"nests deeper than {MAX_PAYMENT_REQUIRED_DEPTH} levels"
    try:
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return None, "has a string that is not valid Unicode"
    return obj, None


def _header_failure(value) -> Tuple[Optional[dict], Optional[str]]:
    """(decoded object, None) for a usable PAYMENT-REQUIRED value, else (None, why)."""
    obj, failure = _header_json_failure(value)
    if failure is not None:
        return None, failure
    version = obj.get("x402Version")
    if type(version) is not int or version != 2:
        return None, "does not have x402Version 2"
    accepts = obj.get("accepts")
    if not isinstance(accepts, list) or not accepts:
        return None, "has no payment offers"
    resource = obj.get("resource")
    if not isinstance(resource, dict):
        return None, "has no resource"
    if not isinstance(resource.get("url"), str) or not resource["url"]:
        return None, "has no resource url"
    for index, offer in enumerate(accepts):
        failure = _v2_offer_failure(offer)
        if failure is not None:
            return None, f"offer {index} {failure}"
    return obj, None


# CAIP-2, as the offer fields in swarm_connect app/x402/models_v2.py (and @x402/core) check it.
_CAIP2_RE = re.compile(r"[-a-z0-9]{3,8}:[-_a-zA-Z0-9]{1,32}")


def _v2_offer_failure(offer) -> Optional[str]:
    """Why a v2 offer is one the gateway's own v2 model would refuse, or None.

    Covers the offer fields of swarm_connect app/x402/models_v2.py
    (PaymentRequirementsV2), not the whole v2 model:
    a decimal integer string `amount`, non-empty `scheme`, `asset` and
    `payTo`, a CAIP-2 `network`, and a positive integer `maxTimeoutSeconds`.
    Never names the value.
    """
    if not isinstance(offer, dict):
        return "is not an object"
    amount = offer.get("amount")
    if not isinstance(amount, str) or not _AMOUNT_RE.fullmatch(amount):
        return "has no amount as a decimal integer string"
    for field in ("scheme", "asset", "payTo"):
        if not isinstance(offer.get(field), str) or not offer[field]:
            return f"has no {field}"
    network = offer.get("network")
    if not isinstance(network, str) or not _CAIP2_RE.fullmatch(network):
        return "has no CAIP-2 network"
    timeout = offer.get("maxTimeoutSeconds")
    if type(timeout) is not int or timeout <= 0:
        return "has no positive integer maxTimeoutSeconds"
    return None


def _validation_failure(exc: ValidationError) -> str:
    """The failing fields of a ValidationError, without their values."""
    errors = exc.errors(include_input=False, include_url=False, include_context=False)
    fields = ", ".join(f"{'.'.join(str(p) for p in e['loc']) or '(root)'} ({e['type']})"
                       for e in errors[:5])
    more = f" and {len(errors) - 5} more" if len(errors) > 5 else ""
    return f"fails validation: {fields}{more}"


def _header_value(headers, header_name: str = PAYMENT_REQUIRED_HEADER) -> Optional[object]:
    """The value of a header (PAYMENT-REQUIRED by default) in headers, any letter case, or None."""
    if headers is None:
        return None
    try:
        items = list(headers.items())
    except (AttributeError, TypeError):
        return None
    for name, value in items:
        if isinstance(name, str) and name.lower() == header_name.lower():
            return value
    return None


def decode_payment_response(value) -> Optional[X402PaymentResponse]:
    """The x402 v2 payment receipt in a PAYMENT-RESPONSE value, or None (#249).

    Decoded with the same strict rules as PAYMENT-REQUIRED (size, canonical
    base64, UTF-8 JSON object without duplicate keys or NaN, depth). A value
    that cannot be used, or whose `success` is not true or false (the gateway's
    v2 receipt has a strict boolean), is None: the answer is then read as one
    without a receipt, as a v1 answer with an unreadable X-PAYMENT-RESPONSE is.
    """
    obj, failure = _header_json_failure(value)
    if failure is not None or not isinstance(obj.get("success"), bool):
        return None
    try:
        return X402PaymentResponse.model_validate(obj)
    except ValidationError:
        return None


def _requirements_from_header(value) -> Tuple[Optional[X402PaymentRequirements], Optional[str]]:
    """(requirements, None) from a PAYMENT-REQUIRED value, or (None, why it is not usable)."""
    obj, failure = _header_failure(value)
    if failure is not None:
        return None, failure
    try:
        return X402PaymentRequirements.model_validate(obj), None
    except ValidationError as exc:
        # Only the field locations and error types: the error's text holds the values.
        return None, _validation_failure(exc)


def _url_hides_parts(gateway_url) -> bool:
    """Whether a gateway URL has credentials, a path, a query or a fragment to hide (#275)."""
    from ..chain.redact import redact_gateway_url

    return bool(gateway_url) and redact_gateway_url(gateway_url) != gateway_url


def parse_payment_required(response_body, headers=None, gateway_url=None) -> X402PaymentRequirements:
    """
    The payment requirements of an HTTP 402 answer (#248).

    The x402 v2 PAYMENT-REQUIRED header is read first (base64 of a JSON
    PaymentRequired), as x402 v2 clients do. Without a usable header, the JSON
    body is read: the x402 v1 body, also wrapped in {"detail": ...}, or the
    gateway's JSON copy of the v2 message. The result's x402Version says which
    shape it was.

    Args:
        response_body: The JSON body of the 402 answer, or None.
        headers: The answer's headers (any mapping; names in any case), or None.
        gateway_url: The gateway that answered. When its URL has something to
            hide (credentials, path, query), a validation error of the body is
            described by its failing fields only: its text repeats the body's
            values, which may echo the gateway path (#275).

    Raises:
        PaymentRequiredError: If neither the header nor the body can be used.
            The message never contains the header's value.
    """
    header_failure = None
    value = _header_value(headers)
    if value is not None:
        requirements, header_failure = _requirements_from_header(value)
        if requirements is not None:
            return requirements
    body_error = None
    if response_body is not None:
        try:
            # New gateway wraps payload in {"detail": {...}}
            payload = response_body
            if "detail" in response_body and "accepts" in response_body.get("detail", {}):
                payload = response_body["detail"]
            return X402PaymentRequirements.model_validate(payload)
        except Exception as e:
            body_error = e
    if body_error is None:
        described = "no JSON body"
    elif isinstance(body_error, ValidationError) and _url_hides_parts(gateway_url):
        described = _validation_failure(body_error)
    else:
        described = body_error
    message = f"Failed to parse 402 response: {described}"
    if header_failure is not None:
        # Raised outside the except block, chained to the body's error only:
        # nothing attached to it carries the header's value.
        message += f". The {PAYMENT_REQUIRED_HEADER} header {header_failure}"
    raise PaymentRequiredError(message, payment_options=[]) from body_error


class X402Client:
    """
    Client for handling x402 pay-per-request payments.

    This client:
    - Parses HTTP 402 responses to extract payment requirements
    - Signs payment authorizations using EIP-712 typed data
    - Constructs the payment header: X-PAYMENT (x402 v1) or
      PAYMENT-SIGNATURE (x402 v2), as the `protocol` setting chooses
    - Checks wallet USDC balance
    """

    SUPPORTED_NETWORKS = ["base-sepolia", "base"]
    # Which x402 version pays (#249); __init__ sets it from `protocol` or X402_PROTOCOL.
    protocol = DEFAULT_X402_PROTOCOL

    def __init__(
        self,
        private_key: Optional[str] = None,
        network: str = "base-sepolia",
        rpc_url: Optional[str] = None,
        skip_domain_validation: bool = False,
        expected_pay_to: Optional[str] = None,
        protocol: Optional[str] = None,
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
            protocol: Which x402 version pays (#249): 'auto' (v2 when the
                      gateway offers it, else v1), 'v1' or 'v2'. If None,
                      reads the X402_PROTOCOL env var; unset means 'auto'.

        Raises:
            X402ConfigurationError: If private key is missing or invalid.
            X402NetworkError: If network is not supported.
        """
        # Import dependencies
        Account, Web3 = _import_x402_deps()

        # Which x402 version pays. Checked before the key, so a typo is named.
        raw_protocol = protocol if protocol is not None else os.getenv("X402_PROTOCOL")
        self.protocol = parse_protocol(raw_protocol)
        if self.protocol is None:
            source = "protocol" if protocol is not None else "X402_PROTOCOL"
            raise X402ConfigurationError(f"{INVALID_PROTOCOL_MESSAGE} ({source})")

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

    def parse_402_response(self, response_body: dict, headers=None, gateway_url=None) -> X402PaymentRequirements:
        """
        Parse an HTTP 402 response to extract payment requirements.

        Reads the x402 v2 PAYMENT-REQUIRED header first when headers are given,
        then the body (see parse_payment_required).

        Args:
            response_body: The JSON body from a 402 response.
            headers: The response headers, for the PAYMENT-REQUIRED header.
            gateway_url: The gateway that answered (see parse_payment_required).

        Returns:
            X402PaymentRequirements with accepted payment options.

        Raises:
            PaymentRequiredError: If response format is invalid.
        """
        return parse_payment_required(response_body, headers, gateway_url=gateway_url)

    def payable_requirements(
        self, requirements: X402PaymentRequirements, response_body
    ) -> X402PaymentRequirements:
        """
        The requirements this client pays, by its `protocol` setting (#249).

        `requirements` is what parse_402_response() read: the v2
        PAYMENT-REQUIRED header when it is usable, otherwise the body.

        - 'auto': x402 v2 when the 402 offers it, otherwise x402 v1.
        - 'v1': the v1 offer. For a 402 with both the v2 header and the v1
          body, the body's offer. A 402 that offers only v2 is refused.
        - 'v2': the v2 offer. A 402 that offers only v1 is refused.

        A refusal happens before anything is prompted for or signed.

        Raises:
            X402VersionUnsupportedError: If the 402 does not offer the version
                the setting requires.
        """
        if self.protocol == "v2":
            if requirements.x402Version == 2:
                return requirements
            raise X402VersionUnsupportedError(
                "The gateway accepts only x402 v1 payments for this request, and the x402 "
                "protocol is set to v2 (X402_PROTOCOL or --x402-protocol). Set it to auto or v1 "
                "to pay with x402 v1. Nothing was signed.",
                offered_version=1, protocol="v2",
                payment_options=[option.model_dump() for option in requirements.accepts],
            )
        if self.protocol == "auto" or requirements.x402Version == 1:
            return requirements
        try:
            v1 = parse_payment_required(response_body)
        except PaymentRequiredError:
            v1 = None
        if v1 is not None and v1.x402Version == 1 and v1.accepts:
            return v1
        raise X402VersionUnsupportedError(
            "The gateway accepts only x402 v2 payments for this request, and the x402 "
            "protocol is set to v1 (X402_PROTOCOL or --x402-protocol). Set it to auto or v2 "
            "to pay with x402 v2. Nothing was signed.",
            offered_version=2, protocol="v1",
            payment_options=[option.model_dump() for option in requirements.accepts],
        )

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
        if option.x402_version == 2:
            # The v2 payment repeats the offer in `accepted`, and its EIP-712
            # domain names the asset: the gateway requires both fields.
            if not option.asset:
                return "the x402 v2 offer names no asset"
            if not isinstance(option.maxTimeoutSeconds, int) or option.maxTimeoutSeconds <= 0:
                return "the x402 v2 offer has no positive maxTimeoutSeconds"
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

    def _eip712_domain(self, payment_option: X402PaymentOption) -> dict:
        """
        The EIP-712 domain a payment for `payment_option` is signed with.

        x402 v1: the pinned USDC domain for the network (USDC_PERMIT_DOMAIN).
        x402 v2: name and version from the offer's `extra`, as v2 clients and
        facilitators build it, chainId from the network and verifyingContract
        the offer's asset. A missing name or version is the pinned one. The
        checks before signing (refusal_reason, _check_advertised_domain and
        validate_domain) make both the pinned, on-chain-checked domain.
        """
        domain = USDC_PERMIT_DOMAIN.get(self.network)
        if not domain:
            raise X402NetworkError(f"No EIP-712 domain for network: {self.network}")
        if payment_option.x402_version != 2:
            return domain
        extra = payment_option.extra or {}
        built = {
            "name": str(extra["name"]) if extra.get("name") is not None else domain["name"],
            "version": str(extra["version"]) if extra.get("version") is not None else domain["version"],
            "chainId": CHAIN_IDS[self.network],
            "verifyingContract": payment_option.asset,
        }
        pinned = (domain["name"], domain["version"], domain["chainId"], domain["verifyingContract"].lower())
        if (built["name"], built["version"], built["chainId"], built["verifyingContract"].lower()) != pinned:
            # Not reached after the checks in sign_payment; kept so this
            # function never returns an unchecked domain.
            raise X402ConfigurationError(
                f"The x402 v2 offer's EIP-712 domain is not the USDC domain on {self.network}; "
                "nothing was signed.")
        return built

    def sign_payment(
        self,
        payment_option: X402PaymentOption,
        timeout_seconds: int = 300,
    ) -> str:
        """
        Sign a payment authorization using EIP-712.

        The offer's x402 version (payment_option.x402_version) decides the
        envelope: x402 v1 for the X-PAYMENT header, x402 v2 (with `accepted`
        and `resource`) for the PAYMENT-SIGNATURE header. payment_header_name()
        names the header. The EIP-3009 authorization is the same in both.

        Args:
            payment_option: The selected payment option.
            timeout_seconds: Payment validity window in seconds.

        Returns:
            Base64-encoded value for the X-PAYMENT or PAYMENT-SIGNATURE header.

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
            # Never longer than the offer allows (maxTimeoutSeconds), when it says
            timeout = timeout_seconds
            if isinstance(payment_option.maxTimeoutSeconds, int) and payment_option.maxTimeoutSeconds > 0:
                timeout = min(timeout_seconds, payment_option.maxTimeoutSeconds)
            valid_before = int(time.time()) + timeout
            nonce_bytes = self._generate_nonce()
            nonce_hex = "0x" + nonce_bytes.hex()
            amount = payment_option.maxAmountRequired

            # Build EIP-712 typed data for USDC TransferWithAuthorization
            domain = self._eip712_domain(payment_option)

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

            # String values for the timestamps, as in both x402 versions
            exact_payload = {
                "signature": signature,
                "authorization": {
                    "from": self.address,
                    "to": payment_option.payTo,
                    "value": amount,
                    "validAfter": str(valid_after),
                    "validBefore": str(valid_before),
                    "nonce": nonce_hex,  # Hex string in payload
                },
            }

            if payment_option.x402_version == 2:
                return self._encode_v2_payment(payment_option, exact_payload)

            # Build the payment payload with string values for timestamps
            # The option's own network name (v1 or CAIP-2): the gateway
            # matches the payload against the requirements it sent.
            payload = X402PaymentPayload(
                x402Version=1,
                scheme=payment_option.scheme,
                network=payment_option.network,
                payload=exact_payload,
            )

            # Encode as base64 for X-PAYMENT header
            payload_json = payload.model_dump_json()
            return base64.b64encode(payload_json.encode()).decode()

        except PaymentRejectedError:
            raise
        except Exception as e:
            raise PaymentRejectedError(
                f"Failed to sign payment: {e}",
                reason=str(e),
            ) from e

    @staticmethod
    def _encode_v2_payment(payment_option: X402PaymentOption, exact_payload: dict) -> str:
        """The PAYMENT-SIGNATURE value: base64 of the compact JSON v2 payload (#249).

        As @x402/core writes it (safeBase64Encode(JSON.stringify(...))). A
        value over the gateway's 8192-character limit is refused here: the
        gateway would answer 400, and the authorization is never sent.
        """
        payload = X402PaymentPayloadV2(
            payload=exact_payload,
            accepted=v2_accepted(payment_option),
            resource=payment_option.v2_resource,
        )
        text = json.dumps(payload.model_dump(exclude_none=True), separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
        value = base64.b64encode(text.encode("utf-8")).decode("ascii")
        if len(value) > MAX_PAYMENT_REQUIRED_CHARS:
            raise PaymentRejectedError(
                f"The x402 v2 payment would be a {PAYMENT_SIGNATURE_HEADER} header of {len(value)} "
                f"characters, over the gateway's {MAX_PAYMENT_REQUIRED_CHARS} limit. It was not sent.",
                reason="payment header too large",
            )
        return value

    def create_payment_header(
        self,
        response_body: dict,
        timeout_seconds: int = 300,
        check_balance: bool = True,
        headers=None,
    ) -> str:
        """
        Create the payment header value (X-PAYMENT or PAYMENT-SIGNATURE) from a 402 response.

        This is the main entry point for handling 402 responses.
        It parses requirements, selects an option, optionally checks
        balance, and signs the payment.

        Args:
            response_body: The JSON body from a 402 response.
            timeout_seconds: Payment validity window.
            check_balance: Whether to verify USDC balance first.
            headers: The 402 response headers, for the PAYMENT-REQUIRED header.

        Returns:
            Base64-encoded value for the header that payment_header_name()
            names for the selected option.

        Raises:
            PaymentRequiredError: If 402 response is invalid, or does not
                offer the x402 version the `protocol` setting requires.
            X402NetworkError: If no compatible network option.
            InsufficientBalanceError: If balance check fails.
            PaymentRejectedError: If signing fails.
        """
        # Parse the 402 response; the protocol setting picks the version (#249)
        requirements = self.payable_requirements(
            self.parse_402_response(response_body, headers=headers), response_body)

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
