from enum import IntEnum

from pydantic import BaseModel, Field, PrivateAttr, ValidationError, field_validator, model_validator
from typing import Any, Dict, Optional, List

class ProvenanceMetadata(BaseModel):
    """
     Defines the structure for the metadata JSON that wraps
     the base64-encoded provenance data.
    """
    data: str = Field(description="Base64 encoded string of the original provenance file content.")
    content_hash: str = Field(description="SHA256 hash of the original, raw provenance file content.")
    stamp_id: str = Field(description="Swarm Postage Stamp ID used for this upload.")
    provenance_standard: Optional[str] = Field(default=None, description="Identifier for the provenance standard used (e.g., 'PROV-O').")
    encryption: Optional[str] = Field(default=None, description="Details about encryption scheme, if any, used on ORIGINAL data.")



class RawProvenanceMetadata(BaseModel):
    """
     A raw record: `data` holds a JSON value (object, array, number, boolean,
     null, or a string whose hash shows it is a JSON value) instead of base64.
     Its content_hash is the SHA-256 of the canonical JSON of `data`
     (see notary_utils.canonical_json_bytes), as the SDK writes it with
     `upload(content, { raw: true })`.
    """
    data: Any = Field(description="The document as a JSON value.")
    content_hash: str = Field(description="SHA256 hash of the canonical JSON of `data`.")
    stamp_id: str = Field(description="Swarm Postage Stamp ID used for this upload.")
    provenance_standard: Optional[str] = Field(default=None, description="Identifier for the provenance standard used (e.g., 'PROV-O').")
    encryption: Optional[str] = Field(default=None, description="Details about encryption scheme, if any, used on ORIGINAL data.")

# --- Gateway API Response Models ---

class StampDetails(BaseModel):
    """Details of a postage stamp batch."""
    batchID: str = Field(description="The batch ID (stamp ID)")
    utilization: Optional[int] = Field(default=None, description="Raw bucket fill level (not a percentage; may be null)")
    utilizationPercent: Optional[float] = Field(default=None, description="Utilization as a percentage (0-100), from the gateway; null when unknown")
    usable: Optional[bool] = Field(default=None, description="Whether the stamp is usable for uploads (null when the gateway cannot tell)")
    label: Optional[str] = Field(default=None, description="Optional label for the stamp")
    depth: int = Field(description="Stamp depth")
    amount: str = Field(description="Stamp amount (as string for large numbers)")
    bucketDepth: int = Field(description="Bucket depth")
    immutableFlag: Optional[bool] = Field(default=None, description="Whether the stamp is immutable (null when not available)")
    batchTTL: int = Field(description="Time to live in seconds")
    # Optional fields that may or may not be present depending on API version
    blockNumber: Optional[int] = Field(default=None, description="Block number when stamp was created")
    # Not sent by the gateway (its StampDetails has no `exists`); kept so code
    # that reads it keeps working. It is always None from the gateway.
    exists: Optional[bool] = Field(default=None, description="Not sent by the gateway; always None from it")
    start: Optional[int] = Field(default=None, description="Start block number")
    owner: Optional[str] = Field(default=None, description="Owner address")
    expectedExpiration: Optional[str] = Field(default=None, description="Expected expiration date")
    local: Optional[bool] = Field(default=None, description="Whether the batch is on this gateway's own Bee node")


class StampListResponse(BaseModel):
    """Response from listing all stamps."""
    stamps: List[StampDetails] = Field(default_factory=list, description="List of stamp batches")
    total_count: int = Field(default=0, description="Total number of stamps")


class StampPurchaseRequest(BaseModel):
    """Request body for purchasing a new stamp (gateway API)."""
    duration_hours: Optional[int] = Field(default=None, ge=24, description="Hours of validity (min 24, default 25)")
    size: Optional[str] = Field(default=None, description="Preset size: 'small', 'medium', or 'large'")
    depth: Optional[int] = Field(default=None, ge=16, le=32, description="Technical depth parameter (16-32)")
    label: Optional[str] = Field(default=None, description="Optional label for the stamp")
    amount: Optional[int] = Field(default=None, description="Legacy: PLUR amount (use duration_hours instead)")


class StampPurchaseResponse(BaseModel):
    """Response from purchasing a stamp."""
    batchID: str = Field(description="The newly created batch ID")
    message: Optional[str] = Field(default=None, description="Status message")


class StampExtensionRequest(BaseModel):
    """Request body for extending a stamp."""
    amount: int = Field(description="Amount of BZZ to add to the stamp")


class StampExtensionResponse(BaseModel):
    """Response from extending a stamp."""
    batchID: str = Field(description="The extended batch ID")
    message: Optional[str] = Field(default=None, description="Status message")
    expires_at: Optional[str] = Field(
        default=None,
        description="The expiry the gateway reported after the extension (UTC, ISO 8601): an "
                    "estimate from the stamp's TTL on the node at today's price, read right after "
                    "the top-up, so it may not include the extension yet; None if the gateway did "
                    "not report one",
    )

    @field_validator("expires_at", mode="before")
    @classmethod
    def _expires_at_text_only(cls, value):
        """A value that is not text is treated as not reported, so the extension still succeeds."""
        return value if isinstance(value, str) else None


class DataUploadResponse(BaseModel):
    """Response from uploading data."""
    reference: str = Field(description="Swarm reference hash")
    message: Optional[str] = Field(default=None, description="Status message")


class DataDownloadResponse(BaseModel):
    """Response from downloading data as JSON."""
    data: str = Field(description="Base64 encoded data")
    content_type: Optional[str] = Field(default=None, description="Content type of the data, if available")
    size: int = Field(description="Size of the data in bytes")
    reference: str = Field(description="Swarm reference hash")


class WalletResponse(BaseModel):
    """Response from wallet endpoint."""
    walletAddress: str = Field(description="Ethereum wallet address")
    bzzBalance: Optional[str] = Field(default=None, description="BZZ balance (as string for precision); null when the node does not report it")


class ChequebookResponse(BaseModel):
    """Response from chequebook endpoint."""
    chequebookAddress: str = Field(description="Chequebook contract address")
    availableBalance: Optional[str] = Field(default=None, description="Available balance; null when the node does not report it")
    totalBalance: Optional[str] = Field(default=None, description="Total balance; null when the node does not report it")


# --- x402 Payment Models ---

class X402PaymentOption(BaseModel):
    """A single payment option from the 402 response accepts array.

    An x402 v2 offer names its price `amount`; it is read into
    maxAmountRequired, so both shapes are paid and shown the same way (#248).
    """
    scheme: str = Field(description="Payment scheme (e.g., 'exact')")
    network: str = Field(description="Network identifier (e.g., 'base-sepolia', 'base')")
    maxAmountRequired: str = Field(description="Maximum payment amount in smallest units")
    resource: str = Field(description="Resource being paid for")
    description: Optional[str] = Field(default=None, description="Human-readable description")
    mimeType: Optional[str] = Field(default=None, description="MIME type of resource")
    payTo: str = Field(description="Address to pay to")
    maxTimeoutSeconds: Optional[int] = Field(default=None, description="Max timeout for payment")
    asset: Optional[str] = Field(default=None, description="Asset/token contract address")
    extra: Optional[dict] = Field(default=None, description="Additional provider-specific data")

    # How this offer is paid (#249): the x402 version of the 402 it came from,
    # and for v2 the 402's top-level resource. Private, so model_dump() and
    # the JSON outputs that list payment options do not change. Set by
    # X402PaymentRequirements; an option built on its own is an x402 v1 offer.
    _x402_version: int = PrivateAttr(default=1)
    _v2_resource: Optional[dict] = PrivateAttr(default=None)

    @property
    def x402_version(self) -> int:
        """The x402 version this offer is paid with: 1 (X-PAYMENT) or 2 (PAYMENT-SIGNATURE)."""
        return self._x402_version

    @property
    def v2_resource(self) -> Optional[dict]:
        """For an x402 v2 offer, the 402's top-level resource (url, description, mimeType)."""
        return dict(self._v2_resource) if self._v2_resource is not None else None

    @model_validator(mode="before")
    @classmethod
    def _v2_amount(cls, data):
        # x402 v2 calls the price `amount`. An offer that names two different
        # prices is refused: the prompt and the signer could read different ones.
        if isinstance(data, dict) and "amount" in data:
            if "maxAmountRequired" not in data:
                data = {**data, "maxAmountRequired": data["amount"]}
            elif data["maxAmountRequired"] != data["amount"]:
                raise ValueError("amount and maxAmountRequired differ")
        return data


class X402ResourceInfo(BaseModel):
    """The resource an x402 v2 payment is for: the top-level `resource` of a v2 402."""
    url: str = Field(description="URL of the resource")
    description: Optional[str] = Field(default=None, description="Human-readable description")
    mimeType: Optional[str] = Field(default=None, description="MIME type of the resource")


class X402PaymentRequirements(BaseModel):
    """Parsed from HTTP 402 response: the v1 body or the v2 PAYMENT-REQUIRED header (#248)."""
    accepts: List[X402PaymentOption] = Field(description="List of accepted payment options")
    error: Optional[str] = Field(default=None, description="Error message if present")
    x402Version: int = Field(default=1, description="x402 protocol version")
    resource: Optional[X402ResourceInfo] = Field(
        default=None, description="x402 v2: the resource every offer is for")

    @model_validator(mode="before")
    @classmethod
    def _v2_resource(cls, data):
        # A v2 offer has no resource of its own: it takes the top-level one.
        # A v1 offer keeps its own resource, description and mimeType.
        if not (isinstance(data, dict) and isinstance(data.get("accepts"), list)):
            return data
        resource = data.get("resource") if isinstance(data.get("resource"), dict) else {}
        shared = {key: resource.get(name) for key, name in
                  (("resource", "url"), ("description", "description"), ("mimeType", "mimeType"))
                  if resource.get(name) is not None}
        if data.get("x402Version") == 2:
            # Read as the gateway's PaymentRequirementsV2 reads it (#249): it
            # drops an offer's own resource, description and mimeType, so the
            # top-level resource is used. The price is `amount` only: a
            # maxAmountRequired never stands in for it, and one that differs
            # is refused (X402PaymentOption).
            accepts = []
            for offer in data["accepts"]:
                if isinstance(offer, dict):
                    if "amount" not in offer:
                        raise ValueError("an x402 v2 offer has no amount")
                    offer = {**{k: v for k, v in offer.items()
                                if k not in ("resource", "description", "mimeType")}, **shared}
                accepts.append(offer)
            return {**data, "accepts": accepts}
        if shared:
            data = {**data, "accepts": [{**shared, **offer} if isinstance(offer, dict) else offer
                                        for offer in data["accepts"]]}
        return data

    @model_validator(mode="after")
    def _mark_offers(self):
        # Each offer knows how it is paid (#249): a v2 offer is signed into
        # PAYMENT-SIGNATURE with the 402's resource, a v1 offer into X-PAYMENT.
        resource = (self.resource.model_dump(exclude_none=True)
                    if self.x402Version == 2 and self.resource is not None else None)
        for offer in self.accepts:
            offer._x402_version = self.x402Version
            offer._v2_resource = resource
        return self


class X402PaymentAuthorization(BaseModel):
    """Authorization data for payment signature."""
    from_address: str = Field(alias="from", description="Payer wallet address")
    to: str = Field(description="Recipient address")
    value: str = Field(description="Payment amount in smallest units")
    validAfter: int = Field(default=0, description="Timestamp after which payment is valid")
    validBefore: int = Field(description="Timestamp before which payment is valid")
    nonce: str = Field(description="Unique nonce for this payment")


class X402PaymentPayload(BaseModel):
    """Payload for X-PAYMENT header."""
    x402Version: int = Field(default=1, description="x402 protocol version")
    scheme: str = Field(default="exact", description="Payment scheme")
    network: str = Field(description="Network identifier")
    payload: dict = Field(description="Contains signature and authorization data")


class X402PaymentPayloadV2(BaseModel):
    """Payload for the x402 v2 PAYMENT-SIGNATURE header (#249).

    `accepted` is the offer as the gateway sent it (scheme, network, asset,
    amount, payTo, maxTimeoutSeconds, extra); `resource` is the 402's
    top-level resource. v2 has no top-level scheme or network.
    """
    x402Version: int = Field(default=2, description="x402 protocol version (2)")
    payload: dict = Field(description="Contains signature and authorization data")
    accepted: dict = Field(description="The accepted offer, copied from the 402")
    resource: Optional[dict] = Field(default=None, description="The resource paid for")


class X402PaymentResponse(BaseModel):
    """The payment receipt: the X-PAYMENT-RESPONSE (v1) or PAYMENT-RESPONSE (v2) header."""
    success: bool = Field(description="Whether the payment was successful")
    errorReason: Optional[str] = Field(default=None, description="Error reason if payment failed")
    transaction: Optional[str] = Field(default=None, description="Transaction hash if successful")
    network: Optional[str] = Field(default=None, description="Network the payment was made on")
    payer: Optional[str] = Field(default=None, description="Address of the payer")


# --- Stamp Pool Models ---

class PoolStatusResponse(BaseModel):
    """Response from pool status endpoint."""
    enabled: bool = Field(description="Whether the stamp pool is enabled")
    reserve_config: Dict[str, int] = Field(description="Target reserve levels by depth")
    current_levels: Dict[str, int] = Field(description="Current stamp counts by depth")
    available_stamps: Dict[str, List[str]] = Field(description="Available batch IDs by depth")
    total_stamps: int = Field(description="Total number of stamps in pool")
    low_reserve_warning: bool = Field(description="True if pool is below target reserve")
    last_check: Optional[str] = Field(default=None, description="ISO timestamp of last maintenance check")
    next_check: Optional[str] = Field(default=None, description="ISO timestamp of next scheduled check")
    errors: List[str] = Field(default_factory=list, description="Any errors from last check")


class AcquireStampRequest(BaseModel):
    """Request body for acquiring stamp from pool."""
    size: Optional[str] = Field(default=None, description="Preferred size: 'small', 'medium', 'large'")
    depth: Optional[int] = Field(default=None, description="Specific depth (overrides size)")


class AcquireStampResponse(BaseModel):
    """Response from pool acquire endpoint."""
    success: bool = Field(description="Whether acquisition was successful")
    batch_id: Optional[str] = Field(default=None, description="Acquired stamp batch ID")
    depth: Optional[int] = Field(default=None, description="Depth of acquired stamp")
    size_name: Optional[str] = Field(default=None, description="Size name of acquired stamp")
    message: str = Field(description="Status message")
    fallback_used: bool = Field(description="True if a larger stamp was substituted")


class PoolStampInfo(BaseModel):
    """Information about a stamp in the pool."""
    batch_id: str = Field(description="Stamp batch ID")
    depth: int = Field(description="Stamp depth")
    size_name: str = Field(description="Size name (small/medium/large)")
    created_at: str = Field(description="ISO timestamp when stamp was created")
    ttl_at_creation: int = Field(description="TTL in seconds at creation time")


class StampHealthIssue(BaseModel):
    """A health issue (error or warning) for a stamp."""
    code: str = Field(description="Issue code (e.g., 'EXPIRED', 'LOW_TTL')")
    message: str = Field(description="Human-readable message")
    suggestion: Optional[str] = Field(default=None, description="The gateway's suggestion to fix the issue")
    details: Optional[Dict] = Field(default=None, description="Additional details")


class StampHealthCheckResponse(BaseModel):
    """Response from stamp health check endpoint."""
    stamp_id: str = Field(description="The stamp batch ID")
    can_upload: bool = Field(description="Whether the stamp can be used for uploads")
    errors: List[StampHealthIssue] = Field(default_factory=list, description="Blocking issues")
    warnings: List[StampHealthIssue] = Field(default_factory=list, description="Non-blocking warnings")
    status: Optional[Dict] = Field(default=None, description="Detailed status metrics")


# --- Notary Signing Models ---

class NotaryInfoResponse(BaseModel):
    """Response from GET /api/v1/notary/info endpoint."""
    enabled: bool = Field(description="Whether notary signing is enabled on this gateway")
    available: bool = Field(description="Whether notary signing is currently available (enabled + configured)")
    address: Optional[str] = Field(default=None, description="Ethereum address of the notary signer")
    message: Optional[str] = Field(default=None, description="Human-readable status message")


class NotaryStatusResponse(BaseModel):
    """Response from GET /api/v1/notary/status endpoint (simplified health check)."""
    enabled: bool = Field(description="Whether notary signing is enabled")
    available: bool = Field(description="Whether notary signing is available")
    address: Optional[str] = Field(default=None, description="Notary signer address")


class NotarySignature(BaseModel):
    """A notary signature within a signed document."""
    type: str = Field(description="Signature type, e.g., 'notary'")
    signer: str = Field(description="Ethereum address of the signer")
    timestamp: str = Field(description="ISO 8601 timestamp when signature was created")
    data_hash: str = Field(description="SHA256 hash of the canonical JSON of the data field")
    signature: str = Field(description="EIP-191 signature (hex string, may include 0x prefix)")
    hashed_fields: List[str] = Field(description="List of field names whose values were hashed (typically ['data'])")
    signed_message_format: str = Field(description="Format of the signed message, e.g., '{data_hash}|{timestamp}'")


class SignedDocumentResponse(BaseModel):
    """Response when uploading with sign=notary parameter.

    Contains the Swarm reference. The gateway does not return the signed
    document: download the reference to read the stored record and its signature.

    signed_document is kept for library compatibility and is always None:
    GatewayClient.upload_data_with_signing() does not read it from the
    gateway's answer.
    """
    reference: str = Field(description="Swarm reference hash")
    signed_document: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Always None; kept for compatibility (the upload answer is not read for it)"
    )
    message: Optional[str] = Field(default=None, description="Status message")


# --- Chain / Blockchain Models ---

class DataStatusEnum(IntEnum):
    """On-chain data status values."""
    ACTIVE = 0
    RESTRICTED = 1
    DELETED = 2


class ChainTransformation(BaseModel):
    """A transformation recorded on-chain."""
    description: str = Field(description="Description of the transformation")
    new_data_hash: Optional[str] = Field(default=None, description="Hash of the transformed data (if available)")


class ChainProvenanceRecord(BaseModel):
    """On-chain provenance record for a data hash."""
    data_hash: str = Field(description="Data hash, the record key (bytes32 hex)")
    owner: str = Field(description="Ethereum address of data owner")
    timestamp: int = Field(description="Unix timestamp when registered")
    data_type: str = Field(description="Type/category of the data")
    storage_ref: Optional[str] = Field(default=None, description="Swarm reference linked as storage reference")
    status: DataStatusEnum = Field(description="Current data status")
    accessors: List[str] = Field(default_factory=list, description="Addresses that accessed this data")
    transformations: List[ChainTransformation] = Field(
        default_factory=list, description="Transformations derived from this data"
    )
    parents: Optional[List[str]] = Field(
        default=None,
        description=(
            "Hashes this data was derived from, filled by a provenance chain walk "
            "or by ChainClient.get_parents(). None when not read: a node at the depth "
            "limit, a plain ChainClient.get() read, or a parent read that failed or "
            "is not supported (contract v1)"
        ),
    )


class AnchorResult(BaseModel):
    """Result from anchoring a data hash on-chain."""
    tx_hash: str = Field(description="Transaction hash")
    block_number: int = Field(description="Block number containing the transaction")
    gas_used: int = Field(description="Gas consumed by the transaction")
    explorer_url: Optional[str] = Field(default=None, description="Block explorer URL for the transaction")
    swarm_hash: str = Field(description="The anchored data hash (record key)")
    data_type: str = Field(description="Data type registered on-chain")
    owner: str = Field(description="Owner address of the registered data")
    storage_ref: Optional[str] = Field(default=None, description="Swarm reference linked during anchoring")


class TransformResult(BaseModel):
    """Result from recording a data transformation on-chain."""
    tx_hash: str = Field(description="Transaction hash")
    block_number: int = Field(description="Block number containing the transaction")
    gas_used: int = Field(description="Gas consumed by the transaction")
    explorer_url: Optional[str] = Field(default=None, description="Block explorer URL for the transaction")
    original_hash: str = Field(description="Original data hash")
    new_hash: str = Field(description="New (transformed) data hash")
    description: str = Field(description="Transformation description")


class MergeTransformResult(BaseModel):
    """Result from recording an N-to-1 merge transformation on-chain."""
    tx_hash: str = Field(description="Transaction hash")
    block_number: int = Field(description="Block number containing the transaction")
    gas_used: int = Field(description="Gas consumed by the transaction")
    explorer_url: Optional[str] = Field(default=None, description="Block explorer URL for the transaction")
    source_hashes: List[str] = Field(description="Original data hashes that were merged")
    new_hash: str = Field(description="New (merged) data hash")
    description: str = Field(description="Transformation description")
    new_data_type: str = Field(description="Data type of the merged result")


class AccessResult(BaseModel):
    """Result from recording a data access on-chain."""
    tx_hash: str = Field(description="Transaction hash")
    block_number: int = Field(description="Block number containing the transaction")
    gas_used: int = Field(description="Gas consumed by the transaction")
    explorer_url: Optional[str] = Field(default=None, description="Block explorer URL for the transaction")
    swarm_hash: str = Field(description="The accessed data hash")
    accessor: str = Field(description="Address of the accessor")


class TransactionWaitResult(BaseModel):
    """Result from waiting for a sent transaction (``chain wait``, #167)."""
    tx_hash: str = Field(description="Transaction hash")
    block_number: int = Field(description="Block number containing the transaction")
    gas_used: int = Field(description="Gas consumed by the transaction")
    status: int = Field(description="Receipt status (1: success)")
    explorer_url: Optional[str] = Field(default=None, description="Block explorer URL for the transaction")
    event: Optional[str] = Field(default=None, description="Event that was checked, or None when no event check ran")
    emitted_count: Optional[int] = Field(default=None, description="Number of events of that kind the contract emitted, or None when no event check ran")


class ChainWalletInfo(BaseModel):
    """Wallet information for chain operations."""
    address: str = Field(description="Ethereum wallet address")
    balance_wei: int = Field(description="Balance in wei")
    balance_eth: str = Field(description="Balance formatted as ETH string")
    chain: str = Field(description="Chain name (e.g., 'base-sepolia')")
    contract_address: str = Field(description="DataProvenance contract address")


# --- Collection / Manifest Upload Models ---

class ManifestUploadTiming(BaseModel):
    """Optional timing breakdown from manifest upload.

    The gateway sends milliseconds as floats, under the names below
    (swarm_connect `ManifestUploadTiming`). `stamp_check_ms` and `upload_ms`
    are older names, kept for gateways that still send them.
    """
    stamp_validate_ms: Optional[float] = Field(default=None, description="Time spent validating the stamp, in milliseconds")
    file_read_ms: Optional[float] = Field(default=None, description="Time spent reading the uploaded file, in milliseconds")
    bee_upload_ms: Optional[float] = Field(default=None, description="Time spent uploading to Bee, in milliseconds")
    total_ms: Optional[float] = Field(default=None, description="Total request time in milliseconds")
    tar_validate_ms: Optional[float] = Field(default=None, description="Time spent validating the TAR archive, in milliseconds")
    tar_count_ms: Optional[float] = Field(default=None, description="Time spent counting files in the TAR archive, in milliseconds")
    file_count: Optional[int] = Field(default=None, description="Number of files in the TAR archive")
    ms_per_file: Optional[float] = Field(default=None, description="Average milliseconds per file")
    files_per_second: Optional[float] = Field(default=None, description="Upload throughput in files per second")
    stamp_check_ms: Optional[float] = Field(default=None, description="Older name: time spent checking the stamp, in milliseconds")
    upload_ms: Optional[float] = Field(default=None, description="Older name: time spent uploading, in milliseconds")


class ManifestUploadResponse(BaseModel):
    """Response from uploading a TAR archive as a Swarm manifest."""
    reference: str = Field(description="Swarm manifest reference hash")
    file_count: Optional[int] = Field(default=None, description="Number of files in the manifest")
    message: Optional[str] = Field(default=None, description="Status message")
    timing: Optional[ManifestUploadTiming] = Field(default=None, description="Timing breakdown if requested")


class CollectionFileInfo(BaseModel):
    """Information about a single file within a collection."""
    path: str = Field(description="Relative path of the file within the collection")
    size: int = Field(description="File size in bytes")
    content_hash: str = Field(description="SHA-256 hash of the file content")


class CollectionProvenanceMetadata(BaseModel):
    """Provenance metadata for a collection (directory) upload."""
    collection_hash: str = Field(description="SHA-256 hash representing the entire collection")
    files: List[CollectionFileInfo] = Field(description="List of files in the collection")
    total_size: int = Field(description="Total size of all files in bytes")
    file_count: int = Field(description="Number of files in the collection")
    stamp_id: str = Field(description="Swarm postage stamp ID used for this upload")
    swarm_reference: str = Field(description="Swarm manifest reference hash")
    provenance_standard: Optional[str] = Field(default=None, description="Provenance standard identifier")
