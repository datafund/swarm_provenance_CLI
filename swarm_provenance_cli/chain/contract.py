"""
DataProvenance smart contract wrapper.

Provides typed Python methods for all DataProvenance contract functions.
Build methods return transaction dicts; read methods call directly.

Requires optional dependencies (the `blockchain` extra): web3 and eth-account.
"""

import json
import logging
import re
from enum import IntEnum
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .exceptions import ChainConfigurationError, ChainValidationError, ContractCodeNotFoundError
from .redact import redact_urls

logger = logging.getLogger(__name__)

# --- Constants ---
# The contract's limits, in bytes (DataProvenance.sol). The contract refuses
# an empty data type or transformation description, and one longer than its
# limit. Checking first avoids a revert that costs gas.
MAX_DATA_TYPE_LENGTH = 64
MAX_TRANSFORMATION_LENGTH = 256

# Client-side batch limits. The contract does not enforce per-call batch sizes
# but larger batches risk exceeding the block gas limit.
MAX_BATCH_REGISTER = 50
MAX_BATCH_ACCESS = 100
MIN_MERGE_SOURCES = 2
MAX_MERGE_SOURCES = 50

# Blocks the per-node event queries scan back from the latest block
# (get_transformations_from / get_transformations_to)
EVENT_LOOKBACK_BLOCKS = 50_000

# Note: the contract also defines on-chain constants MAX_TRANSFORMATIONS (100)
# and MAX_ACCESSORS readable via contract.functions.MAX_TRANSFORMATIONS().call().
# These limit how many transformations/accessors can be stored per data record.


class DataStatus(IntEnum):
    """On-chain data status values matching the contract enum."""
    ACTIVE = 0
    RESTRICTED = 1
    DELETED = 2


def _is_revert(error: Exception) -> bool:
    """True if web3 reports a revert (ContractLogicError, including
    ContractCustomError and ContractPanicError). Matched by class name, so
    web3 is not imported here."""
    return any(cls.__name__ == "ContractLogicError" for cls in type(error).__mro__)


def _is_empty_result(error: Exception) -> bool:
    """True if web3 reports an empty call result (BadFunctionCallOutput).

    web3 raises it both when the function is missing and when the address
    has no code on the RPC, so the caller must check the code. Matched by
    class name.
    """
    return any(cls.__name__ == "BadFunctionCallOutput" for cls in type(error).__mro__)


# --- Validation helpers ---

def _normalize_hash(data_hash: str) -> bytes:
    """
    Normalize a hex hash string to bytes32.

    Accepts 64-char hex (with or without 0x prefix) or a raw 32-byte hash.

    Args:
        data_hash: Hex string (e.g., '0xabcd...' or 'abcd...').

    Returns:
        32-byte value suitable for bytes32 contract parameter.

    Raises:
        ChainValidationError: If hash format is invalid.
    """
    if isinstance(data_hash, bytes):
        if len(data_hash) != 32:
            raise ChainValidationError(
                f"Hash must be exactly 32 bytes, got {len(data_hash)}"
            )
        return data_hash

    h = data_hash.strip()
    if h.startswith("0x"):
        h = h[2:]

    if len(h) != 64:
        raise ChainValidationError(
            f"Hash must be 64 hex characters (32 bytes), got {len(h)} characters"
        )

    try:
        return bytes.fromhex(h)
    except ValueError as e:
        raise ChainValidationError(f"Invalid hex in hash: {e}") from e


def _validate_data_type(data_type: str) -> str:
    """
    Validate data type string length.

    Args:
        data_type: Data type/category string.

    Returns:
        The validated data type string.

    Raises:
        ChainValidationError: If string exceeds MAX_DATA_TYPE_LENGTH.
    """
    if len(data_type) > MAX_DATA_TYPE_LENGTH:
        raise ChainValidationError(
            f"data_type exceeds maximum length of {MAX_DATA_TYPE_LENGTH} characters "
            f"(got {len(data_type)})"
        )
    return data_type


def _validate_transformation(description: str) -> str:
    """
    Validate a transformation description as the contract does (#292).

    The contract refuses an empty description ("Transformation cannot be
    empty") and one over 256 bytes ("Transformation too long"). It counts
    the UTF-8 bytes, not the characters, and does not trim whitespace, so
    a whitespace-only description is accepted.

    Args:
        description: Transformation description string.

    Returns:
        The validated description string.

    Raises:
        ChainValidationError: If the string is empty or is longer than
            MAX_TRANSFORMATION_LENGTH bytes in UTF-8.
    """
    size = len(description.encode("utf-8"))
    if size == 0:
        raise ChainValidationError("transformation description cannot be empty")
    if size > MAX_TRANSFORMATION_LENGTH:
        raise ChainValidationError(
            f"transformation description exceeds maximum length of "
            f"{MAX_TRANSFORMATION_LENGTH} bytes in UTF-8 (got {size})"
        )
    return description


def _load_abi() -> list:
    """
    Load the DataProvenance contract ABI from the bundled JSON file.

    Returns:
        Parsed ABI as a list of dicts.

    Raises:
        ChainConfigurationError: If ABI file cannot be loaded.
    """
    abi_path = Path(__file__).parent / "abi" / "DataProvenance.json"
    try:
        with open(abi_path, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        raise ChainConfigurationError(
            f"Failed to load DataProvenance ABI from {abi_path}: {e}"
        ) from e


def abi_event_names() -> List[str]:
    """The names of the events in the bundled DataProvenance ABI, sorted (#167)."""
    return sorted(
        entry["name"] for entry in _load_abi()
        if entry.get("type") == "event" and entry.get("name")
    )


class DataProvenanceContract:
    """Wrapper around the DataProvenance smart contract.

    Provides build_*_tx() methods that return unsigned transaction dicts
    and read methods that call the contract directly.
    """

    def __init__(self, web3, contract_address: str):
        """
        Initialize the contract wrapper.

        Args:
            web3: Web3 instance connected to the target chain.
            contract_address: Deployed DataProvenance contract address.

        Raises:
            ChainConfigurationError: If ABI loading or contract init fails.
        """
        self._web3 = web3
        self._address = web3.to_checksum_address(contract_address)
        self._abi = _load_abi()
        self._contract = web3.eth.contract(
            address=self._address,
            abi=self._abi,
        )

    @property
    def address(self) -> str:
        """Contract address."""
        return self._address

    # --- Build transaction methods (return tx dicts) ---

    def _validate_address(self, address: str, name: str) -> str:
        """The checksummed form of an address argument, checked offline (#230).

        40 hex digits, with or without 0x (as web3's to_checksum_address
        accepts them); to_checksum_address makes no RPC call.

        Raises:
            ChainValidationError: If the address is not in that form.
        """
        if not isinstance(address, str) or not re.fullmatch(r"(0x)?[0-9a-fA-F]{40}", address):
            raise ChainValidationError(
                f"Invalid {name} address: {address!r} (expected 40 hex digits)"
            )
        try:
            return self._web3.to_checksum_address(address)
        except Exception as e:
            raise ChainValidationError(f"Invalid {name} address: {address!r}: {e}") from e

    def _tx_params(self, sender: str, gas: Optional[int]) -> dict:
        """
        Transaction parameters for build_transaction.

        web3 runs eth_estimateGas only when the parameters have no "gas",
        so an explicit gas limit skips the estimate. web3 still fills in
        the fee fields.
        """
        params = {"from": self._web3.to_checksum_address(sender)}
        if gas is not None:
            params["gas"] = gas
        return params

    def build_register_data_tx(
        self,
        data_hash: str,
        data_type: str,
        sender: str,
        storage_ref: Optional[str] = None,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to register a data hash on-chain.

        Args:
            data_hash: Data hash (SHA-256 of the content), the record key (64-char hex).
            data_type: Category/type string (max 64 chars).
            sender: Address of the transaction sender.
            storage_ref: Optional 64-char hex Swarm reference (storage reference).
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        hash_bytes = _normalize_hash(data_hash)
        _validate_data_type(data_type)
        tx_params = self._tx_params(sender, gas)
        if storage_ref is not None:
            ref_bytes = _normalize_hash(storage_ref)
            if validate_only:
                return None
            return self._contract.functions.registerData(
                hash_bytes, data_type, ref_bytes
            ).build_transaction(tx_params)
        if validate_only:
            return None
        return self._contract.functions.registerData(
            hash_bytes, data_type
        ).build_transaction(tx_params)

    def build_register_data_for_tx(
        self,
        data_hash: str,
        data_type: str,
        actual_owner: str,
        sender: str,
        storage_ref: Optional[str] = None,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to register data on behalf of another owner.

        The sender must be an authorized delegate of the actual owner.

        Args:
            data_hash: 64-char hex hash of the data.
            data_type: Category/type string (max 64 chars).
            actual_owner: Address of the actual data owner.
            sender: Address of the delegate sending the transaction.
            storage_ref: Optional 64-char hex Swarm reference (storage reference).
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        hash_bytes = _normalize_hash(data_hash)
        _validate_data_type(data_type)
        owner_addr = self._validate_address(actual_owner, "owner")
        tx_params = self._tx_params(sender, gas)
        if storage_ref is not None:
            ref_bytes = _normalize_hash(storage_ref)
            if validate_only:
                return None
            return self._contract.functions.registerDataFor(
                hash_bytes, data_type, owner_addr, ref_bytes
            ).build_transaction(tx_params)
        if validate_only:
            return None
        return self._contract.functions.registerDataFor(
            hash_bytes, data_type, owner_addr,
        ).build_transaction(tx_params)

    def build_batch_register_data_tx(
        self,
        data_hashes: List[str],
        data_types: List[str],
        sender: str,
        storage_refs: Optional[List[str]] = None,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to register multiple data hashes in one call.

        Args:
            data_hashes: List of 64-char hex hashes.
            data_types: List of data type strings (same length as hashes).
            sender: Address of the transaction sender.
            storage_refs: Optional list of 64-char hex Swarm references
                (same length as hashes). Pass None to omit storage refs.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.

        Raises:
            ChainValidationError: If arrays have different lengths or exceed batch limit.
        """
        if len(data_hashes) != len(data_types):
            raise ChainValidationError(
                f"data_hashes ({len(data_hashes)}) and data_types ({len(data_types)}) "
                "must have the same length"
            )
        if len(data_hashes) > MAX_BATCH_REGISTER:
            raise ChainValidationError(
                f"Batch size {len(data_hashes)} exceeds maximum of {MAX_BATCH_REGISTER}"
            )

        hash_bytes_list = [_normalize_hash(h) for h in data_hashes]
        for dt in data_types:
            _validate_data_type(dt)

        tx_params = self._tx_params(sender, gas)
        if storage_refs is not None:
            if len(storage_refs) != len(data_hashes):
                raise ChainValidationError(
                    f"storage_refs ({len(storage_refs)}) must match "
                    f"data_hashes ({len(data_hashes)}) length"
                )
            ref_bytes_list = [_normalize_hash(r) for r in storage_refs]
            if validate_only:
                return None
            return self._contract.functions.batchRegisterData(
                hash_bytes_list, data_types, ref_bytes_list
            ).build_transaction(tx_params)
        if validate_only:
            return None
        return self._contract.functions.batchRegisterData(
            hash_bytes_list, data_types
        ).build_transaction(tx_params)

    def build_record_transformation_tx(
        self,
        original_hash: str,
        new_hash: str,
        description: str,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to record a data transformation.

        Args:
            original_hash: Hash of the original data.
            new_hash: Hash of the transformed data.
            description: Description of the transformation (1 to 256 bytes in UTF-8).
            sender: Address of the transaction sender.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        orig_bytes = _normalize_hash(original_hash)
        new_bytes = _normalize_hash(new_hash)
        _validate_transformation(description)
        if validate_only:
            return None
        return self._contract.functions.recordTransformation(
            orig_bytes, new_bytes, description
        ).build_transaction(self._tx_params(sender, gas))

    def build_record_access_tx(
        self,
        data_hash: str,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to record that data was accessed.

        Args:
            data_hash: Hash of the accessed data.
            sender: Address of the accessor.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        hash_bytes = _normalize_hash(data_hash)
        if validate_only:
            return None
        return self._contract.functions.recordAccess(
            hash_bytes
        ).build_transaction(self._tx_params(sender, gas))

    def build_batch_record_access_tx(
        self,
        data_hashes: List[str],
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to record access to multiple data hashes.

        Args:
            data_hashes: List of data hashes accessed.
            sender: Address of the accessor.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.

        Raises:
            ChainValidationError: If batch size exceeds limit.
        """
        if len(data_hashes) > MAX_BATCH_ACCESS:
            raise ChainValidationError(
                f"Batch size {len(data_hashes)} exceeds maximum of {MAX_BATCH_ACCESS}"
            )
        hash_bytes_list = [_normalize_hash(h) for h in data_hashes]
        if validate_only:
            return None
        return self._contract.functions.batchRecordAccess(
            hash_bytes_list
        ).build_transaction(self._tx_params(sender, gas))

    def build_set_data_status_tx(
        self,
        data_hash: str,
        status: int,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to change the status of registered data.

        Args:
            data_hash: Hash of the data.
            status: New status (0=ACTIVE, 1=RESTRICTED, 2=DELETED).
            sender: Address of the data owner.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        hash_bytes = _normalize_hash(data_hash)
        if validate_only:
            return None
        return self._contract.functions.setDataStatus(
            hash_bytes, status
        ).build_transaction(self._tx_params(sender, gas))

    def build_batch_set_data_status_tx(
        self,
        data_hashes: List[str],
        statuses: List[int],
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to change the status of multiple data hashes.

        Args:
            data_hashes: List of data hashes.
            statuses: List of new statuses (0=ACTIVE, 1=RESTRICTED, 2=DELETED).
            sender: Address of the data owner.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.

        Raises:
            ChainValidationError: If arrays have different lengths or exceed batch limit.
        """
        if len(data_hashes) != len(statuses):
            raise ChainValidationError(
                f"data_hashes ({len(data_hashes)}) and statuses ({len(statuses)}) "
                "must have the same length"
            )
        if len(data_hashes) > MAX_BATCH_REGISTER:
            raise ChainValidationError(
                f"Batch size {len(data_hashes)} exceeds maximum of {MAX_BATCH_REGISTER}"
            )
        hash_bytes_list = [_normalize_hash(h) for h in data_hashes]
        if validate_only:
            return None
        return self._contract.functions.batchSetDataStatus(
            hash_bytes_list, statuses
        ).build_transaction(self._tx_params(sender, gas))

    def build_transfer_ownership_tx(
        self,
        data_hash: str,
        new_owner: str,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to transfer data ownership.

        Args:
            data_hash: Hash of the data.
            new_owner: Address of the new owner.
            sender: Address of the current owner.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        hash_bytes = _normalize_hash(data_hash)
        owner_addr = self._validate_address(new_owner, "new owner")
        if validate_only:
            return None
        return self._contract.functions.transferDataOwnership(
            hash_bytes,
            owner_addr,
        ).build_transaction(self._tx_params(sender, gas))

    def build_set_delegate_tx(
        self,
        delegate: str,
        authorized: bool,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to authorize or revoke a delegate.

        Args:
            delegate: Address of the delegate.
            authorized: True to authorize, False to revoke.
            sender: Address of the data owner.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        delegate_addr = self._validate_address(delegate, "delegate")
        if validate_only:
            return None
        return self._contract.functions.setDelegate(
            delegate_addr,
            authorized,
        ).build_transaction(self._tx_params(sender, gas))

    def build_set_storage_ref_tx(
        self,
        data_hash: str,
        storage_ref: str,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build transaction to set the storage reference for an existing record.

        This is a set-once operation — the storage ref cannot be changed after being set.

        Args:
            data_hash: 64-char hex hash of the registered data.
            storage_ref: 64-char hex Swarm reference (storage reference).
            sender: Address of the data owner.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.
        """
        hash_bytes = _normalize_hash(data_hash)
        ref_bytes = _normalize_hash(storage_ref)
        if validate_only:
            return None
        return self._contract.functions.setStorageRef(
            hash_bytes, ref_bytes
        ).build_transaction(self._tx_params(sender, gas))

    # --- Read methods (direct contract calls) ---

    def get_data_hash_by_storage_ref(self, storage_ref: str) -> Optional[bytes]:
        """
        Reverse lookup: get the data hash associated with a storage reference.

        Args:
            storage_ref: 64-char hex storage reference.

        Returns:
            Data hash as bytes32, or None if no mapping exists.
        """
        ref_bytes = _normalize_hash(storage_ref)
        result = self._contract.functions.getDataHashByStorageRef(ref_bytes).call()
        # bytes32(0) means no mapping
        if result == b"\x00" * 32:
            return None
        return result

    def get_data_record(self, data_hash: str) -> Tuple:
        """
        Get the full on-chain record for a data hash.

        The bundled ABI uses the v4 schema which includes ``storageRef``
        and ``TransformationLink[]``.  The record decodes on contract v3
        and v4.  On contract v1 and v2 the decode fails (#281):
        - On a contract with transformation links (v2), the error is
          raised.
        - On a contract without them (v1), the code tries a fallback to
          ``dataRecords()`` (scalar fields only).  It currently fails too,
          because the bundled ABI declares 6 outputs for ``dataRecords``
          and v1 returns 5.

        Args:
            data_hash: 64-char hex hash.

        Returns:
            Tuple of (dataHash, owner, timestamp, dataType, storageRef,
                       transformationLinks, accessors, status).

            On v4 contracts, storageRef is ``bytes32`` and
            transformationLinks is ``TransformationLink[]``
            (list of tuples ``(bytes32, string)``).
            The v1 fallback is meant to return bytes32(0) for storageRef
            and empty lists for arrays; it currently fails (#281).
        """
        hash_bytes = _normalize_hash(data_hash)
        try:
            return self._contract.functions.getDataRecord(hash_bytes).call()
        except (OverflowError, Exception) as e:
            # Contract v1 and v2 records do not match the v4 ABI layout (#281).
            # On v1, try to rebuild the record from the scalar mapping.
            if self.supports_transformation_links():
                raise  # v2 and later: re-raise (on v2 this is the #281 decode error)
            logger.debug("getDataRecord decode failed on contract v1, using fallback: %s", redact_urls(str(e)))
            return self._get_data_record_v1_fallback(hash_bytes)

    def _get_data_record_v1_fallback(self, hash_bytes: bytes) -> Tuple:
        """Try to reconstruct the getDataRecord result for contract v1.

        The v4 ABI expects 8 fields. Unlike v4, contract v1 has no
        ``storageRef`` and stores transformations as ``string[]``.
        This reads ``dataRecords()`` (scalar fields only — no arrays) and
        is meant to return accessors and transformations as empty lists,
        and storageRef as zero bytes.

        It currently fails on v1 (#281): the bundled ABI declares 6 outputs
        for ``dataRecords``, v1 returns 5, and the call raises a decode
        error before the length check below runs.
        """
        # dataRecords on v4 returns: (dataHash, owner, timestamp, dataType, storageRef, status)
        # On v1 it returns: (dataHash, owner, timestamp, dataType, status),
        # which the bundled ABI cannot decode (#281)
        basic = self._contract.functions.dataRecords(hash_bytes).call()
        if len(basic) == 6:
            data_hash, owner, timestamp, data_type, storage_ref, status = basic
        else:
            data_hash, owner, timestamp, data_type, status = basic
            storage_ref = b"\x00" * 32

        # Return the same 8-element tuple shape as v4 getDataRecord
        return (data_hash, owner, timestamp, data_type, storage_ref, [], [], status)

    def get_user_data_records(self, user: str) -> List[bytes]:
        """
        Get all data hashes registered by a user.

        Args:
            user: Ethereum address of the user.

        Returns:
            List of bytes32 data hashes.
        """
        return self._contract.functions.getUserDataRecords(
            self._web3.to_checksum_address(user)
        ).call()

    def get_user_data_records_count(self, user: str) -> int:
        """
        Get the number of data records for a user.

        Args:
            user: Ethereum address of the user.

        Returns:
            Count of registered data records.
        """
        return self._contract.functions.getUserDataRecordsCount(
            self._web3.to_checksum_address(user)
        ).call()

    def get_user_data_records_paginated(
        self,
        user: str,
        offset: int,
        limit: int,
    ) -> List[bytes]:
        """
        Get a paginated slice of a user's data records.

        Args:
            user: Ethereum address of the user.
            offset: Starting index.
            limit: Maximum number of records to return.

        Returns:
            List of bytes32 data hashes.
        """
        return self._contract.functions.getUserDataRecordsPaginated(
            self._web3.to_checksum_address(user),
            offset,
            limit,
        ).call()

    def has_address_accessed(self, data_hash: str, accessor: str) -> bool:
        """
        Check if an address has accessed a data hash.

        Args:
            data_hash: 64-char hex hash.
            accessor: Ethereum address to check.

        Returns:
            True if the address has accessed the data.
        """
        hash_bytes = _normalize_hash(data_hash)
        return self._contract.functions.hasAddressAccessed(
            hash_bytes,
            self._web3.to_checksum_address(accessor),
        ).call()

    def is_authorized_delegate(self, owner: str, delegate: str) -> bool:
        """
        Check if an address is an authorized delegate for an owner.

        Args:
            owner: Data owner address.
            delegate: Potential delegate address.

        Returns:
            True if delegate is authorized.
        """
        return self._contract.functions.isAuthorizedDelegate(
            self._web3.to_checksum_address(owner),
            self._web3.to_checksum_address(delegate),
        ).call()

    # --- Lineage view methods (contract v2 and later; v1 lacks them) ---

    _supports_v2: Optional[bool] = None

    def supports_transformation_links(self) -> bool:
        """Check if the deployed contract has getTransformationLinks (contract v2 and later).

        Performs a trial call on first invocation and caches the result.
        Returns False, and caches it, only when the contract answers that
        the function does not exist: a revert (web3 ContractLogicError), or
        an empty result (BadFunctionCallOutput) while the address has code
        on the RPC. Any other error, such as a connection failure, a timeout
        or a JSON-RPC error answer, says nothing about the contract: it is
        raised and not cached, so the next call probes again (#230).

        Raises:
            ContractCodeNotFoundError: If the result was empty and the
                address has no code on the RPC in use (for example an RPC
                that is not synced). ChainClient tries the fallbacks.
            Exception: Any error of the call other than a revert or an
                empty result, or of the code read (eth_getCode).
        """
        if self._supports_v2 is not None:
            return self._supports_v2
        try:
            test_hash = b"\x00" * 32
            self._contract.functions.getTransformationLinks(test_hash).call()
        except Exception as e:
            if _is_empty_result(e):
                # web3 also answers this way when the address has no code:
                # only a contract that has code but lacks the function is v1
                if not self._web3.eth.get_code(self._address):
                    raise ContractCodeNotFoundError(
                        f"No contract code at {self._address} on this RPC: it may "
                        "not be synced, or the contract address or chain is wrong.",
                        contract_address=self._address,
                    ) from e
            elif not _is_revert(e):
                raise
            logger.debug("getTransformationLinks not available, using v1 reads: %s", redact_urls(str(e)))
            self._supports_v2 = False
            return False
        self._supports_v2 = True
        return True

    def get_transformation_links(self, data_hash: str) -> List[Tuple[bytes, str]]:
        """
        Forward traversal via contract state (v2+).

        Args:
            data_hash: 64-char hex hash.

        Returns:
            List of (newDataHash_bytes, description) tuples.

        Raises:
            Exception: If the contract does not support this function.
        """
        hash_bytes = _normalize_hash(data_hash)
        result = self._contract.functions.getTransformationLinks(hash_bytes).call()
        return [(link[0], link[1]) for link in result]

    def get_child_hashes(self, data_hash: str) -> List[bytes]:
        """
        Lightweight forward traversal: just child hashes (v2+).

        Args:
            data_hash: 64-char hex hash.

        Returns:
            List of newDataHash bytes.

        Raises:
            Exception: If the contract does not support this function.
        """
        hash_bytes = _normalize_hash(data_hash)
        return self._contract.functions.getChildHashes(hash_bytes).call()

    def get_transformation_parents(self, data_hash: str) -> List[bytes]:
        """
        Reverse traversal via contract state (v2+).

        Args:
            data_hash: 64-char hex hash.

        Returns:
            List of parent hash bytes.

        Raises:
            Exception: If the contract does not support this function.
        """
        hash_bytes = _normalize_hash(data_hash)
        return self._contract.functions.getTransformationParents(hash_bytes).call()

    # --- Merge transaction builder (v2+) ---

    def build_record_merge_transformation_tx(
        self,
        source_hashes: List[str],
        new_hash: str,
        description: str,
        new_data_type: str,
        sender: str,
        gas: Optional[int] = None,
        validate_only: bool = False,
    ) -> Optional[dict]:
        """
        Build tx for N-to-1 merge transformation (v2+).

        Args:
            source_hashes: List of original data hashes (2-50 items).
            new_hash: Hash of the merged data.
            description: Transformation description (1 to 256 bytes in UTF-8).
            new_data_type: Data type for the merged result (max 64 chars).
            sender: Address of the transaction sender.
            gas: Explicit gas limit. When set, web3 does not estimate gas.
            validate_only: Only check the arguments (no RPC call) and
                return None. ChainClient does this before its first RPC
                call, so bad input is a ChainValidationError (#230).

        Returns:
            Unsigned transaction dict, or None with validate_only.

        Raises:
            ChainValidationError: If source count or formats are invalid.
        """
        if len(source_hashes) < MIN_MERGE_SOURCES:
            raise ChainValidationError(
                f"Merge requires at least {MIN_MERGE_SOURCES} sources, "
                f"got {len(source_hashes)}"
            )
        if len(source_hashes) > MAX_MERGE_SOURCES:
            raise ChainValidationError(
                f"Merge source count {len(source_hashes)} exceeds maximum "
                f"of {MAX_MERGE_SOURCES}"
            )
        source_bytes = [_normalize_hash(h) for h in source_hashes]
        new_bytes = _normalize_hash(new_hash)
        _validate_transformation(description)
        _validate_data_type(new_data_type)
        if validate_only:
            return None
        return self._contract.functions.recordMergeTransformation(
            source_bytes,
            new_bytes,
            description,
            new_data_type,
        ).build_transaction(self._tx_params(sender, gas))

    # --- Event queries ---

    # Public RPCs enforce per-request block range limits (Base Sepolia
    # allows ~10k blocks).  We chunk large lookbacks into windows of
    # this size so that the default 50k lookback works reliably.
    _EVENT_CHUNK_SIZE = 10_000

    def _get_logs_chunked(self, event, argument_filters, from_block, to_block):
        """
        Query event logs in chunks to avoid RPC payload limits.

        Splits the range [from_block, to_block] into windows of
        ``_EVENT_CHUNK_SIZE`` and concatenates results.  On 413/payload
        errors the failing chunk is halved once before giving up.

        ``argument_filters`` may be ``None`` to fetch all events of the
        given type (unfiltered scan).
        """
        all_events = []
        start = from_block

        # Build kwargs — omit argument_filters when None so web3 uses
        # its default (no topic filtering beyond the event signature).
        def _get(fb, tb):
            kw = {"from_block": fb, "to_block": tb}
            if argument_filters:
                kw["argument_filters"] = argument_filters
            return event.get_logs(**kw)

        while start <= to_block:
            end = min(start + self._EVENT_CHUNK_SIZE - 1, to_block)
            try:
                all_events.extend(_get(start, end))
            except Exception as e:
                err_str = str(e).lower()
                if "413" in err_str or "payload" in err_str or "too large" in err_str:
                    # Halve the chunk and retry once
                    mid = (start + end) // 2
                    if mid == start:
                        raise  # Can't split further
                    try:
                        all_events.extend(_get(start, mid))
                        all_events.extend(_get(mid + 1, end))
                    except Exception:
                        raise  # Give up on this chunk
                else:
                    raise
            start = end + 1
        return all_events

    def get_transformations_from(
        self,
        data_hash: str,
        lookback_blocks: int = EVENT_LOOKBACK_BLOCKS,
        to_block: Optional[int] = None,
    ) -> List[Tuple[bytes, bytes, str]]:
        """
        Query DataTransformed events where data_hash is the original.

        Args:
            data_hash: 64-char hex hash.
            lookback_blocks: How many blocks to scan backwards from to_block.
            to_block: Last block scanned. Defaults to the latest block.

        Returns:
            List of (originalDataHash, newDataHash, description) tuples.
        """
        hash_bytes = _normalize_hash(data_hash)
        latest = to_block if to_block is not None else self._web3.eth.block_number
        from_block = max(0, latest - lookback_blocks)
        events = self._get_logs_chunked(
            self._contract.events.DataTransformed,
            {"originalDataHash": hash_bytes},
            from_block,
            latest,
        )
        return [
            (evt.args.originalDataHash, evt.args.newDataHash, evt.args.transformation)
            for evt in events
        ]

    def get_transformations_to(
        self,
        data_hash: str,
        lookback_blocks: int = EVENT_LOOKBACK_BLOCKS,
        to_block: Optional[int] = None,
    ) -> List[Tuple[bytes, bytes, str]]:
        """
        Query DataTransformed events where data_hash is the new (reverse lookup).

        Args:
            data_hash: 64-char hex hash.
            lookback_blocks: How many blocks to scan backwards from to_block.
            to_block: Last block scanned. Defaults to the latest block.

        Returns:
            List of (originalDataHash, newDataHash, description) tuples.
        """
        hash_bytes = _normalize_hash(data_hash)
        latest = to_block if to_block is not None else self._web3.eth.block_number
        from_block = max(0, latest - lookback_blocks)
        events = self._get_logs_chunked(
            self._contract.events.DataTransformed,
            {"newDataHash": hash_bytes},
            from_block,
            latest,
        )
        return [
            (evt.args.originalDataHash, evt.args.newDataHash, evt.args.transformation)
            for evt in events
        ]

    def get_all_transformations(
        self,
        from_block: int = 0,
        to_block: int = None,
    ) -> List[Tuple[bytes, bytes, str]]:
        """
        Query ALL DataTransformed events in a block range (no hash filter).

        Used by the event cache to build an in-memory index of all
        transformations, enabling BFS traversal without per-node
        event queries.

        Args:
            from_block: Start of the scan range (e.g. contract deploy block).
            to_block: End of the scan range. Defaults to latest block.

        Returns:
            List of (originalDataHash, newDataHash, description) tuples.
        """
        latest = to_block if to_block is not None else self._web3.eth.block_number
        events = self._get_logs_chunked(
            self._contract.events.DataTransformed,
            None,
            from_block,
            latest,
        )
        return [
            (evt.args.originalDataHash, evt.args.newDataHash, evt.args.transformation)
            for evt in events
        ]

    def get_all_merge_events(
        self,
        from_block: int = 0,
        to_block: int = None,
    ) -> list:
        """
        Query ALL DataMerged events in a block range (v2+ contracts).

        Args:
            from_block: Start of the scan range.
            to_block: End of the scan range. Defaults to latest block.

        Returns:
            List of event objects with args: newDataHash, sourceDataHashes,
            transformation, newDataType.  A v1 contract emits no DataMerged
            events, so its scan returns an empty list.

        Raises:
            Exception: A failed log query is raised, not read as "no
                merges" (#230).
        """
        latest = to_block if to_block is not None else self._web3.eth.block_number
        return self._get_logs_chunked(
            self._contract.events.DataMerged,
            None,
            from_block,
            latest,
        )

    # --- Receipt events ---

    def count_receipt_events(self, event_name: str, receipt) -> int:
        """
        Count the events of one type that this contract emitted in a receipt.

        Logs from other addresses are not counted, even when they decode as
        the same event: web3 decodes by event signature only.

        Args:
            event_name: Event name from the ABI (e.g. 'DataRegistered').
            receipt: Transaction receipt.

        Returns:
            Number of matching events emitted by this contract address.
        """
        from web3.logs import DISCARD

        event = getattr(self._contract.events, event_name)()
        logs = event.process_receipt(receipt, errors=DISCARD)
        return sum(
            1 for log in logs
            if str(log["address"]).lower() == self._address.lower()
        )

    # --- Gas estimation ---

    def estimate_gas(self, tx: dict) -> int:
        """
        Estimate gas for a transaction.

        Args:
            tx: Transaction dict (from a build_*_tx method).

        Returns:
            Estimated gas units.
        """
        return self._web3.eth.estimate_gas(tx)
