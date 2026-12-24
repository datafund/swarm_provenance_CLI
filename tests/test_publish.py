"""PyPI publishing: the archive check script and the publish workflow."""

import importlib.util
import io
import re
import tarfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_dist.py"
WORKFLOW = ROOT / ".github" / "workflows" / "publish.yml"


@pytest.fixture(scope="module")
def check_dist():
    spec = importlib.util.spec_from_file_location("check_dist", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


METADATA = """Metadata-Version: 2.4
Name: {name}
Version: {version}
Provides-Extra: {extras}
"""


def _metadata(version, extras, name="swarm-provenance-cli"):
    text = METADATA.format(name=name, version=version, extras=extras[0])
    return text + "".join(f"Provides-Extra: {extra}\n" for extra in extras[1:])


REQUIRED = ("swarm_provenance_cli/cli.py", "swarm_provenance_cli/chain/abi/DataProvenance.json",
            "swarm_provenance_cli/agent_docs/AGENTS.md",
            "swarm_provenance_cli/agent_docs/swarm-provenance-cli-skill.md")


def test_check_dist_requires_the_agent_docs(check_dist):
    """The fake archives hold what check_dist.py requires, including the agent docs (#302)."""
    assert check_dist.REQUIRED == REQUIRED


def _write_wheel(dist, version="0.13.0", extras=("testing", "x402", "blockchain"),
                 entry_point="swarm-prov-upload = swarm_provenance_cli.cli:app", extra_files=(), omit=(),
                 name="swarm-provenance-cli"):
    info = f"swarm_provenance_cli-{version}.dist-info"
    path = dist / f"swarm_provenance_cli-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr("swarm_provenance_cli/__init__.py", "")
        for required in REQUIRED:
            if required not in omit:
                wheel.writestr(required, "")
        wheel.writestr(f"{info}/METADATA", _metadata(version, extras, name))
        wheel.writestr(f"{info}/entry_points.txt", f"[console_scripts]\n{entry_point}\n")
        for extra in extra_files:
            wheel.writestr(extra, "")
    return path


def _write_sdist(dist, version="0.13.0", extra_files=(), omit=(), name="swarm-provenance-cli"):
    prefix = f"swarm_provenance_cli-{version}"
    path = dist / f"{prefix}.tar.gz"
    files = {f"{prefix}/PKG-INFO": _metadata(version, ("testing",), name),
             f"{prefix}/swarm_provenance_cli/__init__.py": ""}
    files.update({f"{prefix}/{name}": "" for name in REQUIRED if name not in omit})
    files.update({f"{prefix}/{name}": "" for name in extra_files})
    with tarfile.open(path, "w:gz") as sdist:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            sdist.addfile(member, io.BytesIO(data))
    return path


def _problems(check_dist, dist, tag=None):
    return check_dist.check(dist, tag, out=lambda *_: None)


def test_clean_build_passes(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, extra_files=(".env.example", "README.md"))
    assert _problems(check_dist, tmp_path, "v0.13.0") == []


def test_tag_must_equal_the_built_version(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path, "v0.13.1") == ["tag v0.13.1 does not match the built version 0.13.0"]
    assert _problems(check_dist, tmp_path, "0.13.0") == ["tag '0.13.0' does not start with 'v'"]


def test_wheel_and_sdist_versions_must_agree(check_dist, tmp_path):
    _write_wheel(tmp_path, version="0.13.0")
    _write_sdist(tmp_path, version="0.12.0")
    assert any("differs from sdist version 0.12.0" in p for p in _problems(check_dist, tmp_path))


@pytest.mark.parametrize("name", [
    ".env", ".env.local", ".env.production", "config/.env.test",
    "wallet.key", "swarm_provenance_cli/signer.key",
    ".claude/settings.json", ".claude/settings.local.json",
    "tests/test_integration.py", "tests/conftest.py",
])
def test_forbidden_files_fail_in_either_archive(check_dist, tmp_path, name):
    for archive in ("sdist", "wheel"):
        dist = tmp_path / archive
        dist.mkdir()
        _write_wheel(dist, extra_files=(name,) if archive == "wheel" else ())
        _write_sdist(dist, extra_files=(name,) if archive == "sdist" else ())
        problems = _problems(check_dist, dist)
        assert len(problems) >= 1, (archive, name)
        assert all("must not ship" in p for p in problems), problems


@pytest.mark.parametrize("name", [".env.example", "swarm_provenance_cli/keys.py", "docs/testing.md"])
def test_allowed_files_pass(check_dist, tmp_path, name):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, extra_files=(name,))
    assert _problems(check_dist, tmp_path) == []


@pytest.mark.parametrize("missing", ["x402", "blockchain", "testing"])
def test_every_extra_must_be_declared(check_dist, tmp_path, missing):
    _write_wheel(tmp_path, extras=tuple(e for e in ("testing", "x402", "blockchain") if e != missing))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [f"the wheel does not declare the extra [{missing}]"]


@pytest.mark.parametrize("missing", REQUIRED)
def test_required_files_must_be_in_the_wheel(check_dist, tmp_path, missing):
    _write_wheel(tmp_path, omit=(missing,))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_cli-0.13.0-py3-none-any.whl: {missing} is missing"]


@pytest.mark.parametrize("missing", REQUIRED)
def test_required_files_must_be_in_the_sdist(check_dist, tmp_path, missing):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, omit=(missing,))
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_cli-0.13.0.tar.gz: swarm_provenance_cli-0.13.0/{missing} is missing"]


def test_required_file_outside_the_sdist_prefix_does_not_count(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, omit=("swarm_provenance_cli/cli.py",))
    with tarfile.open(next(tmp_path.glob("*.tar.gz")), "r:gz") as sdist:
        members = [(m, sdist.extractfile(m).read() if m.isfile() else None) for m in sdist.getmembers()]
    with tarfile.open(next(tmp_path.glob("*.tar.gz")), "w:gz") as sdist:
        for member, data in members:
            sdist.addfile(member, io.BytesIO(data) if data is not None else None)
        stray = tarfile.TarInfo("other-0.13.0/swarm_provenance_cli/cli.py")
        sdist.addfile(stray, io.BytesIO(b""))
    assert any("swarm_provenance_cli-0.13.0/swarm_provenance_cli/cli.py is missing" in p
               for p in _problems(check_dist, tmp_path))


@pytest.mark.parametrize("name", ["swarm-provenance-uploader", "swarm-provenance", ""])
def test_the_distribution_name_must_be_swarm_provenance_cli(check_dist, tmp_path, name):
    """A revert of the rename (#112) fails the build."""
    _write_wheel(tmp_path, name=name)
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"the wheel's distribution name is {name!r}, expected 'swarm-provenance-cli'"]


@pytest.mark.parametrize("name", ["swarm-provenance-uploader", ""])
def test_the_sdist_distribution_name_must_be_swarm_provenance_cli(check_dist, tmp_path, name):
    """The sdist's PKG-INFO is checked too, not only the wheel's METADATA."""
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, name=name)
    assert _problems(check_dist, tmp_path) == [
        f"the sdist's distribution name is {name!r}, expected 'swarm-provenance-cli'"]


# The import package's name up to 0.13.0, built from parts so that this file
# does not contain it (#112).
OLD_PACKAGE = "swarm_provenance_" + "uploader"


def test_the_wheels_top_level_package_is_swarm_provenance_cli(check_dist):
    """The publish and CI package checks hold the wheel to the renamed package (#112)."""
    assert check_dist.PACKAGE == "swarm_provenance_cli"
    assert check_dist.ENTRY_POINT == "swarm-prov-upload = swarm_provenance_cli.cli:app"
    assert all(required.startswith("swarm_provenance_cli/") for required in check_dist.REQUIRED)
    pyproject = (ROOT / "pyproject.toml").read_text()
    script = check_dist.ENTRY_POINT.split(" = ")
    assert re.search(rf'(?m)^{re.escape(script[0])}\s*=\s*"{re.escape(script[1])}"\s*$', pyproject)


@pytest.mark.parametrize("extra", [f"{OLD_PACKAGE}/__init__.py", f"{OLD_PACKAGE}/cli.py", f"{OLD_PACKAGE}.py"])
def test_a_wheel_with_the_old_package_fails(check_dist, tmp_path, extra):
    """A wheel that still ships the old import package (or an alias module) fails (#112)."""
    _write_wheel(tmp_path, extra_files=(extra,))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_cli-0.13.0-py3-none-any.whl: top-level {OLD_PACKAGE!r} is not the package "
        "'swarm_provenance_cli'"]


@pytest.mark.parametrize("scheme", ["purelib", "platlib"])
@pytest.mark.parametrize("member", [f"{OLD_PACKAGE}/__init__.py", f"{OLD_PACKAGE}.py"])
def test_a_wheel_with_the_old_package_in_its_data_directory_fails(check_dist, tmp_path, scheme, member):
    """Installers put .data/purelib and .data/platlib at the top of site-packages too (#112)."""
    _write_wheel(tmp_path, extra_files=(f"swarm_provenance_cli-0.13.0.data/{scheme}/{member}",))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_cli-0.13.0-py3-none-any.whl: top-level {OLD_PACKAGE!r} is not the package "
        "'swarm_provenance_cli'"]


@pytest.mark.parametrize("member", [
    "swarm_provenance_cli-0.13.0.data/purelib/swarm_provenance_cli/extra.py",
    "swarm_provenance_cli-0.13.0.data/scripts/helper.sh",
    "swarm_provenance_cli-0.13.0.data/data/share/doc.txt",
])
def test_a_wheel_data_directory_without_another_package_passes(check_dist, tmp_path, member):
    _write_wheel(tmp_path, extra_files=(member,))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == []


@pytest.mark.parametrize("member", [
    "alias.pth",
    "swarm_provenance_cli-0.13.0.data/purelib/alias.pth",
    "swarm_provenance_cli-0.13.0.data/platlib/alias.pth",
])
def test_a_wheel_with_a_pth_file_fails(check_dist, tmp_path, member):
    """A .pth file runs code at every interpreter start and could alias the old name (#112)."""
    _write_wheel(tmp_path, extra_files=(member,))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_cli-0.13.0-py3-none-any.whl: {member}: a .pth file must not ship"]


def test_a_wheel_with_another_top_level_package_fails(check_dist, tmp_path):
    _write_wheel(tmp_path, extra_files=("docs/__init__.py",))
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        "swarm_provenance_cli-0.13.0-py3-none-any.whl: top-level 'docs' is not the package "
        "'swarm_provenance_cli'"]


def test_an_sdist_with_the_old_package_fails(check_dist, tmp_path):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path, extra_files=(f"{OLD_PACKAGE}/__init__.py",))
    assert _problems(check_dist, tmp_path) == [
        f"swarm_provenance_cli-0.13.0.tar.gz: top-level package {OLD_PACKAGE!r} is not the package "
        "'swarm_provenance_cli'"]


def test_the_command_must_target_swarm_provenance_cli(check_dist, tmp_path):
    """An entry point that still names the old package fails (#112)."""
    _write_wheel(tmp_path, entry_point=f"swarm-prov-upload = {OLD_PACKAGE}.cli:app")
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        "the wheel does not declare the command: swarm-prov-upload = swarm_provenance_cli.cli:app"]


def test_the_command_must_be_declared(check_dist, tmp_path):
    _write_wheel(tmp_path, entry_point="other = swarm_provenance_cli.cli:app")
    _write_sdist(tmp_path)
    assert _problems(check_dist, tmp_path) == [
        "the wheel does not declare the command: swarm-prov-upload = swarm_provenance_cli.cli:app"]


def test_needs_exactly_one_wheel_and_one_sdist(check_dist, tmp_path):
    assert "found 0 wheel(s) and 0 sdist(s)" in _problems(check_dist, tmp_path)[0]
    _write_wheel(tmp_path, version="0.13.0")
    _write_wheel(tmp_path, version="0.13.1")
    _write_sdist(tmp_path)
    assert "found 2 wheel(s) and 1 sdist(s)" in _problems(check_dist, tmp_path)[0]


def test_main_exit_code(check_dist, tmp_path, capsys):
    _write_wheel(tmp_path)
    _write_sdist(tmp_path)
    assert check_dist.main([str(tmp_path), "--tag", "v0.13.0"]) == 0
    assert check_dist.main([str(tmp_path), "--tag", "v9.9.9"]) == 1
    assert "does not match" in capsys.readouterr().err


def test_sdist_leaves_out_tests_and_settings():
    """setuptools adds tests/test*.py to an sdist unless MANIFEST.in prunes it."""
    lines = (ROOT / "MANIFEST.in").read_text().splitlines()
    assert "prune tests" in lines
    assert "prune .claude" in lines


# The publish workflow. PyPI's trusted publisher is configured with the file
# name and the environment name, so both are fixed.

@pytest.fixture(scope="module")
def workflow():
    return WORKFLOW.read_text()


def _job(workflow, name):
    match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", workflow)
    assert match, name
    return match.group(1)


def test_every_action_is_pinned_to_a_commit_sha(workflow):
    uses = re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)(.*)$", workflow)
    assert uses
    for action, rest in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r"\s*# v\d+(\.\d+)*", rest), (action, rest)


def test_triggers_are_version_tags_and_manual_runs(workflow):
    on = re.search(r"(?ms)^on:\n(.*?)(?=^\S)", workflow).group(1)
    assert re.search(r'tags:\s*\["v\*\.\*\.\*"\]', on)
    assert "branches" not in on
    assert "workflow_dispatch" in on


def test_default_token_is_read_only(workflow):
    assert re.search(r"(?m)^permissions:\n  contents: read\n", workflow)


def test_pypi_job_uses_the_pypi_environment_and_oidc_only(workflow):
    job = _job(workflow, "publish")
    assert re.search(r"(?m)^    environment:\n      name: pypi\n", job)
    assert re.search(r"(?m)^    if: github\.event_name == 'push' && startsWith\(github\.ref, 'refs/tags/v'\)", job)
    permissions = re.search(r"(?ms)^    permissions:\n(.*?)(?=^    \S)", job).group(1)
    assert [line.split("#")[0].strip() for line in permissions.splitlines()] == ["id-token: write"]
    assert "needs: build" in job
    assert "pypa/gh-action-pypi-publish@" in job
    assert "repository-url" not in job
    assert "password" not in workflow and "secrets." not in workflow


def test_only_the_pypi_job_publishes(workflow):
    """The TestPyPI path is gone (#358): a manual run only builds and checks."""
    jobs = re.findall(r"(?m)^  ([\w-]+):\n", workflow.split("\njobs:\n", 1)[1])
    assert jobs == ["build", "publish"]
    assert re.search(r"(?m)^  workflow_dispatch:\s*$", workflow)
    assert "inputs" not in workflow
    assert "testpypi" not in workflow.lower()
    assert "test.pypi.org" not in workflow
    assert workflow.count("id-token: write") == 1
    assert workflow.count("pypa/gh-action-pypi-publish@") == 1


def test_build_job_checks_before_upload(workflow):
    job = _job(workflow, "build")
    order = [job.index(step) for step in (
        "merge-base --is-ancestor",
        "python -m build",
        "twine check --strict dist/*",
        'scripts/check_dist.py dist --tag "$GITHUB_REF_NAME"',
        "actions/upload-artifact@",
    )]
    assert order == sorted(order)
    assert "origin/main" in job
    assert "id-token" not in job


def test_publish_comment_does_not_call_the_main_check_a_security_boundary(workflow):
    header = workflow.split("\nname:", 1)[0]
    assert "required reviewers" in header
    assert "ruleset" in header
    assert re.search(r"(?i)mistake", header)


# The packaging check on every pull request (ci.yml)

@pytest.fixture(scope="module")
def ci_workflow():
    return (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def test_ci_checks_the_package_on_pull_requests(ci_workflow):
    assert re.search(r"(?ms)^on:\n.*?^  pull_request:", ci_workflow)
    job = _job(ci_workflow, "package")
    permissions = re.search(r"(?ms)^    permissions:\n(.*?)(?=^    \S)", job).group(1)
    assert [line.split("#")[0].strip() for line in permissions.splitlines() if line.strip()] == ["contents: read"]
    assert "id-token" not in job
    assert "python -m build" in job
    assert "twine check --strict dist/*" in job
    assert re.search(r"(?m)python scripts/check_dist\.py dist\s*$", job)
    assert "--tag" not in job
    for action in re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)", job):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", action), action


def test_ci_has_no_live_integration_job(ci_workflow):
    """CI runs no live tests (#358); the live checks against the gateway run
    nightly in datafund/provenance-smasher."""
    jobs = re.findall(r"(?m)^  ([\w-]+):\n", ci_workflow.split("\njobs:\n", 1)[1])
    assert "integration" not in jobs
    assert "secrets.TEST_WALLET_KEY" not in ci_workflow
    assert "secrets.GATEWAY_URL" not in ci_workflow
    assert "PROVENANCE_WALLET_KEY" not in ci_workflow
    assert "RUN_LIVE_TESTS" not in ci_workflow
    assert "tests/test_integration.py tests/" not in ci_workflow


def test_ci_passed_requires_the_package_check(ci_workflow):
    job = _job(ci_workflow, "ci-passed")
    needs = re.search(r"(?m)^    needs:\s*\[(.*)\]", job).group(1)
    assert "package" in [n.strip() for n in needs.split(",")]
    assert 'test "${{ needs.package.result }}" = "success"' in job


# The lockfile (#308): CI installs from uv.lock, checks that it is current and
# audits it; the release build installs its tools from it.

LOCK = ROOT / "uv.lock"
UV_INSTALL = 'echo "${UV_SHA256}  uv.tgz" | sha256sum -c -'


def _step(job, name):
    """The text of the step called NAME in a job, up to the next step."""
    match = re.search(rf"(?ms)^      - name: {re.escape(name)}\n(.*?)(?=^      - |\Z)", job)
    assert match, name
    return match.group(1)


def _uv_is_pinned(workflow_text):
    env = re.search(r"(?ms)^env:\n(.*?)(?=^\S)", workflow_text).group(1)
    assert re.search(r'(?m)^  UV_VERSION: "\d+\.\d+\.\d+"$', env)
    assert re.search(r'(?m)^  UV_SHA256: "[0-9a-f]{64}"$', env)
    assert re.search(r"(?m)^  UV_PYTHON_DOWNLOADS: never$", env)


def test_the_lockfile_covers_every_supported_python_and_extra():
    text = LOCK.read_text()
    assert re.search(r'(?m)^requires-python = ">=3\.9"$', text)
    project = re.search(r'(?ms)^\[\[package\]\]\nname = "swarm-provenance-cli"\n(.*?)(?=^\[\[package\]\]|\Z)', text).group(1)
    assert 'source = { editable = "." }' in project
    assert 'provides-extras = ["testing", "x402", "blockchain"]' in project
    assert re.search(r"(?m)^release = \[", project)


def test_the_release_tools_are_a_dependency_group_not_an_extra():
    """Dependency groups are not in the published metadata; extras are."""
    text = (ROOT / "pyproject.toml").read_text()
    group = re.search(r"(?ms)^\[dependency-groups\]\nrelease = \[\n(.*?)^\]", text).group(1)
    for tool in ('"build==', '"twine==', '"setuptools>='):
        assert tool in group, tool
    extras = re.search(r"(?ms)^\[project\.optional-dependencies\]\n(.*?)(?=^\[)", text).group(1)
    names = re.findall(r"(?m)^([\w-]+)\s*=\s*\[", extras)
    assert names == ["testing", "x402", "blockchain"]


def test_ci_tests_install_the_locked_versions(ci_workflow):
    _uv_is_pinned(ci_workflow)
    job = _job(ci_workflow, "test")
    assert 'python-version: ["3.9", "3.10", "3.11", "3.12", "3.13"]' in job
    assert 'extras: ["testing", "x402,blockchain,testing"]' in job
    assert UV_INSTALL in _step(job, "Install uv")
    install = _step(job, "Install the locked dependencies")
    assert "EXTRAS: ${{ matrix.extras }}" in install
    assert re.search(r"(?m)^\s*uv sync --locked .*\$\{args\[@\]\}", install)
    assert "pip install" not in job
    assert "uv run --no-sync pytest tests/ --ignore=tests/test_integration.py" in job


def test_ci_fails_when_the_lock_is_out_of_date(ci_workflow):
    job = _job(ci_workflow, "lock-check")
    assert UV_INSTALL in job
    assert re.search(r"(?m)^\s*run: uv lock --check$", job)


def test_ci_audits_the_locked_versions(ci_workflow):
    job = _job(ci_workflow, "audit")
    assert UV_INSTALL in job
    assert re.search(r'(?m)^      PIP_AUDIT_VERSION: "2\.10\.1"$', job)
    assert re.search(r'(?m)^      PIP_AUDIT_PY39_VERSION: "\d+\.\d+\.\d+"$', job)
    # Every Python whose resolution is audited is installed
    setup = re.search(r"(?ms)python-version: \|\n(.*?)\n\n", job).group(1).split()
    assert setup == ["3.9", "3.10", "3.11", "3.13"]
    export = _step(job, "Export the locked versions")
    # An empty export would pass every audit
    assert 'test -s "$RUNNER_TEMP/locked.txt" || {' in export
    assert re.search(r'(?m)^\s*uv export .*-o "\$RUNNER_TEMP/locked\.txt"$', export)
    for flag in ("--frozen", "--all-extras", "--all-groups", "--no-emit-project", "--format requirements-txt"):
        assert flag in export, flag
    audit_flags = ("pip-audit --strict", "--require-hashes", "--disable-pip", '-r "$RUNNER_TEMP/locked.txt"')
    # Blocking: no continue-on-error, and every Python it names is audited
    blocking = _step(job, "Audit the Python 3.10, 3.11 and 3.13 resolutions")
    assert "continue-on-error:" not in blocking
    assert "for py in 3.10 3.11 3.13; do" in blocking
    # Without --python, every run would audit the same default interpreter
    assert re.search(r'(?m)^\s*uv tool run --python "\$py" ', blocking)
    assert '--from "pip-audit==${PIP_AUDIT_VERSION}"' in blocking
    assert "|| true" not in blocking
    for flag in audit_flags:
        assert flag in blocking, flag
    # Python 3.9: reported, not blocking, and its output stays in the log
    py39 = _step(job, "Audit the Python 3.9 resolution (warnings only)")
    assert "continue-on-error: true" in py39
    assert "--python 3.9" in py39
    assert '--from "pip-audit==${PIP_AUDIT_PY39_VERSION}"' in py39
    assert "::warning" in py39
    # The output stays in the log; found advisories exit 0, other failures do not
    assert 'cat "$RUNNER_TEMP/audit-py39.err" "$RUNNER_TEMP/audit-py39.txt"' in py39
    assert """if [ "$status" -ne 1 ] || ! grep -Eq '^Found [0-9]+ known vulnerabilit' "$RUNNER_TEMP/audit-py39.err"; then""" in py39
    assert 'exit "$status"' in py39
    for flag in audit_flags:
        assert flag in py39, flag


def test_ci_passed_requires_the_lock_check_and_the_audit(ci_workflow):
    job = _job(ci_workflow, "ci-passed")
    needs = [n.strip() for n in re.search(r"(?m)^    needs:\s*\[(.*)\]", job).group(1).split(",")]
    for name in ("test", "secret-scan", "package", "lock-check", "audit"):
        assert name in needs, name
        assert f'test "${{{{ needs.{name}.result }}}}" = "success"' in job


@pytest.mark.parametrize("which", ["publish", "ci"])
def test_the_release_build_uses_the_locked_tools(which, workflow, ci_workflow):
    text = workflow if which == "publish" else ci_workflow
    job = _job(text, "build" if which == "publish" else "package")
    _uv_is_pinned(text)
    assert UV_INSTALL in job
    tools = _step(job, "Install the build tools")
    assert "uv export --locked --only-group release --no-emit-project --format requirements-txt" in tools
    assert "python -m pip install --require-hashes --no-deps -r" in tools
    assert '"build==' not in job and '"twine==' not in job
    assert "python -m build --no-isolation" in job
    assert job.index("Install the build tools") < job.index("python -m build --no-isolation")


def test_the_lock_is_not_shipped():
    """MANIFEST.in does not include uv.lock, and setuptools does not add it."""
    assert "uv.lock" not in (ROOT / "MANIFEST.in").read_text()


def test_changelog_lists_pypi_publishing_under_0_13_0():
    """The first PyPI release is 0.13.0, so the entry is in that section, not [Unreleased]."""
    changelog = (ROOT / "CHANGELOG.md").read_text()
    sections = dict(re.findall(r"(?ms)^## \[([^\]]+)\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog))
    assert "published on PyPI" not in sections["Unreleased"]
    added = re.search(r"(?ms)^### Added\n(.*?)(?=^### |\Z)", sections["0.13.0"]).group(1)
    assert "published on PyPI as `swarm-provenance-cli` from 0.13.0" in added
    rename = [line for line in sections["0.13.0"].splitlines() if "(#112)" in line]
    assert len(rename) == 1
    assert "**Behaviour change**" in rename[0]
    assert "`swarm-provenance-uploader` to `swarm-provenance-cli`" in rename[0]


@pytest.mark.parametrize("name", ["github-action.yml", "gitlab-ci.yml"])
def test_ci_examples_do_not_overstate_a_pypi_version_pin(name):
    """A release can gain files later, so an exact version pin is not a content pin."""
    text = (ROOT / "examples" / "08-ci-cd-integration" / name).read_text()
    assert "never replaces" not in text
    assert "can still pick up files added to that release later" in text
    assert "--require-hashes" in text


# The release checklist (docs/releasing.md)

def test_release_checklist_exists_and_is_linked():
    """docs/releasing.md holds the release steps; CLAUDE.md and the README link it."""
    checklist = ROOT / "docs" / "releasing.md"
    assert checklist.is_file()
    assert "](docs/releasing.md)" in (ROOT / "CLAUDE.md").read_text()
    assert "](docs/releasing.md)" in (ROOT / "README.md").read_text()


def test_release_checklist_names_the_tag_command_and_the_approval():
    text = (ROOT / "docs" / "releasing.md").read_text()
    # Fetch, check the commit, then tag: the check comes before the push
    fetch = text.index("git fetch origin\n", text.index("## 6. Tag the release"))
    check = text.index("git log -1 origin/main", fetch)
    tag = text.index('git tag -a vX.Y.Z origin/main -m "vX.Y.Z" && git push origin vX.Y.Z', check)
    assert fetch < check < tag
    for step in ("**Review deployments**", "**pypi**", "**Approve and deploy**"):
        assert step in text
    # The version file it names is the single version source
    assert "`swarm_provenance_cli/__init__.py`" in text
    assert (ROOT / "swarm_provenance_cli" / "__init__.py").is_file()


def test_publish_workflow_points_to_the_release_checklist(workflow):
    assert "docs/releasing.md" in workflow.split("\nname:", 1)[0]
