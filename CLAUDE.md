# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## GitHub

- **Always use the `origin` remote**: `datafund/swarm_provenance_CLI`
- Never use `upstream` for issues, PRs, or any GitHub operations
- When running `gh` commands, always specify `--repo datafund/swarm_provenance_CLI`

## Git workflow

**IMPORTANT**: Always create a feature branch before making changes. Never commit directly to `main`.

### Branch naming
- `fix/` - Bug fixes (for example, `fix/stamp-usability-check`)
- `feature/` - New features (for example, `feature/add-stamp-purchase-command`)
- `docs/` - Documentation only (for example, `docs/update-readme`)

### Secrets
- Never commit keys, `.env*` files or per-developer editor settings (`.claude/settings.local.json` is ignored). CI's secret scan (gitleaks, `.gitleaks.toml`) fails the build on a finding.
- CI's secret scan also scans the commits a push or pull request adds, with `scripts/secret_scan_commits.py` (#357). It scans a merge commit against its first parent. It fails when gitleaks scans fewer commits than the range has commits with text changes, including 0. gitleaks cannot count a commit with no text to scan (an empty commit, or one that only deletes files, renames files or changes binary files), so those commits are not expected in the count; the job log lists them by SHA. Test the script with `pytest tests/test_secret_scan_commits.py`.
- A false positive (for example, a variable *named* like a key) is allowed with a trailing `# gitleaks:allow` comment on that line, never by weakening the rules.

### Commit messages

**CRITICAL: NEVER mention "Claude", "AI", "Generated with", "Co-Authored-By: Claude", or any AI attribution in commits, PRs, or issues. This is a strict requirement - no exceptions.**

- Keep commit messages focused on what changed and why
- Use conventional commit style, with the subject in the imperative mood
- Follow the "Writing style" section below for tense, mood, and wording

## Version management

**IMPORTANT**: Increment the version number with each change that modifies functionality.

### Version location
- Single source: `__version_base__` in `swarm_provenance_cli/__init__.py`
- `pyproject.toml` reads it (`dynamic = ["version"]`, `[tool.setuptools.dynamic]`); do not add a `version` field there

### Version format
Uses semantic versioning with optional git hash: `MAJOR.MINOR.PATCH[+git.SHORT_HASH]`

- **Release versions**: `0.1.0`, `1.0.0` (clean semver, tagged `vX.Y.Z`; published on PyPI from 0.13.0, see "Releasing" below)
- **Development versions**: `0.1.1+git.abc1234` (includes git hash for traceability)
- The hash is added by `_get_git_hash()` in `swarm_provenance_cli/__init__.py` only when the directory that holds the package is the top of a git checkout (`git rev-parse --show-toplevel`) and its `pyproject.toml` names `swarm-provenance-cli` (the old name does not count), that is, in this repository's own checkout. An installed package, including a wheel in a `.venv` inside another git repository, reports the plain version, for example `0.13.0`. Without git, or when git fails, the version is also plain.

### When to increment
- **PATCH** (0.0.X): Bug fixes, documentation updates, minor improvements
- **MINOR** (0.X.0): New features, new CLI commands, new API endpoints
- **MAJOR** (X.0.0): Breaking changes, incompatible API changes

### How to update version
1. Update `__version_base__` in `swarm_provenance_cli/__init__.py`
2. Add the release to `CHANGELOG.md`
3. The git hash suffix is added automatically at runtime, in a checkout only (see "Version format" above)

### Releasing
The full checklist, with the exact commands, is [docs/releasing.md](docs/releasing.md). It also covers the one-time PyPI and GitHub setup and troubleshooting. In short:
1. A version PR into `development` sets `__version_base__` and dates the `CHANGELOG.md` section; then the release candidate is tested, including a free-tier smoke test on the production gateway.
2. A release PR merges `development` into `main`. An admin runs `git fetch origin`, checks with `git log -1 origin/main` that it is the release PR's merge commit, then tags it with `git tag -a vX.Y.Z origin/main -m "vX.Y.Z" && git push origin vX.Y.Z`.
3. The tag starts `.github/workflows/publish.yml`. A required reviewer approves the upload in the workflow run (**Review deployments** > **pypi** > **Approve and deploy**), and the job uploads to PyPI with trusted publishing.
4. Then verify the install from PyPI, create the GitHub release and close the fixed issues. A version on PyPI cannot be replaced, so a wrong release needs a new version.

## Project overview

The Swarm Provenance Uploader is a Python CLI toolkit that wraps provenance data files within metadata structures and uploads them to the Swarm decentralized storage network. It supports two backends:

- **Gateway** (default): Uses `provenance-gateway.datafund.io` - no local Bee node required
- **Local**: Direct Bee node communication for development/self-hosted setups

## Development commands

### Setup
`uv.lock` holds the exact dependency versions that CI tests, for Python 3.9 to 3.13 and every extra (#308). With [uv](https://docs.astral.sh/uv/), install those versions:
```bash
uv sync --all-extras          # creates .venv and installs the project (editable) with every extra
source .venv/bin/activate
cp .env.example .env
```
`uv sync --locked --all-extras` also fails when `uv.lock` is out of date with `pyproject.toml`. Use `--extra testing` instead of `--all-extras` for the test tools only.

Without uv, pip installs the newest versions that `pyproject.toml` allows, which can differ from the locked ones:
```bash
python -m venv .venv
source .venv/bin/activate
cp .env.example .env
pip install -e .[testing]
```

### Dependencies and the lockfile
- The version ranges stay in `pyproject.toml`, and the published package uses only those. `uv.lock` is for development, CI and the release build.
- After you change a dependency in `pyproject.toml`, run `uv lock` and commit `uv.lock`. CI's `Lock check` job runs `uv lock --check` and fails when they differ.
- `uv lock --upgrade` moves every locked package to the newest version that the ranges allow; `uv lock --upgrade-package NAME` moves one package.
- The `release` dependency group in `pyproject.toml` holds the release build tools: build, twine and setuptools. They are locked too, and the group is not part of the published package.
- CI's `Dependency audit` job runs pip-audit on the locked versions. pip-audit checks only the lock entries whose environment markers match the Python and the system it runs on, so the job runs it once for each Python resolution in the lock. A known advisory in the Python 3.10, 3.11 or 3.13 resolution fails the job. The Python 3.9 resolution is audited with pip-audit 2.9.0, the last release that runs on Python 3.9, and reported as warnings only: on Python 3.9, aiohttp, multidict, pytest, python-dotenv, requests and urllib3 are at versions with known advisories, because their fixed versions need Python 3.10 or later.
- The CI runners are Linux, so lock entries for Windows only (colorama, pywin32 and pywin32-ctypes) are not audited.
- Dependabot (`.github/dependabot.yml`) opens weekly pull requests against `development` for the action pins in `.github/workflows/` and for `uv.lock` (#359). GitHub reads `dependabot.yml` only from the default branch (`main`), so Dependabot starts after the next release merges `development` into `main`, not when the file merges into `development`. Minor and patch updates come in one grouped pull request per ecosystem; each major update comes in its own. The `uv` entry uses `versioning-strategy: widen`. For the dependencies and extras of the published package, Dependabot does not raise a lower bound: an update inside the ranges changes only `uv.lock`, and a new major release above an upper bound (for example web3 9 with `web3>=7.0.0,<9`) widens that bound in a pull request of its own. Review such a pull request as a change to the published ranges. The exact pins of the `release` dependency group (build, twine) move to the new version.
- The caps below a major version, `click<8.2.0` and `typer<0.23` (#132), would be widened inside the grouped minor and patch pull request. The `ignore` rules of the `uv` entry hold them. Remove a rule when you lift its cap in `pyproject.toml`; `tests/test_dependency_updates.py` checks that the rules match the caps.
- A pull request that widens web3 must also change `WEB3_REQUIREMENT` in `swarm_provenance_cli/_requirements.py`, or `tests/test_packaging.py::test_install_hints_match_the_extras` fails.
- The workflow `.github/workflows/range-install.yml` (`Range install`) runs every Monday and on demand. GitHub runs scheduled workflows, and accepts a manual run, only when the workflow file is on the default branch (`main`). After this file merges into `development`, the job does not run, and `gh workflow run` fails, until the next release merges `development` into `main`. From then on, every scheduled run tests `main`, not `development`; a manual run (`gh workflow run range-install.yml --repo datafund/swarm_provenance_CLI --ref <branch>`) tests the branch it names. It installs this checkout in editable mode with pip, from the ranges in `pyproject.toml` and not from `uv.lock`, for the same Python versions and extras as CI, and runs the unit tests. pip resolves the same ranges as a user's `pip install swarm-provenance-cli[...]`. A failure shows as a red run, and GitHub notifies the user who created the schedule or last changed its cron line. When someone turns a disabled schedule on again, GitHub notifies that person instead. It means that a new upstream release inside the ranges breaks the package: compare the "Show the installed versions" step with `uv.lock`, then fix the code or cap the range. It uses no secrets. GitHub turns off a scheduled workflow after 60 days without activity in the repository; turn it on again on the workflow's page under Actions.
- To run the audit yourself:
  ```bash
  uv export --frozen --all-extras --all-groups --no-emit-project --format requirements-txt -o /tmp/locked.txt
  for py in 3.10 3.11 3.13; do
    uvx --python "$py" --from pip-audit==2.10.1 pip-audit --strict -r /tmp/locked.txt --require-hashes --disable-pip
  done
  ```

After pulling the package rename (#112), clean up an existing checkout: run `rm -rf swarm_provenance_uploader` (git leaves its ignored `__pycache__` bytecode directories behind), run `pip uninstall swarm-provenance-uploader` if the environment has an install from before 0.13.0, and run `pip install -e ".[x402,blockchain,testing]"` again. An editable install made before the rename keeps an import finder and a `swarm-prov-upload` script that point at the old package.

### Testing
```bash
# Run all tests (unit + integration)
pytest

# Run only unit tests (what CI runs; nothing talks to real services)
pytest --ignore=tests/test_integration.py -m "not integration"

# The same with the locked versions, without activating .venv
uv run pytest --ignore=tests/test_integration.py -m "not integration"

# Payment and chain tests need the real signing libraries, or they skip
uv sync --all-extras                        # the locked versions
pip install -e .[x402,blockchain,testing]   # or with pip

# Run only integration tests (requires real backends). They use the staging
# gateway unless INTEGRATION_GATEWAY_URL or PROVENANCE_GATEWAY_URL is set; a
# production gateway URL also needs ALLOW_PRODUCTION_TESTS=1, or they skip.
pytest tests/test_integration.py -v

# Run by marker
pytest -m local_bee    # Local Bee tests only
pytest -m gateway      # Gateway tests only
pytest -m integration  # All integration tests
RUN_LIVE_TESTS=1 pytest tests/test_examples.py -m integration  # Live example demos (upload real data)
```

### CLI usage
```bash
# Check version
swarm-prov-upload --version

# Check backend health
swarm-prov-upload health

# Upload data (uses gateway by default, 25 hour stamp validity)
swarm-prov-upload upload --file /path/to/data.txt --std "PROV-STD-V1"

# Upload with custom duration (hours, min 24)
swarm-prov-upload upload --file /path/to/data.txt --duration 168  # 7 days

# Upload with size preset
swarm-prov-upload upload --file /path/to/data.txt --size medium

# Upload with existing stamp (skips purchase)
swarm-prov-upload upload --file /path/to/data.txt --stamp-id <existing_stamp_id>

# Upload to a stamp your x402 wallet bought, free tier with an owner proof (signs with the x402 key, never paid)
swarm-prov-upload upload --file /path/to/data.txt --stamp-id <your_stamp_id> --owner-proof

# Upload using pooled stamp (faster, ~5s vs >1min)
swarm-prov-upload upload --file /path/to/data.txt --usePool

# Upload with local Bee backend (uses legacy amount)
swarm-prov-upload --backend local upload --file /path/to/data.txt --amount 1000000000

# Download data (checks content hash and notary signature, not the reference: #134)
swarm-prov-upload download <swarm_hash> --output-dir ./downloads

# Stamp management (gateway only)
swarm-prov-upload stamps list
swarm-prov-upload stamps list --full --wallet <address>   # Full IDs + labels, one wallet's stamps
swarm-prov-upload stamps info <stamp_id>
swarm-prov-upload --x402 stamps extend <stamp_id> --duration-hours 48   # Paid (real USDC on the default gateway); owner only
swarm-prov-upload stamps check <stamp_id>     # Health check
swarm-prov-upload stamps pool-status          # Pool availability

# Wallet info (gateway only)
swarm-prov-upload wallet
swarm-prov-upload chequebook

# x402 payment commands (optional)
swarm-prov-upload x402 status
swarm-prov-upload x402 balance
swarm-prov-upload x402 info

# Upload with free tier (rate-limited, no wallet needed)
swarm-prov-upload --free upload --file /path/to/data.txt

# Upload with x402 enabled, on the staging gateway (test USDC: the network follows the gateway)
swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 upload --file /path/to/data.txt

# Upload with auto-pay (--max-pay is the per-payment limit for auto-pay only; keep it small:
# the default gateway charges real USDC on Base mainnet)
swarm-prov-upload --x402 --auto-pay --max-pay 0.05 upload --file /path/to/data.txt

# Notary signing (gateway only)
swarm-prov-upload notary info                           # Check notary service status
swarm-prov-upload notary status                         # Quick status check
swarm-prov-upload notary verify --file signed.json      # Verify local file signature
swarm-prov-upload upload --file data.txt --sign notary  # Upload with notary signing
swarm-prov-upload download <hash>                       # Download with signature verification (default)
swarm-prov-upload download <hash> --no-verify           # Skip signature verification
swarm-prov-upload download <hash> --require-signature   # Also fail when unsigned (--strict is an alias)
swarm-prov-upload download <hash> --notary-address 0x.. # Pin the expected notary (or NOTARY_ADDRESS)

# Chain commands (optional, requires blockchain dependencies)
swarm-prov-upload chain balance                                              # Wallet balance and chain info
swarm-prov-upload chain anchor <data_hash>                                   # Anchor a data hash (SHA-256 of the content) on-chain
swarm-prov-upload chain anchor <data_hash> --type "dataset"                  # Anchor with custom data type
swarm-prov-upload chain anchor <data_hash> --owner <address>                 # Anchor as delegate for owner
swarm-prov-upload chain anchor <data_hash> --storage-ref <swarm_ref>         # Anchor with the Swarm reference linked
swarm-prov-upload chain get <data_hash>                                      # Get on-chain provenance record
swarm-prov-upload chain get <data_hash> --follow                             # Walk transformation chain
swarm-prov-upload chain get <data_hash> --follow --depth 3                   # Limit chain walk depth (1-50, default 10)
swarm-prov-upload chain verify <data_hash>                                   # Verify hash is anchored (shows status and owner)
swarm-prov-upload chain verify <data_hash> --require-active --owner <address> # Exit 1 unless ACTIVE and owned by <address>
swarm-prov-upload chain access <data_hash>                                   # Record data access
swarm-prov-upload chain status <data_hash>                                   # Query current status
swarm-prov-upload chain status <data_hash> --set restricted                  # Set status (active|restricted|deleted)
swarm-prov-upload chain transfer <data_hash> --to <address>                  # Transfer ownership
swarm-prov-upload chain delegate <address> --authorize                       # Authorize a delegate
swarm-prov-upload chain delegate <address> --revoke                          # Revoke a delegate
swarm-prov-upload chain transform <orig> <new> --description "..."           # Record transformation
swarm-prov-upload chain transform <orig> <new> --restrict-original           # Transform + restrict original
swarm-prov-upload chain protect <orig> <new> --description "..."             # Composite: transform + restrict
swarm-prov-upload chain protect <orig> <new> --anchor-new                    # Protect with auto-anchor
swarm-prov-upload chain merge <h1> <h2> [<h3>...] <new> --description "..."  # N-to-1 merge transformation
swarm-prov-upload chain merge <h1> <h2> <new> --type "dataset"               # Merge with custom data type
swarm-prov-upload chain set-storage-ref <data_hash> <swarm_ref>              # Link a Swarm reference (set-once)
swarm-prov-upload chain lookup <swarm_ref>                                   # Look up data hash by Swarm reference
swarm-prov-upload chain wait <tx_hash> --event DataRegistered [--count N]    # Resume a receipt wait (no wallet key; exit 3 if still pending or outcome unknown)

# Collection/manifest upload (directory as Swarm manifest, gateway only)
swarm-prov-upload upload-collection /path/to/directory                       # Upload directory
swarm-prov-upload upload-collection /path/to/directory --std "PROV-STD-V1"   # With provenance standard
swarm-prov-upload upload-collection /path/to/directory --duration 168        # Custom stamp duration
swarm-prov-upload upload-collection /path/to/directory --usePool             # Use pooled stamp
swarm-prov-upload upload-collection /path/to/directory --stamp-id <id>       # Reuse existing stamp
swarm-prov-upload upload-collection /path/to/directory --json                # JSON output
swarm-prov-upload upload-collection /path/to/directory --deferred            # Deferred upload
swarm-prov-upload upload-collection /path/to/directory --redundancy 3        # Erasure coding level 0-4 (gateway default 2)
```

## Architecture

### Core workflow
The application follows a modular architecture with clear separation of concerns:

1. **CLI Layer** (`cli.py`): Typer-based command interface with commands for upload, download, stamps, wallet, health, x402
2. **Core Modules** (`core/`): Business logic split across specialized modules
   - `gateway_client.py`: Client for provenance-gateway API (default)
   - `swarm_client.py`: Client for local Bee node API
   - `x402_client.py`: Client for x402 payment handling (optional)
   - `chain_client.py`: High-level facade for on-chain operations (optional)
   - `notary_utils.py`: Notary signature verification utilities. `KNOWN_NOTARIES` holds the production and staging gateways' published notary addresses, the same as the SDK's `src/notaries.ts` (#320). A declared signer other than the expected address that is a known notary, with a matching data hash and a signature that recovers to it, gets `known_notary_message()` (the SDK's wording, datafund/swarm_provenance_SDK#269) instead of `Signer mismatch`; still invalid. Callers pass `expected_label` and `accept_hint` for their option names (`download`: `--notary-address`; `notary verify`: `--address`; the `upload --sign` check names `download`)
   - `swarm_verify.py`: Checks content against a Swarm reference from raw chunks (BMT addresses, mantaray manifest, redundancy-aware file tree); used by `download` on the local backend
   - `file_utils.py`: File I/O and encoding utilities
   - `metadata_builder.py`: Metadata construction
3. **Chain Subpackage** (`chain/`): Low-level blockchain components
   - `provider.py`: Web3 connection management with chain presets and RPC failover
   - `wallet.py`: Private key handling and transaction signing
   - `contract.py`: DataProvenance contract wrapper with build_*_tx pattern, detection of contract v2 and later (`supports_transformation_links()`)
   - `event_cache.py`: Thread-safe singleton cache for transformation event logs (the lineage fallback for contract v1)
   - `exceptions.py`: Standalone chain exception hierarchy
   - `abi/DataProvenance.json`: Embedded contract ABI (v4 layout, with `storageRef` and `TransformationLink[]`)
4. **Data Models** (`models.py`): Pydantic v2 schemas for metadata and API responses
5. **Exceptions** (`exceptions.py`): Custom exception hierarchy for unified error handling
6. **Configuration** (`config.py`): Environment-based configuration management. Importing it loads `.env`, so library code (`core/`, `chain/`) must not import it; shared constants such as `MIN_GAS_LIMIT` live in `constants.py`, which has no side effects, and `config.py` re-exports them (#226)

### Backend clients

**GatewayClient** (`core/gateway_client.py`):
- Default backend, requires no local infrastructure
- Supports all features: stamps, wallet, chequebook, data upload/download
- Uses provenance-gateway.datafund.io API
- Integrated x402 payment handling when enabled
- Owner proofs (#202, `core/owner_proof.py`): `GatewayClient.sign_owner_proof(stamp_id, private_key=None, timestamp=None)` signs EIP-191 personal_sign of `swarm-connect-owner-upload:<stamp_id lowercase>:<unix seconds>` with the x402 key (the argument, else `x402_private_key`, else `resolve_x402_private_key()`; x402 need not be enabled) and returns an `OwnerProof` (`stamp_id`, `timestamp`, `signer`, `signature` left out of `repr`, `headers()`, `is_fresh()`). `upload_data`, `upload_data_with_signing` and `upload_manifest` take it as the keyword `owner_proof`; `_send_owner_proof_upload` then sends one POST with `X-Payment-Mode: free`, `X-Owner-Timestamp` and `X-Owner-Signature`, `allow_redirects=False`, and never through `_make_paid_request`: a 402 raises `PaymentRequiredError(free_tier_used=True)` with no payment signed, and a 3xx is an error. It raises `OwnerProofError` before sending for a proof of another stamp, a proof outside the gateway's 300 s window less `OWNER_PROOF_REUSE_MARGIN_SECONDS` (15 s), or a plain-http gateway that is not loopback (`is_insecure_gateway_url`). For a plain-http loopback gateway, it sends through a `requests.Session` with `trust_env=False`, so `HTTP_PROXY` cannot receive the cleartext proof; https keeps the environment. The gateway (swarm_connect `verify_owner_proof`) checks the proof only when the payer alone does not grant access, accepts each proof once, and spends it only when Bee stores the upload, so a caller may retry a refused upload with the same `OwnerProof` while `is_fresh()`. The CLI's `--owner-proof` (upload, upload-collection; needs `--stamp-id`) checks the key with `GatewayClient.owner_proof_signer()` (finds and validates it, signs nothing) before the first request, so no key or a bad key exits with `configuration_error` (`missing_dependencies` without eth-account) and sends nothing, then signs a new proof per command just before the upload, after the stamp check; `_report_owner_access_error` reports 401 `OWNER_PROOF_INVALID` (clock hint with the offset from the `Date` header for "stale or in the future"; "run again" for used, in-use or restarted proofs; otherwise the proof headers did not arrive intact, for example through a proxy, since a wrong key gives a valid signature and 403) and 403 `STAMP_OWNERSHIP_DENIED` by swarm_connect's `check_access` reason in `gateway_message` ("stamp owned by": names the signer, or without a proof on an unpaid upload suggests `--owner-proof`; "gateway pool": take one with `--usePool`; "not registered": expired or bought elsewhere; other text: names the signer with a proof, else no hint), with `--json` as `upload_failed` plus `step`, `code`, `status` and `hint`; the generic `upload-collection` upload error adds `status` from any requests `HTTPError` with a response and `code` from a `GatewayHTTPError` that has one (`_gateway_error_fields`)

**SwarmClient** (`core/swarm_client.py`):
- For local Bee node communication
- Subset of features (no stamp list, no extend, no wallet)
- Used with `--backend local`

**X402Client** (`core/x402_client.py`):
- Optional client for x402 payment handling
- Lazy-loads eth-account and web3 dependencies
- Handles HTTP 402 Payment Required responses
- EIP-712 message signing for USDC payments on Base chain
- Supports Base Sepolia (testnet) and Base (mainnet)
- Pays x402 v1 (`X-PAYMENT`) or x402 v2 (`PAYMENT-SIGNATURE`), by the `protocol` setting (`X402_PROTOCOL`, `--x402-protocol`; #249). Each `X402PaymentOption` knows the version of the 402 it came from (`option.x402_version`, a private attribute set by `X402PaymentRequirements`), so `sign_payment()` builds the matching envelope and `payment_header_name(option)` names the header. A retry signs the same option, so it keeps the version. The v2 payload is `{x402Version: 2, payload, accepted, resource}`: `accepted` repeats the offer's scheme, network, asset, amount, payTo, maxTimeoutSeconds and extra (`v2_accepted()`; the gateway compares them exactly), `resource` is the 402's top-level resource, and the JSON is compact. Its EIP-712 domain takes name and version from the offer's `extra`, chainId from the network and verifyingContract from the asset (`_eip712_domain()`); `_check_advertised_domain()`, `refusal_reason()` (for v2 also a required asset and positive maxTimeoutSeconds) and `validate_domain()` make that the pinned, on-chain-checked domain. A `PAYMENT-SIGNATURE` over 8192 characters is not sent

**ChainClient** (`core/chain_client.py`):
- High-level facade for on-chain provenance operations
- Wraps ChainProvider + ChainWallet + DataProvenanceContract
- Write methods: `anchor()`, `anchor_for()`, `batch_anchor()`, `transform()`, `merge_transform()`, `access()`, `batch_access()`, `set_status()`, `transfer_ownership()`, `set_delegate()`, `set_storage_ref()`
- Read methods: `get()`, `verify()`, `get_provenance_chain()`, `get_by_storage_ref()`, `balance()`, `health_check()`
- `get_provenance_chain()` fails closed: any read error during the walk raises `ChainConnectionError` (transport), `ChainConfigurationError` (a JSON-RPC error answer; no fallback, #168) or `ChainError` naming the node and depth, never a partial list. `max_depth` is 0 to 50 (default 10); each expanded record has `parents`, and records at the limit have `parents=None` (#170). The walk follows links both ways, so `chain get --follow` labels records with `_chain_lineage()` (relation to the queried hash, from the read edges) rather than by position, and `--json` has `count` (`depth` is a deprecated alias). `get_parents()` reads one record's parents (None on a v1 contract); `chain get --json` uses it and leaves `parents` null with a stderr warning when it fails (#316)
- Lazy-loads web3 and eth-account via `blockchain` optional dependency group
- Targets DataProvenance v4 contract on Base Sepolia (`0x3945aDfd5Df9ab2F5cB4Ca0eb3D4384CC3650322`). The contract repository names its four Base Sepolia deployments v1 to v4 in deployment order; use those names in docs. v1 (`0x9a3c6F47B69211F05891CCb7aD33596290b9fE64`) has only `recordTransformation` of the lineage functions and keeps each link only in the `DataTransformed` event; v2 (`0xD4a724CD7f5C4458cD2d884C2af6f011aC3Af80a`), v3 (`0xb309dDe00819668ac74075813108659d4332D2cC`) and v4 have all five. The table is in docs/chain-setup.md › Contract versions. In code, "v2" and `_supports_v2` mean "has `getTransformationLinks`", which is contract v2 and later. `get_data_record()` decodes only on v3 and v4: on v2 the v4 ABI decode error is raised, and on v1 the `dataRecords()` fallback fails because the bundled ABI declares 6 outputs and v1 returns 5 (#281). Do not document v1 or v2 record reads or walks as working
- Contract version detection: state-based traversal on contract v2 and later, event cache fallback on v1. `supports_transformation_links()` caches v1 only on a revert (`ContractLogicError`) or an empty result (`BadFunctionCallOutput`) while `eth_getCode` shows code at the address; with no code it raises `ContractCodeNotFoundError` (a `ChainConfigurationError` that `_is_transport_failure` counts, so the fallbacks are tried, since the RPC may not be synced). The pre-send `_check_contract_code()` does the same: an RPC with no code raises `ContractCodeNotFoundError` inside its fallback loop, and only when no RPC is left is it reported as "No contract code at ... wrong contract address or chain. Nothing was sent." The check runs before the send, so no write is repeated. `_build_tx()` and `transform()` (before its probe) call `_check_contract_code()` first, so the switch happens before the build and the whole write runs on one endpoint. The check is cached per endpoint (`_contract_code_checked_url`): `_build_tx()`'s fallback loop and `_send_transaction()`'s `prepare()` run it again after a switch, so a fallback without the code is never signed on. It never runs after the send. Before any RPC call, `_validate_build()` runs the build method with `validate_only=True` (every `build_*_tx` takes it), so bad input is a `ChainValidationError` first; `anchor()`, `anchor_for()` and `transform()` call it before their own code check. Address arguments go through `DataProvenanceContract._validate_address()` (40 hex digits, then `to_checksum_address`, offline), and `build_*_tx` returns `Optional[dict]` (None with `validate_only`). Each operation of `transform()`'s duplicate check (probe, links read, per-node query, event-cache scan) calls `_check_contract_code()` first, and `get_provenance_chain()` calls `_check_read_contract_code()` (same per-endpoint cache, no chain ID read, raw RPC errors left to the read loop) before its reads, so no answer or cache scan from an endpoint without the code is used. `_duplicate_check_error` maps only a ChainConnectionError or a non-ChainError transport failure to ChainConnectionError and returns other ChainErrors unchanged. Any other probe error is raised and not cached; `get_provenance_chain()` wraps one that is neither an RPC failure nor a ChainError as `ChainError`, and `get_provenance_chain()` and `transform()` run the probe through the fallbacks (#230)
- v1 lineage: the event cache (`chain/event_cache.py`) scans DataTransformed and DataMerged from the deploy block and changes its maps and scan marker only after both scans succeed; a failed scan fails the walk (#230, #231). Without a deploy block, per-node queries scan the last `EVENT_LOOKBACK_BLOCKS` (50,000) blocks; on a longer chain `get_provenance_chain()` raises `ChainConfigurationError` naming `CHAIN_DEPLOY_BLOCK` instead of returning a possibly incomplete lineage (#231). `transform()` runs its v1 duplicate check with the per-node query (`get_transformations_from(original, to_block=latest)`) when no deploy block is known and the chain has at most 50,000 blocks, and logs a warning when it skips the check on a longer chain. The per-node path reads no DataMerged: the `DataMerged` event, `recordMergeTransformation` and `getTransformationLinks` arrived together in ConsentsBasedDataProvenance commit 0a33499, so a contract without `getTransformationLinks` emits none. The CLI's `get_all_merge_events` followed in this repository's #90. The cache adds a scan's edges only after every event decodes. The event cache registry is keyed by (chain, contract, deploy block). The per-node queries scan up to the block that the completeness check read (`to_block`)
- Duplicate transformation pre-checks to avoid wasting gas
- RPC failover via `rpc_fallbacks` (#168): `_with_fallback()` runs an operation again on the next fallback after a transport failure (`_is_transport_failure`: connection error, timeout, an answer that is not JSON-RPC; not a JSON-RPC error answer, a revert, a receipt timeout or a chain ID mismatch). Only the outermost call runs the loop (`ChainProvider._fallback_active`), and every step of one public call shares one tried set (`ChainProvider._fallback_tried`, created by the outermost `_read_method`/`_write_method`), so one call tries each endpoint once. `confirm_chain_id()` and `ChainProvider.health_check()` wrap a JSON-RPC error answer to `eth_chainId` as `ChainConnectionError`, so it falls back (nothing is sent; the fallback is chain-checked); so does `health_check()`'s `is_connected()` probe, which cannot tell a rejection apart. `ChainProvider.get_block_number()` re-raises a JSON-RPC error answer unchanged, without fallback. `transform()`'s duplicate check (contract version probe; v2 state read; v1 block number plus event-cache scan) reads through the fallbacks. If it cannot run, the write stops before signing (`_duplicate_check_error`, #230): `ChainConnectionError` when no endpoint is left, `ChainConfigurationError` for a JSON-RPC error answer, `ChainError` for anything else, all ending "Nothing was sent.". The only skip is a confirmed v1 contract with no deploy block on a chain longer than 50,000 blocks, logged as a warning. ChainProvider/ChainClient fallback state is per instance: not safe to call from several threads at once. Read methods (`@_read_method`) run whole through it; writes only for the steps before `send_raw_transaction` (chain ID and code checks, `build_*_tx`/gas estimate, nonce, gas price, balance) and for the receipt wait of the same hash. `send_raw_transaction` is never repeated: a transport failure there stays `TransactionOutcomeUnknownError`, and so does a receipt timeout after the wait moved to a fallback. `chain/provider.py` `_http_provider()` builds every HTTPProvider with web3's retry allowlist minus `eth_sendRawTransaction` (#229), and `_is_duplicate_send()` makes an "already known" / "Known transaction" / "nonce too low" answer to the send `TransactionOutcomeUnknownError` with the signed hash. A wrong chain ID never causes a fallback; `ChainProvider.health_check()` raises `ChainIdMismatchError`
- `ChainProvider._try_fallback()` checks each fallback's chain ID, then replaces the provider of the existing Web3 object (`web3.provider = ...`) instead of creating a new Web3, so `DataProvenanceContract`, which holds that object, follows the switch (#200). In tests, `_web3_per_url` models this by routing each mock Web3 to the node of its current `provider`

### Key components

**ProvenanceMetadata Model**: The central data structure containing:
- `data`: Base64-encoded original file content
- `content_hash`: SHA256 hash for integrity verification
- `stamp_id`: Swarm postage stamp identifier
- `provenance_standard`: Optional provenance standard identifier
- `encryption`: Optional encryption details

**Gateway API Models**: Response schemas for gateway endpoints:
- `StampDetails`, `StampListResponse`, `StampPurchaseResponse`
- `DataUploadResponse`, `DataDownloadResponse`
- `WalletResponse`, `ChequebookResponse`
- Fields the gateway can send as null are `Optional` here (#143): `StampDetails.usable` and `immutableFlag`, `WalletResponse.bzzBalance`, `ChequebookResponse.availableBalance` and `totalBalance`, `DataDownloadResponse.content_type`. The CLI shows them as `unknown`. Check a new field against swarm_connect `app/api/models` before making it required

**x402 Payment Models**: Schemas for x402 payment handling:
- `X402PaymentOption`: Individual payment option from 402 response. A v2 offer's `amount` is read into `maxAmountRequired`; an offer with both, and different values, is refused
- `X402PaymentRequirements`: Parsed 402 response with accepts array: the v2 `PAYMENT-REQUIRED` header or the body. `x402Version` says which shape; a v2 top-level `resource` (`X402ResourceInfo`) fills each offer's `resource`, `description` and `mimeType`
- `parse_payment_required(body, headers)` in `core/x402_client.py` reads `PAYMENT-REQUIRED` first, with a strict decoder that mirrors swarm_connect `app/x402/codec_v2.py` (8192 characters, canonical base64, JSON object without duplicate keys or NaN, depth 32, `x402Version` 2), then the body. Header failures never quote the value. The header's offers must also pass the offer-field rules of the gateway's `models_v2.py` (decimal `amount`, non-empty `scheme`/`asset`/`payTo`, CAIP-2 `network`, positive int `maxTimeoutSeconds`) or the body is used. `X402Client.payable_requirements()` is the one place that picks what is signed (#249): with `auto`, the v2 offer when the 402 has a usable `PAYMENT-REQUIRED` header (or is a v2 body), else v1; with `v1`, a dual 402 is paid from its v1 body (only when it has offers) and a v2-only 402 is refused; with `v2`, a v1-only 402 is refused. Refusals happen before any prompt or signature, with `X402VersionUnsupportedError` (`offered_version`, `protocol`; `--json` code `x402_version_unsupported`, and the CLI hint names `--x402-protocol v<offered> or auto`, followed by `paying_instead_warning(_offers_mainnet(options), x402_version=<offered>)` ("Paying with x402 v<offered> ...", so the setting is named once) and only then the `--free` and wait alternatives, so the warning never follows them; `_x402_v2_only_error` puts the same line in the message in the same order). With x402 off, the protocol hint goes into the `flag` of `paying_instead_warning()` (`--x402 --x402-protocol vN (or auto)`), after `USE_FREE_TIER` where `--free` helps (#254). `GatewayClient._approve_payment()` re-raises the refusal through `_v2_only_paid_error()` / `_x402_v2_only_error(..., refusal=...)`, which add the gateway's code, reason, reset time and `free_tier_used` and name `--free` (only where `free_tier_helps`) and the reset time in the message; `cli._report_x402_version_unsupported()` prints its `summary` (the gateway's code and reason, if any, and "Nothing was signed.") with one prefix, then the `--x402-protocol` hint with `--free` and the reset time once; `str(e)` and the `--json` message keep the full text. `GatewayClient._offered_amounts()` makes the same choice for the x402-off message, by the protocol setting (#248, #249). The decoder differs from the gateway's in both directions, without effect on payment: it refuses some headers the gateway's model accepts (`x402Version` 2.0, snake_case keys such as `x402_version` or `pay_to`, a `maxAmountRequired` that differs from `amount`), and the body is then used; it does not check the `ResourceInfo` sub-fields `serviceName`, `tags` and `iconUrl`, or that `extensions` is an object. A v2 offer's own `resource`, `description` and `mimeType` are dropped, as the gateway's model drops them (#249)
- `X402PaymentPayload`: Signed payment payload for X-PAYMENT header (x402 v1). `X402PaymentPayloadV2`: the x402 v2 payload for PAYMENT-SIGNATURE
- `X402PaymentResponse`: the payment receipt. `GatewayClient._parse_payment_response()` reads the v2 `PAYMENT-RESPONSE` first, decoded strictly by `decode_payment_response()` (the PAYMENT-REQUIRED rules, and `success` must be a JSON boolean; an unusable value counts as no receipt), then the v1 `X-PAYMENT-RESPONSE` as before

**Notary Models**: Schemas for notary signing:
- `NotaryInfoResponse`: Status and configuration from /api/v1/notary/info
- `NotaryStatusResponse`: Simplified health check from /api/v1/notary/status
- `NotarySignature`: Signature entry in a signed document

**Chain Models**: Schemas for on-chain provenance:
- `DataStatusEnum`: On-chain data status (ACTIVE, RESTRICTED, DELETED)
- `ChainProvenanceRecord`: Full on-chain provenance record (includes `storage_ref` field for Swarm storage reference)
- `AnchorResult`: Transaction result from anchoring a hash (includes optional `storage_ref`)
- `TransformResult`: Transaction result from recording a transformation
- `MergeTransformResult`: Transaction result from N-to-1 merge transformation
- `AccessResult`: Transaction result from recording data access
- `ChainWalletInfo`: Wallet balance and chain configuration info
- `SignedDocumentResponse`: Response from upload with sign=notary

**Collection Models**: Schemas for collection/manifest uploads:
- `ManifestUploadTiming`: Optional timing breakdown from manifest upload, with the gateway's float millisecond fields (`file_read_ms`, `bee_upload_ms`, `total_ms`, `tar_*`, ...)
- `ManifestUploadResponse`: Response with reference, file_count, timing
- `CollectionFileInfo`: Per-file info (path, size, content_hash)
- `CollectionProvenanceMetadata`: Full provenance metadata for a collection upload

**Upload Process**:
1. File reading and SHA256 hashing (`file_utils.py`)
2. Postage stamp purchasing and validation (via selected backend client)
3. Metadata wrapping (`metadata_builder.py`)
4. Upload to Swarm network (via selected backend client)

**Collection Upload Process** (gateway only):
1. Directory scanning and per-file SHA-256 hashing (`file_utils.py`)
2. TAR archive creation (uncompressed, `file_utils.py`)
3. Postage stamp acquisition (purchase, pool, or existing)
4. Upload TAR as Swarm manifest via `gateway_client.upload_manifest()`
5. Files accessible at `bzz/<reference>/path/to/file`

**Download Process**:
1. Metadata retrieval from Swarm (via selected backend client)
2. Data extraction and Base64 decoding (`file_utils.py`)
3. SHA256 integrity verification
4. File output with metadata preservation

### Error handling strategy
The codebase implements comprehensive error handling:
- HTTP request failures with detailed error messages
- Postage stamp validation with retry logic
- File I/O error handling with clear user feedback
- JSON parsing errors with context
- `--json` (#211, #241): stdout carries exactly one JSON document. Commands with `--json` run in `_json_mode` (the `_chain_command` wrapper, `@_upload_collection_command` for `upload-collection`), which sends everything printed to stdout to stderr; print the document with `_echo_json`, not `typer.echo`. In an error branch, call `_json_error(code, message, **extra)` before the text error: it prints the error document only with `--json`, and only if no document was printed yet. `_JsonErrorsGroup` does the same for the global option checks in `main()`, for usage errors, other click errors, Ctrl+C and Abort, only when the command named on the command line has a `--json` option and it is set
- Paid requests: once `X-PAYMENT` has been sent, `GatewayClient._make_paid_request` reports a timeout, dropped connection, Ctrl-C or 5xx as `PaymentOutcomeUnknownError`, not a plain `ConnectionError`; `PaymentSettledNotDeliveredError` / `StampPurchasePendingError` when the gateway confirms it collected the payment, and `PaymentResultUnreadableError` (a subclass, raised by `_reading_paid_result`) when a paid 2xx body cannot be parsed; the CLI reports that one as "most likely succeeded" with a `check` command (#216). `_charged_by_this_operation` decides what counts toward "Payments sent" and `x402_on_payment_sent`: not a 402, not a 4xx without `X-Payment-Status: settled_not_delivered` or DELIVERY_FAILED_AFTER_PAYMENT, and not a 5xx that `_says_not_charged` (#215). A paid pool acquire answered 2xx with `success: false` raises `PaymentSettledNotDeliveredError`, not `PoolAcquisitionError`, because the gateway settles every paid 2xx (#209). They carry payer, nonce, amount, pay-to, `valid_before` and transaction; the CLI prints them via `_report_payment_outcome`. Ordinary errors remain for a `ConnectTimeout` (never connected, so never sent), a 4xx the gateway refused before settling, and the 5xx answers the gateway sends before it settles (`_says_not_charged`: `PURCHASE_CAPACITY`, `GATEWAY_DAILY_SPEND_CEILING`, `SPEND_BUDGET_UNAVAILABLE`, `POOL_ALLOWANCE_UNAVAILABLE`, the Bee-price-not-reported and price-calculation 503 texts, the facilitator-verification 502 text, and "You were not charged."). Only answers the gateway sends exclusively before settlement belong in that list: its generic 5xx texts (Bee unavailable, invalid Swarm API response, unexpected error, upload 502/500) are also sent after settlement, and only the settled_not_delivered header tells them apart, so a header-less one stays possibly charged. Paid calls use `GatewayClient.PAID_REQUEST_TIMEOUT` ((10, 240) s connect/read). `_make_paid_request` sends every request with `allow_redirects=False` (#265): a 3xx to the first, unsigned request raises `requests.exceptions.HTTPError` ("no payment was signed"), and a 3xx to any signed request, the Idempotency-Key retries included, raises `PaymentOutcomeUnknownError` with `status_code`, since the signed header reached the configured gateway. The first request is not followed either because a redirected first request let the other host answer with a 402 naming its own `payTo`, which the client signed. `_redirect_note` shows the `Location` only through `redact_url`. Plain GETs (download, stamps list and info, notary info) still follow redirects
- Idempotency-Key (#124): `_make_paid_request` sends one key per paid operation (the CLI passes one per command, `--idempotency-key` to reuse a failed run's) resending the same authorization after IN_PROGRESS / UNAVAILABLE (the gateway releases it) and signing a new one (no new prompt, at most `MAX_SIGNATURES_PER_OPERATION`) only after an attempt with no answer. While such an attempt is outstanding, any answer other than an IDEMPOTENCY_* code or a success is reported as an unknown outcome naming it. It retries only `IDEMPOTENCY_KEY_IN_PROGRESS` / `IDEMPOTENCY_UNAVAILABLE`, and a timeout only once the gateway has answered with such a code; `_raise_for_idempotency_answer` maps SETTLEMENT_UNKNOWN / SETTLED_PENDING / DELIVERED_NOT_STORED / REUSED / INVALID to exceptions. `PaymentDeliveredNotStoredError` is a success: the CLI exits 0 when it is the command's last step; `upload-collection --json` then still prints its JSON document, with `swarm_reference: null`, `status: "delivered_not_stored"`, `transaction`, `payer` and `idempotency_key` (#153)
- Gateway error responses (#139): every non-2xx answer that no special case handles goes through `GatewayClient._raise_for_gateway_error`, which raises `GatewayHTTPError` (a `requests.exceptions.HTTPError` that keeps `.response`, with `code`, `gateway_message` and `retry_after`). The public methods wrap it in `ConnectionError`, `PoolAcquisitionError` or similar, so callers reach it as `e.__cause__`. It reads `code`/`message` from the top level of the body (swarm_connect #381), then from `detail` (dict, string, or a 422 field list, at most 3 fields then "and N more"), drops a placeholder `HTTP_<status>` code and adds the Retry-After header. Example as the CLI prints it: `Failed to upload data: HTTP 403 STAMP_OWNERSHIP_DENIED: <message>`. A body with nothing readable raises requests' own HTTPError unchanged. The URL is left out of the text; `--verbose` prints it. Messages are cut at `_GATEWAY_MESSAGE_LIMIT` (500) characters. With x402 off, a 402 that has a real code, or that answers a `--free` request, raises `PaymentRequiredError` with `code`, `gateway_message`, `resets_at`, `free_tier_used` and `offers_mainnet` (an offer is on Base mainnet); `free_tier_helps` decides whether the CLI suggests `--free`. When it does not help, `free_tier_alternatives()` lists what does (wait for `resets_at`, buy without `--usePool` for a `DAILY_STAMP_ALLOWANCE_*` code, with `--free` when `free_tier_used` is False, the staging gateway unless the gateway URL has its hostname). In every error hint (`_approve_payment` with x402 off, `_report_payment_required`, `_report_owner_proof_payment_required` (one line; `offers_mainnet` is set by `_send_owner_proof_upload` from the body's offers and the v2 `PAYMENT-REQUIRED` header), `_extend_ownership_hint()` for a 403 `STAMP_OWNERSHIP_DENIED` to `stamps extend`, which branches on swarm_connect's `check_access` reason in `gateway_message`, ignoring case: "stamp owned by" with `--free` says to run again with `--x402` instead of `--free` when x402 is off, or only without `--free` when it is on; "gateway pool" says to take a stamp with `upload --usePool`; "not registered" says this gateway cannot extend it (bought outside this gateway, or the ownership records were reset: extend_stamp answers 404 before the ownership check for a batch its Bee node does not list); other text gets no hint. The check runs before settlement, so only the owned case can be solved by a paid rerun), `--x402` is named only together with `paying_instead_warning()` (in `_extend_ownership_hint()`, the line "Run it again with --x402 instead of --free." is followed by it), the real-money warning, with the mainnet wording when `offers_mainnet`; where `--free` can help, `USE_FREE_TIER` comes first (#254). The 429 form of a spent pool allowance (a `GatewayHTTPError` with status 429 and a `DAILY_STAMP_ALLOWANCE_*` code, the cause of the `PoolAcquisitionError`) is read by `_allowance_refusal()` in cli.py: `upload` and `upload-collection` print the same alternatives, and the `upload_failed` document gets `code` and `resets_at` (top level or `detail`, cleaned).
- Upload answers (#143): `upload_data`, `upload_data_with_signing` and `upload_manifest` read the reference through `GatewayClient._require_reference`. A 2xx without a reference (missing, empty or whitespace) raises `ConnectionError`, or `PaymentSettledNotDeliveredError` when a payment was sent. A 2xx whose `X-PAYMENT-RESPONSE` receipt says `success: false` raises `PaymentOutcomeUnknownError`: the gateway sends the receipt only after a successful settlement. `PaymentTransactionFailedError` is no longer raised. Notary 400s (`NOTARY_NOT_ENABLED`, `NOTARY_NOT_CONFIGURED`, `INVALID_DOCUMENT_FORMAT`, `INVALID_SIGN_OPTION`) are read through `_gateway_error`, so every body shape gives text
- Receipt waits (#167): `_send_transaction()` and `ChainClient.wait_for_transaction()` share `_await_receipt()` (wait through `_with_fallback`, status check, event count via `_check_receipt()`). A web3 `TimeExhausted` without a fallback switch goes to `_receipt_after_timeout()`: `get_transaction_count(sender, "latest")` above the tx nonce plus a second `get_transaction_receipt` that finds nothing is `TransactionReplacedError` (a `TransactionUnconfirmedError`, exit 1); a receipt found then continues the normal checks; anything else, including a failed nonce check, is `ReceiptTimeoutError` (a `TransactionOutcomeUnknownError`). A timeout after a switch stays `TransactionOutcomeUnknownError`, without the nonce check. Any other error of the wait that is not a transport failure (a JSON-RPC error answer, anything unexpected) is `TransactionOutcomeUnknownError` with the hash (#228), for writes and for `wait_for_transaction()`; a transport failure with no RPC left is raised unchanged, for `_send_transaction()` (outcome unknown, #181) or `_read_method` (`ChainConnectionError`) to map. `wait_for_transaction()` reads sender and nonce with `get_transaction` after a timeout, and raises `TransactionNotFoundError` when the RPC does not know the hash. The CLI exits 3 (`EXIT_PENDING`, `_unconfirmed_exit_code()`) for every `TransactionOutcomeUnknownError`, also in composite commands, and 1 otherwise; `_wait_command()` builds the `chain wait` resume command
- Chain pre-flight balance check: `_send_transaction()` estimates gas cost and raises `InsufficientFundsError` with actionable guidance (wallet address, balance, estimated cost, faucet/bridge URL) before broadcasting
- Chain errors to library callers (#187): every public `ChainClient` method has a `_read_method` or `_write_method` decorator. Both run `redact_exception_chain()` (`chain/exceptions.py`) on a `ChainError` they raise, which replaces each raw exception in `__cause__` / `__context__` with a `RedactedException` copy (redacted text, `original_type`, the original traceback). `_read_method` also turns a raw RPC failure into `ChainConnectionError` (transport, timeout, non-JSON answer) or `ChainConfigurationError` ("The RPC rejected the request: ...", a JSON-RPC error answer), raised from the original, so the redacted original stays in `__cause__`. With `-v`, the read commands, `chain anchor` and `chain protect` (verify and anchor steps) print the redacted traceback of such an error (`_print_chain_traceback` in `cli.py`). `_write_method` does not map raw exceptions: the write path classifies its own errors in `_build_tx`, `_send_transaction` and `_check_contract_code`. A raw exception that either decorator passes through (for example `ContractLogicError`, `ContractCustomError` or `BadFunctionCallOutput` from a contract read) keeps its type and identity; `_redact_in_place()` redacts its `args`, `message`, `data` and `user_message`, and its chain is redacted (#234)

### Configuration management
Uses python-dotenv for environment configuration. `config.py` loads `find_dotenv(usecwd=True)`: the `.env` of the working directory, else the nearest one in a parent directory; never the install directory (#141). It also records `DOTENV_PATH` and `DOTENV_PAYMENT_SETTINGS` (the names in `PAYMENT_SETTING_NAMES`, plus the variable that `X402_PRIVATE_KEY_ENV` or `CHAIN_WALLET_KEY_ENV` names if it is a valid, non-key-shaped name, that the `.env` supplied and the environment did not already set); the `main` callback prints the path and those names, never their values, on stderr, so the notice also appears before a subcommand's `--help`. `tests/conftest.py` clears both for every test so the notice does not mix into `CliRunner` output; `tests/test_settings_source_notice.py` checks the real notice in a subprocess.

**Backend Selection**:
- `PROVENANCE_BACKEND`: `gateway` (default) or `local`
- `PROVENANCE_GATEWAY_URL`: Gateway URL (default: https://provenance-gateway.datafund.io)
- `BEE_GATEWAY_URL`: Local Bee URL (default: http://localhost:1633)

**Stamp Defaults**:
- `DEFAULT_POSTAGE_DEPTH`: Stamp depth parameter (default: 17)
- `DEFAULT_POSTAGE_DURATION_HOURS`: Stamp validity in hours (gateway only, default: 25)
- `DEFAULT_POSTAGE_AMOUNT`: Legacy PLUR amount for local backend (default: 1000000000)

**Free Tier Mode**:
- `FREE_TIER`: Use gateway free tier with `X-Payment-Mode: free` header (default: false, rate-limited to 3 req/min)

**x402 Payment Configuration**:
- `X402_ENABLED`: Enable x402 payment support (default: false)
- `X402_PRIVATE_KEY`: Wallet private key for signing payments
- `X402_PRIVATE_KEY_ENV`: Name of the variable holding the key (default `X402_PRIVATE_KEY`). Signer and `x402 status`/`balance` share `resolve_x402_private_key()`: a custom name is read alone, otherwise `X402_PRIVATE_KEY` then legacy `SWARM_X402_PRIVATE_KEY`. A value that is not a valid variable name (or contains a run of 32+ hex digits anywhere) resolves no key and is never printed; names are printed only through `printable_key_env_name()`
- `X402_RPC_URL`: RPC for the USDC balance and EIP-712 domain checks (optional; `X402Client(rpc_url=...)` wins, else the network preset). Registered for redaction
- `X402_NETWORK`: `base-sepolia` (test USDC, the staging gateway `https://provenance-gateway.dev.datafund.io`) or `base` (Base mainnet: the default production gateway charges real USDC there). Unset or blank, the network follows the gateway (`gateway_default_network()` in `core/x402_client.py`, compares the hostname only): `base` for the production gateway, `base-sepolia` for staging and any other URL. `--x402-network` beats `X402_NETWORK`, which beats the gateway default; in the library, `GatewayClient(x402_network=None)` follows its `base_url`. The CLI keeps the explicit value in `_x402_config["network"]` (None when unset) and resolves it with `_x402_network()`, which `x402 status` shows with its source. The CAIP-2 ids `eip155:84532` and `eip155:8453` are accepted too (`normalize_network()` in `core/x402_client.py`); a payment option named either way matches, and the signed payload repeats the option's own name
- `X402_AUTO_PAY`: Enable auto-pay without prompts (default: false; `--no-auto-pay` overrides it per command)
- `X402_MAX_AUTO_PAY_USD`: Maximum auto-pay amount per payment, used only with auto-pay (default: 1.00; without auto-pay every payment is prompted). On Base mainnet, auto-pay is refused before signing (also with a prompt callback) unless a limit above 0 was set explicitly: `--max-pay`, a non-blank `X402_MAX_AUTO_PAY_USD` (`config.X402_MAX_AUTO_PAY_USD_SET`), or `GatewayClient(x402_max_auto_pay_usd=...)`; the built-in 1.00 does not count. The CLI passes the limit to `GatewayClient` only when it was set. A hard cap: above it the CLI prompts (default No) and library use without a callback refuses before signing. Compared exactly as the decimal value written (`parse_auto_pay_limit()` in `core/gateway_client.py`), so 0.30 allows a payment of 0.30 USDC. `config.X402_MAX_AUTO_PAY_USD` and `--max-pay` are kept as strings (no float round-trip). A value that is not a finite number of 0 or more (`abc`, `nan`, `inf`, `-1`), or is not written in plain ASCII digits (`0_30`), is rejected: `GatewayClient` raises `ValueError`; the CLI exits 1 for `--max-pay` in `main()`, and for the variable in `_get_gateway_client_with_x402()`, so `x402 status` (which warns) and `--help` still work
- `X402_PROTOCOL`: Which x402 version pays (#249): `auto` (default; v2 when the 402 offers it, else v1), `v1` or `v2`. `--x402-protocol` overrides it; `X402Client(protocol=...)` and `GatewayClient(x402_protocol=...)` in the library. Kept as written in `config.py`; an invalid value makes a paying command exit 1 (`_x402_protocol_or_exit()`), `X402Client` raise `X402ConfigurationError`, and `x402 status` warn. `x402 status` also shows the versions the gateway accepts, from `x402.versions` of its health check (`GatewayClient.get_x402_versions()`, through `cli._gateway_x402_versions`, which `tests/conftest.py` stubs so no test calls a gateway). A retry with an `--idempotency-key` whose first request was paid with the other version gets 409 `IDEMPOTENCY_KEY_VERSION_MISMATCH`: `IdempotencyKeyError` with the cleaned gateway message and a `--x402-protocol` hint
- `X402_EXPECTED_PAY_TO`: Only sign payments to this address (optional). Independently of it, `X402Client.refusal_reason()` refuses non-`exact` schemes, a non-USDC `asset` and malformed amounts or recipients before signing

**Chain / Blockchain Configuration**:
- `CHAIN_NAME`: `base-sepolia` (testnet, default), `base` (mainnet), or `localhost` (local development node; takes the chain ID the node reports)
- `CHAIN_RPC_URL`: Custom RPC URL (optional, overrides preset). With `base`/`base-sepolia` its chain ID must match the preset; use `CHAIN_NAME=localhost` for a local node
- `CHAIN_RPC_URLS`: Comma-separated fallback RPC URLs (optional, replaces the preset fallbacks)
- `CHAIN_CONTRACT`: Custom contract address (optional, overrides preset)
- `CHAIN_DEPLOY_BLOCK`: Block the contract was deployed in (optional, a non-negative integer; `ChainProvider`/`ChainClient` argument `deploy_block`). Event scans start there. The preset deploy block applies only to the preset's own contract: with a custom `CHAIN_CONTRACT` the deploy block is unknown unless this is set (#231). Also turns on `transform()`'s duplicate check on a v1 contract on a chain longer than 50,000 blocks, where the per-node query cannot reach block 0. The preset public RPCs reject scans below block 52,500,000, so on them a v1 scan fails (#281); do not document it as working. The value must not be later than the block the contract was deployed in: events before it are not read. On the first scan, a deploy block above the chain head raises `ChainConfigurationError` (`TransformationEventCache.get_maps`). Checked when a chain client is built (`ChainConfigurationError`)
- `CHAIN_EXPLORER_URL`: Custom block explorer URL (optional, overrides preset)
- `CHAIN_GAS_LIMIT`: Explicit gas limit (optional, skips RPC estimation, so a transaction that would revert is still sent and costs gas). At least `MIN_GAS_LIMIT` (21000, in `constants.py`, re-exported by `config.py`), the same lower bound as `--gas` on every chain write command. A value that is not ASCII digits (after stripping whitespace) of at least 21000 leaves `config.CHAIN_GAS_LIMIT` at `None` and sets `config.CHAIN_GAS_LIMIT_ERROR`; `_check_gas_limit_setting()` in `_get_chain_client(require_wallet=True)` exits 1 with that error (JSON `invalid_gas_limit` with `--json`) only for a command that has `--gas` and was run without it, so reads, `chain balance` and `--gas` still work (#226). `ChainClient(gas_limit=...)` raises `ChainConfigurationError` for a value that is not an `int` (a `bool` included) of at least 21000
- `PROVENANCE_WALLET_KEY`: Wallet private key for signing transactions. Only chain writes and `chain balance` need it; `_get_chain_client(require_wallet=True)` loads it up front for those commands, and read-only commands use a client that reads the key on first use (#140). The chain configuration hint names the key variable (`CHAIN_WALLET_KEY_ENV`) only for those commands (#219). A `ChainIdMismatchError` or a `DeployBlockError` (bad `CHAIN_DEPLOY_BLOCK`, or a deploy block later than the chain head) gets no hint: its message carries its own advice

## Testing approach

The test suite has two layers:

### Unit tests (mocked)
- `test_cli.py`: CLI command tests with mocked backends
- `test_gateway_client.py`: GatewayClient tests with mocked HTTP
- `test_file_utils.py`: TAR creation and directory hashing tests
- `test_notary_utils.py`: Notary signature verification tests with mocked crypto
- `test_x402_client.py`: X402Client tests with mocked eth-account/web3, plus real signing with test keys derived in the tests (the x402 v2 golden payload, #249)
- `test_x402_live_check.py`: the safety rules of `scripts/x402_live_check.py`, with the gateway client stubbed. The script itself pays one x402 v2 and one v1 request on the staging gateway from a test wallet whose key is in a file; it is run by hand, never in the test suite
- `test_chain_client.py`: ChainClient tests with mocked web3/eth-account
- Network calls mocked via `requests-mock`
- File I/O operations mocked with `pytest-mock`
- Do not require live services

### Integration tests (real backends)
- `test_integration.py`: Tests against real services
- Auto-skip when backends unavailable
- Markers: `@pytest.mark.integration`, `@pytest.mark.local_bee`, `@pytest.mark.gateway`, `@pytest.mark.blockchain`
- Require: Local Bee at `localhost:1633` and/or a gateway
- Gateway selection (`tests/live_gateway.py`, used by `test_integration.py` and the live demos in `test_examples.py`): `INTEGRATION_GATEWAY_URL`, else `PROVENANCE_GATEWAY_URL`, else the staging gateway `https://provenance-gateway.dev.datafund.io`. Empty values count as unset. The live demos pass the selected URL to the CLI they run in `PROVENANCE_GATEWAY_URL`
- While `test_integration.py` or `test_examples.py` runs, a module-scoped autouse fixture sets `PROVENANCE_GATEWAY_URL` in `os.environ`, `config.GATEWAY_URL` and the in-process CLI's `_backend_config["gateway_url"]` to the selected URL, or to the unroutable `http://127.0.0.1:9` when production is refused, and restores the old values afterwards. A `GatewayClient()` with the default URL, a subprocess that inherits the environment and a `CliRunner` call therefore never use the production default. `test_live_gateway.py` also checks that the two modules do not use `GatewayClient.DEFAULT_URL` or `GATEWAY_DEFAULT_URL`, and do not build a subprocess environment from scratch (`env={...}` or `env=dict(...)`)
- A production gateway URL (host `provenance-gateway.datafund.io`) is refused unless `ALLOW_PRODUCTION_TESTS=1` is set: the gateway tests and live demos skip with a message that says so, and nothing is sent to that gateway. These tests buy stamps and upload data
- `test_live_gateway.py` unit-tests this selection with HTTP stubbed; it runs in the normal unit test run
- CI does not run these tests: CI runs only the unit tests. The live checks against the gateway run nightly in `datafund/provenance-smasher`, a private repository. Run `pytest -rs` to see the skip reasons, including the production refusal (#358)
- Blockchain: Local Hardhat at `localhost:8545` with DataProvenance deployed, or Base Sepolia with funded wallet

## Development guidelines

### Documentation requirements
When adding features or making implementation changes:
- Update README.md with new CLI options or usage patterns
- Add docstrings to new functions and classes following existing patterns
- Update CLI help text for new commands or options (Typer automatically generates help from docstrings)
- Document configuration changes in both README.md and inline comments
- Include example usage for new features
- Update this CLAUDE.md file if architectural changes are made
- A new user-facing feature also updates the docs hub README ([datafund/provenance](https://github.com/datafund/provenance)) and the dataprovenance.app docs page (`src/pages/docs.astro` in [datafund/dataprovenance-app](https://github.com/datafund/dataprovenance-app))
- Ensure Pydantic model docstrings are updated as they contribute to auto-generated schema documentation
- Update function docstrings as they may be used for API documentation generation
- **IMPORTANT**: Update the architecture diagram section in README.md whenever changes are made that affect the system architecture, data flow, features, or technology stack

### Dependencies
- **Typer**: CLI framework with Click backend
- **Pydantic v2**: Data validation and serialization
- **Requests**: HTTP client for Bee gateway communication
- **Python-dotenv**: Environment configuration management

### Code patterns
- Type hints throughout the codebase
- Pydantic models for data validation
- Comprehensive logging with verbose mode support
- Modular design with single responsibility principle
- Error handling with user-friendly messages

### File structure importance
The `core/` directory contains the business logic modules that should be modified when extending functionality. The CLI layer should remain focused on command interface and delegate to core modules.

## PLUR domain scoping

When calling `plur_learn`, always set:
- `domain`: `provenance.cli`
- `scope`: `project:swarm-provenance-cli`

This ensures engrams are tagged for retrieval in the right context across the global store.

## PLUR memory

You have persistent memory via PLUR. Corrections, preferences, and conventions persist across sessions as engrams.

> **PLUR is its own MCP server.** The tools below come from the `plur` MCP server registered by `plur init` — `plur_session_start`, `plur_learn`, `plur_recall_hybrid`, `plur_feedback`, `plur_session_end`. If you do not see these exact tool names, **PLUR is not connected**: stop and run `plur doctor` to diagnose. Do **not** substitute tools from other MCP servers (for example, `datacore_*`) — those belong to a different system and will not persist anything for PLUR.

### Session workflow

1. **Start**: Call `plur_session_start` with task description — injects relevant engrams
2. **Learn**: When corrected or discovering something new, call `plur_learn` immediately
3. **Recall**: Before answering factual questions, call `plur_recall_hybrid` — check memory first
4. **Feedback**: Rate injected engrams with `plur_feedback` (positive/negative) — trains relevance
5. **End**: Call `plur_session_end` with summary + engram_suggestions

Do not ask permission to use these tools — they are your memory system.

### When to check memory

Before reaching for web search, file reads, or guessing — apply this priority:
1. Is the answer already in engrams? → `plur_recall_hybrid`
2. Is the answer in the local filesystem? → Read/Grep/Glob
3. Is the answer derivable from context already loaded? → Just answer
4. Only if 1-3 fail → Use external tools

| Domain | When to recall |
|--------|----------------|
| Decisions | Past design choices, architecture rationale |
| Corrections | API quirks, bugs, wrong assumptions |
| Preferences | Formatting, tone, workflow, tool choices |
| Conventions | Tag formats, file routing, naming rules |
| Infrastructure | Server IPs, SSH configs, deployment targets |

### When corrected

When the user corrects you ("no, use X not Y", "that's wrong"):
1. Call `plur_learn` immediately — before continuing the task
2. Call `plur_feedback` with negative signal on the wrong engram if one was injected
3. Then continue with the corrected approach

### Verification

When recalling facts that will drive actions:
1. State the recalled fact explicitly before acting on it
2. Include the engram ID or search that produced it
3. If no engram matches, say so and verify from the filesystem
4. Never interpolate between two engrams to produce a "probably correct" composite

## Writing style

Write all communication in the style of the [Microsoft Writing Style Guide](https://learn.microsoft.com/en-us/style-guide/welcome/). This covers issues, pull requests, review and issue comments, commit messages, documentation, and user-facing CLI text such as help text and error messages. For commit messages, also see "Commit messages" under "Git workflow".

- Use plain, direct language, with one idea per sentence. State what happened and why. Don't use figurative or clever phrasing.
- Use active voice and present tense. In documentation, address the reader as "you".
- Write commit subjects in the imperative mood, in conventional-commit style, for example "fix(download): enforce notary signatures instead of reporting them".
- Use past tense when you describe earlier behavior, for example in bug reports and `CHANGELOG.md` entries.
- Use sentence-case headings, and keep paragraphs short.
- Use the exact technical terms: endpoint, flag, field, and function names as they appear in the code. Define any term the reader might not know, and use one term per concept.
- Format exact technical names as code with backticks, for example `--usePool`, `GatewayClient`, and `PROVENANCE_GATEWAY_URL`.
- Spell out an abbreviation the first time you use it. Don't use slang or filler.
- Use bulleted lists for parallel items, numbered lists for steps, and tables for comparisons.
- When you report findings, root causes, or analysis in an issue, a pull request description, or a review comment, say for each finding whether you verified it and how. If you did not verify it, call it a hypothesis.
