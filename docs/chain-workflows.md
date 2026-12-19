# Chain workflow diagrams

Visual reference for on-chain provenance operations. For setup instructions, see [chain-setup.md](chain-setup.md).

## Component architecture

How the chain subsystem is structured internally:

```
┌─────────────────────────────────────────────────────────────────────┐
│                          CLI Layer (cli.py)                         │
│                                                                     │
│  chain balance | anchor | verify | get | access | transform | merge  │
│  chain status | transfer | delegate | protect                        │
│  Global flags: --chain, --chain-rpc                                 │
└──────────────────────────┬──────────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    ChainClient  (core/chain_client.py)              │
│                                                                     │
│  High-level facade — one method per operation                       │
│  Handles: gas estimation, signing, broadcasting, receipt parsing    │
│                                                                     │
│  Write ops:  anchor(), transform(), access(), set_status(),         │
│              transfer_ownership(), set_delegate()                   │
│              batch_anchor(), batch_access(), batch_set_status()     │
│              merge_transform()  (N-to-1 merge, v2+)                │
│  Read ops:   get(), verify(), balance(), health_check(),            │
│              get_provenance_chain()                                  │
└────────┬──────────────────┬──────────────────┬──────────────────────┘
         │                  │                  │
         ▼                  ▼                  ▼
┌─────────────────┐ ┌──────────────┐ ┌────────────────────────────┐
│  ChainProvider  │ │  ChainWallet │ │  DataProvenanceContract    │
│  (provider.py)  │ │  (wallet.py) │ │  (contract.py)             │
│                 │ │              │ │                            │
│  Web3 conn mgmt │ │  Private key │ │  ABI wrapper               │
│  Chain presets  │ │  TX signing  │ │  build_*_tx() methods      │
│  Explorer URLs  │ │  Balance     │ │  get_data_record()         │
│  Health checks  │ │              │ │  State traversal (v2+)     │
│  RPC failover   │ │              │ │  Hash normalization        │
│  Chain ID auto- │ │              │ │  Chunked event queries     │
│  detection      │ │              │ │  ABI: abi/DataProvenance   │
└────────┬────────┘ └──────┬───────┘ └────────────┬───────────────┘
         │                 │                       │
         └─────────────────┴───────────────────────┘
                           │
                           ▼
              ┌───────────────────────┐
              │  TransformationEvent  │
              │  Cache (event_cache)  │
              │                       │
              │  Thread-safe singleton│
              │  Forward/reverse maps │
              │  Incremental scanning │
              └───────────┬───────────┘
                          │
                          ▼
                   ┌───────────────┐
                   │   Base Chain  │
                   │  (via RPC)    │
                   └───────────────┘
```

## End-to-end: Upload + anchor + verify

The complete flow from raw data to on-chain provenance:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                    Upload + Anchor + Verify Workflow                         │
└──────────────────────────────────────────────────────────────────────────────┘

  User                     CLI                     Swarm               Base Chain
   │                        │                        │                      │
   │  1. Upload data        │                        │                      │
   │  swarm-prov-upload     │                        │                      │
   │  upload --file data.txt│                        │                      │
   │───────────────────────>│                        │                      │
   │                        │  2. Buy stamp + upload │                      │
   │                        │───────────────────────>│                      │
   │                        │                        │                      │
   │                        │  3. Swarm reference    │                      │
   │                        │<───────────────────────│                      │
   │  Swarm Reference:      │                        │                      │
   │  abc123...             │                        │                      │
   │<───────────────────────│                        │                      │
   │                        │                        │                      │
   │  4. Anchor the data    │                        │                      │
   │  hash (SHA-256 of      │                        │                      │
   │  data.txt) on-chain:   │                        │                      │
   │  chain anchor 9f86...  │                        │                      │
   │  --storage-ref abc123..│                        │                      │
   │───────────────────────>│                        │                      │
   │                        │  5. Sign + send TX     │                      │
   │                        │─────────────────────────────────────────────> │
   │                        │                        │                      │
   │                        │  6. TX receipt         │                      │
   │                        │<─────────────────────────────────────────────│
   │  Anchored! TX: 0xbb... │                        │                      │
   │<───────────────────────│                        │                      │
   │                        │                        │                      │
   │  7. Verify later       │                        │                      │
   │  swarm-prov-upload     │                        │                      │
   │  chain verify 9f86...  │                        │                      │
   │───────────────────────>│                        │                      │
   │                        │  8. Query contract     │                      │
   │                        │  (free, no gas)        │                      │
   │                        │─────────────────────────────────────────────>│
   │                        │                        │                      │
   │                        │  9. Owner, timestamp   │                      │
   │                        │<─────────────────────────────────────────────│
   │  Verified: anchored    │                        │                      │
   │<───────────────────────│                        │                      │
```

**CLI commands:**
```bash
# 1. Upload to Swarm
swarm-prov-upload upload --file data.txt
# Output: Swarm Reference Hash: abc123...  (the Swarm reference)

# 2. Compute the data hash: the SHA-256 of the file (upload --verbose prints the same value as "SHA256 Hash:")
shasum -a 256 data.txt        # or: sha256sum data.txt
# Output: 9f86d081...  data.txt

# 3. Anchor the data hash on-chain, with the Swarm reference linked
swarm-prov-upload chain anchor 9f86d081... --storage-ref abc123...

# 4. Verify anytime later
swarm-prov-upload chain verify 9f86d081...

# 5. Get full provenance record, or find it by the Swarm reference
swarm-prov-upload chain get 9f86d081... --json
swarm-prov-upload chain lookup abc123...
```

## Transformation lineage

Track how data evolves through transformations. Each transformation links an original hash to a derived hash with a description.

On contract v2 and later, the CLI reads the links from the contract state. Use contract v3 or v4 with this CLI; the base-sepolia preset is v4. On contract v1 and v2, the commands that read a record do not work: `chain get`, `chain get --follow`, `chain verify`, `chain lookup`, `chain status` without `--set`, `chain protect` and `chain anchor` ([#281](https://github.com/datafund/swarm_provenance_CLI/issues/281)). See [Contract versions](chain-setup.md#contract-versions).

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        Transformation Lineage Flow                          │
└──────────────────────────────────────────────────────────────────────────────┘

  On-chain records:

  ┌─────────────────────┐     transform()      ┌─────────────────────┐
  │  Original Dataset   │─────────────────────>│  Anonymized Dataset │
  │  hash: aaa...       │  "Removed PII"       │  hash: bbb...       │
  │  type: dataset      │                      │  type: dataset      │
  │  owner: 0x742d...   │                      │  owner: 0x742d...   │
  │  status: ACTIVE     │                      │  status: ACTIVE     │
  │                     │                      │                     │
  │  transformations:   │                      │  transformations:   │
  │   -> bbb... Removed │                      │   -> ccc... Aggre-  │
  │      PII            │                      │      gated by region│
  └─────────────────────┘                      └──────────┬──────────┘
                                                          │
                                                          │  transform()
                                                          │  "Aggregated by region"
                                                          ▼
                                               ┌─────────────────────┐
                                               │  Aggregated Report  │
                                               │  hash: ccc...       │
                                               │  type: report       │
                                               │  owner: 0x742d...   │
                                               │  status: ACTIVE     │
                                               │                     │
                                               │  transformations:   │
                                               │   (none)            │
                                               └─────────────────────┘

  Walking the chain with get_provenance_chain("aaa..."):
  Returns: [record_aaa, record_bbb, record_ccc]
```

**CLI commands:**
```bash
# 1. Anchor original dataset
swarm-prov-upload chain anchor aaa... --type dataset

# 2. Process data, upload result, then record the transformation
swarm-prov-upload chain transform aaa... bbb... --description "Removed PII"

# 3. Further transform and record
swarm-prov-upload chain anchor bbb... --type dataset
swarm-prov-upload chain transform bbb... ccc... --description "Aggregated by region"

# 4. View the record of the original
swarm-prov-upload chain get aaa...
# Shows: transformations -> bbb... "Removed PII"

# 5. Walk the full transformation chain
swarm-prov-upload chain get aaa... --follow
# Shows all records: aaa -> bbb -> ccc

# 6. Limit walk depth
swarm-prov-upload chain get aaa... --follow --depth 1
# Shows only: aaa -> bbb (stops at depth 1)
```

**Python API for chain walking:**
```python
from swarm_provenance_cli.core.chain_client import ChainClient

client = ChainClient()
chain = client.get_provenance_chain("aaa...")  # max_depth: 0 to 50, default 10
# Returns [record_aaa, record_bbb, record_ccc]
# Raises ChainConnectionError or ChainError if a read fails during the walk
# (the max_depth range, the default of 10 and the fail-closed walk are
#  new in v0.13.0)

for record in chain:
    print(f"{record.data_hash[:12]}... ({record.data_type})")
    for t in record.transformations:
        print(f"  -> {t.new_data_hash[:12]}... {t.description}")
```

## Access logging

Record and audit who accessed what data. Each access call is a transaction, creating an immutable audit trail.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                          Access Logging Flow                                │
└──────────────────────────────────────────────────────────────────────────────┘

  Data Consumer A                CLI                         Base Chain
       │                          │                              │
       │  Download data           │                              │
       │  from Swarm              │                              │
       │                          │                              │
       │  Record access           │                              │
       │  chain access 9f86d0...  │                              │
       │─────────────────────────>│                              │
       │                          │  recordAccess(9f86d0, 0xA)   │
       │                          │  (sign + send tx)            │
       │                          │─────────────────────────────>│
       │                          │                              │  Stored:
       │                          │  TX receipt                  │  accessors += [0xA]
       │                          │<─────────────────────────────│
       │  Access recorded!        │                              │
       │<─────────────────────────│                              │

  Data Consumer B                 │                              │
       │                          │                              │
       │  chain access 9f86d0...  │                              │
       │─────────────────────────>│                              │
       │                          │  recordAccess(9f86d0, 0xB)   │
       │                          │─────────────────────────────>│
       │                          │                              │  Stored:
       │                          │  TX receipt                  │  accessors += [0xB]
       │                          │<─────────────────────────────│
       │  Access recorded!        │                              │
       │<─────────────────────────│                              │

  Data Owner                      │                              │
       │                          │                              │
       │  Audit: who accessed?    │                              │
       │  chain get 9f86d0...     │                              │
       │─────────────────────────>│                              │
       │                          │  getDataRecord(9f86d0)       │
       │                          │  (free read, no gas)         │
       │                          │─────────────────────────────>│
       │                          │                              │
       │                          │  { accessors: [0xA, 0xB] }  │
       │                          │<─────────────────────────────│
       │  Accessors (2):          │                              │
       │   - 0xA (Consumer A)     │                              │
       │   - 0xB (Consumer B)     │                              │
       │<─────────────────────────│                              │
```

**Key properties:**
- Access logging is **idempotent** — recording the same accessor twice is safe
- Write operations (recording access) require gas
- Read operations (auditing who accessed) are free
- The accessor address is the wallet that signed the transaction

**CLI commands:**
```bash
# Record that you accessed data
swarm-prov-upload chain access 9f86d0...

# Audit: see who accessed the data
swarm-prov-upload chain get 9f86d0...
# Output includes:
#   Accessors (2):
#     - 0x742d...fE00
#     - 0x8bC3...a1B2
```

## Data lifecycle (status management)

Data goes through lifecycle states. Status changes are recorded on-chain.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                          Data Lifecycle States                               │
└──────────────────────────────────────────────────────────────────────────────┘

                    anchor()
                 ┌────────────┐
                 ▼            │
          ┌─────────────┐     │
          │   ACTIVE     │ ◄──┘
          │   (status=0) │
          │              │
          │  Data is live│
          │  and access- │
          │  ible        │
          └──────┬───────┘
                 │
        set_status(1)     set_status(2)
        ┌────────┘             └─────────┐
        ▼                                ▼
 ┌─────────────┐                  ┌─────────────┐
 │  RESTRICTED  │                  │   DELETED    │
 │  (status=1) │                  │  (status=2) │
 │              │                  │              │
 │  Access is   │                  │  Logically   │
 │  restricted  │                  │  deleted     │
 └──────┬───────┘                  └──────┬───────┘
        │                                 │
        │  set_status(0)                  │  set_status(0)
        └─────────┐              ┌────────┘
                  ▼              ▼
           ┌─────────────┐
           │   ACTIVE     │
           │   (status=0) │
           └─────────────┘

  All transitions are bidirectional.
  Only the data owner (or authorized delegate) can change status.
  Status changes are recorded on-chain and auditable.
```

**CLI commands:**
```bash
# Query current status
swarm-prov-upload chain status 9f86d0...

# Set status
swarm-prov-upload chain status 9f86d0... --set restricted
swarm-prov-upload chain status 9f86d0... --set deleted
swarm-prov-upload chain status 9f86d0... --set active
```

**Python API:**
```python
from swarm_provenance_cli.core.chain_client import ChainClient

client = ChainClient()

# Restrict access
client.set_status("9f86d0...", status=1)  # RESTRICTED

# Logically delete
client.set_status("9f86d0...", status=2)  # DELETED

# Reactivate
client.set_status("9f86d0...", status=0)  # ACTIVE
```

## Ownership and delegation

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                     Ownership & Delegation Model                            │
└──────────────────────────────────────────────────────────────────────────────┘

  Owner (0xAlice)                                    Delegate (0xBob)
       │                                                   │
       │  1. Authorize Bob as delegate                     │
       │  set_delegate(0xBob, authorized=True)             │
       │─────────────────────────────────────────────────> │
       │                                                   │
       │                                                   │  2. Bob can now anchor
       │                                                   │  on behalf of Alice
       │                                                   │  anchor_for(hash, 0xAlice)
       │                              ┌────────────────────│
       │                              │                    │
       │                              ▼                    │
       │                    ┌─────────────────┐            │
       │                    │  On-chain record │            │
       │                    │  owner: 0xAlice  │            │
       │                    │  (not 0xBob)     │            │
       │                    └─────────────────┘            │
       │                                                   │
       │  3. Transfer ownership to Carol                   │
       │  transfer_ownership(hash, 0xCarol)                │
       │───────────────────────┐                           │
       │                       ▼                           │
       │             ┌─────────────────┐                   │
       │             │  On-chain record │                   │
       │             │  owner: 0xCarol  │                   │
       │             └─────────────────┘                   │
       │                                                   │
       │  4. Revoke Bob's delegation                       │
       │  set_delegate(0xBob, authorized=False)            │
       │─────────────────────────────────────────────────> │
       │                                                   │  Bob can no longer
       │                                                   │  act on Alice's behalf
```

**CLI commands:**
```bash
# Authorize Bob as delegate
swarm-prov-upload chain delegate 0xBob... --authorize

# Bob anchors on behalf of Alice
swarm-prov-upload chain anchor <data_hash> --owner 0xAlice...

# Transfer ownership to Carol
swarm-prov-upload chain transfer <data_hash> --to 0xCarol...

# Revoke Bob's delegation
swarm-prov-upload chain delegate 0xBob... --revoke
```

**Python API:**
```python
from swarm_provenance_cli.core.chain_client import ChainClient

# Alice's client
alice_client = ChainClient()

# Authorize Bob as delegate
alice_client.set_delegate("0xBob...", authorized=True)

# Bob anchors on behalf of Alice
bob_client = ChainClient(private_key="0xBob_key...")
bob_client.anchor_for("9f86d0...", owner="0xAlice...")
# Record shows owner = 0xAlice, not 0xBob

# Transfer ownership to Carol
alice_client.transfer_ownership("9f86d0...", new_owner="0xCarol...")

# Revoke Bob's delegation
alice_client.set_delegate("0xBob...", authorized=False)
```

## Transaction cost summary

| Operation | Type | Gas Cost | Notes |
|-----------|------|----------|-------|
| `anchor` | Write | ~95,000 | One-time registration |
| `transform` | Write | ~80,000 | Links original to derived |
| `access` | Write | ~65,000 | Idempotent per accessor |
| `set_status` | Write | ~45,000 | Status change |
| `transfer_ownership` | Write | ~50,000 | Owner change |
| `set_delegate` | Write | ~45,000 | Authorize/revoke |
| `merge_transform` | Write | ~120k + ~30k/source | N-to-1 merge (2-50 sources, contract v2 and later) |
| `batch_anchor` | Write | ~95k + ~60k/item | Up to 50 per batch |
| `batch_access` | Write | ~65k + ~45k/item | Up to 100 per batch |
| `verify` | Read | Free | No gas |
| `get` | Read | Free | No gas |
| `balance` | Read | Free | No gas |
| `get_provenance_chain` | Read | Free | Follows transformation links |

Gas costs are estimates on Base chain. At typical gas prices (~0.001 gwei), each write operation costs fractions of a cent.

## Data protection pattern

The `chain protect` command combines multiple steps into a single atomic-intent workflow: replace sensitive data with a clean version and restrict the original.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        Data Protection Workflow                             │
└──────────────────────────────────────────────────────────────────────────────┘

  Manual steps (4 commands):            chain protect (1 command):

  1. chain anchor <new>                 chain protect <orig> <new> \
  2. chain transform <orig> <new> \       --anchor-new \
       --description "..."                --description "Removed PII"
  3. chain status <orig> --set restricted
  4. chain verify <orig>                Does all 4 steps automatically:
                                        1. Verify original is ACTIVE
                                        2. Anchor new hash (--anchor-new)
                                        3. Record transformation
                                        4. Restrict original
```

**CLI commands:**
```bash
# Full protect workflow (new hash already anchored)
swarm-prov-upload chain protect aaa... bbb... --description "Removed PII"

# Protect with auto-anchor of new hash
swarm-prov-upload chain protect aaa... bbb... --anchor-new --description "Redacted"

# Protect with custom data type for the new hash
swarm-prov-upload chain protect aaa... bbb... --anchor-new --type dataset -d "Anonymized"

# JSON output includes all sub-operation results
swarm-prov-upload chain protect aaa... bbb... --json
```

**Equivalent manual steps:**
```bash
# 1. Upload the clean version
swarm-prov-upload upload --file clean-data.txt
# Output: bbb...

# 2. Anchor it
swarm-prov-upload chain anchor bbb... --type dataset

# 3. Record the transformation link
swarm-prov-upload chain transform aaa... bbb... --description "Removed PII"

# 4. Restrict the original
swarm-prov-upload chain status aaa... --set restricted

# Alternatively, steps 3+4 in one command:
swarm-prov-upload chain transform aaa... bbb... --restrict-original -d "Removed PII"
```

## Merge transformation (N-to-1)

Combine multiple data sources into one. Unlike `transform` (1-to-1), `merge` links 2-50 source hashes to a single new hash. Merge needs contract v2 or later, because contract v1 has no `recordMergeTransformation` (see [Contract versions](chain-setup.md#contract-versions)).

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                       Merge Transformation Flow                             │
└──────────────────────────────────────────────────────────────────────────────┘

  On-chain records:

  ┌─────────────────────┐
  │  Dataset A           │
  │  hash: aaa...        │──────────┐
  │  type: survey-data   │          │
  │  status: ACTIVE      │          │  merge_transform()
  └─────────────────────┘          │  "Combined survey regions"
                                    │
  ┌─────────────────────┐          │       ┌─────────────────────┐
  │  Dataset B           │          ├──────>│  Merged Dataset      │
  │  hash: bbb...        │──────────┘       │  hash: mmm...        │
  │  type: survey-data   │                  │  type: merged-dataset │
  │  status: ACTIVE      │                  │  owner: 0x742d...    │
  └─────────────────────┘                  │  status: ACTIVE      │
                                            └─────────────────────┘

  Key differences from transform:
  - Multiple sources (2-50) instead of one
  - New hash is auto-registered by the contract
  - All source hashes must already be anchored
```

**CLI commands:**
```bash
# 1. Anchor both source datasets
swarm-prov-upload chain anchor aaa... --type survey-data
swarm-prov-upload chain anchor bbb... --type survey-data

# 2. Record the merge
swarm-prov-upload chain merge aaa... bbb... mmm... --description "Combined survey regions"

# 3. Merge with custom type
swarm-prov-upload chain merge aaa... bbb... mmm... --type "combined-dataset" -d "Merged"

# 4. Verify the merged hash is registered
swarm-prov-upload chain verify mmm...

# 5. View the merged record
swarm-prov-upload chain get mmm... --json
```

**Python API:**
```python
from swarm_provenance_cli.core.chain_client import ChainClient

client = ChainClient()

# Anchor sources
client.anchor("aaa...", data_type="survey-data")
client.anchor("bbb...", data_type="survey-data")

# Record merge
result = client.merge_transform(
    source_hashes=["aaa...", "bbb..."],
    new_hash="mmm...",
    description="Combined survey regions",
    new_data_type="combined-dataset",
)
print(f"TX: {result.tx_hash}, Gas: {result.gas_used}")
```

## Depth-limited chain traversal

The `--follow` flag on `chain get` walks the full transformation chain using breadth-first search. Use `--depth` to limit how deep it goes.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        Depth-Limited Traversal                              │
└──────────────────────────────────────────────────────────────────────────────┘

  Chain: A ──> B ──> C ──> D

  --follow              Returns: [A, B, C, D]     (up to 10 levels; new in v0.13.0)
  --follow --depth 2    Returns: [A, B, C]         (stops at depth 2)
  --follow --depth 1    Returns: [A, B]            (stops at depth 1)
  (no --follow)         Returns: A                 (single record, no chain)
```

**Default behavior:**
- `--depth` accepts 1 to 50. Other values are rejected with a usage error (exit code 2). New in v0.13.0.
- Without `--depth`: traverses up to 10 levels. New in v0.13.0.
- `--depth` without `--follow`: warns and is ignored
- Cycles are detected and skipped (visited set prevents infinite loops)
- The walk fails closed: if any read fails during the walk (an RPC error, or a linked hash that reads as not registered), the command prints an error and exits with code 1. It never prints a partial chain. New in v0.13.0.
- Each record in `--json` output has a `parents` list with the hashes it was derived from. Records at the depth limit are not expanded, so their `parents` is `null`. New in v0.13.0.
- The walk follows links in both directions: to the records derived from a record and to the records it was derived from. So the list can hold parents, children, and other sources of a child (co-sources). The table labels each record by its relation to the queried record, not by its position ([#316](https://github.com/datafund/swarm_provenance_CLI/issues/316)); see [Reading the --follow table](#reading-the---follow-table).

### Reading the --follow table

Each record's label gives its relation to the queried record `[1]`, from the transformation links that the walk read. Each record also lists its links: `Derived from` (the records it was made from) and `Derived into` (the records made from it), with the description recorded for each transformation.

| Label | Meaning |
|-------|---------|
| `Queried` | The hash you passed. |
| `Parent` | The queried record was derived from this record directly. |
| `Ancestor` | The queried record was derived from this record through other records. |
| `Child` | This record was derived from the queried record directly. |
| `Descendant` | This record was derived from the queried record through other records. |
| `Ancestor and descendant (cycle)` | The links form a cycle through both records. |
| `Co-source of [k]` | Not shown, by the links the walk read, to be an ancestor or descendant of the queried record, but a direct source of record `k`, which was derived from the queried record. For example, another input of a merge. |
| `Also derived from [k]` | Not shown, by the links the walk read, to be an ancestor or descendant of the queried record, but derived directly from record `k`, an ancestor of the queried record. For example, another output of the queried record's parent. |
| `Related via [k]` | None of the above is shown by the links the walk read. Record `k` is the first listed record it has a link with. |

A label states only what the links read by the walk show. Records at the depth limit are not expanded: their `Derived from` line says `not read (depth limit)`. A link to a record that the walk did not reach is marked `(not walked)`. Because their parents are not read, records at the depth limit can hide ancestry: a record labelled `Co-source of [k]`, `Also derived from [k]` or `Related via [k]` may still be an ancestor or descendant of the queried record through links the walk did not read. A larger `--depth` may turn such a label into `Ancestor` or `Descendant`.

Example: `raw` was transformed into `cleaned`, then `cleaned`, `analyze.py` and `environment.txt` were merged into `summary`. Querying `cleaned`:

```
Provenance Chain (5 records):
═══════════════════════════════════
Labels give each record's relation to the queried record [1], as shown by the links read (a larger --depth can reveal more); "Derived from" and "Derived into" list its recorded transformations.

┌─── [1] Queried ───
│  Hash:   (cleaned)
│  ...
│  Derived from: [3] (raw): clean
│  Derived into: [2] (summary): analyze
└────────────────────────────

┌─── [2] Child ───
│  Hash:   (summary)
│  ...
│  Derived from: [1] (cleaned): analyze
│                [4] (analyze.py): analyze
│                [5] (environment.txt): analyze
│  Derived into: none
└────────────────────────────

┌─── [3] Parent ───            (raw)
┌─── [4] Co-source of [2] ───  (analyze.py)
┌─── [5] Co-source of [2] ───  (environment.txt)
```

Before [#316](https://github.com/datafund/swarm_provenance_CLI/issues/316), the table labelled record `[1]` "Original" and every other record "Derived", so in this example the parent `raw` was labelled "Derived".

**CLI commands:**
```bash
# Walk full chain
swarm-prov-upload chain get aaa... --follow

# Limit to 2 levels
swarm-prov-upload chain get aaa... --follow --depth 2

# JSON output includes the chain array, "count" (the number of records in the chain) and "root" (the hash you passed)
swarm-prov-upload chain get aaa... --follow --json
# Output: {"chain": [...], "count": 4, "depth": 4, "root": "aaa..."}
# Each record in "chain" has "parents": [...], or null at the depth limit
```

In `--follow --json` output, `count` is the number of records. `depth` has the same value: it is a deprecated alias of `count`, kept for existing scripts, and is not a path length. Use `count`. `count` is new, and `depth` deprecated, after v0.14.0 ([#316](https://github.com/datafund/swarm_provenance_CLI/issues/316)).

`chain get <hash> --json` without `--follow` also fills `parents`, after v0.14.0 ([#316](https://github.com/datafund/swarm_provenance_CLI/issues/316)): one hash for a transform, one per source for a merge, and `[]` for a record that was not derived. This costs one extra contract read. If that read fails, the command still prints the record with `"parents": null`, prints a warning on stderr, and exits 0. `null` there means the parents were not read; it never means "no parents". The text output of `chain get <hash>` does not read parents.

## Error recovery

### Partial failures in Protect

The `chain protect` command runs multiple operations sequentially. If a later step fails, earlier steps have already been committed on-chain.

| Step Failed | What Happened | Recovery |
|------------|---------------|----------|
| Step 1 (verify) | Nothing committed | Fix preconditions and retry |
| Step 2 (anchor new) | Nothing committed | Fix anchor issue and retry |
| Step 3 (transform) | New hash may be anchored | Record transform manually |
| Step 4 (restrict) | Transform recorded, original still ACTIVE (or the restrict transaction may still be mined, exit 3) | Restrict manually; after exit 3, run the printed `chain wait` command first |

If a step fails, the command lists the steps that were recorded before it, with their transaction hashes, and prints the error of the failed step. It exits 1, or 3 when the failed step's transaction may still be mined (see [Exit codes](#exit-codes)). Exit code 3, the `chain wait` command, and the `receipt_timeout` error with its `wait_command` field are new in v0.13.0.

**If restrict fails after transform (exit 1):**
```bash
# Transformation recorded.
#
# Completed before the failure:
#   Transform: tx 0xb2b2...
#     Explorer: https://...
# ERROR: Failed to restrict original: Transaction reverted (status=0)
#   Transaction: 0xe5e5...
#   Restrict manually: swarm-prov-upload chain status aaa... --set restricted

# Run the suggested command:
swarm-prov-upload chain status aaa... --set restricted
```

**If the restrict transaction may still be mined (exit 3):** do not restrict manually yet. Run the printed `chain wait` command first. If it confirms the transaction (exit 0), the original is restricted and nothing else is needed. Restrict manually only when `chain wait` reports that the transaction reverted, was not recorded or was replaced.
```bash
# ERROR: Failed to restrict original. Not confirmed yet. The transaction was sent, but no receipt
#   arrived within 120 seconds. It may still be mined: do not run the write again.
#   Wait for it: swarm-prov-upload --chain base-sepolia chain wait 0xe5e5... --event DataStatusChanged
#   Transaction: 0xe5e5...
#   ...
#   After you have checked the transaction, restrict manually: swarm-prov-upload chain status aaa... --set restricted

swarm-prov-upload --chain base-sepolia chain wait 0xe5e5... --event DataStatusChanged
```

The printed `chain wait` command repeats the chain settings that were active, so it checks the same chain when you run it in another shell or folder. It always includes `--chain <name>` for `base-sepolia` and `base`. It includes `--chain-rpc <url>` only when a custom RPC URL is active and the URL is safe to print: just a scheme, a host and an optional port, with no path, query, fragment or user name and password, because those can hold an API key. When a setting cannot go into the command, a note follows the "Wait for it:" line and says which environment variable to set before you run it, and where the value came from (`--chain-rpc`, the environment, or the settings file). The note names `CHAIN_RPC_URL` when the URL is not shown, `CHAIN_RPC_URLS` when fallback RPC URLs are set (they replace the preset fallbacks; their values are never shown), `CHAIN_CONTRACT` when a contract other than the preset is set, and `CHAIN_NAME` for a chain that `--chain` does not accept, such as `localhost`. The RPC URL itself is never printed in that case. Versions 0.15.0 and earlier print `swarm-prov-upload chain wait ...` without these options: add `--chain` yourself when you run it.

**JSON output for partial failures:** `failed_step` names the step. A step whose transaction was sent but is not confirmed has its error under `unconfirmed`; any other failure has it under `error`.
```json
{
  "transform": { "tx_hash": "0x...", ... },
  "restrict": null,
  "partial_failure": true,
  "failed_step": "restrict",
  "unconfirmed": {
    "error": "receipt_timeout",
    "tx_hash": "0x...",
    "explorer_url": "https://...",
    "contract_address": "0x...",
    "event": "DataStatusChanged",
    "expected_count": 1,
    "reason": "...",
    "timeout": 120,
    "wait_command": "swarm-prov-upload --chain base-sepolia chain wait 0x... --event DataStatusChanged",
    "wait_command_note": null
  }
}
```

### Common error scenarios

| Error | Cause | Fix |
|-------|-------|-----|
| `not registered on-chain` | Hash not anchored | `chain anchor <hash>` first |
| `expected ACTIVE` | Original is RESTRICTED/DELETED | Set to ACTIVE first or use different hash |
| `Transaction failed: reverted` | Not the owner or not authorized | Check owner with `chain get <hash>` |
| `Cannot connect to chain` | RPC node unreachable | Check `CHAIN_RPC_URL` or network config |
| `Outcome unknown` | The transaction may have been sent, and it is not known whether it was mined: the RPC connection failed after the send, the RPC answered the send with "already known", "Known transaction" or "nonce too low", or the RPC answered the receipt lookup with an error | Wait with the printed `chain wait` command, or check the transaction in the explorer, before you run the command again |
| `Not confirmed yet` | No receipt arrived within 120 seconds; the transaction may still be mined | Run the printed `chain wait <tx_hash> --event <name>` command. Do not run the write again |
| `Replaced` | Another transaction with the same nonce from the same address was mined instead | Check the record with `chain get <hash>` before you run the command again. For `chain delegate`, check the delegate state or the transaction in the explorer |

### Exit codes

These exit codes apply to every chain command, including the composite commands `chain protect` and `chain transform --restrict-original`, where the code is that of the step that failed.

| Exit code | Meaning | JSON `error` (with `--json`) |
|-----------|---------|------------------------------|
| 0 | Success | (no error) |
| 1 | Error: hash not found, transaction reverted, not recorded, not verified, replaced, transaction not found (`chain wait`), connection error, a `CHAIN_GAS_LIMIT` that is not a whole number of at least 21000 (chain writes run without `--gas`) | `transaction_failed`, `not_recorded`, `not_verified`, `replaced`, `not_found`, `invalid_gas_limit`, and others |
| 2 | Usage error: an option or argument is not valid, for example `--gas` below 21000 | (no JSON) |
| 3 | The transaction may have been sent and may still be mined: receipt timeout, or outcome unknown. Do not run the command again; wait with `chain wait`, or check the transaction in the explorer. `chain wait` also exits 3 when the RPC answers the receipt lookup with an error (`outcome_unknown`), and when it cannot reach any RPC, because the transaction may still be pending | `receipt_timeout`, `outcome_unknown`, `connection_failed` (`chain wait` only) |

In the JSON output of a composite command, the error object of an unconfirmed step is under `unconfirmed`.

### Resume a wait: `chain wait`

```bash
swarm-prov-upload chain wait <tx_hash>                                  # receipt status only
swarm-prov-upload chain wait <tx_hash> --event DataRegistered           # also require the event
swarm-prov-upload chain wait <tx_hash> --event DataRegistered --count 3 # batch write
swarm-prov-upload chain wait <tx_hash> --timeout 300 --json
```

`chain wait` waits for the receipt of a sent transaction and runs the same checks as a write: the receipt status, the contract's events when `--event` is given, and the replaced check after a timeout. It sends nothing and needs no wallet key, and it uses the fallback RPCs. For a hash the RPC does not know, it waits until `--timeout`, and then reports `not_found` (exit 1). If the RPC answers the receipt lookup with an error, such as a rate limit (-32005), it reports "Outcome unknown" (`outcome_unknown`) and exits 3. If no RPC can be reached during the wait, it exits 3, because the transaction may still be pending, and with `--json` prints `{"error": "connection_failed", "message": ..., "tx_hash": ..., "explorer_url": ..., "wait_command": "swarm-prov-upload --chain base-sepolia chain wait 0x... --event ...", "wait_command_note": null}`. Success output in JSON:

```json
{
  "tx_hash": "0x...",
  "block_number": 12345679,
  "gas_used": 95000,
  "status": 1,
  "explorer_url": "https://...",
  "event": "DataRegistered",
  "emitted_count": 1
}
```

`event` and `emitted_count` are `null` without `--event`.
