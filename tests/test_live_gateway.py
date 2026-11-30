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


def _live_demo_functions(source):
    """The functions in ``source`` decorated with @skip_if_no_gateway_upload."""
    import ast

    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            isinstance(d, ast.Name) and d.id == "skip_if_no_gateway_upload"
            for d in node.decorator_list
        ):
            found.append(node)
    return found


def _live_demo_env_problems(source):
    """Live demos that do not build their env with _live_demo_env, or that
    copy os.environ (which would let the CLI use its production default)."""
    import ast

    problems = []
    for func in _live_demo_functions(source):
        calls = [n for n in ast.walk(func) if isinstance(n, ast.Call)]
        if not any(isinstance(c.func, ast.Name) and c.func.id == "_live_demo_env" for c in calls):
            problems.append(f"{func.name} (line {func.lineno}): does not call _live_demo_env")
        for c in calls:
            f = c.func
            if (isinstance(f, ast.Attribute) and f.attr == "copy"
                    and isinstance(f.value, ast.Attribute) and f.value.attr == "environ"
                    and isinstance(f.value.value, ast.Name) and f.value.value.id == "os"):
                problems.append(f"{func.name} (line {c.lineno}): uses os.environ.copy()")
    return problems


class TestLiveDemoEnvGuard:
    """Every live demo in tests/test_examples.py gets the selected gateway (#258)."""

    SOURCE = (Path(__file__).parent / "test_examples.py").read_text()

    def test_all_live_demos_use_live_demo_env(self):
        assert len(_live_demo_functions(self.SOURCE)) == 18
        assert _live_demo_env_problems(self.SOURCE) == []

    def test_guard_finds_os_environ_copy(self):
        source = (
            "@skip_if_no_gateway_upload\n"
            "def test_demo(self):\n"
            "    env = os.environ.copy()\n"
        )
        problems = _live_demo_env_problems(source)
        assert any("does not call _live_demo_env" in p for p in problems)
        assert any("uses os.environ.copy()" in p for p in problems)

    def test_guard_finds_os_environ_copy_next_to_live_demo_env(self):
        source = (
            "@skip_if_no_gateway_upload\n"
            "def test_demo(self):\n"
            "    env = _live_demo_env(cli)\n"
            "    env = os.environ.copy()\n"
        )
        assert _live_demo_env_problems(source) == ["test_demo (line 4): uses os.environ.copy()"]


SENTINEL = "http://127.0.0.1:9"
GATEWAY_VARS = ("INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL", "ALLOW_PRODUCTION_TESTS")


def _child_gateway_url():
    """PROVENANCE_GATEWAY_URL as a subprocess started with env=None sees it."""
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-c", "import os; print(os.environ.get('PROVENANCE_GATEWAY_URL'))"],
        env=None, capture_output=True, text=True, timeout=30, check=True,
    )
    return result.stdout.strip()


class TestPinnedGatewayEnv:
    """pinned_gateway_env() puts the selected gateway (or a dead sentinel) in
    os.environ, so default-built clients and inheriting subprocesses never
    use the production default. No request is sent."""

    @pytest.fixture(autouse=True)
    def _clean_env(self, monkeypatch, requests_mock):
        _refuse_unregistered(requests_mock)
        for name in GATEWAY_VARS:
            monkeypatch.delenv(name, raising=False)
        yield
        assert requests_mock.request_history == []

    def test_sentinel_is_unroutable_and_not_production(self):
        assert live_gateway.REFUSED_GATEWAY_SENTINEL == SENTINEL
        assert not is_production_gateway(SENTINEL)

    def test_gateway_env_value(self):
        assert live_gateway.gateway_env_value({}) == STAGING
        assert live_gateway.gateway_env_value({"PROVENANCE_GATEWAY_URL": "https://gw.example"}) == "https://gw.example"
        assert live_gateway.gateway_env_value({"PROVENANCE_GATEWAY_URL": PRODUCTION}) == SENTINEL
        assert live_gateway.gateway_env_value({"INTEGRATION_GATEWAY_URL": PRODUCTION}) == SENTINEL
        assert live_gateway.gateway_env_value(
            {"PROVENANCE_GATEWAY_URL": PRODUCTION, "ALLOW_PRODUCTION_TESTS": "1"}) == PRODUCTION

    def test_default_client_uses_staging(self):
        import os
        from swarm_provenance_uploader.core.gateway_client import GatewayClient

        with live_gateway.pinned_gateway_env():
            assert os.environ["PROVENANCE_GATEWAY_URL"] == STAGING
            assert GatewayClient().base_url == STAGING
            assert _child_gateway_url() == STAGING
        assert "PROVENANCE_GATEWAY_URL" not in os.environ
        assert GatewayClient().base_url == PRODUCTION  # the CLI default, outside

    def test_default_client_uses_the_selected_url(self, monkeypatch):
        import os
        from swarm_provenance_uploader.core.gateway_client import GatewayClient

        monkeypatch.setenv("INTEGRATION_GATEWAY_URL", "https://int.example")
        monkeypatch.setenv("PROVENANCE_GATEWAY_URL", "http://localhost:8000")
        with live_gateway.pinned_gateway_env():
            assert GatewayClient().base_url == "https://int.example"
            assert _child_gateway_url() == "https://int.example"
        assert os.environ["PROVENANCE_GATEWAY_URL"] == "http://localhost:8000"

    @pytest.mark.parametrize("var", ["INTEGRATION_GATEWAY_URL", "PROVENANCE_GATEWAY_URL"])
    def test_refused_production_becomes_the_sentinel(self, monkeypatch, var):
        import os
        from swarm_provenance_uploader.core.gateway_client import GatewayClient

        monkeypatch.setenv(var, PRODUCTION)
        with live_gateway.pinned_gateway_env():
            assert os.environ["PROVENANCE_GATEWAY_URL"] == SENTINEL
            assert GatewayClient().base_url == SENTINEL
            assert _child_gateway_url() == SENTINEL
        assert os.environ.get(var) == PRODUCTION
        if var == "INTEGRATION_GATEWAY_URL":
            assert "PROVENANCE_GATEWAY_URL" not in os.environ

    def test_production_with_opt_in(self, monkeypatch):
        from swarm_provenance_uploader.core.gateway_client import GatewayClient

        monkeypatch.setenv("PROVENANCE_GATEWAY_URL", PRODUCTION)
        monkeypatch.setenv("ALLOW_PRODUCTION_TESTS", "1")
        with live_gateway.pinned_gateway_env():
            assert GatewayClient().base_url == PRODUCTION

    def test_restores_after_an_error(self):
        import os

        with pytest.raises(RuntimeError):
            with live_gateway.pinned_gateway_env():
                raise RuntimeError("boom")
        assert "PROVENANCE_GATEWAY_URL" not in os.environ

    def test_both_live_modules_use_the_pinning_fixture(self, monkeypatch):
        fixtures = live_gateway.PINNED_ENV_FIXTURES
        assert examples_tests._pinned_gateway_env in fixtures
        module, _ = TestIntegrationModuleUsesSelection()._import(monkeypatch, {})
        assert module._pinned_gateway_env in fixtures


def _production_default_problems(source):
    """Uses of a production default URL, and subprocess environments built
    from scratch (env={...} or env=dict(...)), in a live test module."""
    import ast

    problems = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in ("DEFAULT_URL", "GATEWAY_DEFAULT_URL"):
            problems.append(f"line {node.lineno}: uses {node.attr}")
        elif isinstance(node, ast.Name) and node.id == "GATEWAY_DEFAULT_URL":
            problems.append(f"line {node.lineno}: uses GATEWAY_DEFAULT_URL")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name in ("DEFAULT_URL", "GATEWAY_DEFAULT_URL"):
                    problems.append(f"line {node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg != "env":
                    continue
                value = kw.value
                if isinstance(value, (ast.Dict, ast.DictComp)) or (
                    isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                    and value.func.id == "dict"
                ):
                    problems.append(f"line {node.lineno}: builds a subprocess env from scratch")
    return problems


class TestProductionDefaultGuard:
    """The live test modules never name a production default, and never
    build a subprocess environment from scratch (#258)."""

    @pytest.mark.parametrize("name", ["test_integration.py", "test_examples.py"])
    def test_live_modules_are_clean(self, name):
        source = (Path(__file__).parent / name).read_text()
        assert _production_default_problems(source) == []

    @pytest.mark.parametrize("snippet, problem", [
        ("url = GatewayClient.DEFAULT_URL\n", "uses DEFAULT_URL"),
        ("url = config.GATEWAY_DEFAULT_URL\n", "uses GATEWAY_DEFAULT_URL"),
        ("url = GATEWAY_DEFAULT_URL\n", "uses GATEWAY_DEFAULT_URL"),
        ("from swarm_provenance_uploader.config import GATEWAY_DEFAULT_URL\n",
         "imports GATEWAY_DEFAULT_URL"),
        ("subprocess.run(cmd, env={'PATH': '/usr/bin'})\n", "builds a subprocess env from scratch"),
        ("subprocess.run(cmd, env=dict(PATH='/usr/bin'))\n", "builds a subprocess env from scratch"),
        ("subprocess.run(cmd, env={k: v for k, v in pairs})\n", "builds a subprocess env from scratch"),
    ])
    def test_guard_finds(self, snippet, problem):
        problems = _production_default_problems(snippet)
        assert len(problems) == 1 and problem in problems[0], problems

    @pytest.mark.parametrize("snippet", [
        "subprocess.run(cmd, env=_live_demo_env(cli))\n",
        "subprocess.run(cmd, env=env)\n",
        "subprocess.run(cmd, env=None)\n",
    ])
    def test_guard_allows(self, snippet):
        assert _production_default_problems(snippet) == []


class TestPinnedInProcessCli:
    """pinned_gateway_env() also pins the settings the CLI read at import:
    config.GATEWAY_URL and cli._backend_config['gateway_url'] (#258)."""

    @pytest.fixture(autouse=True)
    def _clean_env(self, monkeypatch):
        for name in GATEWAY_VARS:
            monkeypatch.delenv(name, raising=False)

    def _wallet_hosts(self):
        from typer.testing import CliRunner
        from swarm_provenance_uploader.cli import app

        with requests_mock_lib.Mocker() as mocker:
            _refuse_unregistered(mocker)
            CliRunner().invoke(app, ["wallet"])
            return set(_hosts(mocker))

    def test_cli_wallet_requests_only_the_pinned_host(self):
        from swarm_provenance_uploader import cli, config

        with live_gateway.pinned_gateway_env():
            assert config.GATEWAY_URL == STAGING
            assert cli._backend_config["gateway_url"] == STAGING
            hosts = self._wallet_hosts()
        assert hosts == {"provenance-gateway.dev.datafund.io"}

    def test_cli_wallet_uses_the_sentinel_when_refused(self, monkeypatch):
        monkeypatch.setenv("PROVENANCE_GATEWAY_URL", PRODUCTION)
        with live_gateway.pinned_gateway_env():
            hosts = self._wallet_hosts()
        assert hosts == {"127.0.0.1"}
        assert PRODUCTION_HOST not in hosts

    def test_restores_config_and_backend_config(self, monkeypatch):
        from swarm_provenance_uploader import cli, config

        monkeypatch.setattr(config, "GATEWAY_URL", "https://before.example")
        monkeypatch.setitem(cli._backend_config, "gateway_url", "https://cli-before.example")
        with live_gateway.pinned_gateway_env():
            pass
        assert config.GATEWAY_URL == "https://before.example"
        assert cli._backend_config["gateway_url"] == "https://cli-before.example"

    def test_restores_after_an_error(self, monkeypatch):
        from swarm_provenance_uploader import cli, config

        monkeypatch.setattr(config, "GATEWAY_URL", "https://before.example")
        monkeypatch.setitem(cli._backend_config, "gateway_url", "https://cli-before.example")
        with pytest.raises(RuntimeError):
            with live_gateway.pinned_gateway_env():
                raise RuntimeError("boom")
        assert config.GATEWAY_URL == "https://before.example"
        assert cli._backend_config["gateway_url"] == "https://cli-before.example"

    def test_cli_imported_inside_the_pin_gets_the_old_value_after(self, monkeypatch):
        import sys
        from swarm_provenance_uploader import config

        cli_module = sys.modules.pop("swarm_provenance_uploader.cli", None)
        try:
            monkeypatch.setattr(config, "GATEWAY_URL", "https://before.example")
            with live_gateway.pinned_gateway_env():
                import swarm_provenance_uploader.cli as fresh_cli
                assert fresh_cli._backend_config["gateway_url"] == STAGING
            assert fresh_cli._backend_config["gateway_url"] == "https://before.example"
        finally:
            if cli_module is not None:
                sys.modules["swarm_provenance_uploader.cli"] = cli_module
                import swarm_provenance_uploader
                swarm_provenance_uploader.cli = cli_module
