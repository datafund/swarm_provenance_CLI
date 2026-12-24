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


REQUIREMENT = re.compile(r"\s*([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*([<>=!~][^;]*)(?:;.*)?")


def _numbers(version):
    parts = [int(p) for p in re.match(r"\d+(?:\.\d+)*", version).group(0).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return parts


def _caps_below_a_major(text):
    """{name: Dependabot ignore range} for each cap in TEXT below a major version.

    TEXT is pyproject.toml; every quoted requirement string in it is read,
    with or without extras, a lower bound or an environment marker. A cap
    such as "<9" (web3) stops at a major version, so its widening is a major
    update that Dependabot does not group. "<8.2.0", "<0.23", "<=8.1.8" and
    "~=1.4.2" can be crossed by a minor or patch update inside the grouped
    pull request, so each needs an ignore rule. Exact pins ("==") are not
    caps: Dependabot moves them to the new version.
    """
    caps = {}
    for string in re.findall(r'"([^"\n]*)"', text):
        match = REQUIREMENT.fullmatch(string)
        if not match:
            continue
        name, specifiers = match.group(1).lower(), match.group(2)
        for spec in (part.strip() for part in specifiers.split(",")):
            op, version = re.match(r"(<=|<|~=|==|!=|>=|>|===)?\s*(.*)", spec).groups()
            if op == "<":
                parts = _numbers(version)
                # "<9" or "<9.0" is a major boundary; a 0.x cap such as "<0.23" is not
                if len(parts) == 1 and parts[0] > 0:
                    continue
                caps[name] = ">=" + ".".join(map(str, parts))
            elif op == "<=":
                caps[name] = ">" + version
            elif op == "~=":
                parts = [int(p) for p in version.split(".")]
                # "~=1.4" means "<2" (a major boundary); "~=1.4.2" means "<1.5"
                if len(parts) >= 3:
                    caps[name] = ">=" + ".".join(map(str, parts[:-2] + [parts[-2] + 1]))
    return caps


@pytest.mark.parametrize("text, expected", [
    ('"web3>=7.0.0,<9"', {}),
    ('"web3<9.0"', {}),
    ('"click>=8.1.0,<8.2.0", # comment', {"click": ">=8.2"}),
    ('"typer<0.23"', {"typer": ">=0.23"}),
    ('"pkg <= 2.1.8"', {"pkg": ">2.1.8"}),
    ('"pkg[extra]>=1,<1.5; python_version < \'3.10\'"', {"pkg": ">=1.5"}),
    ('"pkg~=1.4"', {}),
    ('"pkg~=1.4.2"', {"pkg": ">=1.5"}),
    ('"build==1.6.1"', {}),
    ('requires-python = ">=3.9"', {}),
    ('markers = ["integration: marks tests"]', {}),
])
def test_the_cap_finder_reads_every_requirement_form(text, expected):
    assert _caps_below_a_major(text) == expected


def test_dependabot_holds_the_caps_below_a_major(entries):
    caps = _caps_below_a_major((ROOT / "pyproject.toml").read_text())
    # The deliberate caps from #132; web3 "<9" is a major cap and needs no rule
    assert caps == {"click": ">=8.2", "typer": ">=0.23"}
    assert _ignored(entries["uv"]) == {name: [rule] for name, rule in caps.items()}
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
