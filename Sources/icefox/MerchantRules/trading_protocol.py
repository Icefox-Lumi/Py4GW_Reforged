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

TRADE_PROTOCOL_DATA_KINDS: tuple[str, ...] = (
    TRADE_PROTOCOL_KIND_HELLO,
    TRADE_PROTOCOL_KIND_PLAN,
    TRADE_PROTOCOL_KIND_CONSENT,
    TRADE_PROTOCOL_KIND_RECEIPT,
    TRADE_PROTOCOL_KIND_CANCEL,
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
        self._channels: dict[tuple[str, str, str], TradeProtocolChannel] = {}
        self._events: list[TradeProtocolEvent] = []
        self._expired_claim_releases: set[tuple[str, str, str]] = set()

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
            if envelope.kind not in (
                TRADE_PROTOCOL_KIND_HELLO,
                TRADE_PROTOCOL_KIND_PLAN,
            ):
                return TradeProtocolRouteResult(False, "No matching trading session is active.")
            if self.claims.is_claimed(self.local_account_key, now_ms):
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


def trade_protocol_payload_type_name(value: Any) -> str:
    return type(value).__name__
