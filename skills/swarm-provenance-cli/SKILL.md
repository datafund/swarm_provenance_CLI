---
name: swarm-provenance-cli
description: Use the swarm-prov-upload command-line tool to verify a provenance receipt on Swarm, upload data on the free tier, pay for uploads with x402 within a set limit, and anchor a Swarm reference on chain; use it when a task asks you to store, verify or anchor data with the Swarm provenance toolkit from a shell.
---

# Swarm provenance CLI

`swarm-prov-upload` wraps a file in a provenance metadata document (the file as Base64, its SHA-256 `content_hash` and the stamp ID), uploads it to Swarm through the Datafund provenance gateway, downloads and checks it again, and records Swarm references in the DataProvenance contract on Base.

## Read this first: real money

- **Production x402 payments are real USDC on Base mainnet.** The default gateway, `https://provenance-gateway.datafund.io`, charges on the `base` network.
- The staging gateway, `https://provenance-gateway.dev.datafund.io`, takes test USDC on Base Sepolia. Use it, or the free tier, to try paid flows.
- The software is alpha. Do not expect refunds.

## Safe defaults

Follow these rules in every session:

1. Start with verification (step 1). It needs no wallet and no payment.
2. Then use the free tier (`--free`, which sends `X-Payment-Mode: free`) or the staging gateway.
3. Never spend without the user's explicit approval of the amount. Spending means an x402 payment, a stamp purchase or extension, or an on-chain transaction.
4. When you pay, always set the payment cap with `--max-pay` (or `X402_MAX_AUTO_PAY_USD`) to the amount the user approved.
5. Never put a private key in a command line, in a file in the repository, or in the conversation. The CLI reads keys from environment variables (`X402_PRIVATE_KEY`, `PROVENANCE_WALLET_KEY`). Ask the user to supply the key from their password manager for one command, as shown in [docs/x402-setup.md](../../docs/x402-setup.md#private-key).

## Install

The package is not on PyPI. Never run `pip install swarm-provenance-uploader` from the index: install from a release tag of this repository. Python 3.9 or later is required.

```bash
pip install "swarm-provenance-uploader[x402,blockchain] @ git+https://github.com/datafund/swarm_provenance_CLI@<release-tag>"
swarm-prov-upload --version
swarm-prov-upload health
```

- The `x402` extra installs `eth-account` and `web3`. You need `eth-account` to check notary signatures, sign payments and sign owner proofs.
- The `blockchain` extra is needed for the `chain` commands.

### Version requirements

Tag `v0.12.0` is the latest release. Some steps in this skill need **the release after tag v0.12.0**:

| Works in v0.12.0 | Needs the release after v0.12.0 |
|---|---|
| `download` with notary signature checks | x402 payments on the default gateway (in v0.12.0 the network defaults to `base-sepolia`, so the first payment fails) |
| `--free` uploads | x402 v2 (`PAYMENT-SIGNATURE`) and `--x402-protocol` |
| `--max-pay` | The mainnet rule for auto-pay (an explicit limit is required) |
| `chain anchor`, `chain get`, `chain verify` | `--owner-proof`, `chain wait`, `chain verify --require-active` and `--owner` |
| `--json` on `chain` commands and `upload-collection` | `--json` that keeps stdout to exactly one JSON document |

## Step 1: verify a receipt

A receipt is a Swarm reference (64 or 128 hexadecimal characters; a `0x` prefix is accepted and dropped). `download` fetches the document, checks the notary signature, checks the data against the document's `content_hash`, and saves two files.

<!-- TODO(datafund/provenance#33): replace <REFERENCE> with the published demo receipt. -->
```bash
swarm-prov-upload download <REFERENCE> --output-dir ./receipt --require-signature
```

A verified result exits with code 0 and prints these lines:

- `Signature: ✓ Verified`, after the signer, the expected notary address and its source.
- `Content hash matches the document's content_hash.`
- `Decoded provenance data saved to: <dir>/<REFERENCE>.data` (the metadata is in `<REFERENCE>.meta.json`).
- `Download complete.`
- `The data is signed by the notary of the gateway it came from (<gateway URL>).`

Any failure exits with code 1:

- `Signature: ✗ FAILED - ...` and `Notary signature verification failed; nothing was saved.`
- `The document has no notary signature (--require-signature).`
- `ERROR: Content hash mismatch: ...` (the data is saved as `<REFERENCE>.UNVERIFIED.data`).

Know what the check proves:

- Without `--notary-address`, the expected signer is the notary address that the serving gateway reports. To pin the signer, pass `--notary-address <address>` or set `NOTARY_ADDRESS`.
- On the gateway backend, the content is not checked against the Swarm reference itself; the CLI prints a note that says so. To check it chunk by chunk against your own Bee node, run `swarm-prov-upload --backend local download <REFERENCE> --verify-reference`.
- `--no-verify` skips the signature check. Do not use it to verify a receipt.

## Step 2: upload on the free tier

The free tier needs no wallet and is rate-limited by the gateway.

```bash
swarm-prov-upload --free upload --file data.txt --sign notary
```

- Without `--stamp-id` or `--usePool`, `upload` buys a new stamp. The default validity is 25 hours (`--duration` sets hours, minimum 24; `--size` takes `small`, `medium` or `large`).
- `--usePool` takes a ready stamp from the gateway pool. The gateway can refuse it when a daily allowance is spent (a `DAILY_STAMP_ALLOWANCE_*` code); then run without `--usePool`.
- `--stamp-id <id>` reuses a stamp. For a stamp your x402 wallet bought, add `--owner-proof` to upload on the free tier without paying again (release after v0.12.0; it signs with the x402 key, so it needs `X402_PRIVATE_KEY`).
- `--sign notary` asks the gateway notary to sign the document, so step 1 can check it.

`upload` has no `--json` option. On success it prints `SUCCESS! Upload complete.`, then the line `Swarm Reference Hash:`, then the reference on its own line. Read the reference from the line after `Swarm Reference Hash:`. If the gateway asks for payment and x402 is off, the command exits 1 and nothing is paid.

To upload a directory as a Swarm manifest, use `swarm-prov-upload --free upload-collection <directory> --json`.

## Step 3: pay with x402 within a limit

Do this only after the user approves an amount. Check the price first: `GET https://provenance-gateway.datafund.io/api/v1/pricing` returns the network and a quote for each paid request.

Without auto-pay, the CLI asks before every payment (default No). If there is no input, for example in a script or an agent session, it answers No and pays nothing. To pay from an agent session, use auto-pay with an explicit cap:

```bash
X402_PRIVATE_KEY="<supplied by the user for this command>" \
  swarm-prov-upload --x402 --auto-pay --max-pay 0.05 upload --file data.txt
```

- `--max-pay` is the limit per payment in USD, compared exactly as written (`0.05` allows a payment of exactly 0.05 USDC). A payment above it is not auto-paid: the CLI prompts, and without input it pays nothing.
- On Base mainnet, auto-pay is refused before anything is signed unless `--max-pay` or `X402_MAX_AUTO_PAY_USD` is set above 0. The built-in default of 1.00 does not count.
- One command can send more than one payment, for example a stamp purchase and the upload. The CLI prints the total as `Payments sent: <amount> USDC (<n> payment(s))`. Approve the total with the user.
- The network follows the gateway: `base` for the default gateway, `base-sepolia` for the staging gateway and any other URL. `--x402-network` or `X402_NETWORK` overrides it. `swarm-prov-upload x402 status` shows the network and where it came from; `x402 balance` shows the USDC balance.
- `X402_EXPECTED_PAY_TO` makes the CLI sign only payments to that address.
- If the outcome of a payment is unknown, the CLI prints the command to run again with `--idempotency-key <key>` (a global option, before the subcommand). Use that command, so the gateway answers from the first result instead of charging again.

To try the flow with test USDC, add `--gateway-url https://provenance-gateway.dev.datafund.io`. See [docs/x402-setup.md](../../docs/x402-setup.md) for wallet setup.

## Step 4: anchor a reference on chain

Anchoring sends a transaction to the DataProvenance contract and costs gas, so it needs the user's approval. The default chain is `base-sepolia` (testnet, `CHAIN_NAME` or `--chain`). The wallet key is read from `PROVENANCE_WALLET_KEY`, and the wallet needs ETH on that chain for gas.

```bash
PROVENANCE_WALLET_KEY="<supplied by the user for this command>" swarm-prov-upload chain balance --json
PROVENANCE_WALLET_KEY="<supplied by the user for this command>" swarm-prov-upload chain anchor <REFERENCE> --json
swarm-prov-upload chain verify <REFERENCE>
swarm-prov-upload chain get <REFERENCE> --json
```

- `chain anchor` takes `--type` (default `swarm-provenance`), `--storage-ref` and `--owner` (register for another address as its delegate).
- `chain verify` and `chain get` read only and need no key. `chain verify` exits 0 when the reference is anchored and 1 when it is not; it has no `--json` option.
- When the outcome of a sent write is unknown, the command exits with code 3 (release after v0.12.0). Do not send it again: resume the wait with `swarm-prov-upload chain wait <tx_hash>` (release after v0.12.0). A reference that is already anchored exits 1; with `--json` the error is `already_registered`.

See [docs/chain-setup.md](../../docs/chain-setup.md) and [docs/chain-workflows.md](../../docs/chain-workflows.md) for transformations, merges and status changes.

## JSON output

These commands take `--json`: `upload-collection` and the `chain` commands `balance`, `get`, `anchor`, `set-storage-ref`, `wait`, `lookup`, `access`, `status`, `transfer`, `delegate`, `transform`, `protect` and `merge`. `upload`, `download`, `chain verify`, `stamps`, `wallet` and `x402` commands print text only.

With `--json`, stdout carries one JSON document and progress text goes to stderr (release after v0.12.0). Parse stdout, and check the exit code.

| Command | Fields on success |
|---|---|
| `chain anchor` | `tx_hash`, `block_number`, `gas_used`, `explorer_url`, `swarm_hash`, `data_type`, `owner`, `storage_ref` |
| `chain get` | `data_hash`, `owner`, `timestamp`, `data_type`, `storage_ref`, `status` (a number: 0 ACTIVE, 1 RESTRICTED, 2 DELETED), `accessors`, `transformations`, `parents` |
| `chain get --follow` | `chain` (a list of records), `depth`, `root` |
| `chain balance` | `address`, `balance_wei`, `balance_eth`, `chain`, `contract_address` |
| `chain wait` | `tx_hash`, `block_number`, `gas_used`, `status`, `explorer_url`, `event`, `emitted_count` |
| `upload-collection` | `collection_hash`, `files` (each with `path`, `size`, `content_hash`), `total_size`, `file_count`, `stamp_id`, `swarm_reference`, `provenance_standard` |

An error document has `error` (a code such as `upload_failed`, `payment_required`, `not_registered`, `already_registered` or `invalid_input`) and `message`, and can have more fields. If the command bought or took a stamp it did not use, the document has `unused_stamp_id`: reuse it with `--stamp-id` instead of buying another.

## More information

- [README.md](../../README.md): all commands, flags and environment variables.
- [docs/x402-setup.md](../../docs/x402-setup.md): x402 wallet, networks and payment settings.
- [docs/chain-setup.md](../../docs/chain-setup.md): chain wallet and contract settings.
- `swarm-prov-upload <command> --help`: the flags of each command in your installed version.
