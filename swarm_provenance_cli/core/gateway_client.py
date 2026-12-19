"""
Client for provenance-gateway.datafund.io API.

This client interfaces with the gateway API which provides a simpler
interface to Swarm without requiring a local Bee node.

Supports x402 pay-per-request payments when enabled.
"""

import base64
import inspect
import ipaddress
import json
import requests
import os
import re
import time
import unicodedata
import uuid
import warnings
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Callable, List, Optional, Tuple, Union
from urllib.parse import unquote_plus, urljoin, urlparse

from ..exceptions import (
    GatewayHTTPError,
    IdempotencyKeyError,
    InsecureGatewayWarning,
    PaymentDeliveredNotStoredError,
    PaymentOutcomeUnknownError,
    PaymentRejectedError,
    PaymentRequiredError,
    X402VersionUnsupportedError,
    PaymentSettledNotDeliveredError,
    PaymentResultUnreadableError,
    StampPurchasePendingError,
    PoolNotEnabledError,
    PoolEmptyError,
    PoolAcquisitionError,
    StampNotFoundError,
    NotaryNotEnabledError,
    NotaryNotConfiguredError,
    InvalidDocumentFormatError,
)
from .x402_client import _validation_failure, gateway_default_network, normalize_network
from ..chain.redact import redact_gateway_text, redact_gateway_url, redact_url
from pydantic import ValidationError as _PydanticValidationError
from ..models import (
    StampDetails,
    StampListResponse,
    StampPurchaseResponse,
    StampExtensionResponse,
    DataUploadResponse,
    WalletResponse,
    ChequebookResponse,
    X402PaymentResponse,
    PoolStatusResponse,
    AcquireStampResponse,
    PoolStampInfo,
    StampHealthCheckResponse,
    NotaryInfoResponse,
    NotaryStatusResponse,
    SignedDocumentResponse,
    ManifestUploadResponse,
    ManifestUploadTiming,
)


IDEMPOTENCY_HEADER = "Idempotency-Key"


class _BuiltInLimit:
    """The x402_max_auto_pay_usd default: 1.00, not set by the caller (#257)."""

    def __repr__(self):
        return "1.00 (built-in)"


_BUILT_IN_LIMIT = _BuiltInLimit()


def is_valid_idempotency_key(key: str) -> bool:
    """The gateway's rule: 1-255 printable ASCII characters."""
    return 0 < len(key) <= 255 and key.isascii() and key.isprintable()


# A plain decimal or scientific number in ASCII digits. Decimal() also accepts
# underscores (0_30 is 30) and non-ASCII digits, so a typo could raise the limit.
_AUTO_PAY_LIMIT_RE = re.compile(r"\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*", re.ASCII)


def parse_auto_pay_limit(limit) -> Decimal:
    """
    The auto-pay limit (USD) as an exact Decimal.

    A float is converted through its shortest decimal form, so 0.30 becomes
    Decimal("0.30") and a payment of exactly 0.30 USDC is within the limit.
    Text must be a plain decimal or scientific number in ASCII digits
    (surrounding whitespace allowed): no underscores, no other digits.

    Raises:
        ValueError: If the limit is not a number, or is NaN, infinite or negative.
    """
    try:
        if isinstance(limit, bool) or limit is None:  # True would read as 1
            raise TypeError
        text = str(limit)
        if not _AUTO_PAY_LIMIT_RE.fullmatch(text):
            raise ValueError
        value = Decimal(text)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"x402_max_auto_pay_usd must be a number, got {limit!r}") from None
    if not value.is_finite() or value < 0:
        raise ValueError(
            f"x402_max_auto_pay_usd must be a finite number of 0 or more, got {limit!r}")
    return value.copy_abs()  # exact (abs() rounds to 28 digits); -0.0 becomes 0


def format_auto_pay_limit(limit: Decimal, places: int = 6) -> str:
    """
    The auto-pay limit as text, without the Decimal context's rounding.

    `places` decimals below 1e15, or every decimal digit when `places` would
    round the limit (0.2999999 is not shown as 0.300000); from 1e15, and for
    a positive limit below 1e-15, every digit in scientific notation (1E+30,
    1E-16), so a huge or tiny limit neither fails nor prints hundreds of
    digits (#236: 1e-100000000 would otherwise be about 100 MB of text).
    """
    if limit and (limit.adjusted() >= 15 or limit.adjusted() < -15):
        return f"{limit:E}"
    text = f"{limit:.{places}f}"
    return text if Decimal(text) == limit else f"{limit:f}"


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_insecure_gateway_url(url: str) -> bool:
    """True for a plain-http URL that is not on this machine (loopback)."""
    parsed = urlparse(url)
    return parsed.scheme == "http" and not _is_loopback_host(parsed.hostname or "")


def gateway_request_url(base_url: str, path: str, params=None) -> str:
    """The URL of a request to the gateway at ``base_url`` (#314).

    The gateway URL's scheme, user info, host, port and path, then ``path``,
    whether or not the gateway path ends in a slash. The query is the query
    of ``path`` (if any), then ``params``, encoded exactly as ``requests``
    encodes ``params=``, then the gateway URL's query parameters as written.
    When both have a parameter of the same name (compared percent-decoded),
    the request's value is sent and the gateway's is left out. A fragment is
    dropped. For a gateway URL without a query this is the URL that
    ``urljoin(base_url + "/", path)`` with ``params=`` gave before.

    Send the result without ``params=``: requests would add them again.
    """
    base = base_url.partition("#")[0]
    prefix, _, gateway_query = base.partition("?")
    # An API path may carry its own query: it comes first, as with params=
    api_path, _, path_query = path.partition("?")
    url = prefix.rstrip("/") + "/" + api_path.lstrip("/")
    # The function PreparedRequest.prepare_url uses for params=, so the
    # encoding is the same (tests/test_gateway_request_url.py pins it)
    params_query = requests.models.RequestEncodingMixin._encode_params(params) if params else ""
    if isinstance(params_query, bytes):
        params_query = params_query.decode("utf-8")
    own_query = "&".join(part for part in (path_query, params_query) if part)
    own_names = {unquote_plus(pair.partition("=")[0]) for pair in own_query.split("&") if pair}
    kept = [pair for pair in gateway_query.split("&")
            if pair and unquote_plus(pair.partition("=")[0]) not in own_names]
    query = "&".join(part for part in [own_query, *kept] if part)
    return f"{url}?{query}" if query else url


def _strip_path_slashes(url: str) -> str:
    """``url`` without trailing slashes on its path; the query and fragment are kept as written (#314)."""
    cut = min((i for i in (url.find("?"), url.find("#")) if i >= 0), default=len(url))
    return url[:cut].rstrip("/") + url[cut:]


def _sanitize_gateway_text(text: Optional[str], limit: int = 80) -> Optional[str]:
    """Gateway-authored text made safe to show next to a payment prompt.

    Control characters (which could redraw the terminal) and invisible
    formatting characters (bidi overrides, zero-width) are dropped,
    whitespace is collapsed and the result is truncated.
    """
    if not text:
        return None
    text = "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf") else ch for ch in str(text)
    )
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text or None


def gateway_error_text(error, gateway_url: Optional[str]) -> str:
    """The text of ``error`` (an exception or a string) to redact and print (#275).

    A pydantic ValidationError repeats the gateway's values (input_value=...),
    shortened in the middle, so the start and end of a secret path segment
    would survive the redaction. When the gateway URL has something to hide,
    it is described by its failing fields only, also where an error repeats
    the text of a ValidationError in its __cause__ or __context__ chain;
    otherwise str(error).
    """
    text = str(error)
    if not isinstance(error, BaseException) or redact_gateway_url(gateway_url) == gateway_url:
        return text
    seen, link = set(), error
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        if isinstance(link, _PydanticValidationError):
            shown = f"{link.title} {_validation_failure(link)}"
            text = shown if link is error else text.replace(str(link), shown)
        link = link.__cause__ or link.__context__
    return text


def _same_host(url_a: Optional[str], url_b: Optional[str]) -> bool:
    """Whether two URLs name the same host (letter case, port and path ignored)."""
    host_a = urlparse(url_a or "").hostname
    return bool(host_a) and host_a == urlparse(url_b or "").hostname


def free_tier_alternatives(code: Optional[str], resets_at: Optional[str],
                           gateway_url: Optional[str], free_tier_used: bool = True) -> List[str]:
    """What to do instead when the free tier cannot get past a 402 (#254).

    Waiting, when the allowance resets; a direct purchase, for a spent pool
    allowance (DAILY_STAMP_ALLOWANCE_*), because that is not drawn from it
    (with --free when the request did not use the free tier yet: with x402
    off, an unpaid direct purchase needs it); and the staging gateway,
    unless gateway_url is already on that host. resets_at must already be
    cleaned. Paying is not one of these: see paying_instead_warning().
    """
    from .x402_client import STAGING_GATEWAY_URL

    allowance = bool(code) and code.startswith("DAILY_STAMP_ALLOWANCE_")
    ways = []
    if resets_at:
        ways.append(f"wait until the allowance resets at {resets_at}")
    elif allowance:
        ways.append("wait until the daily allowance resets")
    if allowance:
        how = "without --usePool" if free_tier_used else "with --free, without --usePool"
        ways.append(f"buy a stamp directly {how} (a direct purchase is not "
                    "drawn from the pool allowance)")
    if not _same_host(gateway_url, STAGING_GATEWAY_URL):
        ways.append(f"test on the staging gateway (--gateway-url {STAGING_GATEWAY_URL})")
    return ways


# The first suggestion for a 402 that the free tier can get past (#254)
USE_FREE_TIER = "Use --free for the free tier."


def paying_instead_warning(offers_mainnet: bool, flag: Optional[str] = "--x402",
                           x402_version: Optional[int] = None) -> str:
    """The real-money warning that goes with paying through --x402 instead (#254).

    flag is how paying is named: "--x402", or with the protocol setting that
    pays the offered x402 version, such as "--x402 --x402-protocol v2 (or auto)".
    None when the text right before it already names the way to pay: the
    warning then says "Paying that way" and does not repeat the flag.
    x402_version names what costs money without a flag ("Paying with x402
    v2"), for a warning that may not directly follow the way to pay.
    """
    if x402_version is not None:
        how = f"Paying with x402 v{x402_version}"
    else:
        how = "Paying that way" if flag is None else f"Paying with {flag} instead"
    if offers_mainnet:
        return f"{how} spends real USDC on Base mainnet."
    return f"{how} spends USDC; on Base mainnet that is real money."


def _offers_mainnet(accepts) -> bool:
    """Whether a payment option in accepts is on Base mainnet (v1 'base' or CAIP-2 eip155:8453)."""
    from .x402_client import normalize_network

    return any(isinstance(opt, dict) and normalize_network(opt.get("network")) == "base"
               for opt in accepts or [])


def _gateway_identifier(value) -> Optional[str]:
    """A gateway-sent identifier (transaction, nonce) cleaned for the payment report.

    Values that are not strings are ignored (None), so the caller's own value is kept.
    """
    return _sanitize_gateway_text(value) if isinstance(value, str) else None


def _offered_amounts(body, headers, accepts: list, protocol: str = "auto") -> Tuple[list, list]:
    """(amounts, payment options) of a 402 shown while x402 is off (#248, #249).

    The offer that would be paid with x402 on, by the same rule as
    X402Client.payable_requirements() for `protocol`: with "auto" or "v2",
    the PAYMENT-REQUIRED header when it is usable, else the body; with "v1",
    the v1 body when there is one, with the body's raw offers as the payment
    options. When neither can be parsed, the body's raw offers are shown,
    with a v2 offer's `amount`.
    """
    from .x402_client import parse_payment_required

    def parsed(*args):
        try:
            return parse_payment_required(*args)
        except PaymentRequiredError:
            return None

    requirements = parsed(body, headers)
    if protocol == "v1" and requirements is not None and requirements.x402Version != 1:
        v1 = parsed(body)
        if v1 is not None and v1.x402Version == 1 and v1.accepts:
            requirements = v1
    if requirements is not None and requirements.accepts:
        amounts = [option.maxAmountRequired for option in requirements.accepts]
        if requirements.x402Version == 1:
            return amounts, accepts or [o.model_dump(exclude_none=True) for o in requirements.accepts]
        return amounts, [o.model_dump(exclude_none=True) for o in requirements.accepts]
    amounts = [opt.get("maxAmountRequired", opt.get("amount", "?")) if isinstance(opt, dict) else "?"
               for opt in accepts]
    return amounts, accepts


def _offered_versions(body, headers) -> set:
    """The x402 versions a 402 offers: 2 for a usable v2 header or v2 body, 1 for a v1 body with offers."""
    from .x402_client import parse_payment_required

    versions = set()
    for args in ((body, headers), (body,)):
        try:
            requirements = parse_payment_required(*args)
        except PaymentRequiredError:
            continue
        if requirements.accepts:
            versions.add(requirements.x402Version)
    return versions


def _generic_reason(message) -> bool:
    """Whether a gateway reason is only the generic "Payment required", which
    would repeat the "Payment required" the message starts with (#248, #249)."""
    return not message or message.strip().rstrip(".").lower() == "payment required"


def _x402_v2_only_error(amounts, accepts, code, message, resets_at,
                        free_tier_used: bool, refusal: Optional[str] = None,
                        offered_version: Optional[int] = None,
                        protocol: Optional[str] = None) -> X402VersionUnsupportedError:
    """The error for a 402 that does not offer the x402 version the protocol
    setting requires (#248, #249): `refusal` is payable_requirements()'s text.

    It keeps the gateway's code, reason and reset time (#139), and offers
    --free only where the free tier can get past the 402. With x402 off a
    v2-only 402 is not refused (the client pays v2), so this is used with
    x402 on.
    """
    resets_at = _sanitize_gateway_text(str(resets_at), limit=64) if resets_at else None
    error = X402VersionUnsupportedError("", payment_options=accepts, code=code,
                                        gateway_message=message, resets_at=resets_at,
                                        free_tier_used=free_tier_used,
                                        offered_version=offered_version, protocol=protocol)
    text = "Payment required" + (f" ({code})" if code else "")
    # The gateway's generic "Payment required" would only repeat the head
    reason = None if _generic_reason(message) else message
    if (code or free_tier_used) and reason:
        text += f": {reason}"
    head = f"{text.rstrip('.')}. " if code or (free_tier_used and reason) else ""
    if refusal is None:
        refusal = (f"Offered amounts: {amounts}. The gateway does not offer the x402 version "
                   "the protocol setting requires. Nothing was signed.")
    others = []
    if error.free_tier_helps:
        others.append("use --free for the free tier")
    if resets_at:
        others.append(f"wait until the allowance resets at {resets_at}")
    way = f" Or {', or '.join(others)}." if others else ""
    # The refusal names --x402-protocol: the real-money warning names the x402
    # version, not the setting, and comes before the other alternatives (#254)
    if offered_version in (1, 2):
        way = " " + paying_instead_warning(_offers_mainnet(accepts), x402_version=offered_version) + way
    # summary: the message without the advice, for a caller that gives its own
    # (the CLI, whose advice line states which x402 version the gateway takes).
    # That leaves only the fact that payable_requirements() signed nothing.
    error.summary = f"{head}Nothing was signed."
    error.args = (f"{head}{refusal}{way}",)
    return error


class GatewayClient:
    """Client for provenance-gateway.datafund.io API.

    Supports optional x402 payment integration for pay-per-request mode.
    When x402 is enabled, protected endpoints (stamp purchase, data upload)
    will automatically handle 402 Payment Required responses.
    """

    DEFAULT_URL = "https://provenance-gateway.datafund.io"
    DEFAULT_MAX_AUTO_PAY_USD = "1.00"

    # (connect, read) timeout for requests that may carry a payment. The read
    # timeout must outlast the gateway's own work after settling: for a paid
    # stamp purchase that is the settlement, up to 120 s waiting on Bee and up
    # to 30 s looking the batch up afterwards. A client that gives up first sees
    # a failure for a request that was paid and usually delivered. The connect
    # timeout stays short: a gateway that cannot be reached was never paid.
    PAID_REQUEST_TIMEOUT = (10, 240)

    # How long to keep retrying a paid request the gateway answers with
    # IDEMPOTENCY_KEY_IN_PROGRESS (the first request with the key is still
    # running) or IDEMPOTENCY_UNAVAILABLE. Each retry carries the same key and a
    # new authorization, and the gateway settles at most one of them.
    IDEMPOTENT_RETRY_WINDOW = 300
    IDEMPOTENCY_UNAVAILABLE_RETRIES = 3
    # The gateway releases an authorization it answers with IN_PROGRESS or
    # UNAVAILABLE, so retries resend it; a new one is signed only after an
    # attempt whose own outcome is unknown, or when it is about to expire.
    # Each signature is valid for the full amount, so their number is capped.
    MAX_SIGNATURES_PER_OPERATION = 3
    RESIGN_BEFORE_EXPIRY_SECONDS = 60

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        x402_enabled: bool = False,
        x402_private_key: Optional[str] = None,
        x402_network: Optional[str] = None,
        x402_auto_pay: bool = False,
        x402_max_auto_pay_usd: Union[float, int, str, Decimal] = _BUILT_IN_LIMIT,
        x402_payment_callback: Optional[Callable[..., bool]] = None,
        free_tier: bool = False,
        x402_on_payment_sent: Optional[Callable[[dict], None]] = None,
        x402_expected_pay_to: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        idempotency_key_given: Optional[bool] = None,
        x402_protocol: Optional[str] = None,
    ):
        """
        Initialize the gateway client.

        Args:
            base_url: Gateway URL. Defaults to provenance-gateway.datafund.io
            api_key: Optional API key for authentication (future use)
            x402_enabled: Enable x402 payment support
            x402_private_key: Private key for signing payments
            x402_network: Network for payments ('base-sepolia' or 'base'). If
                          None, it follows the gateway: 'base' for the
                          production gateway, 'base-sepolia' for any other.
            x402_auto_pay: Auto-pay without prompting (up to max amount)
            x402_max_auto_pay_usd: Maximum auto-pay amount in USD. With auto-pay
                                   and no callback this is a hard cap: a larger
                                   amount is refused before anything is signed.
                                   Compared exactly, as the decimal value
                                   written (0.30 allows 0.30 USDC). Must be
                                   finite and not negative. Left out, it is
                                   the built-in 1.00, which does not count
                                   as set: on Base mainnet, auto-pay is
                                   refused unless a limit above 0 is passed
                                   here (#257).
            x402_payment_callback: Optional callback for payment confirmation,
                                   asked for any amount not auto-paid.
                                   Called with (amount_usd, description) -> bool;
                                   a callback with a parameter named `option`
                                   gets the X402PaymentOption (network, payTo,
                                   asset) as well, as a keyword argument.
            free_tier: Send X-Payment-Mode: free header (rate-limited)
            x402_on_payment_sent: Optional hook called with the payment's details
                                  (payer, nonce, amount, amount_usd, pay_to,
                                  network, transaction) once a signed payment has
                                  been sent and not refused: not for a 402, nor
                                  for an answer the gateway sends before it
                                  settles the payment (#215).
            x402_expected_pay_to: Only sign payments to this address (falls back
                                  to the X402_EXPECTED_PAY_TO env var).
            idempotency_key: Idempotency-Key sent with every paid request. The
                             gateway scopes it to (payer, method, path), so one
                             key can serve one command's stamp purchase and
                             upload. Pass the key of an earlier run to have a
                             retry answered from that run's result instead of
                             charged again. If None, each paid operation gets
                             a fresh random key.
            idempotency_key_given: Whether a person chose `idempotency_key`
                                   (so a key refused as reused is their
                                   mistake, not a bug). Defaults to whether
                                   idempotency_key was passed.
            x402_protocol: Which x402 version pays (#249): 'auto' (v2 when the
                           gateway offers it, else v1), 'v1' or 'v2'. Falls
                           back to the X402_PROTOCOL env var, then 'auto'.

        Raises:
            ValueError: If x402_max_auto_pay_usd is not a number, or is NaN,
                        infinite or negative.

        Warns:
            InsecureGatewayWarning: If x402 is enabled and the gateway URL is
                                    plain http on a non-loopback host.
        """
        # Only the path loses its trailing slashes: a query value may end in one (#314)
        self.base_url = _strip_path_slashes(base_url or os.getenv("PROVENANCE_GATEWAY_URL", self.DEFAULT_URL))
        self.api_key = api_key or os.getenv("PROVENANCE_GATEWAY_API_KEY")
        self.free_tier = free_tier

        # x402 configuration
        self.x402_enabled = x402_enabled
        self._x402_private_key = x402_private_key  # gitleaks:allow (a variable name, not a key)
        # No network set: the one the gateway charges on (#257)
        self._x402_network = x402_network or gateway_default_network(self.base_url)
        self._x402_auto_pay = x402_auto_pay
        cap_given = x402_max_auto_pay_usd is not _BUILT_IN_LIMIT
        self._x402_max_auto_pay_usd = parse_auto_pay_limit(
            x402_max_auto_pay_usd if cap_given else self.DEFAULT_MAX_AUTO_PAY_USD)
        # Only a limit given here, above 0, allows auto-pay on Base mainnet (#257)
        self._x402_auto_pay_cap_set = cap_given and self._x402_max_auto_pay_usd > 0
        self._x402_payment_callback = x402_payment_callback
        self._x402_on_payment_sent = x402_on_payment_sent
        self._x402_expected_pay_to = x402_expected_pay_to
        self._x402_client = None  # Lazy initialization
        if idempotency_key is not None and not is_valid_idempotency_key(idempotency_key):
            raise ValueError("Idempotency-Key must be 1-255 printable ASCII characters")
        self.idempotency_key = idempotency_key
        self._idempotency_key_given = (idempotency_key is not None if idempotency_key_given is None
                                       else idempotency_key_given)
        self._x402_protocol = x402_protocol

        if self.x402_enabled and is_insecure_gateway_url(self.base_url):
            warnings.warn(
                f"x402 payments are enabled but the gateway URL {redact_gateway_url(self.base_url)} is plain "
                "http: the payment request (amount, recipient) can be altered in transit. "
                "Use https.",
                InsecureGatewayWarning,
                stacklevel=2,
            )

    def _get_x402_client(self):
        """Get or create the x402 client (lazy initialization)."""
        if self._x402_client is None and self.x402_enabled:
            from .x402_client import X402Client
            self._x402_client = X402Client(
                private_key=self._x402_private_key,
                network=self._x402_network,
                expected_pay_to=self._x402_expected_pay_to,
                protocol=self._x402_protocol,
            )
        return self._x402_client

    def _get_headers(self) -> dict:
        """Get default headers for requests."""
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.free_tier:
            headers["X-Payment-Mode"] = "free"
        return headers

    def _redact(self, text) -> str:
        """``text`` without the secret parts of the gateway URL (#275).

        Credentials, path and query of base_url are removed from messages and
        debug lines; for a gateway URL with nothing to hide the text is unchanged.
        ``text`` may be an exception: see gateway_error_text.
        """
        return redact_gateway_text(gateway_error_text(text, self.base_url), self.base_url) or ""

    def _clean(self, text, limit: int = 80) -> Optional[str]:
        """Gateway-authored text, first without the gateway URL's secret parts
        (#275), then cleaned and cut (_sanitize_gateway_text).

        Redacting before the cut matters: a path cut to length no longer
        matches the path it has to hide.
        """
        if not text:  # as _sanitize_gateway_text: [], {}, 0 and False give the caller's fallback
            return None
        return _sanitize_gateway_text(self._redact(text), limit=limit)

    def _make_url(self, path: str, params=None) -> str:
        """The URL of a request to ``path`` with ``params`` (see gateway_request_url).

        Every request to the gateway is sent to this URL, without ``params=``.
        Without ``params``, it is the URL shown in the debug ``URL:`` lines.
        """
        return gateway_request_url(self.base_url, path, params)

    def _should_auto_pay(self, amount_usd) -> bool:
        """Check if amount (USD, float or Decimal) is within the exact auto-pay limit."""
        return bool(self._x402_auto_pay and amount_usd <= self._x402_max_auto_pay_usd)

    def _handle_402_response(
        self,
        response: requests.Response,
        verbose: bool = False,
        method: Optional[str] = None,
        url: Optional[str] = None,
    ) -> Tuple[str, str]:
        """
        Handle a 402 Payment Required response: approve and sign one payment.

        Returns:
            Tuple of (payment_header, amount_usd_formatted)
        """
        payment_header, amount_usd, _ = self._approve_payment(response, verbose, method, url)
        return payment_header, amount_usd

    def _approve_payment(
        self,
        response: requests.Response,
        verbose: bool = False,
        method: Optional[str] = None,
        url: Optional[str] = None,
    ) -> Tuple[str, str, object]:
        """
        Handle a 402 Payment Required response.

        Args:
            response: The 402 response from the server
            verbose: Enable debug output
            method: Method of the request being paid for (shown to the user)
            url: URL of the request being paid for, before any redirect

        Returns:
            Tuple of (payment_header, amount_usd_formatted, approved X402PaymentOption)

        Raises:
            PaymentRequiredError: If x402 not enabled or payment not confirmed
        """
        if not self.x402_enabled:
            # Parse 402 response for useful error message
            accepts, resets_at, raw_body = [], None, None
            try:
                body = raw_body = response.json()
                if isinstance(body, dict):
                    resets_at = body.get("resets_at")
                    # Unwrap detail wrapper from new gateway format
                    if isinstance(body.get("detail"), dict):
                        body = body["detail"]
                    accepts = body.get("accepts") or []
                    resets_at = resets_at or body.get("resets_at")
            except ValueError:
                pass
            if not isinstance(accepts, list):
                accepts = []
            # The offer that would be paid, by the protocol setting (#248, #249).
            # Both x402 versions can be paid, so --x402 is the way forward for
            # a v2-only 402 too.
            from .x402_client import parse_protocol
            protocol = parse_protocol(self._x402_protocol if self._x402_protocol is not None
                                      else os.getenv("X402_PROTOCOL")) or "auto"
            amounts, accepts = _offered_amounts(raw_body, response.headers, accepts, protocol)
            # With v1 or v2 set and only the other version offered, --x402 alone
            # would be refused: name the setting that pays it (#249). The
            # amounts are then those of the offer the 402 has.
            offered = _offered_versions(raw_body, response.headers)
            protocol_hint = None
            if protocol in ("v1", "v2") and len(offered) == 1 and int(protocol[1]) not in offered:
                protocol_hint = f"--x402-protocol v{offered.pop()} (or auto)"
            x402_flag = f"--x402 {protocol_hint}" if protocol_hint else "--x402"
            offers_mainnet = _offers_mainnet(accepts)
            # --free first where it can help; --x402 only with the real-money warning (#254)
            free_first = f"{USE_FREE_TIER} {paying_instead_warning(offers_mainnet, x402_flag)}"
            # A 402 with the gateway's own code (#139), for example a spent
            # pool allowance: say what it is, and offer --free only if the
            # free tier can get past it. An ordinary payment request has the
            # placeholder HTTP_402, which _gateway_error drops. A 402 to a
            # request already on the free tier (e.g. free tier disabled) is
            # the same: show the gateway's reason, and --free cannot help.
            code, message = self._gateway_error(response)
            if _generic_reason(message):
                message = None  # it would only repeat "Payment required"
            if code or self.free_tier:
                resets_at = _sanitize_gateway_text(str(resets_at), limit=64) if resets_at else None
                error = PaymentRequiredError("", payment_options=accepts, code=code,
                                             gateway_message=message, resets_at=resets_at,
                                             free_tier_used=bool(self.free_tier),
                                             offers_mainnet=offers_mainnet)
                error.protocol_hint = protocol_hint
                if error.free_tier_helps:
                    hint = free_first
                else:
                    # The free tier is no way forward (#254): what is, and
                    # paying only with the real-money warning.
                    ways = free_tier_alternatives(code, resets_at, self.base_url,
                                                  free_tier_used=bool(self.free_tier))
                    hint = ((f"Instead: {'; or '.join(ways)}. " if ways else "")
                            + paying_instead_warning(offers_mainnet, x402_flag))
                # A full stop between the gateway's reason and the hint, never two
                reason = (f": {message}" + ("" if message.rstrip()[-1:] in ".!?" else ".")
                          if message else ".")
                error.args = ("Payment required" + (f" ({code})" if code else "")
                              + reason + f" {hint}",)
                raise error
            if accepts:
                error = PaymentRequiredError(
                    f"Payment required (amounts: {amounts}). {free_first}",
                    payment_options=accepts, offers_mainnet=offers_mainnet,
                )
                error.protocol_hint = protocol_hint
                raise error
            raise PaymentRequiredError(f"Payment required. {free_first}")

        x402_client = self._get_x402_client()

        # Parse the 402 response. With a PAYMENT-REQUIRED header (#248) the
        # body is not needed to read the offer.
        try:
            body = response.json()
        except ValueError as e:
            if response.headers.get("PAYMENT-REQUIRED") is None:
                raise PaymentRequiredError(f"Invalid 402 response: {e}")
            body = None

        if verbose:
            print(f"DEBUG: Received 402 Payment Required")
            print(f"DEBUG: Payment options: {self._redact(body)}")

        # Parse and select payment option
        requirements = x402_client.parse_402_response(body, headers=response.headers, gateway_url=self.base_url)
        # The one place that chooses the x402 version paid (#249). A refusal
        # keeps the gateway's code, reason and reset time (#139, #248).
        try:
            requirements = x402_client.payable_requirements(requirements, body)
        except X402VersionUnsupportedError as e:
            raise self._v2_only_paid_error(response, body, e) from None
        option = x402_client.select_payment_option(requirements, gateway_url=self.base_url)
        amount_usd = x402_client.format_amount_usd(option.maxAmountRequired)
        # Exact, and no float overflow for an absurdly long amount. Built from
        # a string: scaleb() would round to the 28-digit Decimal context (#152).
        amount_float = Decimal(f"{int(option.maxAmountRequired)}E-6")

        if verbose:
            print(f"DEBUG: Selected payment option: {amount_usd} on {_sanitize_gateway_text(option.network)}")

        # Real USDC: auto-pay needs a limit set on purpose, not the built-in
        # one. Refused before anything is signed, also with a callback (#257).
        if (self._x402_auto_pay and not self._x402_auto_pay_cap_set
                and normalize_network(option.network) == "base"):
            raise PaymentRequiredError(
                f"Auto-pay of {amount_usd} refused: auto-pay on Base mainnet (real USDC) needs a "
                "per-payment limit above 0 set explicitly with --max-pay or X402_MAX_AUTO_PAY_USD "
                "(x402_max_auto_pay_usd in the library); the built-in limit does not count. "
                "Nothing was signed. Without auto-pay, each payment is asked for in a prompt.",
                payment_options=[option.model_dump()],
            )

        # Check if we should auto-pay or need confirmation
        if not self._should_auto_pay(amount_float):
            if self._x402_payment_callback:
                if not self._confirm_payment(amount_usd, option, method, url):
                    raise PaymentRequiredError(
                        f"Payment of {amount_usd} declined by user",
                        payment_options=[option.model_dump()],
                    )
            elif self._x402_auto_pay:
                # Above the auto-pay limit and nobody to ask: the limit is a
                # hard cap, so refuse before anything is signed.
                raise PaymentRequiredError(
                    f"Payment of {amount_usd} exceeds the auto-pay limit of "
                    f"${format_auto_pay_limit(self._x402_max_auto_pay_usd)}; nothing was signed. "
                    "Raise the limit or confirm the payment interactively.",
                    payment_options=[option.model_dump()],
                )
            else:
                # No callback and not auto-pay mode - raise for CLI to handle
                raise PaymentRequiredError(
                    f"Payment required: {amount_usd}. Use --auto-pay or confirm payment.",
                    payment_options=[option.model_dump()],
                )

        # Sign and create payment header
        payment_header = x402_client.sign_payment(option)

        if verbose:
            print(f"DEBUG: Payment signed, header length: {len(payment_header)}")

        return payment_header, amount_usd, option

    def _v2_only_paid_error(self, response, body, refused) -> X402VersionUnsupportedError:
        """payable_requirements()'s refusal (either direction, #249) with the
        gateway's code, reason and reset time (#248)."""
        code, message = self._gateway_error(response)
        resets_at = None
        if isinstance(body, dict):
            detail = body.get("detail")
            resets_at = body.get("resets_at") or (detail.get("resets_at") if isinstance(detail, dict) else None)
        amounts = [o.get("maxAmountRequired", "?") if isinstance(o, dict) else "?"
                   for o in refused.payment_options]
        return _x402_v2_only_error(amounts, refused.payment_options, code, message, resets_at,
                                   bool(self.free_tier), refusal=str(refused),
                                   offered_version=getattr(refused, "offered_version", None),
                                   protocol=getattr(refused, "protocol", None))

    @staticmethod
    def _describe_request(option, method: Optional[str] = None, url: Optional[str] = None,
                          redact=None) -> str:
        """
        What a payment is for, as shown to the user.

        Led by the request this client is paying for (method and path, as the
        client sends it, not where a redirect ended up), which the gateway
        cannot change. The gateway's own description follows, cleaned and
        marked as the gateway's words, so it cannot pose as the prompt.
        """
        if isinstance(method, str) and isinstance(url, str):
            described = f"{method} {urlparse(url).path or '/'}"
        else:
            resource = redact(option.resource) if redact and option.resource else option.resource
            described = f"API request to {_sanitize_gateway_text(resource) or 'unknown resource'}"
        # redact: removes the gateway URL's secret parts before the text is cut (#275)
        description = redact(option.description) if redact and option.description else option.description
        note = _sanitize_gateway_text(description)
        if note:
            described += f' (gateway says: "{note}")'
        return described

    def _confirm_payment(self, amount_usd: str, option, method: Optional[str] = None,
                         url: Optional[str] = None) -> bool:
        """Ask the payment callback, passing the option if it accepts one."""
        callback = self._x402_payment_callback
        # The path holds the gateway URL's own path, which may be secret (#275)
        description = self._redact(self._describe_request(option, method, url, redact=self._redact))
        try:
            params = inspect.signature(callback).parameters.values()
            # Only a callback that names an `option` parameter gets it; one with
            # **kwargs may forward them somewhere that does not expect it.
            takes_option = any(
                p.name == "option" and p.kind != inspect.Parameter.POSITIONAL_ONLY for p in params
            )
        except (TypeError, ValueError):
            takes_option = False
        if takes_option:
            return bool(callback(amount_usd, description, option=option))
        return bool(callback(amount_usd, description))

    def _notify_payment_sent(self, payment: dict) -> None:
        """Tell the x402_on_payment_sent hook; a failing hook never breaks the request."""
        if self._x402_on_payment_sent:
            try:
                self._x402_on_payment_sent(dict(payment))
            except Exception:
                pass

    def _parse_payment_response(
        self,
        response: requests.Response,
        verbose: bool = False,
    ) -> Optional[X402PaymentResponse]:
        """
        Parse the payment receipt header of a response.

        The x402 v2 PAYMENT-RESPONSE header is read first, then the v1
        x-payment-response header, as @x402/core reads them (#249). The
        gateway sends only the one of the payment's version. Each value is
        base64-encoded JSON containing the payment result.

        Args:
            response: The HTTP response
            verbose: Enable debug output

        Returns:
            X402PaymentResponse if header present and valid, None otherwise
        """
        from .x402_client import PAYMENT_RESPONSE_HEADER, decode_payment_response

        v2_value = response.headers.get(PAYMENT_RESPONSE_HEADER)
        if v2_value:
            # Strict, as the gateway encodes it; the value is never printed.
            receipt = decode_payment_response(v2_value)
            if verbose:
                print(f"DEBUG: {PAYMENT_RESPONSE_HEADER}: "
                      + ("read" if receipt is not None else "could not be read"))
            return receipt

        header_value = response.headers.get("x-payment-response")
        if not header_value:
            return None

        try:
            # Header is base64-encoded JSON
            decoded = base64.b64decode(header_value)
            data = json.loads(decoded)
            if verbose:
                print(f"DEBUG: x-payment-response: {self._redact(data)}")
            return X402PaymentResponse.model_validate(data)
        except (ValueError, json.JSONDecodeError) as e:
            if verbose:
                # A validation error repeats the receipt's fields (input_value=...)
                print(f"DEBUG: Failed to parse x-payment-response: {self._redact(e)}")
            return None

    def _make_paid_request(
        self,
        method: str,
        url: str,
        verbose: bool = False,
        **kwargs,
    ) -> requests.Response:
        """
        Make a request with automatic 402 payment handling.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: Request URL
            verbose: Enable debug output
            **kwargs: Additional arguments for requests

        Returns:
            The response (after payment if needed)

        Raises:
            PaymentRequiredError: If payment required but not configured/confirmed
            PaymentOutcomeUnknownError: If the payment may have been taken but the
                result is not known, including a success whose payment receipt
                says the payment failed, and a 3xx answer to a signed request
            requests.exceptions.HTTPError: If the first, unsigned request is
                answered with a 3xx; nothing was signed

        Redirects are never followed on a payable route (#265), on the first
        request or on any signed one. requests resends every header but
        Authorization to the new host, so following a 3xx would hand the
        signed X-PAYMENT or PAYMENT-SIGNATURE header to a host the user did
        not choose; on the first request, it would let that host answer with
        a 402 that names its own payTo, which the client would then sign.
        swarm_connect never answers a payable route with a redirect.
        """
        kwargs["allow_redirects"] = False
        response = requests.request(method, url, **kwargs)
        response.x402_payment = None
        if 300 <= response.status_code < 400:
            raise requests.exceptions.HTTPError(
                f"{self._redirect_note(response)}, so no payment was signed.", response=response)
        if response.status_code != 402:
            return response

        payment_header, amount_usd, option = self._approve_payment(response, verbose, method, url)
        # X-PAYMENT (x402 v1) or PAYMENT-SIGNATURE (x402 v2), never both. A
        # retry signs the same option again, so it keeps the version (#249).
        from .x402_client import payment_header_name
        header_name = payment_header_name(option) if option is not None else "X-PAYMENT"
        # One key for every attempt of this paid operation (#124); the gateway
        # charges at most one attempt carrying it.
        key = self.idempotency_key or str(uuid.uuid4())
        base_headers = dict(kwargs.get("headers") or {})
        deadline = time.monotonic() + self.IDEMPOTENT_RETRY_WINDOW
        unavailable_left = self.IDEMPOTENCY_UNAVAILABLE_RETRIES
        signatures = 1
        # Proven once the gateway answers with an IDEMPOTENCY_* code. Until
        # then a gateway may ignore the key, and an automatic retry could pay
        # a second time.
        gateway_honours_key = False
        # The first attempt that reached the gateway without an answer: the
        # one that may have been collected. While it is set, nothing but an
        # IDEMPOTENCY_* answer or a success says what happened to it.
        outstanding = None

        def unknown(reason: str, status_code: Optional[int] = None):
            self._notify_payment_sent(outstanding)
            return PaymentOutcomeUnknownError(self._redact(f"{reason} The payment may have been taken."),
                                              status_code=status_code, **outstanding)

        def new_authorization() -> str:
            nonlocal signatures
            if option is None or signatures >= self.MAX_SIGNATURES_PER_OPERATION:
                raise PaymentRejectedError(
                    f"Stopped retrying after {signatures} signed payment(s) for one request.",
                    reason="retry limit",
                )
            signatures += 1
            return self._get_x402_client().sign_payment(option)

        while True:
            payment = self._describe_payment(payment_header, amount_usd)
            payment["idempotency_key"] = key
            kwargs["headers"] = {**base_headers, header_name: payment_header, IDEMPOTENCY_HEADER: key}

            if verbose:
                print(f"DEBUG: Sending paid request ({amount_usd}, {IDEMPOTENCY_HEADER}: {key})")

            # From here on the signed authorization has left the client. Any
            # failure that does not prove it was not collected is reported as
            # an unknown outcome, never as a plain connection error.
            try:
                response = requests.request(method, url, **kwargs)
            except (requests.exceptions.RequestException, KeyboardInterrupt) as e:
                # ConnectTimeout: never connected, so this attempt was never sent.
                never_sent = isinstance(e, requests.exceptions.ConnectTimeout)
                if never_sent and outstanding is None:
                    raise  # an ordinary failure: nothing was charged
                if not never_sent and outstanding is None:
                    outstanding = payment
                interrupted = isinstance(e, KeyboardInterrupt)
                reason = ("Interrupted while waiting for the paid request." if interrupted
                          else f"The paid request did not complete ({type(e).__name__}).")
                if not (gateway_honours_key and not interrupted and time.monotonic() < deadline):
                    raise unknown(reason) from e
                # The gateway answers a retry with this key from the first
                # request. An attempt that was sent may itself be in use, so
                # the next one is signed anew; one never sent is resent.
                try:
                    self._wait_before_retry(5, deadline, verbose)
                    if not never_sent:
                        payment_header = new_authorization()
                except PaymentRejectedError as retry_error:
                    raise unknown(f"{reason} Stopped retrying: {retry_error}") from retry_error
                except (Exception, KeyboardInterrupt) as retry_error:
                    raise unknown(reason) from retry_error
                continue

            if verbose:
                print(f"DEBUG: Paid request status: {response.status_code}")

            if 300 <= response.status_code < 400:
                # Not followed (#265): the signed header reached only the
                # configured gateway, which may have collected it. A re-run
                # without the key would pay again.
                if outstanding is None:
                    outstanding = payment
                raise unknown(f"{self._redirect_note(response)}, so the signed payment went only to "
                              "the configured gateway.", status_code=response.status_code)

            # The payment receipt (PAYMENT-RESPONSE for v2, X-PAYMENT-RESPONSE
            # for v1). The gateway sends it only
            # after a successful settlement and never falls back to the free
            # tier, so a receipt that says success:false contradicts the answer
            # it came with: what happened to the payment is unknown (#143).
            payment_result = self._parse_payment_response(response, verbose)
            if payment_result and not payment_result.success:
                if outstanding is not None:
                    # This attempt failed; an earlier one may not have.
                    raise unknown("A retry's payment failed, which does not say what happened "
                                  "to an earlier attempt.")
                outstanding = payment
                reason = self._clean(payment_result.errorReason, limit=100) or "no reason given"
                raise unknown(
                    f"The gateway answered HTTP {response.status_code}, but its payment receipt "
                    f"says the payment failed ({reason}). The two contradict each other."
                )
            if payment_result and verbose:
                # Gateway input, now also from PAYMENT-RESPONSE: cleaned (#151, #249)
                tx_hash = _gateway_identifier(payment_result.transaction) or "pending"
                print(f"DEBUG: Payment successful, tx: {tx_hash}")

            payment["transaction"] = self._payment_transaction(response, payment_result)
            response.x402_payment = payment
            body_code = str(self._error_body(response).get("code") or "")

            if body_code in ("IDEMPOTENCY_KEY_IN_PROGRESS", "IDEMPOTENCY_UNAVAILABLE") \
                    and response.status_code in (409, 503):
                # This attempt was not charged; try again with the same key.
                gateway_honours_key = True
                retry = time.monotonic() < deadline
                if body_code == "IDEMPOTENCY_UNAVAILABLE":
                    retry = retry and unavailable_left > 0
                    wait = 5 * 2 ** (self.IDEMPOTENCY_UNAVAILABLE_RETRIES - unavailable_left)
                    unavailable_left -= 1
                else:
                    wait = self._retry_after(response)
                if retry:
                    try:
                        self._wait_before_retry(wait, deadline, verbose)
                        # The gateway released this authorization: send it
                        # again, unless it would expire before being used.
                        valid_before = payment.get("valid_before")
                        if valid_before and valid_before - time.time() < self.RESIGN_BEFORE_EXPIRY_SECONDS:
                            payment_header = new_authorization()
                    except (Exception, KeyboardInterrupt) as retry_error:
                        if outstanding is None:
                            raise
                        raise unknown("Stopped while retrying the paid request.") from retry_error
                    continue

            if (response.status_code == 402 and gateway_honours_key
                    and "already been used" in str(self._error_body(response).get("error", ""))):
                # The resent authorization is in use or was used (reserved, or
                # it paid the first request): it may have been collected. Sign
                # a new one (within the cap) and carry on with the same key.
                if outstanding is None:
                    outstanding = payment
                try:
                    payment_header = new_authorization()
                except PaymentRejectedError as retry_error:
                    raise unknown(f"Stopped retrying: {retry_error}") from retry_error
                continue

            replayed = bool(response.headers.get("Idempotent-Replayed"))
            if replayed and outstanding is None:
                # The answer is an earlier run's; this run's authorization was unused.
                payment.update(nonce=None, valid_before=None)
            elif replayed:
                # The answer is the earlier attempt's, which may have been
                # collected; this attempt's authorization was unused (#156).
                payment = {**outstanding, "transaction": payment["transaction"]}
                response.x402_payment = payment
            if (outstanding is not None and not 200 <= response.status_code < 300
                    and not body_code.startswith("IDEMPOTENCY")):
                # Says nothing about the earlier attempt that may have been collected.
                raise unknown(
                    f"A retry was answered with HTTP {response.status_code}, which does not say "
                    "what happened to an earlier attempt."
                )

            if self._charged_by_this_operation(response, body_code or None, outstanding):
                # A fresh success (not a replay) was charged to this attempt,
                # not to an earlier one that may have been collected (#156).
                fresh_success = 200 <= response.status_code < 300 and not replayed
                self._notify_payment_sent(payment if fresh_success else (outstanding or payment))
            self._raise_for_paid_failure(response, payment, outstanding)
            return response

    @staticmethod
    def _redirect_note(response: requests.Response) -> str:
        """Say that a 3xx answer was not followed, with its target cut to scheme and host (#265)."""
        location = response.headers.get("Location")
        target = None
        if location:
            # Gateway input: only scheme, host and port, and cleaned before it is shown
            target = _sanitize_gateway_text(redact_url(urljoin(response.url or "", location)), limit=120)
        return (f"HTTP {response.status_code}: the request was answered with a redirect"
                + (f" to {target}" if target else "") + ". The redirect was not followed")

    # Longest gateway message shown; the allowance refusals run to about 330.
    _GATEWAY_MESSAGE_LIMIT = 500

    # How many FastAPI validation errors (422) to name before "and N more".
    _MAX_VALIDATION_ERRORS_SHOWN = 3

    def _gateway_error(self, response: requests.Response) -> Tuple[Optional[str], Optional[str]]:
        """
        The gateway's (code, message) for an error response, either may be None.

        Current gateways put `code` and `message` at the top level (swarm_connect
        #381); older ones only under `detail`, as a dict, a string, or (for a
        422) FastAPI's list of field errors. A placeholder code `HTTP_<status>`
        is dropped: the status is shown anyway.
        """
        try:
            body = response.json()
        except ValueError:
            return None, None
        if not isinstance(body, dict):
            return None, None
        detail = body.get("detail")
        inner = detail if isinstance(detail, dict) else {}

        code = body.get("code")
        if not isinstance(code, str) or not code:
            code = inner.get("code")
        if not isinstance(code, str) or re.fullmatch(r"HTTP_\d+", code or ""):
            code = None

        message = None
        for candidate in (body.get("message"), inner.get("message"), inner.get("error"),
                          inner.get("detail"), detail, body.get("error")):
            if isinstance(candidate, str) and candidate.strip():
                message = candidate
                break
        # The free-tier 429 puts a generic message at the top level and the
        # specific reason in detail.detail: show both.
        reason = inner.get("detail")
        if isinstance(reason, str) and reason.strip() and message and reason.strip() != message.strip():
            message = f"{message.rstrip()} ({reason.strip()})"

        if isinstance(detail, list) and detail:
            fields = []
            for item in detail[: self._MAX_VALIDATION_ERRORS_SHOWN]:
                if isinstance(item, dict):
                    loc = ".".join(str(part) for part in item.get("loc") or [])
                    msg = str(item.get("msg") or "invalid")
                    # Each field message in full (#193); only the list as a whole is cut.
                    fields.append(self._clean(f"{loc}: {msg}" if loc else msg,
                                              limit=self._GATEWAY_MESSAGE_LIMIT))
            if fields:
                more = len(detail) - self._MAX_VALIDATION_ERRORS_SHOWN
                suffix = f"; and {more} more" if more > 0 else ""
                head = self._clean(message, limit=100) if message else None
                # Leave room for the head and "; and N more" within the limit below.
                room = self._GATEWAY_MESSAGE_LIMIT - len(suffix) - (len(head) + 3 if head else 0)
                listed = _sanitize_gateway_text("; ".join(fields), limit=max(room, 20)) + suffix
                message = f"{head} ({listed})" if head else listed

        # Redacted before it is cut (#275)
        return (self._clean(code, limit=64),
                self._clean(message, limit=self._GATEWAY_MESSAGE_LIMIT))

    # Not to be confused with _retry_after below: this one is the raw value,
    # shown to the user in an error message (None when the header is missing);
    # _retry_after is clamped to 5..30 s and paces the idempotency retries.
    @staticmethod
    def _retry_after_header(response: requests.Response) -> Optional[int]:
        """Retry-After in seconds, as the gateway sent it, or None."""
        try:
            seconds = int(str(response.headers.get("Retry-After", "")).strip())
        except ValueError:
            return None
        return seconds if seconds >= 0 else None

    def _raise_for_gateway_error(self, response: requests.Response) -> None:
        """
        Raise for a non-2xx response with the gateway's code and message (#139).

        Raises GatewayHTTPError, a requests HTTPError that keeps `.response`,
        with text such as "HTTP 403 STAMP_OWNERSHIP_DENIED: <message> Retry
        after 30 s." When the gateway said nothing readable (not JSON, empty
        body), requests' own HTTPError is raised unchanged.
        """
        if response.status_code < 400:
            return
        code, message = self._gateway_error(response)
        retry_after = self._retry_after_header(response)
        if not code and not message:
            response.raise_for_status()
            return
        text = f"HTTP {response.status_code}"
        if code:
            text += f" {code}"
        if message:
            text += f": {message}"
        if retry_after is not None:
            text += f" Retry after {retry_after} s."
        raise GatewayHTTPError(text, response=response, code=code,
                               gateway_message=message, retry_after=retry_after)

    @staticmethod
    def _retry_after(response: requests.Response) -> int:
        """Seconds from Retry-After (default 5, at most 30)."""
        try:
            # At least 5 s: a gateway cannot make the client spin
            return max(5, min(30, int(response.headers.get("Retry-After", 5))))
        except (TypeError, ValueError):
            return 5

    @staticmethod
    def _wait_before_retry(seconds: float, deadline: float, verbose: bool = False) -> None:
        wait = max(0.0, min(seconds, deadline - time.monotonic()))
        if verbose:
            print(f"DEBUG: Retrying with the same {IDEMPOTENCY_HEADER} in {wait:.0f}s")
        time.sleep(wait)

    @staticmethod
    def _charged_by_this_operation(response: requests.Response, code: Optional[str],
                                   outstanding: Optional[dict]) -> bool:
        """
        Whether this paid operation is what paid, for the payments-sent total.

        A second 402 is trusted as uncollected, unless it says it was settled:
        the gateway answers 402 when it did not accept the payment, including
        a settlement it refused, so nothing is counted for it. The IDEMPOTENCY_* answers and a replayed
        result refer to the first request with the key: this operation paid
        only if one of its own attempts is the one that may have been collected
        (otherwise it was an earlier run, already counted there).

        Otherwise only answers that are not proven uncharged count (#215): a
        2xx, a 5xx other than those the gateway sends before settling, and any
        answer that says it was settled. swarm_connect settles immediately
        before the irreversible step, and marks every non-2xx answer after
        settlement with `X-Payment-Status: settled_not_delivered` (or the
        DELIVERY_FAILED_AFTER_PAYMENT code), so a 4xx without either was
        refused before the payment was collected.
        """
        status = response.status_code
        # In the same order as _raise_for_paid_failure, so that the count
        # agrees with the report: IDEMPOTENCY_*, then settled, then 402.
        if (code or "").startswith("IDEMPOTENCY") or response.headers.get("Idempotent-Replayed"):
            return outstanding is not None
        body = GatewayClient._error_body(response)
        body_code = str(body.get("code") or "")
        if body_code.startswith("IDEMPOTENCY"):
            return outstanding is not None
        if (response.headers.get("X-Payment-Status") == "settled_not_delivered"
                or body_code == "DELIVERY_FAILED_AFTER_PAYMENT"):
            return True
        if status == 402:
            return False
        if 400 <= status < 500:
            return False
        if status >= 500 and GatewayClient._says_not_charged(body):
            return False
        return True

    @staticmethod
    def _describe_payment(payment_header: str, amount_usd: str) -> dict:
        """
        Identify a signed payment from its own X-PAYMENT or PAYMENT-SIGNATURE header.

        Returns the keyword arguments of PaymentOutcomeUnknownError: payer,
        nonce, amount (smallest units), amount_usd, pay_to, network and
        valid_before (unix time after which the authorization can no longer
        be collected). Fields that cannot be read are None.
        """
        details = {
            "payer": None, "nonce": None, "amount": None, "amount_usd": amount_usd,
            "pay_to": None, "network": None, "transaction": None, "valid_before": None,
        }
        try:
            payload = json.loads(base64.b64decode(payment_header))
            authorization = payload["payload"]["authorization"]
            details.update(
                payer=authorization.get("from"),
                nonce=authorization.get("nonce"),
                amount=authorization.get("value"),
                pay_to=authorization.get("to"),
                # x402 v2 has no top-level network: it is in `accepted` (#249)
                network=(payload.get("accepted") or {}).get("network")
                if payload.get("x402Version") == 2 else payload.get("network"),
            )
            details["valid_before"] = int(authorization["validBefore"])
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        return details

    @staticmethod
    def _payment_transaction(
        response: requests.Response,
        payment_result: Optional[X402PaymentResponse],
    ) -> Optional[str]:
        """The settlement transaction hash, from the header or the payment response.

        Gateway-authored and printed in the payment report, so it is cleaned (#151).
        """
        tx = _gateway_identifier(response.headers.get("X-Payment-Transaction"))
        if not tx and payment_result:
            tx = _gateway_identifier(payment_result.transaction)
        return tx if tx and tx != "unknown" else None

    @staticmethod
    def _require_reference(data, response: requests.Response, what: str) -> str:
        """
        The Swarm reference of a 2xx upload answer (#143).

        A success without a reference stored nothing the caller can find, so
        it is an error: a ConnectionError here, which `_reading_paid_result`
        turns into PaymentResultUnreadableError when a payment was sent.
        """
        from .file_utils import is_swarm_reference
        reference = data.get("reference") if isinstance(data, dict) else None
        if not isinstance(reference, str) or not reference.strip():
            raise ConnectionError(
                f"Failed to {what}: the gateway answered HTTP {response.status_code} "
                "but sent no Swarm reference."
            )
        if not is_swarm_reference(reference.strip()):
            # Never echoed: it is gateway-authored and may hold terminal controls
            raise ConnectionError(
                f"Failed to {what}: the gateway answered HTTP {response.status_code} "
                "but its reference is not a Swarm reference (64 or 128 hex characters)."
            )
        return reference.strip()

    @staticmethod
    def _require_batch_id(batch_id, response: requests.Response, what: str) -> str:
        """A gateway-sent stamp batch ID, refused unless it is 64 hex characters."""
        from .file_utils import is_stamp_id
        if not is_stamp_id(batch_id):
            raise ConnectionError(
                f"Failed to {what}: the gateway answered HTTP {response.status_code} "
                "but its batch ID is not a stamp ID (64 hex characters)."
            )
        return batch_id

    @staticmethod
    def _error_body(response: requests.Response) -> dict:
        """The JSON error body, unwrapped from FastAPI's {"detail": {...}}."""
        try:
            body = response.json()
        except ValueError:
            return {}
        if isinstance(body, dict) and isinstance(body.get("detail"), dict):
            body = body["detail"]
        return body if isinstance(body, dict) else {}

    # Server errors the gateway sends only before it settles a payment. In
    # swarm_connect, PURCHASE_CAPACITY is raised just before settle_payment();
    # GATEWAY_DAILY_SPEND_CEILING and SPEND_BUDGET_UNAVAILABLE come from the
    # spend-limit check, which runs before it in both stamp purchase and
    # stamp extension (#213). POOL_ALLOWANCE_UNAVAILABLE comes from the pool
    # acquire's allowance check, which a paid acquire on a test network also
    # passes through before the handler settles the payment.
    _NOT_CHARGED_CODES = {"PURCHASE_CAPACITY", "GATEWAY_DAILY_SPEND_CEILING", "SPEND_BUDGET_UNAVAILABLE",
                          "POOL_ALLOWANCE_UNAVAILABLE"}

    # Only answers the gateway sends ONLY before it settles belong here. Its
    # generic 5xx texts ("Could not purchase stamp. The Bee node may be
    # unavailable.", "Invalid response from Swarm API. Please try again.", "An
    # unexpected error occurred while ...", the upload 502/500) are raised both
    # before and after settle_payment(). Only X-Payment-Status:
    # settled_not_delivered tells the two apart, and nothing on the answer says
    # that the gateway adds it (it started with swarm_connect #398) or that no
    # proxy removed it. A header-less one therefore stays "may have been taken".
    #
    # 5xx texts without a code that the gateway sends before it settles (#213):
    # the stamp extension's check that Bee reports a stamp price (503), the
    # x402 dependency's pricing failure (503, for example a Bee price of 0),
    # which comes before the payment is even verified, and its 502 when the
    # facilitator's verify call fails. PAYMENT_SETTLEMENT_UNAVAILABLE (502, the
    # settle call failed) is not listed: that transfer may have gone through.
    _NOT_CHARGED_DETAIL_PREFIXES = (
        "The Bee node has not reported a current stamp price yet.",
        "Failed to calculate price for this operation.",
        "Could not verify payment with facilitator.",
    )

    @classmethod
    def _says_not_charged(cls, body: dict) -> bool:
        """True for a 5xx the gateway answers before collecting the payment."""
        if body.get("code") in cls._NOT_CHARGED_CODES:
            return True
        detail = body.get("detail")
        if not isinstance(detail, str):
            return False
        # The gateway's answer to a paid request that crashed before settling.
        return (detail.endswith("You were not charged.")
                or detail.startswith(cls._NOT_CHARGED_DETAIL_PREFIXES))

    @contextmanager
    def _reading_paid_result(self, response: requests.Response):
        """
        Parse a 2xx result; if a payment was sent, a parse failure is not a plain failure.

        The gateway answered success, so the payment was collected and the work
        was most likely done; an unreadable body (version skew, a proxy page)
        must not make the user re-run and pay again.
        """
        try:
            yield
        except Exception as e:
            payment = getattr(response, "x402_payment", None)
            if not payment or isinstance(e, PaymentOutcomeUnknownError):
                raise
            raise PaymentResultUnreadableError(
                f"The payment was collected and the gateway answered HTTP {response.status_code}, "
                f"but its response could not be read ({type(e).__name__}: {self._redact(e)}).",
                status_code=response.status_code, **payment,
            ) from e

    def _raise_for_idempotency_answer(self, response: requests.Response, code: str, body: dict,
                                      payment: dict, outstanding: Optional[dict]) -> None:
        """
        Raise for the gateway's IDEMPOTENCY_* answers (the retry itself was never charged).

        The settled cases describe the FIRST request with this key: its nonce
        or transaction, which is what the user needs, not this retry's.
        """
        status_code = response.status_code
        key = payment.get("idempotency_key")
        first = dict(outstanding or payment)
        first["idempotency_key"] = key
        # Gateway-authored, printed in the do-not-re-run report: cleaned (#151)
        transaction = (_gateway_identifier(body.get("transaction"))
                       or _gateway_identifier(response.headers.get("X-Payment-Transaction")))
        transaction = transaction if transaction and transaction != "unknown" else None

        if code == "IDEMPOTENCY_KEY_SETTLEMENT_UNKNOWN":
            first.update(nonce=_gateway_identifier(body.get("nonce")) or first.get("nonce"),
                         transaction=None,
                         valid_before=first.get("valid_before") if outstanding else None)
            raise PaymentOutcomeUnknownError(
                "The first request with this Idempotency-Key was sent for settlement and no "
                "answer came back, so it may or may not have been collected. This retry was "
                "not charged.",
                status_code=status_code, code=code, **first,
            )
        if code == "IDEMPOTENCY_KEY_SETTLED_PENDING":
            first["transaction"] = transaction
            raise PaymentSettledNotDeliveredError(
                "The first request with this Idempotency-Key was paid, but its result is not "
                "available. This retry was not charged.",
                status_code=status_code, code=code, **first,
            )
        if code == "IDEMPOTENCY_KEY_DELIVERED_NOT_STORED":
            first["transaction"] = transaction
            raise PaymentDeliveredNotStoredError(
                "The first request with this Idempotency-Key succeeded and was paid once, but "
                "its response was too large to keep, so it cannot be returned again. This "
                "retry was not charged.",
                status_code=status_code, code=code, **first,
            )
        if code in ("IDEMPOTENCY_KEY_REUSED", "IDEMPOTENCY_KEY_INVALID"):
            what = ("was already used for a different request" if code == "IDEMPOTENCY_KEY_REUSED"
                    else "is not a valid key")
            if self._idempotency_key_given:
                hint = ("The key given with --idempotency-key (or idempotency_key=) " + what
                        + ". Use the key only to repeat the same command, or leave it out.")
            else:
                hint = ("The key was generated by the client, so this is a bug in its "
                        "Idempotency-Key handling, not in your input. Please report it.")
            raise IdempotencyKeyError(
                f"The gateway refused the Idempotency-Key ({self._clean(code, limit=64)}). {hint} Nothing was charged.",
                code=code, idempotency_key=key,
            )
        if code == "IDEMPOTENCY_KEY_VERSION_MISMATCH":
            # The first request with this key was paid in the other x402
            # version (#249). Gateway text, cleaned; the version is read only
            # as the int 1 or 2.
            gateway_message = self._clean(body.get("message"), limit=500)
            original = body.get("original_x402_version")
            original = original if type(original) is int and original in (1, 2) else None
            # The gateway's message gives the advice (retry with a newly signed
            # payment of that version, or do not pay again); the client adds
            # only what it does not say: the flag that picks the version.
            if original is not None and body.get("original_x402_version_accepted") is not False:
                hint = (f"Use --x402-protocol v{original} (or X402_PROTOCOL=v{original}) with "
                        "the same --idempotency-key.")
            elif original is not None:
                hint = ("" if gateway_message else
                        f"The gateway no longer accepts x402 v{original}; do not pay again for it.")
            else:
                hint = ("Repeat the command with the same --idempotency-key and the x402 version "
                        "of the first run (--x402-protocol v1 or v2).")
            not_charged = "" if "not charged" in (gateway_message or "") else " This retry was not charged."
            raise IdempotencyKeyError(
                f"The gateway refused this retry ({self._clean(code, limit=64)})"
                + (f": {gateway_message}" if gateway_message else ".")
                + not_charged + (f" {hint}" if hint else ""),
                code=code, idempotency_key=key,
            )
        if code == "IDEMPOTENCY_KEY_IN_PROGRESS":
            if outstanding is None:
                first.update(nonce=None, valid_before=None)
            raise PaymentOutcomeUnknownError(
                f"A request with this Idempotency-Key is still running after "
                f"{self.IDEMPOTENT_RETRY_WINDOW} s; its outcome is not known yet. A retry "
                "with the same key returns its result once it finishes.",
                status_code=status_code, code=code, **first,
            )
        if code == "IDEMPOTENCY_UNAVAILABLE":
            if outstanding is not None:
                raise PaymentOutcomeUnknownError(
                    "The gateway cannot check Idempotency-Keys right now, and an earlier "
                    "attempt got no answer. The payment may have been taken.",
                    status_code=status_code, code=code, **first,
                )
            raise PaymentRejectedError(
                "The gateway cannot check Idempotency-Keys right now (IDEMPOTENCY_UNAVAILABLE). "
                "Nothing was charged; try again later.",
                reason=code,
            )

    def _raise_for_paid_failure(self, response: requests.Response, payment: dict,
                                outstanding: Optional[dict] = None) -> None:
        """
        Turn a failed paid response into an error that says what happened to the money.

        - Settled but not delivered (gateway says so): PaymentSettledNotDeliveredError.
        - 402 again: the payment was not accepted: PaymentRejectedError.
        - 5xx: the gateway may have settled first: PaymentOutcomeUnknownError.
        - Other 4xx are left to the caller: the gateway refused the request
          before collecting the payment.
        """
        status_code = response.status_code
        if 200 <= status_code < 300:
            return

        body = self._error_body(response)
        code = str(body.get("code") or "") or None
        # Gateway-authored text, cleaned before it is shown (#139; wider in #151)
        gateway_message = self._clean(body.get("message"), limit=300)
        shown_code = self._clean(code, limit=64)

        if code and code.startswith("IDEMPOTENCY"):
            self._raise_for_idempotency_answer(response, code, body, payment, outstanding)

        if (response.headers.get("X-Payment-Status") == "settled_not_delivered"
                or code == "DELIVERY_FAILED_AFTER_PAYMENT"):
            raise PaymentSettledNotDeliveredError(
                f"The payment was collected but the request failed (HTTP {status_code})."
                + (f" Gateway: {gateway_message}" if gateway_message else ""),
                status_code=status_code, code=code, **payment,
            )
        if status_code == 402:
            reason = (gateway_message or self._clean(body.get("error"), limit=300)
                      or "no reason given")
            raise PaymentRejectedError(
                "The gateway did not accept the payment"
                + (f" ({shown_code})" if shown_code else "") + f": {reason}",
                reason=reason,
            )
        if status_code >= 500 and not self._says_not_charged(body):
            raise PaymentOutcomeUnknownError(
                f"The paid request failed with HTTP {status_code}. "
                "The payment may have been taken."
                + (f" Gateway: {gateway_message}" if gateway_message else ""),
                status_code=status_code, code=code, **payment,
            )

    # --- Health ---

    def health_check(self, verbose: bool = False) -> bool:
        """
        Check if the gateway is healthy.

        Returns:
            True if gateway is reachable and healthy.
        """
        url = self._make_url("/")
        if verbose:
            print(f"--- DEBUG: Health Check ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, timeout=10)
            if verbose:
                print(f"DEBUG: Health check status: {response.status_code}")
            return response.status_code == 200
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Health check failed: {self._redact(e)}")
            return False

    def get_x402_versions(self, verbose: bool = False) -> Optional[List[int]]:
        """
        The x402 versions the gateway accepts a payment in, from its health check (#249).

        swarm_connect lists them in `x402.versions` of GET / (#602), for
        example [1, 2]. Only the ints 1 and 2 are kept, sorted and without
        duplicates: the answer is gateway input.

        Returns:
            The versions; [] when the gateway reports x402 as not enabled
            (no `x402` object, or enabled false); None when it cannot be
            reached or the answer cannot be read.
        """
        url = self._make_url("/")
        try:
            response = requests.get(url, timeout=10)
            body = response.json() if response.status_code == 200 else None
        except (requests.exceptions.RequestException, ValueError) as e:
            if verbose:
                print(f"DEBUG: x402 versions not read: {type(e).__name__}")
            return None
        if not isinstance(body, dict):
            return None
        x402 = body.get("x402")
        if x402 is None:
            return []
        if not isinstance(x402, dict):
            return None
        if x402.get("enabled") is False:
            return []
        versions = x402.get("versions")
        if not isinstance(versions, list):
            return None
        kept = [v for v in (1, 2) if any(type(item) is int and item == v for item in versions)]
        return kept or None

    # --- Stamps ---

    def list_stamps(self, wallet: Optional[str] = None, verbose: bool = False) -> StampListResponse:
        """
        List all postage stamp batches.

        Args:
            wallet: Only stamps bought by this wallet address (e.g. the x402
                    payer's). Sent lowercased with `exclusive=true`: the gateway
                    stores owners lowercased and matches them exactly, and
                    without `exclusive` also returns shared and untracked
                    stamps. The filter needs x402 enabled on the gateway.
            verbose: Enable debug output

        Returns:
            StampListResponse with list of stamps and total count.
        """
        url = self._make_url("/api/v1/stamps/")
        params = {"wallet": wallet.strip().lower(), "exclusive": "true"} if wallet else None
        if verbose:
            print(f"--- DEBUG: List Stamps ---")
            print(f"URL: GET {self._redact(url)}" + (f" (wallet={wallet})" if wallet else ""))

        try:
            response = requests.get(self._make_url("/api/v1/stamps/", params), headers=self._get_headers(),
                                    timeout=30)
            if verbose:
                print(f"DEBUG: List stamps status: {response.status_code}")
            self._raise_for_gateway_error(response)
            data = response.json()
            return StampListResponse.model_validate(data)
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: List stamps failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to list stamps: {self._redact(e)}") from e

    def purchase_stamp(
        self,
        duration_hours: Optional[int] = None,
        size: Optional[str] = None,
        depth: Optional[int] = None,
        label: Optional[str] = None,
        amount: Optional[int] = None,
        verbose: bool = False
    ) -> str:
        """
        Purchase a new postage stamp.

        Args:
            duration_hours: Hours of validity (min 24, default 25)
            size: Preset size - 'small', 'medium', or 'large'
            depth: Technical depth parameter (16-32)
            label: Optional label for the stamp
            amount: Legacy - PLUR amount (use duration_hours instead)
            verbose: Enable debug output

        Returns:
            The batch ID (stamp ID) of the newly created stamp.
        """
        url = self._make_url("/api/v1/stamps/")
        payload = {}

        # New duration-based parameter (preferred)
        if duration_hours is not None:
            payload["duration_hours"] = duration_hours

        # Size preset
        if size is not None:
            payload["size"] = size

        # Depth parameter
        if depth is not None:
            payload["depth"] = depth

        # Label
        if label is not None:
            payload["label"] = label

        # Legacy amount (for backwards compatibility)
        if amount is not None:
            payload["amount"] = amount

        if verbose:
            print(f"--- DEBUG: Purchase Stamp ---")
            print(f"URL: POST {self._redact(url)}")
            print(f"Payload: {payload}")

        try:
            # Use _make_paid_request for x402 support
            response = self._make_paid_request(
                "POST",
                url,
                json=payload,
                headers=self._get_headers(),
                timeout=self.PAID_REQUEST_TIMEOUT,
                verbose=verbose,
            )
            if verbose:
                print(f"DEBUG: Purchase stamp status: {response.status_code}")
            if response.status_code == 202:
                self._raise_purchase_pending(response)
            self._raise_for_gateway_error(response)
            try:
                with self._reading_paid_result(response):
                    result = StampPurchaseResponse.model_validate(response.json())
                    self._require_batch_id(result.batchID, response, "purchase stamp")
            except PaymentResultUnreadableError as unreadable:
                # swarm_connect names a paid batch "<label>-<random hex>", or
                # "paid-<random hex>" without a label: enough to find it (#216)
                unreadable.label_prefix = f"{label}-" if label else "paid-"
                raise
            if verbose:
                print(f"DEBUG: Purchased stamp ID: {result.batchID}")
            return result.batchID
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Purchase stamp failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to purchase stamp: {self._redact(e)}") from e

    def _raise_purchase_pending(self, response: requests.Response) -> None:
        """
        Raise for a 202 PURCHASE_PENDING: paid, batch not yet confirmed by Bee.

        Raises:
            StampPurchasePendingError: Always.
        """
        body = self._error_body(response)
        payment = dict(getattr(response, "x402_payment", None) or {})
        # Gateway-authored text, printed in the payment report: cleaned (#151)
        payment["transaction"] = _gateway_identifier(body.get("transaction")) or payment.get("transaction")
        label = body.get("label")
        depth = body.get("depth")
        raise StampPurchasePendingError(
            self._clean(body.get("message"), limit=300)
            or "Payment received, but the stamp purchase is not confirmed yet.",
            label=_sanitize_gateway_text(label, limit=64) if isinstance(label, str) else label,
            depth=depth if isinstance(depth, int) and not isinstance(depth, bool) else None,
            lookup=body.get("lookup"),
            status_code=response.status_code,
            code=body.get("code"),
            **payment,
        )

    def get_stamp(self, stamp_id: str, verbose: bool = False) -> Optional[StampDetails]:
        """
        Get details of a specific stamp.

        Args:
            stamp_id: The stamp batch ID
            verbose: Enable debug output

        Returns:
            StampDetails if found, None if stamp doesn't exist.
        """
        from .file_utils import is_stamp_id
        if not is_stamp_id(stamp_id):
            raise ValueError(f"Not a stamp ID (64 hex characters): {stamp_id!r}")
        url = self._make_url(f"/api/v1/stamps/{stamp_id.lower()}")
        if verbose:
            print(f"--- DEBUG: Get Stamp ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Get stamp status: {response.status_code}")
            if response.status_code == 404:
                if verbose:
                    print(f"DEBUG: Stamp {stamp_id} not found")
                return None
            self._raise_for_gateway_error(response)
            data = response.json()
            return StampDetails.model_validate(data)
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Get stamp failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to get stamp {stamp_id}: {self._redact(e)}") from e

    def extend_stamp(
        self,
        stamp_id: str,
        amount: Optional[int] = None,
        verbose: bool = False,
        duration_hours: Optional[int] = None,
    ) -> str:
        """
        Extend an existing stamp and return its batch ID.

        Takes the same arguments, and raises the same errors, as
        extend_stamp_details(), which also returns the expiry the gateway
        reported after the extension.

        Returns:
            The batch ID of the extended stamp.
        """
        return self.extend_stamp_details(
            stamp_id, amount=amount, verbose=verbose, duration_hours=duration_hours,
        ).batchID

    def extend_stamp_details(
        self,
        stamp_id: str,
        amount: Optional[int] = None,
        verbose: bool = False,
        duration_hours: Optional[int] = None,
    ) -> StampExtensionResponse:
        """
        Extend an existing stamp and return the gateway's answer.

        The gateway charges for an extension like a purchase (x402, or the
        free tier), and with x402 on it extends a stamp registered to a payer
        only for a paid request from that payer. The request goes through
        _make_paid_request, so a 402 is paid with this client's x402 settings
        and Idempotency-Key.

        Args:
            stamp_id: The stamp batch ID to extend
            amount: Legacy - PLUR per chunk to add (use duration_hours instead).
                    The gateway refuses an amount worth less than 24 hours.
            verbose: Enable debug output
            duration_hours: Hours to add (min 24). If neither this nor amount
                            is given, the gateway adds its default (25 hours).

        Returns:
            The StampExtensionResponse: batchID, message and expires_at. The
            gateway reads expires_at from the stamp's TTL right after the
            top-up, so it is an estimate that may not include the extension
            yet. It is None when the gateway sent none, for example because
            its Bee lookup failed or was too slow, or sent a value that is not
            a string.

        Raises:
            ValueError: Bad stamp ID, both amount and duration_hours given,
                        amount not greater than 0, or duration_hours below
                        24. Nothing is sent.
        """
        from .file_utils import is_stamp_id
        if not is_stamp_id(stamp_id):
            raise ValueError(f"Not a stamp ID (64 hex characters): {stamp_id!r}")
        if amount is not None and duration_hours is not None:
            raise ValueError("Give amount or duration_hours, not both.")
        if amount is not None and amount <= 0:
            raise ValueError(f"amount must be greater than 0, got {amount}.")
        if duration_hours is not None and duration_hours < 24:
            raise ValueError(f"duration_hours must be at least 24, got {duration_hours}.")
        url = self._make_url(f"/api/v1/stamps/{stamp_id.lower()}/extend")
        payload = {}
        if duration_hours is not None:
            payload["duration_hours"] = duration_hours
        if amount is not None:
            payload["amount"] = amount

        if verbose:
            print(f"--- DEBUG: Extend Stamp ---")
            print(f"URL: PATCH {self._redact(url)}")
            print(f"Payload: {payload}")

        try:
            response = self._make_paid_request(
                "PATCH",
                url,
                json=payload,
                headers=self._get_headers(),
                timeout=self.PAID_REQUEST_TIMEOUT,
                verbose=verbose,
            )
            if verbose:
                print(f"DEBUG: Extend stamp status: {response.status_code}")
            self._raise_for_gateway_error(response)
            with self._reading_paid_result(response):
                result = StampExtensionResponse.model_validate(response.json())
                # The answer must be about the stamp that was extended. Its own
                # batch ID is gateway-authored text and is never echoed.
                if result.batchID.lower() != stamp_id.lower():
                    raise ValueError("The gateway's reply names a different stamp than the one extended.")
            if verbose:
                print(f"DEBUG: Extended stamp ID: {stamp_id}")
            return result
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Extend stamp failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to extend stamp {stamp_id}: {self._redact(e)}") from e

    # --- Data ---

    def _owner_proof_key(self, private_key: Optional[str] = None) -> Tuple[str, Optional[str]]:
        """The key that signs owner proofs and a printable name of where it came from.

        Raises:
            OwnerProofError: If no key is configured. The message never contains the key.
        """
        from ..exceptions import OwnerProofError

        key = private_key or self._x402_private_key
        if key:
            return key, None
        from .x402_client import (INVALID_PRIVATE_KEY_ENV_MESSAGE, printable_key_env_name,
                                  resolve_x402_private_key, x402_private_key_env_name)
        key, key_name = resolve_x402_private_key()
        if not key:
            name = x402_private_key_env_name()
            if name is None:
                raise OwnerProofError(f"{INVALID_PRIVATE_KEY_ENV_MESSAGE}, so no x402 key was read "
                                      "to sign the owner proof.")
            raise OwnerProofError(
                "An owner proof is signed with the x402 wallet key, and none is set. "
                f"Put the key of the wallet that bought the stamp in {printable_key_env_name(name)}.")
        return key, printable_key_env_name(key_name)

    def owner_proof_signer(self, private_key: Optional[str] = None) -> str:
        """The address that sign_owner_proof() would sign with, without signing anything.

        Finds and checks the key as sign_owner_proof() does, so a caller can
        stop before any request when owner proofs cannot be signed (#202).

        Raises:
            OwnerProofError: If no key is configured, the key is not valid, or
                eth-account is not installed. The message never contains the key.
        """
        from .owner_proof import owner_proof_address

        key, key_name = self._owner_proof_key(private_key)
        return owner_proof_address(key, key_name=key_name)

    def sign_owner_proof(self, stamp_id: str, private_key: Optional[str] = None,
                         timestamp: Optional[int] = None):
        """Sign an owner proof for one upload to a stamp this wallet owns (#202).

        A stamp bought with an x402 payment belongs to the paying wallet, so
        the proof is signed with the x402 key: `private_key` if given, else
        this client's `x402_private_key`, else the key in the environment,
        found as for payments (X402_PRIVATE_KEY, the variable named by
        X402_PRIVATE_KEY_ENV, or SWARM_X402_PRIVATE_KEY). x402 does not need
        to be enabled. Pass the result to an upload method as `owner_proof`.
        To check the key earlier without signing, use owner_proof_signer().

        Returns:
            OwnerProof

        Raises:
            OwnerProofError: If no key is configured, the key is not valid, or
                eth-account is not installed. The message never contains the key.
            ValueError: If stamp_id is not 64 hex digits.
        """
        from .owner_proof import sign_owner_proof

        key, key_name = self._owner_proof_key(private_key)
        return sign_owner_proof(key, stamp_id, timestamp=timestamp, key_name=key_name)

    def _send_owner_proof_upload(self, url: str, params: dict, files: dict, headers: dict,
                                 owner_proof, verbose: bool = False) -> requests.Response:
        """POST an upload that carries an owner proof (#202), on the free tier.

        The request is never paid: X-Payment-Mode is free, and a 402 raises
        PaymentRequiredError without signing a payment, so an x402 retry never
        carries the proof. The proof is refused before sending when it is for
        another stamp, no longer fresh, or would go over plain http to a host
        that is not this machine. Redirects are not followed, so the proof
        reaches only this client's gateway.

        ``url`` is the full request URL, with ``params`` already in its query
        (GatewayClient._make_url); ``params`` is read only for the stamp ID.
        """
        from ..exceptions import OwnerProofError
        from .owner_proof import OWNER_PROOF_REUSE_MARGIN_SECONDS, OwnerProof

        if not isinstance(owner_proof, OwnerProof):
            raise TypeError("owner_proof must be an OwnerProof (see GatewayClient.sign_owner_proof)")
        if owner_proof.stamp_id != params["stamp_id"]:
            raise OwnerProofError("The owner proof was signed for another stamp; sign one for "
                                  f"{params['stamp_id']}.")
        if not owner_proof.is_fresh():
            raise OwnerProofError(
                f"The owner proof is {abs(owner_proof.age()):.0f} s from this computer's clock, past the "
                f"gateway's 5-minute window less {OWNER_PROOF_REUSE_MARGIN_SECONDS} s; sign a new one.")
        if is_insecure_gateway_url(self.base_url):
            raise OwnerProofError(
                f"Not sending an owner proof over plain http to {urlparse(self.base_url).hostname}: "
                "anyone on the way could use it. Use an https gateway URL.")
        headers = {**headers, "X-Payment-Mode": "free", **owner_proof.headers()}
        if verbose:
            print(f"DEBUG: Owner proof for {owner_proof.stamp_id}: timestamp {owner_proof.timestamp}, "
                  f"signer {owner_proof.signer} (signature not shown); free tier, not paid")
        with requests.Session() as session:
            # Plain http is allowed only to this machine. Ignore HTTP_PROXY and
            # the like there, so the proof is never sent in cleartext to a proxy.
            # https keeps the environment (CA bundle; a proxy sees only a tunnel).
            session.trust_env = urlparse(self.base_url).scheme != "http"
            response = session.request("POST", url, files=files, headers=headers,
                                       timeout=self.PAID_REQUEST_TIMEOUT, allow_redirects=False)
        response.x402_payment = None
        if 300 <= response.status_code < 400:
            raise requests.exceptions.HTTPError(
                f"HTTP {response.status_code}: the gateway redirected the owner-proof upload. The "
                "redirect was not followed, so the proof went only to the configured gateway.",
                response=response)
        if response.status_code == 402:
            code, message = self._gateway_error(response)
            # Whether paying instead would spend real USDC, for the warning (#254)
            try:
                body = response.json()
            except ValueError:
                body = None
            if isinstance(body, dict) and not isinstance(body.get("accepts"), list) \
                    and isinstance(body.get("detail"), dict):
                body = body["detail"]
            accepts = body.get("accepts") if isinstance(body, dict) else None
            accepts = accepts if isinstance(accepts, list) else []
            # Also the v2 PAYMENT-REQUIRED header's offers, read as when paying
            _, offered = _offered_amounts(body, response.headers, accepts)
            raise PaymentRequiredError(
                "Payment required" + (f" ({code})" if code else "") + (f": {message}" if message else ".")
                + " An upload with an owner proof uses the free tier and is never paid.",
                code=code, gateway_message=message, free_tier_used=True,
                offers_mainnet=_offers_mainnet(accepts) or _offers_mainnet(offered))
        return response

    def upload_data(
        self,
        data: bytes,
        stamp_id: str,
        content_type: str = "application/json",
        verbose: bool = False,
        *,
        owner_proof=None,
    ) -> str:
        """
        Upload data to Swarm via the gateway.

        Args:
            data: The bytes to upload
            stamp_id: Postage stamp ID to use
            content_type: Content type of the data
            verbose: Enable debug output
            owner_proof: An OwnerProof from sign_owner_proof() for an upload to
                a stamp you own (#202). The upload then goes on the free tier
                with the proof and is never paid.

        Returns:
            The Swarm reference hash.

        Raises:
            OwnerProofError: If owner_proof is for another stamp, no longer
                fresh, or the gateway URL is plain http (not loopback).
        """
        url = self._make_url("/api/v1/data/")
        params = {"stamp_id": stamp_id.lower(), "content_type": content_type}
        request_url = self._make_url("/api/v1/data/", params)

        if verbose:
            print(f"--- DEBUG: Upload Data ---")
            print(f"URL: POST {self._redact(url)}")
            print(f"Params: {params}")
            print(f"Data size: {len(data)} bytes")

        try:
            # Gateway expects multipart form data
            files = {"file": ("data", data, content_type)}
            headers = {}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            if self.free_tier:
                headers["X-Payment-Mode"] = "free"

            if owner_proof is not None:
                # Free tier with the proof; never paid (#202)
                response = self._send_owner_proof_upload(request_url, params, files, headers, owner_proof,
                                                           verbose)
            else:
                # Use _make_paid_request for x402 support
                response = self._make_paid_request(
                    "POST",
                    request_url,
                    files=files,
                    headers=headers,
                    timeout=self.PAID_REQUEST_TIMEOUT,
                    verbose=verbose,
                )
            if verbose:
                print(f"DEBUG: Upload status: {response.status_code}")
            self._raise_for_gateway_error(response)
            with self._reading_paid_result(response):
                data = response.json()
                reference = self._require_reference(data, response, "upload data")
                DataUploadResponse.model_validate(data)
            if verbose:
                print(f"DEBUG: Upload reference: {reference}")
            return reference
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Upload failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to upload data: {self._redact(e)}") from e

    def download_data(self, reference: str, verbose: bool = False) -> bytes:
        """
        Download data from Swarm via the gateway.

        Args:
            reference: Swarm reference hash
            verbose: Enable debug output

        Returns:
            The raw bytes of the content.

        Raises:
            ValueError: If reference is not a Swarm reference (64 or 128 hex
                characters); it is placed in the URL path.
        """
        from .file_utils import is_swarm_reference
        if not is_swarm_reference(reference):
            raise ValueError(f"Not a Swarm reference (64 or 128 hex characters): {reference!r}")
        url = self._make_url(f"/api/v1/data/{reference.lower()}")
        if verbose:
            print(f"--- DEBUG: Download Data ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, timeout=60)
            if verbose:
                print(f"DEBUG: Download status: {response.status_code}")
            if response.status_code == 404:
                raise FileNotFoundError(f"Data not found on Swarm: {reference}")
            self._raise_for_gateway_error(response)
            if verbose:
                print(f"DEBUG: Downloaded {len(response.content)} bytes")
            return response.content
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Download failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to download {reference}: {self._redact(e)}") from e

    # --- Wallet ---

    def get_wallet(self, verbose: bool = False) -> WalletResponse:
        """
        Get wallet information.

        Returns:
            WalletResponse with address and balance.
        """
        url = self._make_url("/api/v1/wallet")
        if verbose:
            print(f"--- DEBUG: Get Wallet ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Get wallet status: {response.status_code}")
            self._raise_for_gateway_error(response)
            data = response.json()
            return WalletResponse.model_validate(data)
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Get wallet failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to get wallet info: {self._redact(e)}") from e

    def get_chequebook(self, verbose: bool = False) -> ChequebookResponse:
        """
        Get chequebook information.

        Returns:
            ChequebookResponse with address and balances.
        """
        url = self._make_url("/api/v1/chequebook")
        if verbose:
            print(f"--- DEBUG: Get Chequebook ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Get chequebook status: {response.status_code}")
            self._raise_for_gateway_error(response)
            data = response.json()
            return ChequebookResponse.model_validate(data)
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Get chequebook failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to get chequebook info: {self._redact(e)}") from e

    # --- Stamp Pool ---

    # Mapping from size name to depth
    SIZE_TO_DEPTH = {
        "small": 17,
        "medium": 20,
        "large": 22,
    }

    def get_pool_status(self, verbose: bool = False) -> PoolStatusResponse:
        """
        Get current stamp pool status.

        Returns:
            PoolStatusResponse with pool state and available stamps.

        Raises:
            PoolNotEnabledError: If pool is not enabled on this gateway
        """
        url = self._make_url("/api/v1/pool/status")
        if verbose:
            print(f"--- DEBUG: Get Pool Status ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Pool status response: {response.status_code}")

            if response.status_code == 404:
                raise PoolNotEnabledError("Stamp pool is not enabled on this gateway.")

            self._raise_for_gateway_error(response)
            data = response.json()
            return PoolStatusResponse.model_validate(data)
        except PoolNotEnabledError:
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Get pool status failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to get pool status: {self._redact(e)}") from e

    def get_pool_available_count(
        self,
        size: Optional[str] = None,
        depth: Optional[int] = None,
        verbose: bool = False,
    ) -> int:
        """
        Get count of available stamps in pool for given size/depth.

        Args:
            size: Size preset ('small', 'medium', 'large')
            depth: Specific depth (overrides size)
            verbose: Enable debug output

        Returns:
            Number of available stamps matching the criteria.

        Raises:
            PoolNotEnabledError: If pool is not enabled on this gateway
        """
        status = self.get_pool_status(verbose=verbose)

        if not status.enabled:
            raise PoolNotEnabledError("Stamp pool is not enabled on this gateway.")

        # Determine target depth
        target_depth = depth
        if target_depth is None and size:
            target_depth = self.SIZE_TO_DEPTH.get(size.lower())
        if target_depth is None:
            # Default to small if neither specified
            target_depth = self.SIZE_TO_DEPTH["small"]

        # Count stamps for specific depth
        depth_str = str(target_depth)
        return len(status.available_stamps.get(depth_str, []))

    def list_pool_stamps(self, verbose: bool = False) -> List[PoolStampInfo]:
        """
        List all stamps currently available in the pool.

        Returns:
            List of PoolStampInfo objects.

        Raises:
            PoolNotEnabledError: If pool is not enabled on this gateway
        """
        url = self._make_url("/api/v1/pool/available")
        if verbose:
            print(f"--- DEBUG: List Pool Stamps ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: List pool stamps response: {response.status_code}")

            if response.status_code == 404:
                raise PoolNotEnabledError("Stamp pool is not enabled on this gateway.")

            self._raise_for_gateway_error(response)
            data = response.json()
            # The gateway answers with a bare list; older shapes wrapped it
            # as {"stamps": [...], "count": n}.
            stamps_data = data.get("stamps", data) if isinstance(data, dict) else data
            if isinstance(stamps_data, list):
                return [PoolStampInfo.model_validate(item) for item in stamps_data]
            return []
        except PoolNotEnabledError:
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: List pool stamps failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to list pool stamps: {self._redact(e)}") from e

    def acquire_stamp_from_pool(
        self,
        size: Optional[str] = None,
        depth: Optional[int] = None,
        verbose: bool = False,
    ) -> AcquireStampResponse:
        """
        Acquire a stamp from the pool for immediate use.

        This is much faster than purchasing a new stamp (~5 seconds vs >1 minute).

        Args:
            size: Preferred size ('small', 'medium', 'large')
            depth: Specific depth (overrides size)
            verbose: Enable debug output

        Returns:
            AcquireStampResponse with batch_id, depth, size_name, fallback_used.

        Raises:
            PoolNotEnabledError: If pool is not enabled on this gateway
            PoolEmptyError: If no stamps available for requested size/depth
            PoolAcquisitionError: If acquisition fails despite availability
            PaymentSettledNotDeliveredError: If a paid acquire is answered
                2xx with success false: the payment was collected (#209)
        """
        size_desc = size or "default"
        if depth:
            size_desc = f"depth {depth}"

        # Attempt acquisition
        url = self._make_url("/api/v1/pool/acquire")
        payload = {}
        if size:
            payload["size"] = size
        if depth:
            payload["depth"] = depth

        if verbose:
            print(f"--- DEBUG: Acquire Stamp from Pool ---")
            print(f"URL: POST {self._redact(url)}")
            print(f"Payload: {payload}")

        try:
            response = self._make_paid_request(
                "POST",
                url,
                json=payload,
                headers=self._get_headers(),
                timeout=self.PAID_REQUEST_TIMEOUT,
                verbose=verbose,
            )
            if verbose:
                print(f"DEBUG: Acquire response: {response.status_code}")
            self._raise_for_gateway_error(response)
            with self._reading_paid_result(response):
                result = AcquireStampResponse.model_validate(response.json())
                if result.success:
                    self._require_batch_id(result.batch_id, response, "acquire stamp")

            if not result.success:
                # Gateway-authored text, cleaned before it is shown (#209, as #151)
                # One closing mark: a period is added unless it ends in !, ? or
                # the ellipsis of a message cut to length (#209)
                message = (self._clean(result.message, limit=300) or "").rstrip(". ") \
                    or "no reason given"
                end = "" if message.endswith(("!", "?", "\u2026")) else "."
                payment = getattr(response, "x402_payment", None)
                if payment:
                    # swarm_connect settles every paid request it answers with
                    # 2xx (the handler before handing the batch over, or the
                    # x402 middleware), so a paid success:false was charged
                    # and delivered nothing. A retry would pay again (#209).
                    raise PaymentSettledNotDeliveredError(
                        f"The payment was collected, but the gateway answered HTTP "
                        f"{response.status_code} without a stamp: {message}{end}",
                        status_code=response.status_code, **payment,
                    )
                raise PoolAcquisitionError(
                    f"Failed to acquire stamp from pool: {message}{end} "
                    "Retry may succeed.",
                    available_count=0,
                )

            if verbose:
                print(f"DEBUG: Acquired stamp: {result.batch_id} "
                      f"(size={_sanitize_gateway_text(result.size_name)}, depth={result.depth})")
                if result.fallback_used:
                    print(f"DEBUG: Note: A larger stamp was used as fallback")

            return result

        except (PoolNotEnabledError, PoolEmptyError, PoolAcquisitionError):
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Acquire stamp failed: {self._redact(e)}")
            raise PoolAcquisitionError(
                f"Failed to acquire stamp from pool: {self._redact(e)}",
                available_count=0,
            ) from e

    def check_stamp_health(
        self,
        stamp_id: str,
        verbose: bool = False,
    ) -> StampHealthCheckResponse:
        """
        Perform health check on a specific stamp.

        Checks if the stamp can be used for uploads and reports
        any errors or warnings.

        Args:
            stamp_id: The stamp batch ID to check
            verbose: Enable debug output

        Returns:
            StampHealthCheckResponse with health status.

        Raises:
            StampNotFoundError: If the stamp does not exist
        """
        from .file_utils import is_stamp_id
        if not is_stamp_id(stamp_id):
            raise ValueError(f"Not a stamp ID (64 hex characters): {stamp_id!r}")
        url = self._make_url(f"/api/v1/stamps/{stamp_id.lower()}/check")
        if verbose:
            print(f"--- DEBUG: Check Stamp Health ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Stamp health check response: {response.status_code}")

            if response.status_code == 404:
                raise StampNotFoundError(f"Stamp {stamp_id} not found.")

            self._raise_for_gateway_error(response)
            data = response.json()
            return StampHealthCheckResponse.model_validate(data)
        except StampNotFoundError:
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Stamp health check failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to check stamp health: {self._redact(e)}") from e

    # --- Notary Signing ---

    def get_notary_info(self, verbose: bool = False) -> NotaryInfoResponse:
        """
        Get notary service status and signer address.

        Returns:
            NotaryInfoResponse with enabled, available, address, and message.

        Raises:
            NotaryNotEnabledError: If notary endpoint returns 404
        """
        url = self._make_url("/api/v1/notary/info")
        if verbose:
            print(f"--- DEBUG: Get Notary Info ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Notary info response: {response.status_code}")

            if response.status_code == 404:
                raise NotaryNotEnabledError("Notary signing is not enabled on this gateway.")

            self._raise_for_gateway_error(response)
            data = response.json()
            return NotaryInfoResponse.model_validate(data)
        except NotaryNotEnabledError:
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Get notary info failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to get notary info: {self._redact(e)}") from e

    def get_notary_status(self, verbose: bool = False) -> NotaryStatusResponse:
        """
        Get simplified notary service status (health check).

        Returns:
            NotaryStatusResponse with enabled and available flags.

        Raises:
            NotaryNotEnabledError: If notary endpoint returns 404
        """
        url = self._make_url("/api/v1/notary/status")
        if verbose:
            print(f"--- DEBUG: Get Notary Status ---")
            print(f"URL: GET {self._redact(url)}")

        try:
            response = requests.get(url, headers=self._get_headers(), timeout=10)
            if verbose:
                print(f"DEBUG: Notary status response: {response.status_code}")

            if response.status_code == 404:
                raise NotaryNotEnabledError("Notary signing is not enabled on this gateway.")

            self._raise_for_gateway_error(response)
            data = response.json()
            return NotaryStatusResponse.model_validate(data)
        except NotaryNotEnabledError:
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Get notary status failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to get notary status: {self._redact(e)}") from e

    def upload_data_with_signing(
        self,
        data: bytes,
        stamp_id: str,
        sign: str = "notary",
        content_type: str = "application/json",
        verbose: bool = False,
        *,
        owner_proof=None,
    ) -> SignedDocumentResponse:
        """
        Upload data to Swarm with notary signing.

        The gateway will add a cryptographic signature to the document
        before storing it on Swarm.

        Args:
            data: The bytes to upload (must be valid JSON with 'data' field)
            stamp_id: Postage stamp ID to use
            sign: Signing mode, currently only 'notary' is supported
            content_type: Content type (always forced to application/json for signing)
            verbose: Enable debug output
            owner_proof: An OwnerProof for a stamp you own, as for upload_data (#202).

        Returns:
            SignedDocumentResponse with the reference. signed_document is
            always None: the gateway's answer carries no signed document and
            the field is not read from it. Read the stored record back with
            download_data() to see its signature.

        Raises:
            NotaryNotEnabledError: If notary is not enabled
            NotaryNotConfiguredError: If notary is enabled but not configured
            InvalidDocumentFormatError: If document is not valid JSON or missing 'data' field
            ValueError: If the gateway does not accept the `sign` option
            ConnectionError: If the request fails, or the gateway sends no reference
            OwnerProofError: If owner_proof cannot be sent, as for upload_data
        """
        url = self._make_url("/api/v1/data/")
        params = {
            "stamp_id": stamp_id.lower(),
            "sign": sign,
            "content_type": "application/json",  # Always JSON for signed documents
        }
        request_url = self._make_url("/api/v1/data/", params)

        if verbose:
            print(f"--- DEBUG: Upload Data with Signing ---")
            print(f"URL: POST {self._redact(url)}")
            print(f"Params: {params}")
            print(f"Data size: {len(data)} bytes")

        try:
            # Gateway expects multipart form data
            files = {"file": ("data", data, "application/json")}
            headers = {}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            if self.free_tier:
                headers["X-Payment-Mode"] = "free"

            if owner_proof is not None:
                # Free tier with the proof; never paid (#202)
                response = self._send_owner_proof_upload(request_url, params, files, headers, owner_proof,
                                                           verbose)
            else:
                # Use _make_paid_request for x402 support
                response = self._make_paid_request(
                    "POST",
                    request_url,
                    files=files,
                    headers=headers,
                    timeout=self.PAID_REQUEST_TIMEOUT,
                    verbose=verbose,
                )

            if verbose:
                print(f"DEBUG: Upload with signing status: {response.status_code}")

            # Notary refusals. The code and message are read the same way as
            # for any gateway error: top level (current gateways) or under
            # `detail` (older ones), so the message is text, never a dict (#194).
            if response.status_code == 400:
                error_code, error_message = self._gateway_error(response)
                if error_code == "NOTARY_NOT_ENABLED":
                    raise NotaryNotEnabledError(
                        "Notary signing is not enabled on this gateway."
                    )
                if error_code == "NOTARY_NOT_CONFIGURED":
                    raise NotaryNotConfiguredError(
                        "Notary is enabled but not fully configured on this gateway."
                    )
                if error_code == "INVALID_DOCUMENT_FORMAT":
                    raise InvalidDocumentFormatError(
                        f"Invalid document format: {error_message or 'no reason given'}"
                    )
                if error_code == "INVALID_SIGN_OPTION":
                    raise ValueError(error_message or f"Invalid sign option: {sign}")

            self._raise_for_gateway_error(response)
            with self._reading_paid_result(response):
                data_response = response.json()

                # The gateway answers with the reference (and message, expires_at,
                # timing); it sends no signed document, and none is read (#172)
                reference = self._require_reference(data_response, response, "upload data with signing")
                message = data_response.get("message")

            if verbose:
                print(f"DEBUG: Upload reference: {reference}")

            return SignedDocumentResponse(reference=reference, message=message)

        except (NotaryNotEnabledError, NotaryNotConfiguredError, InvalidDocumentFormatError):
            raise
        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Upload with signing failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to upload data with signing: {self._redact(e)}") from e

    def upload_manifest(
        self,
        tar_path: str,
        stamp_id: str,
        validate_stamp: bool = True,
        deferred: bool = False,
        include_timing: bool = False,
        redundancy: Optional[int] = None,
        verbose: bool = False,
        *,
        owner_proof=None,
    ) -> ManifestUploadResponse:
        """Upload a TAR archive as a Swarm manifest.

        Creates a manifest that preserves directory structure and allows
        individual file access via path-based URLs.

        Args:
            tar_path: Path to the TAR archive file.
            stamp_id: Postage stamp ID to use.
            validate_stamp: Whether to validate stamp before upload.
            deferred: Use deferred upload mode.
            include_timing: Include timing breakdown in response.
            redundancy: Erasure coding level 0-4. None sends no level, and the
                gateway uses its default (2).
            verbose: Enable debug output.
            owner_proof: An OwnerProof for a stamp you own, as for upload_data (#202).

        Returns:
            ManifestUploadResponse with reference and file count.

        Raises:
            ValueError: If redundancy is not an integer from 0 to 4.
            OwnerProofError: If owner_proof cannot be sent, as for upload_data.
        """
        if redundancy is not None and (
            isinstance(redundancy, bool) or not isinstance(redundancy, int) or not 0 <= redundancy <= 4
        ):
            raise ValueError(f"redundancy must be an integer from 0 to 4, not {redundancy!r}")
        url = self._make_url("/api/v1/data/manifest")
        params = {"stamp_id": stamp_id.lower()}
        if not validate_stamp:
            params["validate_stamp"] = "false"
        if deferred:
            params["deferred"] = "true"
        if include_timing:
            params["include_timing"] = "true"
        if redundancy is not None:
            params["redundancy"] = str(redundancy)
        request_url = self._make_url("/api/v1/data/manifest", params)

        if verbose:
            print(f"--- DEBUG: Upload Manifest ---")
            print(f"URL: POST {self._redact(url)}")
            print(f"Params: {params}")
            print(f"TAR file: {tar_path}")

        try:
            with open(tar_path, "rb") as f:
                tar_data = f.read()

            if verbose:
                print(f"DEBUG: TAR size: {len(tar_data)} bytes")

            files = {"file": ("collection.tar", tar_data, "application/x-tar")}
            headers = {}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"
            if self.free_tier:
                headers["X-Payment-Mode"] = "free"

            if owner_proof is not None:
                # Free tier with the proof; never paid (#202)
                response = self._send_owner_proof_upload(request_url, params, files, headers, owner_proof,
                                                           verbose)
            else:
                response = self._make_paid_request(
                    "POST",
                    request_url,
                    files=files,
                    headers=headers,
                    timeout=self.PAID_REQUEST_TIMEOUT,
                    verbose=verbose,
                )

            if verbose:
                print(f"DEBUG: Upload manifest status: {response.status_code}")

            self._raise_for_gateway_error(response)
            with self._reading_paid_result(response):
                data = response.json()

                timing = None
                if include_timing and "timing" in data:
                    timing = ManifestUploadTiming.model_validate(data["timing"])

                result = ManifestUploadResponse(
                    reference=self._require_reference(data, response, "upload manifest"),
                    file_count=data.get("file_count"),
                    message=data.get("message"),
                    timing=timing,
                )

            if verbose:
                print(f"DEBUG: Manifest reference: {result.reference}")
                if result.file_count is not None:
                    print(f"DEBUG: File count: {result.file_count}")

            return result

        except requests.exceptions.RequestException as e:
            if verbose:
                print(f"ERROR: Upload manifest failed: {self._redact(e)}")
            raise ConnectionError(f"Failed to upload manifest: {self._redact(e)}") from e
