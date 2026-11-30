# Example 02: Audit trail

Demonstrates using Swarm as a tamper-evident audit log for compliance records.

## What this demonstrates

- Uploading multiple audit records with a provenance standard (`--std "AUDIT-LOG-V1"`)
- Content-addressed storage of compliance-critical events
- Downloading and verifying record integrity via SHA-256

## Use case

Audit trails must show that a record was not changed after it was written. By uploading audit events to Swarm with a provenance standard tag, each record gets:

- An immutable content-addressed reference (Swarm hash)
- A SHA-256 integrity fingerprint
- A metadata envelope recording the provenance standard

No one — not even the data owner — can alter a record after upload without changing its hash.

**Retention:** a record stays on Swarm only while its postage stamp is valid. Without `--duration`, the gateway buys a 25-hour stamp, so the record can expire about a day after upload. For records you must keep, buy a longer stamp with `--duration <hours>` or extend it with `stamps extend --duration-hours <hours>` (paid; a stamp you bought needs `--x402` from the same wallet), and keep your own copy. Swarm storage alone does not make an audit trail compliant with a regulation.

## Prerequisites

1. Install the CLI: `pip install -e .`
2. Gateway access (default). The default gateway charges for stamps and uploads in real USDC on Base mainnet. To run this example without paying, set `FREE_TIER=true` and leave `X402_AUTO_PAY` unset, or use the staging gateway; see [Prerequisites](../README.md#prerequisites)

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

### 1. Upload audit records

Each record is uploaded with the `AUDIT-LOG-V1` provenance standard:

```bash
swarm-prov-upload --free upload --file audit_record_001.json --std "AUDIT-LOG-V1" --usePool
swarm-prov-upload --free upload --file audit_record_002.json --std "AUDIT-LOG-V1" --usePool
swarm-prov-upload --free upload --file audit_record_003.json --std "AUDIT-LOG-V1" --usePool
```

The `--std` flag tags the metadata envelope with the provenance standard, identifying these as audit log entries.

### 2. Download and verify

```bash
swarm-prov-upload download <swarm_hash> --output-dir ./downloads
```

### 3. Verify integrity

Compare SHA-256 hashes of the original and downloaded files:

```bash
shasum -a 256 audit_record_001.json
shasum -a 256 downloads/*.data
```

If the hashes match, the record is intact.

## Sample records

| File | Event Type | Description |
|------|-----------|-------------|
| `audit_record_001.json` | Transaction approval | Finance manager approves Q2 payment |
| `audit_record_002.json` | Data access | Analyst queries EU customer dataset |
| `audit_record_003.json` | Config change | Sysadmin modifies firewall rules |

## Metadata envelope

When uploaded with `--std "AUDIT-LOG-V1"`, the metadata envelope includes:

```json
{
  "data": "<base64-encoded audit record>",
  "content_hash": "<sha256 of original file>",
  "stamp_id": "<postage stamp used>",
  "provenance_standard": "AUDIT-LOG-V1"
}
```

## Files

| File | Description |
|------|-------------|
| `demo.sh` | Shell demo — uploads 3 records, downloads and verifies one |
| `run_demo.py` | Python demo — same workflow with argparse support |
| `audit_record_001.json` | Sample: transaction approval event |
| `audit_record_002.json` | Sample: data access event |
| `audit_record_003.json` | Sample: configuration change event |
