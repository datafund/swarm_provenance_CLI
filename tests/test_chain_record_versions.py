"""Record reads on DataProvenance contract v1 and v2 (#281).

The bundled ABI is the v4 one: its DataRecord has ``storageRef`` after
``dataType``. Contract v1 and v2 records have no ``storageRef``; v1 stores
transformations as ``string[]``, v2 as ``TransformationLink[]``. The return
data below was recorded read-only from the v1 and v2 deployments on Base
Sepolia (tests/fixtures/chain_records_v1_v2.json). A real web3 instance
decodes it through a fake JSON-RPC provider, so no test uses a live RPC.
"""

import json
from pathlib import Path

import pytest

web3 = pytest.importorskip("web3")
eth_abi = pytest.importorskip("eth_abi")

from web3 import Web3  # noqa: E402
from web3.providers.base import BaseProvider  # noqa: E402

from swarm_provenance_cli.exceptions import DataNotRegisteredError  # noqa: E402
from tests.test_chain_client import mock_chain_deps  # noqa: E402,F401 (pytest fixture)

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "chain_records_v1_v2.json").read_text()
)
V1 = FIXTURE["contracts"]["v1"]
V2 = FIXTURE["contracts"]["v2"]

V4_ADDRESS = "0x3945aDfd5Df9ab2F5cB4Ca0eb3D4384CC3650322"
OWNER = "0xc70d0c94aa412a338863602f2194662cd95da668"
ZERO32 = b"\x00" * 32

# v1 records
V1_PLAIN = "4a754774ebb300b70bbb52a21e84b1b83b97f1c8cafaacd388bac601ade692c5"
V1_ACCESSED = "0000019caffe3ef9" + "11" * 24
V1_TRANSFORMED = "0000019d066f355c" + "22" * 24
# v2 records
V2_PLAIN = "9c09a9c4b2572a0253b7cd24046063840f5ead0cec940039f6c949b6232b116d"
V2_LINKED = "0000019d0792f88b" + "aa" * 24
V2_UNREGISTERED = "ab" * 32
V1_UNREGISTERED = "ab" * 32


def _selector(signature: str) -> str:
    return Web3.keccak(text=signature)[:4].hex().replace("0x", "")


SEL_GET_DATA_RECORD = _selector("getDataRecord(bytes32)")
SEL_DATA_RECORDS = _selector("dataRecords(bytes32)")
SEL_LINKS = _selector("getTransformationLinks(bytes32)")
SEL_STORAGE_REF = _selector("getDataHashByStorageRef(bytes32)")

V4_RECORD_TYPE = "(bytes32,address,uint256,string,bytes32,(bytes32,string)[],address[],uint8)"


class FakeContractProvider(BaseProvider):
    """A JSON-RPC provider that answers eth_call by function selector.

    ``answers`` maps a selector (hex, no 0x) to a function of the data hash
    (hex, no 0x) that returns return data as hex; a selector that is not in
    the map answers like a contract without that function: a revert with
    no data. ``errors`` maps a selector to an exception to raise instead.
    """

    def __init__(self, answers, errors=None):
        super().__init__()
        self.answers = answers
        self.errors = errors or {}
        self.calls = []

    def make_request(self, method, params):
        if method == "eth_chainId":
            return {"jsonrpc": "2.0", "id": 1, "result": hex(84532)}
        if method == "eth_getCode":
            return {"jsonrpc": "2.0", "id": 1, "result": "0x6080604052"}
        if method != "eth_call":
            raise AssertionError(f"unexpected RPC method {method}")
        data = params[0]["data"]
        data = data.hex() if isinstance(data, bytes) else data
        data = data[2:] if data.startswith("0x") else data
        selector, arg = data[:8], data[8:72]
        self.calls.append(selector)
        if selector in self.errors:
            raise self.errors[selector]
        if selector not in self.answers:
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "error": {"code": 3, "message": "execution reverted"},
            }
        return {"jsonrpc": "2.0", "id": 1, "result": "0x" + self.answers[selector](arg)}

    def is_connected(self, show_traceback=False):
        return True


def _recorded(version):
    records = version["getDataRecord"]
    return lambda data_hash: records[data_hash]


def _empty_links(_):
    return eth_abi.encode(["(bytes32,string)[]"], [[]]).hex()


def _zero_hash(_):
    return "00" * 32


def _v1_provider(**kwargs):
    return FakeContractProvider({SEL_GET_DATA_RECORD: _recorded(V1)}, **kwargs)


def _v2_provider(**kwargs):
    return FakeContractProvider(
        {SEL_GET_DATA_RECORD: _recorded(V2), SEL_LINKS: _empty_links}, **kwargs
    )


def _v4_record(data_hash):
    """v4 getDataRecord return data, encoded here (no v4 recording)."""
    record = (
        bytes.fromhex(data_hash),
        OWNER,
        1790000000,
        "swarm-provenance",
        bytes.fromhex("bb" * 32),
        [(bytes.fromhex("cc" * 32), "anonymised")],
        ["0x" + "12" * 20],
        1,
    )
    return eth_abi.encode([V4_RECORD_TYPE], [record]).hex()


def _v4_data_records(data_hash):
    """v4 dataRecords return data: the scalar fields, storageRef zero, RESTRICTED."""
    return eth_abi.encode(
        ["bytes32", "address", "uint256", "string", "bytes32", "uint8"],
        [bytes.fromhex(data_hash), OWNER, 1790000000, "swarm-provenance", ZERO32, 1],
    ).hex()


def _v4_provider(**kwargs):
    return FakeContractProvider(
        {
            SEL_GET_DATA_RECORD: _v4_record,
            SEL_LINKS: _empty_links,
            SEL_STORAGE_REF: _zero_hash,
        },
        **kwargs,
    )


def _contract(provider, address):
    from swarm_provenance_cli.chain.contract import DataProvenanceContract

    return DataProvenanceContract(Web3(provider), address)


class TestRecordedDataNeedsVersionLayout:
    """The recorded v1 and v2 data does not decode with the v4 record type."""

    @pytest.mark.parametrize(
        "version, data_hash",
        [
            (V1, V1_PLAIN), (V1, V1_TRANSFORMED), (V1, V1_UNREGISTERED),
            (V2, V2_PLAIN), (V2, V2_LINKED), (V2, V2_UNREGISTERED),
        ],
    )
    def test_v4_type_fails(self, version, data_hash):
        raw = bytes.fromhex(version["getDataRecord"][data_hash])
        with pytest.raises(Exception):
            eth_abi.decode([V4_RECORD_TYPE], raw)


V1_RECORD_TYPE = "(bytes32,address,uint256,string,string[],address[],uint8)"
V2_RECORD_TYPE = "(bytes32,address,uint256,string,(bytes32,string)[],address[],uint8)"


def _v4_encoded(storage_ref, links, accessors):
    record = (
        bytes.fromhex("aa" * 32), OWNER, 1790000000, "swarm-provenance",
        storage_ref, links, accessors, 1,
    )
    return eth_abi.encode([V4_RECORD_TYPE], [record])


class TestV4DataNeedsV4Layout:
    """v3/v4 record data does not decode with the v1 or v2 layout.

    The v2 shortcut and the v1 and v2 reads rely on this: a v3 or v4
    record read with an older layout raises instead of giving a wrong
    record. storageRef is zero or a Swarm reference (32 random bytes).
    """

    @pytest.mark.parametrize("old_type", [V1_RECORD_TYPE, V2_RECORD_TYPE], ids=["v1", "v2"])
    @pytest.mark.parametrize("storage_ref", [
        ZERO32,
        bytes.fromhex("bb" * 32),
        bytes.fromhex("1f3a9c0d5e7b2486a1c4f0e9d8b7a6953c2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a"),
    ], ids=["zero-ref", "bb-ref", "swarm-ref"])
    @pytest.mark.parametrize("links, accessors", [
        ([], []),
        ([(bytes.fromhex("cc" * 32), "anonymised")], []),
        ([], ["0x" + "12" * 20]),
        ([(bytes.fromhex("cc" * 32), "a"), (bytes.fromhex("dd" * 32), "b")], ["0x" + "12" * 20, "0x" + "34" * 20]),
    ], ids=["empty", "link", "accessor", "both"])
    def test_old_layout_fails(self, old_type, storage_ref, links, accessors):
        with pytest.raises(Exception):
            eth_abi.decode([old_type], _v4_encoded(storage_ref, links, accessors))


class TestMisprobedV4FailsClosed:
    """A v3/v4 contract taken for v1 raises instead of giving a wrong record.

    The live contracts are not misprobed. If one were (its
    getTransformationLinks reverting), the v1 read must not decode v4
    data into a record with the wrong status (#346 review).
    """

    def test_v4_data_read_as_v1_raises(self):
        answers = iter(["00" * 40, _v4_encoded(ZERO32, [], []).hex()])
        provider = FakeContractProvider({
            # The first (v4) read fails to decode; the v1 read gets v4 data
            SEL_GET_DATA_RECORD: lambda _: next(answers),
            # v4 dataRecords: storageRef 0, status RESTRICTED
            SEL_DATA_RECORDS: _v4_data_records,
            SEL_STORAGE_REF: _zero_hash,
        })
        contract = _contract(provider, V4_ADDRESS)
        contract._supports_v2 = False  # misprobed as v1

        with pytest.raises(Exception) as excinfo:
            contract.get_data_record("aa" * 32)

        assert type(excinfo.value).__name__ == "BadFunctionCallOutput"
        assert SEL_DATA_RECORDS not in provider.calls


class TestContractV2Records:
    def test_record_with_link(self):
        contract = _contract(_v2_provider(), V2["address"])

        record = contract.get_data_record(V2_LINKED)

        data_hash, owner, timestamp, data_type, storage_ref, links, accessors, status = record
        assert data_hash == bytes.fromhex(V2_LINKED)
        assert owner.lower() == OWNER
        assert timestamp == 1773948570
        assert data_type == "merge-source-a"
        assert storage_ref == ZERO32
        assert [(bytes(h), d) for h, d in links] == [
            (bytes.fromhex("0000019d0792f88b" + "cc" * 24), "combined two sources")
        ]
        assert list(accessors) == []
        assert status == 0

    def test_plain_record(self):
        contract = _contract(_v2_provider(), V2["address"])

        record = contract.get_data_record(V2_PLAIN)

        assert record[3] == "rotation-test-2026-10-05"
        assert record[4] == ZERO32
        assert list(record[5]) == []

    def test_fallback_order(self):
        """The v4 read fails, both probes run, then the v2 layout is read."""
        provider = _v2_provider()
        contract = _contract(provider, V2["address"])

        contract.get_data_record(V2_LINKED)

        assert provider.calls == [SEL_GET_DATA_RECORD, SEL_LINKS, SEL_STORAGE_REF, SEL_GET_DATA_RECORD]

    def test_after_probes_one_call_per_record(self):
        """Once probed as v2, a read skips the v4 attempt: one eth_call."""
        provider = _v2_provider()
        contract = _contract(provider, V2["address"])
        contract.get_data_record(V2_PLAIN)
        provider.calls.clear()

        record = contract.get_data_record(V2_LINKED)

        assert provider.calls == [SEL_GET_DATA_RECORD]
        assert record[3] == "merge-source-a"
        assert record[4] == ZERO32

    def test_probes_are_cached(self):
        provider = _v2_provider()
        contract = _contract(provider, V2["address"])

        contract.get_data_record(V2_PLAIN)
        contract.get_data_record(V2_LINKED)

        assert provider.calls.count(SEL_LINKS) == 1
        assert provider.calls.count(SEL_STORAGE_REF) == 1
        assert contract.supports_storage_ref() is False


class TestContractV1Records:
    def test_record_with_string_transformation(self):
        contract = _contract(_v1_provider(), V1["address"])

        record = contract.get_data_record(V1_TRANSFORMED)

        assert record[0] == bytes.fromhex(V1_TRANSFORMED)
        assert record[3] == "chain-source"
        assert record[4] == ZERO32
        assert list(record[5]) == ["filtered PII"]
        assert list(record[6]) == []

    def test_record_with_accessor(self):
        contract = _contract(_v1_provider(), V1["address"])

        record = contract.get_data_record(V1_ACCESSED)

        assert record[3] == "access-test"
        assert [a.lower() for a in record[6]] == ["0xa3dd85da4ab8f72d6c2682611b35450632291986"]

    def test_unregistered(self):
        contract = _contract(_v1_provider(), V1["address"])

        record = contract.get_data_record(V1_UNREGISTERED)

        assert record[1] == "0x" + "0" * 40
        assert record[3] == ""
        assert list(record[5]) == []
        assert list(record[6]) == []

    def test_v1_does_not_probe_storage_ref(self):
        """v1 has no transformation links, so it has no storageRef either."""
        provider = _v1_provider()
        contract = _contract(provider, V1["address"])

        contract.get_data_record(V1_PLAIN)

        assert provider.calls == [SEL_GET_DATA_RECORD, SEL_LINKS, SEL_GET_DATA_RECORD]
        assert SEL_DATA_RECORDS not in provider.calls


class TestContractV4Records:
    def test_v4_decode_succeeds_without_probes(self):
        """On v3 and v4 a read is one eth_call, as before #281."""
        provider = _v4_provider()
        contract = _contract(provider, V4_ADDRESS)

        record = contract.get_data_record("aa" * 32)

        assert provider.calls == [SEL_GET_DATA_RECORD]
        assert record[4] == bytes.fromhex("bb" * 32)
        assert [(bytes(h), d) for h, d in record[5]] == [(bytes.fromhex("cc" * 32), "anonymised")]
        assert record[7] == 1

    def test_v4_decode_error_is_raised(self):
        """A decode error on a contract with storageRef is a real error."""
        provider = _v4_provider()
        provider.answers[SEL_GET_DATA_RECORD] = lambda _: "00" * 40
        contract = _contract(provider, V4_ADDRESS)

        with pytest.raises(Exception) as excinfo:
            contract.get_data_record("aa" * 32)

        assert not type(excinfo.value).__name__.startswith("ContractLogic")
        assert provider.calls.count(SEL_GET_DATA_RECORD) == 1
        assert contract.supports_storage_ref() is True

    def test_storage_ref_probe_transport_failure_is_raised_and_not_cached(self):
        from web3.exceptions import ProviderConnectionError

        provider = _v2_provider(errors={SEL_STORAGE_REF: ProviderConnectionError("down")})
        contract = _contract(provider, V2["address"])

        with pytest.raises(ProviderConnectionError):
            contract.get_data_record(V2_LINKED)
        assert contract._supports_storage_ref is None

        del provider.errors[SEL_STORAGE_REF]
        assert contract.get_data_record(V2_LINKED)[3] == "merge-source-a"


@pytest.fixture
def v1_contract():
    """A v1 contract on a real web3, made before mock_chain_deps replaces web3."""
    return _contract(_v1_provider(), V1["address"])


@pytest.fixture
def v2_contract():
    """A v2 contract on a real web3, made before mock_chain_deps replaces web3."""
    return _contract(_v2_provider(), V2["address"])


class TestChainClientGetOnOldContracts:
    """ChainClient.get on v1 and v2 records (chain get, verify, status, protect).

    List the contract fixture before mock_chain_deps in the arguments.
    """

    def _client(self, contract):
        from swarm_provenance_cli.core.chain_client import ChainClient

        client = ChainClient(chain="base-sepolia", require_wallet=False)
        client._contract = contract
        return client

    def test_v2_record(self, v2_contract, mock_chain_deps):
        client = self._client(v2_contract)

        record = client.get(V2_LINKED)

        assert record.owner.lower() == OWNER
        assert record.data_type == "merge-source-a"
        assert record.storage_ref is None
        assert [(t.new_data_hash, t.description) for t in record.transformations] == [
            ("0000019d0792f88b" + "cc" * 24, "combined two sources")
        ]

    def test_v2_unregistered(self, v2_contract, mock_chain_deps):
        client = self._client(v2_contract)

        with pytest.raises(DataNotRegisteredError):
            client.get(V2_UNREGISTERED)

    def test_v1_unregistered(self, v1_contract, mock_chain_deps):
        client = self._client(v1_contract)

        with pytest.raises(DataNotRegisteredError):
            client.get(V1_UNREGISTERED)

    def test_v1_record(self, v1_contract, mock_chain_deps):
        client = self._client(v1_contract)

        record = client.get(V1_TRANSFORMED)

        assert record.data_type == "chain-source"
        assert record.storage_ref is None
        assert [(t.new_data_hash, t.description) for t in record.transformations] == [
            (None, "filtered PII")
        ]
