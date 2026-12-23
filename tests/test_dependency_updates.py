"""Dependabot and the weekly install from the declared version ranges (#359)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DEPENDABOT = ROOT / ".github" / "dependabot.yml"
RANGE_INSTALL = ROOT / ".github" / "workflows" / "range-install.yml"
CI = ROOT / ".github" / "workflows" / "ci.yml"


def _code(text):
    """TEXT without comment lines and trailing comments."""
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        lines.append(re.sub(r"\s+#.*$", "", line))
    return "\n".join(lines)


def _job(workflow, name):
    match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", workflow)
    assert match, name
    return match.group(1)


def _matrix(job, key):
    match = re.search(rf'(?m)^        {key}: \[(.*)\]$', job)
    assert match, key
    return re.findall(r'"([^"]*)"', match.group(1))


# Dependabot

@pytest.fixture(scope="module")
def entries():
    text = _code(DEPENDABOT.read_text())
    assert re.search(r"(?m)^version: 2$", text)
    parts = re.split(r"(?m)^  - (?=package-ecosystem:)", text)[1:]
    found = {}
    for part in parts:
        ecosystem = re.match(r'package-ecosystem: "([\w-]+)"', part).group(1)
        found[ecosystem] = part
    return found


def test_dependabot_updates_the_actions_and_the_uv_lock(entries):
    # uv, not pip: the pip ecosystem does not update uv.lock
    assert set(entries) == {"github-actions", "uv"}


@pytest.mark.parametrize("ecosystem", ["github-actions", "uv"])
def test_dependabot_runs_weekly_against_development(entries, ecosystem):
    entry = entries[ecosystem]
    assert re.search(r'(?m)^    directory: "/"$', entry)
    assert re.search(r'(?m)^    target-branch: "development"$', entry)
    assert re.search(r'(?ms)^    schedule:\n      interval: "weekly"$', entry)


@pytest.mark.parametrize("ecosystem", ["github-actions", "uv"])
def test_dependabot_groups_minor_and_patch_updates(entries, ecosystem):
    groups = re.search(r"(?ms)^    groups:\n(.*)", entries[ecosystem]).group(1)
    assert re.search(r'(?m)^        patterns: \["\*"\]$', groups)
    # Major updates stay out of the group, in pull requests of their own
    assert re.search(r'(?m)^        update-types: \["minor", "patch"\]$', groups)


def test_dependabot_widens_ranges_and_never_raises_a_lower_bound(entries):
    strategies = re.findall(r'(?m)^    versioning-strategy: "([\w-]+)"$', entries["uv"])
    assert strategies == ["widen"]
    assert "versioning-strategy" not in entries["github-actions"]


def _ignored(entry):
    """{dependency name: [versions]} from the ignore rules of an entry."""
    block = re.search(r"(?ms)^    ignore:\n(.*?)(?=^    \S|\Z)", entry)
    assert block, "no ignore rules"
    rules = re.findall(r'(?m)^      - dependency-name: "([\w.-]+)"\n        versions: \[(.*)\]$', block.group(1))
    return {name: re.findall(r'"([^"]*)"', versions) for name, versions in rules}


def _caps_below_a_major():
    """{name: cap} for each dependency in pyproject.toml capped below its next major.

    A cap such as "<9" (web3) stops at a major version, so its widening is a
    major update that Dependabot does not group. A cap such as "<8.2.0" can
    be crossed by a minor update inside the grouped pull request.
    """
    text = (ROOT / "pyproject.toml").read_text()
    caps = {}
    for name, cap in re.findall(r'(?m)^\s*"([A-Za-z][\w.-]*)[^"]*?,\s*<\s*([\d.]+)"', text):
        parts = [int(p) for p in cap.split(".")]
        while len(parts) > 1 and parts[-1] == 0:
            parts.pop()
        # "<9" or "<9.0": a major boundary; a 0.x cap such as "<0.23" is not one
        if len(parts) == 1 and parts[0] > 0:
            continue
        caps[name.lower()] = ".".join(str(p) for p in parts)
    return caps


def test_dependabot_holds_the_caps_below_a_major(entries):
    caps = _caps_below_a_major()
    # The deliberate caps from #132; web3 "<9" is a major cap and needs no rule
    assert caps == {"click": "8.2", "typer": "0.23"}
    assert _ignored(entries["uv"]) == {name: [f">={cap}"] for name, cap in caps.items()}
    assert "ignore:" not in entries["github-actions"]


# The weekly install from the declared version ranges

@pytest.fixture(scope="module")
def workflow():
    return RANGE_INSTALL.read_text()


@pytest.fixture(scope="module")
def code(workflow):
    return _code(workflow)


def test_range_install_runs_weekly_and_on_demand_only(code):
    on = re.search(r"(?ms)^on:\n(.*?)(?=^\S)", code).group(1)
    triggers = re.findall(r"(?m)^  (\w+):", on)
    assert triggers == ["schedule", "workflow_dispatch"]
    assert re.search(r'(?m)^    - cron: "\d+ \d+ \* \* [0-6]"$', on)


def test_range_install_has_read_only_permissions_and_no_secrets(code):
    permissions = re.search(r"(?ms)^permissions:\n(.*?)(?=^\S)", code).group(1)
    assert [line.strip() for line in permissions.splitlines() if line.strip()] == ["contents: read"]
    # Only the top-level permissions: no job asks for more
    assert len(re.findall(r"(?m)^\s*permissions:", code)) == 1
    assert "secrets." not in code
    # Variable names, not keys
    for name in ("PROVENANCE_WALLET_KEY", "X402_PRIVATE_KEY", "GATEWAY_URL", "RUN_LIVE_TESTS"):  # gitleaks:allow
        assert name not in code


def test_range_install_uses_the_ranges_not_the_lock(code):
    job = _job(code, "test")
    for word in ("uv.lock", "uv sync", "uv export", "--locked", "--frozen", "--require-hashes", "-r "):
        assert word not in job, word
    install = re.search(r"(?ms)^      - name: Install from the declared version ranges\n(.*?)(?=^      - )", job).group(1)
    assert re.search(r"(?m)^          EXTRAS: \$\{\{ matrix\.extras \}\}$", install)
    assert re.search(r'(?m)^          python -m pip install -e "\.\[\$\{EXTRAS\}\]"$', install)
    assert "${{" not in install.split("run:", 1)[1]


def test_range_install_lists_the_versions_before_pip_check(code):
    job = _job(code, "test")
    steps = re.findall(r"(?m)^      - (?:name: (.+)|uses: (\S+))$", job)
    names = [name or uses for name, uses in steps]
    assert names.index("Show the installed versions") < names.index("Check the installed requirements")
    assert names.index("Check the installed requirements") < names.index("Run unit tests")
    freeze = re.search(r"(?ms)^      - name: Show the installed versions\n(.*?)(?=^      - )", job).group(1)
    assert "python -m pip freeze" in freeze
    check = re.search(r"(?ms)^      - name: Check the installed requirements\n(.*?)(?=^      - )", job).group(1)
    assert re.search(r"(?m)^        run: python -m pip check$", check)


def test_range_install_runs_the_unit_tests_only(code):
    job = _job(code, "test")
    runs = re.findall(r"(?m)pytest[^\n]*", job)
    assert runs == ['pytest tests/ --ignore=tests/test_integration.py -m "not integration" -v']
    assert "test_examples" not in job


def test_range_install_covers_the_ci_matrix(code):
    job = _job(code, "test")
    ci_job = _job(_code(CI.read_text()), "test")
    pythons = _matrix(job, "python-version")
    assert pythons == _matrix(ci_job, "python-version")
    # The lowest and the highest supported Python
    assert pythons[0] == "3.9"
    assert "3.13" in pythons
    assert _matrix(job, "extras") == _matrix(ci_job, "extras")
    assert "x402,blockchain,testing" in _matrix(job, "extras")
    assert re.search(r"(?m)^    runs-on: ubuntu-24\.04$", job)
    assert re.search(r"(?m)^      fail-fast: false$", job)
    assert re.search(r"(?m)^    timeout-minutes: 30$", job)


def test_range_install_pins_every_action_to_a_commit_sha(workflow, code):
    uses = re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)(.*)$", workflow)
    assert uses
    for action, comment in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r"\s*# v\d+(\.\d+)*", comment), action
    checkout = re.search(r"(?ms)uses: actions/checkout@\S+\n(.*?)(?=^      - )", code).group(1)
    assert re.search(r"(?m)^          persist-credentials: false$", checkout)
