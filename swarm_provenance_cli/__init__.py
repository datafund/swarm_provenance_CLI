"""Swarm Provenance Uploader - CLI toolkit for uploading data to Swarm."""

import re
import subprocess
from pathlib import Path
from typing import Optional

__version_base__ = "0.13.0"

# The distribution name in this checkout's pyproject.toml (#112). The name the
# distribution had before 0.13.0 is not accepted: this file and pyproject.toml
# come from the same commit, so an older checkout carries its own older check.
_PROJECT_NAME = re.compile(r'(?m)^name\s*=\s*["\']swarm-provenance-cli["\']\s*$')


def _get_git_hash(root: Optional[Path] = None) -> str:
    """Short commit hash of the toolkit's own git checkout, or "".

    `root` is the directory that holds the package (default: the parent of
    this package). The hash is used only when `root` is the top of a git
    checkout and its pyproject.toml names this project. An installed package
    (site-packages, which may sit inside another project's repository)
    reports no hash.
    """
    root = Path(root) if root is not None else Path(__file__).resolve().parent.parent
    try:
        root = root.resolve()
        if not _PROJECT_NAME.search((root / "pyproject.toml").read_text(encoding="utf-8")):
            return ""
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return ""
        lines = result.stdout.strip().splitlines()
        if len(lines) != 2 or Path(lines[0]).resolve() != root:
            return ""
        return lines[1].strip()
    except (subprocess.SubprocessError, OSError, UnicodeDecodeError, ValueError):
        return ""


def get_version() -> str:
    """Get full version string with git hash if available."""
    git_hash = _get_git_hash()
    if git_hash:
        return f"{__version_base__}+git.{git_hash}"
    return __version_base__


# For compatibility with tools that expect __version__
__version__ = get_version()
