# Swarm Provenance CLI - Examples

Real-world usage examples for the Swarm Provenance CLI toolkit.

## Prerequisites

1. **Install the CLI** (with optional extras as needed):
   ```bash
   pip install -e "."                    # Base install
   pip install -e ".[blockchain]"        # With on-chain anchoring
   ```

2. **Gateway access** (default):
   The CLI uses the public provenance gateway by default. No local Bee node required.
   That gateway charges for stamps and uploads in real USDC on Base mainnet. To run
   the examples without paying, use the free tier (rate-limited) and leave
   `X402_AUTO_PAY` unset:
   ```bash
   export FREE_TIER=true
   ```
   The free tier alone does not prevent a payment: when the gateway answers a
   free-tier request with a payment request (for example when its free tier is
   off) and x402 is enabled, that request is handled like any other. The CLI
   asks, or with auto-pay pays it without a prompt when the amount is within
   your auto-pay limit (on Base mainnet, a limit set with `--max-pay` or
   `X402_MAX_AUTO_PAY_USD`).
   Or use the staging gateway, which takes test USDC on Base Sepolia (with
   `X402_ENABLED=true`, see [docs/x402-setup.md](../docs/x402-setup.md)):
   ```bash
   export PROVENANCE_GATEWAY_URL=https://provenance-gateway.dev.datafund.io
   ```

3. **Environment** (optional):
   ```bash
   cp .env.example .env
   # Edit .env if you need custom gateway URL or blockchain config
   ```

## Examples

| # | Example | Description |
|---|---------|-------------|
| [01](01-basic-upload-download/) | **Basic Upload/Download** | Upload a file, download it back, verify integrity |
| [02](02-audit-trail/) | **Audit Trail** | Tamper-evident compliance records with `--std "AUDIT-LOG-V1"` |
| [03](03-scientific-data/) | **Scientific Data** | Research archival with `--std "PROV-O"` and `--duration 720` |
| [04](04-batch-processing/) | **Batch Processing** | Stamp reuse across multiple uploads with `--stamp-id` |
| [05](05-encrypted-data/) | **Encrypted Data** | Pre-encrypt, upload with `--enc "AES-256-CBC-PBKDF2"`, decrypt |
| [06](06-market-memory/) | **Market Memory** | Canonical hashing, prediction→outcome linking |
| [07](07-stamp-management/) | **Stamp Management** | Full stamp lifecycle: list, info, check, extend, pool-status |
| [08](08-ci-cd-integration/) | **CI/CD Integration** | Archive build artifacts with GitHub Actions / GitLab CI |
| [09](09-verification/) | **Verification & Integrity** | Tamper detection, SHA-256 verification, `--verify` flag |

## Directory structure

```
examples/
  README.md                    # This file
  common/
    __init__.py                # Shared utilities package
    sample_generator.py        # Generate sample data files
    verify.py                  # Verification helpers
  01-basic-upload-download/    # Core upload/download workflow
    README.md, demo.sh, run_demo.py, sample.txt
  02-audit-trail/              # Tamper-evident compliance records
    README.md, demo.sh, run_demo.py, audit_record_*.json
  03-scientific-data/          # Research data archival
    README.md, demo.sh, run_demo.py, dataset_metadata.json, experiment_results.csv
  04-batch-processing/         # Stamp reuse across multiple uploads
    README.md, demo.sh, run_demo.py, batch_upload.py, sample_files/*.json
  05-encrypted-data/           # Pre-encryption workflow
    README.md, demo.sh, run_demo.py, sensitive_data.txt
  06-market-memory/            # Prediction memory units
    README.md, demo.sh, run_demo.py, create_memory_unit.py, prediction_001.json, observation_001.json
  07-stamp-management/         # Full stamp lifecycle
    README.md, demo.sh, run_demo.py, stamp_lifecycle.py, sample_data.txt
  08-ci-cd-integration/        # CI/CD artifact archival
    README.md, demo.sh, run_demo.py, archive_artifacts.py, github-action.yml, gitlab-ci.yml
  09-verification/             # Tamper detection and integrity
    README.md, demo.sh, run_demo.py, integrity_checker.py, tamper_detection.py
```

## Common utilities

The `common/` package provides shared helpers used across examples:

- **`sample_generator.py`** — Generate sample data files (text, JSON, CSV) for demos
- **`verify.py`** — Download and verify data integrity, compare hashes

Import them in Python scripts:

```python
from common.sample_generator import generate_text_file, generate_json_file
from common.verify import verify_download, compare_hashes
```

## Running examples

Each example directory contains:

- **`README.md`** — Explanation of the use case and step-by-step walkthrough
- **`demo.sh`** — Shell script you can run end-to-end
- **`run_demo.py`** — Python script demonstrating the same flow programmatically
- **Sample data files** — Ready-to-use test data

### Shell demos

```bash
cd examples/01-basic-upload-download
chmod +x demo.sh
./demo.sh
```

Do not run the demos (`demo.sh` or `run_demo.py`) against the default gateway with x402 and auto-pay turned on in your environment or `.env` (`X402_ENABLED=true` and `X402_AUTO_PAY=true`): they make several requests, and each one that needs payment would be paid in real USDC on Base mainnet without a prompt, up to your `X402_MAX_AUTO_PAY_USD` limit per payment (on Base mainnet, auto-pay is refused unless `X402_MAX_AUTO_PAY_USD` is set above 0). `FREE_TIER=true` does not prevent this. Use the free tier and leave `X402_AUTO_PAY` unset, or use the staging gateway (see [Prerequisites](#prerequisites)).

### Python demos

```bash
cd examples
python -m 01-basic-upload-download.run_demo
# or
cd examples/01-basic-upload-download
python run_demo.py
```

## Tips

- Use `--usePool` for faster stamp acquisition (~5s vs >1min)
- Use `--json` flag to get machine-readable output for scripting
- Use `--stamp-id` to reuse an existing stamp across multiple uploads
- Use `-v` (verbose) to see detailed request/response information
