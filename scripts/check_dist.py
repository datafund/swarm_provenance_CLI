#!/usr/bin/env python3
"""Check the built sdist and wheel before they are published to PyPI.

Usage: python scripts/check_dist.py DIST_DIR [--tag vX.Y.Z]

Lists the contents of both archives and exits 1 when:
- DIST_DIR does not hold exactly one wheel and one sdist;
- the wheel and the sdist have different versions, or the version is not the
  tag without its leading "v" (with --tag);
- an archive holds a settings file (`.env*` other than `.env.example`), a
  `*.key` file, a `.claude/` directory or the `tests/` directory (some tests
  need wallet keys or a live gateway);
- the wheel's or the sdist's distribution name is not `swarm-provenance-cli`;
- the wheel installs a top-level package or module other than
  `swarm_provenance_cli` (also from NAME.data/purelib or NAME.data/platlib)
  or a `.pth` file, or the sdist holds another top-level package (a
  directory with an `__init__.py`), for example the package's name before the
  rename (#112);
- a file in REQUIRED is missing from the wheel or from the sdist's
  top-level directory: the CLI, the contract ABI, and the copies of AGENTS.md
  and the skill in swarm_provenance_cli/agent_docs/;
- the wheel does not declare the `swarm-prov-upload` command, pointing at
  `swarm_provenance_cli.cli:app`, or the extras `x402`, `blockchain` and
  `testing`.

The publish workflow (.github/workflows/publish.yml) runs it on every build.
"""

import argparse
import sys
import tarfile
import zipfile
from email.parser import HeaderParser
from pathlib import Path, PurePosixPath

# The distribution name and the import package (#112); the command keeps its name
DIST_NAME = "swarm-provenance-cli"
PACKAGE = "swarm_provenance_cli"
ENTRY_POINT = "swarm-prov-upload = swarm_provenance_cli.cli:app"
EXTRAS = ("x402", "blockchain", "testing")
# Files that every archive must hold (the sdist under its NAME-VERSION/ prefix)
REQUIRED = (
    "swarm_provenance_cli/cli.py",
    "swarm_provenance_cli/chain/abi/DataProvenance.json",
    # Copies of AGENTS.md and the skill, for agents that read site-packages (#302)
    "swarm_provenance_cli/agent_docs/AGENTS.md",
    "swarm_provenance_cli/agent_docs/swarm-provenance-cli-skill.md",
)


def forbidden_reason(member):
    """Why an archive member must not ship, or None when it may."""
    parts = PurePosixPath(member).parts
    for part in parts:
        if part.startswith(".env") and part != ".env.example":
            return "settings file (.env*)"
        if part == ".claude":
            return "editor settings (.claude/)"
        if part == "tests":
            return "test suite (tests/)"
    if parts and parts[-1].endswith(".key"):
        return "key file (*.key)"
    return None


def _site_packages_parts(name):
    """The path a wheel member gets in site-packages, as parts, or None.

    Members under NAME.data/purelib/ and NAME.data/platlib/ are installed at the
    top of site-packages too; the .dist-info and the other .data directories
    (scripts, headers, data) are not.
    """
    parts = PurePosixPath(name).parts
    if not parts or parts[0].endswith(".dist-info"):
        return None
    if parts[0].endswith(".data"):
        if len(parts) > 2 and parts[1] in ("purelib", "platlib"):
            return parts[2:]
        return None
    return parts


def wheel_pth_files(names):
    """Wheel members that install a .pth file into site-packages (code run at every start)."""
    found = []
    for name in names:
        parts = _site_packages_parts(name)
        if parts and len(parts) == 1 and parts[0].endswith(".pth"):
            found.append(name)
    return found


def wheel_top_level(names):
    """The top-level packages and modules a wheel installs into site-packages.

    Includes NAME.data/purelib/ and NAME.data/platlib/. Members that
    forbidden_reason() already reports are left out.
    """
    top = set()
    for name in names:
        parts = _site_packages_parts(name)
        if not parts or forbidden_reason(name):
            continue
        if len(parts) == 1:
            if parts[0].endswith(".py"):
                top.add(parts[0][: -len(".py")])
            continue
        top.add(parts[0])
    return top


def sdist_top_level_packages(names, prefix):
    """Directories directly under the sdist's top-level directory that hold an __init__.py."""
    top = set()
    for name in names:
        parts = PurePosixPath(name).parts
        if len(parts) == 3 and parts[0] == prefix and parts[2] == "__init__.py":
            top.add(parts[1])
    return top


def _metadata(text):
    return HeaderParser().parsestr(text)


def read_wheel(path):
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        dist_info = [n for n in names if n.endswith(".dist-info/METADATA")]
        if len(dist_info) != 1:
            raise ValueError(f"{path.name}: expected one .dist-info/METADATA, found {len(dist_info)}")
        metadata = _metadata(wheel.read(dist_info[0]).decode("utf-8"))
        entry_points_name = dist_info[0][: -len("METADATA")] + "entry_points.txt"
        entry_points = (
            wheel.read(entry_points_name).decode("utf-8") if entry_points_name in names else ""
        )
    return names, metadata, entry_points


def read_sdist(path):
    with tarfile.open(path, "r:gz") as sdist:
        names = sdist.getnames()
        pkg_info = [n for n in names if PurePosixPath(n).parts[1:] == ("PKG-INFO",)]
        if len(pkg_info) != 1:
            raise ValueError(f"{path.name}: expected one top-level PKG-INFO, found {len(pkg_info)}")
        metadata = _metadata(sdist.extractfile(pkg_info[0]).read().decode("utf-8"))
    return names, metadata


def check(dist_dir, tag=None, out=print):
    """Return the list of problems found in DIST_DIR (empty when it may ship)."""
    dist_dir = Path(dist_dir)
    wheels = sorted(dist_dir.glob("*.whl"))
    sdists = sorted(dist_dir.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected one wheel and one sdist in {dist_dir}, found "
                f"{len(wheels)} wheel(s) and {len(sdists)} sdist(s)"]

    problems = []
    try:
        wheel_names, wheel_meta, entry_points = read_wheel(wheels[0])
        sdist_names, sdist_meta = read_sdist(sdists[0])
    except (ValueError, OSError, KeyError, zipfile.BadZipFile, tarfile.TarError) as e:
        return [f"cannot read the archives: {e}"]

    for archive, names in ((wheels[0].name, wheel_names), (sdists[0].name, sdist_names)):
        out(f"{archive} ({len(names)} entries):")
        for name in names:
            out(f"  {name}")
            reason = forbidden_reason(name)
            if reason:
                problems.append(f"{archive}: {name}: {reason} must not ship")

    sdist_prefix = sdists[0].name[: -len(".tar.gz")]
    for archive, names, prefix in ((wheels[0].name, wheel_names, ""),
                                   (sdists[0].name, sdist_names, sdist_prefix + "/")):
        present = set(names)
        for required in REQUIRED:
            if prefix + required not in present:
                problems.append(f"{archive}: {prefix}{required} is missing")

    for name in wheel_pth_files(wheel_names):
        problems.append(f"{wheels[0].name}: {name}: a .pth file must not ship")
    for package in sorted(wheel_top_level(wheel_names) - {PACKAGE}):
        problems.append(f"{wheels[0].name}: top-level {package!r} is not the package {PACKAGE!r}")
    for package in sorted(sdist_top_level_packages(sdist_names, sdist_prefix) - {PACKAGE}):
        problems.append(f"{sdists[0].name}: top-level package {package!r} is not the package {PACKAGE!r}")

    for archive, meta in (("wheel", wheel_meta), ("sdist", sdist_meta)):
        name = meta.get("Name") or ""
        if name != DIST_NAME:
            problems.append(f"the {archive}'s distribution name is {name!r}, expected {DIST_NAME!r}")

    version = wheel_meta.get("Version")
    if sdist_meta.get("Version") != version:
        problems.append(f"wheel version {version} differs from sdist version {sdist_meta.get('Version')}")
    if tag is not None:
        if not tag.startswith("v"):
            problems.append(f"tag {tag!r} does not start with 'v'")
        elif tag[1:] != version:
            problems.append(f"tag {tag} does not match the built version {version}")

    if ENTRY_POINT not in [line.strip() for line in entry_points.splitlines()]:
        problems.append(f"the wheel does not declare the command: {ENTRY_POINT}")
    extras = set(wheel_meta.get_all("Provides-Extra") or [])
    for extra in EXTRAS:
        if extra not in extras:
            problems.append(f"the wheel does not declare the extra [{extra}]")

    out(f"Version: {version}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist_dir")
    parser.add_argument("--tag", help="the release tag, for example v0.13.0")
    args = parser.parse_args(argv)
    problems = check(args.dist_dir, args.tag)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
