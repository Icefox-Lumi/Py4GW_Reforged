"""Bounded Merchant Rules trading protocol without runtime dependencies.

All identifiers, sequences, digests, and payload fragments travel as exact
bounded strings. A queued message is never treated as delivered; only a
received acknowledgement advances an outgoing fragment.
"""

from collections.abc import Callable
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from hashlib import sha256
import base64
import binascii
import json
import re
import zlib

from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
from Sources.icefox.MerchantRules.trading_rules import TRADE_CENTRAL_CONTROL_TTL_MS
from Sources.icefox.MerchantRules.trading_rules import TRADE_CENTRAL_MAX_PAIR_ATTEMPTS
from Sources.icefox.MerchantRules.trading_rules import TRADE_CENTRAL_MAX_SEQUENCE
from Sources.icefox.MerchantRules.trading_rules import TRADE_CENTRAL_RUN_MAX_TTL_MS
from Sources.icefox.MerchantRules.trading_rules import TRADE_LOCAL_ACCOUNT_SLOT
from Sources.icefox.MerchantRules.trading_rules import TradeCentralPairSpec
from Sources.icefox.MerchantRules.trading_rules import TradeParticipantBinding
from Sources.icefox.MerchantRules.trading_rules import TradeRule
from Sources.icefox.MerchantRules.trading_rules import detect_trade_cycle_blockers
from Sources.icefox.MerchantRules.trading_rules import expand_trade_rules
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_gold_direction
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_participant_bindings
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_rules
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_slot
from Sources.icefox.MerchantRules.trading_rules import serialize_trade_participant_bindings
from Sources.icefox.MerchantRules.trading_rules import serialize_trade_rules
from Sources.icefox.MerchantRules.trading_rules import trade_binding_map

TRADE_PROTOCOL_OPCODE = 20
TRADE_PROTOCOL_MARKER = "MRT1"
TRADE_PROTOCOL_MAX_FIELD_CHARS = 60
TRADE_PROTOCOL_CHUNK_CHARS = 60
TRADE_PROTOCOL_MAX_RAW_BYTES = 4096
TRADE_PROTOCOL_MAX_ENCODED_BYTES = 4096
TRADE_PROTOCOL_MAX_FRAGMENTS = 80
TRADE_PROTOCOL_FRAGMENT_ACK_TIMEOUT_MS = 800
TRADE_PROTOCOL_DEFAULT_TTL_MS = 12_000
TRADE_PROTOCOL_MAX_ASSEMBLY_MS = 15_000
TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS = 3_000

TRADE_PROTOCOL_KIND_HELLO = "H"
TRADE_PROTOCOL_KIND_PLAN = "P"
TRADE_PROTOCOL_KIND_CONSENT = "C"
TRADE_PROTOCOL_KIND_RECEIPT = "R"
TRADE_PROTOCOL_KIND_CANCEL = "X"
TRADE_PROTOCOL_KIND_ACK = "K"
TRADE_PROTOCOL_KIND_RUN = "N"

TRADE_PROTOCOL_DATA_KINDS: tuple[str, ...] = (
    TRADE_PROTOCOL_KIND_HELLO,
    TRADE_PROTOCOL_KIND_PLAN,
    TRADE_PROTOCOL_KIND_CONSENT,
    TRADE_PROTOCOL_KIND_RECEIPT,
    TRADE_PROTOCOL_KIND_CANCEL,
    TRADE_PROTOCOL_KIND_RUN,
)
TRADE_PROTOCOL_KINDS: tuple[str, ...] = (
    *TRADE_PROTOCOL_DATA_KINDS,
    TRADE_PROTOCOL_KIND_ACK,
)

_HEX_8_16 = re.compile(r"^[0-9a-f]{8,16}$")
_HEX_8 = re.compile(r"^[0-9a-f]{8}$")
_HEX_24 = re.compile(r"^[0-9a-f]{24}$")
_HEX_64 = re.compile(r"^[0-9a-f]{64}$")
_ENCODED_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_CENTRAL_REASON_PATTERN = re.compile(r"^[a-z0-9_]{0,40}$")
_CENTRAL_TERMINAL_STATE_PATTERN = re.compile(r"^[a-z0-9_]{1,40}$")

TRADE_CENTRAL_MESSAGE_RUN_OFFER = "central_run_offer"
TRADE_CENTRAL_MESSAGE_RUN_ADMISSION = "central_run_admission"
TRADE_CENTRAL_MESSAGE_PAIR_START = "central_pair_start"
TRADE_CENTRAL_MESSAGE_PAIR_READY = "central_pair_ready"
TRADE_CENTRAL_MESSAGE_PAIR_GO = "central_pair_go"
TRADE_CENTRAL_MESSAGE_PAIR_CANCEL = "central_pair_cancel"
TRADE_CENTRAL_MESSAGE_PAIR_RESULT = "central_pair_result"
TRADE_CENTRAL_MESSAGE_RUN_FINISH = "central_run_finish"
TRADE_CENTRAL_MESSAGE_RUN_STOP = "central_run_stop"
TRADE_CENTRAL_MESSAGE_TYPES: frozenset[str] = frozenset(
    (
        TRADE_CENTRAL_MESSAGE_RUN_OFFER,
        TRADE_CENTRAL_MESSAGE_RUN_ADMISSION,
        TRADE_CENTRAL_MESSAGE_PAIR_START,
        TRADE_CENTRAL_MESSAGE_PAIR_READY,
        TRADE_CENTRAL_MESSAGE_PAIR_GO,
        TRADE_CENTRAL_MESSAGE_PAIR_CANCEL,
        TRADE_CENTRAL_MESSAGE_PAIR_RESULT,
        TRADE_CENTRAL_MESSAGE_RUN_FINISH,
        TRADE_CENTRAL_MESSAGE_RUN_STOP,
    )
)


class TradeProtocolError(ValueError):
    """Raised when a trading protocol value fails a safety gate."""


@dataclass(frozen=True)
class TradeProtocolWireMessage:
    opcode: int
    params: tuple[float, float, float, float]
    extra_data: tuple[str, str, str, str]


@dataclass(frozen=True)
class TradeProtocolEnvelope:
    session_id: str
    txn_id: str
    nonce: str
    kind: str
    seq: int
    fragment_index: int
    fragment_count: int
    total_bytes: int
    digest: str
    chunk: str


@dataclass(frozen=True)
class TradeProtocolMessage:
    session_id: str
    txn_id: str
    kind: str
    payload: dict[str, object]
    digest: str
    received_at_ms: int
    fragment_sequence: int


@dataclass(frozen=True)
class TradeProtocolReceiveResult:
    accepted: bool
    duplicate: bool
    reason: str
    completed_message: TradeProtocolMessage | None = None
    ack_envelope: TradeProtocolEnvelope | None = None
    ack_consumed: bool = False


@dataclass(frozen=True)
class LocalParticipantClaim:
    participant_key: str
    owner_id: str
    session_id: str
    claimed_at_ms: int
    expires_at_ms: int


@dataclass(frozen=True)
class LocalRunClaim:
    run_id: str
    run_digest: str
    generation: int
    coordinator_account_key: str
    claimed_at_ms: int
    expires_at_ms: int
    manifest: "CentralRunManifest | None" = None


class LocalClaimRegistry:
    """Reject competing local coordinators without pretending to be a global lock."""

    def __init__(self) -> None:
        self._claims: dict[str, LocalParticipantClaim] = {}

    @staticmethod
    def _normalize_key(value: str) -> str:
        return str(value or "").strip().lower()

    def _purge_expired(self, now_ms: int) -> None:
        expired = [key for key, claim in self._claims.items() if int(now_ms) >= claim.expires_at_ms]
        for key in expired:
            del self._claims[key]

    def get_claim(
        self,
        participant_key: str,
        now_ms: int,
    ) -> LocalParticipantClaim | None:
        self._purge_expired(now_ms)
        return self._claims.get(self._normalize_key(participant_key))

    def claim(
        self,
        participant_key: str,
        owner_id: str,
        session_id: str,
        now_ms: int,
        ttl_ms: int,
    ) -> tuple[bool, str]:
        key = self._normalize_key(participant_key)
        owner = str(owner_id or "").strip()
        session = str(session_id or "").strip()
        if not key or not owner or not session:
            return False, "Local trading claim requires a participant, owner, and session."
        if int(ttl_ms) <= 0:
            return False, "Local trading claim expiry must be positive."
        self._purge_expired(now_ms)
        existing = self._claims.get(key)
        if existing is not None:
            if existing.owner_id == owner and existing.session_id == session:
                self._claims[key] = LocalParticipantClaim(
                    participant_key=key,
                    owner_id=owner,
                    session_id=session,
                    claimed_at_ms=existing.claimed_at_ms,
                    expires_at_ms=max(
                        existing.expires_at_ms,
                        int(now_ms) + int(ttl_ms),
                    ),
                )
                return True, ""
            return False, "Local participant is already claimed by another trading session."
        self._claims[key] = LocalParticipantClaim(
            participant_key=key,
            owner_id=owner,
            session_id=session,
            claimed_at_ms=int(now_ms),
            expires_at_ms=int(now_ms) + int(ttl_ms),
        )
        return True, ""

    def release(
        self,
        participant_key: str,
        owner_id: str,
        session_id: str,
    ) -> bool:
        key = self._normalize_key(participant_key)
        claim = self._claims.get(key)
        if claim is None:
            return False
        if claim.owner_id != str(owner_id or "").strip():
            return False
        if claim.session_id != str(session_id or "").strip():
            return False
        del self._claims[key]
        return True

    def is_claimed(self, participant_key: str, now_ms: int) -> bool:
        return self.get_claim(participant_key, now_ms) is not None


@dataclass(frozen=True)
class TradeParticipantIdentity:
    slot_id: str
    account_key: str
    character_name: str
    agent_id: int
    map_id: int
    region: int
    district: int
    language: int
    party_id: int
    group_id: int
    isolated: bool
    map_ready: bool
    in_outpost: bool
    live_presence: bool
    observed_at_ms: int
    ready_guild_hall: bool = False


@dataclass(frozen=True)
class TradePairPolicyResult:
    allowed: bool
    reason: str


def trade_pair_policy_allows(
    local: TradeParticipantIdentity,
    peer: TradeParticipantIdentity,
    *,
    now_ms: int,
    max_age_ms: int = TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS,
) -> TradePairPolicyResult:
    """Apply the existing shared-memory party, group, and isolation policy."""

    local_account = str(local.account_key or "").strip().lower()
    peer_account = str(peer.account_key or "").strip().lower()
    local_character = str(local.character_name or "").strip()
    peer_character = str(peer.character_name or "").strip()
    if not local_account or not peer_account or not local_character or not peer_character:
        return TradePairPolicyResult(False, "Exact account and character identities are required.")
    if local_account == peer_account:
        return TradePairPolicyResult(False, "Sender and receiver must be different accounts.")
    if local.agent_id <= 0 or peer.agent_id <= 0:
        return TradePairPolicyResult(False, "Exact live agent identities are required.")
    if not local.map_ready or not peer.map_ready:
        return TradePairPolicyResult(False, "Both accounts must have a ready map.")
    if not local.in_outpost or not peer.in_outpost:
        return TradePairPolicyResult(False, "Both accounts must be in an outpost.")
    if not local.live_presence or not peer.live_presence:
        return TradePairPolicyResult(False, "Reciprocal live peer presence is required.")
    local_age = int(now_ms) - int(local.observed_at_ms)
    peer_age = int(now_ms) - int(peer.observed_at_ms)
    if local_age < 0 or peer_age < 0 or local_age > max_age_ms or peer_age > max_age_ms:
        return TradePairPolicyResult(False, "Participant presence is stale.")
    local_map_id = int(local.map_id)
    peer_map_id = int(peer.map_id)
    if local_map_id <= 0 or peer_map_id <= 0:
        return TradePairPolicyResult(False, "Both accounts need a positive exact map identity.")
    local_map = (local_map_id, int(local.region), int(local.district), int(local.language))
    peer_map = (peer_map_id, int(peer.region), int(peer.district), int(peer.language))
    exact_hall_anchor = bool(
        local.ready_guild_hall
        and local_map_id > 0
        and peer_map_id == local_map_id
        and int(local.district) == int(peer.district)
        and int(local.language) == int(peer.language)
    )
    if local_map != peer_map and not exact_hall_anchor:
        return TradePairPolicyResult(False, "Participants are not in the same map instance.")

    if local.group_id > 0 and local.group_id == peer.group_id:
        return TradePairPolicyResult(True, "")
    if local.isolated or peer.isolated:
        return TradePairPolicyResult(False, "Account isolation does not allow this pair.")
    if local.party_id > 0 and local.party_id == peer.party_id:
        return TradePairPolicyResult(True, "")
    if local.group_id == 0 and peer.group_id == 0:
        return TradePairPolicyResult(True, "")
    return TradePairPolicyResult(False, "Participants are not in the same party or allowed group.")


def canonical_trade_payload_bytes(payload: Mapping[str, object]) -> bytes:
    try:
        canonical = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
    except (TypeError, ValueError) as exc:
        raise TradeProtocolError("Trading payload is not canonical JSON.") from exc
    encoded = canonical.encode("ascii")
    if len(encoded) > TRADE_PROTOCOL_MAX_RAW_BYTES:
        raise TradeProtocolError("Trading payload exceeds the bounded size limit.")
    return encoded


def compute_trade_plan_digest(plan: Mapping[str, object]) -> str:
    return sha256(canonical_trade_payload_bytes(plan)).hexdigest()


def encode_trade_payload(
    payload: Mapping[str, object],
) -> tuple[str, str, str, tuple[str, ...]]:
    raw = canonical_trade_payload_bytes(payload)
    digest_full = sha256(raw).hexdigest()
    compressed = zlib.compress(raw, 9)
    encoded = base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")
    if len(encoded) > TRADE_PROTOCOL_MAX_ENCODED_BYTES:
        raise TradeProtocolError("Encoded trading payload exceeds the bounded size limit.")
    chunks = tuple(
        encoded[index : index + TRADE_PROTOCOL_CHUNK_CHARS]
        for index in range(0, len(encoded), TRADE_PROTOCOL_CHUNK_CHARS)
    )
    if not chunks or len(chunks) > TRADE_PROTOCOL_MAX_FRAGMENTS:
        raise TradeProtocolError("Trading payload needs too many protocol fragments.")
    return encoded, digest_full, digest_full[:24], chunks


def decode_trade_payload(
    encoded: str,
    expected_digest_prefix: str,
) -> tuple[dict[str, object], str]:
    if not encoded or not _ENCODED_PATTERN.fullmatch(encoded):
        raise TradeProtocolError("Encoded trading payload is malformed.")
    if len(encoded) > TRADE_PROTOCOL_MAX_ENCODED_BYTES:
        raise TradeProtocolError("Encoded trading payload exceeds the bounded size limit.")
    padding = "=" * ((4 - len(encoded) % 4) % 4)
    try:
        compressed = base64.b64decode(
            (encoded + padding).encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
    except (ValueError, binascii.Error) as exc:
        raise TradeProtocolError("Encoded trading payload is malformed.") from exc
    try:
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(
            compressed,
            TRADE_PROTOCOL_MAX_RAW_BYTES + 1,
        )
        if len(raw) > TRADE_PROTOCOL_MAX_RAW_BYTES or not decompressor.eof or decompressor.unconsumed_tail:
            raise TradeProtocolError("Trading payload exceeded the bounded decompression limit.")
    except zlib.error as exc:
        raise TradeProtocolError("Trading payload compression is malformed.") from exc
    digest_full = sha256(raw).hexdigest()
    if digest_full[:24] != expected_digest_prefix:
        raise TradeProtocolError("Trading payload digest does not match.")
    try:
        decoded = json.loads(raw.decode("ascii"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TradeProtocolError("Trading payload JSON is malformed.") from exc
    if not isinstance(decoded, dict):
        raise TradeProtocolError("Trading payload must be an object.")
    return dict(decoded), digest_full


def _require_field(value: str, *, label: str) -> str:
    text = str(value)
    if len(text) > TRADE_PROTOCOL_MAX_FIELD_CHARS:
        raise TradeProtocolError(f"{label} exceeds the bounded message field.")
    return text


def encode_trade_envelope(envelope: TradeProtocolEnvelope) -> TradeProtocolWireMessage:
    if not _HEX_8_16.fullmatch(envelope.session_id):
        raise TradeProtocolError("Trading session ID must be exact lowercase hex.")
    if not _HEX_8_16.fullmatch(envelope.txn_id):
        raise TradeProtocolError("Trading transaction ID must be exact lowercase hex.")
    if not _HEX_8.fullmatch(envelope.nonce):
        raise TradeProtocolError("Trading envelope nonce must be exact lowercase hex.")
    if envelope.kind not in TRADE_PROTOCOL_KINDS:
        raise TradeProtocolError("Trading envelope kind is not recognized.")
    if envelope.seq <= 0:
        raise TradeProtocolError("Trading fragment sequence must be positive.")
    if not _HEX_24.fullmatch(envelope.digest):
        raise TradeProtocolError("Trading digest prefix is malformed.")
    if envelope.fragment_count <= 0 or envelope.fragment_count > TRADE_PROTOCOL_MAX_FRAGMENTS:
        raise TradeProtocolError("Trading fragment count is out of bounds.")
    if envelope.kind == TRADE_PROTOCOL_KIND_ACK:
        if (
            envelope.fragment_count != 1
            or envelope.fragment_index < 0
            or envelope.fragment_index >= TRADE_PROTOCOL_MAX_FRAGMENTS
            or envelope.total_bytes != 0
            or envelope.chunk
        ):
            raise TradeProtocolError("Trading acknowledgement shape is malformed.")
    elif envelope.fragment_index < 0 or envelope.fragment_index >= envelope.fragment_count:
        raise TradeProtocolError("Trading fragment index is out of bounds.")
    if envelope.total_bytes < 0 or envelope.total_bytes > TRADE_PROTOCOL_MAX_ENCODED_BYTES:
        raise TradeProtocolError("Trading payload length is out of bounds.")

    extra0 = _require_field(
        f"{TRADE_PROTOCOL_MARKER}:{envelope.session_id}:{envelope.txn_id}:{envelope.nonce}",
        label="Envelope header",
    )
    extra1 = _require_field(
        ":".join(
            (
                envelope.kind,
                str(envelope.seq),
                str(envelope.fragment_index),
                str(envelope.fragment_count),
                str(envelope.total_bytes),
                envelope.digest,
            )
        ),
        label="Fragment header",
    )
    extra2 = _require_field(envelope.chunk, label="Payload fragment")
    return TradeProtocolWireMessage(
        opcode=TRADE_PROTOCOL_OPCODE,
        params=(float(TRADE_PROTOCOL_OPCODE), 0.0, 0.0, 0.0),
        extra_data=(extra0, extra1, extra2, ""),
    )


def decode_trade_envelope(
    opcode: int,
    extra_data: tuple[str, str, str, str],
) -> TradeProtocolEnvelope:
    if int(opcode) != TRADE_PROTOCOL_OPCODE:
        raise TradeProtocolError("Trading protocol opcode does not match.")
    extra0, extra1, extra2, extra3 = extra_data
    for label, value in (
        ("Envelope header", extra0),
        ("Fragment header", extra1),
        ("Payload fragment", extra2),
        ("Envelope trailer", extra3),
    ):
        _require_field(value, label=label)
    if extra3:
        raise TradeProtocolError("Trading envelope trailer must be empty.")
    marker, separator, remainder = extra0.partition(":")
    if marker != TRADE_PROTOCOL_MARKER or not separator:
        raise TradeProtocolError("Trading envelope marker is not recognized.")
    session_id, separator, remainder = remainder.partition(":")
    txn_id, separator2, nonce = remainder.partition(":")
    if not separator or not separator2 or not _HEX_8_16.fullmatch(session_id):
        raise TradeProtocolError("Trading session identity is malformed.")
    if not _HEX_8_16.fullmatch(txn_id):
        raise TradeProtocolError("Trading transaction identity is malformed.")
    if not _HEX_8.fullmatch(nonce):
        raise TradeProtocolError("Trading envelope nonce is malformed.")

    parts = extra1.split(":")
    if len(parts) != 6:
        raise TradeProtocolError("Trading fragment header is malformed.")
    kind, seq_text, index_text, count_text, total_text, digest = parts
    if kind not in TRADE_PROTOCOL_KINDS:
        raise TradeProtocolError("Trading envelope kind is not recognized.")
    if not seq_text.isdigit() or not index_text.isdigit() or not count_text.isdigit() or not total_text.isdigit():
        raise TradeProtocolError("Trading fragment numbers are malformed.")
    seq = int(seq_text)
    fragment_index = int(index_text)
    fragment_count = int(count_text)
    total_bytes = int(total_text)
    if not _HEX_24.fullmatch(digest):
        raise TradeProtocolError("Trading digest prefix is malformed.")
    if seq <= 0:
        raise TradeProtocolError("Trading fragment sequence must be positive.")
    if fragment_count <= 0 or fragment_count > TRADE_PROTOCOL_MAX_FRAGMENTS:
        raise TradeProtocolError("Trading fragment count is out of bounds.")
    if kind == TRADE_PROTOCOL_KIND_ACK:
        if (
            fragment_count != 1
            or fragment_index < 0
            or fragment_index >= TRADE_PROTOCOL_MAX_FRAGMENTS
            or total_bytes != 0
            or extra2
        ):
            raise TradeProtocolError("Trading acknowledgement shape is malformed.")
    else:
        if fragment_index < 0 or fragment_index >= fragment_count:
            raise TradeProtocolError("Trading fragment index is out of bounds.")
        if total_bytes < 0 or total_bytes > TRADE_PROTOCOL_MAX_ENCODED_BYTES:
            raise TradeProtocolError("Trading payload length is out of bounds.")
        if not extra2:
            raise TradeProtocolError("Trading data fragment is empty.")
    return TradeProtocolEnvelope(
        session_id=session_id,
        txn_id=txn_id,
        nonce=nonce,
        kind=kind,
        seq=seq,
        fragment_index=fragment_index,
        fragment_count=fragment_count,
        total_bytes=total_bytes,
        digest=digest,
        chunk=extra2,
    )


@dataclass
class _OutgoingMessage:
    kind: str
    chunks: tuple[str, ...]
    digest_full: str
    digest_prefix: str
    next_fragment_index: int = 0
    outstanding_seq: int = 0
    outstanding_index: int = -1
    outstanding_nonce: str = ""
    outstanding_sent_at_ms: int = -1


@dataclass
class _IncomingAssembly:
    kind: str
    fragment_count: int
    total_bytes: int
    digest_prefix: str
    chunks: list[str] = field(default_factory=list)


class TradeProtocolChannel:
    """One exact transaction channel with one unacknowledged outgoing fragment."""

    def __init__(
        self,
        *,
        session_id: str,
        txn_id: str,
        local_account_key: str,
        peer_account_key: str,
        local_slot: str,
        peer_slot: str,
        created_at_ms: int,
        expires_at_ms: int,
        fragment_ack_timeout_ms: int = TRADE_PROTOCOL_FRAGMENT_ACK_TIMEOUT_MS,
        nonce_factory: Callable[[int], str] | None = None,
        central_pair_authorized: bool = False,
    ) -> None:
        if not _HEX_8_16.fullmatch(str(session_id)):
            raise TradeProtocolError("Trading session ID must be exact lowercase hex.")
        if not _HEX_8_16.fullmatch(str(txn_id)):
            raise TradeProtocolError("Trading transaction ID must be exact lowercase hex.")
        self.session_id = str(session_id)
        self.txn_id = str(txn_id)
        self.local_account_key = str(local_account_key or "").strip().lower()
        self.peer_account_key = str(peer_account_key or "").strip().lower()
        self.local_slot = str(local_slot or "").strip()
        self.peer_slot = str(peer_slot or "").strip()
        if not self.local_account_key or not self.peer_account_key:
            raise TradeProtocolError("Trading channel requires exact local and peer accounts.")
        if self.local_account_key == self.peer_account_key:
            raise TradeProtocolError("Trading channel local and peer accounts must differ.")
        self.created_at_ms = int(created_at_ms)
        self.expires_at_ms = int(expires_at_ms)
        self.central_pair_authorized = bool(central_pair_authorized)
        self.fragment_ack_timeout_ms = max(1, int(fragment_ack_timeout_ms))
        self._nonce_factory = nonce_factory
        self._nonce_counter = 0
        self._next_send_seq = 1
        self._expected_recv_seq = 1
        self._outgoing: _OutgoingMessage | None = None
        self._incoming: _IncomingAssembly | None = None
        self._last_fragment_seq = 0
        self._last_fragment_index = -1
        self._last_fragment_digest = ""
        self._last_fragment_kind = ""
        self._last_fragment_count = 0
        self._last_fragment_total = 0
        self._last_fragment_chunk = ""
        self._last_fragment_nonce = ""
        self._last_receipt_ms = -1
        self._closed_reason = ""
        self._delivered_keys: set[tuple[str, str, str]] = set()

    def is_expired(self, now_ms: int) -> bool:
        return int(now_ms) >= self.expires_at_ms

    def close(self, reason: str) -> None:
        if not self._closed_reason:
            self._closed_reason = str(reason or "Trading channel closed.")
        self._outgoing = None
        self._incoming = None

    @property
    def closed_reason(self) -> str:
        return self._closed_reason

    @property
    def last_receipt_ms(self) -> int:
        return self._last_receipt_ms

    @property
    def has_outstanding_fragment(self) -> bool:
        return bool(self._outgoing is not None and self._outgoing.outstanding_index >= 0)

    @property
    def has_pending_outgoing_message(self) -> bool:
        return self._outgoing is not None

    def _next_nonce(self) -> str:
        self._nonce_counter += 1
        if self._nonce_factory is not None:
            nonce = str(self._nonce_factory(self._nonce_counter))
        else:
            seed = self.session_id + ":" + self.txn_id + ":" + str(self._nonce_counter)
            nonce = sha256(seed.encode("ascii")).hexdigest()[:8]
        if not _HEX_8.fullmatch(nonce):
            raise TradeProtocolError("Trading nonce factory returned malformed hex.")
        return nonce

    def start_message(
        self,
        kind: str,
        payload: Mapping[str, object],
        now_ms: int,
    ) -> None:
        if self._closed_reason:
            raise TradeProtocolError(self._closed_reason)
        if self.is_expired(now_ms):
            self.close("Trading session expired.")
            raise TradeProtocolError(self.closed_reason)
        if kind not in TRADE_PROTOCOL_DATA_KINDS:
            raise TradeProtocolError("Only data message kinds can be started.")
        if self._outgoing is not None:
            raise TradeProtocolError("Only one outgoing acknowledged trading message is allowed.")
        _encoded, digest_full, digest_prefix, chunks = encode_trade_payload(payload)
        self._outgoing = _OutgoingMessage(
            kind=kind,
            chunks=chunks,
            digest_full=digest_full,
            digest_prefix=digest_prefix,
        )

    def poll_outgoing(self, now_ms: int) -> TradeProtocolEnvelope | None:
        if self._closed_reason:
            return None
        if self.is_expired(now_ms):
            self.close("Trading session expired.")
            return None
        outgoing = self._outgoing
        if outgoing is None:
            return None
        if outgoing.outstanding_index >= 0:
            if int(now_ms) - outgoing.outstanding_sent_at_ms < self.fragment_ack_timeout_ms:
                return None
            outgoing.outstanding_sent_at_ms = int(now_ms)
            return TradeProtocolEnvelope(
                session_id=self.session_id,
                txn_id=self.txn_id,
                nonce=outgoing.outstanding_nonce,
                kind=outgoing.kind,
                seq=outgoing.outstanding_seq,
                fragment_index=outgoing.outstanding_index,
                fragment_count=len(outgoing.chunks),
                total_bytes=sum(len(chunk) for chunk in outgoing.chunks),
                digest=outgoing.digest_prefix,
                chunk=outgoing.chunks[outgoing.outstanding_index],
            )
        index = outgoing.next_fragment_index
        if index >= len(outgoing.chunks):
            self._outgoing = None
            return None
        seq = self._next_send_seq
        self._next_send_seq += 1
        nonce = self._next_nonce()
        outgoing.outstanding_seq = seq
        outgoing.outstanding_index = index
        outgoing.outstanding_nonce = nonce
        outgoing.outstanding_sent_at_ms = int(now_ms)
        return TradeProtocolEnvelope(
            session_id=self.session_id,
            txn_id=self.txn_id,
            nonce=nonce,
            kind=outgoing.kind,
            seq=seq,
            fragment_index=index,
            fragment_count=len(outgoing.chunks),
            total_bytes=sum(len(chunk) for chunk in outgoing.chunks),
            digest=outgoing.digest_prefix,
            chunk=outgoing.chunks[index],
        )

    def _ack_envelope(
        self,
        *,
        seq: int,
        fragment_index: int,
        digest: str,
    ) -> TradeProtocolEnvelope:
        return TradeProtocolEnvelope(
            session_id=self.session_id,
            txn_id=self.txn_id,
            nonce=self._next_nonce(),
            kind=TRADE_PROTOCOL_KIND_ACK,
            seq=seq,
            fragment_index=fragment_index,
            fragment_count=1,
            total_bytes=0,
            digest=digest,
            chunk="",
        )

    def _receive_ack(
        self,
        envelope: TradeProtocolEnvelope,
        now_ms: int,
    ) -> TradeProtocolReceiveResult:
        outgoing = self._outgoing
        if outgoing is None or outgoing.outstanding_index < 0:
            return TradeProtocolReceiveResult(
                accepted=False,
                duplicate=False,
                reason="No acknowledged trading fragment is outstanding.",
            )
        if (
            envelope.seq != outgoing.outstanding_seq
            or envelope.fragment_index != outgoing.outstanding_index
            or envelope.digest != outgoing.digest_prefix
        ):
            return TradeProtocolReceiveResult(
                accepted=False,
                duplicate=False,
                reason="Acknowledgement does not match the outstanding fragment.",
            )
        outgoing.outstanding_index = -1
        outgoing.outstanding_seq = 0
        outgoing.outstanding_nonce = ""
        outgoing.outstanding_sent_at_ms = -1
        outgoing.next_fragment_index += 1
        self._last_receipt_ms = int(now_ms)
        if outgoing.next_fragment_index >= len(outgoing.chunks):
            self._outgoing = None
        return TradeProtocolReceiveResult(
            accepted=True,
            duplicate=False,
            reason="",
            ack_consumed=True,
        )

    def receive_envelope(
        self,
        envelope: TradeProtocolEnvelope,
        now_ms: int,
    ) -> TradeProtocolReceiveResult:
        if self._closed_reason:
            return TradeProtocolReceiveResult(False, False, self._closed_reason)
        if self.is_expired(now_ms):
            self.close("Trading session expired.")
            return TradeProtocolReceiveResult(False, False, self.closed_reason)
        if envelope.session_id != self.session_id or envelope.txn_id != self.txn_id:
            return TradeProtocolReceiveResult(
                False,
                False,
                "Trading envelope session or transaction does not match.",
            )
        if envelope.kind == TRADE_PROTOCOL_KIND_ACK:
            return self._receive_ack(envelope, now_ms)
        if envelope.kind not in TRADE_PROTOCOL_DATA_KINDS:
            return TradeProtocolReceiveResult(False, False, "Unknown trading envelope kind.")

        if envelope.seq < self._expected_recv_seq:
            if (
                envelope.seq == self._last_fragment_seq
                and envelope.fragment_index == self._last_fragment_index
                and envelope.digest == self._last_fragment_digest
                and envelope.kind == self._last_fragment_kind
                and envelope.fragment_count == self._last_fragment_count
                and envelope.total_bytes == self._last_fragment_total
                and envelope.chunk == self._last_fragment_chunk
                and envelope.nonce == self._last_fragment_nonce
            ):
                self._last_receipt_ms = int(now_ms)
                return TradeProtocolReceiveResult(
                    accepted=True,
                    duplicate=True,
                    reason="",
                    ack_envelope=self._ack_envelope(
                        seq=envelope.seq,
                        fragment_index=envelope.fragment_index,
                        digest=envelope.digest,
                    ),
                )
            return TradeProtocolReceiveResult(
                False,
                False,
                "Conflicting repeated or replayed trading fragment.",
            )
        if envelope.seq > self._expected_recv_seq:
            return TradeProtocolReceiveResult(
                False,
                False,
                "Out-of-order trading fragment sequence.",
            )

        assembly = self._incoming
        expected_index = 0 if assembly is None else len(assembly.chunks)
        if envelope.fragment_index != expected_index:
            return TradeProtocolReceiveResult(
                False,
                False,
                "Trading fragment index is out of order.",
            )
        if assembly is None:
            assembly = _IncomingAssembly(
                kind=envelope.kind,
                fragment_count=envelope.fragment_count,
                total_bytes=envelope.total_bytes,
                digest_prefix=envelope.digest,
            )
            self._incoming = assembly
        elif (
            assembly.kind != envelope.kind
            or assembly.fragment_count != envelope.fragment_count
            or assembly.total_bytes != envelope.total_bytes
            or assembly.digest_prefix != envelope.digest
        ):
            return TradeProtocolReceiveResult(
                False,
                False,
                "Trading fragment metadata changed mid-message.",
            )
        if not envelope.chunk or len(envelope.chunk) > TRADE_PROTOCOL_CHUNK_CHARS:
            return TradeProtocolReceiveResult(
                False,
                False,
                "Trading fragment payload length is invalid.",
            )
        if not assembly.chunks and len(envelope.chunk) < TRADE_PROTOCOL_CHUNK_CHARS and envelope.fragment_count > 1:
            return TradeProtocolReceiveResult(
                False,
                False,
                "Non-final trading fragment is shorter than the bounded chunk.",
            )

        candidate_chunks = [*assembly.chunks, envelope.chunk]
        if len(candidate_chunks) < assembly.fragment_count:
            assembly.chunks.append(envelope.chunk)
            self._expected_recv_seq += 1
            self._last_fragment_seq = envelope.seq
            self._last_fragment_index = envelope.fragment_index
            self._last_fragment_digest = envelope.digest
            self._last_fragment_kind = envelope.kind
            self._last_fragment_count = envelope.fragment_count
            self._last_fragment_total = envelope.total_bytes
            self._last_fragment_chunk = envelope.chunk
            self._last_fragment_nonce = envelope.nonce
            self._last_receipt_ms = int(now_ms)
            ack_envelope = self._ack_envelope(
                seq=envelope.seq,
                fragment_index=envelope.fragment_index,
                digest=envelope.digest,
            )
            return TradeProtocolReceiveResult(
                accepted=True,
                duplicate=False,
                reason="",
                ack_envelope=ack_envelope,
            )

        encoded = "".join(candidate_chunks)
        if len(encoded) != assembly.total_bytes:
            self._incoming = None
            return TradeProtocolReceiveResult(
                False,
                False,
                "Assembled trading payload length does not match.",
            )
        self._incoming = None
        try:
            payload, digest_full = decode_trade_payload(
                encoded,
                assembly.digest_prefix,
            )
        except TradeProtocolError as exc:
            return TradeProtocolReceiveResult(
                False,
                False,
                str(exc),
            )
        self._expected_recv_seq += 1
        self._last_fragment_seq = envelope.seq
        self._last_fragment_index = envelope.fragment_index
        self._last_fragment_digest = envelope.digest
        self._last_fragment_kind = envelope.kind
        self._last_fragment_count = envelope.fragment_count
        self._last_fragment_total = envelope.total_bytes
        self._last_fragment_chunk = envelope.chunk
        self._last_fragment_nonce = envelope.nonce
        self._last_receipt_ms = int(now_ms)
        ack_envelope = self._ack_envelope(
            seq=envelope.seq,
            fragment_index=envelope.fragment_index,
            digest=envelope.digest,
        )
        message = TradeProtocolMessage(
            session_id=self.session_id,
            txn_id=self.txn_id,
            kind=assembly.kind,
            payload=payload,
            digest=digest_full,
            received_at_ms=int(now_ms),
            fragment_sequence=envelope.seq,
        )
        return TradeProtocolReceiveResult(
            accepted=True,
            duplicate=False,
            reason="",
            completed_message=message,
            ack_envelope=ack_envelope,
        )


@dataclass(frozen=True)
class TradeProtocolEvent:
    peer_account_key: str
    session_id: str
    txn_id: str
    message: TradeProtocolMessage


@dataclass(frozen=True)
class TradeProtocolRouteResult:
    accepted: bool
    reason: str
    duplicate: bool = False
    ack_envelope: TradeProtocolEnvelope | None = None
    event: TradeProtocolEvent | None = None


class TradeProtocolManager:
    """Route bounded envelopes for one local account and its active channels."""

    def __init__(self, local_account_key: str, local_owner_id: str) -> None:
        self.local_account_key = str(local_account_key or "").strip().lower()
        self.local_owner_id = str(local_owner_id or "").strip()
        if not self.local_account_key or not self.local_owner_id:
            raise TradeProtocolError("Trading protocol manager requires exact local identity.")
        self.claims = LocalClaimRegistry()
        self._run_claim: LocalRunClaim | None = None
        self._finished_runs: dict[str, tuple[str, int, str]] = {}
        self._channels: dict[tuple[str, str, str], TradeProtocolChannel] = {}
        self._events: list[TradeProtocolEvent] = []
        self._expired_claim_releases: set[tuple[str, str, str]] = set()

    def _retain_finished_run(
        self,
        run_id: str,
        run_digest: str,
        generation: int,
        status: str,
    ) -> None:
        key = str(run_id or "").strip()
        if not key:
            return
        self._finished_runs[key] = (
            str(run_digest or ""),
            int(generation),
            str(status or ""),
        )

    def get_finished_run(
        self,
        run_id: str,
    ) -> tuple[str, int, str] | None:
        return self._finished_runs.get(str(run_id or "").strip())

    def get_run_claim(self, now_ms: int) -> LocalRunClaim | None:
        claim = self._run_claim
        if claim is None:
            return None
        if int(now_ms) >= int(claim.expires_at_ms):
            self._run_claim = None
            self._retain_finished_run(
                claim.run_id,
                claim.run_digest,
                claim.generation,
                "expired",
            )
            return None
        return claim

    def claim_run(
        self,
        *,
        run_id: str,
        run_digest: str,
        generation: int,
        coordinator_account_key: str,
        now_ms: int,
        expires_at_ms: int,
        manifest: "CentralRunManifest | None" = None,
    ) -> tuple[bool, str]:
        normalized_run_id = str(run_id or "").strip()
        normalized_digest = str(run_digest or "").strip().lower()
        coordinator = str(coordinator_account_key or "").strip().lower()
        safe_generation = int(generation)
        if (
            not normalized_run_id
            or not _HEX_64.fullmatch(normalized_digest)
            or safe_generation <= 0
            or not coordinator
            or int(expires_at_ms) <= int(now_ms)
        ):
            return False, "run_expired"
        finished = self._finished_runs.get(normalized_run_id)
        if finished is not None:
            status = finished[2]
            if status == "completed":
                return False, "run_completed"
            return False, "run_expired"
        active = self.get_run_claim(now_ms)
        if active is not None:
            if (
                active.run_id == normalized_run_id
                and active.run_digest == normalized_digest
                and int(active.generation) == safe_generation
                and active.coordinator_account_key == coordinator
            ):
                if active.manifest is None and manifest is not None:
                    self._run_claim = LocalRunClaim(
                        run_id=active.run_id,
                        run_digest=active.run_digest,
                        generation=active.generation,
                        coordinator_account_key=active.coordinator_account_key,
                        claimed_at_ms=active.claimed_at_ms,
                        expires_at_ms=active.expires_at_ms,
                        manifest=manifest,
                    )
                return True, ""
            return False, "claim_conflict"
        if self.claims.is_claimed(self.local_account_key, now_ms):
            return False, "claim_conflict"
        self._run_claim = LocalRunClaim(
            run_id=normalized_run_id,
            run_digest=normalized_digest,
            generation=safe_generation,
            coordinator_account_key=coordinator,
            claimed_at_ms=int(now_ms),
            expires_at_ms=int(expires_at_ms),
            manifest=manifest,
        )
        return True, ""

    def release_run_claim(
        self,
        *,
        run_id: str,
        run_digest: str,
        generation: int,
        status: str,
    ) -> bool:
        claim = self._run_claim
        if claim is None:
            return False
        if (
            claim.run_id != str(run_id or "").strip()
            or claim.run_digest != str(run_digest or "").strip().lower()
            or int(claim.generation) != int(generation)
        ):
            return False
        self._run_claim = None
        self._retain_finished_run(
            claim.run_id,
            claim.run_digest,
            claim.generation,
            status,
        )
        return True

    def _central_pair_authorization_reason(
        self,
        run_claim: LocalRunClaim | None,
        peer_account_key: str,
        session_id: str,
        txn_id: str,
    ) -> str:
        if run_claim is None:
            return "No active central run authorizes this trading pair."
        manifest = run_claim.manifest
        if (
            manifest is None
            or manifest.run_id != run_claim.run_id
            or manifest.run_digest != run_claim.run_digest
            or int(manifest.generation) != int(run_claim.generation)
        ):
            return "The active central run does not authorize this trading pair."
        peer = str(peer_account_key or "").strip().lower()
        session = str(session_id or "").strip()
        txn = str(txn_id or "").strip()
        local_account = self.local_account_key
        for spec in manifest.pair_specs:
            for attempt in range(1, TRADE_CENTRAL_MAX_PAIR_ATTEMPTS + 1):
                pair_session, pair_txn = central_pair_transaction_ids(
                    manifest.run_digest,
                    manifest.generation,
                    spec.pair_index,
                    attempt,
                )
                if pair_session != session or pair_txn != txn:
                    continue
                if local_account == spec.sender_account_key and peer == spec.receiver_account_key:
                    return ""
                if local_account == spec.receiver_account_key and peer == spec.sender_account_key:
                    return ""
                return "The central pair session belongs to different endpoints."
        return "The trading pair is not authorized by the active central run."

    def _central_session_claim_authorized(
        self,
        run_claim: LocalRunClaim | None,
        session_id: str,
    ) -> bool:
        manifest = run_claim.manifest if run_claim is not None else None
        if manifest is None:
            return False
        local_account = self.local_account_key
        for spec in manifest.pair_specs:
            if local_account not in (
                spec.sender_account_key,
                spec.receiver_account_key,
            ):
                continue
            for attempt in range(1, TRADE_CENTRAL_MAX_PAIR_ATTEMPTS + 1):
                pair_session, _pair_txn = central_pair_transaction_ids(
                    manifest.run_digest,
                    manifest.generation,
                    spec.pair_index,
                    attempt,
                )
                if pair_session == str(session_id or "").strip():
                    return True
        return False

    @staticmethod
    def _channel_key(
        peer_account_key: str,
        session_id: str,
        txn_id: str,
    ) -> tuple[str, str, str]:
        return (
            str(peer_account_key or "").strip().lower(),
            str(session_id or "").strip(),
            str(txn_id or "").strip(),
        )

    def open_channel(
        self,
        *,
        session_id: str,
        txn_id: str,
        peer_account_key: str,
        local_slot: str,
        peer_slot: str,
        now_ms: int,
        expires_at_ms: int,
        claim_local: bool = True,
    ) -> TradeProtocolChannel:
        peer_account = str(peer_account_key or "").strip().lower()
        key = self._channel_key(peer_account, session_id, txn_id)
        active_run = self.get_run_claim(now_ms)
        central_pair_authorized = False
        if claim_local and active_run is not None:
            authorization_reason = self._central_pair_authorization_reason(
                active_run,
                peer_account,
                session_id,
                txn_id,
            )
            if authorization_reason:
                raise TradeProtocolError(authorization_reason)
            central_pair_authorized = True
        existing = self._channels.get(key)
        if existing is not None and not existing.is_expired(now_ms) and not existing.closed_reason:
            raise TradeProtocolError("Trading channel is already active.")
        if claim_local:
            ttl_ms = int(expires_at_ms) - int(now_ms)
            ok, reason = self.claims.claim(
                self.local_account_key,
                self.local_owner_id,
                session_id,
                now_ms,
                ttl_ms,
            )
            if not ok:
                raise TradeProtocolError(reason)
        self._expired_claim_releases.discard(key)
        channel = TradeProtocolChannel(
            session_id=session_id,
            txn_id=txn_id,
            local_account_key=self.local_account_key,
            peer_account_key=peer_account,
            local_slot=local_slot,
            peer_slot=peer_slot,
            created_at_ms=now_ms,
            expires_at_ms=expires_at_ms,
            central_pair_authorized=central_pair_authorized,
        )
        self._channels[key] = channel
        return channel

    def register_channel(self, channel: TradeProtocolChannel) -> None:
        if channel.local_account_key != self.local_account_key:
            raise TradeProtocolError("Trading channel local account does not match this manager.")
        key = self._channel_key(
            channel.peer_account_key,
            channel.session_id,
            channel.txn_id,
        )
        self._expired_claim_releases.discard(key)
        self._channels[key] = channel

    def get_channel(
        self,
        peer_account_key: str,
        session_id: str,
        txn_id: str,
    ) -> TradeProtocolChannel | None:
        return self._channels.get(self._channel_key(peer_account_key, session_id, txn_id))

    def activate_local_claim(
        self,
        session_id: str,
        now_ms: int,
        ttl_ms: int,
    ) -> tuple[bool, str]:
        active_run = self.get_run_claim(now_ms)
        if active_run is not None and not any(
            channel.local_account_key == self.local_account_key
            and channel.session_id == session_id
            and bool(channel.central_pair_authorized)
            for channel in self._channels.values()
        ):
            return False, "A central trading run does not authorize this local session."
        return self.claims.claim(
            self.local_account_key,
            self.local_owner_id,
            session_id,
            now_ms,
            ttl_ms,
        )

    def release_local_claim(self, session_id: str) -> bool:
        return self.claims.release(
            self.local_account_key,
            self.local_owner_id,
            session_id,
        )

    def route_envelope(
        self,
        *,
        sender_account_key: str,
        receiver_account_key: str,
        envelope: TradeProtocolEnvelope,
        now_ms: int,
        central_run_context_active: bool = False,
    ) -> TradeProtocolRouteResult:
        sender = str(sender_account_key or "").strip().lower()
        receiver = str(receiver_account_key or "").strip().lower()
        if receiver != self.local_account_key:
            return TradeProtocolRouteResult(False, "Trading envelope receiver is not this account.")
        if not sender or sender == self.local_account_key:
            return TradeProtocolRouteResult(False, "Trading envelope sender is invalid.")
        key = self._channel_key(sender, envelope.session_id, envelope.txn_id)
        channel = self._channels.get(key)
        if channel is None:
            active_run = self.get_run_claim(now_ms)
            central_pair_authorized = bool(
                active_run is not None
                and not self._central_pair_authorization_reason(
                    active_run,
                    sender,
                    envelope.session_id,
                    envelope.txn_id,
                )
            )
            if envelope.kind not in (
                TRADE_PROTOCOL_KIND_HELLO,
                TRADE_PROTOCOL_KIND_PLAN,
                TRADE_PROTOCOL_KIND_RUN,
            ):
                return TradeProtocolRouteResult(False, "No matching trading session is active.")
            if envelope.kind == TRADE_PROTOCOL_KIND_RUN:
                local_claim = self.claims.get_claim(
                    self.local_account_key,
                    now_ms,
                )
                if local_claim is not None and not (
                    active_run is not None
                    and local_claim.owner_id == self.local_owner_id
                    and self._central_session_claim_authorized(
                        active_run,
                        local_claim.session_id,
                    )
                ):
                    return TradeProtocolRouteResult(
                        False,
                        "Local participant is already claimed by another trading session.",
                    )
            elif active_run is not None:
                if not central_pair_authorized:
                    return TradeProtocolRouteResult(
                        False,
                        "A central trading run is active for this account.",
                    )
            elif central_run_context_active:
                return TradeProtocolRouteResult(
                    False,
                    "A central trading endpoint or coordinator context is still active.",
                )
            elif self.claims.is_claimed(
                self.local_account_key,
                now_ms,
            ):
                return TradeProtocolRouteResult(
                    False,
                    "Local participant is already claimed by another trading session.",
                )
            channel = TradeProtocolChannel(
                session_id=envelope.session_id,
                txn_id=envelope.txn_id,
                local_account_key=self.local_account_key,
                peer_account_key=sender,
                local_slot="",
                peer_slot="",
                created_at_ms=now_ms,
                expires_at_ms=int(now_ms) + TRADE_PROTOCOL_MAX_ASSEMBLY_MS,
                central_pair_authorized=central_pair_authorized,
            )
            self._channels[key] = channel
        result = channel.receive_envelope(envelope, now_ms)
        event: TradeProtocolEvent | None = None
        if result.completed_message is not None:
            event = TradeProtocolEvent(
                peer_account_key=sender,
                session_id=channel.session_id,
                txn_id=channel.txn_id,
                message=result.completed_message,
            )
            self._events.append(event)
        return TradeProtocolRouteResult(
            accepted=result.accepted,
            reason=result.reason,
            duplicate=result.duplicate,
            ack_envelope=result.ack_envelope,
            event=event,
        )

    def poll_outgoing(
        self,
        now_ms: int,
    ) -> list[tuple[str, TradeProtocolEnvelope]]:
        outgoing: list[tuple[str, TradeProtocolEnvelope]] = []
        for key, channel in list(self._channels.items()):
            if channel.is_expired(now_ms):
                if key not in self._expired_claim_releases:
                    channel.close("Trading session expired.")
                    self.claims.release(
                        self.local_account_key,
                        self.local_owner_id,
                        channel.session_id,
                    )
                    self._expired_claim_releases.add(key)
                continue
            envelope = channel.poll_outgoing(now_ms)
            if envelope is not None:
                outgoing.append((key[0], envelope))
        return outgoing

    def pop_events(self) -> list[TradeProtocolEvent]:
        events = list(self._events)
        self._events.clear()
        return events

    def close_channel(
        self,
        peer_account_key: str,
        session_id: str,
        txn_id: str,
        reason: str,
    ) -> bool:
        key = self._channel_key(peer_account_key, session_id, txn_id)
        channel = self._channels.get(key)
        if channel is None:
            return False
        channel.close(reason)
        self.claims.release(
            self.local_account_key,
            self.local_owner_id,
            session_id,
        )
        del self._channels[key]
        self._expired_claim_releases.discard(key)
        return True


def build_trade_plan_proposal(
    plan: Mapping[str, object],
    *,
    session_id: str,
    txn_id: str,
    expires_in_ms: int,
    coordinator_account: str,
    coordinator_character: str,
) -> dict[str, object]:
    if int(expires_in_ms) <= 0:
        raise TradeProtocolError("Trade plan expiry must be positive.")
    plan_digest = compute_trade_plan_digest(plan)
    return {
        "v": 1,
        "session_id": str(session_id),
        "txn_id": str(txn_id),
        "expires_in_ms": int(expires_in_ms),
        "coordinator_account": str(coordinator_account or "").strip(),
        "coordinator_character": str(coordinator_character or "").strip(),
        "plan_digest": plan_digest,
        "plan": dict(plan),
    }


def verify_trade_plan_proposal(
    payload: Mapping[str, object],
    *,
    expected_session_id: str,
    expected_txn_id: str,
    expected_coordinator_account: str,
    expected_coordinator_character: str,
    expected_plan_digest: str = "",
) -> tuple[bool, str, str]:
    if payload.get("v") != 1:
        return False, "Unsupported trade plan proposal version.", ""
    if str(payload.get("session_id", "")) != expected_session_id:
        return False, "Trade plan session does not match.", ""
    if str(payload.get("txn_id", "")) != expected_txn_id:
        return False, "Trade plan transaction does not match.", ""
    if str(payload.get("coordinator_account", "")).strip() != str(expected_coordinator_account or "").strip():
        return False, "Trade plan coordinator account does not match.", ""
    if str(payload.get("coordinator_character", "")).strip() != str(expected_coordinator_character or "").strip():
        return False, "Trade plan coordinator character does not match.", ""
    plan = payload.get("plan")
    if not isinstance(plan, Mapping):
        return False, "Trade plan payload is missing.", ""
    try:
        computed_digest = compute_trade_plan_digest(plan)
    except TradeProtocolError as exc:
        return False, str(exc), ""
    declared_digest = str(payload.get("plan_digest", "") or "")
    if not _HEX_64.fullmatch(declared_digest) or declared_digest != computed_digest:
        return False, "Trade plan digest does not match.", ""
    if expected_plan_digest and declared_digest != expected_plan_digest:
        return False, "Trade plan digest does not match the approved transfer.", ""
    expires_in_ms = payload.get("expires_in_ms")
    if not isinstance(expires_in_ms, int) or isinstance(expires_in_ms, bool) or expires_in_ms <= 0:
        return False, "Trade plan expiry is invalid.", ""
    return True, "", computed_digest


def build_trade_consent_payload(
    *,
    session_id: str,
    txn_id: str,
    plan_digest: str,
    accepted: bool,
    responder_account: str,
    responder_character: str,
    coordinator_account: str,
    coordinator_character: str,
    reason: str = "",
) -> dict[str, object]:
    if not _HEX_64.fullmatch(str(plan_digest)):
        raise TradeProtocolError("Trade consent requires the exact full plan digest.")
    return {
        "v": 1,
        "session_id": str(session_id),
        "txn_id": str(txn_id),
        "plan_digest": str(plan_digest),
        "accepted": bool(accepted),
        "reason": str(reason or "")[:60],
        "responder_account": str(responder_account or "").strip(),
        "responder_character": str(responder_character or "").strip(),
        "coordinator_account": str(coordinator_account or "").strip(),
        "coordinator_character": str(coordinator_character or "").strip(),
    }


def verify_trade_consent_payload(
    payload: Mapping[str, object],
    *,
    expected_session_id: str,
    expected_txn_id: str,
    expected_plan_digest: str,
    expected_responder_account: str,
    expected_responder_character: str,
    expected_coordinator_account: str,
    expected_coordinator_character: str,
) -> tuple[bool, str, bool]:
    if payload.get("v") != 1:
        return False, "Unsupported trade consent version.", False
    if str(payload.get("session_id", "")) != expected_session_id:
        return False, "Trade consent session does not match.", False
    if str(payload.get("txn_id", "")) != expected_txn_id:
        return False, "Trade consent transaction does not match.", False
    if (
        not _HEX_64.fullmatch(str(payload.get("plan_digest", "") or ""))
        or str(payload.get("plan_digest", "")) != expected_plan_digest
    ):
        return False, "Trade consent digest does not match.", False
    if str(payload.get("responder_account", "")).strip() != str(expected_responder_account or "").strip():
        return False, "Trade consent responder account does not match.", False
    if str(payload.get("responder_character", "")).strip() != str(expected_responder_character or "").strip():
        return False, "Trade consent responder character does not match.", False
    if str(payload.get("coordinator_account", "")).strip() != str(expected_coordinator_account or "").strip():
        return False, "Trade consent coordinator account does not match.", False
    if str(payload.get("coordinator_character", "")).strip() != str(expected_coordinator_character or "").strip():
        return False, "Trade consent coordinator character does not match.", False
    accepted_value = payload.get("accepted")
    if not isinstance(accepted_value, bool):
        return False, "Trade consent decision is malformed.", False
    if not accepted_value:
        return False, "The remote participant did not consent.", False
    return True, "", True


@dataclass
class TradeConsentTracker:
    session_id: str
    txn_id: str
    plan_digest: str
    local_account_key: str
    local_character_name: str
    peer_account_key: str
    peer_character_name: str
    expires_at_ms: int
    proposal_recorded_at_ms: int = -1
    local_consent_sent_at_ms: int = -1
    peer_consent_received_at_ms: int = -1
    peer_accepted: bool = False
    local_accepted: bool = False

    def record_proposal(self, now_ms: int) -> None:
        self.proposal_recorded_at_ms = int(now_ms)

    def build_local_consent(
        self,
        *,
        accepted: bool,
        now_ms: int,
        reason: str = "",
    ) -> dict[str, object]:
        if int(now_ms) >= self.expires_at_ms:
            accepted = False
            reason = reason or "Trade plan consent expired."
        self.local_accepted = bool(accepted)
        self.local_consent_sent_at_ms = int(now_ms)
        return build_trade_consent_payload(
            session_id=self.session_id,
            txn_id=self.txn_id,
            plan_digest=self.plan_digest,
            accepted=bool(accepted),
            responder_account=self.local_account_key,
            responder_character=self.local_character_name,
            coordinator_account=self.peer_account_key,
            coordinator_character=self.peer_character_name,
            reason=reason,
        )

    def receive_peer_consent(
        self,
        payload: Mapping[str, object],
        *,
        now_ms: int,
    ) -> tuple[bool, str]:
        if int(now_ms) >= self.expires_at_ms:
            return False, "Trade plan consent expired."
        accepted, reason, accepted_flag = verify_trade_consent_payload(
            payload,
            expected_session_id=self.session_id,
            expected_txn_id=self.txn_id,
            expected_plan_digest=self.plan_digest,
            expected_responder_account=self.peer_account_key,
            expected_responder_character=self.peer_character_name,
            expected_coordinator_account=self.local_account_key,
            expected_coordinator_character=self.local_character_name,
        )
        if not accepted:
            self.peer_accepted = False
            return False, reason
        self.peer_accepted = accepted_flag
        self.peer_consent_received_at_ms = int(now_ms)
        return True, ""

    def is_agreed(self, now_ms: int) -> bool:
        return bool(
            int(now_ms) < self.expires_at_ms
            and self.local_accepted
            and self.peer_accepted
            and self.local_consent_sent_at_ms >= 0
            and self.peer_consent_received_at_ms >= 0
            and self.proposal_recorded_at_ms >= 0
        )


@dataclass(frozen=True)
class TradeItemDelta:
    model_id: int
    variant_key: str
    signed_quantity: int


@dataclass(frozen=True)
class TradeOutcomeReceipt:
    session_id: str
    txn_id: str
    batch_index: int
    side: str
    account_key: str
    character_name: str
    plan_digest: str
    items: tuple[TradeItemDelta, ...]
    gold_before: int | None
    gold_after: int | None
    observed_at_ms: int
    expires_at_ms: int


@dataclass(frozen=True)
class TradeBilateralReconciliation:
    ok: bool
    reason: str


def _normalized_item_deltas(
    receipt: TradeOutcomeReceipt,
) -> dict[tuple[int, str], int]:
    totals: dict[tuple[int, str], int] = {}
    for item in receipt.items:
        if item.model_id <= 0 or not str(item.variant_key or "").strip():
            raise TradeProtocolError("Signed item deltas require a model and variant identity.")
        key = (int(item.model_id), str(item.variant_key))
        totals[key] = totals.get(key, 0) + int(item.signed_quantity)
    return totals


def reconcile_bilateral_receipts(
    *,
    expected_items: Mapping[tuple[int, str], int],
    expected_gold: int,
    sender_receipt: TradeOutcomeReceipt,
    receiver_receipt: TradeOutcomeReceipt,
    session_id: str,
    txn_id: str,
    plan_digest: str,
    batch_index: int,
    sender_account_key: str,
    sender_character_name: str,
    receiver_account_key: str,
    receiver_character_name: str,
    now_ms: int,
    max_age_ms: int = TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS,
    gold_direction: str = TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER,
) -> TradeBilateralReconciliation:
    if expected_gold < 0:
        return TradeBilateralReconciliation(False, "Expected gold transfer is negative.")
    validated_gold_balances: dict[str, tuple[int, int]] = {}
    for receipt, expected_side, expected_account, expected_character in (
        (
            sender_receipt,
            "sender",
            sender_account_key,
            sender_character_name,
        ),
        (
            receiver_receipt,
            "receiver",
            receiver_account_key,
            receiver_character_name,
        ),
    ):
        if receipt.side != expected_side:
            return TradeBilateralReconciliation(False, "Outcome receipt side does not match.")
        if receipt.session_id != session_id or receipt.txn_id != txn_id:
            return TradeBilateralReconciliation(False, "Outcome receipt session does not match.")
        if receipt.batch_index != batch_index:
            return TradeBilateralReconciliation(False, "Outcome receipt batch does not match.")
        if receipt.plan_digest != plan_digest:
            return TradeBilateralReconciliation(False, "Outcome receipt plan digest does not match.")
        if receipt.account_key != str(expected_account or "").strip():
            return TradeBilateralReconciliation(False, "Outcome receipt account does not match.")
        if receipt.character_name != str(expected_character or "").strip():
            return TradeBilateralReconciliation(False, "Outcome receipt character does not match.")
        age = int(now_ms) - int(receipt.observed_at_ms)
        if int(now_ms) >= receipt.expires_at_ms or age < 0 or age > max_age_ms:
            return TradeBilateralReconciliation(False, "Outcome receipt is stale or expired.")
        gold_before = receipt.gold_before
        gold_after = receipt.gold_after
        if gold_before is None or gold_after is None:
            return TradeBilateralReconciliation(False, "Outcome receipt is missing gold balances.")
        validated_gold_balances[expected_side] = (gold_before, gold_after)

    try:
        sender_deltas = _normalized_item_deltas(sender_receipt)
        receiver_deltas = _normalized_item_deltas(receiver_receipt)
    except TradeProtocolError as exc:
        return TradeBilateralReconciliation(False, str(exc))

    expected_keys = {
        (int(model_id), str(variant_key))
        for (model_id, variant_key), quantity in expected_items.items()
        if int(quantity) != 0
    }
    all_keys = set(sender_deltas) | set(receiver_deltas) | expected_keys
    for key in sorted(all_keys):
        expected_quantity = max(0, int(expected_items.get(key, 0)))
        sender_quantity = int(sender_deltas.get(key, 0))
        receiver_quantity = int(receiver_deltas.get(key, 0))
        if sender_quantity != -expected_quantity:
            return TradeBilateralReconciliation(
                False,
                f"Sender signed quantity mismatch for model {key[0]} variant {key[1]}.",
            )
        if receiver_quantity != expected_quantity:
            return TradeBilateralReconciliation(
                False,
                f"Receiver signed quantity mismatch for model {key[0]} variant {key[1]}.",
            )

    sender_gold_before, sender_gold_after = validated_gold_balances["sender"]
    receiver_gold_before, receiver_gold_after = validated_gold_balances["receiver"]
    sender_gold_delta = int(sender_gold_after) - int(sender_gold_before)
    receiver_gold_delta = int(receiver_gold_after) - int(receiver_gold_before)
    if gold_direction == TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER:
        expected_sender_gold_delta = int(expected_gold)
        expected_receiver_gold_delta = -int(expected_gold)
    else:
        expected_sender_gold_delta = -int(expected_gold)
        expected_receiver_gold_delta = int(expected_gold)
    if sender_gold_delta != expected_sender_gold_delta:
        return TradeBilateralReconciliation(False, "Sender gold delta does not match.")
    if receiver_gold_delta != expected_receiver_gold_delta:
        return TradeBilateralReconciliation(False, "Receiver gold delta does not match.")
    return TradeBilateralReconciliation(True, "")


def _central_account_text(value: object, *, label: str) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 254 or any(ord(character) < 32 for character in text):
        raise TradeProtocolError(f"{label} is malformed.")
    return text


def _central_account_key(value: object, *, label: str) -> str:
    return _central_account_text(value, label=label).lower()


def _central_hex_value(
    value: object,
    *,
    minimum: int,
    maximum: int,
    label: str,
) -> str:
    text = str(value or "").strip().lower()
    if len(text) < minimum or len(text) > maximum or any(character not in "0123456789abcdef" for character in text):
        raise TradeProtocolError(f"{label} is malformed.")
    return text


def _central_reason_code(value: object) -> str:
    text = str(value or "").strip().lower()
    if _CENTRAL_REASON_PATTERN.fullmatch(text) is None:
        raise TradeProtocolError("Central run reason code is malformed.")
    return text


def _central_exact_int(
    payload: Mapping[str, object],
    key: str,
    *,
    minimum: int,
    maximum: int | None = None,
) -> int:
    value = payload.get(key)
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value < minimum
        or (maximum is not None and value > maximum)
    ):
        raise TradeProtocolError(f"Central run {key} is malformed.")
    return int(value)


def _central_exact_bool(
    payload: Mapping[str, object],
    key: str,
) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise TradeProtocolError(f"Central run {key} is malformed.")
    return bool(value)


@dataclass(frozen=True)
class CentralRunManifest:
    run_id: str
    generation: int
    run_digest: str
    coordinator_account_key: str
    coordinator_character_name: str
    rules: tuple[TradeRule, ...]
    participant_bindings: tuple[TradeParticipantBinding, ...]
    pair_specs: tuple[TradeCentralPairSpec, ...]

    def participants(self) -> tuple[str, ...]:
        accounts: list[str] = []
        for pair in self.pair_specs:
            for account in (
                pair.sender_account_key,
                pair.receiver_account_key,
            ):
                if account not in accounts:
                    accounts.append(account)
        return tuple(accounts)


@dataclass(frozen=True)
class CentralPairDescriptor:
    pair_index: int
    pair_id: str
    rule_id: str
    sender_slot: str
    receiver_slot: str
    sender_account_key: str
    receiver_account_key: str
    sender_character_name: str
    receiver_character_name: str
    attempt: int
    pair_session_id: str
    pair_txn_id: str


@dataclass(frozen=True)
class CentralRunAdmissionResponse:
    participant_account_key: str
    participant_character_name: str
    admitted: bool
    reason_code: str
    allow_gold: bool
    allow_xunlai: bool
    sequence: int


@dataclass(frozen=True)
class CentralPairReadyResponse:
    participant_account_key: str
    participant_character_name: str
    pair_index: int
    pair_id: str
    rule_id: str
    sender_slot: str
    receiver_slot: str
    sender_account_key: str
    receiver_account_key: str
    attempt: int
    pair_session_id: str
    pair_txn_id: str
    ready: bool
    needs_action: bool
    reason_code: str
    sequence: int


@dataclass(frozen=True)
class CentralPairProof:
    participant_account_key: str
    participant_character_name: str
    pair_index: int
    pair_id: str
    rule_id: str
    sender_slot: str
    receiver_slot: str
    sender_account_key: str
    receiver_account_key: str
    attempt: int
    pair_session_id: str
    pair_txn_id: str
    role: str
    plan_digest: str
    outcome: str
    terminal_state: str
    reason_code: str
    item_totals: tuple[tuple[int, int], ...]
    gold_amount: int
    gold_direction: str
    needs_replan: bool
    bilateral_verified: bool
    closure_verified: bool
    sequence: int


class CentralSequenceGuard:
    """Accept one strict ordered sequence and idempotent exact repeats."""

    def __init__(self) -> None:
        self._next_sequence = 1
        self._seen: dict[int, str] = {}

    def accept(
        self,
        sequence: int,
        fingerprint: str,
    ) -> tuple[bool, bool, str]:
        if (
            not isinstance(sequence, int)
            or isinstance(sequence, bool)
            or sequence <= 0
            or sequence > TRADE_CENTRAL_MAX_SEQUENCE
        ):
            return False, False, "Central control sequence is malformed."
        safe_fingerprint = str(fingerprint or "")
        existing = self._seen.get(int(sequence))
        if existing is not None:
            if existing == safe_fingerprint:
                return True, True, ""
            return False, False, "Central control sequence fingerprint changed."
        if int(sequence) != self._next_sequence:
            return False, False, "Central control sequence is stale or out of order."
        self._seen[int(sequence)] = safe_fingerprint
        self._next_sequence += 1
        return True, False, ""


def central_item_totals_tuple(
    item_totals: object,
) -> tuple[tuple[int, int], ...]:
    normalized: dict[int, int] = {}
    if isinstance(item_totals, Mapping):
        for raw_model, raw_quantity in item_totals.items():
            model_id = int(raw_model)
            quantity = int(raw_quantity)
            if model_id <= 0 or quantity <= 0:
                continue
            normalized[model_id] = normalized.get(model_id, 0) + quantity
    elif isinstance(item_totals, list):
        for entry in item_totals:
            if not isinstance(entry, Mapping):
                raise TradeProtocolError("Central item totals are malformed.")
            model_id = entry.get("model_id")
            quantity = entry.get("quantity")
            if (
                not isinstance(model_id, int)
                or isinstance(model_id, bool)
                or model_id <= 0
                or not isinstance(quantity, int)
                or isinstance(quantity, bool)
                or quantity <= 0
            ):
                raise TradeProtocolError("Central item totals are malformed.")
            normalized[int(model_id)] = normalized.get(int(model_id), 0) + int(quantity)
    else:
        raise TradeProtocolError("Central item totals are malformed.")
    return tuple(sorted(normalized.items()))


def _central_item_totals_payload(
    item_totals: tuple[tuple[int, int], ...],
) -> list[dict[str, int]]:
    return [{"model_id": int(model_id), "quantity": int(quantity)} for model_id, quantity in item_totals]


class CentralRunLedger:
    """Stable in-memory run/rule/pair/model ledger with replay idempotency."""

    def __init__(self) -> None:
        self._completed_batches: dict[
            tuple[str, str, str],
            tuple[tuple[tuple[int, int], ...], int, str],
        ] = {}
        self._item_totals: dict[tuple[str, str, str, int], int] = {}
        self._gold_totals: dict[tuple[str, str, str], tuple[int, str]] = {}
        self._pair_results: dict[
            tuple[str, int, int, str],
            tuple[str, str, str, str, str],
        ] = {}
        self._terminal_pairs: dict[tuple[str, str, str], str] = {}

    def record_completed_batch(
        self,
        *,
        run_id: str,
        rule_id: str,
        pair_id: str,
        pair_session_id: str,
        pair_txn_id: str,
        item_totals: Mapping[int, int] | list[dict[str, int]],
        gold_amount: int,
        gold_direction: str,
    ) -> tuple[bool, bool, str]:
        normalized_items = central_item_totals_tuple(item_totals)
        safe_gold = int(gold_amount)
        safe_direction = normalize_trade_gold_direction(gold_direction)
        if safe_gold < 0:
            return False, False, "Central completed gold amount is invalid."
        session_key = (
            str(run_id or "").strip(),
            str(pair_session_id or "").strip(),
            str(pair_txn_id or "").strip(),
        )
        if not all(session_key) or (not normalized_items and safe_gold <= 0):
            return False, False, "Central completed batch identity is incomplete."
        existing_batch = self._completed_batches.get(session_key)
        if existing_batch is not None:
            if existing_batch == (
                normalized_items,
                safe_gold,
                safe_direction,
            ):
                return True, True, ""
            return False, False, "Central completed batch replay changed."
        gold_key = (
            session_key[0],
            str(rule_id or "").strip(),
            str(pair_id or "").strip(),
        )
        if not gold_key[1] or not gold_key[2]:
            return False, False, "Central completed rule identity is incomplete."
        existing_gold = self._gold_totals.get(gold_key)
        if safe_gold > 0 and existing_gold is not None:
            if existing_gold != (safe_gold, safe_direction):
                return False, False, "Central completed gold replay changed."
            safe_gold = 0
        self._completed_batches[session_key] = (
            normalized_items,
            int(gold_amount),
            safe_direction,
        )
        for model_id, quantity in normalized_items:
            item_key = (
                session_key[0],
                gold_key[1],
                gold_key[2],
                int(model_id),
            )
            self._item_totals[item_key] = self._item_totals.get(item_key, 0) + int(quantity)
        if safe_gold > 0:
            self._gold_totals[gold_key] = (safe_gold, safe_direction)
        return True, False, ""

    def record_pair_result(
        self,
        *,
        run_id: str,
        pair_index: int,
        attempt: int,
        role: str,
        outcome: str,
        reason_code: str,
        pair_session_id: str,
        pair_txn_id: str,
        plan_digest: str,
    ) -> tuple[bool, bool, str]:
        key = (
            str(run_id or "").strip(),
            int(pair_index),
            int(attempt),
            str(role or "").strip(),
        )
        value = (
            str(outcome or ""),
            str(reason_code or ""),
            str(pair_session_id or ""),
            str(pair_txn_id or ""),
            str(plan_digest or ""),
        )
        existing = self._pair_results.get(key)
        if existing is not None:
            if existing == value:
                return True, True, ""
            return False, False, "Central pair result replay changed."
        self._pair_results[key] = value
        if outcome in ("complete", "no_commit"):
            self._terminal_pairs[
                (
                    key[0],
                    str(pair_session_id or ""),
                    str(pair_txn_id or ""),
                )
            ] = str(outcome)
        return True, False, ""

    def pair_transaction_recorded(
        self,
        run_id: str,
        pair_session_id: str,
        pair_txn_id: str,
    ) -> bool:
        return (
            str(run_id or "").strip(),
            str(pair_session_id or "").strip(),
            str(pair_txn_id or "").strip(),
        ) in self._terminal_pairs

    def completed_item_totals(
        self,
        run_id: str,
        rule_id: str,
        pair_id: str,
    ) -> dict[int, int]:
        totals: dict[int, int] = {}
        normalized_run = str(run_id or "").strip()
        normalized_rule = str(rule_id or "").strip()
        normalized_pair = str(pair_id or "").strip()
        for (entry_run, entry_rule, entry_pair, model_id), quantity in self._item_totals.items():
            if (
                entry_run == normalized_run
                and entry_rule == normalized_rule
                and entry_pair == normalized_pair
                and quantity > 0
            ):
                totals[int(model_id)] = totals.get(int(model_id), 0) + int(quantity)
        return totals

    def completed_rule_totals(
        self,
        run_id: str,
    ) -> dict[str, dict[int, int]]:
        totals: dict[str, dict[int, int]] = {}
        normalized_run = str(run_id or "").strip()
        for (entry_run, rule_id, _pair_id, model_id), quantity in self._item_totals.items():
            if entry_run != normalized_run or quantity <= 0:
                continue
            rule_totals = totals.setdefault(rule_id, {})
            rule_totals[int(model_id)] = rule_totals.get(int(model_id), 0) + int(quantity)
        return totals

    def gold_paid(
        self,
        run_id: str,
        rule_id: str,
        pair_id: str,
    ) -> tuple[int, str]:
        return self._gold_totals.get(
            (
                str(run_id or "").strip(),
                str(rule_id or "").strip(),
                str(pair_id or "").strip(),
            ),
            (0, ""),
        )

    def paid_gold_rule_ids(self, run_id: str) -> frozenset[str]:
        normalized_run = str(run_id or "").strip()
        return frozenset(
            rule_id
            for (entry_run, rule_id, _pair_id), (amount, _direction) in self._gold_totals.items()
            if entry_run == normalized_run and amount > 0
        )


@dataclass
class CentralRunEndpointContext:
    manifest: CentralRunManifest
    local_account_key: str
    local_character_name: str
    coordinator_account_key: str
    coordinator_character_name: str
    accepted_at_ms: int
    expires_at_ms: int
    allow_gold: bool
    allow_xunlai: bool
    pairs: tuple[TradeCentralPairSpec, ...]
    inbound_sequence: CentralSequenceGuard = field(default_factory=CentralSequenceGuard)
    response_sequences: dict[str, int] = field(default_factory=dict)
    admission_payload: dict[str, object] | None = None
    pair_responses: dict[tuple[str, int, int], dict[str, object]] = field(default_factory=dict)
    pair_result_payloads: dict[tuple[str, str, int], dict[str, object]] = field(default_factory=dict)
    stopped: bool = False
    stop_reason_code: str = ""
    owns_inventory_pause: bool = False
    boundary_outcome: str = ""
    boundary_reason_code: str = ""
    boundary_released: bool = False


@dataclass
class CentralRunCoordinatorState:
    manifest: CentralRunManifest
    local_account_key: str
    expires_at_ms: int
    admitted: dict[str, CentralRunAdmissionResponse] = field(default_factory=dict)
    outbound_sequences: dict[str, int] = field(default_factory=dict)
    inbound_sequence: dict[str, CentralSequenceGuard] = field(default_factory=dict)
    phase: str = "waiting_admissions"
    pair_index: int = 0
    pair_attempts: dict[int, int] = field(default_factory=dict)
    pair_ready: dict[str, CentralPairReadyResponse] = field(default_factory=dict)
    pair_results: dict[str, CentralPairProof] = field(default_factory=dict)
    pair_records: dict[
        tuple[int, int],
        dict[str, object],
    ] = field(default_factory=dict)
    finished_pairs: dict[int, str] = field(default_factory=dict)
    current_attempt: int = 0
    current_pair_session_id: str = ""
    current_pair_txn_id: str = ""
    pair_go_sent: bool = False
    deadline_ms: int = 0
    next_action_at_ms: int = 0
    phase_deadline_ms: int = 0
    boundary_deadline_ms: int = 0
    replan_same_pair: bool = False
    terminal: bool = False
    terminal_outcome: str = ""
    terminal_reason_code: str = ""
    completed_count: int = 0
    skipped_count: int = 0
    participant_denials: dict[str, str] = field(default_factory=dict)
    outbound_payloads: dict[str, dict[str, object]] = field(default_factory=dict)
    control_sent_at_ms: dict[str, int] = field(default_factory=dict)
    boundary_payloads: dict[str, dict[str, object]] = field(default_factory=dict)
    ledger: CentralRunLedger = field(default_factory=CentralRunLedger)


@dataclass
class CentralPairAssignment:
    descriptor: CentralPairDescriptor
    rule: TradeRule
    local_role: str
    controller_started: bool = False
    reported_result: bool = False


def _central_pair_id(rule_id: str, sender_slot: str, receiver_slot: str) -> str:
    value = f"{rule_id}|{sender_slot}|{receiver_slot}"
    return sha256(value.encode("utf-8")).hexdigest()[:16]


def central_pair_transaction_ids(
    run_digest: str,
    generation: int,
    pair_index: int,
    attempt: int,
) -> tuple[str, str]:
    root = f"{str(run_digest).lower()}|{int(generation)}|" f"{int(pair_index)}|{int(attempt)}"
    session_id = sha256(f"session|{root}".encode("utf-8")).hexdigest()[:12]
    txn_id = sha256(f"txn|{root}".encode("utf-8")).hexdigest()[:12]
    return session_id, txn_id


def central_control_identifiers(
    *,
    run_digest: str,
    generation: int,
    message_type: str,
    sender_account_key: str,
    receiver_account_key: str,
    sequence: int,
) -> tuple[str, str]:
    root = (
        f"{str(run_digest).lower()}|{int(generation)}|"
        f"{str(message_type)}|{str(sender_account_key).strip().lower()}|"
        f"{str(receiver_account_key).strip().lower()}|{int(sequence)}"
    )
    session_id = sha256(f"control-session|{root}".encode("utf-8")).hexdigest()[:12]
    txn_id = sha256(f"control-txn|{root}".encode("utf-8")).hexdigest()[:12]
    return session_id, txn_id


def _central_pair_specs(
    rules: list[TradeRule],
    bindings: list[TradeParticipantBinding],
) -> tuple[TradeCentralPairSpec, ...]:
    expanded = expand_trade_rules(rules)
    blockers = detect_trade_cycle_blockers(expanded)
    binding_map = trade_binding_map(bindings)
    specs: list[TradeCentralPairSpec] = []
    for index, rule in enumerate(expanded):
        if not rule.enabled or not rule.has_requests or index in blockers:
            continue
        sender_slot = normalize_trade_slot(rule.sender_slot)
        receiver_slot = normalize_trade_slot(rule.receiver_slot)
        if (
            not sender_slot
            or not receiver_slot
            or sender_slot != rule.sender_slot
            or receiver_slot != rule.receiver_slot
            or sender_slot == TRADE_LOCAL_ACCOUNT_SLOT
            or receiver_slot == TRADE_LOCAL_ACCOUNT_SLOT
            or sender_slot == receiver_slot
        ):
            raise TradeProtocolError("Central trading rules require explicit logical participant slots.")
        sender_binding = binding_map.get(sender_slot)
        receiver_binding = binding_map.get(receiver_slot)
        if (
            sender_binding is None
            or receiver_binding is None
            or not sender_binding.account_key
            or not receiver_binding.account_key
        ):
            raise TradeProtocolError("Central trading rules require exact saved participant bindings.")
        sender_account = sender_binding.account_key.strip().lower()
        receiver_account = receiver_binding.account_key.strip().lower()
        if sender_account == receiver_account:
            raise TradeProtocolError("Central trading pair participants must use distinct accounts.")
        specs.append(
            TradeCentralPairSpec(
                pair_index=len(specs),
                pair_id=_central_pair_id(
                    rule.rule_id,
                    sender_slot,
                    receiver_slot,
                ),
                rule_id=rule.rule_id,
                sender_slot=sender_slot,
                receiver_slot=receiver_slot,
                sender_account_key=sender_account,
                receiver_account_key=receiver_account,
            )
        )
    return tuple(specs)


def _central_manifest_payload(
    *,
    run_id: str,
    generation: int,
    coordinator_account_key: str,
    coordinator_character_name: str,
    rules: tuple[TradeRule, ...],
    bindings: tuple[TradeParticipantBinding, ...],
) -> dict[str, object]:
    return {
        "v": 1,
        "run_id": run_id,
        "generation": int(generation),
        "coordinator_account": coordinator_account_key,
        "coordinator_character": coordinator_character_name,
        "rules": serialize_trade_rules(rules),
        "participant_bindings": serialize_trade_participant_bindings(bindings),
    }


def build_central_run_manifest(
    *,
    rules: list[TradeRule] | tuple[TradeRule, ...],
    bindings: list[TradeParticipantBinding] | tuple[TradeParticipantBinding, ...],
    run_id: str,
    generation: int,
    coordinator_account_key: str,
    coordinator_character_name: str,
) -> CentralRunManifest:
    normalized_run_id = _central_hex_value(
        run_id,
        minimum=16,
        maximum=64,
        label="Central run identifier",
    )
    safe_generation = int(generation)
    if safe_generation <= 0:
        raise TradeProtocolError("Central run generation must be positive.")
    coordinator_account = _central_account_key(
        coordinator_account_key,
        label="Central coordinator account",
    )
    coordinator_character = _central_account_text(
        coordinator_character_name,
        label="Central coordinator character",
    )
    normalized_rules = [rule for rule in normalize_trade_rules(list(rules)) if rule.enabled and rule.has_requests]
    if not normalized_rules:
        raise TradeProtocolError("Central run has no enabled trading rules.")
    normalized_bindings = normalize_trade_participant_bindings(list(bindings))
    binding_map = trade_binding_map(normalized_bindings)
    referenced_slots: list[str] = []
    selected_accounts: dict[str, str] = {}
    for rule in normalized_rules:
        sender_slots = rule.sender_slots or (rule.sender_slot,)
        receiver_slots = rule.receiver_slots or (rule.receiver_slot,)
        for slot in (*sender_slots, *receiver_slots):
            normalized_slot = normalize_trade_slot(slot)
            if not normalized_slot or normalized_slot == TRADE_LOCAL_ACCOUNT_SLOT or normalized_slot not in binding_map:
                raise TradeProtocolError("Central run bindings do not resolve every selected participant.")
            binding = binding_map[normalized_slot]
            account = str(binding.account_key or "").strip().lower()
            if not account:
                raise TradeProtocolError("Central run bindings require exact coordinator accounts.")
            prior_slot = selected_accounts.get(account)
            if prior_slot is not None and prior_slot != normalized_slot:
                raise TradeProtocolError("Central run participant slots use the same account more than once.")
            selected_accounts[account] = normalized_slot
            if normalized_slot not in referenced_slots:
                referenced_slots.append(normalized_slot)
    filtered_bindings = tuple(binding for binding in normalized_bindings if binding.slot_id in referenced_slots)
    pair_specs = _central_pair_specs(normalized_rules, list(filtered_bindings))
    if not pair_specs:
        raise TradeProtocolError("Central run has no valid ordered trading pairs.")
    safe_rules = tuple(normalized_rules)
    manifest_payload = _central_manifest_payload(
        run_id=normalized_run_id,
        generation=safe_generation,
        coordinator_account_key=coordinator_account,
        coordinator_character_name=coordinator_character,
        rules=safe_rules,
        bindings=filtered_bindings,
    )
    digest = compute_trade_plan_digest(manifest_payload)
    return CentralRunManifest(
        run_id=normalized_run_id,
        generation=safe_generation,
        run_digest=digest,
        coordinator_account_key=coordinator_account,
        coordinator_character_name=coordinator_character,
        rules=safe_rules,
        participant_bindings=filtered_bindings,
        pair_specs=pair_specs,
    )


def verify_central_run_manifest_payload(
    raw_manifest: object,
    *,
    expected_run_digest: str,
    expected_coordinator_account: str,
    expected_run_id: str = "",
    expected_generation: int | None = None,
) -> tuple[bool, str, CentralRunManifest | None]:
    if not isinstance(raw_manifest, Mapping):
        return False, "Central run manifest is missing.", None
    expected_keys = {
        "v",
        "run_id",
        "generation",
        "coordinator_account",
        "coordinator_character",
        "rules",
        "participant_bindings",
    }
    if set(raw_manifest.keys()) != expected_keys or raw_manifest.get("v") != 1:
        return False, "Central run manifest shape is malformed.", None
    try:
        rules_raw = raw_manifest.get("rules")
        bindings_raw = raw_manifest.get("participant_bindings")
        if not isinstance(rules_raw, list) or not isinstance(bindings_raw, list):
            raise TradeProtocolError("Central run manifest fields are malformed.")
        normalized_rules = normalize_trade_rules(rules_raw)
        normalized_bindings = normalize_trade_participant_bindings(bindings_raw)
        manifest = build_central_run_manifest(
            rules=normalized_rules,
            bindings=normalized_bindings,
            run_id=str(raw_manifest.get("run_id", "")),
            generation=int(raw_manifest.get("generation", 0)),
            coordinator_account_key=str(raw_manifest.get("coordinator_account", "")),
            coordinator_character_name=str(raw_manifest.get("coordinator_character", "")),
        )
        exact_payload = _central_manifest_payload(
            run_id=manifest.run_id,
            generation=manifest.generation,
            coordinator_account_key=manifest.coordinator_account_key,
            coordinator_character_name=manifest.coordinator_character_name,
            rules=manifest.rules,
            bindings=manifest.participant_bindings,
        )
    except (TradeProtocolError, ValueError, TypeError) as exc:
        return False, str(exc) or "Central run manifest is malformed.", None
    if exact_payload != dict(raw_manifest):
        return False, "Central run manifest is not normalized.", None
    declared_digest = str(expected_run_digest or "").strip().lower()
    if not _HEX_64.fullmatch(declared_digest) or declared_digest != manifest.run_digest:
        return False, "Central run digest does not match.", None
    if manifest.coordinator_account_key != str(expected_coordinator_account or "").strip().lower():
        return False, "Central run coordinator does not match.", None
    if expected_run_id and manifest.run_id != expected_run_id:
        return False, "Central run identifier does not match.", None
    if expected_generation is not None and manifest.generation != int(expected_generation):
        return False, "Central run generation does not match.", None
    return True, "", manifest


_CENTRAL_COMMON_KEYS = frozenset(
    (
        "v",
        "message_type",
        "session_id",
        "txn_id",
        "run_id",
        "run_digest",
        "generation",
        "coordinator_account",
        "coordinator_character",
        "expires_at_ms",
        "run_expires_at_ms",
        "sequence",
    )
)


def _central_common_payload(
    *,
    message_type: str,
    session_id: str,
    txn_id: str,
    manifest: CentralRunManifest,
    expires_at_ms: int,
    run_expires_at_ms: int,
    sequence: int,
) -> dict[str, object]:
    if message_type not in TRADE_CENTRAL_MESSAGE_TYPES:
        raise TradeProtocolError("Central control message type is unknown.")
    _central_hex_value(
        session_id,
        minimum=8,
        maximum=16,
        label="Central control session",
    )
    _central_hex_value(
        txn_id,
        minimum=8,
        maximum=16,
        label="Central control transaction",
    )
    safe_expiry = int(expires_at_ms)
    safe_run_expiry = int(run_expires_at_ms)
    safe_sequence = int(sequence)
    if (
        safe_expiry <= 0
        or safe_run_expiry <= 0
        or safe_expiry > safe_run_expiry + TRADE_CENTRAL_RUN_MAX_TTL_MS
        or safe_sequence <= 0
        or safe_sequence > TRADE_CENTRAL_MAX_SEQUENCE
    ):
        raise TradeProtocolError("Central control lifetime or sequence is invalid.")
    return {
        "v": 1,
        "message_type": message_type,
        "session_id": str(session_id).lower(),
        "txn_id": str(txn_id).lower(),
        "run_id": manifest.run_id,
        "run_digest": manifest.run_digest,
        "generation": manifest.generation,
        "coordinator_account": manifest.coordinator_account_key,
        "coordinator_character": manifest.coordinator_character_name,
        "expires_at_ms": safe_expiry,
        "run_expires_at_ms": safe_run_expiry,
        "sequence": safe_sequence,
    }


def verify_central_control_deadlines(
    payload: Mapping[str, object],
    *,
    now_ms: int,
    allow_after_run_expiry: bool = False,
) -> tuple[bool, str, int, int]:
    try:
        expires_at_ms = _central_exact_int(
            payload,
            "expires_at_ms",
            minimum=1,
        )
        run_expires_at_ms = _central_exact_int(
            payload,
            "run_expires_at_ms",
            minimum=1,
        )
    except TradeProtocolError as exc:
        return False, str(exc), 0, 0
    if int(now_ms) < 0:
        return False, "Central control clock is invalid.", 0, 0
    if int(expires_at_ms) > int(now_ms) + TRADE_CENTRAL_CONTROL_TTL_MS:
        return False, "Central control delivery deadline is not bounded.", 0, 0
    if int(run_expires_at_ms) > int(now_ms) + TRADE_CENTRAL_RUN_MAX_TTL_MS:
        return False, "Central run deadline is not bounded.", 0, 0
    if int(now_ms) >= int(expires_at_ms):
        return False, "Central control message expired.", 0, 0
    if not allow_after_run_expiry and int(now_ms) >= int(run_expires_at_ms):
        return False, "Central trading run expired.", 0, 0
    return True, "", expires_at_ms, run_expires_at_ms


def _verify_central_common(
    payload: Mapping[str, object],
    *,
    expected_message_type: str,
    expected_session_id: str,
    expected_txn_id: str,
    expected_run_id: str,
    expected_run_digest: str,
    expected_generation: int,
    expected_coordinator_account: str,
    expected_coordinator_character: str = "",
    actual_sender_account: str,
    actual_recipient_account: str,
    now_ms: int,
    allow_after_run_expiry: bool = False,
) -> tuple[bool, str]:
    if not set(_CENTRAL_COMMON_KEYS).issubset(payload.keys()):
        return False, "Central control header is incomplete."
    if payload.get("v") != 1:
        return False, "Central control version is unsupported."
    if str(payload.get("message_type", "")) != expected_message_type:
        return False, "Central control message type does not match."
    try:
        sequence = _central_exact_int(
            payload,
            "sequence",
            minimum=1,
            maximum=TRADE_CENTRAL_MAX_SEQUENCE,
        )
    except TradeProtocolError as exc:
        return False, str(exc)
    derived_session, derived_txn = central_control_identifiers(
        run_digest=str(payload.get("run_digest", "")).lower(),
        generation=expected_generation,
        message_type=expected_message_type,
        sender_account_key=actual_sender_account,
        receiver_account_key=actual_recipient_account,
        sequence=sequence,
    )
    if (
        str(expected_session_id).lower() != derived_session
        or str(expected_txn_id).lower() != derived_txn
        or str(payload.get("session_id", "")).lower() != derived_session
        or str(payload.get("txn_id", "")).lower() != derived_txn
    ):
        return False, "Central control session or transaction does not match its authenticated route."
    if (
        str(payload.get("run_id", "")) != str(expected_run_id)
        or str(payload.get("run_digest", "")).lower() != str(expected_run_digest).lower()
        or payload.get("generation") != int(expected_generation)
    ):
        return False, "Central control run identity does not match."
    if str(payload.get("coordinator_account", "")).strip().lower() != str(expected_coordinator_account).strip().lower():
        return False, "Central control coordinator does not match."
    if expected_coordinator_character and (
        str(payload.get("coordinator_character", "")).strip() != str(expected_coordinator_character).strip()
    ):
        return False, "Central control coordinator character does not match."
    deadlines_valid, deadlines_reason, _expires_at_ms, _run_expires_at_ms = verify_central_control_deadlines(
        payload,
        now_ms=now_ms,
        allow_after_run_expiry=allow_after_run_expiry,
    )
    if not deadlines_valid:
        return False, deadlines_reason
    return True, ""


def build_central_run_offer_payload(
    *,
    manifest: CentralRunManifest,
    recipient_account_key: str,
    session_id: str,
    txn_id: str,
    sequence: int,
    expires_at_ms: int,
    run_expires_at_ms: int,
) -> dict[str, object]:
    payload = _central_common_payload(
        message_type=TRADE_CENTRAL_MESSAGE_RUN_OFFER,
        session_id=session_id,
        txn_id=txn_id,
        manifest=manifest,
        expires_at_ms=expires_at_ms,
        run_expires_at_ms=run_expires_at_ms,
        sequence=sequence,
    )
    payload["recipient_account"] = _central_account_key(
        recipient_account_key,
        label="Central recipient account",
    )
    payload["manifest"] = _central_manifest_payload(
        run_id=manifest.run_id,
        generation=manifest.generation,
        coordinator_account_key=manifest.coordinator_account_key,
        coordinator_character_name=manifest.coordinator_character_name,
        rules=manifest.rules,
        bindings=manifest.participant_bindings,
    )
    return payload


def verify_central_run_offer_payload(
    payload: Mapping[str, object],
    *,
    expected_session_id: str,
    expected_txn_id: str,
    expected_sender_account: str,
    expected_recipient_account: str,
    now_ms: int,
) -> tuple[bool, str, CentralRunManifest | None, int]:
    expected_keys = set(_CENTRAL_COMMON_KEYS) | {
        "recipient_account",
        "manifest",
    }
    if set(payload.keys()) != expected_keys:
        return False, "Central run offer shape is malformed.", None, 0
    try:
        run_id = _central_hex_value(
            payload.get("run_id"),
            minimum=16,
            maximum=64,
            label="Central run identifier",
        )
        run_digest = _central_hex_value(
            payload.get("run_digest"),
            minimum=64,
            maximum=64,
            label="Central run digest",
        )
        generation = _central_exact_int(payload, "generation", minimum=1)
        sequence = _central_exact_int(payload, "sequence", minimum=1)
        if sequence != 1:
            raise TradeProtocolError("Central run offer must have the first sequence.")
    except TradeProtocolError as exc:
        return False, str(exc), None, 0
    valid, reason, manifest = verify_central_run_manifest_payload(
        payload.get("manifest"),
        expected_run_digest=run_digest,
        expected_coordinator_account=expected_sender_account,
        expected_run_id=run_id,
        expected_generation=generation,
    )
    if not valid or manifest is None:
        return False, reason, None, 0
    common_valid, common_reason = _verify_central_common(
        payload,
        expected_message_type=TRADE_CENTRAL_MESSAGE_RUN_OFFER,
        expected_session_id=expected_session_id,
        expected_txn_id=expected_txn_id,
        expected_run_id=run_id,
        expected_run_digest=run_digest,
        expected_generation=generation,
        expected_coordinator_account=expected_sender_account,
        expected_coordinator_character=manifest.coordinator_character_name,
        actual_sender_account=expected_sender_account,
        actual_recipient_account=expected_recipient_account,
        now_ms=int(now_ms),
        allow_after_run_expiry=False,
    )
    if not common_valid:
        return False, common_reason, None, 0
    if (
        _central_account_key(
            payload.get("recipient_account"),
            label="Central recipient account",
        )
        != str(expected_recipient_account).strip().lower()
    ):
        return False, "Central run offer recipient does not match.", None, 0
    run_expires_at_ms = _central_exact_int(
        payload,
        "run_expires_at_ms",
        minimum=1,
    )
    return True, "", manifest, run_expires_at_ms


def build_central_run_admission_payload(
    *,
    manifest: CentralRunManifest,
    participant_account_key: str,
    participant_character_name: str,
    admitted: bool,
    reason_code: str,
    allow_gold: bool,
    allow_xunlai: bool,
    session_id: str,
    txn_id: str,
    sequence: int,
    expires_at_ms: int,
    run_expires_at_ms: int,
) -> dict[str, object]:
    payload = _central_common_payload(
        message_type=TRADE_CENTRAL_MESSAGE_RUN_ADMISSION,
        session_id=session_id,
        txn_id=txn_id,
        manifest=manifest,
        expires_at_ms=expires_at_ms,
        run_expires_at_ms=run_expires_at_ms,
        sequence=sequence,
    )
    payload.update(
        {
            "participant_account": _central_account_key(
                participant_account_key,
                label="Central participant account",
            ),
            "participant_character": (
                _central_account_text(
                    participant_character_name,
                    label="Central participant character",
                )
                if admitted
                else str(participant_character_name or "").strip()[:80]
            ),
            "admitted": bool(admitted),
            "reason_code": _central_reason_code(reason_code),
            "allow_gold": bool(allow_gold),
            "allow_xunlai": bool(allow_xunlai),
        }
    )
    return payload


def verify_central_run_admission_payload(
    payload: Mapping[str, object],
    *,
    expected_session_id: str,
    expected_txn_id: str,
    expected_run_id: str,
    expected_run_digest: str,
    expected_generation: int,
    expected_coordinator_account: str,
    expected_coordinator_character: str,
    expected_participant_account: str,
    now_ms: int,
) -> tuple[bool, str, CentralRunAdmissionResponse | None]:
    expected_keys = set(_CENTRAL_COMMON_KEYS) | {
        "participant_account",
        "participant_character",
        "admitted",
        "reason_code",
        "allow_gold",
        "allow_xunlai",
    }
    if set(payload.keys()) != expected_keys:
        return False, "Central run admission shape is malformed.", None
    common_valid, common_reason = _verify_central_common(
        payload,
        expected_message_type=TRADE_CENTRAL_MESSAGE_RUN_ADMISSION,
        expected_session_id=expected_session_id,
        expected_txn_id=expected_txn_id,
        expected_run_id=expected_run_id,
        expected_run_digest=expected_run_digest,
        expected_generation=expected_generation,
        expected_coordinator_account=expected_coordinator_account,
        expected_coordinator_character=expected_coordinator_character,
        actual_sender_account=expected_participant_account,
        actual_recipient_account=expected_coordinator_account,
        now_ms=int(now_ms),
        allow_after_run_expiry=False,
    )
    if not common_valid:
        return False, common_reason, None
    try:
        participant_account = _central_account_key(
            payload.get("participant_account"),
            label="Central participant account",
        )
        participant_character = str(payload.get("participant_character", "") or "").strip()
        admitted = _central_exact_bool(payload, "admitted")
        allow_gold = _central_exact_bool(payload, "allow_gold")
        allow_xunlai = _central_exact_bool(payload, "allow_xunlai")
        reason_code = _central_reason_code(payload.get("reason_code"))
        sequence = _central_exact_int(payload, "sequence", minimum=1)
    except TradeProtocolError as exc:
        return False, str(exc), None
    if participant_account != str(expected_participant_account).strip().lower():
        return False, "Central admission participant does not match.", None
    if admitted and (not participant_character or len(participant_character) > 80 or len(participant_character) > 254):
        return False, "Central admitted participant character is invalid.", None
    if admitted and reason_code:
        return False, "Central admitted response has a denial reason.", None
    if not admitted and not reason_code:
        return False, "Central denied response is missing its reason.", None
    return (
        True,
        "",
        CentralRunAdmissionResponse(
            participant_account_key=participant_account,
            participant_character_name=participant_character,
            admitted=admitted,
            reason_code=reason_code,
            allow_gold=allow_gold,
            allow_xunlai=allow_xunlai,
            sequence=sequence,
        ),
    )


def _central_pair_identifier_fields(
    *,
    pair_index: int,
    pair_id: str,
    rule_id: str,
    sender_slot: str,
    receiver_slot: str,
    sender_account_key: str,
    receiver_account_key: str,
    attempt: int,
    pair_session_id: str,
    pair_txn_id: str,
) -> dict[str, object]:
    return {
        "pair_index": int(pair_index),
        "pair_id": str(pair_id),
        "rule_id": str(rule_id),
        "sender_slot": str(sender_slot),
        "receiver_slot": str(receiver_slot),
        "sender_account": str(sender_account_key).strip().lower(),
        "receiver_account": str(receiver_account_key).strip().lower(),
        "attempt": int(attempt),
        "pair_session_id": str(pair_session_id),
        "pair_txn_id": str(pair_txn_id),
    }


def _central_pair_descriptor_from_payload(
    payload: Mapping[str, object],
    *,
    run_digest: str,
    generation: int,
    include_characters: bool,
) -> tuple[bool, str, CentralPairDescriptor | None]:
    try:
        pair_index = _central_exact_int(payload, "pair_index", minimum=0)
        attempt = _central_exact_int(
            payload,
            "attempt",
            minimum=1,
            maximum=TRADE_CENTRAL_MAX_PAIR_ATTEMPTS,
        )
        pair_id = _central_hex_value(
            payload.get("pair_id"),
            minimum=16,
            maximum=16,
            label="Central pair identifier",
        )
        rule_id = str(payload.get("rule_id", "") or "")
        sender_slot = normalize_trade_slot(payload.get("sender_slot"))
        receiver_slot = normalize_trade_slot(payload.get("receiver_slot"))
        sender_account = _central_account_key(
            payload.get("sender_account"),
            label="Central sender account",
        )
        receiver_account = _central_account_key(
            payload.get("receiver_account"),
            label="Central receiver account",
        )
        pair_session_id = _central_hex_value(
            payload.get("pair_session_id"),
            minimum=12,
            maximum=12,
            label="Central pair session",
        )
        pair_txn_id = _central_hex_value(
            payload.get("pair_txn_id"),
            minimum=12,
            maximum=12,
            label="Central pair transaction",
        )
        sender_character = (
            _central_account_text(
                payload.get("sender_character"),
                label="Central sender character",
            )
            if include_characters
            else ""
        )
        receiver_character = (
            _central_account_text(
                payload.get("receiver_character"),
                label="Central receiver character",
            )
            if include_characters
            else ""
        )
    except (TradeProtocolError, ValueError, TypeError) as exc:
        return False, str(exc) or "Central pair descriptor is malformed.", None
    if (
        not rule_id
        or len(rule_id) > 72
        or not sender_slot
        or not receiver_slot
        or sender_slot == receiver_slot
        or sender_slot == TRADE_LOCAL_ACCOUNT_SLOT
        or receiver_slot == TRADE_LOCAL_ACCOUNT_SLOT
        or sender_account == receiver_account
    ):
        return False, "Central pair descriptor roles are invalid.", None
    expected_pair_id = _central_pair_id(rule_id, sender_slot, receiver_slot)
    expected_session_id, expected_txn_id = central_pair_transaction_ids(
        run_digest,
        generation,
        pair_index,
        attempt,
    )
    if pair_id != expected_pair_id or pair_session_id != expected_session_id or pair_txn_id != expected_txn_id:
        return False, "Central pair identity does not match the immutable run.", None
    return (
        True,
        "",
        CentralPairDescriptor(
            pair_index=pair_index,
            pair_id=pair_id,
            rule_id=rule_id,
            sender_slot=sender_slot,
            receiver_slot=receiver_slot,
            sender_account_key=sender_account,
            receiver_account_key=receiver_account,
            sender_character_name=sender_character,
            receiver_character_name=receiver_character,
            attempt=attempt,
            pair_session_id=pair_session_id,
            pair_txn_id=pair_txn_id,
        ),
    )


def build_central_pair_control_payload(
    *,
    message_type: str,
    manifest: CentralRunManifest,
    descriptor: CentralPairDescriptor,
    recipient_account_key: str,
    session_id: str,
    txn_id: str,
    sequence: int,
    expires_at_ms: int,
    run_expires_at_ms: int,
) -> dict[str, object]:
    if message_type not in (
        TRADE_CENTRAL_MESSAGE_PAIR_START,
        TRADE_CENTRAL_MESSAGE_PAIR_GO,
        TRADE_CENTRAL_MESSAGE_PAIR_CANCEL,
    ):
        raise TradeProtocolError("Central pair control message type is invalid.")
    payload = _central_common_payload(
        message_type=message_type,
        session_id=session_id,
        txn_id=txn_id,
        manifest=manifest,
        expires_at_ms=expires_at_ms,
        run_expires_at_ms=run_expires_at_ms,
        sequence=sequence,
    )
    payload["recipient_account"] = _central_account_key(
        recipient_account_key,
        label="Central pair recipient account",
    )
    payload.update(
        _central_pair_identifier_fields(
            pair_index=descriptor.pair_index,
            pair_id=descriptor.pair_id,
            rule_id=descriptor.rule_id,
            sender_slot=descriptor.sender_slot,
            receiver_slot=descriptor.receiver_slot,
            sender_account_key=descriptor.sender_account_key,
            receiver_account_key=descriptor.receiver_account_key,
            attempt=descriptor.attempt,
            pair_session_id=descriptor.pair_session_id,
            pair_txn_id=descriptor.pair_txn_id,
        )
    )
    payload["sender_character"] = descriptor.sender_character_name
    payload["receiver_character"] = descriptor.receiver_character_name
    return payload


def verify_central_pair_control_payload(
    payload: Mapping[str, object],
    *,
    expected_message_type: str,
    expected_session_id: str,
    expected_txn_id: str,
    expected_manifest: CentralRunManifest,
    expected_recipient_account: str,
    now_ms: int,
) -> tuple[bool, str, CentralPairDescriptor | None, int]:
    expected_keys = set(_CENTRAL_COMMON_KEYS) | {
        "recipient_account",
        "pair_index",
        "pair_id",
        "rule_id",
        "sender_slot",
        "receiver_slot",
        "sender_account",
        "receiver_account",
        "sender_character",
        "receiver_character",
        "attempt",
        "pair_session_id",
        "pair_txn_id",
    }
    if set(payload.keys()) != expected_keys:
        return False, "Central pair control shape is malformed.", None, 0
    common_valid, common_reason = _verify_central_common(
        payload,
        expected_message_type=expected_message_type,
        expected_session_id=expected_session_id,
        expected_txn_id=expected_txn_id,
        expected_run_id=expected_manifest.run_id,
        expected_run_digest=expected_manifest.run_digest,
        expected_generation=expected_manifest.generation,
        expected_coordinator_account=expected_manifest.coordinator_account_key,
        expected_coordinator_character=expected_manifest.coordinator_character_name,
        actual_sender_account=expected_manifest.coordinator_account_key,
        actual_recipient_account=expected_recipient_account,
        now_ms=int(now_ms),
        allow_after_run_expiry=(expected_message_type == TRADE_CENTRAL_MESSAGE_PAIR_CANCEL),
    )
    if not common_valid:
        return False, common_reason, None, 0
    if (
        _central_account_key(
            payload.get("recipient_account"),
            label="Central pair recipient account",
        )
        != str(expected_recipient_account).strip().lower()
    ):
        return False, "Central pair control recipient does not match.", None, 0
    valid, reason, descriptor = _central_pair_descriptor_from_payload(
        payload,
        run_digest=expected_manifest.run_digest,
        generation=expected_manifest.generation,
        include_characters=True,
    )
    if not valid or descriptor is None:
        return False, reason, None, 0
    expires_at_ms = _central_exact_int(
        payload,
        "expires_at_ms",
        minimum=1,
    )
    return True, "", descriptor, expires_at_ms


def build_central_pair_ready_payload(
    *,
    manifest: CentralRunManifest,
    descriptor: CentralPairDescriptor,
    participant_account_key: str,
    participant_character_name: str,
    ready: bool,
    needs_action: bool,
    reason_code: str,
    session_id: str,
    txn_id: str,
    sequence: int,
    expires_at_ms: int,
    run_expires_at_ms: int,
) -> dict[str, object]:
    payload = _central_common_payload(
        message_type=TRADE_CENTRAL_MESSAGE_PAIR_READY,
        session_id=session_id,
        txn_id=txn_id,
        manifest=manifest,
        expires_at_ms=expires_at_ms,
        run_expires_at_ms=run_expires_at_ms,
        sequence=sequence,
    )
    payload["participant_account"] = _central_account_key(
        participant_account_key,
        label="Central pair participant account",
    )
    payload["participant_character"] = _central_account_text(
        participant_character_name,
        label="Central pair participant character",
    )
    payload.update(
        _central_pair_identifier_fields(
            pair_index=descriptor.pair_index,
            pair_id=descriptor.pair_id,
            rule_id=descriptor.rule_id,
            sender_slot=descriptor.sender_slot,
            receiver_slot=descriptor.receiver_slot,
            sender_account_key=descriptor.sender_account_key,
            receiver_account_key=descriptor.receiver_account_key,
            attempt=descriptor.attempt,
            pair_session_id=descriptor.pair_session_id,
            pair_txn_id=descriptor.pair_txn_id,
        )
    )
    payload.update(
        {
            "ready": bool(ready),
            "needs_action": bool(needs_action),
            "reason_code": _central_reason_code(reason_code),
        }
    )
    return payload


def verify_central_pair_ready_payload(
    payload: Mapping[str, object],
    *,
    expected_session_id: str,
    expected_txn_id: str,
    expected_manifest: CentralRunManifest,
    expected_participant_account: str,
    now_ms: int,
) -> tuple[bool, str, CentralPairReadyResponse | None]:
    expected_keys = set(_CENTRAL_COMMON_KEYS) | {
        "participant_account",
        "participant_character",
        "pair_index",
        "pair_id",
        "rule_id",
        "sender_slot",
        "receiver_slot",
        "sender_account",
        "receiver_account",
        "attempt",
        "pair_session_id",
        "pair_txn_id",
        "ready",
        "needs_action",
        "reason_code",
    }
    if set(payload.keys()) != expected_keys:
        return False, "Central pair ready shape is malformed.", None
    common_valid, common_reason = _verify_central_common(
        payload,
        expected_message_type=TRADE_CENTRAL_MESSAGE_PAIR_READY,
        expected_session_id=expected_session_id,
        expected_txn_id=expected_txn_id,
        expected_run_id=expected_manifest.run_id,
        expected_run_digest=expected_manifest.run_digest,
        expected_generation=expected_manifest.generation,
        expected_coordinator_account=expected_manifest.coordinator_account_key,
        expected_coordinator_character=expected_manifest.coordinator_character_name,
        actual_sender_account=expected_participant_account,
        actual_recipient_account=expected_manifest.coordinator_account_key,
        now_ms=int(now_ms),
        allow_after_run_expiry=False,
    )
    if not common_valid:
        return False, common_reason, None
    valid, reason, descriptor = _central_pair_descriptor_from_payload(
        payload,
        run_digest=expected_manifest.run_digest,
        generation=expected_manifest.generation,
        include_characters=False,
    )
    if not valid or descriptor is None:
        return False, reason, None
    try:
        participant_account = _central_account_key(
            payload.get("participant_account"),
            label="Central pair participant account",
        )
        participant_character = _central_account_text(
            payload.get("participant_character"),
            label="Central pair participant character",
        )
        ready = _central_exact_bool(payload, "ready")
        needs_action = _central_exact_bool(payload, "needs_action")
        reason_code = _central_reason_code(payload.get("reason_code"))
        sequence = _central_exact_int(payload, "sequence", minimum=1)
    except TradeProtocolError as exc:
        return False, str(exc), None
    if participant_account != str(expected_participant_account).strip().lower():
        return False, "Central pair ready participant does not match.", None
    if ready and reason_code:
        return False, "Central ready response has an unexpected reason.", None
    if not ready and not reason_code:
        return False, "Central not-ready response is missing its reason.", None
    return (
        True,
        "",
        CentralPairReadyResponse(
            participant_account_key=participant_account,
            participant_character_name=participant_character,
            pair_index=descriptor.pair_index,
            pair_id=descriptor.pair_id,
            rule_id=descriptor.rule_id,
            sender_slot=descriptor.sender_slot,
            receiver_slot=descriptor.receiver_slot,
            sender_account_key=descriptor.sender_account_key,
            receiver_account_key=descriptor.receiver_account_key,
            attempt=descriptor.attempt,
            pair_session_id=descriptor.pair_session_id,
            pair_txn_id=descriptor.pair_txn_id,
            ready=ready,
            needs_action=needs_action,
            reason_code=reason_code,
            sequence=sequence,
        ),
    )


def build_central_pair_result_payload(
    *,
    manifest: CentralRunManifest,
    descriptor: CentralPairDescriptor,
    participant_account_key: str,
    participant_character_name: str,
    role: str,
    plan_digest: str,
    outcome: str,
    terminal_state: str,
    reason_code: str,
    item_totals: Mapping[int, int] | list[dict[str, int]],
    gold_amount: int,
    gold_direction: str,
    needs_replan: bool,
    bilateral_verified: bool,
    closure_verified: bool,
    session_id: str,
    txn_id: str,
    sequence: int,
    expires_at_ms: int,
    run_expires_at_ms: int,
) -> dict[str, object]:
    payload = _central_common_payload(
        message_type=TRADE_CENTRAL_MESSAGE_PAIR_RESULT,
        session_id=session_id,
        txn_id=txn_id,
        manifest=manifest,
        expires_at_ms=expires_at_ms,
        run_expires_at_ms=run_expires_at_ms,
        sequence=sequence,
    )
    payload["participant_account"] = _central_account_key(
        participant_account_key,
        label="Central result participant account",
    )
    payload["participant_character"] = _central_account_text(
        participant_character_name,
        label="Central result participant character",
    )
    payload.update(
        _central_pair_identifier_fields(
            pair_index=descriptor.pair_index,
            pair_id=descriptor.pair_id,
            rule_id=descriptor.rule_id,
            sender_slot=descriptor.sender_slot,
            receiver_slot=descriptor.receiver_slot,
            sender_account_key=descriptor.sender_account_key,
            receiver_account_key=descriptor.receiver_account_key,
            attempt=descriptor.attempt,
            pair_session_id=descriptor.pair_session_id,
            pair_txn_id=descriptor.pair_txn_id,
        )
    )
    payload.update(
        {
            "role": str(role),
            "plan_digest": str(plan_digest or "").lower(),
            "outcome": str(outcome),
            "terminal_state": str(terminal_state),
            "reason_code": _central_reason_code(reason_code),
            "item_totals": _central_item_totals_payload(central_item_totals_tuple(item_totals)),
            "gold_amount": max(0, int(gold_amount)),
            "gold_direction": normalize_trade_gold_direction(gold_direction),
            "needs_replan": bool(needs_replan),
            "bilateral_verified": bool(bilateral_verified),
            "closure_verified": bool(closure_verified),
        }
    )
    return payload


def verify_central_pair_result_payload(
    payload: Mapping[str, object],
    *,
    expected_session_id: str,
    expected_txn_id: str,
    expected_manifest: CentralRunManifest,
    expected_participant_account: str,
    expected_role: str,
    now_ms: int,
) -> tuple[bool, str, CentralPairProof | None]:
    expected_keys = set(_CENTRAL_COMMON_KEYS) | {
        "participant_account",
        "participant_character",
        "pair_index",
        "pair_id",
        "rule_id",
        "sender_slot",
        "receiver_slot",
        "sender_account",
        "receiver_account",
        "attempt",
        "pair_session_id",
        "pair_txn_id",
        "role",
        "plan_digest",
        "outcome",
        "terminal_state",
        "reason_code",
        "item_totals",
        "gold_amount",
        "gold_direction",
        "needs_replan",
        "bilateral_verified",
        "closure_verified",
    }
    if set(payload.keys()) != expected_keys:
        return False, "Central pair result shape is malformed.", None
    common_valid, common_reason = _verify_central_common(
        payload,
        expected_message_type=TRADE_CENTRAL_MESSAGE_PAIR_RESULT,
        expected_session_id=expected_session_id,
        expected_txn_id=expected_txn_id,
        expected_run_id=expected_manifest.run_id,
        expected_run_digest=expected_manifest.run_digest,
        expected_generation=expected_manifest.generation,
        expected_coordinator_account=expected_manifest.coordinator_account_key,
        expected_coordinator_character=expected_manifest.coordinator_character_name,
        actual_sender_account=expected_participant_account,
        actual_recipient_account=expected_manifest.coordinator_account_key,
        now_ms=int(now_ms),
        allow_after_run_expiry=True,
    )
    if not common_valid:
        return False, common_reason, None
    valid, reason, descriptor = _central_pair_descriptor_from_payload(
        payload,
        run_digest=expected_manifest.run_digest,
        generation=expected_manifest.generation,
        include_characters=False,
    )
    if not valid or descriptor is None:
        return False, reason, None
    try:
        participant_account = _central_account_key(
            payload.get("participant_account"),
            label="Central result participant account",
        )
        participant_character = _central_account_text(
            payload.get("participant_character"),
            label="Central result participant character",
        )
        role = str(payload.get("role", ""))
        if role not in ("sender", "receiver") or role != expected_role:
            return False, "Central pair result role does not match.", None
        plan_digest = str(payload.get("plan_digest", "") or "").lower()
        outcome = str(payload.get("outcome", ""))
        terminal_state = str(payload.get("terminal_state", ""))
        reason_code = _central_reason_code(payload.get("reason_code"))
        item_totals = central_item_totals_tuple(payload.get("item_totals"))
        gold_amount = _central_exact_int(payload, "gold_amount", minimum=0)
        gold_direction = str(payload.get("gold_direction", ""))
        if gold_direction not in (
            TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER,
            TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER,
        ):
            raise TradeProtocolError("Central result gold direction is malformed.")
        needs_replan = _central_exact_bool(payload, "needs_replan")
        bilateral_verified = _central_exact_bool(payload, "bilateral_verified")
        closure_verified = _central_exact_bool(payload, "closure_verified")
        sequence = _central_exact_int(payload, "sequence", minimum=1)
    except TradeProtocolError as exc:
        return False, str(exc), None
    if participant_account != str(expected_participant_account).strip().lower():
        return False, "Central pair result participant does not match.", None
    if (
        outcome not in ("complete", "no_commit", "stopped")
        or _CENTRAL_TERMINAL_STATE_PATTERN.fullmatch(terminal_state) is None
    ):
        return False, "Central pair terminal outcome is malformed.", None
    if outcome == "complete":
        if (
            not _HEX_64.fullmatch(plan_digest)
            or not item_totals
            and gold_amount <= 0
            or not bilateral_verified
            or not closure_verified
        ):
            return False, "Central completed proof is incomplete.", None
    elif outcome == "no_commit":
        if item_totals or gold_amount != 0 or bilateral_verified or not closure_verified:
            return False, "Central no-commit proof is invalid.", None
        needs_replan = False
    elif bilateral_verified or closure_verified or item_totals or gold_amount != 0:
        return False, "Central stopped proof is invalid.", None
    return (
        True,
        "",
        CentralPairProof(
            participant_account_key=participant_account,
            participant_character_name=participant_character,
            pair_index=descriptor.pair_index,
            pair_id=descriptor.pair_id,
            rule_id=descriptor.rule_id,
            sender_slot=descriptor.sender_slot,
            receiver_slot=descriptor.receiver_slot,
            sender_account_key=descriptor.sender_account_key,
            receiver_account_key=descriptor.receiver_account_key,
            attempt=descriptor.attempt,
            pair_session_id=descriptor.pair_session_id,
            pair_txn_id=descriptor.pair_txn_id,
            role=role,
            plan_digest=plan_digest,
            outcome=outcome,
            terminal_state=terminal_state,
            reason_code=reason_code,
            item_totals=item_totals,
            gold_amount=gold_amount,
            gold_direction=gold_direction,
            needs_replan=needs_replan,
            bilateral_verified=bilateral_verified,
            closure_verified=closure_verified,
            sequence=sequence,
        ),
    )


def build_central_run_boundary_payload(
    *,
    message_type: str,
    manifest: CentralRunManifest,
    recipient_account_key: str,
    outcome: str,
    reason_code: str,
    session_id: str,
    txn_id: str,
    sequence: int,
    expires_at_ms: int,
    run_expires_at_ms: int,
) -> dict[str, object]:
    if message_type not in (
        TRADE_CENTRAL_MESSAGE_RUN_FINISH,
        TRADE_CENTRAL_MESSAGE_RUN_STOP,
    ):
        raise TradeProtocolError("Central run boundary message type is invalid.")
    payload = _central_common_payload(
        message_type=message_type,
        session_id=session_id,
        txn_id=txn_id,
        manifest=manifest,
        expires_at_ms=expires_at_ms,
        run_expires_at_ms=run_expires_at_ms,
        sequence=sequence,
    )
    payload.update(
        {
            "recipient_account": _central_account_key(
                recipient_account_key,
                label="Central run boundary recipient",
            ),
            "outcome": str(outcome),
            "reason_code": _central_reason_code(reason_code),
        }
    )
    return payload


def verify_central_run_boundary_payload(
    payload: Mapping[str, object],
    *,
    expected_message_type: str,
    expected_session_id: str,
    expected_txn_id: str,
    expected_manifest: CentralRunManifest,
    expected_recipient_account: str,
    now_ms: int,
) -> tuple[bool, str, str, str]:
    expected_keys = set(_CENTRAL_COMMON_KEYS) | {
        "recipient_account",
        "outcome",
        "reason_code",
    }
    if set(payload.keys()) != expected_keys:
        return False, "Central run boundary shape is malformed.", "", ""
    common_valid, common_reason = _verify_central_common(
        payload,
        expected_message_type=expected_message_type,
        expected_session_id=expected_session_id,
        expected_txn_id=expected_txn_id,
        expected_run_id=expected_manifest.run_id,
        expected_run_digest=expected_manifest.run_digest,
        expected_generation=expected_manifest.generation,
        expected_coordinator_account=expected_manifest.coordinator_account_key,
        expected_coordinator_character=expected_manifest.coordinator_character_name,
        actual_sender_account=expected_manifest.coordinator_account_key,
        actual_recipient_account=expected_recipient_account,
        now_ms=int(now_ms),
        allow_after_run_expiry=True,
    )
    if not common_valid:
        return False, common_reason, "", ""
    try:
        recipient = _central_account_key(
            payload.get("recipient_account"),
            label="Central run boundary recipient",
        )
        outcome = str(payload.get("outcome", ""))
        reason_code = _central_reason_code(payload.get("reason_code"))
        _central_exact_int(payload, "sequence", minimum=1)
    except TradeProtocolError as exc:
        return False, str(exc), "", ""
    if recipient != str(expected_recipient_account).strip().lower():
        return False, "Central run boundary recipient does not match.", "", ""
    if expected_message_type == TRADE_CENTRAL_MESSAGE_RUN_FINISH:
        if outcome not in ("complete", "skipped"):
            return False, "Central run finish outcome is invalid.", "", ""
    elif outcome != "stopped":
        return False, "Central run stop outcome is invalid.", "", ""
    return True, "", outcome, reason_code


def trade_protocol_payload_type_name(value: Any) -> str:
    return type(value).__name__
