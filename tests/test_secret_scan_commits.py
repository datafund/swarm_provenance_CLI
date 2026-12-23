"""Tests for scripts/secret_scan_commits.py, CI's secret scan range (#357).

Each test builds a small git repository with a base branch, pull request
commits and a merge ref like the one GitHub checks out for a pull request.
A fake gitleaks reads the same `git log -p -U0` output as gitleaks 8.30.1
and counts a commit only when it has a hunk in a file it does not delete
and that is not binary, as gitleaks does.
"""

import importlib.util
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "secret_scan_commits.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("secret_scan_commits", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scan = _load_module()

FAKE_GITLEAKS = '''#!{python}
import os, re, subprocess, sys
args = sys.argv[1:]
with open(os.environ["FAKE_GITLEAKS_ARGS"], "w") as f:
    f.write("\\n".join(args))
repo = args[1]
log_opts = [a.split("=", 1)[1] for a in args if a.startswith("--log-opts=")][0]
out = subprocess.run(
    ["git", "-C", repo, "log", "-p", "-U0"] + log_opts.split(" "),
    stdout=subprocess.PIPE, universal_newlines=True, check=True,
).stdout
count = 0
for block in re.split(r"^commit ", out, flags=re.M)[1:]:
    for diff in block.split("\\ndiff --git ")[1:]:
        if "\\ndeleted file mode" in diff or "\\nBinary files" in diff:
            continue
        if "\\n@@ " in diff:
            count += 1
            break
count = int(os.environ.get("FAKE_GITLEAKS_COUNT", count))
if not os.environ.get("FAKE_GITLEAKS_NO_COUNT"):
    sys.stderr.write("INF %d commits scanned.\\n" % count)
sys.exit(int(os.environ.get("FAKE_GITLEAKS_RC", "0")))
'''


@pytest.fixture(autouse=True)
def _isolated_git(monkeypatch, tmp_path):
    """Keep the user's and the system's git configuration out of the tests."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv("GIT_{}_NAME".format(role), "Test")
        monkeypatch.setenv("GIT_{}_EMAIL".format(role), "test@example.org")
    monkeypatch.setenv("FAKE_GITLEAKS_ARGS", str(tmp_path / "gitleaks-args.txt"))
    for name in ("FAKE_GITLEAKS_COUNT", "FAKE_GITLEAKS_RC", "FAKE_GITLEAKS_NO_COUNT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def gitleaks(tmp_path):
    path = tmp_path / "fake-gitleaks"
    path.write_text(FAKE_GITLEAKS.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


class Repo:
    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.path), *args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            universal_newlines=True, check=True,
        ).stdout.strip()

    def commit(self, name, text, message):
        (self.path / name).write_text(text)
        self.git("add", name)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def delete(self, name, message):
        self.git("rm", "-q", name)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def empty(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def merge(self, rev, message):
        self.git("merge", "-q", "--no-ff", "-m", message, rev)
        return self.git("rev-parse", "HEAD")

    def merge_ref(self, base, head):
        """Make the merge commit GitHub makes for refs/pull/N/merge."""
        self.git("checkout", "-q", "--detach", base)
        return self.merge(head, "Merge {} into {}".format(head, base))


def run(repo, gitleaks, env, capsys):
    code = scan.main(["--gitleaks", gitleaks, "--repo", str(repo.path), "--", "--redact"], env=env)
    return code, capsys.readouterr().out


def pr_env(base, head, after):
    return {"EVENT": "pull_request", "PR_BASE": base, "PR_HEAD": head, "AFTER": after}


@pytest.fixture
def mixed_pr(tmp_path):
    """A pull request with a text commit, a deletion, an empty commit and a merge.

    main: b0 - b1 - b2;  feature: b0 - f1 - f2 - f3 - m (merges b1)
    """
    repo = Repo(tmp_path / "repo")
    repo.commit("base.txt", "base\n", "start")
    repo.commit("old.txt", "old\n", "b0 adds a file to delete")
    b0 = repo.git("rev-parse", "HEAD")
    repo.git("checkout", "-q", "-b", "feature")
    f1 = repo.commit("feature.txt", "feature\n", "f1")
    f2 = repo.delete("old.txt", "f2 deletes a file")
    f3 = repo.empty("f3 is empty")
    repo.git("checkout", "-q", "main")
    b1 = repo.commit("base.txt", "base 1\n", "b1")
    repo.git("checkout", "-q", "feature")
    m = repo.merge("main", "m merges main into feature")
    repo.git("checkout", "-q", "main")
    b2 = repo.commit("base.txt", "base 2\n", "b2")
    merge_ref = repo.merge_ref(b2, m)
    return repo, dict(b0=b0, b1=b1, b2=b2, f1=f1, f2=f2, f3=f3, m=m, merge_ref=merge_ref)


def test_pr_range_comes_from_the_merge_ref(mixed_pr):
    repo, c = mixed_pr
    # A stale PR_BASE (b0) would also take in b1, which main already has.
    revs = scan.compute_range(str(repo.path), pr_env(c["b0"], c["m"], c["merge_ref"]))
    assert revs == ["{}..{}".format(c["b2"], c["m"])]
    commits, to_scan, skipped = scan.classify(str(repo.path), revs)
    assert set(commits) == {c["f1"], c["f2"], c["f3"], c["m"]}
    # The merge is scanned against its first parent; the deletion and the
    # empty commit give gitleaks nothing to scan.
    assert set(to_scan) == {c["f1"], c["m"]}
    assert set(skipped) == {c["f2"], c["f3"]}


def test_pr_range_falls_back_to_base_and_head(mixed_pr):
    repo, c = mixed_pr
    revs = scan.compute_range(str(repo.path), pr_env(c["b1"], c["m"], c["m"]))
    assert revs == ["{}..{}".format(c["b1"], c["m"])]


def test_mixed_pr_scans_every_commit_with_text(mixed_pr, gitleaks, capsys):
    repo, c = mixed_pr
    code, out = run(repo, gitleaks, pr_env(c["b2"], c["m"], c["merge_ref"]), capsys)
    assert code == 0, out
    assert "4 commit(s) in the range; 2 with text changes" in out
    assert "gitleaks scanned 2 of 2 commits" in out
    for sha in (c["f2"], c["f3"]):
        assert "No text to scan (not counted by gitleaks): {}".format(sha) in out
    args = Path(os.environ["FAKE_GITLEAKS_ARGS"]).read_text().split("\n")
    assert args[:3] == ["git", str(repo.path), "--redact"]
    assert args[-1] == "--log-opts=--diff-merges=first-parent {}..{}".format(c["b2"], c["m"])


@pytest.fixture
def release_pr(tmp_path):
    """Like #337: a pull request from main into development of merge commits only."""
    repo = Repo(tmp_path / "repo")
    repo.commit("a.txt", "0\n", "start")
    repo.git("checkout", "-q", "-b", "development")
    merges = []
    for n in range(1, 5):
        repo.git("checkout", "-q", "development")
        repo.commit("a.txt", "{}\n".format(n), "development {}".format(n))
        repo.git("checkout", "-q", "main")
        merges.append(repo.merge("development", "Merge development ({})".format(n)))
    repo.git("checkout", "-q", "development")
    repo.commit("b.txt", "later\n", "development moves on")
    base = repo.git("rev-parse", "HEAD")
    head = merges[-1]
    return repo, base, head, repo.merge_ref(base, head), merges


def test_pr_of_merge_commits_scans_all_of_them(release_pr, gitleaks, capsys):
    repo, base, head, merge_ref, merges = release_pr
    code, out = run(repo, gitleaks, pr_env(base, head, merge_ref), capsys)
    assert code == 0, out
    assert "4 commit(s) in the range; 4 with text changes" in out
    assert "gitleaks scanned 4 of 4 commits" in out
    assert "No text to scan" not in out


def test_merge_commits_have_no_patch_without_diff_merges(release_pr):
    # The cause of #337's "scanned 0 of 4": plain `git log -p` gives no
    # changes for a merge commit, so gitleaks had nothing to count.
    repo, base, head, _, _ = release_pr
    plain = repo.git("log", "-p", "-U0", "{}..{}".format(base, head))
    assert "@@" not in plain
    first_parent = repo.git("log", "-p", "-U0", scan.DIFF_MERGES, "{}..{}".format(base, head))
    assert first_parent.count("\ndiff --git ") == 4


@pytest.mark.parametrize("count", ["1", "0"])
def test_fails_when_gitleaks_scans_fewer_commits(mixed_pr, gitleaks, capsys, monkeypatch, count):
    repo, c = mixed_pr
    monkeypatch.setenv("FAKE_GITLEAKS_COUNT", count)
    code, out = run(repo, gitleaks, pr_env(c["b2"], c["m"], c["merge_ref"]), capsys)
    assert code == 1
    assert "::error::gitleaks scanned {} of 2 commits".format(count) in out


def test_release_pr_fails_on_zero_scanned(release_pr, gitleaks, capsys, monkeypatch):
    repo, base, head, merge_ref, _ = release_pr
    monkeypatch.setenv("FAKE_GITLEAKS_COUNT", "0")
    code, out = run(repo, gitleaks, pr_env(base, head, merge_ref), capsys)
    assert code == 1
    assert "::error::gitleaks scanned 0 of 4 commits" in out


def test_fails_when_the_count_line_is_missing(mixed_pr, gitleaks, capsys, monkeypatch):
    repo, c = mixed_pr
    monkeypatch.setenv("FAKE_GITLEAKS_NO_COUNT", "1")
    code, out = run(repo, gitleaks, pr_env(c["b2"], c["m"], c["merge_ref"]), capsys)
    assert code == 1
    assert "printed no \"commits scanned\" line" in out


def test_passes_on_gitleaks_exit_code(mixed_pr, gitleaks, capsys, monkeypatch):
    repo, c = mixed_pr
    monkeypatch.setenv("FAKE_GITLEAKS_RC", "2")
    code, out = run(repo, gitleaks, pr_env(c["b2"], c["m"], c["merge_ref"]), capsys)
    assert code == 2
    assert "gitleaks scanned 2 of 2 commits" in out
    assert "::error::gitleaks failed with exit code 2" in out


def test_fails_on_an_empty_pr_range(mixed_pr, gitleaks, capsys):
    repo, c = mixed_pr
    code, out = run(repo, gitleaks, pr_env(c["b2"], c["b2"], c["b2"]), capsys)
    assert code == 1
    assert "has no commits" in out
    assert not Path(os.environ["FAKE_GITLEAKS_ARGS"]).exists()


def test_push_range(mixed_pr, gitleaks, capsys):
    repo, c = mixed_pr
    env = {"EVENT": "push", "BEFORE": c["b0"], "AFTER": c["b2"], "BRANCH": "main"}
    assert scan.compute_range(str(repo.path), env) == ["{}..{}".format(c["b0"], c["b2"])]
    code, out = run(repo, gitleaks, env, capsys)
    assert code == 0, out
    assert "gitleaks scanned 2 of 2 commits" in out


def test_push_without_new_commits_passes(mixed_pr, gitleaks, capsys):
    repo, c = mixed_pr
    env = {"EVENT": "push", "BEFORE": c["b2"], "AFTER": c["b2"], "BRANCH": "main"}
    code, out = run(repo, gitleaks, env, capsys)
    assert code == 0
    assert "No new commits to scan" in out


def test_new_branch_scans_commits_no_other_branch_has(mixed_pr, gitleaks, capsys):
    repo, c = mixed_pr
    repo.git("update-ref", "refs/remotes/origin/main", c["b2"])
    repo.git("update-ref", "refs/remotes/origin/feature", c["m"])
    env = {"EVENT": "push", "BEFORE": "0" * 40, "AFTER": c["m"], "BRANCH": "feature"}
    assert scan.compute_range(str(repo.path), env) == [c["m"], "^refs/remotes/origin/main"]
    code, out = run(repo, gitleaks, env, capsys)
    assert code == 0, out
    assert "4 commit(s) in the range; 2 with text changes" in out
    assert "gitleaks scanned 2 of 2 commits" in out


def test_ci_secret_scan_uses_the_script():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    job = ci.split("\n  secret-scan:\n", 1)[1].split("\n  package:\n", 1)[0]
    assert re.search(r"python3 scripts/secret_scan_commits\.py --gitleaks \"\$RUNNER_TEMP/gitleaks\"", job)
    assert "fetch-depth: 0" in job
    for name in ("EVENT", "PR_BASE", "PR_HEAD", "BEFORE", "AFTER", "BRANCH"):
        assert "{}: ${{{{ github.".format(name) in job
