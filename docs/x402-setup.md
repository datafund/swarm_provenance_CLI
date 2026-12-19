# x402 payment setup guide

This guide walks you through setting up x402 payments for the Swarm Provenance CLI.

> **Alpha software, real money.** The CLI's default gateway, `https://provenance-gateway.datafund.io`, charges real USDC on Base mainnet. The software comes with no guarantees, and refunds should not be expected. Spend small amounts, and test on the staging gateway or the free tier first (see [Production vs staging](#production-vs-staging)). Send feedback to info@datafund.io.

## What is x402?

x402 is a payment protocol that uses HTTP 402 "Payment Required" responses to enable pay-per-request APIs. When the gateway requires payment for an operation, it returns a 402 response with payment options. The CLI signs a USDC payment using your wallet and retries the request.

A 402 can describe its payment options in two shapes: the x402 v1 JSON body, and the x402 v2 `PAYMENT-REQUIRED` header. The CLI reads the header first and the body when there is no usable header, and shows the same price for both. It pays with either version. `X402_PROTOCOL` (or the global option `--x402-protocol`) chooses:

| Setting | A 402 with both shapes | Only x402 v2 | Only x402 v1 |
|---|---|---|---|
| `auto` (default) | pays x402 v2 | pays x402 v2 | pays x402 v1 |
| `v1` | pays x402 v1 | refused | pays x402 v1 |
| `v2` | pays x402 v2 | pays x402 v2 | refused |

A refused 402 stops the command before the payment prompt, and nothing is signed. The CLI then names the setting that pays it, for example `--x402-protocol v1 or auto` for a gateway that takes only x402 v1, and `--free` for the free tier when the command did not use it. Right after that advice comes the real-money line, which names the x402 version and not the setting, for example `Paying with x402 v1 spends real USDC on Base mainnet.`, and then `--free` and the reset time when they apply; with `--json` the error code is `x402_version_unsupported`. With x402 off, the "Payment required" message shows the price of the offer that would be paid with the current setting, and says `Use --free for the free tier.` followed by the real-money line about `--x402`. When the setting is `v1` or `v2` and the 402 offers only the other version, it shows the price of the offer the 402 has, and the real-money line names `--x402` with the `--x402-protocol` value that pays it, for example `Paying with --x402 --x402-protocol v2 (or auto) instead spends real USDC on Base mainnet.` An x402 v1 payment is sent in the `X-PAYMENT` header, an x402 v2 payment in `PAYMENT-SIGNATURE`. Both carry the same kind of signed USDC transfer authorization, with the same checks before signing. `x402 status` shows the setting and the versions the gateway accepts.

If you repeat a failed command with `--idempotency-key` and the first run paid with the other version, the gateway does not return the stored result. The CLI shows the gateway's message and, when the gateway still accepts the first run's version, which `--x402-protocol` value to use with the same key.

**Key features:**
- Pay-per-request model (no subscriptions)
- USDC stablecoin: real USDC on Base mainnet on the default gateway, test USDC on Base Sepolia on the staging gateway
- EIP-712 signed messages: you only sign, and the facilitator submits the transfer and pays the gas, so the wallet needs USDC but no ETH
- A staging gateway that takes test USDC on Base Sepolia, for testing

### How it works

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                          x402 Payment Flow                                    │
└──────────────────────────────────────────────────────────────────────────────┘

   Your CLI                         Gateway                      Blockchain
      │                                │                              │
      │  1. Request (stamp purchase)   │                              │
      │──────────────────────────────>│                              │
      │                                │                              │
      │  2. HTTP 402 Payment Required  │                              │
      │<──────────────────────────────│                              │
      │     { accepts: [{              │                              │
      │         network: "base-sepolia"│                              │
      │         amount: "50000"        │                              │
      │         payTo: "0x..."         │                              │
      │       }]                       │                              │
      │     }                          │                              │
      │                                │                              │
      │  3. Sign EIP-712 message       │                              │
      │  (offline, no gas needed)      │                              │
      │                                │                              │
      │  4. Retry with X-PAYMENT (v1)  │                              │
      │     or PAYMENT-SIGNATURE (v2)  │                              │
      │──────────────────────────────>│                              │
      │     { signature: "0x...",      │                              │
      │       from: "0x...",           │                              │
      │       to: "0x...",             │                              │
      │       amount: "50000" }        │                              │
      │                                │                              │
      │                                │  5. Verify & execute         │
      │                                │  TransferWithAuthorization   │
      │                                │─────────────────────────────>│
      │                                │                              │
      │                                │  6. USDC transferred         │
      │                                │<─────────────────────────────│
      │                                │                              │
      │  7. HTTP 201 Created           │                              │
      │<──────────────────────────────│                              │
      │     { batchID: "abc123..." }   │                              │
      │                                │                              │
```

**Key points:**
- The diagram shows an answer from the staging gateway (`base-sepolia`). The default gateway offers `base`.
- Step 3 is done locally - no gas is required for signing
- USDC uses 6 decimals, so "50000" = $0.05. The amounts in this guide are examples, not prices: the gateway sets the price, and it depends on the operation, the stamp size and duration, the upload size (and its redundancy level), and the current chain price. To see the current prices without paying, ask the gateway with `GET /api/v1/pricing`, for example `curl https://provenance-gateway.datafund.io/api/v1/pricing`. In each quote, `amount` is the price in USDC smallest units.
- The signature authorizes a one-time USDC transfer
- If you decline payment, the request fails with PaymentRequiredError

## Prerequisites

- Python 3.9+
- An Ethereum wallet (MetaMask, hardware wallet, etc.)
- USDC on the network of the gateway you use: test USDC on Base Sepolia for the staging gateway, or real USDC on Base mainnet for the default gateway. No ETH is needed; the facilitator pays the gas.

## Step 1: Install x402 dependencies

Install the CLI with x402 support:

```bash
pip install -e .[x402]
```

This installs:
- `eth-account` - Ethereum account management and signing
- `web3` - Blockchain interaction

The CLI implements the x402 signing itself, so the `x402` Python package is not installed.

## Step 2: Create or export a wallet

### Option A: Use an existing wallet

Export your private key from MetaMask or another wallet. **Be careful with private keys!**

In MetaMask:
1. Click the three dots menu
2. Go to Account Details
3. Click "Export Private Key"
4. Enter your password
5. Copy the private key (starts with 0x)

### Option B: Create a new wallet

```python
from eth_account import Account
account = Account.create()
print(f"Address: {account.address}")
print(f"Private key: {account.key.hex()}")
```

**Important:** Store your private key securely. Never commit it to version control.

## Step 3: Choose a gateway and fund the wallet

Read [Production vs staging](#production-vs-staging) first. In short: to test, use the staging gateway with test USDC; to pay on the default gateway, fund the wallet with a small amount of real USDC on Base mainnet.

### Testing on the staging gateway (test USDC)

Test USDC works only with the staging gateway. Point the CLI at it, in your shell:

```bash
export PROVENANCE_GATEWAY_URL=https://provenance-gateway.dev.datafund.io
# No X402_NETWORK needed: the network follows the gateway (base-sepolia here)
```

or in your `.env` file (without `export`), or for one command with `--gateway-url https://provenance-gateway.dev.datafund.io`.

To use the default (production) gateway again, unset `PROVENANCE_GATEWAY_URL` (`unset PROVENANCE_GATEWAY_URL`) or remove it from `.env`. The production examples below pass `--gateway-url https://provenance-gateway.datafund.io` explicitly, so they reach production either way.

Get test USDC:

1. Go to https://faucet.circle.com/
2. Select "Base Sepolia" network
3. Enter your wallet address
4. Request test USDC

The USDC contract on Base Sepolia is: `0x036CbD53842c5426634e7929541eC2318f3dCF7e`. No test ETH is needed.

## Step 4: Configure the CLI

### Private key

The CLI reads the payment key from the `X402_PRIVATE_KEY` environment variable (or the variable that `X402_PRIVATE_KEY_ENV` names; see the lookup order below). Do not type the key into your shell, for example with `export X402_PRIVATE_KEY=0x...`: it stays in your shell history. Instead, read it from your password manager's command-line tool (such as 1Password `op read`, `pass`, or macOS `security`) into the variable for one command:

```bash
X402_PRIVATE_KEY="$(op read 'op://<vault>/<item>/<field>')" swarm-prov-upload x402 status
```

The same form works for any command, for example `swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 upload --file data.txt` (staging, test USDC) or `swarm-prov-upload --gateway-url https://provenance-gateway.datafund.io --x402 upload --file data.txt` (the default gateway, real USDC on Base mainnet: the network follows the gateway). If you must keep the key in a `.env` file, make the file readable only by you (`chmod 600 .env`) and never commit it. Use a dedicated wallet that holds only what you plan to spend.

### Environment variables

Add to your `.env` file:

```bash
# Enable x402 payments
X402_ENABLED=true

# Wallet private key: not stored here, see "Private key" above

# Optional network: base-sepolia (test USDC; the staging gateway) or base (real
# USDC; the default gateway). The CAIP-2 ids eip155:84532 and eip155:8453 also
# work. Not set, the network follows the gateway: base for the default gateway,
# base-sepolia for the staging gateway and any other URL.
# X402_NETWORK=base

# Optional: the staging gateway, for testing with test USDC
# PROVENANCE_GATEWAY_URL=https://provenance-gateway.dev.datafund.io

# Optional: x402 version to pay with: auto (default; v2 when the gateway
# offers it, else v1), v1 or v2
X402_PROTOCOL=auto

# Optional: Auto-pay without prompts
X402_AUTO_PAY=false

# Optional: Maximum auto-pay amount per payment in USD, used only with auto-pay
# (a finite number of 0 or more). Keep it small on the default gateway (real USDC).
# On Base mainnet, auto-pay needs this (or --max-pay) set above 0.
X402_MAX_AUTO_PAY_USD=0.05

# Optional: Only pay this recipient (the gateway operator's published pay-to address)
X402_EXPECTED_PAY_TO=0x...

# Optional: Custom RPC for the USDC balance and EIP-712 domain checks
# X402_RPC_URL=https://your-rpc-provider.com
```

`X402_RPC_URL` applies whichever `X402_NETWORK` is selected, the same way `CHAIN_RPC_URLS` does. If you switch networks, change the URL too.

The CLI reads the `.env` of the folder you run it in, or the nearest `.env` in a parent folder. Variables already set in your environment take precedence. When a `.env` is found, every command prints its path on stderr (`Loaded settings from <path>`), followed by the names, never the values, of any payment, gateway or key-selecting settings it supplied (`Payment settings taken from that file: ...`; these are `X402_ENABLED`, `X402_AUTO_PAY`, `X402_MAX_AUTO_PAY_USD`, `X402_NETWORK`, `X402_EXPECTED_PAY_TO`, `PROVENANCE_GATEWAY_URL`, `X402_RPC_URL`, `X402_PRIVATE_KEY_ENV`, `CHAIN_WALLET_KEY_ENV`, `X402_PRIVATE_KEY`, `SWARM_X402_PRIVATE_KEY` and `PROVENANCE_WALLET_KEY`, plus the variable that `X402_PRIVATE_KEY_ENV` or `CHAIN_WALLET_KEY_ENV` names when the file supplies it); a setting already set in your environment is not listed. A second line, `Chain settings taken from that file: ...`, names the chain settings the file supplied (`CHAIN_NAME`, `CHAIN_RPC_URL`, `CHAIN_RPC_URLS` and `CHAIN_CONTRACT`), also by name only; it leaves out `CHAIN_NAME` or `CHAIN_RPC_URL` when `--chain` or `--chain-rpc` replaces it in that command. The notice also appears before a subcommand's `--help`, but not before `swarm-prov-upload --help`.

The key is looked up in this order, for both signing and `x402 status`:

1. If `X402_PRIVATE_KEY_ENV` names another variable, only that variable. If it is not a valid variable name, or it contains a run of 32 or more hex digits (it looks like a key), no key is read at all, and the CLI says "X402_PRIVATE_KEY_ENV is not a valid variable name" without repeating the value.
2. Otherwise `X402_PRIVATE_KEY`.
3. Otherwise the legacy `SWARM_X402_PRIVATE_KEY`.

Spaces and line breaks around the key are removed. A variable that is empty or blank counts as not set.

### Verify configuration

```bash
# Check x402 status
swarm-prov-upload x402 status

# Check your USDC balance
swarm-prov-upload x402 balance
```

## Step 5: Make a payment

### Interactive mode (default)

When x402 is enabled and a request requires payment, you'll see a confirmation prompt. On the staging gateway (test USDC: with `X402_NETWORK` not set, the network follows the gateway and is `base-sepolia`):

```bash
swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 upload --file data.txt
```

On the default gateway (real USDC, network `base`), check the amount before you confirm. The prompt adds the line `Real money: this pays real USDC on Base mainnet.` `--no-auto-pay` makes sure the prompt is shown even if `X402_AUTO_PAY=true` is set:

```bash
swarm-prov-upload --gateway-url https://provenance-gateway.datafund.io --x402 --no-auto-pay upload --file data.txt
```

Output (staging; the amount is an example, see `GET /api/v1/pricing` for current prices):

```
Payment required: $0.050000 USDC
  For:     POST /api/v1/stamps/ (gateway says: "Postage stamp purchase (depth 17, 25h)")
  Network: base-sepolia
  Pay to:  0x1234567890AbcdEF1234567890aBcDeF12345678
  Asset:   USDC 0x036CbD53842c5426634e7929541eC2318f3dCF7e
Pay now? [y/N]: y
Processing payment...
```

The prompt shows the exact amount (all 6 USDC decimals), the network, the recipient and the token from the gateway's payment request. It defaults to **No**: pressing Enter, a newline piped into the command, or no input at all (closed stdin) declines. `upload` can ask twice (stamp, then upload); the second prompt shows what was already sent in this command, and the success message prints the total.

### Auto-pay mode

Skip prompts for payments at or under your configured limit. On the default gateway these are real USDC payments that nobody confirms. There you must set the limit yourself, above 0, with `--max-pay` or `X402_MAX_AUTO_PAY_USD`, because the built-in 1.00 does not count. Keep the limit small:

```bash
# Enable auto-pay for this command, on the staging gateway (test USDC)
swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 --auto-pay --max-pay 0.05 upload --file data.txt

# The same on the default gateway (real USDC): --max-pay is required there
swarm-prov-upload --gateway-url https://provenance-gateway.datafund.io --x402 --auto-pay --max-pay 0.05 upload --file data.txt

# Or set in environment
export X402_AUTO_PAY=true
export X402_MAX_AUTO_PAY_USD=0.05

# Turn it off for one command even if X402_AUTO_PAY=true
swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 --no-auto-pay upload --file data.txt
```

On Base mainnet, auto-pay is refused before anything is signed unless the limit was set explicitly, above 0, with `--max-pay` or `X402_MAX_AUTO_PAY_USD`. The built-in 1.00 does not count. The refusal also applies when a prompt could be shown: turn auto-pay off to confirm each payment instead.

The limit is per payment. A payment above it is never signed automatically: the CLI asks instead, and library use without a confirmation callback refuses it before signing. `--no-x402` and `--no-free` likewise override `X402_ENABLED` and `FREE_TIER` for one command.

### Retries and Idempotency-Key

Every paid request carries an `Idempotency-Key` header: one random key per command, the same for each attempt. A gateway that supports the key charges at most one attempt; a retry is answered from the first request's result. A retry resends the same payment signature, except after an attempt that got no answer (it may be in use), when a new one is signed; at most 3 signatures are made per request.

- While the first request is still running (`IDEMPOTENCY_KEY_IN_PROGRESS`) or the gateway cannot check keys for a moment (`IDEMPOTENCY_UNAVAILABLE`), the CLI waits and retries with the same key on its own.
- It stops, and does not retry, when the gateway says the first request:
  - may or may not have been collected: it prints the original authorization nonce to check on-chain;
  - was paid but has no result: it prints the transaction to give the operator;
  - succeeded but its result was too large to keep: this is reported as a success.
- A timeout is retried automatically only after the gateway has answered with one of these codes in the same command. Before that the CLI cannot tell whether the gateway supports the key, so it reports the payment instead (see below).

When a command fails with an unknown payment outcome, the error shows its key and the command line to repeat it with. `--idempotency-key` is a global option, so it goes before the command (`swarm-prov-upload --idempotency-key <key> upload ...`). That re-run repeats the same requests with the same key: on a gateway that supports it, an operation that already went through is answered from its result instead of being charged again. On a gateway without support (the header is ignored), that re-run pays again, so check the payment first as described below.

Gateway support: datafund/swarm_connect has it on `main`, which the default (production) gateway runs, and on `dev` (staging).

## Production vs staging

| | Default gateway (production) | Staging gateway |
|---|---|---|
| URL | `https://provenance-gateway.datafund.io` (the CLI's default) | `https://provenance-gateway.dev.datafund.io` |
| Network | Base mainnet (`base`, the network this gateway gets when none is set) | Base Sepolia (`base-sepolia`, the network this gateway gets when none is set) |
| Money | **Real USDC**, `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913` | Test USDC from the faucet, `0x036CbD53842c5426634e7929541eC2318f3dCF7e` |
| Use it for | Paying for real use | Integration testing only. It stores on the real Swarm network |

On both, the facilitator submits the transfer and pays the gas: the wallet needs USDC but no ETH.

The default gateway also has a free tier: `--free`, 3 requests per minute and 3 free small pooled stamps per client per day, no wallet needed.

When `X402_NETWORK` and `--x402-network` are not set, the network follows the gateway: `base` for the default gateway and `base-sepolia` for the staging gateway. Any other gateway URL (a local or self-hosted gateway) gets `base-sepolia`, the safe choice; for a custom gateway that charges on Base mainnet, set `X402_NETWORK=base`. A network you set always wins, and `--x402-network` wins over `X402_NETWORK`. `swarm-prov-upload x402 status` shows the network in use and where it came from.

Nothing is paid by accident: without auto-pay, every payment is prompted, and on Base mainnet auto-pay needs an explicit `--max-pay` or `X402_MAX_AUTO_PAY_USD`.

**To test** without real money, use the staging gateway:

```bash
swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 upload --file data.txt
```

**To pay on the default gateway**, turn auto-pay off. The CLI then asks before every payment, whatever the amount: check the amount in the prompt before you confirm. `--no-auto-pay` turns auto-pay off for the command even when `X402_AUTO_PAY=true` is set, for example by the "Or set in environment" lines above:

```bash
swarm-prov-upload --gateway-url https://provenance-gateway.datafund.io --x402 --no-auto-pay upload --file data.txt
```

`--max-pay` (`X402_MAX_AUTO_PAY_USD`) is the per-payment limit for auto-pay only; it does not limit a payment you confirm in the prompt. On Base mainnet, auto-pay needs it set above 0. Keep it small:

```bash
swarm-prov-upload --gateway-url https://provenance-gateway.datafund.io --x402 --auto-pay --max-pay 0.05 upload --file data.txt
```

The software is alpha: spend small amounts, and do not expect refunds.

## Troubleshooting

### "x402 dependencies not installed"

Install the x402 extras:
```bash
pip install -e .[x402]
```

### "No private key configured"

Set the `X402_PRIVATE_KEY` environment variable for the command, as described in [Private key](#private-key):
```bash
X402_PRIVATE_KEY="$(op read 'op://<vault>/<item>/<field>')" swarm-prov-upload x402 status
```

### "Insufficient USDC balance"

Check your balance and add USDC on the network you pay on (test USDC from the faucet for the staging gateway, real USDC for the default gateway):
```bash
swarm-prov-upload x402 balance
```

### "Payment rejected"

The signed payment may have expired or been invalid. Try the request again.

### "The payment may have been taken"

The paid request timed out, dropped, or failed with a server error after the payment was sent. The gateway collects the payment before doing the work and finishes it even if the CLI stops waiting, so the payment may have been collected and the request may even have succeeded.

**Do not re-run straight away**: a re-run signs a new payment and can pay twice. The error prints the amount, payer, pay-to address, authorization nonce and the time until which the authorization can be collected ("Valid until", about 5 minutes after signing), plus a block-explorer link for the payer. Check for a USDC transfer from the payer to the pay-to address:
- If none has appeared by the "Valid until" time, none ever will, and re-running is safe. Before then, the gateway may still be collecting it.
- If one did, and the command bought a stamp, look for the stamp among your wallet's stamps before buying another. Otherwise contact the gateway operator with the transaction.

Pressing Ctrl-C while a paid request is in progress is reported the same way, because the gateway finishes the request regardless.

A server error that the gateway sends before it collects the payment is shown as an ordinary error instead, because nothing was charged: `PURCHASE_CAPACITY`, `GATEWAY_DAILY_SPEND_CEILING`, `SPEND_BUDGET_UNAVAILABLE`, `POOL_ALLOWANCE_UNAVAILABLE`, a Bee node that has not reported a stamp price yet, a price that the gateway could not calculate, and a payment that the gateway could not verify with the facilitator. A failed settlement (`PAYMENT_SETTLEMENT_UNAVAILABLE`) is still reported as possibly charged. So are the gateway's generic server errors, such as "Could not purchase stamp. The Bee node may be unavailable.": the gateway sends the same text before and after it collects the payment. A current gateway marks the second case with `X-Payment-Status: settled_not_delivered`, but nothing in the answer shows that the gateway adds this header, or that no proxy removed it, so the CLI cannot tell the two cases apart.

### "Payment was taken, but ... failed"

The gateway confirmed it collected the payment, but the request failed afterwards. Contact the gateway operator with the transaction hash shown for the result. Refunds should not be expected during the alpha; send feedback to info@datafund.io. Re-running pays again.

### "... most likely succeeded, but its result could not be read"

The gateway answered success, but the CLI could not read the answer (for example, a proxy page or a missing batch ID or Swarm reference). The gateway answers success only after it has collected the payment and done the work, so the request most likely worked. The CLI prints this as a warning, but still exits with code 1. Check before you contact the gateway operator: for `stamps extend`, the message shows `swarm-prov-upload stamps info <id>`, and the extension worked if the Amount it shows is higher and the TTL is longer than before the extension (with `--amount`, the message names the amount it should have grown by). The new values may take a few minutes to show.

For a stamp purchase or a stamp from the pool, the message shows `swarm-prov-upload stamps list --wallet <payer> --full`. The new stamp may show `Usable: No`, or not be listed yet, for a few minutes after the purchase. After a stamp purchase, the message also shows how the new stamp's label starts. The gateway adds a random suffix to the label of a paid purchase. The CLI sends no label, so stamps the CLI buys have a label that starts with `paid-` (most stamps from the pool start with `pool-`). The new one has 0% utilization. Only a library call of `purchase_stamp(label=...)` gives a label that starts with `<label>-`.

For an upload, or a stamp purchase whose payer is not known, there is no command to check with, and the message names what is missing (the Swarm reference or the batch ID). When the request had an Idempotency-Key, the message also shows the command that re-runs it with the same key: a gateway that supports Idempotency-Key answers that re-run from the first request (for 24 hours), without charging again, so it returns the first answer again. That gives the missing result when a proxy or the connection broke the answer; if the gateway's own answer lacked it, the replay lacks it too, but the re-run is still free. Otherwise, ask the gateway operator for it with the transaction hash shown. A re-run without the key pays again.

### "Payment received, but the stamp purchase is not confirmed yet"

The payment settled, but the Swarm node did not confirm the stamp in time. The gateway keeps waiting and registers the stamp to your wallet once the node reports it. Do not buy another one: the message shows the stamp label and the command that lists your wallet's stamps (`swarm-prov-upload stamps list --wallet <payer> --full`), where it appears under that label.

### An upload failed after the stamp was bought

The full stamp ID is printed when the stamp is bought, and again if the command then fails. Re-run the same command with `--stamp-id <id>` to use that stamp instead of buying another.

### Uploading to your stamp without paying again

A stamp bought with an x402 payment belongs to the paying wallet, and the gateway accepts uploads to it only from that wallet. Without a payment, such an upload fails with `HTTP 403 STAMP_OWNERSHIP_DENIED`. Add `--owner-proof` and `--stamp-id`: the CLI then signs an owner proof with the same x402 key and sends the upload on the free tier, so it is not paid, also with `--x402`:

```bash
X402_PRIVATE_KEY="$(op read 'op://<vault>/<item>/<field>')" \
  swarm-prov-upload upload --file data.txt --stamp-id <your_stamp_id> --owner-proof
```

The proof is valid for 5 minutes from the gateway's clock, so check the computer's clock if the gateway answers `OWNER_PROOF_INVALID` with "timestamp is stale or in the future". See [Uploading to a stamp you own](../README.md#uploading-to-a-stamp-you-own) for the details.

### "Refused the gateway's payment request; nothing was signed"

Before signing, the CLI checks the gateway's payment request and refuses an option that:
- uses a scheme other than `exact`;
- names a token (`asset`) other than USDC on the configured network;
- has a malformed amount or recipient; or
- pays someone other than `X402_EXPECTED_PAY_TO`, when that is set.

The message lists the reasons. A gateway that triggers this is misconfigured or not the one you meant to use.

### "x402 payments over plain http"

The gateway URL is `http://` on a host other than this machine. Anyone on the network path could rewrite the payment request, including the amount and the recipient. Use the gateway's `https://` URL.

### "Gateway advertises EIP-712 name ..."

The gateway's payment request names a different USDC signing domain than the token contract uses, so the payment would be rejected. Nothing was signed. The gateway's x402 configuration needs updating (on Base mainnet the USDC contract's name is `USD Coin`; on Base Sepolia it is `USDC`).

### "No matching network option"

The gateway doesn't support your configured network. Check that `X402_NETWORK` matches what the gateway accepts. The client treats the x402 v1 names and their CAIP-2 chain ids as the same network: `base-sepolia` is `eip155:84532` and `base` is `eip155:8453`.

The common cases are `X402_NETWORK=base-sepolia` against the default gateway, which takes only `base` (real USDC), and a custom gateway that charges on `base` (a custom gateway gets `base-sepolia` when no network is set). The message gives the exact command: run the command again with `swarm-prov-upload --x402 --x402-network base <command>` to pay real USDC, and check the amount in the payment prompt (with auto-pay, set a small `--max-pay`: auto-pay on Base mainnet needs one above 0). `X402_NETWORK=base` works too, but only when `--x402-network` is not given. Or use `--gateway-url https://provenance-gateway.dev.datafund.io` to test with test USDC, or `--free`. The other way round, the message gives `swarm-prov-upload --x402 --x402-network base-sepolia <command>`. When the gateway is not the default one, the command repeats it, for example `swarm-prov-upload --x402 --gateway-url https://provenance-gateway.dev.datafund.io --x402-network base-sepolia <command>`. The URL is shown without credentials, path or query: a URL that has them shows `/…` in their place, so put the full URL back before you run the command. An offer only on a network this client does not support ends with "This client pays only on base-sepolia or base." See [Production vs staging](#production-vs-staging).

## Security best practices

1. **Never commit private keys** to version control
2. **Use a dedicated wallet** for x402 payments, not your main wallet
3. **Start on the staging gateway or the free tier** before paying real USDC on the default gateway
4. **Set reasonable auto-pay limits** to prevent unexpected charges
5. **Review payment prompts** before confirming
6. **Keep the key out of your shell history and plaintext files**: read it from a password manager for each command; if you use a `.env` file, `chmod 600` it and never commit it

## Network details

### Base Sepolia (testnet)

| Property | Value |
|----------|-------|
| Chain ID | 84532 |
| RPC URL | https://sepolia.base.org |
| USDC Contract | 0x036CbD53842c5426634e7929541eC2318f3dCF7e |
| Block Explorer | https://sepolia.basescan.org |

### Base (mainnet)

| Property | Value |
|----------|-------|
| Chain ID | 8453 |
| RPC URL | https://mainnet.base.org |
| USDC Contract | 0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913 |
| Block Explorer | https://basescan.org |

## Additional resources

- [x402 Protocol Documentation](https://x402.org)
- [Base Documentation](https://docs.base.org)
- [Circle USDC Faucet](https://faucet.circle.com/) (Base Sepolia test USDC, staging gateway only)
- [EIP-712 Specification](https://eips.ethereum.org/EIPS/eip-712)
