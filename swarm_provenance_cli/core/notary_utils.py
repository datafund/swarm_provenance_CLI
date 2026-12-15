"""
Utilities for notary signature verification.

Provides client-side verification of EIP-191 signatures added by the
provenance gateway's notary service.
"""

import json
import hashlib
from typing import Optional, Tuple

# Notary addresses of the Datafund provenance gateways, as each gateway
# publishes them at GET /api/v1/notary/info (checked 2026-12-14), the same
# list as the SDK's src/notaries.ts:
#
# - production, https://provenance-gateway.datafund.io (the CLI default)
# - staging, https://provenance-gateway.dev.datafund.io
#
# Used only to explain a signature by the other gateway's notary (#320). They
# are never trusted on their own: the expected signer is still the pinned
# address or the notary address of the gateway.
KNOWN_NOTARIES = {
    "production": "0x085656cBb5548B07295d2FeBD2fFCEe596c3c63A",
    "staging": "0x54e5e8477D2352dFBCab55B0306bA77038074670",
}

# Defaults of verify_notary_signature's wording for a known notary, for a
# caller that passes no description of where the expected address came from
EXPECTED_NOTARY = "the expected notary"
ACCEPT_AS_EXPECTED = "Pass {address} as the expected signer to accept it."


def known_notary(address) -> Optional[str]:
    """The name of the known Datafund notary at `address` (case-insensitive), if any."""
    if not isinstance(address, str):
        return None
    lower = address.lower()
    for name, known in KNOWN_NOTARIES.items():
        if known.lower() == lower:
            return name
    return None


def known_notary_message(signer_name: str, recovered: str, expected: str,
                         expected_label: str = EXPECTED_NOTARY,
                         accept_hint: str = ACCEPT_AS_EXPECTED) -> str:
    """
    Error text for a signature that is valid for a known Datafund notary other
    than the expected signer (#320). The same wording as the SDK (#269).

    Both addresses are written in lowercase. `expected_label` describes the
    expected notary (for example "the notary set in --notary-address");
    `accept_hint` is a sentence with `{address}`, filled with the recovered
    address. When the expected address is itself a known notary, its name
    follows the description.
    """
    recovered = recovered.lower()
    expected = expected.lower()
    expected_name = known_notary(expected)
    named = expected_label if expected_name is None else f"{expected_label}, the {expected_name} gateway notary"
    return (f"Signed by the {signer_name} gateway notary ({recovered}), not by {named} ({expected}). "
            f"The signature is valid for that notary. {accept_hint.format(address=recovered)}")


def canonical_json_bytes(value) -> bytes:
    """
    The canonical JSON of a value, as the gateway computes it.

    The gateway hashes `json.dumps(value, sort_keys=True, separators=(",", ":"))`
    (with the default ensure_ascii=True, so every character outside ASCII is
    written as a \\uXXXX escape) for the notary `data_hash`, and raw records
    use the same bytes for `content_hash`. Values parsed with json.loads give
    byte-identical output, numbers included.

    Raises:
        RecursionError: For data nested too deeply to serialise.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def verify_notary_signature(
    document: dict,
    expected_address: str,
    expected_label: str = EXPECTED_NOTARY,
    accept_hint: str = ACCEPT_AS_EXPECTED,
) -> Tuple[bool, Optional[str]]:
    """
    Verify a notary signature locally using EIP-191.

    Args:
        document: The signed document dict with 'data' and 'signatures' fields
        expected_address: Expected signer address (from gateway notary info)
        expected_label: Describes where the expected address came from, in
            the message for a known notary (see below)
        accept_hint: How to accept that notary, a sentence with `{address}`

    Returns:
        (is_valid, error_message) - error_message is None if valid

    Verification steps:
    1. Find notary signature in document['signatures']
    2. Verify signer matches expected_address
    3. Reconstruct data hash using canonical JSON of document['data']
    4. Reconstruct signed message: "{data_hash}|{timestamp}"
    5. Verify EIP-191 signature using eth_account

    A declared signer other than expected_address gives "Signer mismatch:
    expected <expected>, got <signer>", except when the signer is a known
    Datafund notary (KNOWN_NOTARIES) and the signature is valid for it (the
    data hash matches and the signature recovers to it). The message then
    names that notary and how to accept it (known_notary_message, #320).
    The result is invalid either way.
    """
    # 1. Find notary signature
    malformed = malformed_signatures_reason(document)
    if malformed:
        return False, f"Malformed signatures: {malformed}"
    if not (isinstance(document, dict) and document.get("signatures")):
        return False, "No signatures found in document"

    notary_sig = extract_notary_signature(document)
    if not notary_sig:
        return False, "No notary signature found in document"

    # 2. Verify signer matches expected address
    signer = notary_sig.get("signer", "")
    if signer.lower() != expected_address.lower():
        signer_name = known_notary(signer)
        # Valid for that notary if it were pinned: say so, so that it does
        # not read like tampering. Still invalid (#320).
        if signer_name is not None and verify_notary_signature(document, signer)[0]:
            return False, known_notary_message(signer_name, signer, expected_address,
                                               expected_label, accept_hint)
        return False, f"Signer mismatch: expected {expected_address}, got {signer}"

    # 3. Reconstruct data hash (canonical JSON - sorted keys, no whitespace)
    # `data: null` is a value the gateway signs; only a missing key is missing.
    if "data" not in document:
        return False, "Document missing 'data' field"

    try:
        computed_hash = hashlib.sha256(canonical_json_bytes(document["data"])).hexdigest()
    except (RecursionError, ValueError, TypeError) as e:
        return False, f"Data cannot be serialised as canonical JSON: {e}"

    expected_hash = notary_sig.get("data_hash", "")
    if computed_hash != expected_hash:
        return False, f"Data hash mismatch: computed {computed_hash}, expected {expected_hash}"

    # 4. Reconstruct signed message
    timestamp = notary_sig.get("timestamp", "")
    if not timestamp:
        return False, "Signature missing timestamp"

    message = f"{expected_hash}|{timestamp}"

    # 5. Verify EIP-191 signature
    try:
        from eth_account import Account
        from eth_account.messages import encode_defunct
    except ImportError:
        from .._requirements import INSTALL_ETH_ACCOUNT
        return False, f"eth_account not installed ({INSTALL_ETH_ACCOUNT})"

    signable = encode_defunct(text=message)
    signature = notary_sig.get("signature", "")
    if not signature:
        return False, "Signature missing signature value"

    # Ensure signature has 0x prefix
    if not signature.startswith("0x"):
        signature = f"0x{signature}"

    try:
        recovered = Account.recover_message(signable, signature=signature)
        if recovered.lower() != expected_address.lower():
            return False, f"Signature recovery mismatch: recovered {recovered}, expected {expected_address}"
        return True, None
    except Exception as e:
        return False, f"Signature verification error: {e}"


def extract_notary_signature(document: dict) -> Optional[dict]:
    """
    Extract the notary signature from a signed document.

    Args:
        document: The signed document dict

    Returns:
        The notary signature dict, or None if not found
    """
    if not isinstance(document, dict):
        return None
    signatures = document.get("signatures") or []
    if not isinstance(signatures, list):
        return None
    for sig in signatures:
        if isinstance(sig, dict) and sig.get("type") == "notary":
            return sig
    return None


def malformed_signatures_reason(document) -> Optional[str]:
    """
    Why a document's `signatures` field cannot be checked, or None if it is well formed.

    A present `signatures` field must be a list of objects, and a notary entry
    must not carry non-text `signer`, `signature`, `data_hash` or `timestamp`
    (missing ones are reported by verify_notary_signature). Anything else is
    reported rather than treated as "unsigned" or crashing.
    """
    if not isinstance(document, dict) or "signatures" not in document:
        return None
    signatures = document["signatures"]
    if not isinstance(signatures, list) or not all(isinstance(s, dict) for s in signatures):
        return "'signatures' is not a list of objects"
    for sig in signatures:
        if sig.get("type") == "notary":
            bad = [f for f in ("signer", "signature", "data_hash", "timestamp")
                   if f in sig and not isinstance(sig[f], str)]
            if bad:
                return f"notary signature field(s) {', '.join(bad)} not text"
    return None


def has_notary_signature(document: dict) -> bool:
    """
    Check if a document has a notary signature.

    Args:
        document: The document dict to check

    Returns:
        True if document has a notary signature
    """
    return extract_notary_signature(document) is not None
