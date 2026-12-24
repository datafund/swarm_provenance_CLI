#!/usr/bin/env python3
"""Scan the commits of a push or pull request with gitleaks and check the count.

CI's secret scan runs this script (#357). It works out the commit range of the
event, counts the commits that gitleaks must scan, runs gitleaks on that range
and fails when gitleaks scanned fewer commits than that, including 0.

Usage (from the repository root, as the "Secret scan" job runs it):

    python3 scripts/secret_scan_commits.py --gitleaks PATH -- [gitleaks options]

The event comes from these environment variables, which the workflow sets:
EVENT (github.event_name), PR_BASE and PR_HEAD (the pull request's base and
head commits), BEFORE (github.event.before), AFTER (github.sha) and BRANCH
(github.ref_name).

Ranges:
- pull_request: the commits that the pull request adds. On a pull request,
  github.sha is the merge commit that GitHub made (refs/pull/N/merge); its
  first parent is the base as GitHub merged it and its second parent is the
  pull request's head, so the range is first parent..head. Without such a
  merge commit, the range is PR_BASE..PR_HEAD.
- push: BEFORE..AFTER when BEFORE exists.
- Otherwise (a new branch, a force-push whose old head is gone, or a manual
  run): every commit that no other branch already has.

Which commits gitleaks must scan:
gitleaks (8.30.1) reads `git log -p` and counts a commit only when the commit
gives it text to scan. Two things follow:
- By default `git log -p` shows no changes for a merge commit, so a range of
  merge commits was reported as "0 commits scanned" (#357). gitleaks and the
  count here both use --diff-merges=first-parent: a merge commit is scanned
  with its changes against its first parent, which includes anything added
  while resolving the merge.
- A commit with no text to scan cannot be counted: an empty commit, or one
  that only deletes files, only renames files or changes modes, or only
  changes binary files. The script lists these commits by SHA and does not
  expect them in the count. Every other commit in the range must be counted;
  the check is "scanned >= expected", because gitleaks also counts commits
  that add archive files.

Exit codes: gitleaks' own exit code when it fails (for example 1 on a
finding); 1 when it scanned fewer commits than expected, when its count line
is missing, or when a pull request's range has no commits; 0 otherwise.
"""

import argparse
import os
import re
import subprocess
import sys

DIFF_MERGES = "--diff-merges=first-parent"
COMMIT_MARK = "\x01"
_NUMSTAT = re.compile(r"^(\d+|-)\t(\d+|-)\t")
_SCANNED = re.compile(r"(\d+) commits scanned")


class ScanError(Exception):
    """A problem that must fail the job, with its message."""


def git(repo, *args):
    """Run git in `repo` and return its standard output."""
    result = subprocess.run(
        ["git", "-C", repo, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    if result.returncode != 0:
        raise ScanError(
            "git {} failed: {}".format(" ".join(args), result.stderr.strip())
        )
    return result.stdout


def commit_exists(repo, rev):
    if not rev:
        return False
    result = subprocess.run(
        ["git", "-C", repo, "cat-file", "-e", rev + "^{commit}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def merge_parents(repo, rev):
    """Return the parents of `rev` when it is a merge of two commits."""
    if not commit_exists(repo, rev):
        return None
    parents = git(repo, "rev-list", "--parents", "-n", "1", rev).split()[1:]
    return parents if len(parents) == 2 else None


def compute_range(repo, env):
    """Return the git revision arguments for the event's commits."""
    event = env.get("EVENT", "")
    after = env.get("AFTER", "")
    if event == "pull_request":
        head = env.get("PR_HEAD", "")
        base = env.get("PR_BASE", "")
        parents = merge_parents(repo, after)
        if parents and head and parents[1] == git(repo, "rev-parse", head).strip():
            base = parents[0]
        if not base or not head:
            raise ScanError("the pull request's base or head commit is not set")
        return ["{}..{}".format(base, head)]
    before = env.get("BEFORE", "")
    if event == "push" and commit_exists(repo, before):
        return ["{}..{}".format(before, after)]
    # A new branch, a force-push whose old head is gone, or a manual run:
    # every commit that no other branch already has. (^ref, not --not:
    # gitleaks adds its own arguments after these.)
    branch = env.get("BRANCH", "")
    skip = {"refs/remotes/origin/" + branch, "refs/remotes/origin/HEAD"}
    refs = git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes/origin")
    others = ["^" + ref for ref in refs.split() if ref not in skip]
    return [after] + others


def classify(repo, revs):
    """Split the commits of `revs` into those to scan and those without text.

    Returns (commits, to_scan, skipped), each a list of full SHAs in git log
    order. A commit is to scan when its diff against its first parent changes
    at least one text file that the commit does not delete.
    """
    commits = git(repo, "rev-list", *revs).split()
    log = git(
        repo, "log", DIFF_MERGES, "--format=" + COMMIT_MARK + "%H",
        "--raw", "--numstat", *revs,
    )
    to_scan = set()
    sha = None
    statuses = []
    stats = []

    def close():
        for status, (added, deleted) in zip(statuses, stats):
            if status == "D" or added == "-" or deleted == "-":
                continue
            if int(added) + int(deleted) > 0:
                to_scan.add(sha)
                return

    for line in log.splitlines():
        if line.startswith(COMMIT_MARK):
            if sha:
                close()
            sha = line[len(COMMIT_MARK):].strip()
            statuses, stats = [], []
        elif line.startswith(":"):
            # :old_mode new_mode old_sha new_sha STATUS\tpath
            statuses.append(line.split("\t", 1)[0].split()[-1][0])
        else:
            match = _NUMSTAT.match(line)
            if match:
                stats.append(match.groups())
    if sha:
        close()
    scan = [c for c in commits if c in to_scan]
    skipped = [c for c in commits if c not in to_scan]
    return commits, scan, skipped


def run_gitleaks(command):
    """Run gitleaks, echo its output and return (exit code, output)."""
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
    )
    lines = []
    for line in process.stdout:
        sys.stdout.write(line)
        lines.append(line)
    process.stdout.close()
    return process.wait(), "".join(lines)


def scanned_count(output):
    """Return the number in gitleaks' last "N commits scanned." line."""
    matches = _SCANNED.findall(output)
    return int(matches[-1]) if matches else None


def main(argv=None, env=None):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--gitleaks", required=True, help="path of the gitleaks binary")
    parser.add_argument("--repo", default=".", help="the repository (default: .)")
    parser.add_argument("gitleaks_args", nargs="*", help="more gitleaks options, after --")
    args = parser.parse_args(argv)
    repo = args.repo

    try:
        revs = compute_range(repo, env)
        commits, to_scan, skipped = classify(repo, revs)
    except ScanError as exc:
        print("::error::Secret scan: {}".format(exc))
        return 1

    range_text = " ".join(revs)
    print("Commit range: {}".format(range_text))
    print(
        "{} commit(s) in the range; {} with text changes for gitleaks to scan".format(
            len(commits), len(to_scan)
        )
    )
    for sha in skipped:
        print("No text to scan (not counted by gitleaks): {}".format(sha))

    if not commits:
        if env.get("EVENT", "") == "pull_request":
            print("::error::The pull request's commit range {} has no commits".format(range_text))
            return 1
        print("No new commits to scan")
        return 0

    log_opts = " ".join([DIFF_MERGES] + revs)
    command = [args.gitleaks, "git", repo, *args.gitleaks_args, "--log-opts=" + log_opts]
    sys.stdout.flush()
    code, output = run_gitleaks(command)

    scanned = scanned_count(output)
    expected = len(to_scan)
    if scanned is None:
        print("::error::gitleaks printed no \"commits scanned\" line (exit code {})".format(code))
        return code or 1
    print("gitleaks scanned {} of {} commits".format(scanned, expected))
    if code != 0:
        print("::error::gitleaks failed with exit code {}".format(code))
        return code
    if scanned < expected:
        print("::error::gitleaks scanned {} of {} commits".format(scanned, expected))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
