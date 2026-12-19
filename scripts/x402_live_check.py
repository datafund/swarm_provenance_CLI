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
    --gateway-url  The gateway to pay. Only the staging gateway,
                   https://provenance-gateway.dev.datafund.io (the default),
                   is accepted, with or without a trailing slash. Any other
                   URL is refused: the production gateway, plain http, any
                   other host or port, and a URL with a path, query or
                   user name (#283).
    --max-pay      Auto-pay limit per payment in USD, at most 0.10
                   (default 0.10). A larger payment request is refused
                   before anything is signed.
    --stamp-id     A usable stamp on the gateway for the v1 upload. Without
                   it, the script waits until the stamp that the v2 step
                   bought is usable, and uploads on it. No stamp check
                   starts after 10 minutes; the last one can take up to its
                   own request timeout (10 s to connect, and 10 s for each
                   wait for data from the gateway).

What it does:

1. x402 v2 (protocol v2, PAYMENT-SIGNATURE): POST /api/v1/stamps/, which
   buys a small stamp. This route always asks for a payment when x402 is on.
   The pool (POST /api/v1/pool/acquire) is not used: payment there is
   optional, and on a test network the gateway hands out pool stamps for
   free and never asks for one (#283).
2. x402 v1 (protocol v1, X-PAYMENT): POST /api/v1/data/ with 32 bytes,
   on that stamp (or --stamp-id).

A step is reported as "paid" only when it succeeded, the client sent a
signed payment that the gateway accepted, and the gateway reported a
settlement transaction for every payment sent. A step that succeeded without
a payment reports "failed (no payment requested)"; a payment without a
settlement transaction reports "failed (payment sent; no settlement
transaction reported)". Both count as failures: the script exists to prove
that a payment was made.

The network is always base-sepolia. The script prints, for each step, only
the outcome and the settlement transaction hashes. It never prints the key or
the wallet address. An error is shown by its type only, because messages can
name the payer.

Needs only this package with its x402 extra: pip install -e .[x402]
Exit code: 0 when both steps were paid and settled, 1 otherwise, 2 when it refuses to run
(bad arguments, a gateway URL other than staging, a limit above 0.10, an
empty or unreadable key file, or a client not set to base-sepolia), with the
reason on stderr.
"""

import argparse
import os
import sys
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

# Run from a checkout without installing the package.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))

from swarm_provenance_cli import config  # noqa: E402
from swarm_provenance_cli.core.gateway_client import GatewayClient  # noqa: E402
from swarm_provenance_cli.core.x402_client import (  # noqa: E402
    STAGING_GATEWAY_URL,
    normalize_network,
)

NETWORK = "base-sepolia"
MAX_PAY_LIMIT = Decimal("0.10")
# A bought stamp takes about a minute to become usable: check every 10 s.
# No check starts after STAMP_WAIT_SECONDS.
STAMP_WAIT_SECONDS = 600
STAMP_CHECK_INTERVAL = 10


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


def _host_and_port(url):
    """(lowercased host, port) of a URL; None when it has no host or a bad port."""
    try:
        parsed = urlparse(url)
        return ((parsed.hostname or "").lower(), parsed.port) if parsed.hostname else None
    except ValueError:
        return None


def _check_gateway(url):
    """The staging gateway URL, or exit 2: only the staging gateway is accepted (#283).

    The host and port must be those of STAGING_GATEWAY_URL exactly, after
    lowercasing, so a look-alike such as the staging host with another
    domain after it is refused. A path other than "/", a query, a fragment
    and a user name or password are refused too.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        _refuse("Refused: the gateway URL is not a valid URL.")
    if parsed.scheme != "https" or not parsed.hostname:
        _refuse("Refused: the gateway URL must be an https URL.")
    if _host(url) == _host(config.GATEWAY_DEFAULT_URL):
        _refuse("Refused: this script never pays the production gateway. Use the staging gateway.")
    if (_host_and_port(url) != _host_and_port(STAGING_GATEWAY_URL)
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment):
        _refuse(f"Refused: this script pays only the staging gateway, {STAGING_GATEWAY_URL}.")
    return STAGING_GATEWAY_URL.rstrip("/")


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


def _report(label, ok, sent, error=None, reason=None):
    """Print the step's outcome; True only when a payment was sent and settled (#283).

    sent holds what the x402_on_payment_sent hook got: one entry for each
    signed payment that the gateway accepted and charged to this step, with
    the settlement transaction from X-Payment-Transaction or the payment
    receipt (PAYMENT-RESPONSE for v2, X-PAYMENT-RESPONSE for v1).
    """
    transactions = [p.get("transaction") for p in sent]
    paid = False
    if error is not None:
        outcome = f"failed ({type(error).__name__})"
    elif reason:
        outcome = f"failed ({reason})"
    elif not ok:
        outcome = "failed"
    elif not sent:
        outcome = "failed (no payment requested)"
    elif not all(transactions):
        outcome = "failed (payment sent; no settlement transaction reported)"
    else:
        outcome, paid = "paid", True
    line = f"{label}: {outcome}"
    if sent:
        line += "; transactions: " + ", ".join(t or "none reported" for t in transactions)
    print(line)
    return paid


def _wait_until_usable(client, stamp_id):
    """True once the gateway says the stamp is usable; False at the deadline.

    No check starts after STAMP_WAIT_SECONDS. The last one can still take
    up to its own request timeout.
    """
    deadline = time.monotonic() + STAMP_WAIT_SECONDS
    while True:
        stamp = client.get_stamp(stamp_id)
        # Only the usable flag decides; the gateway may send it as null
        if stamp is not None and stamp.usable is True:
            return True
        if time.monotonic() + STAMP_CHECK_INTERVAL >= deadline:
            return False
        time.sleep(STAMP_CHECK_INTERVAL)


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

    # 1. x402 v2: buy a small stamp. Not the pool: on a test network it is
    # free and never asks for a payment (#283).
    sent = []
    bought = None
    try:
        bought = _client(gateway_url, key, "v2", max_pay, sent).purchase_stamp(size="small")
        results.append(_report("v2 (stamp purchase)", bool(bought), sent))
    except Exception as e:  # report the type only: messages can name the payer
        results.append(_report("v2 (stamp purchase)", False, sent, e))

    # 2. x402 v1: upload 32 bytes on that stamp (or --stamp-id).
    sent = []
    stamp_id = args.stamp_id or bought
    if not stamp_id:
        print("v1 (upload): skipped; no stamp (pass --stamp-id)")
        results.append(False)
    else:
        try:
            client = _client(gateway_url, key, "v1", max_pay, sent)
            if not args.stamp_id and not _wait_until_usable(client, stamp_id):
                results.append(_report("v1 (upload)", False, sent, reason="stamp not usable"))
            else:
                reference = client.upload_data(
                    os.urandom(32), stamp_id, content_type="application/octet-stream")
                results.append(_report("v1 (upload)", bool(reference), sent))
        except Exception as e:
            results.append(_report("v1 (upload)", False, sent, e))

    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
