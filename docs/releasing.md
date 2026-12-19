# Releasing swarm-provenance-cli

This file is the complete checklist for a release of `swarm-provenance-cli`. Follow the steps in order. Each step names the exact command, file or button.

A release publishes two files to PyPI (the Python Package Index, `https://pypi.org/project/swarm-provenance-cli/`): an sdist (the source archive, `.tar.gz`) and a wheel (the built package, `.whl`). The workflow `.github/workflows/publish.yml` builds and uploads them. It starts when you push a version tag, such as `v0.14.0`, and it waits for a maintainer to approve the upload.

In the commands, replace:

- `X.Y.Z` with the new version, for example `0.14.0`.
- `A.B.C` with the previous release, for example `0.13.0`.
- `YYYY-MM-DD` with the release date.

Every `gh` command names the repository with `--repo datafund/swarm_provenance_CLI`. You need the [GitHub CLI](https://cli.github.com/) (`gh`), signed in with `gh auth login`.

## Who can do what

| Action | Who can do it | Where it is set |
|---|---|---|
| Merge pull requests into `development` and `main` | Anyone with write access | Repository settings |
| Create, move or delete a `v*` tag | Repository admins only | GitHub > the repository > **Settings** > **Rules** > **Rulesets** > **Release tags** |
| Approve the upload to PyPI | The required reviewers of the `pypi` environment. Repository admins can also bypass the approval, because the environment allows it | GitHub > the repository > **Settings** > **Environments** > **pypi** |

The `pypi` environment and the **Release tags** ruleset are set up once. See [One-time setup](#one-time-setup) at the end of this file.

## 1. Before you start

1. Make sure that every pull request (PR) meant for the release is merged into `development`.

2. Refresh the lockfile, `uv.lock`, so that CI tests and the release build use current dependency versions (#308). You need [uv](https://docs.astral.sh/uv/).

   ```bash
   git fetch origin
   git switch -c chore/lock-upgrade origin/development
   uv lock --upgrade
   git diff --stat uv.lock
   ```

   If `uv.lock` changed, commit it with `git commit -am "chore: refresh uv.lock"`, push the branch and open a PR into `development`. Merge it when CI passes. CI then tests the new versions, and its **Dependency audit** job checks them against known advisories. A known advisory in the Python 3.10, 3.11 or 3.13 resolution fails the job: move the package past it, or wait for a fixed version. The Python 3.9 resolution is reported as warnings only, because the fixed versions of aiohttp, multidict, pytest, python-dotenv, requests and urllib3 need Python 3.10 or later. The refresh also moves the release build tools in the `release` dependency group (build, twine and setuptools) within their ranges in `pyproject.toml`. Do this before the next steps, so that the CI run and the changelog that you check include the refresh.

   The published package keeps the version ranges of `pyproject.toml`. `uv.lock` is not part of the package.

3. Check that CI passed on the latest commit of `development`. CI is the workflow `.github/workflows/ci.yml`. It runs the unit tests on Python 3.9 to 3.13 with the dependency versions in `uv.lock`, the secret scan, the package check, the lock check and the dependency audit.

   ```bash
   gh run list --repo datafund/swarm_provenance_CLI --workflow ci.yml --branch development --event push \
     --limit 1 --json status,conclusion,headSha --jq '.[0] | "\(.status) \(.conclusion) \(.headSha)"'
   ```

   The output must start with `completed success`. The last word is the commit that CI tested. It must be the latest commit of `development`: compare it with `git rev-parse origin/development` after `git fetch origin`.

4. List the PRs merged into `development` since the last release. The search takes the date and time of the commit that the last tag points to.

   ```bash
   git fetch origin --tags
   since=$(git log -1 --format=%cI vA.B.C)
   gh pr list --repo datafund/swarm_provenance_CLI --base development --state merged \
     --search "merged:>$since" --limit 200
   ```

   Keep `--limit`. Without it, `gh` shows only 30 PRs, and 0.13.0 had more than 40.

5. Open `CHANGELOG.md`. For each PR in the list, check that the section `## [Unreleased]` has an entry for it:
   - The entry is in the right section: `### Added`, `### Changed`, `### Fixed`, `### Documentation`, `### Removed` or `### Notes`.
   - The entry names the issue or PR number, for example `(#249)`.
   - A change that can break someone's existing use starts with `**Behaviour change:**`. Examples: a renamed import, a new default, a command that now refuses something it used to accept.

   Add missing entries in a small PR into `development` before you continue. In 0.13.0, one PR had no entry. Two more PRs were merged after the version section was dated, and their entries stayed under `[Unreleased]`. Both needed the extra PR #298.

## 2. Choose the version

The project uses semantic versioning: `MAJOR.MINOR.PATCH`. Before version 1.0:

- A breaking change bumps the minor version, for example `0.13.0` to `0.14.0`. Renaming the import package is a breaking change.
- A new feature also bumps the minor version.
- A release with only bug fixes and documentation bumps the patch version, for example `0.14.0` to `0.14.1`.

A version that is on PyPI cannot be replaced with other files, and a file name that was deleted on PyPI can never be used again. Pick a version that PyPI has never had: see the release history at `https://pypi.org/project/swarm-provenance-cli/#history`.

## 3. Open the version PR

The version PR sets the version and dates the changelog. It goes into `development`.

1. Create the branch from the latest `development`:

   ```bash
   git fetch origin
   git switch -c chore/release-X.Y.Z origin/development
   ```

2. In `swarm_provenance_cli/__init__.py`, set `__version_base__ = "X.Y.Z"`. This is the only place that holds the version. `pyproject.toml` reads it from there, so do not add a `version` field to `pyproject.toml`.

3. In `CHANGELOG.md`, keep the `## [Unreleased]` heading. Insert the new heading directly below it:

   ```markdown
   ## [Unreleased]

   ## [X.Y.Z] - YYYY-MM-DD

   ### Added
   ...
   ```

   All entries that were under `[Unreleased]` are now under `[X.Y.Z]`, and `[Unreleased]` is empty.

4. Commit, push and open the PR:

   ```bash
   git commit -am "chore: release X.Y.Z"
   git push -u origin chore/release-X.Y.Z
   gh pr create --repo datafund/swarm_provenance_CLI --base development \
     --title "Prepare release X.Y.Z" \
     --body "Sets the version to X.Y.Z and dates the changelog. No code changes."
   ```

5. Wait for CI to pass on the PR, then merge it.

## 4. Check the release candidate

Run these checks on `development` after the version PR is merged. Record the results: they go into the release PR in step 5.

### 4.1 Unit tests on Python 3.9 and 3.13

CI tests every Python version, but run the oldest and the newest supported version locally too. Use the test command from `CLAUDE.md`, with all extras installed.

Run these commands in the top folder of your checkout of the repository. Use the same terminal for steps 4.1 to 4.3: the later commands use the variables `repo` and `venvs` that these commands set. The virtual environments go into a new folder outside the checkout, so that git does not see them.

```bash
git fetch origin
git switch --detach origin/development
repo=$PWD
venvs=$(mktemp -d)

python3.9 -m venv "$venvs/py39"
"$venvs/py39/bin/pip" install -e ".[x402,blockchain,testing]"
"$venvs/py39/bin/python" -m pytest --ignore=tests/test_integration.py -m "not integration"

python3.13 -m venv "$venvs/py313"
"$venvs/py313/bin/pip" install -e ".[x402,blockchain,testing]"
"$venvs/py313/bin/python" -m pytest --ignore=tests/test_integration.py -m "not integration"
```

`git fetch origin` is needed: without it, `origin/development` can still be the commit before the version PR.

These commands use pip, so they install the newest versions that `pyproject.toml` allows, as a user's `pip install` does. CI already tested the locked versions.

Every run must end with `passed` and no `failed` or `error`. For 0.13.0, the 3.13 tests were also run with `GITHUB_ACTIONS=true` in front of the command. GitHub Actions sets this variable, so the tests run as they do in CI.

### 4.2 Smoke test on the production gateway, free tier

This test runs the release candidate against the production gateway, `https://provenance-gateway.datafund.io`, on the free tier. It uses no wallet key and pays nothing. The free tier is rate-limited to about 3 requests per minute. If a command is refused with a rate limit, wait a minute and run it again.

Run it in a new, empty folder, so that no `.env` file is loaded. The CLI loads the first `.env` file it finds in the current folder or a parent folder. Use the Python 3.13 environment from step 4.1, which runs the checkout of `development`, in the same terminal.

```bash
cli=$venvs/py313/bin/swarm-prov-upload
cd "$(mktemp -d)"
unset X402_PRIVATE_KEY SWARM_X402_PRIVATE_KEY PROVENANCE_WALLET_KEY X402_PRIVATE_KEY_ENV \
  CHAIN_WALLET_KEY_ENV X402_ENABLED X402_AUTO_PAY X402_MAX_AUTO_PAY_USD X402_NETWORK \
  X402_PROTOCOL PROVENANCE_GATEWAY_URL FREE_TIER
```

Then run each command and check the result:

| Command | Expected result |
|---|---|
| `$cli --version` | `swarm-prov-upload X.Y.Z+git.<commit>`. The `+git.<commit>` part appears only in a checkout. |
| `$cli health` | The gateway is healthy. |
| `$cli x402 status` | The network is `base`, taken from the gateway, and the gateway offers `v1, v2`. |
| `$cli notary info` | The notary information, without an error. |
| `$cli stamps pool-status` | The pool status, with stamps available. |
| `$cli stamps list` | A list of stamps, without an error. |

Upload a small file with a notary signature, from the stamp pool:

```bash
printf 'release smoke test %s\n' "$(date -u +%FT%TZ)" > smoke.txt
$cli --free upload --file smoke.txt --usePool --sign notary
```

The output must show `Stamp acquired from pool (ID: <stamp>)`, `Signature added (verified on the stored record)`, and `Swarm Reference Hash:` followed by the reference. Copy the stamp ID and the reference.

```bash
$cli stamps check <stamp>
mkdir out
$cli download <reference> --require-signature -o out
cmp smoke.txt out/<reference>.data && echo identical
```

- `stamps check` must report the stamp as usable.
- `download` must report that the notary signature and the content hash are verified.
- `cmp` must print `identical`: the downloaded file has the same bytes as the uploaded one.

Upload a folder as a collection, with JSON output:

```bash
mkdir coll && echo a > coll/a.txt && echo b > coll/b.txt
$cli --free upload-collection coll --usePool --json
```

The output must be exactly one JSON document that contains the reference.

Check that a value that is not a Swarm reference is refused:

```bash
$cli download 1234
```

The command must exit with code 1 and print `ERROR: Not a Swarm reference`.

### 4.3 Live payment check on staging (only when payment code changed)

Do this check when the release changes how the CLI pays: the x402 client, the payment headers, the network choice, or the auto-pay limits. It pays real test USDC on the staging gateway, `https://provenance-gateway.dev.datafund.io`. Test USDC is on Base Sepolia, a test network, and has no value.

You need a test wallet that holds test USDC on Base Sepolia. Test USDC is available from `https://faucet.circle.com/`. Keep its private key in a file outside the repository, readable only by you (`chmod 600 <key file>`). Never put the key, the key file's path or the wallet address in the repository, a PR or an issue.

1. Note the wallet's balance before the check:

   ```bash
   X402_PRIVATE_KEY="$(cat <key file>)" $cli --gateway-url https://provenance-gateway.dev.datafund.io x402 balance
   ```

2. Run the live check script from the checkout. It buys a small stamp with x402 v2 (`POST /api/v1/stamps/`), waits until the stamp is usable, and uploads 32 bytes on it with x402 v1. It pays at most 0.10 USDC for each of the two payments. It pays only the staging gateway: it refuses every other URL, including the production gateway.

   A stamp usually becomes usable in about a minute. The script checks every 10 seconds and starts no check after 10 minutes. The last check can still take up to its own request timeout: 10 seconds to connect, and 10 seconds for each wait for data from the gateway. With a gateway that answers normally, the wait ends within about 10 minutes and 20 seconds.

   ```bash
   "$venvs/py313/bin/python" "$repo/scripts/x402_live_check.py" <key file>
   ```

   Both lines must say `paid` with a transaction hash, and the exit code must be 0. The script reports `paid` only when a payment was sent and the gateway reported its settlement transaction. A step that succeeded without a payment says `failed (no payment requested)`, and a payment without a settlement transaction says `failed (payment sent; no settlement transaction reported)`. Both are failures.

   Notes:

   - The price of a small stamp on staging was not measured when the script was changed (#283). If the gateway asks for more than 0.10 USDC, the script refuses to sign and the v2 step fails. Check the price first with `GET /api/v1/pricing` on the staging gateway; reading it is free.
   - The script shows an error by its exception type only, because error messages can name the payer. It does not show the HTTP status or the gateway's error code.
   - On a test network a paid stamp purchase still counts against the caller's daily spend budget on the gateway. If the budget is used up, the gateway answers HTTP 429 (`DAILY_SPEND_BUDGET_EXHAUSTED`) and nothing is paid. The script shows this as an exception type, `failed (ConnectionError)`, not as HTTP 429. Run the check again after the budget resets.
   - If the v2 step says `failed (StampPurchasePendingError)`, the gateway collected the payment but Bee had not confirmed the stamp yet (HTTP 202). The v1 step is then skipped. To check the v1 payment, run the script again with `--stamp-id` and a usable stamp. That run buys, and pays for, another v2 stamp as well: `--stamp-id` only replaces the stamp for the v1 upload.
   - The script does not use the stamp pool (`POST /api/v1/pool/acquire`). Payment there is optional, and on a test network the gateway hands out pool stamps for free and never asks for a payment.

3. Make one paid x402 v2 request with the CLI itself. This checks the payment path of the `upload` command, which the script does not use:

   ```bash
   echo "paid v2 check $(date -u +%FT%TZ)" > paid.txt
   X402_PRIVATE_KEY="$(cat <key file>)" $cli --gateway-url https://provenance-gateway.dev.datafund.io \
     --x402 --x402-network base-sepolia --x402-protocol v2 --auto-pay --max-pay 0.05 \
     upload --file paid.txt
   ```

   It buys a stamp and uploads the file, and pays for both with x402 v2. At the end it prints `Payments sent: <amount> USDC (<n> payment(s))`.

4. Confirm the payments on chain. Run `x402 balance` again (step 1) and check that the balance went down by the amounts paid. Then open the Base Sepolia block explorer, `https://sepolia.basescan.org/`, search for the wallet address that `x402 balance` printed, and open the **Token Transfers (ERC-20)** tab. Each payment is one USDC transfer from the wallet to the gateway.

5. Record each payment in a comment on the issue that the payment change fixes: the protocol (v1 or v2), the request, the amount and the transaction hash. Do not record the wallet address. For 0.13.0, see the comment on #249.

## 5. Open the release PR

The release PR merges `development` into `main`.

```bash
gh pr create --repo datafund/swarm_provenance_CLI --base main --head development \
  --title "Release vX.Y.Z" --body-file <file>
```

Write the description in a file outside the repository. Use PR #287 as the model. It has these sections:

- **Contents:** the changes, grouped by topic, with issue and PR numbers.
- **Behaviour changes to announce:** every `**Behaviour change:**` entry in plain words.
- **Checked:** the results of step 4, with dates and the commit of `development` you tested.
- **Not exercised live:** what nobody ran against a real service, for example a payment on Base mainnet.
- **Known open issues, not blocking:** issue numbers.

Merge the PR with a merge commit, not a squash, so that `main` and `development` keep the same history.

**When more PRs are merged into `development` while the release PR is open:**

1. Add a comment to the release PR that lists the new PRs and the new behaviour changes. Do not edit the PR description: the comment keeps a record of what changed after the PR was opened. For 0.13.0, see the comment on #287.
2. Move their changelog entries from `[Unreleased]` into the `[X.Y.Z]` section, in a small PR into `development`. Merge it before the release PR if you can, so that the release PR carries it.

**When `development` changes after the release PR is merged:** open another `development` → `main` PR before you tag, for example "Release vX.Y.Z: changelog fix". The tag must point to a commit on `main` that has everything in the release. For 0.13.0, the changelog PR #298 was merged into `development` just after the release PR #287, so PR #299 brought it to `main`.

## 6. Tag the release

Only a repository admin can push the tag. The **Release tags** ruleset blocks everyone else.

1. Go back to the top folder of your checkout, for example with `cd "$repo"` in the terminal of step 4.
2. Get the latest state of GitHub:

   ```bash
   git fetch origin
   ```

3. Check the commit you are about to tag:

   ```bash
   git log -1 origin/main
   ```

   It must show `Merge pull request #<release PR>`, the last `development` → `main` PR from step 5. If it does not, stop: the release PR is not merged, or a later commit is on `main`.

4. Create the tag and push it:

   ```bash
   git tag -a vX.Y.Z origin/main -m "vX.Y.Z" && git push origin vX.Y.Z
   ```

   `-a` makes an annotated tag, which records who tagged it and when. The pushed tag starts the **Publish** workflow.

## 7. Approve the upload to PyPI

The **Publish** workflow has three jobs. For a tag, two of them run. The third, **Publish to TestPyPI**, shows as skipped in the run graph. That is expected: it runs only for a manual dry run.

1. **Build and check** runs at once. It stops the release, and nothing is uploaded, when any of these checks fails:
   - The tagged commit is on `main`: it is the latest commit of `main` or an earlier one.
   - The build tools install. build, twine and the build backend setuptools are the versions in `uv.lock` (the `release` dependency group), installed with hash checking, and the packages are built with `python -m build --no-isolation`, so the build uses that locked setuptools. The step fails when `uv.lock` is out of date with `pyproject.toml`.
   - The tag without its `v` equals the built version. For example, the tag `v0.14.0` needs version `0.14.0` in `swarm_provenance_cli/__init__.py`.
   - `twine check --strict` passes. It checks the package metadata and that the README renders on PyPI.
   - `scripts/check_dist.py` passes. It checks that:
     - the distribution name is `swarm-provenance-cli`;
     - the wheel holds only the `swarm_provenance_cli` package;
     - the required files are there, such as `swarm_provenance_cli/cli.py` and the contract ABI file;
     - the command `swarm-prov-upload` and the extras `x402`, `blockchain` and `testing` are declared;
     - no forbidden file is there: any path with a part that starts with `.env` (only `.env.example` is allowed), a file whose name ends in `.key`, or any path with a `.claude` or `tests` part.
2. **Publish to PyPI** then waits for approval. It runs in the GitHub environment `pypi`, which has required reviewers.

The `pypi` environment also allows administrators to bypass its protection rules (on 2026-12-01). So a repository admin can start the upload without a reviewer's approval, with **Start all waiting jobs** on the run page. Use the normal approval. To remove this option, see [One-time setup](#one-time-setup), step 3.

**To approve the upload:**

1. Open the workflow run. Either:
   - On GitHub, open the repository `datafund/swarm_provenance_CLI`. Click the **Actions** tab in the row of tabs at the top of the page, to the right of **Pull requests**. In the list on the left, click **Publish**. The run is listed under the title of the merge commit, for example `Merge pull request #299 from datafund/development`, with the tag `vX.Y.Z` as its branch label. Click it.
   - Or, in a terminal, find the run ID and open the run in your browser:

     ```bash
     gh run list --repo datafund/swarm_provenance_CLI --workflow publish.yml --limit 3 \
       --json databaseId,headBranch,status
     gh run view <run ID> --repo datafund/swarm_provenance_CLI --web
     ```

     `databaseId` is the run ID, and `headBranch` is the tag. You can also run `gh run view --repo datafund/swarm_provenance_CLI --web` without an ID and choose the run from the list.

2. Wait until **Build and check** has a green check mark. For 0.13.0 it took 20 seconds.
3. At the top of the run page, a box says **Waiting for review: pypi needs approval to start deploying changes**. The **Publish to PyPI** job in the graph below shows **Waiting**. Click **Review deployments** on the right side of that box. If you don't see the button, you are not a required reviewer of the `pypi` environment.
4. In the dialog, select the **pypi** check box. Optionally add a comment, such as `Release vX.Y.Z`.
5. Click **Approve and deploy**.

The upload starts after the approval. For 0.13.0 it took 25 seconds. The **Publish to PyPI** job then has a green check mark.

You can also approve from a terminal. This uses the same permission as the button:

```bash
env_id=$(gh api repos/datafund/swarm_provenance_CLI/environments/pypi --jq .id)
gh api -X POST repos/datafund/swarm_provenance_CLI/actions/runs/<run ID>/pending_deployments \
  -F "environment_ids[]=$env_id" -f state=approved -f comment="Release vX.Y.Z"
```

## 8. Verify the published package

Install the release from PyPI in a new virtual environment, in a new, empty folder outside your checkout. The folder is made a git repository with one commit. This checks that `--version` prints the plain version: an installed package must not show the commit of a surrounding repository.

```bash
cd "$(mktemp -d)"
git init -q && git -c user.name=check -c user.email=check@example.invalid commit -q --allow-empty -m x
python3 -m venv .venv
.venv/bin/pip install --no-cache-dir "swarm-provenance-cli[x402,blockchain]==X.Y.Z"
.venv/bin/swarm-prov-upload --version
.venv/bin/python -c "import swarm_provenance_cli; print(swarm_provenance_cli.__version__)"
```

- `--version` must print exactly `swarm-prov-upload X.Y.Z`, with no `+git` part.
- The `python -c` command must print `X.Y.Z`.

If `pip` cannot find the version, wait a few minutes: PyPI can take a short time to show a new release.

## 9. Create the GitHub release

1. Go back to the top folder of your checkout, for example with `cd "$repo"`. Write the release notes to a file outside the repository. Start with the install line and the alpha notice, then the changelog section from `main`. These commands write both:

   ```bash
   git fetch origin
   notes=$(mktemp)
   {
     printf 'Install from PyPI:\n\n```\npip install "swarm-provenance-cli[x402,blockchain]==X.Y.Z"\n```\n\n'
     printf '**Alpha software.** The default gateway charges real USDC on Base mainnet. '
     printf 'Test on the staging gateway or the free tier first, and keep auto-pay limits small.\n\n'
     git show origin/main:CHANGELOG.md | awk '/^## \[X\.Y\.Z\]/{f=1; next} /^## \[/{f=0} f'
   } > "$notes"
   ```

   In the `awk` pattern, keep the backslashes before the dots, for example `0\.14\.0`. Open the file and check it. Add a sentence for each behaviour change that users must act on, as the 0.13.0 release did for the new distribution name.

2. Create the release:

   ```bash
   gh release create vX.Y.Z --repo datafund/swarm_provenance_CLI --verify-tag --latest \
     --title "vX.Y.Z" --notes-file "$notes"
   ```

   `--verify-tag` stops the command when the tag is not on GitHub, so it never creates a new tag. `--latest` marks it as the latest release.

## 10. Close the fixed issues

Issues do not close by themselves when a PR says `Closes #123`. GitHub closes them only when the PR is merged into the default branch, `main`, and these PRs target `development`.

For each issue that the release fixes, close it with a comment that names the PR and the release:

```bash
gh issue close <issue> --repo datafund/swarm_provenance_CLI \
  --comment "Fixed in vX.Y.Z by #<PR>."
```

The issue numbers are in the changelog section of the release.

## 11. Update other repositories

Update the docs that name the CLI's version or its install command:

- [datafund/provenance](https://github.com/datafund/provenance): the `README.md` of the docs hub.
- [datafund/dataprovenance-app](https://github.com/datafund/dataprovenance-app): the docs page `src/pages/docs.astro`.

Search each repository for the previous version, `A.B.C`, and for `swarm-provenance-cli`.

## Troubleshooting

### The tag and the version differ

**Build and check** fails at the step **Check the archive contents and the version**. Nothing is uploaded.

1. Delete the wrong tag (an admin): `git push origin :refs/tags/vX.Y.Z` and `git tag -d vX.Y.Z`.
2. If the version in `swarm_provenance_cli/__init__.py` is right, tag that version instead (step 6).
3. If the version in the code is wrong, fix it with a version PR (step 3) and a release PR (step 5), then tag again.

A version that is on PyPI cannot be replaced with other files, and a file name that was deleted on PyPI can never be used again. If a wrong build was published, do not try to replace it. Release a new patch version, for example `X.Y.(Z+1)`. On PyPI you can also yank the wrong version: on `https://pypi.org/manage/project/swarm-provenance-cli/releases/`, click **Options** next to the version, then **Yank**. A yanked version stays on PyPI, but `pip` installs it only when it is asked for that exact version.

### The tag is not on main

**Build and check** fails at the step **Check that the tagged commit is on main**, with `vX.Y.Z (<commit>) is not on main`. Nothing is uploaded. This happens when you tag a commit of `development` or of a feature branch, or when you tag before the release PR is merged.

1. Delete the tag (an admin): `git push origin :refs/tags/vX.Y.Z` and `git tag -d vX.Y.Z`.
2. Merge the release PR (step 5).
3. Tag `origin/main` again (step 6).

### Nobody approved the upload

The **Publish to PyPI** job stays in **Waiting**. Nothing is uploaded until a required reviewer approves it (step 7).

- If a reviewer clicked **Reject**, and the run started less than 30 days ago: open the run and click **Re-run jobs** > **Re-run all jobs** at the top right. Then approve it. GitHub can re-run a workflow run only within 30 days of its first run.
- If the run has expired, it cannot be re-run. An admin pushes the same tag again, which starts a new run:
  1. Delete the tag on GitHub and in your checkout: `git push origin :refs/tags/vX.Y.Z` and `git tag -d vX.Y.Z`.
  2. If `main` has not changed since the expired run, do step 6 again.
  3. If `main` has moved on, tag the commit that the expired run built, not the latest `main`. Get that commit with `gh run view <run ID> --repo datafund/swarm_provenance_CLI --json headSha --jq .headSha`, using the expired run's ID from step 7. Then tag it and push the tag:

     ```bash
     git fetch origin
     git tag -a vX.Y.Z <commit> -m "vX.Y.Z" && git push origin vX.Y.Z
     ```
- If nobody sees **Review deployments**, check the reviewers in **Settings** > **Environments** > **pypi** > **Required reviewers**.

### A pending publisher does not reserve the name on PyPI

A pending publisher on PyPI is a trusted publisher for a project that does not exist yet. It does not reserve the project name. Until the first successful upload creates the project, anyone can register that name. `swarm-provenance-cli` exists on PyPI since 0.13.0, so this matters only for a new project name or for TestPyPI.

### A partial upload

The upload sends the wheel and the sdist one after the other. If the job fails after the first file, PyPI has only one of them.

1. Check which files PyPI has: `https://pypi.org/project/swarm-provenance-cli/X.Y.Z/#files`.
2. If both files are there, the release is complete. Continue with step 8.
3. If one file is missing and the run is less than 7 days old, open the run and click **Re-run jobs** > **Re-run failed jobs** at the top right. Do not use **Re-run all jobs**: it builds the packages again, and a new build can differ from the file that is already on PyPI. **Re-run failed jobs** uploads the same two files again. PyPI accepts a file that is identical to the one it has and adds the missing one. After you approve the re-run (step 7), check the files again.
4. After 7 days, the built files are gone: the build job keeps them as a workflow artifact for 7 days (`retention-days: 7` in `publish.yml`). Release a new patch version instead, with a full upload. Consider yanking the incomplete version (see [The tag and the version differ](#the-tag-and-the-version-differ)).

### A dry run on TestPyPI

TestPyPI (`https://test.pypi.org/`) is a separate copy of PyPI for tests. A manual run of the **Publish** workflow builds and checks the packages, and can upload them to TestPyPI. A manual run never uploads to PyPI.

To start one:

1. On GitHub, open **Actions** > **Publish**.
2. Click **Run workflow**, on the right above the list of runs.
3. Choose the branch, for example `development`.
4. Select **Publish the build to TestPyPI (a dry run; PyPI is never used)**.
5. Click the green **Run workflow** button.

Or, in a terminal:

```bash
gh workflow run publish.yml --repo datafund/swarm_provenance_CLI --ref development -f testpypi=true
```

Without the TestPyPI check box (or with `-f testpypi=false`), the run only builds and checks the packages. That works without any setup.

The upload to TestPyPI needs two things that are set up once:

- A GitHub environment named `testpypi`. On 2026-12-01 the repository had only the `pypi` environment.
- A pending publisher on TestPyPI, with the environment name `testpypi`. See [One-time setup](#one-time-setup), step 2.

TestPyPI keeps every version too. A second dry run of the same version skips the files that are already there.

## One-time setup

This setup was done for 0.13.0. You need it again only for a new repository, a new PyPI project, or a change of maintainers.

The workflow file name `publish.yml` and the environment names `pypi` and `testpypi` are part of the trust configuration on PyPI. If you rename any of them, publishing stops until you update PyPI.

1. On PyPI, as the account that will own the project: Your account > **Publishing** > **Add a new pending publisher** > **GitHub**, with:
   - PyPI Project Name: `swarm-provenance-cli`
   - Owner: `datafund`
   - Repository name: `swarm_provenance_CLI`
   - Workflow name: `publish.yml`
   - Environment name: `pypi`

   The first successful upload creates the project. A pending publisher does not reserve the name until then.
2. For dry runs, add the same pending publisher on TestPyPI (test.pypi.org, a separate account), with the environment name `testpypi`.
3. On GitHub: **Settings** > **Environments** > **New environment** `pypi`.
   - Add required reviewers: the maintainers who approve releases.
   - With two or more maintainers, also select **Prevent self-review**, so the person who pushed the tag cannot approve the release alone.
   - Optional: clear **Allow administrators to bypass configured protection rules**. While it is selected, as it was on 2026-12-01, a repository admin can start the upload without an approval.
   - Under **Deployment branches and tags**, select **Selected branches and tags**, then add a tag rule for `v*`. This is the environment's rule: only a run for a tag that matches `v*` can deploy to `pypi`. It is separate from the workflow's own trigger in `publish.yml`, `tags: ["v*.*.*"]`, which decides which pushed tags start the workflow at all.
   - Create `testpypi` too, without the tag rule, because a manual run starts from a branch. Reviewers are optional there.
   - Neither environment needs secrets. Trusted publishing uses OIDC (OpenID Connect): GitHub gives the job a short-lived identity token, and PyPI accepts it in place of an API token.
4. Recommended: a tag ruleset. **Settings** > **Rules** > **Rulesets** > **New ruleset** > **New tag ruleset**, for tags that match `v*`. Restrict creation, update and deletion, and add only the maintainers to the bypass list. Without it, anyone with write access can push a `v*` tag and start a release that waits for approval. The ruleset in use is named **Release tags**, and its bypass list is the repository admin role.

The check that the tag is on `main` catches mistakes. It is not a security boundary: PyPI trusts only the workflow file name and the environment, so a person with write access could tag a commit on another branch whose `publish.yml` skips the check. The required reviewers and the tag ruleset are what control a release. While the `pypi` environment allows administrators to bypass its rules, a repository admin can also start the upload without a reviewer.
