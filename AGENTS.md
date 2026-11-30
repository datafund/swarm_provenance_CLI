# AGENTS.md

## Using this package

`swarm-prov-upload` is a command-line tool that wraps a file in a provenance metadata document, uploads it to Swarm through the Datafund provenance gateway, verifies downloads (content hash and notary signature), pays for gateway requests with x402 (USDC on Base), and anchors Swarm references in the DataProvenance contract. The package is not on PyPI: install it from a release tag of this repository. To use it, follow the skill in [skills/swarm-provenance-cli/SKILL.md](skills/swarm-provenance-cli/SKILL.md).

**Production x402 payments are real USDC on Base mainnet** (the default gateway, `https://provenance-gateway.datafund.io`).

Safe defaults:

- Start with verification: `swarm-prov-upload download <reference> --require-signature` needs no wallet and no payment.
- Then use the free tier (`--free`, which sends `X-Payment-Mode: free`) or the staging gateway (`--gateway-url https://provenance-gateway.dev.datafund.io`, test USDC on Base Sepolia).
- Never spend (an x402 payment, a stamp purchase or extension, or an on-chain transaction) without the user's explicit approval of the amount.
- When you pay, always set the payment cap: `--max-pay <approved amount>` (or `X402_MAX_AUTO_PAY_USD`).
- Never put a private key in a command line, a file in the repository or the conversation. The CLI reads keys from `X402_PRIVATE_KEY` (payments and owner proofs) and `PROVENANCE_WALLET_KEY` (chain writes); see [docs/x402-setup.md](docs/x402-setup.md#private-key).

## Working on this repository

Before you propose a change, install the extras and run the unit tests:

```bash
pip install -e .[x402,blockchain,testing]
pytest --ignore=tests/test_integration.py -m "not integration"
```

Do not run `tests/test_integration.py` unless the user asks: it uses real services, buys stamps and uploads data. Never set a wallet key for a test run.

For the branch workflow, versioning, architecture and writing style, read [CLAUDE.md](CLAUDE.md).
