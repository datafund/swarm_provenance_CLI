# Example 07: Stamp management

Demonstrates the full postage stamp lifecycle using the stamps subcommands.

## What this demonstrates

- Checking stamp pool availability (`stamps pool-status`)
- Uploading a file with verbose output to capture a stamp ID
- Listing all stamps (`stamps list`)
- Inspecting stamp details (`stamps info <id>`)
- Health-checking a stamp (`stamps check <id>`)
- Extending a stamp (`stamps extend <id>` — requires funded wallet)

## Use case

Postage stamps are the payment mechanism for Swarm storage. Understanding how to manage stamps is essential for production deployments:

- **Pool stamps** are pre-purchased and shared, offering fast (~5s) uploads
- **Individual stamps** give you full control over capacity and duration
- **Monitoring** stamp utilization prevents unexpected expiration
- **Extending** stamps keeps your data available longer

## Prerequisites

1. Install the CLI: `pip install -e .`
2. Gateway access (default). The default gateway charges for stamps and uploads in real USDC on Base mainnet. To run this example without paying, set `FREE_TIER=true` and leave `X402_AUTO_PAY` unset, or use the staging gateway; see [Prerequisites](../README.md#prerequisites)
3. For `stamps extend`: an x402 wallet with USDC, used with `--x402` (optional)

## Quick start

### Shell

```bash
chmod +x demo.sh
./demo.sh
```

### Python

```bash
python run_demo.py
```

## Step-by-step walkthrough

### 1. Check pool availability

```bash
swarm-prov-upload stamps pool-status
```

Shows whether the stamp pool is enabled and how many stamps are available.

### 2. Upload to acquire a stamp

```bash
swarm-prov-upload --free upload --file sample_data.txt -v --usePool
```

The `-v` flag shows the stamp ID in the output.

### 3. List all stamps

```bash
swarm-prov-upload stamps list
```

### 4. Inspect stamp details

```bash
swarm-prov-upload stamps info <stamp_id>
```

Shows depth, amount, utilization, and TTL.

### 5. Health-check a stamp

```bash
swarm-prov-upload stamps check <stamp_id>
```

### 6. Extend a stamp (optional)

```bash
# On the default gateway: a real USDC payment on Base mainnet (asks before it pays)
swarm-prov-upload --x402 stamps extend <stamp_id> --duration-hours 48

# On the staging gateway (test USDC), for a stamp bought there
swarm-prov-upload --gateway-url https://provenance-gateway.dev.datafund.io --x402 stamps extend <stamp_id> --duration-hours 48
```

The gateway charges for an extension like a purchase. A stamp you bought can be extended only with a paid request (`--x402`) from the wallet that bought it. Without `--duration-hours`, the gateway adds 25 hours.

## Stamp lifecycle helper

The `stamp_lifecycle.py` script runs steps 1 to 6 above:

```bash
python stamp_lifecycle.py --file sample_data.txt
```

It uploads with `--free`, from the pool when it can (`--usePool`) and otherwise with a new free-tier stamp. Step 6 then runs `swarm-prov-upload --free --no-x402 stamps extend <stamp_id> --duration-hours 48`: a free-tier extension, with no payment. `--no-x402` keeps payments off even when `X402_ENABLED=true` is set, so a refused extension is reported, not paid. A stamp bought on the free tier is shared, and the gateway lets anyone extend a shared stamp on the free tier. A pool stamp cannot be extended, so step 6 fails for a pool stamp, and also when the free tier is rate limited or used up; the script reports that and finishes. The extension never makes a payment.

## Files

| File | Description |
|------|-------------|
| `demo.sh` | Shell demo — full stamp lifecycle |
| `run_demo.py` | Python demo — same workflow with argparse support |
| `stamp_lifecycle.py` | Standalone stamp lifecycle management tool |
| `sample_data.txt` | Sample file for triggering stamp creation |
