# Example 09: Verification & integrity

Demonstrates data verification, tamper detection, and integrity reporting.

## What this demonstrates

- Uploading a document and verifying download integrity via SHA-256
- Tamper detection: comparing original vs modified file hashes
- Using `--verify` flag for notary signature verification
- Generating a verification report

## Use case

Content-addressed storage provides built-in integrity guarantees: any change to the data produces a different hash. This example shows how to:

Note: with the gateway backend (the default), `swarm-prov-upload download` does not check the content against the Swarm reference itself (the gateway that serves it is trusted for that); with `--backend local` it does, chunk by chunk. The tamper detection in this demo comes from comparing the download with the original file's hash, obtained independently, which is the check to rely on.

- **Verify downloads**: Confirm that a downloaded file matches the original
- **Detect tampering**: Show that even a small change (e.g., changing "24 months" to "36 months" in a contract) produces a completely different hash
- **Notary verification**: Use the `--verify` flag to check for notary signatures on downloaded data
- **Build trust reports**: Generate verification reports for compliance or audit purposes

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

### 1. Upload original document

```bash
swarm-prov-upload --free upload --file sample_document.txt --usePool
```

### 2. Download and verify

```bash
swarm-prov-upload download <swarm_hash> --output-dir ./downloads
shasum -a 256 sample_document.txt downloads/*.data
```

Hashes must match — proving the document is intact.

### 3. Tamper detection

Compare the original and tampered files:

```bash
shasum -a 256 sample_document.txt sample_document_tampered.txt
```

The tampered file has "24 months" changed to "36 months" — a single word change that produces a completely different hash.

### 4. Notary verification

```bash
swarm-prov-upload download <swarm_hash> --output-dir ./downloads --verify
```

The `--verify` flag checks for notary signatures. If no signatures exist, the download still succeeds.

## Helper tools

### Integrity checker

Verify a Swarm reference against an expected hash:

```bash
python integrity_checker.py --ref <swarm_hash> --original-file sample_document.txt
python integrity_checker.py --ref <swarm_hash> --expected-hash <sha256>
```

### Tamper detection

Compare two files and show differences:

```bash
python tamper_detection.py --original sample_document.txt --tampered sample_document_tampered.txt
```

## Sample documents

| File | Description |
|------|-------------|
| `sample_document.txt` | Original data processing agreement (24-month retention) |
| `sample_document_tampered.txt` | Tampered version (36-month retention — one word changed) |

## Files

| File | Description |
|------|-------------|
| `demo.sh` | Shell demo — upload, verify, tamper test, notary check |
| `run_demo.py` | Python demo — same workflow with argparse support |
| `integrity_checker.py` | Standalone integrity verification tool |
| `tamper_detection.py` | Standalone tamper detection tool |
| `sample_document.txt` | Original document |
| `sample_document_tampered.txt` | Tampered document for comparison |
