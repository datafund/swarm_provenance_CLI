"""The version string: a git hash only for the toolkit's own checkout."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

import swarm_provenance_cli as pkg

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = '[project]\nname = "swarm-provenance-cli"\n'

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    ).stdout.strip()


def _repo(path, files):
    path.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    _git(path, "init", "-q")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return _git(path, "rev-parse", "--short", "HEAD")


@needs_git
def test_installed_in_another_projects_repo_gives_no_hash(tmp_path):
    """A wheel in a .venv inside the user's git repo must not report the user's commit."""
    site_packages = tmp_path / "project" / ".venv" / "lib" / "python3.12" / "site-packages"
    _repo(tmp_path / "project", {"app.py": "", ".venv/lib/python3.12/site-packages/swarm_provenance_cli/__init__.py": ""})
    assert pkg._get_git_hash(site_packages) == ""


@needs_git
def test_pyproject_in_a_subdirectory_of_another_repo_gives_no_hash(tmp_path):
    """Naming the project is not enough: the directory must be the top of the checkout."""
    _repo(tmp_path / "outer", {"inner/pyproject.toml": PYPROJECT, "inner/swarm_provenance_cli/__init__.py": ""})
    assert pkg._get_git_hash(tmp_path / "outer" / "inner") == ""


@needs_git
def test_another_project_at_the_top_of_its_repo_gives_no_hash(tmp_path):
    _repo(tmp_path / "other", {"pyproject.toml": '[project]\nname = "something-else"\n'})
    assert pkg._get_git_hash(tmp_path / "other") == ""


@needs_git
def test_own_checkout_gives_the_hash(tmp_path):
    expected = _repo(tmp_path / "checkout", {"pyproject.toml": PYPROJECT, "swarm_provenance_cli/__init__.py": ""})
    assert pkg._get_git_hash(tmp_path / "checkout") == expected


@needs_git
def test_old_distribution_name_gives_no_hash(tmp_path):
    """Only the current name counts: a checkout's __init__.py and pyproject.toml come from the same commit."""
    _repo(tmp_path / "old", {"pyproject.toml": '[project]\nname = "swarm-provenance-uploader"\n'})
    assert pkg._get_git_hash(tmp_path / "old") == ""


def test_the_hash_is_looked_up_next_to_the_renamed_package(monkeypatch, tmp_path):
    """By default _get_git_hash() looks in the directory that holds swarm_provenance_cli/ (#112)."""
    seen = []
    monkeypatch.setattr(pkg.Path, "read_text", lambda self, **_: seen.append(self) or "")
    assert pkg._get_git_hash() == ""
    package_dir = Path(pkg.__file__).resolve().parent
    assert package_dir.name == "swarm_provenance_cli"
    assert seen == [package_dir.parent / "pyproject.toml"]


@needs_git
def test_this_checkout_gives_its_hash():
    try:
        expected = _git(ROOT, "rev-parse", "--short", "HEAD")
        top = Path(_git(ROOT, "rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError:
        pytest.skip("not run from a git checkout")
    if top != ROOT:
        pytest.skip("the tests are not at the top of a git checkout")
    assert pkg._get_git_hash() == expected
    assert pkg.get_version() == f"{pkg.__version_base__}+git.{expected}"


def test_no_pyproject_gives_no_hash_without_running_git(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("git must not run")
    monkeypatch.setattr(pkg.subprocess, "run", fail)
    assert pkg._get_git_hash(tmp_path) == ""


@pytest.mark.parametrize("error", [FileNotFoundError("git"), OSError("denied"),
                                   subprocess.TimeoutExpired("git", 5)])
def test_git_missing_or_failing_gives_no_hash(tmp_path, monkeypatch, error):
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    def run(*args, **kwargs):
        raise error
    monkeypatch.setattr(pkg.subprocess, "run", run)
    assert pkg._get_git_hash(tmp_path) == ""


def test_git_error_exit_gives_no_hash(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    monkeypatch.setattr(pkg.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 128, "", "fatal"))
    assert pkg._get_git_hash(tmp_path) == ""


def test_plain_version_without_a_hash(monkeypatch):
    monkeypatch.setattr(pkg, "_get_git_hash", lambda *a, **k: "")
    assert pkg.get_version() == pkg.__version_base__
    assert re.fullmatch(r"\d+\.\d+\.\d+", pkg.get_version())
