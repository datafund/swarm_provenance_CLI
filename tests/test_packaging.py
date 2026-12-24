"""Packaging and import regression tests (#133)."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

_INSTALLER = r"(?:\b(?:pip3?|pipx|uv\s+(?:pip|tool)|python3?\s+-m\s+pip)\s+install|\b(?:uv|poetry)\s+add)\b[^\n]*?"

# An install of the published distribution (swarm-provenance-cli, #112) by
# name from an index, with any installer and flags; a git URL install is not,
# and the repository name in a URL (swarm_provenance_CLI) does not count.
INSTALL_BY_NAME = re.compile(
    r"(?i)" + _INSTALLER + r"[\"']?(?<![/\w.-])swarm[-_.]provenance[-_.]cli\b(?![^\n]*?@\s*git\+)"
)
# Any install of the old distribution name, from an index or from git.
INSTALL_OLD_NAME = re.compile(r"(?i)" + _INSTALLER + r"[\"']?swarm[-_.]provenance[-_.]uploader\b")


TEXT_SUFFIXES = {".py", ".md", ".yml", ".yaml", ".sh", ".toml", ".txt", ".cfg", ".ini"}
# The phrase is built from parts so that this file does not contain it.
NOT_ON_PYPI = re.compile(r"(?i)\bnot\s+(?:published\s+)?on\s+" + "Py" + "PI")


def _tracked_files():
    return [p for p in _all_tracked_files() if p.suffix in TEXT_SUFFIXES]


def _all_tracked_files():
    """Every tracked file, whatever its suffix (every file outside build and venv directories without git)."""
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        paths = [ROOT / line for line in out.splitlines()]
    except (OSError, subprocess.CalledProcessError):
        skip = {".git", ".venv", "venv", "env", ".tox", ".nox", "build", "dist", "node_modules"}
        paths = [p for p in ROOT.rglob("*")
                 if not (set(p.relative_to(ROOT).parts) & skip)
                 and not any(part.endswith(".egg-info") for part in p.relative_to(ROOT).parts)]
    return [p for p in paths if p.is_file()]


def test_no_file_says_the_package_is_not_on_pypi():
    """Published on PyPI from 0.13.0; only the changelog keeps the old wording, as history."""
    offenders = []
    for path in _tracked_files():
        if path.name == "CHANGELOG.md":
            continue
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if NOT_ON_PYPI.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []


def test_not_on_pypi_regex():
    for line in ["It is not published on " + "PyPI", "the package is NOT on " + "pypi", "not  on " + "PyPI"]:
        assert NOT_ON_PYPI.search(line), line
    assert not NOT_ON_PYPI.search("published on PyPI from 0.13.0")


def test_installer_regex_catches_common_forms():
    for line in ["pip install swarm-provenance-cli", "pip install -U swarm-provenance-cli",
                 "pip3 install --upgrade 'swarm-provenance-cli[x402]'", "python -m pip install swarm_provenance_cli",
                 "uv pip install swarm-provenance-cli", "pipx install swarm-provenance-cli",
                 "uv add swarm-provenance-cli", "poetry add Swarm-Provenance-CLI",
                 'pip install "swarm-provenance-cli==0.13.0"']:
        assert INSTALL_BY_NAME.search(line), line
    assert not INSTALL_BY_NAME.search(
        'pip install "swarm-provenance-cli[x402] @ git+https://github.com/datafund/swarm_provenance_CLI@v1"')
    assert not INSTALL_BY_NAME.search("pip install swarm-provenance-uploader")
    assert not INSTALL_BY_NAME.search("pip install git+https://github.com/datafund/swarm_provenance_CLI@v1")


def test_old_name_regex_catches_index_and_git_installs():
    old = "swarm-provenance-" + "uploader"
    for line in [f"pip install {old}", f'pip install "{old}[x402]==0.13.0"', f"uv add {old}",
                 f'pip install "{old} @ git+https://github.com/datafund/swarm_provenance_CLI@v1"']:
        assert INSTALL_OLD_NAME.search(line), line
    assert not INSTALL_OLD_NAME.search("pip install swarm-provenance-cli")
    assert not INSTALL_OLD_NAME.search("import swarm_provenance_cli")


def test_no_install_command_names_the_old_distribution():
    """The distribution is swarm-provenance-cli (#112); only the changelog keeps the old name."""
    offenders = []
    for path in _tracked_files():
        if path.name in ("CHANGELOG.md", "test_packaging.py"):
            continue
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if INSTALL_OLD_NAME.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []


def test_install_by_name_is_the_published_project():
    """The package is published on PyPI from 0.13.0 (publish.yml) as swarm-provenance-cli (#112)."""
    project, _ = _project_table()
    assert re.search(r'(?m)^name\s*=\s*"swarm-provenance-cli"\s*$', project)
    workflow = (ROOT / ".github" / "workflows" / "publish.yml").read_text()
    assert "https://pypi.org/project/swarm-provenance-cli/" in workflow
    assert "test.pypi.org" not in workflow  # the TestPyPI path was removed (#358)
    assert "swarm-provenance-" + "uploader" not in workflow


# The import package's name up to 0.13.0, built from parts so that this file
# does not contain it (#112).
OLD_PACKAGE = "swarm_provenance_" + "uploader"


def _has_python_sources(directory):
    """True when the directory holds a .py file at any depth.

    git does not delete the ignored __pycache__ directories of the old package
    in an existing clone, so a directory with only bytecode does not count.
    """
    return Path(directory).is_dir() and any(Path(directory).rglob("*.py"))


def _old_package_absent(locations):
    """True when the old package cannot be imported from source in these directories.

    A namespace spec (origin None) whose locations hold no .py file is the
    leftover bytecode directory, not a package.
    """
    import importlib.machinery

    spec = importlib.machinery.PathFinder.find_spec(OLD_PACKAGE, [str(p) for p in locations])
    if spec is None:
        return True
    if spec.origin is not None:
        return False
    return not any(_has_python_sources(loc) for loc in spec.submodule_search_locations or ())


def test_the_import_package_is_swarm_provenance_cli():
    """The import package was renamed without an alias; the command keeps its name (#112)."""
    _, pyproject = _project_table()
    assert re.search(r'(?m)^swarm-prov-upload\s*=\s*"swarm_provenance_cli\.cli:app"', pyproject)
    assert re.search(r'(?m)^include\s*=\s*\["swarm_provenance_cli\*"\]\s*$', pyproject)
    assert re.search(r'(?m)^"swarm_provenance_cli\.chain"\s*=\s*\["abi/\*\.json"\]\s*$', pyproject)
    assert (ROOT / "swarm_provenance_cli" / "__init__.py").is_file()
    assert not _has_python_sources(ROOT / OLD_PACKAGE)
    assert OLD_PACKAGE not in pyproject


def test_the_checkout_provides_no_old_import_package():
    """No compatibility alias: nothing in the checkout answers the old import (#112).

    Looked up only in the checkout, so a different install of the old package
    in the same environment does not count, and neither does leftover bytecode.
    """
    import importlib.machinery

    assert _old_package_absent([ROOT])
    package = importlib.machinery.PathFinder.find_spec("swarm_provenance_cli", [str(ROOT)])
    assert package is not None
    assert _old_package_absent(package.submodule_search_locations)


def test_leftover_bytecode_of_the_old_package_counts_as_absent(tmp_path):
    """git leaves the ignored __pycache__ of the old package in an existing clone (#112)."""
    import importlib.machinery

    leftover = tmp_path / OLD_PACKAGE
    for sub in ("__pycache__", "chain/__pycache__", "core/__pycache__"):
        (leftover / sub).mkdir(parents=True)
        (leftover / sub / "__init__.cpython-313.pyc").write_bytes(b"")
    assert not _has_python_sources(leftover)
    spec = importlib.machinery.PathFinder.find_spec(OLD_PACKAGE, [str(tmp_path)])
    assert spec is not None and spec.origin is None  # a namespace spec for the leftover directory
    assert _old_package_absent([str(tmp_path)])

    (leftover / "chain" / "alias.py").write_text("")
    assert _has_python_sources(leftover)
    assert not _old_package_absent([str(tmp_path)])


def test_an_old_package_module_counts_as_present(tmp_path):
    (tmp_path / f"{OLD_PACKAGE}.py").write_text("")
    assert not _old_package_absent([str(tmp_path)])


def test_importing_the_package_registers_no_old_name():
    """No sys.modules alias or import hook for the old name, however it is spelled (#112).

    The environment may hold a separate install of the old package (for example
    an editable install of an older checkout), so the old name is looked up
    before and after importing swarm_provenance_cli: the import must not change
    the answer, and the answer must never come from this checkout, except as a
    namespace spec for leftover bytecode directories without .py files.
    """
    import os

    code = (
        "import importlib.util, os, sys\n"
        f"old = {OLD_PACKAGE!r}\n"
        f"root = {str(ROOT)!r}\n"
        "def where(spec):\n"
        "    if spec is None:\n"
        "        return None\n"
        "    return (spec.origin, tuple(spec.submodule_search_locations or ()))\n"
        "before = where(importlib.util.find_spec(old))\n"
        "import swarm_provenance_cli, swarm_provenance_cli.cli\n"
        "assert old not in sys.modules, 'alias in sys.modules'\n"
        "assert not [m for m in sys.modules if m.startswith(old + '.')], 'submodule alias'\n"
        "importlib.invalidate_caches()\n"
        "spec = importlib.util.find_spec(old)\n"
        "after = where(spec)\n"
        "assert after == before, (before, after)\n"
        "if spec is not None:\n"
        "    leftover = spec.origin is None and not any(\n"
        "        f.endswith('.py') for loc in spec.submodule_search_locations\n"
        "        for _, _, files in os.walk(loc) for f in files)\n"
        "    in_checkout = any(p and os.path.realpath(p).startswith(os.path.realpath(root) + os.sep)\n"
        "                      for p in (spec.origin,) + tuple(spec.submodule_search_locations or ()))\n"
        "    assert leftover or not in_checkout, spec\n"
        "print('ok', swarm_provenance_cli.__file__)\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(ROOT)
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("ok " + str(ROOT / "swarm_provenance_cli"))


def _readme_rename_note():
    readme = (ROOT / "README.md").read_text()
    old = "swarm-provenance-" + "uploader"
    notes = [line for line in readme.splitlines() if old in line]
    assert len(notes) == 1
    return notes[0]


def test_readme_notes_the_old_distribution_name():
    note = _readme_rename_note()
    assert "never" in note and "PyPI" in note


def test_readme_notes_the_old_import_package():
    """Up to 0.13.0 the import package had the old name; from the next release it is swarm_provenance_cli."""
    note = _readme_rename_note()
    assert f"Up to 0.13.0 the import package was `{OLD_PACKAGE}`" in note
    assert "from the next release it is `swarm_provenance_cli`" in note
    assert f"`import {OLD_PACKAGE}` no longer works" in note
    assert "(`swarm-prov-upload`) is unchanged" in note
    # Exactly these two mentions: the note is exempt from the old-name check below
    assert note.count(OLD_PACKAGE) == 2


def _claude_md_cleanup_note():
    text = (ROOT / "CLAUDE.md").read_text()
    notes = [line for line in text.splitlines() if f"rm -rf {OLD_PACKAGE}" in line]
    assert len(notes) == 1
    return notes[0]


def test_claude_md_says_how_to_clean_up_after_the_rename():
    """Leftover bytecode and an editable install from before the rename keep the old package (#112)."""
    note = _claude_md_cleanup_note()
    assert note.count(OLD_PACKAGE) == 1
    assert 'pip install -e ".[x402,blockchain,testing]"' in note
    assert "pip uninstall swarm-provenance-" + "uploader" in note
    assert "swarm-prov-upload" in note


def test_no_tracked_file_names_the_old_import_package():
    """Only the changelog (history), the README rename note and the CLAUDE.md clean-up note keep the old import name (#112)."""
    exempt = {ROOT / "README.md": _readme_rename_note(), ROOT / "CLAUDE.md": _claude_md_cleanup_note()}
    offenders = []
    for path in _all_tracked_files():
        if path.name == "CHANGELOG.md" and path.parent == ROOT:
            continue
        if OLD_PACKAGE in path.name or OLD_PACKAGE in str(path.relative_to(ROOT)):
            offenders.append(str(path.relative_to(ROOT)))
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            text = path.read_bytes().decode("latin-1")
        for number, line in enumerate(text.splitlines(), 1):
            if OLD_PACKAGE in line and exempt.get(path) != line:
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}")
    assert offenders == []



def test_readme_install_by_name_follows_the_real_usdc_warning():
    """The first install command in the README comes after the alpha / real-USDC warning."""
    lines = (ROOT / "README.md").read_text().splitlines()
    install = next(i for i, line in enumerate(lines) if INSTALL_BY_NAME.search(line))
    warning = next(i for i, line in enumerate(lines) if "Alpha software" in line and "real USDC" in line)
    assert warning < install < warning + 30


def _project_table():
    pyproject = (ROOT / "pyproject.toml").read_text()
    return pyproject.split("[project]", 1)[1].split("\n[", 1)[0], pyproject


def test_single_version_source():
    project, pyproject = _project_table()
    assert re.search(r"(?m)^version\s*=", project) is None
    assert re.search(r"(?m)^dynamic\s*=\s*\[[^\]]*[\"']version[\"']", project)
    assert re.search(r"version\s*=\s*\{\s*attr\s*=\s*[\"']swarm_provenance_cli\.__version_base__[\"']", pyproject)


def test_unused_x402_sdk_not_a_dependency():
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert re.search(r"""(?m)^\s*["']x402\s*(?:[<>=!~;\[]|["'])""", pyproject) is None


def test_install_hints_match_the_extras():
    """The floors printed in install hints are the ones pyproject declares."""
    from swarm_provenance_cli._requirements import ETH_ACCOUNT_REQUIREMENT, WEB3_REQUIREMENT

    pyproject = (ROOT / "pyproject.toml").read_text()
    for extra in ("x402", "blockchain"):
        block = re.search(rf"(?m)^{extra}\s*=\s*\[(.*?)\]", pyproject, re.S).group(1)
        assert f'"{WEB3_REQUIREMENT}"' in block, extra
        assert f'"{ETH_ACCOUNT_REQUIREMENT}"' in block, extra


def test_license_is_an_spdx_expression():
    """A TOML table for `project.license` is deprecated in setuptools and warns on every build."""
    project, _ = _project_table()
    assert re.search(r'(?m)^license\s*=\s*"MIT"\s*$', project)
    assert re.search(r'(?m)^requires-python\s*=\s*">=3\.9"\s*$', project)


SUMMARY = "CLI for data provenance on Swarm: upload, notary-sign, verify and anchor records on-chain"

# The packaged copy of each agent doc and its original (#302). The skill copy is
# not named SKILL.md: `npx skills add` also searches nested directories (with
# --full-depth, or when it finds no skill in skills/), and a second SKILL.md
# would be a second skill with the same name.
AGENT_DOCS = {
    "swarm_provenance_cli/agent_docs/AGENTS.md": "AGENTS.md",
    "swarm_provenance_cli/agent_docs/swarm-provenance-cli-skill.md": "skills/swarm-provenance-cli/SKILL.md",
}


def _pyproject():
    tomllib = pytest.importorskip("tomllib")  # Python 3.11+
    return tomllib.loads((ROOT / "pyproject.toml").read_text())


def test_summary_and_keywords():
    """The PyPI summary and keywords (#302)."""
    project = _pyproject()["project"]
    assert project["description"] == SUMMARY
    assert project["keywords"] == ["data-provenance", "ai-agents", "verification", "swarm", "notary", "blockchain"]


def test_project_urls():
    """The homepage is the product site; the code, issues and docs stay on GitHub (#302)."""
    assert _pyproject()["project"]["urls"] == {
        "Homepage": "https://github.com/datafund/provenance",
        "Repository": "https://github.com/datafund/swarm_provenance_CLI",
        "Issues": "https://github.com/datafund/swarm_provenance_CLI/issues",
        "Documentation": "https://github.com/datafund/swarm_provenance_CLI#readme",
    }


def test_agent_docs_are_package_data():
    package_data = _pyproject()["tool"]["setuptools"]["package-data"]["swarm_provenance_cli"]
    for copy in AGENT_DOCS:
        name = copy[len("swarm_provenance_cli/"):]
        assert any(Path(name).match(pattern) for pattern in package_data), name


@pytest.mark.parametrize("copy, original", sorted(AGENT_DOCS.items()))
def test_agent_doc_copies_equal_the_originals(copy, original):
    """The package ships copies of AGENTS.md and the skill; they must not drift (#302)."""
    assert (ROOT / copy).read_bytes() == (ROOT / original).read_bytes(), (
        f"{copy} differs from {original}; run: cp {original} {copy}")


def test_agent_docs_hold_no_second_skill():
    """Only skills/ holds a SKILL.md (in any case), so `npx skills add` finds one skill."""
    skill_files = sorted(p.relative_to(ROOT).as_posix() for p in _all_tracked_files() if p.name.lower() == "skill.md")
    assert skill_files == ["skills/swarm-provenance-cli/SKILL.md"]


def test_agent_docs_directory_is_not_a_package():
    """agent_docs/ holds only the copies: no __init__.py, nothing else."""
    directory = ROOT / "swarm_provenance_cli" / "agent_docs"
    files = sorted(p.relative_to(ROOT).as_posix() for p in _all_tracked_files() if directory in p.parents)
    assert files == sorted(AGENT_DOCS)


@pytest.mark.parametrize("module", [
    "swarm_provenance_cli.chain.provider",
    "swarm_provenance_cli.chain.exceptions",
    "swarm_provenance_cli.core.chain_client",
    "swarm_provenance_cli.exceptions",
])
def test_module_imports_on_its_own(module):
    """Each module imports in a fresh interpreter, with nothing imported before it.

    chain/exceptions.py and exceptions.py import each other; importing a chain
    module first failed with a circular ImportError (cannot import ChainError).
    """
    code = (
        f"import {module}\n"
        "from swarm_provenance_cli.exceptions import ChainError, ProvenanceError\n"
        "from swarm_provenance_cli.chain.exceptions import ChainError as Canonical\n"
        "assert ChainError is Canonical and issubclass(ChainError, ProvenanceError)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
