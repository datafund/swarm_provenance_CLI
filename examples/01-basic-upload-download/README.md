# 01 - Basic upload/download

The fundamental Swarm Provenance workflow: upload a file, get a Swarm reference, download it back, and verify integrity.

## What this demonstrates

- Uploading a file with `swarm-prov-upload upload`
- Understanding the metadata JSON envelope (base64 data + SHA-256 hash + stamp ID)
- Downloading with `swarm-prov-upload download`
- Verifying data integrity via SHA-256 hash comparison

## Prerequisites

1. Install the CLI:
   ```bash
   pip install -e "."
   ```
2. Gateway access (default). The default gateway charges for stamps and uploads in real USDC on Base mainnet. To run this example without paying, set `FREE_TIER=true` and leave `X402_AUTO_PAY` unset, or use the staging gateway; see [Prerequisites](../README.md#prerequisites)

## Quick start

### Shell demo

```bash
chmod +x demo.sh
./demo.sh
```

### Python demo

```bash
python run_demo.py
```

## Step-by-step walkthrough

### 1. Upload a file

```bash
# Uses stamp pool if available, otherwise purchases a new stamp
swarm-prov-upload --free upload --file sample.txt --usePool

# Or without pool (regular stamp purchase, slower ~1-2min):
swarm-prov-upload --free upload --file sample.txt
```

Output:

```
Uploading file: sample.txt
  File size: 634 bytes
  SHA256: a1b2c3...
Acquiring stamp from pool...
  Stamp ID: abc123...
Uploading to Swarm...
  Swarm Reference: def456...
```

The **Swarm Reference** is the immutable content-addressed hash. Save it — this is how you retrieve the data later.

### 2. Download the data

```bash
swarm-prov-upload download <swarm_reference> --output-dir ./downloads
```

This downloads the metadata envelope, extracts the base64-encoded data, decodes it, and verifies the SHA-256 hash automatically.

### 3. Verify integrity

The CLI verifies integrity on download automatically. You can also compare manually:

```bash
sha256sum sample.txt
sha256sum downloads/sample.txt
```

If the hashes match, the data is intact — no tampering occurred between upload and download.

## With provenance standard

Tag uploads with a provenance standard identifier:

```bash
swarm-prov-upload --free upload --file sample.txt --std "PROV-STD-V1" --usePool
```

This adds `"provenance_standard": "PROV-STD-V1"` to the metadata envelope, useful for categorizing data by compliance framework or data standard.

## Metadata envelope structure

The CLI wraps your file in a JSON metadata envelope before uploading:

```json
{
  "data": "<base64-encoded file content>",
  "content_hash": "<SHA-256 of original file>",
  "stamp_id": "<postage stamp used>",
  "provenance_standard": "<optional standard tag>",
  "encryption": "<optional encryption details>"
}
```

This envelope is what gets stored on Swarm. On download, the CLI unwraps it and restores the original file.

## Files

| File | Description |
|------|-------------|
| `sample.txt` | Sample data file to upload |
| `demo.sh` | Shell script walkthrough |
| `run_demo.py` | Python script version |
