"""Gateway selection for the tests that call a live gateway (#258).

tests/test_integration.py and the live demos in tests/test_examples.py use
the gateway that ``select_test_gateway_url()`` returns:

1. ``INTEGRATION_GATEWAY_URL``, if it is set and not empty.
2. Else ``PROVENANCE_GATEWAY_URL`` (the variable that CI sets), if it is set
   and not empty.
3. Else the staging gateway, https://provenance-gateway.dev.datafund.io.

A production gateway URL is refused unless ``ALLOW_PRODUCTION_TESTS=1`` is
also set: ``select_test_gateway_url()`` raises ``ProductionGatewayRefused``,
and the tests skip with its message. The live tests buy stamps and upload
data, so they must not use production storage and the free allowance by
accident.

``pinned_gateway_env_fixture()`` makes the module-scoped autouse fixture that
both live test modules use. While a module runs, it sets
``PROVENANCE_GATEWAY_URL`` in ``os.environ``, ``config.GATEWAY_URL`` and the
in-process CLI's ``_backend_config["gateway_url"]`` to the selected URL, or
to ``REFUSED_GATEWAY_SENTINEL`` (an address nothing listens on) when
production is refused, and restores the old values afterwards. So a
``GatewayClient()`` built with the default URL, a CLI subprocess that
inherits the environment, and a ``CliRunner`` call use that value and never
the production default.

This module is not a test file. Its functions are tested in
tests/test_live_gateway.py, without network access.
"""

import os
import sys
from contextlib import contextmanager
from typing import Iterator, Mapping, Optional
from urllib.parse import urlsplit

import pytest
import requests

from swarm_provenance_uploader.config import GATEWAY_DEFAULT_URL, GATEWAY_STAGING_URL

STAGING_TEST_GATEWAY_URL = GATEWAY_STAGING_URL
PRODUCTION_GATEWAY_URL = GATEWAY_DEFAULT_URL
ALLOW_PRODUCTION_VAR = "ALLOW_PRODUCTION_TESTS"

# PROVENANCE_GATEWAY_URL in the live test modules when production is refused:
# port 9 (discard) on the loopback address, where nothing answers.
REFUSED_GATEWAY_SENTINEL = "http://127.0.0.1:9"

# Checked in this order; the first one that is set and not empty is used.
GATEWAY_URL_VARS = ("INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL")


class ProductionGatewayRefused(Exception):
    """The selected gateway is production, and ALLOW_PRODUCTION_TESTS=1 is not set."""


def _hostname(url: str) -> Optional[str]:
    """The lowercased host name of a URL, also of one written without a scheme."""
    text = url.strip()
    if "://" not in text:
        text = "//" + text
    try:
        host = urlsplit(text).hostname
    except ValueError:
        return None
    return host.rstrip(".") if host else None


def is_production_gateway(url: str) -> bool:
    """True if the URL points at the production gateway host."""
    return _hostname(url) == _hostname(PRODUCTION_GATEWAY_URL)


def select_test_gateway_url(environ: Optional[Mapping[str, str]] = None) -> str:
    """Return the gateway URL for live tests, or raise ProductionGatewayRefused."""
    env = os.environ if environ is None else environ
    source = None
    url = None
    for name in GATEWAY_URL_VARS:
        value = (env.get(name) or "").strip()
        if value:
            source, url = name, value
            break
    if url is None:
        return STAGING_TEST_GATEWAY_URL

    if is_production_gateway(url) and env.get(ALLOW_PRODUCTION_VAR) != "1":
        raise ProductionGatewayRefused(
            f"Refusing to run live tests against the production gateway "
            f"({url}, from {source}). The tests buy stamps and upload data. "
            f"Unset {source} to use the staging gateway "
            f"({STAGING_TEST_GATEWAY_URL}), or set {ALLOW_PRODUCTION_VAR}=1 "
            f"to run them against production."
        )
    return url


def is_gateway_available(url: str, timeout: float = 5) -> bool:
    """True if GET <url>/ answers 200."""
    try:
        resp = requests.get(f"{url.rstrip('/')}/", timeout=timeout)
        return resp.status_code == 200
    except requests.RequestException:
        return False


def gateway_env_value(environ: Optional[Mapping[str, str]] = None) -> str:
    """The selected URL, or REFUSED_GATEWAY_SENTINEL when production is refused."""
    try:
        return select_test_gateway_url(environ)
    except ProductionGatewayRefused:
        return REFUSED_GATEWAY_SENTINEL


_CLI_MODULE = "swarm_provenance_uploader.cli"


@contextmanager
def pinned_gateway_env() -> Iterator[str]:
    """Pin the gateway URL for code that does not get one passed in.

    Sets os.environ["PROVENANCE_GATEWAY_URL"] (read by GatewayClient() and
    by CLI subprocesses) and the values the in-process CLI read at import:
    swarm_provenance_uploader.config.GATEWAY_URL and, when the CLI module is
    loaded, cli._backend_config["gateway_url"]. All are restored on exit. A
    CLI module first imported inside the pin read the pinned value, so on
    exit it gets the config value restored.
    """
    from swarm_provenance_uploader import config

    name = "PROVENANCE_GATEWAY_URL"
    value = gateway_env_value(os.environ)
    old_env = os.environ.get(name)
    old_config = config.GATEWAY_URL
    cli = sys.modules.get(_CLI_MODULE)
    old_cli = cli._backend_config["gateway_url"] if cli is not None else None

    os.environ[name] = value
    config.GATEWAY_URL = value
    if cli is not None:
        cli._backend_config["gateway_url"] = value
    try:
        yield value
    finally:
        if old_env is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old_env
        config.GATEWAY_URL = old_config
        cli_now = sys.modules.get(_CLI_MODULE)
        if cli_now is not None:
            cli_now._backend_config["gateway_url"] = (
                old_cli if cli_now is cli else old_config
            )


# The fixtures pinned_gateway_env_fixture() made, so a test can check that a
# live test module has one.
PINNED_ENV_FIXTURES = []


def pinned_gateway_env_fixture():
    """A module-scoped autouse fixture that runs the module in pinned_gateway_env().

    Assign it to a module-level name in the test module that uses it.
    """
    @pytest.fixture(scope="module", autouse=True)
    def _pinned_gateway_env():
        with pinned_gateway_env() as value:
            yield value

    PINNED_ENV_FIXTURES.append(_pinned_gateway_env)
    return _pinned_gateway_env
