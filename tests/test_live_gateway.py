"""Unit tests for the gateway selection of the live tests (#258).

No test here contacts a gateway: HTTP is stubbed with requests-mock, which
fails every request that is not registered (NoMockAddress, or a
ConnectionError where a test registers that).
"""

import importlib.util
from pathlib import Path

import pytest
import requests
import requests_mock as requests_mock_lib

from tests import live_gateway
from tests import test_examples as examples_tests
from tests.live_gateway import (
    PRODUCTION_GATEWAY_URL,
    STAGING_TEST_GATEWAY_URL,
    ProductionGatewayRefused,
    is_gateway_available,
    is_production_gateway,
    select_test_gateway_url,
)

STAGING = "https://provenance-gateway.dev.datafund.io"
PRODUCTION = "https://provenance-gateway.datafund.io"
PRODUCTION_HOST = "provenance-gateway.datafund.io"


def _refuse_unregistered(mocker):
    """Answer every request that no later registration matches with a
    ConnectionError, as an unreachable host would (and record it)."""
    mocker.register_uri(requests_mock_lib.ANY, requests_mock_lib.ANY,
                        exc=requests.exceptions.ConnectionError)


def _hosts(mocker):
    return [request.hostname for request in mocker.request_history]


class TestConstants:
    def test_staging_and_production_urls(self):
        assert STAGING_TEST_GATEWAY_URL == STAGING
        assert PRODUCTION_GATEWAY_URL == PRODUCTION


class TestSelectTestGatewayUrl:
    def test_defaults_to_staging(self):
        assert select_test_gateway_url({}) == STAGING

    def test_empty_values_count_as_unset(self):
        # An unset CI secret arrives as ""
        env = {"INTEGRATION_GATEWAY_URL": "", "PROVENANCE_GATEWAY_URL": "  "}
        assert select_test_gateway_url(env) == STAGING

    def test_reads_provenance_gateway_url_as_ci_sets_it(self):
        env = {"PROVENANCE_GATEWAY_URL": "https://gw.example"}
        assert select_test_gateway_url(env) == "https://gw.example"

    def test_reads_integration_gateway_url(self):
        env = {"INTEGRATION_GATEWAY_URL": "https://int.example"}
        assert select_test_gateway_url(env) == "https://int.example"

    def test_integration_gateway_url_takes_precedence(self):
        env = {
            "INTEGRATION_GATEWAY_URL": "https://int.example",
            "PROVENANCE_GATEWAY_URL": "https://gw.example",
        }
        assert select_test_gateway_url(env) == "https://int.example"

    def test_empty_integration_url_falls_back_to_provenance_url(self):
        env = {"INTEGRATION_GATEWAY_URL": "", "PROVENANCE_GATEWAY_URL": "https://gw.example"}
        assert select_test_gateway_url(env) == "https://gw.example"

    def test_value_is_stripped(self):
        env = {"PROVENANCE_GATEWAY_URL": "  https://gw.example \n"}
        assert select_test_gateway_url(env) == "https://gw.example"

    def test_reads_os_environ_by_default(self, monkeypatch):
        monkeypatch.delenv("INTEGRATION_GATEWAY_URL", raising=False)
        monkeypatch.setenv("PROVENANCE_GATEWAY_URL", "https://from-env.example")
        assert select_test_gateway_url() == "https://from-env.example"

    @pytest.mark.parametrize("var", ["INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL"])
    def test_refuses_production_without_opt_in(self, var):
        with pytest.raises(ProductionGatewayRefused) as exc_info:
            select_test_gateway_url({var: PRODUCTION})
        message = str(exc_info.value)
        assert "production gateway" in message
        assert var in message
        assert "ALLOW_PRODUCTION_TESTS=1" in message
        assert STAGING in message

    def test_refuses_production_from_integration_url_over_staging_provenance_url(self):
        env = {"INTEGRATION_GATEWAY_URL": PRODUCTION, "PROVENANCE_GATEWAY_URL": STAGING}
        with pytest.raises(ProductionGatewayRefused):
            select_test_gateway_url(env)

    @pytest.mark.parametrize("var", ["INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL"])
    def test_allows_production_with_opt_in(self, var):
        env = {var: PRODUCTION, "ALLOW_PRODUCTION_TESTS": "1"}
        assert select_test_gateway_url(env) == PRODUCTION

    @pytest.mark.parametrize("value", ["", "0", "true", "yes", " 1"])
    def test_other_opt_in_values_do_not_allow_production(self, value):
        env = {"PROVENANCE_GATEWAY_URL": PRODUCTION, "ALLOW_PRODUCTION_TESTS": value}
        with pytest.raises(ProductionGatewayRefused):
            select_test_gateway_url(env)

    def test_opt_in_alone_does_not_select_production(self):
        assert select_test_gateway_url({"ALLOW_PRODUCTION_TESTS": "1"}) == STAGING


class TestIsProductionGateway:
    @pytest.mark.parametrize("url", [
        PRODUCTION,
        PRODUCTION + "/",
        PRODUCTION + "/api/v1",
        "https://PROVENANCE-GATEWAY.DATAFUND.IO",
        "https://provenance-gateway.datafund.io.",
        "http://provenance-gateway.datafund.io",
        "https://provenance-gateway.datafund.io:443",
        "https://user@provenance-gateway.datafund.io",
        "provenance-gateway.datafund.io",
        " https://provenance-gateway.datafund.io ",
    ])
    def test_production_forms(self, url):
        assert is_production_gateway(url)

    @pytest.mark.parametrize("url", [
        STAGING,
        "http://localhost:8000",
        "https://provenance-gateway.datafund.io.example.com",
        "https://evil-provenance-gateway.datafund.io",
        "https://example.com/provenance-gateway.datafund.io",
        "",
    ])
    def test_other_urls(self, url):
        assert not is_production_gateway(url)


class TestIsGatewayAvailable:
    def test_checks_the_given_url(self, requests_mock):
        requests_mock.get(STAGING + "/", status_code=200)
        assert is_gateway_available(STAGING)
        assert _hosts(requests_mock) == ["provenance-gateway.dev.datafund.io"]

    def test_trailing_slash(self, requests_mock):
        requests_mock.get("https://gw.example/", status_code=200)
        assert is_gateway_available("https://gw.example/")
        assert requests_mock.last_request.url == "https://gw.example/"

    def test_not_200_is_unavailable(self, requests_mock):
        requests_mock.get(STAGING + "/", status_code=503)
        assert not is_gateway_available(STAGING)

    def test_connection_error_is_unavailable(self, requests_mock):
        _refuse_unregistered(requests_mock)
        assert not is_gateway_available("https://unreachable.example")


class TestIntegrationModuleUsesSelection:
    """tests/test_integration.py chooses and pings the selected gateway.

    The module is imported (its module-level skip checks run), but none of
    its tests run. Every HTTP request is stubbed.
    """

    PATH = Path(__file__).parent / "test_integration.py"

    def _import(self, monkeypatch, env):
        for name in ("INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL", "ALLOW_PRODUCTION_TESTS"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        with requests_mock_lib.Mocker() as mocker:
            _refuse_unregistered(mocker)  # local Bee, Hardhat and anything else
            mocker.get(STAGING + "/", status_code=200)
            mocker.get("https://gw.example/", status_code=200)
            spec = importlib.util.spec_from_file_location("_integration_under_test", self.PATH)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            hosts = _hosts(mocker)
        return module, hosts

    def test_defaults_to_staging_and_pings_it(self, monkeypatch):
        module, hosts = self._import(monkeypatch, {})
        assert module.GATEWAY_URL == STAGING
        assert module.GATEWAY_REFUSAL is None
        assert "provenance-gateway.dev.datafund.io" in hosts
        assert PRODUCTION_HOST not in hosts

    def test_pings_the_configured_url(self, monkeypatch):
        module, hosts = self._import(monkeypatch, {"PROVENANCE_GATEWAY_URL": "https://gw.example"})
        assert module.GATEWAY_URL == "https://gw.example"
        assert "gw.example" in hosts
        assert PRODUCTION_HOST not in hosts

    def test_production_is_refused_and_not_contacted(self, monkeypatch):
        module, hosts = self._import(monkeypatch, {"PROVENANCE_GATEWAY_URL": PRODUCTION})
        assert module.GATEWAY_URL is None
        assert "ALLOW_PRODUCTION_TESTS=1" in module.GATEWAY_REFUSAL
        assert PRODUCTION_HOST not in hosts
        assert module.is_gateway_available() is False
        mark = module.skip_if_no_gateway.mark
        assert mark.args == (True,)
        assert mark.kwargs["reason"] == module.GATEWAY_REFUSAL

    def test_gateway_url_fixture_skips_with_the_refusal(self, monkeypatch):
        module, _ = self._import(monkeypatch, {"INTEGRATION_GATEWAY_URL": PRODUCTION})
        fixture = getattr(module.gateway_url, "__wrapped__", None)
        if fixture is None:  # pytest 8 keeps the function in _get_wrapped_function
            fixture = module.gateway_url._get_wrapped_function()
        with pytest.raises(pytest.skip.Exception) as exc_info:
            fixture()
        assert "ALLOW_PRODUCTION_TESTS=1" in str(exc_info.value)


class TestLiveDemoSelection:
    """tests/test_examples.py: the live demos use the selected gateway."""

    def test_skip_without_run_live_tests_contacts_nothing(self, requests_mock):
        reason = examples_tests._live_demo_skip_reason({})
        assert reason == "Live demos need RUN_LIVE_TESTS=1"
        assert requests_mock.request_history == []

    def test_production_is_refused_and_not_contacted(self, requests_mock):
        env = {"RUN_LIVE_TESTS": "1", "PROVENANCE_GATEWAY_URL": PRODUCTION}
        reason = examples_tests._live_demo_skip_reason(env)
        assert "Refusing to run live tests against the production gateway" in reason
        assert requests_mock.request_history == []

    def test_defaults_to_staging(self, requests_mock, monkeypatch):
        requests_mock.get(STAGING + "/", status_code=200)
        requests_mock.get(STAGING + "/api/v1/stamps/pool/status",
                          json={"enabled": True, "available": 1})
        monkeypatch.setattr(examples_tests, "_venv_cli_path", lambda: None)
        reason = examples_tests._live_demo_skip_reason({"RUN_LIVE_TESTS": "1"})
        assert STAGING in reason  # no CLI, so it skips, naming the gateway
        assert set(_hosts(requests_mock)) == {"provenance-gateway.dev.datafund.io"}

    def test_reads_provenance_gateway_url(self, requests_mock, monkeypatch):
        requests_mock.get("https://gw.example/", status_code=200)
        requests_mock.get("https://gw.example/api/v1/stamps/pool/status",
                          json={"enabled": True, "available": 1})
        monkeypatch.setattr(examples_tests, "_venv_cli_path", lambda: None)
        env = {"RUN_LIVE_TESTS": "1", "PROVENANCE_GATEWAY_URL": "https://gw.example/"}
        examples_tests._live_demo_skip_reason(env)
        assert set(_hosts(requests_mock)) == {"gw.example"}

    def test_demo_env_sets_the_selected_gateway(self):
        env = examples_tests._live_demo_env("/venv/bin/swarm-prov-upload", {"PATH": "/usr/bin"})
        assert env["PROVENANCE_GATEWAY_URL"] == STAGING
        assert env["PATH"] == "/venv/bin:/usr/bin"

    def test_demo_env_keeps_integration_url_precedence(self):
        env = examples_tests._live_demo_env("/venv/bin/cli", {
            "INTEGRATION_GATEWAY_URL": "https://int.example",
            "PROVENANCE_GATEWAY_URL": "https://gw.example",
        })
        assert env["PROVENANCE_GATEWAY_URL"] == "https://int.example"

    def test_demo_env_refuses_production(self):
        with pytest.raises(ProductionGatewayRefused):
            examples_tests._live_demo_env("/venv/bin/cli", {"PROVENANCE_GATEWAY_URL": PRODUCTION})

    def test_demo_env_allows_production_with_opt_in(self):
        env = examples_tests._live_demo_env("/venv/bin/cli", {
            "PROVENANCE_GATEWAY_URL": PRODUCTION, "ALLOW_PRODUCTION_TESTS": "1",
        })
        assert env["PROVENANCE_GATEWAY_URL"] == PRODUCTION

    def test_demo_env_does_not_change_os_environ(self, monkeypatch):
        import os
        monkeypatch.delenv("PROVENANCE_GATEWAY_URL", raising=False)
        monkeypatch.delenv("INTEGRATION_GATEWAY_URL", raising=False)
        examples_tests._live_demo_env("/venv/bin/cli")
        assert "PROVENANCE_GATEWAY_URL" not in os.environ


def test_no_test_file_hardcodes_production_as_a_live_default():
    """The live test files take their gateway from live_gateway only."""
    tests_dir = Path(__file__).parent
    for name in ("test_integration.py", "test_examples.py"):
        text = (tests_dir / name).read_text()
        assert PRODUCTION not in text.replace(STAGING, ""), name
    assert live_gateway.GATEWAY_URL_VARS == ("INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL")
