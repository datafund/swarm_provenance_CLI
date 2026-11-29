#!/usr/bin/env python3
"""Pay one x402 v2 request and one x402 v1 request on the staging gateway (#249).

A manual check, not part of the test suite. It spends test USDC on Base
Sepolia from the wallet whose key is in KEY_FILE, at most 0.10 USDC per
payment (two payments).

Usage:

    python scripts/x402_live_check.py KEY_FILE [--gateway-url URL] [--max-pay USD]
                                                [--stamp-id ID]

    KEY_FILE       A file that holds only the hex private key of a test
                   wallet funded with test USDC on Base Sepolia. Keep it
                   outside the repository, with mode 600.
    --gateway-url  The gateway to pay. Default: the staging gateway,
                   https://provenance-gateway.dev.datafund.io. The
                   production gateway is refused, and so is any URL that is
                   not https.
    --max-pay      Auto-pay limit per payment in USD, at most 0.10
                   (default 0.10). A larger payment request is refused
                   before anything is signed.
    --stamp-id     A usable stamp on the gateway for the v1 upload. Without
                   it, the stamp the v2 step takes from the pool is used.

What it does:

1. x402 v2 (protocol v2, PAYMENT-SIGNATURE): POST /api/v1/pool/acquire,
   which takes a small stamp from the gateway's pool.
2. x402 v1 (protocol v1, X-PAYMENT): POST /api/v1/data/ with 32 bytes,
   on that stamp (or --stamp-id).

The network is always base-sepolia. The script prints, for each step, only
the outcome and the settlement transaction hash. It never prints the key or
the wallet address. An error is shown by its type only, because messages can
name the payer.

Needs only this package with its x402 extra: pip install -e .[x402]
Exit code: 0 when both payments succeeded, 1 otherwise, 2 when it refuses to run
(bad arguments, the production gateway or plain http, a limit above 0.10, an
empty or unreadable key file, or a client not set to base-sepolia), with the
reason on stderr.
"""

import argparse
import os
import sys
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

# Run from a checkout without installing the package.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from swarm_provenance_uploader import config  # noqa: E402
from swarm_provenance_uploader.core.gateway_client import GatewayClient  # noqa: E402
from swarm_provenance_uploader.core.x402_client import (  # noqa: E402
    STAGING_GATEWAY_URL,
    normalize_network,
)

NETWORK = "base-sepolia"
MAX_PAY_LIMIT = Decimal("0.10")


def _refuse(message):
    """A usage refusal: the reason on stderr, exit code 2 (as argparse uses)."""
    print(message, file=sys.stderr)
    sys.exit(2)


def _host(url):
    try:
        # "host." is the same host as "host"
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _check_gateway(url):
    """The gateway URL to use, or exit 2: https only, never the production gateway."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        _refuse("Refused: the gateway URL must be an https URL.")
    if _host(url) == _host(config.GATEWAY_DEFAULT_URL):
        _refuse("Refused: this script never pays the production gateway. Use the staging gateway.")
    return url.rstrip("/")


def _check_max_pay(text):
    try:
        value = Decimal(text)
    except InvalidOperation:
        _refuse("Refused: --max-pay must be a number.")
    if not value.is_finite() or value <= 0 or value > MAX_PAY_LIMIT:
        _refuse(f"Refused: --max-pay must be above 0 and at most {MAX_PAY_LIMIT}.")
    return text


def _read_key(path):
    try:
        with open(path, encoding="utf-8") as f:
            key = f.read().strip()
    except OSError as e:
        _refuse(f"Cannot read the key file ({type(e).__name__}).")
    if not key:
        _refuse("The key file is empty.")
    return key


def _client(gateway_url, key, protocol, max_pay, sent):
    if normalize_network(NETWORK) != "base-sepolia":
        _refuse("Refused: the network must be base-sepolia.")
    client = GatewayClient(
        base_url=gateway_url,
        x402_enabled=True,
        x402_private_key=key,
        x402_network=NETWORK,
        x402_protocol=protocol,
        x402_auto_pay=True,
        # No callback: with auto-pay, the limit is a hard cap (refused before signing).
        x402_max_auto_pay_usd=max_pay,
        x402_on_payment_sent=sent.append,
    )
    x402 = client._get_x402_client()
    if x402.network != "base-sepolia" or x402.protocol != protocol:
        _refuse("Refused: the payment client is not set to base-sepolia and the expected protocol.")
    return client


def _report(label, ok, sent, error=None):
    transactions = [p.get("transaction") or "none reported" for p in sent]
    outcome = "paid" if ok else f"failed ({type(error).__name__})" if error else "failed"
    print(f"{label}: {outcome}; transactions: {', '.join(transactions) if transactions else 'none'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Pay one x402 v2 and one x402 v1 request on staging.")
    parser.add_argument("key_file")
    parser.add_argument("--gateway-url", default=STAGING_GATEWAY_URL)
    parser.add_argument("--max-pay", default=str(MAX_PAY_LIMIT))
    parser.add_argument("--stamp-id")
    args = parser.parse_args(argv)

    gateway_url = _check_gateway(args.gateway_url)
    max_pay = _check_max_pay(args.max_pay)
    key = _read_key(args.key_file)
    results = []

    # 1. x402 v2: take a small stamp from the pool.
    sent = []
    stamp_id = args.stamp_id
    try:
        acquired = _client(gateway_url, key, "v2", max_pay, sent).acquire_stamp_from_pool(size="small")
        ok = bool(acquired.success and acquired.batch_id)
        stamp_id = stamp_id or (acquired.batch_id if ok else None)
        _report("v2 (pool acquire)", ok, sent)
    except Exception as e:  # report the type only: messages can name the payer
        ok = False
        _report("v2 (pool acquire)", ok, sent, e)
    results.append(ok)

    # 2. x402 v1: upload 32 bytes on that stamp.
    sent = []
    if not stamp_id:
        print("v1 (upload): skipped; no stamp (pass --stamp-id)")
        results.append(False)
    else:
        try:
            reference = _client(gateway_url, key, "v1", max_pay, sent).upload_data(
                os.urandom(32), stamp_id, content_type="application/octet-stream")
            ok = bool(reference)
            _report("v1 (upload)", ok, sent)
        except Exception as e:
            ok = False
            _report("v1 (upload)", ok, sent, e)
        results.append(ok)

    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
