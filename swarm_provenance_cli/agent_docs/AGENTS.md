# AGENTS.md

## Using this package

`swarm-prov-upload` is a command-line tool that wraps a file in a provenance metadata document, uploads it to Swarm through the Datafund provenance gateway, verifies downloads (content hash and notary signature), pays for gateway requests with x402 (USDC on Base), and anchors data hashes (the SHA-256 of the content, with the Swarm reference linked) in the DataProvenance contract. Install it from PyPI with `pip install "swarm-provenance-cli[x402,blockchain]"` (published from 0.13.0), or from a release tag of this repository, v0.13.0 or later. To use it, follow the skill in [skills/swarm-provenance-cli/SKILL.md](skills/swarm-provenance-cli/SKILL.md).

The installed package also holds this file and the skill, in the `agent_docs/` directory of the package in site-packages: `AGENTS.md` and `swarm-provenance-cli-skill.md` (the skill, under another name so that `npx skills add` does not find it twice). Print the directory with `python -c "import os, swarm_provenance_cli; print(os.path.join(os.path.dirname(swarm_provenance_cli.__file__), 'agent_docs'))"`. Links in these copies are relative to this repository, so they do not open from site-packages.

**Production x402 payments are real USDC on Base mainnet** (the default gateway, `https://provenance-gateway.datafund.io`).

Safe defaults:

- Start with verification: `swarm-prov-upload download <reference> --require-signature` needs no wallet and no payment.
- Then use the free tier with `--free --no-x402`, or the staging gateway (`--gateway-url https://provenance-gateway.dev.datafund.io`, test USDC on Base Sepolia). `--free` alone only sends the `X-Payment-Mode: free` header: the CLI reads `X402_ENABLED` and `X402_AUTO_PAY` from the environment and from a `.env` file, so the free tier is spend-free only with `--no-x402`.
- Never spend (an x402 payment, a stamp purchase or extension, or an on-chain transaction) without the user's explicit approval of the amount.
- When you pay, always set the payment cap with `--max-pay`. It caps each payment, not the command: one `upload` without `--stamp-id` sends two payments (the stamp, then the upload). Read the quotes from `GET /api/v1/pricing`, ask the user to approve the expected total and the number of payments, set `--max-pay` to the largest single approved payment, and prefer `--stamp-id` with an existing stamp so that one command sends one payment.
- Never ask for, receive, type or print a private key, and never put one in a command line, a file in the repository or the conversation. The CLI reads keys from `X402_PRIVATE_KEY` (payments and owner proofs) and `PROVENANCE_WALLET_KEY` (chain writes). Either the user sets the variable outside the conversation (`swarm-prov-upload x402 status` shows `Configured` or `Not set`, never the key), or the command resolves a secret reference such as `"$(op read 'op://<vault>/<item>/<field>')"` (see [docs/x402-setup.md](docs/x402-setup.md#private-key)), or the user runs the paying command themselves.
- Alpha software; anchoring is on Base Sepolia (testnet); see the Status and Regulations sections of the skill, including the rule on personal data.

## Working on this repository

Before you propose a change, install the extras and run the unit tests:

```bash
pip install -e ".[x402,blockchain,testing]"
pytest --ignore=tests/test_integration.py -m "not integration"
```

Do not run `tests/test_integration.py` unless the user asks: it uses real services, buys stamps and uploads data. Never set a wallet key for a test run.

For the branch workflow, versioning, architecture and writing style, read [CLAUDE.md](CLAUDE.md).
