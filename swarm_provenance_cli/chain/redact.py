"""Redact RPC URLs before they are shown to the user.

RPC URLs often carry a provider API key: in the path (Alchemy ``/v2/<key>``,
Infura ``/v3/<key>``), in the query (``?apikey=``) or as basic auth
(``user:password@``). Error texts from ``requests``, ``urllib3`` and ``web3``
repeat the full URL, or its path and query. These helpers keep the scheme,
host and port, which tell the user which endpoint failed, and replace the rest.

Some texts quote parts of the URL with no recognizable URL around them, for
example an HTML error page that says "The requested URL /v2/<key> was not
found". ChainProvider therefore registers the secret parts of each configured
RPC URL with :func:`register_url_secrets`, and :func:`redact_urls` replaces
those exact strings wherever they appear.

Standard library only, so they work without the ``blockchain`` extra.
"""

import html
import re
import secrets
import threading
from typing import Iterable, List, Optional, Tuple
from urllib.parse import quote, unquote, unquote_plus, urlsplit

# What replaces the path, query, fragment and user:password of a URL
PLACEHOLDER = "…"

# A URL with any scheme, also a misspelled one such as "htps://". Stops at
# whitespace, quotes and angle brackets. The scheme is at most 32 characters:
# an unbounded run made matching quadratic on long texts such as
# "a.a.a.…" or "a-a-a-…", which web3 copies from a non-JSON RPC answer.
# There is no word boundary before the scheme, so a URL directly after a
# digit, an underscore or a percent-encoded character ("rpc_https://…",
# "%22https://…") is matched too. The scheme limit keeps this linear.
_URL_RE = re.compile(r"[a-z][a-z0-9+.-]{0,31}://[^\s\"'<>]+", re.IGNORECASE)

# A scheme at the start of a string
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)

# requests quotes the URL as given, also when it has no scheme:
# "No connection adapters were found for '<url>'", "Invalid URL '<url>': ..."
_QUOTED_URL_RE = re.compile(
    r"((?:No connection adapters were found for|Invalid URL) ')([^']*)(')",
    re.IGNORECASE,
)

# Secret parts of configured RPC URLs shorter than this are not registered:
# a short string would also match ordinary words in error texts.
MIN_SECRET_LENGTH = 8

_secrets_lock = threading.Lock()
_secrets: set = set()
# Registered secrets, longest first, so a longer one is replaced before a part of it
_secrets_sorted: Tuple[str, ...] = ()

# urllib3 prints only the path and query: "Max retries exceeded with url: /v2/<key>?a=b"
_URL_PATH_RE = re.compile(r"(\burl: )(/[^\s\"'<>]*)", re.IGNORECASE)

# Punctuation that usually ends a sentence or a bracket rather than the URL
_TRAILING = ".,;:!?)]}"


def redact_url(url: Optional[str]) -> Optional[str]:
    """
    Return ``url`` with only its scheme, host and port.

    The path, query, fragment and any ``user:password@`` are replaced with
    a placeholder: ``https://base-sepolia.g.alchemy.com/v2/KEY`` becomes
    ``https://base-sepolia.g.alchemy.com/…``. A URL with nothing to remove
    is returned unchanged. Text that is not a URL with a host is replaced
    entirely, since it cannot be shortened safely.

    Args:
        url: The URL to redact. None and "" are returned as they are; any
            other non-string value is converted with str() first.

    Returns:
        The redacted URL.
    """
    if not url:
        return url
    if not isinstance(url, str):
        # A caller may hold a non-string (a mock, a URL object): redact its text
        url = str(url)
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        port = parts.port
    except ValueError:
        return PLACEHOLDER
    if not parts.scheme or not host:
        return PLACEHOLDER
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    base = f"{parts.scheme}://{host}"
    if port is not None:
        base += f":{port}"
    hidden = (
        (parts.path not in ("", "/"))
        or parts.query
        or parts.fragment
        or "@" in parts.netloc
        # A "?" or "#" with nothing after it is still not the bare host
        or url.strip().endswith(("?", "#"))
    )
    if not hidden:
        return base + ("/" if parts.path == "/" else "")
    return f"{base}/{PLACEHOLDER}"


def _redact_loose(value: str) -> str:
    """Redact a URL that may have no scheme, such as ``127.0.0.1:8545/v2/<key>``."""
    if _SCHEME_RE.match(value):
        return redact_url(value)
    authority, rest = re.match(r"([^/?#]*)(.*)", value, re.DOTALL).groups()
    had_userinfo = "@" in authority
    authority = authority.rsplit("@", 1)[-1]
    if not authority:
        return PLACEHOLDER
    if rest in ("", "/") and not had_userinfo:
        return value
    return f"{authority}/{PLACEHOLDER}"


def _looks_like_credential(piece: str) -> bool:
    """True for a single path segment or query value that may be a key.

    Short words such as a network name (``base-sepolia``) and hex-only or
    digit-only strings such as ``deadbeef`` are not keys, and redacting them
    would also cut chain names, addresses and transaction hashes.
    """
    if len(piece) >= 16:
        return True
    return (
        len(piece) >= MIN_SECRET_LENGTH
        and any(c.isalpha() for c in piece)
        and any(c.isdigit() for c in piece)
    )


# Query parameter names whose value is a credential, whatever it looks like
_CREDENTIAL_PARAMS = frozenset({
    "key", "apikey", "api_key", "api-key", "token", "access_token", "accesstoken",
    "dkey", "auth", "secret", "password",
})


def _secret_parts(url: str) -> Tuple[List[str], List[str]]:
    """
    The parts of a URL that may hold a credential: everything but the scheme and host.

    Returns:
        (whole, pieces): ``whole`` holds the path with query and fragment, the
        path, query, fragment, ``user:password``, password, the last non-empty
        path segment (where providers put the key) and the values of
        credential-named query parameters (``apikey=``, ``token=`` and so on).
        These are registered when long enough, whatever they look like.
        ``pieces`` holds the user name, the other path segments and the other
        query values, which are registered only when they look like a
        credential. Query keys are never returned.
    """
    rest_of_url = _SCHEME_RE.sub("", url.strip(), count=1)
    authority, rest = re.match(r"([^/?#]*)(.*)", rest_of_url, re.DOTALL).groups()
    whole: List[str] = []
    pieces: List[str] = []
    if "@" in authority:
        userinfo = authority.rsplit("@", 1)[0]
        user, _, password = userinfo.partition(":")
        whole.extend([userinfo, password])
        pieces.append(user)
    if rest:
        before_fragment, _, fragment = rest.partition("#")
        path, _, query = before_fragment.partition("?")
        whole.extend([rest, before_fragment, path, query, fragment])
        segments = [seg for seg in path.split("/") if seg]
        if segments:
            whole.append(segments[-1])
            pieces.extend(segments[:-1])
        for pair in query.split("&"):
            name, _, value = pair.partition("=")
            if unquote(name).strip().lower() in _CREDENTIAL_PARAMS:
                whole.append(value)
            else:
                pieces.append(value)
    return whole, pieces


def register_url_secrets(urls: Iterable[Optional[str]], public: Iterable[str] = ()) -> None:
    """
    Remember the secret parts of RPC URLs, so :func:`redact_urls` removes them.

    For each URL, the path, query, fragment, ``user:password``, password, last
    non-empty path segment, and the values of credential-named query
    parameters (key, apikey, api_key, api-key, token, access_token,
    accesstoken, dkey, auth, secret, password) are registered when they are at
    least MIN_SECRET_LENGTH characters long. The user name, the other path
    segments and the other query values are registered only when they look
    like a credential: at least 16 characters, or at least
    MIN_SECRET_LENGTH characters with both a letter and a digit. Query keys,
    the scheme, the host and the port are never registered. Percent-encoded,
    decoded and HTML-escaped forms are registered too.

    Args:
        urls: The configured RPC URLs (primary and fallbacks). None is skipped.
        public: Strings that are not secret, such as chain names and preset
            URLs. A part equal to one of them, or contained in one, is skipped.
    """
    public = [p for p in public if p]

    def is_public(form: str) -> bool:
        return any(form in p for p in public)

    found = set()
    for url in urls:
        if not url:
            continue
        whole, pieces = _secret_parts(str(url))
        candidates = whole + [p for p in pieces if _looks_like_credential(p)]
        for part in candidates:
            for form in (part, unquote(part), quote(part, safe="/"), quote(part, safe=""),
                         html.escape(part)):
                if len(form) >= MIN_SECRET_LENGTH and form.strip("/") and not is_public(form):
                    found.add(form)
    global _secrets_sorted
    with _secrets_lock:
        if found <= _secrets:
            return
        _secrets.update(found)
        _secrets_sorted = tuple(sorted(_secrets, key=len, reverse=True))


def clear_url_secrets() -> None:
    """Forget all registered URL secrets (for tests)."""
    global _secrets_sorted
    with _secrets_lock:
        _secrets.clear()
        _secrets_sorted = ()


def redact_urls(text: Optional[str]) -> Optional[str]:
    """
    Redact every URL in an error text, and keep the rest of the text.

    Full URLs, with any scheme, are shortened with :func:`redact_url`. The
    URL that requests quotes in "No connection adapters were found for '...'"
    and "Invalid URL '...'" is shortened even without a scheme. The bare path
    that urllib3 prints (``with url: /v2/<key>``) is replaced with the
    placeholder. Last, every secret registered with
    :func:`register_url_secrets` is replaced wherever it appears.
    The HTTP status and the error description stay, for example
    ``401 Client Error: Unauthorized for url: https://host/…``.

    Args:
        text: An error message, or ``str()`` of an exception.

    Returns:
        The text without URL paths, queries or credentials.
    """
    if not text:
        return text

    def _full(match: "re.Match") -> str:
        url = match.group(0)
        stripped = url.rstrip(_TRAILING)
        return redact_url(stripped) + url[len(stripped):]

    text = _QUOTED_URL_RE.sub(lambda m: m.group(1) + _redact_loose(m.group(2)) + m.group(3), text)
    text = _URL_RE.sub(_full, text)
    text = _URL_PATH_RE.sub(lambda m: f"{m.group(1)}/{PLACEHOLDER}", text)
    for secret in _secrets_sorted:
        if secret in text:
            text = text.replace(secret, f"/{PLACEHOLDER}" if secret.startswith("/") else PLACEHOLDER)
    return text


# Path segments and query values of a gateway URL shorter than this are not
# replaced on their own: "v1" or "api" would also match ordinary text.
MIN_GATEWAY_PIECE_LENGTH = 4

# Every secret part of a gateway URL is replaced only where it stands alone:
# a part that starts (ends) with a letter or digit must not have a letter or
# digit just before (after) it. A percent-encoded separator (%2F, %3F, %26,
# %3D, %23, %20, either case) also counts as a boundary. So "beef" or "2026"
# inside a hash, an address, a stamp ID or a timestamp ("0xdeadbeef…",
# "2026-01-21") is left as it is, while "key k3y. Tenant: k3y: no" loses it.
_ALNUM = "A-Za-z0-9"
_ENCODED_BOUNDARY = r"%(?i:2F|3F|26|3D|23|20)"
_LEFT_BOUNDARY = rf"(?:(?<![{_ALNUM}])|(?<={_ENCODED_BOUNDARY}))"
_RIGHT_BOUNDARY = rf"(?:(?![{_ALNUM}])|(?={_ENCODED_BOUNDARY}))"


def _standalone_pattern(form: str) -> str:
    """A regular expression for ``form`` where it stands alone (see _LEFT_BOUNDARY)."""
    left = _LEFT_BOUNDARY if form[:1].isascii() and form[:1].isalnum() else ""
    right = _RIGHT_BOUNDARY if form[-1:].isascii() and form[-1:].isalnum() else ""
    return left + re.escape(form) + right


def _gateway_secret_parts(gateway_url: Optional[str]) -> Tuple[List[str], List[str]]:
    """
    The parts of a gateway URL that must not be shown.

    Returns:
        (whole, pieces). ``whole``: the path, the query, the fragment, the
        path with query and fragment, and with user info ``user:password`` and
        the password (2 characters or more), or ``user@`` when there is no
        password. The user name alone is never replaced: it is often an
        ordinary word. ``pieces``: the path segments and query values of at
        least MIN_GATEWAY_PIECE_LENGTH characters, so a text that holds only
        part of the path (cut to length) still loses them. All of them are
        replaced only where they stand alone (see _LEFT_BOUNDARY). Both are empty when the URL
        has nothing to hide (no user info, no path but "/", no query, no
        fragment), so a normal gateway URL such as
        ``https://provenance-gateway.datafund.io`` keeps printing as is.
    """
    if not gateway_url or not isinstance(gateway_url, str):
        return [], []
    rest_of_url = _SCHEME_RE.sub("", gateway_url.strip(), count=1)
    authority, rest = re.match(r"([^/?#]*)(.*)", rest_of_url, re.DOTALL).groups()
    whole: List[str] = []
    pieces: List[str] = []
    if "@" in authority:
        userinfo = authority.rsplit("@", 1)[0]
        user, colon, password = userinfo.partition(":")
        if colon:
            whole.extend([userinfo, password])
        else:
            whole.append(f"{userinfo}@")
    if rest.strip("/"):  # a path of only "/" has nothing to hide
        before_fragment, _, fragment = rest.partition("#")
        path, _, query = before_fragment.partition("?")
        whole.extend([rest, before_fragment, path.rstrip("/"), query, fragment])
        if rest.endswith(("?", "#")) and not (query or fragment):
            whole.append(rest[-1])
        values = [pair.partition("=")[2] for pair in query.split("&")]
        # The gateway form-decodes the query ("+" is a space) and may echo it so (#314)
        if "+" in query:
            whole.append(unquote_plus(query))
            values += [unquote_plus(v) for v in values if "+" in v]
        candidates = path.split("/") + values
        pieces.extend(c for c in candidates if len(c) >= MIN_GATEWAY_PIECE_LENGTH)
    return [p for p in whole if p], pieces


def _gateway_hidden_parts(gateway_url: Optional[str]) -> List[str]:
    """All secret parts of a gateway URL (see _gateway_secret_parts); empty when it has none."""
    whole, pieces = _gateway_secret_parts(gateway_url)
    return whole + pieces


def _gateway_host_text(gateway_url: Optional[str]) -> Optional[str]:
    """The host of the gateway URL as written, or None."""
    try:
        return urlsplit(gateway_url.strip()).hostname or None
    except (AttributeError, ValueError):
        return None


def _forms(part: str) -> set:
    """``part`` as given, percent-decoded, percent-encoded and HTML-escaped."""
    return {part, unquote(part), quote(part, safe="/"), quote(part, safe=""), html.escape(part)}


def redact_gateway_url(gateway_url: Optional[str]) -> Optional[str]:
    """
    The gateway URL as it may be shown: unchanged when it has nothing to hide,
    otherwise only its scheme, host and port (:func:`redact_url`).

    Unlike :func:`redact_url`, a URL with nothing to hide is returned exactly
    as given, without lowercasing the host or scheme.
    """
    if not _gateway_hidden_parts(gateway_url):
        return gateway_url
    return redact_url(gateway_url)


def redact_gateway_text(text: Optional[str], gateway_url: Optional[str]) -> Optional[str]:
    """
    Remove the secret parts of the configured gateway URL from a message.

    When the gateway URL has nothing to hide, ``text`` is returned unchanged.
    Otherwise every URL in the text is shortened with :func:`redact_urls`, and
    the gateway URL's user info, path, query and fragment are then replaced
    wherever they still appear, for example the bare path in
    ``POST /prefix/api/v1/data/``. Every part is replaced only where it
    stands alone, never inside a longer word, hash, ID, address or
    timestamp. Use it for free text (messages, errors), not for
    structured values, which must print exactly.

    Args:
        text: A message, or ``str()`` of an exception.
        gateway_url: The configured gateway URL.

    Returns:
        The text without the gateway URL's credentials, path or query.
    """
    if not text:
        return text
    whole, pieces = _gateway_secret_parts(gateway_url)
    if not whole and not pieces:
        return text
    text = str(text)
    forms = _gateway_forms(whole, pieces)
    host = _gateway_host_text(gateway_url)
    host_pattern = f"{re.escape(host)}(?::\\d+)?" if host else None

    # First the gateway's own URL and parts, before redact_urls: a quote or
    # another character that ends a URL for _URL_RE (' " < > and whitespace)
    # inside the password or the path would otherwise split them, and the
    # part after it would never be replaced. Host names stay as they are.
    shown = redact_url(gateway_url)
    for form in sorted(_forms(gateway_url.strip()) | _forms(gateway_url.strip().rstrip("/")), key=len,
                       reverse=True):
        # A function, not a template: the URL may hold backslashes (\d, \g<0>)
        text = re.sub(re.escape(form), lambda m: shown, text, flags=re.IGNORECASE)
    text = _replace_gateway_forms(text, forms, [_URL_HOST_RE.pattern] + ([host_pattern] if host_pattern else []))
    text = redact_urls(text)
    # Then again: the scheme://host:port of each URL (redact_urls has already
    # shortened it) and the gateway's own host are never rewritten
    return _replace_gateway_forms(text, forms, [_URL_RE.pattern] + ([host_pattern] if host_pattern else []))


# The host (and port) of a URL, after any user info: set aside, never rewritten
_URL_HOST_RE = re.compile(r"(?<=://)(?:[^/?#\s@]*@)?(?P<host>[^/?#\s@'\"<>:]+(?::\d+)?)")

# Characters that end a URL for _URL_RE, and a backtick: a secret part that
# holds one is also hidden by the text after it
_URL_STOP_CHARS = "'\"<>`"


def _gateway_forms(whole: List[str], pieces: List[str]) -> set:
    """Every form of the secret parts to replace (see redact_gateway_text)."""
    def tails(part: str, minimum: int) -> List[str]:
        found = []
        for i, ch in enumerate(part):
            if ch in _URL_STOP_CHARS or ch.isspace():
                tail = part[i + 1:]
                if len(tail) >= minimum:
                    found.append(tail)
        return found

    forms = {f for part in whole for f in _forms(part) if len(f) >= 2 and f.strip("/?#@")}
    forms |= {f for part in pieces for f in _forms(part) if len(f) >= MIN_GATEWAY_PIECE_LENGTH}
    forms |= {f for part in whole for t in tails(part, 2) for f in _forms(t) if len(f) >= 2 and f.strip("/?#@")}
    forms |= {f for part in pieces for t in tails(part, MIN_GATEWAY_PIECE_LENGTH) for f in _forms(t)
              if len(f) >= MIN_GATEWAY_PIECE_LENGTH}
    return forms


def _replace_gateway_forms(text: str, forms: set, protected: List[str]) -> str:
    """Replace each form where it stands alone, with the ``protected`` spans set aside.

    A protected pattern with a ``host`` group sets aside only that group.
    The spans are set aside behind a marker with a random token that the
    text does not contain, so text from the gateway cannot forge one.
    """
    token = secrets.token_hex(8)
    while token in text:
        token = secrets.token_hex(8)
    kept: List[str] = []

    def mark(value: str) -> str:
        kept.append(value)
        return f"\x00{token}{len(kept) - 1}\x00"

    def keep(match: "re.Match") -> str:
        if match.groupdict().get("host") is not None:
            start = match.start("host") - match.start()
            return match.group(0)[:start] + mark(match.group("host"))
        return mark(match.group(0))

    for pattern in protected:
        text = re.sub(pattern, keep, text, flags=re.IGNORECASE)
    # Longest first, so a longer part is replaced before a part of it
    for form in sorted(forms, key=len, reverse=True):
        replacement = f"/{PLACEHOLDER}" if form.startswith("/") else PLACEHOLDER
        text = re.sub(_standalone_pattern(form), lambda m, r=replacement: r, text, flags=re.IGNORECASE)
    return re.sub(rf"\x00{token}(\d+)\x00", lambda m: kept[int(m.group(1))], text)
