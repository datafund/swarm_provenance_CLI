"""Owner proofs for uploads to a stamp you own (#202).

A stamp bought with an x402 payment belongs to the wallet that paid for it,
and the gateway accepts uploads to it only from that wallet. Besides paying
for the upload from that wallet, the owner can upload on the free tier with
a signed owner proof. The gateway (swarm_connect, `verify_owner_proof`)
checks:

- `X-Owner-Timestamp`: Unix seconds, at most 300 seconds from the gateway's
  clock in either direction.
- `X-Owner-Signature`: EIP-191 personal_sign of
  `swarm-connect-owner-upload:<stamp_id in lowercase>:<timestamp>`.

The gateway accepts each proof for one upload. A proof is used up only when
Bee stores the upload, so a request that was refused before that can be sent
again with the same proof while it is fresh. A proof is a bearer credential
for one upload to that stamp: it is not bound to the content, so it must go
only to the gateway the user chose, and it is never printed.
"""
import re
import time
from dataclasses import dataclass, field
from typing import Dict, Optional

from .._requirements import INSTALL_ETH_ACCOUNT
from ..exceptions import OwnerProofError

OWNER_PROOF_PREFIX = "swarm-connect-owner-upload:"
#: The gateway's window (DEBUG_SIG_MAX_AGE_SECONDS): abs(now - timestamp) <= 300
OWNER_PROOF_WINDOW_SECONDS = 300
#: A proof is reused only while it is this far inside the window, so that it
#: does not go stale on its way to the gateway.
OWNER_PROOF_REUSE_MARGIN_SECONDS = 15
OWNER_TIMESTAMP_HEADER = "X-Owner-Timestamp"
OWNER_SIGNATURE_HEADER = "X-Owner-Signature"

_STAMP_ID_RE = re.compile(r"[0-9a-fA-F]{64}")


def owner_proof_message(stamp_id: str, timestamp: int) -> str:
    """The exact text the gateway expects to be signed for an upload to stamp_id.

    Raises:
        ValueError: If stamp_id is not 64 hex digits (no 0x), or timestamp is
            not a non-negative int.
    """
    if not isinstance(stamp_id, str) or not _STAMP_ID_RE.fullmatch(stamp_id):
        raise ValueError("stamp_id must be 64 hex digits, without 0x")
    if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp < 0:
        raise ValueError("timestamp must be a whole number of Unix seconds")
    return f"{OWNER_PROOF_PREFIX}{stamp_id.lower()}:{timestamp}"


@dataclass(frozen=True)
class OwnerProof:
    """A signed owner proof for one upload to one stamp.

    Pass it to `GatewayClient.upload_data`, `upload_data_with_signing` or
    `upload_manifest` as `owner_proof`. To retry a refused upload, pass the
    same object again while `is_fresh()` is true. The signature is left out
    of `repr()`.
    """

    stamp_id: str    # lowercase, as signed
    timestamp: int   # Unix seconds, as signed
    signer: str      # checksummed address of the signing key
    signature: str = field(repr=False)  # 0x-prefixed, 65 bytes

    def headers(self) -> Dict[str, str]:
        """The two request headers that carry the proof."""
        return {OWNER_TIMESTAMP_HEADER: str(self.timestamp), OWNER_SIGNATURE_HEADER: self.signature}

    def age(self, now: Optional[float] = None) -> float:
        """Seconds since the proof's timestamp (negative for a timestamp in the future)."""
        return (time.time() if now is None else now) - self.timestamp

    def is_fresh(self, now: Optional[float] = None,
                 margin: float = OWNER_PROOF_REUSE_MARGIN_SECONDS) -> bool:
        """Whether this computer's clock still puts the proof inside the gateway's window, less margin."""
        return abs(self.age(now)) <= OWNER_PROOF_WINDOW_SECONDS - margin


def _account(private_key: str, key_name: Optional[str] = None):
    """The eth_account account for private_key; OwnerProofError without the key in the message."""
    try:
        from eth_account import Account
    except ImportError:
        raise OwnerProofError("Signing an owner proof needs eth-account. Install it with: "
                              f"{INSTALL_ETH_ACCOUNT}", install=INSTALL_ETH_ACCOUNT) from None
    try:
        return Account.from_key(private_key)
    except Exception:
        # The original error can repeat the key: drop it.
        where = f"The key in {key_name}" if key_name else "The owner proof key"
        raise OwnerProofError(f"{where} is not a valid private key.") from None


def owner_proof_address(private_key: str, key_name: Optional[str] = None) -> str:
    """The address that would sign an owner proof with private_key, without signing.

    Use it to check the key before anything is sent.

    Raises:
        OwnerProofError: If eth-account is not installed, or the key is not valid.
    """
    return _account(private_key, key_name).address


def sign_owner_proof(private_key: str, stamp_id: str, timestamp: Optional[int] = None,
                     key_name: Optional[str] = None) -> OwnerProof:
    """Sign an owner proof for one upload to stamp_id.

    Args:
        private_key: The key of the wallet that owns the stamp (hex, with or
            without 0x).
        stamp_id: The stamp's batch ID (64 hex digits); it is signed in lowercase.
        timestamp: Unix seconds to sign; defaults to now.
        key_name: Where the key came from, for the error message (never the key).

    Raises:
        ValueError: If stamp_id or timestamp is not valid.
        OwnerProofError: If eth-account is not installed, or the key is not valid.
    """
    if timestamp is None:
        timestamp = int(time.time())
    message = owner_proof_message(stamp_id, timestamp)
    account = _account(private_key, key_name)
    from eth_account.messages import encode_defunct

    try:
        signed = account.sign_message(encode_defunct(text=message))
    except Exception:
        where = f"The key in {key_name}" if key_name else "The owner proof key"
        raise OwnerProofError(f"{where} could not sign the owner proof.") from None
    return OwnerProof(stamp_id=stamp_id.lower(), timestamp=timestamp, signer=account.address,
                      signature="0x" + bytes(signed.signature).hex())
