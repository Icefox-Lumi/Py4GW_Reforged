"""Stateful Merchant Rules trading execution for one bounded batch.

The controller owns exact participant checks, protocol consent, storage
hand-off, local offered-item checks, and bilateral reconciliation. Runtime
actions are injected and must execute on the game thread through the adapter.
"""

from collections.abc import Callable
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field
from dataclasses import replace
from typing import Protocol
import time

from Sources.icefox.MerchantRules.trading_planning import TradeOfferStack
from Sources.icefox.MerchantRules.trading_planning import TradePlannedBatch
from Sources.icefox.MerchantRules.trading_protocol import TRADE_PROTOCOL_KIND_CANCEL
from Sources.icefox.MerchantRules.trading_protocol import TRADE_PROTOCOL_KIND_CONSENT
from Sources.icefox.MerchantRules.trading_protocol import TRADE_PROTOCOL_KIND_PLAN
from Sources.icefox.MerchantRules.trading_protocol import TRADE_PROTOCOL_KIND_RECEIPT
from Sources.icefox.MerchantRules.trading_protocol import TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS
from Sources.icefox.MerchantRules.trading_protocol import TradeConsentTracker
from Sources.icefox.MerchantRules.trading_protocol import TradeItemDelta
from Sources.icefox.MerchantRules.trading_protocol import TradeOutcomeReceipt
from Sources.icefox.MerchantRules.trading_protocol import TradeParticipantIdentity
from Sources.icefox.MerchantRules.trading_protocol import TradeProtocolChannel
from Sources.icefox.MerchantRules.trading_protocol import TradeProtocolError
from Sources.icefox.MerchantRules.trading_protocol import TradeProtocolEvent
from Sources.icefox.MerchantRules.trading_protocol import TradeProtocolManager
from Sources.icefox.MerchantRules.trading_protocol import TradeProtocolMessage
from Sources.icefox.MerchantRules.trading_protocol import build_trade_consent_payload
from Sources.icefox.MerchantRules.trading_protocol import build_trade_plan_proposal
from Sources.icefox.MerchantRules.trading_protocol import compute_trade_plan_digest
from Sources.icefox.MerchantRules.trading_protocol import reconcile_bilateral_receipts
from Sources.icefox.MerchantRules.trading_protocol import trade_pair_policy_allows
from Sources.icefox.MerchantRules.trading_protocol import verify_trade_plan_proposal
from Sources.icefox.MerchantRules.trading_rules import TRADE_DEFAULT_MAX_OFFER_STACKS
from Sources.icefox.MerchantRules.trading_rules import TRADE_LOCAL_ACCOUNT_SLOT
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER

TRADE_ROLE_SENDER = "sender"
TRADE_ROLE_RECEIVER = "receiver"

TRADE_EXECUTION_IDLE = "idle"
TRADE_EXECUTION_PREPARE_REQUEST_SENDING = "prepare_request_sending"
TRADE_EXECUTION_WAITING_PREPARED_PLAN = "waiting_prepared_plan"
TRADE_EXECUTION_COORDINATOR_PLAN_SENDING = "coordinator_plan_sending"
TRADE_EXECUTION_COORDINATOR_WAITING_CONSENT = "coordinator_waiting_consent"
TRADE_EXECUTION_COORDINATOR_CONFIRM_SENDING = "coordinator_confirm_sending"
TRADE_EXECUTION_COORDINATOR_WAITING_READY = "coordinator_waiting_ready"
TRADE_EXECUTION_RESPONDER_WAITING_PLAN = "responder_waiting_plan"
TRADE_EXECUTION_RESPONDER_REJECTION_SENDING = "responder_rejection_sending"
TRADE_EXECUTION_RESPONDER_CONSENT_SENDING = "responder_consent_sending"
TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM = "responder_waiting_confirm"
TRADE_EXECUTION_RESPONDER_READY_SENDING = "responder_ready_sending"
TRADE_EXECUTION_AGREED_START_ACTIONS = "agreed_start_actions"
TRADE_EXECUTION_WAIT_STORAGE_WITHDRAWAL = "wait_storage_withdrawal"
TRADE_EXECUTION_OPEN_WINDOW_QUEUED = "open_window_queued"
TRADE_EXECUTION_WAITING_REQUEST = "waiting_request"
TRADE_EXECUTION_REQUEST_PENDING = "request_pending"
TRADE_EXECUTION_VIEW_REQUEST_QUEUED = "view_request_queued"
TRADE_EXECUTION_WAITING_TRADE_WINDOW = "waiting_trade_window"
TRADE_EXECUTION_WINDOW_READY_SENDING = "window_ready_sending"
TRADE_EXECUTION_WAITING_PEER_WINDOW_READY = "waiting_peer_window_ready"
TRADE_EXECUTION_WINDOW_READY = "window_ready"
TRADE_EXECUTION_OFFERING = "offering"
TRADE_EXECUTION_OFFER_QUEUED = "offer_queued"
TRADE_EXECUTION_VERIFY_OFFER = "verify_offer"
TRADE_EXECUTION_CANCEL_WAIT = "cancel_wait"
TRADE_EXECUTION_CANCEL_QUEUED = "cancel_queued"
TRADE_EXECUTION_CANCEL_VERIFYING = "cancel_verifying"
TRADE_EXECUTION_CANCEL_HOLD = "cancel_hold"
TRADE_EXECUTION_SUBMITTING = "submitting"
TRADE_EXECUTION_SUBMIT_QUEUED = "submit_queued"
TRADE_EXECUTION_SUBMIT_RECEIPT_SENDING = "submit_receipt_sending"
TRADE_EXECUTION_WAITING_SENDER_SUBMIT = "waiting_sender_submit"
TRADE_EXECUTION_WAITING_PEER_SUBMIT = "waiting_peer_submit"
TRADE_EXECUTION_ACCEPT_QUEUED = "accept_queued"
TRADE_EXECUTION_WAITING_TRADE_COMPLETION = "waiting_trade_completion"
TRADE_EXECUTION_OUTCOME_RECEIPT_SENDING = "outcome_receipt_sending"
TRADE_EXECUTION_WAITING_PEER_OUTCOME = "waiting_peer_outcome"
TRADE_EXECUTION_COMPLETE = "complete"
TRADE_EXECUTION_SKIPPED = "skipped"
TRADE_EXECUTION_BLOCKED = "blocked"
TRADE_EXECUTION_MANUAL_HOLD = "manual_hold"
TRADE_EXECUTION_QUARANTINED = "quarantined"

TRADE_TERMINAL_OUTCOME_PENDING = ""
TRADE_TERMINAL_OUTCOME_COMPLETE = "complete"
TRADE_TERMINAL_OUTCOME_NO_COMMIT = "no_commit"
TRADE_TERMINAL_OUTCOME_STOPPED = "stopped"

TRADE_TERMINAL_STATES: tuple[str, ...] = (
    TRADE_EXECUTION_COMPLETE,
    TRADE_EXECUTION_SKIPPED,
    TRADE_EXECUTION_BLOCKED,
    TRADE_EXECUTION_MANUAL_HOLD,
    TRADE_EXECUTION_QUARANTINED,
)

TRADE_FAILURE_STATES: tuple[str, ...] = (
    TRADE_EXECUTION_CANCEL_WAIT,
    TRADE_EXECUTION_CANCEL_QUEUED,
    TRADE_EXECUTION_CANCEL_VERIFYING,
    TRADE_EXECUTION_CANCEL_HOLD,
    TRADE_EXECUTION_MANUAL_HOLD,
    TRADE_EXECUTION_QUARANTINED,
    TRADE_EXECUTION_SKIPPED,
    TRADE_EXECUTION_BLOCKED,
)

TRADE_ACTION_OPEN_WINDOW = "open_window"
TRADE_ACTION_VIEW_REQUEST = "view_request"
TRADE_ACTION_DECLINE_REQUEST = "decline_request"
TRADE_ACTION_OFFER_ITEM = "offer_item"
TRADE_ACTION_SUBMIT_OFFER = "submit_offer"
TRADE_ACTION_ACCEPT_TRADE = "accept_trade"
TRADE_ACTION_CANCEL_VERIFIED = "cancel_verified"

TRADE_REQUEST_PHASE_UNAVAILABLE = "request_unavailable"
TRADE_REQUEST_PHASE_ABSENT = "request_absent"
TRADE_REQUEST_PHASE_LOADING = "request_loading"
TRADE_REQUEST_PHASE_PENDING = "request_pending"
TRADE_REQUEST_PHASE_CONTRADICTORY = "request_contradictory"

TRADE_WINDOW_PHASE_UNAVAILABLE = "window_unavailable"
TRADE_WINDOW_PHASE_ABSENT = "window_absent"
TRADE_WINDOW_PHASE_LOADING = "window_loading"
TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED = "window_open_unsubmitted"
TRADE_WINDOW_PHASE_PEER_SUBMITTED = "window_peer_submitted"
TRADE_WINDOW_PHASE_PEER_CHANGING = "window_peer_changing"
TRADE_WINDOW_PHASE_TRANSITIONAL = "window_transitional"
TRADE_WINDOW_PHASE_CONTRADICTORY = "window_contradictory"

TRADE_WINDOW_READY_RECEIPT_TYPE = "window_ready"
TRADE_WINDOW_READY_RECEIPT_KEYS = frozenset(
    (
        "v",
        "type",
        "session_id",
        "txn_id",
        "plan_digest",
        "batch_index",
        "role",
        "account_key",
        "character_name",
    )
)

TRADE_ACTION_RECEIPT_DEADLINE_MS = 2_500
TRADE_WINDOW_DEADLINE_MS = 8_000
TRADE_TRADE_COMPLETION_DEADLINE_MS = 10_000
TRADE_PROTOCOL_RESPONSE_DEADLINE_MS = 12_000
TRADE_EXECUTION_SESSION_TTL_MS = 30_000
TRADE_OFFER_STEP_DELAY_MS = 180
TRADE_OFFER_SETTLE_MS = 1_000
TRADE_OFFER_OBSERVE_INTERVAL_MS = 100
TRADE_SUBMIT_DELAY_MS = 350
TRADE_SUBMIT_GOLD_DELAY_MS = 800
TRADE_ACCEPT_DELAY_MS = 500
TRADE_COMPLETION_SETTLE_MS = 350
TRADE_OUTCOME_OBSERVE_DEADLINE_MS = 2_500
TRADE_OUTCOME_OBSERVE_INTERVAL_MS = 150
TRADE_POST_ACTION_GRACE_MS = 400
TRADE_COORDINATED_REASON_MAX_CHARS = 60

TRADE_PEER_CANCEL_REASON_LABELS: dict[str, str] = {
    "local_cancelled": "The peer cancelled before the exchange.",
    "session_expired": "The peer's trading session expired.",
    "request_closed": "The peer saw the incoming request close before View.",
    "request_changed": "The peer saw the incoming request change before View.",
    "trade_window_timeout": "The peer's verified trade window did not open in time.",
    "trade_window_changed": "The peer could not verify the trade window.",
    "offer_not_verified": "The peer could not verify the planned offer.",
    "coordination_timeout": "The peer did not complete plan consent in time.",
    "plan_rejected": "The peer rejected the prepared trade plan.",
    "participant_mismatch": "The peer's prepared plan did not match both participants.",
    "empty_batch": "The peer's prepared plan contained no items or gold.",
    "lifecycle_blocked": "The peer could not verify its trading lifecycle.",
    "controller_stopped": "The peer stopped before the exchange.",
}
TRADE_PEER_CANCEL_REASON_FALLBACK = "The peer stopped before the exchange."


def _peer_cancel_reason_code(reason: object) -> str:
    """Translate one locally authored stop reason into a bounded peer code."""

    text = " ".join(str(reason or "").split()).lower()
    if "expired" in text:
        return "session_expired"
    if (
        "request closed" in text
        or "request close" in text
        or "request declined" in text
        or "request was declined" in text
    ):
        return "request_closed"
    if "before view" in text or "incoming trade request" in text:
        return "request_changed"
    if "trade window changed" in text:
        return "trade_window_changed"
    if "offer" in text or "planned item" in text or "planned outgoing stack" in text:
        return "offer_not_verified"
    if "window" in text and ("did not open" in text or "in time" in text or "timed out" in text):
        return "trade_window_timeout"
    if "window" in text or "post-view" in text:
        return "trade_window_changed"
    if "participants" in text or "role-bound" in text:
        return "participant_mismatch"
    if "no items or gold" in text:
        return "empty_batch"
    if "lifecycle" in text:
        return "lifecycle_blocked"
    if "reject" in text and "plan" in text:
        return "plan_rejected"
    if "consent" in text or "prepared plan" in text or "plan proposal" in text:
        return "coordination_timeout"
    if "cancel" in text or "no longer coordinated" in text:
        return "local_cancelled"
    return "controller_stopped"


def _peer_cancel_reason_label(reason_code: object) -> str:
    code = reason_code.strip() if isinstance(reason_code, str) else ""
    return TRADE_PEER_CANCEL_REASON_LABELS.get(code, TRADE_PEER_CANCEL_REASON_FALLBACK)


def sanitize_trade_reason(
    raw_reason: object,
    *,
    private_values: tuple[str, ...] = (),
    default: str,
    max_chars: int = 160,
) -> str:
    """Keep one printable, bounded reason without participant identifiers."""

    limit = max(1, int(max_chars))
    cleaned = " ".join(str(raw_reason or "").split())
    if not cleaned or "@" in cleaned or any(ord(char) < 32 or ord(char) > 126 for char in cleaned):
        return str(default or "")[:limit]
    lowered = cleaned.lower()
    for value in private_values:
        token = str(value or "").strip().lower()
        if len(token) >= 3 and token in lowered:
            return str(default or "")[:limit]
    for word in cleaned.split():
        token = word.strip(".,:;!?()[]{}\"'")
        if len(token) >= 8 and all(char in "0123456789abcdefABCDEF" for char in token):
            return str(default or "")[:limit]
    return cleaned[:limit]


def trade_correlation_label(transaction_id: object) -> str:
    value = str(transaction_id or "").strip().lower()
    if 8 <= len(value) <= 64 and all(character in "0123456789abcdef" for character in value):
        return value
    return "unavailable"


@dataclass(frozen=True)
class TradeLocalSnapshot:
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
    gold: int | None
    bag_free_slots: int | None
    storage_open: bool
    storage_reliable: bool
    ready_guild_hall: bool = False


@dataclass(frozen=True)
class TradeRemoteSnapshot:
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
    slot_active: bool
    is_account: bool
    is_hero: bool
    is_pet: bool
    is_npc: bool
    last_updated_tick: int
    current_tick: int


TRADE_REMOTE_IDENTITY_UNAVAILABLE_MESSAGE = "The peer account identity could not be read from shared memory."
TRADE_REMOTE_CLOCK_HELPER_UNAVAILABLE_MESSAGE = (
    "Trading cannot verify peer freshness because the uncached clock helper is unavailable."
)
_TRADE_UINT32_MASK = 0xFFFFFFFF
_TRADE_UINT32_HALF_RANGE = 0x80000000


@dataclass(frozen=True)
class TradeRemoteSnapshotLookup:
    snapshot: TradeRemoteSnapshot | None
    reason: str = ""


@dataclass(frozen=True)
class TradeOfferCandidate:
    item_id: int
    model_id: int
    variant_key: str
    quantity: int
    eligible: bool


@dataclass(frozen=True)
class TradeInventoryState:
    item_counts: Mapping[tuple[int, str], int]
    gold: int


@dataclass(frozen=True)
class TradeUnresolvedMarker:
    session_id: str
    txn_id: str
    batch_index: int
    plan_digest: str
    stage: str
    reason: str
    created_at_ms: int


@dataclass(frozen=True)
class TradePlanAuthorization:
    allowed: bool
    reason: str = ""
    requires_storage_withdrawal: bool = False


@dataclass(frozen=True)
class TradeInFlightAcceptanceContext:
    controller_identity: int
    session_id: str
    txn_id: str
    batch_index: int
    plan_digest: str
    local_role: str
    local_slot: str
    peer_slot: str
    local_account_key: str
    local_character_name: str
    peer_account_key: str
    peer_character_name: str
    window_root_id: int
    expected_marker: TradeUnresolvedMarker
    channel_created_at_ms: int
    channel_expires_at_ms: int
    claim_owner_id: str
    claim_session_id: str
    claim_expires_at_ms: int
    local_submitted: bool
    peer_submitted: bool


@dataclass
class TradeQueuedAction:
    label: str
    completed: bool = False
    invoked: bool = False
    success: bool = False
    reason: str = ""
    gold_setter_succeeded: bool = False
    gold_setter_completed_at_ms: int = 0
    submit_click_requested: bool = False


@dataclass(frozen=True)
class TradeFrameObservation:
    frame_key: str
    usable: bool
    frame_id: int
    text: str
    parent_id: int
    ancestor_valid: bool
    related_valid: bool


@dataclass(frozen=True)
class TradeRequestObservation:
    trade_window_usable: bool
    view_button_usable: bool
    caption_usable: bool
    caption_text: str
    related_valid: bool
    view_frame_id: int
    caption_frame_id: int
    root_frame_id: int = 0
    decline_button_usable: bool = False
    decline_frame_id: int = 0
    offered_items_usable: bool = False
    your_offer_label_usable: bool = False
    observation_available: bool = False
    trade_partner_usable: bool = False


@dataclass(frozen=True)
class TradeWindowObservation:
    root_usable: bool
    root_frame_id: int
    offered_items_usable: bool
    offered_items_text: str
    offered_items_usable_inside_root: bool
    your_offer_label_usable: bool = False
    your_offer_label_usable_inside_root: bool = False
    request_view_usable: bool = False
    request_caption_usable: bool = False
    observation_available: bool = False
    request_decline_usable: bool = False
    trade_partner_usable: bool = False
    trade_partner_text: str = ""
    trade_partner_usable_inside_root: bool = False
    trade_partner_frame_id: int = 0


@dataclass(frozen=True)
class TradeFrameClassification:
    phase: str
    stable: bool
    waitable: bool
    reason_code: str
    reason: str


@dataclass(frozen=True)
class TradeWindowIdentity:
    root_frame_id: int
    local_account_key: str
    local_character_name: str
    local_agent_id: int
    peer_account_key: str
    peer_character_name: str
    peer_agent_id: int
    map_id: int
    region: int
    district: int
    language: int
    peer_map_id: int = 0
    peer_region: int = 0
    peer_district: int = 0
    peer_language: int = 0


@dataclass(frozen=True)
class TradeRequestIdentity:
    window: TradeWindowIdentity
    view_frame_id: int
    caption_frame_id: int
    decline_frame_id: int


@dataclass(frozen=True)
class TradeDiagnosticEvent:
    event: str
    stage: str
    detail: str = ""
    failure_code: str = ""
    model_id: int = 0
    planned_quantity: int = 0
    elapsed_ms: int = -1
    primary_flag: bool | None = None
    secondary_flag: bool | None = None


@dataclass(frozen=True)
class TradeLiveActionRuntime:
    """Runtime primitives supplied by the widget without importing globals here."""

    enqueue_game_thread: Callable[[Callable[[], None]], None]
    observe_request: Callable[[], TradeRequestObservation]
    observe_trade_window: Callable[[], TradeWindowObservation]
    click_frame: Callable[[str], bool]
    py_trade_call: Callable[[str, tuple[int, ...]], bool]
    is_item_eligible: Callable[[int], bool]
    is_item_offered: Callable[[int], bool]
    is_item_offered_in_trade: Callable[[int], bool]
    verify_open_peer: Callable[[int, str], tuple[bool, str]] | None = None
    now_ms: Callable[[], int] | None = None
    click_verified_cancel: Callable[[int], bool] | None = None
    click_verified_accept: Callable[[int], bool] | None = None


class TradeActionAdapter(Protocol):

    def observe_request(
        self,
        expected_requester_name: str,
        expected_root_id: int = 0,
    ) -> TradeRequestObservation: ...

    def observe_trade_window(
        self,
        expected_partner_name: str,
        expected_root_id: int = 0,
    ) -> TradeWindowObservation: ...

    def queue_open_window(
        self,
        peer_agent_id: int,
        expected_peer_character: str,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction: ...

    def queue_view_request(
        self,
        expected_requester_name: str,
        live_gate: Callable[[], tuple[bool, str]],
        *,
        expected_root_id: int = 0,
    ) -> TradeQueuedAction: ...

    def queue_decline_request(
        self,
        expected_requester_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction: ...

    def queue_offer_item(
        self,
        item_id: int,
        quantity: int,
        expected_partner_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
        *,
        required_phase: str = "",
    ) -> TradeQueuedAction: ...

    def queue_submit_offer(
        self,
        gold: int,
        expected_partner_name: str,
        expected_root_id: int,
        offered_item_ids: tuple[int, ...],
        live_gate: Callable[[], tuple[bool, str]],
        *,
        required_phase: str = "",
    ) -> TradeQueuedAction: ...

    def advance_submit_offer(
        self,
        receipt: TradeQueuedAction,
        now_ms: int,
    ) -> None: ...

    def queue_accept_trade(
        self,
        expected_partner_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction: ...

    def queue_cancel_verified(
        self,
        expected_partner_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction: ...

    def is_item_offered(self, item_id: int) -> bool: ...

    def is_item_offered_in_trade(self, item_id: int) -> bool: ...


@dataclass(frozen=True)
class TradeBatchRequest:
    session_id: str
    txn_id: str
    local_role: str
    coordinator: bool
    local_slot: str
    peer_slot: str
    local_account_key: str
    local_character_name: str
    peer_account_key: str
    peer_character_name: str
    batch: TradePlannedBatch
    expires_in_ms: int = TRADE_EXECUTION_SESSION_TTL_MS
    requires_storage_withdrawal: bool = False
    approved_plan_payload: Mapping[str, object] | None = None
    rule_item_totals: Mapping[int, int] = field(default_factory=dict)
    rule_gold_total: int = 0
    rule_batch_count: int = 1
    run_id: str = ""
    prepare_remote_sender: bool = False
    completed_rule_item_totals: Mapping[int, int] = field(default_factory=dict)
    gold_already_paid: bool = False
    central_run_digest: str = ""
    central_run_generation: int = 0
    central_pair_index: int = -1
    central_pair_id: str = ""


@dataclass(frozen=True)
class TradePrepareResult:
    allowed: bool
    reason: str = ""
    request: TradeBatchRequest | None = None


@dataclass(frozen=True)
class TradeExecutionBindings:
    now_ms: Callable[[], int]
    get_local_snapshot: Callable[[], TradeLocalSnapshot | None]
    get_remote_snapshot: Callable[[str], TradeRemoteSnapshot | None]
    get_offer_candidates: Callable[[], tuple[TradeOfferCandidate, ...]]
    capture_inventory_state: Callable[[], TradeInventoryState | None]
    action_adapter: TradeActionAdapter
    protocol_manager: TradeProtocolManager
    authorize_incoming_plan: Callable[
        [Mapping[str, object], str, str, str, TradeInFlightAcceptanceContext | None],
        TradePlanAuthorization,
    ]
    prepare_remote_plan: Callable[
        [Mapping[str, object], str, str, str, str, str],
        TradePrepareResult,
    ]
    verify_live_peer: Callable[[str, str, int], tuple[bool, str]]
    incoming_lifecycle_block_reason: Callable[[], str]
    read_unresolved_marker: Callable[[], TradeUnresolvedMarker | None]
    write_unresolved_marker: Callable[[TradeUnresolvedMarker], bool]
    clear_unresolved_marker: Callable[[str, str, TradeUnresolvedMarker], bool]
    peer_snapshot_max_age_ms: int = TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS
    get_remote_snapshot_result: Callable[[str], TradeRemoteSnapshotLookup] | None = None
    debug_enabled: Callable[[], bool] | None = None
    central_run_gate: Callable[[TradeBatchRequest, str], tuple[bool, str]] | None = None


def exact_identity_text_matches(raw_text: str, expected_name: str) -> bool:
    """Accept only the exact complete verified request Caption."""

    expected = str(expected_name or "")
    actual = str(raw_text or "")
    return bool(expected and actual == f"{expected} would like to trade with you.")


def _canonical_two_line_text(raw_text: str) -> tuple[str, str] | None:
    if not isinstance(raw_text, str) or not raw_text:
        return None
    if "\r\n" in raw_text:
        if raw_text.count("\r\n") != raw_text.count("\n") or "\r" in raw_text.replace("\r\n", ""):
            return None
        lines = raw_text.split("\r\n")
    else:
        if "\r" in raw_text:
            return None
        lines = raw_text.split("\n")
    if len(lines) != 2:
        return None
    return lines[0], lines[1]


def _canonical_offer_count_line(line: str) -> int | None:
    if line == "0 items have been offered.":
        return 0
    if line == "1 item has been offered.":
        return 1
    for count in range(2, int(TRADE_DEFAULT_MAX_OFFER_STACKS) + 1):
        if line == f"{count} items have been offered.":
            return count
    return None


def _offer_status_phase(
    raw_text: str,
    expected_partner_name: str,
) -> str | None:
    lines = _canonical_two_line_text(raw_text)
    if lines is None or _canonical_offer_count_line(lines[1]) is None:
        return None
    expected = str(expected_partner_name or "")
    if not expected:
        return None
    if lines[0] == f"{expected} has yet to make an offer.":
        return TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED
    if lines[0] == f"The offer from {expected} is being changed.":
        return TRADE_WINDOW_PHASE_PEER_CHANGING
    return None


def classify_request_observation(
    observation: TradeRequestObservation,
    expected_requester_name: str,
    expected_root_id: int = 0,
) -> TradeFrameClassification:
    if not observation.observation_available:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_UNAVAILABLE,
            False,
            True,
            "request_observation_unavailable",
            "The incoming trade request could not be observed yet.",
        )
    if expected_root_id > 0 and observation.root_frame_id > 0 and observation.root_frame_id != expected_root_id:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_root_changed",
            "The incoming trade request root changed.",
        )
    open_controls = bool(
        observation.offered_items_usable or observation.your_offer_label_usable or observation.trade_partner_usable
    )
    if open_controls:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_open_controls_visible",
            "The incoming trade request also shows open-offer or partner controls.",
        )
    any_request_surface = bool(
        observation.trade_window_usable
        or observation.view_button_usable
        or observation.caption_usable
        or observation.decline_button_usable
    )
    if not any_request_surface:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_ABSENT,
            True,
            False,
            "request_absent",
            "",
        )
    if not observation.trade_window_usable or observation.root_frame_id <= 0:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_root_unavailable",
            "The incoming trade request controls are visible without their current root.",
        )
    expected_name = str(expected_requester_name or "")
    if not expected_name:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_expected_name_unavailable",
            "The expected requester identity is unavailable.",
        )
    expected_caption = f"{expected_name} would like to trade with you."
    if observation.caption_usable and observation.caption_text and observation.caption_text != expected_caption:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_caption_mismatch",
            "The trade request Caption does not use the exact expected requester wording.",
        )
    if not (
        observation.view_button_usable
        and observation.caption_usable
        and observation.decline_button_usable
        and observation.view_frame_id > 0
        and observation.caption_frame_id > 0
        and observation.decline_frame_id > 0
    ):
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_LOADING,
            False,
            True,
            "request_controls_initializing",
            "The incoming trade request controls are still initializing.",
        )
    if not observation.related_valid:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_root_relationship_invalid",
            "The incoming trade request controls are not tied to the current root.",
        )
    if observation.caption_text != expected_caption:
        return TradeFrameClassification(
            TRADE_REQUEST_PHASE_CONTRADICTORY,
            False,
            False,
            "request_caption_mismatch",
            "The trade request Caption does not use the exact expected requester wording.",
        )
    return TradeFrameClassification(
        TRADE_REQUEST_PHASE_PENDING,
        True,
        False,
        "request_pending",
        "",
    )


def classify_window_observation(
    observation: TradeWindowObservation,
    expected_partner_name: str,
    expected_root_id: int = 0,
) -> TradeFrameClassification:
    if not observation.observation_available:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_UNAVAILABLE,
            False,
            True,
            "window_observation_unavailable",
            "The trade window could not be observed yet.",
        )
    window_controls = bool(
        observation.offered_items_usable or observation.your_offer_label_usable or observation.trade_partner_usable
    )
    if not observation.root_usable or observation.root_frame_id <= 0:
        if window_controls or observation.request_view_usable or observation.request_caption_usable:
            return TradeFrameClassification(
                TRADE_WINDOW_PHASE_CONTRADICTORY,
                False,
                False,
                "window_controls_without_root",
                "Trade-window controls are usable without their current root.",
            )
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_ABSENT,
            True,
            False,
            "window_absent",
            "",
        )
    if expected_root_id > 0 and observation.root_frame_id != expected_root_id:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_root_changed",
            "The trade window root changed.",
        )
    if observation.request_view_usable or observation.request_caption_usable or observation.request_decline_usable:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_request_controls_visible",
            "The open trade window still shows incoming request controls.",
        )
    if observation.offered_items_usable and not observation.offered_items_usable_inside_root:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_offered_field_outside_root",
            "OfferedItems2 is outside the current trade window.",
        )
    if observation.trade_partner_usable and not observation.trade_partner_usable_inside_root:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_partner_field_outside_root",
            "TradePartner is outside the current trade window.",
        )
    if observation.your_offer_label_usable and not observation.your_offer_label_usable_inside_root:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_own_offer_field_outside_root",
            "YourOfferLabel is outside the current trade window.",
        )
    expected_name = str(expected_partner_name or "")
    if not expected_name:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_expected_name_unavailable",
            "The expected partner identity is unavailable.",
        )
    offered_phase = ""
    if observation.offered_items_usable and observation.offered_items_text:
        parsed_phase = _offer_status_phase(
            observation.offered_items_text,
            expected_name,
        )
        if parsed_phase is None:
            return TradeFrameClassification(
                TRADE_WINDOW_PHASE_CONTRADICTORY,
                False,
                False,
                "window_offer_status_mismatch",
                "OfferedItems2 does not use the exact expected partner status wording.",
            )
        offered_phase = parsed_phase
    partner_label_matches = bool(
        observation.trade_partner_usable and observation.trade_partner_text == f"{expected_name}'s Offer:"
    )
    if observation.trade_partner_usable and observation.trade_partner_text and not partner_label_matches:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_CONTRADICTORY,
            False,
            False,
            "window_partner_label_mismatch",
            "TradePartner does not use the exact expected submitted-offer label.",
        )
    if observation.offered_items_usable and observation.trade_partner_usable:
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_TRANSITIONAL,
            False,
            True,
            "window_partner_fields_transitioning",
            "Both trade-window partner fields are visible during a phase transition.",
        )
    own_label_ready = bool(observation.your_offer_label_usable and observation.your_offer_label_usable_inside_root)
    if observation.offered_items_usable:
        if not observation.offered_items_text:
            return TradeFrameClassification(
                TRADE_WINDOW_PHASE_LOADING,
                False,
                True,
                "window_offer_status_initializing",
                "The OfferedItems2 status text is still initializing.",
            )
        if not own_label_ready:
            return TradeFrameClassification(
                TRADE_WINDOW_PHASE_LOADING,
                False,
                True,
                "window_own_offer_field_initializing",
                "YourOfferLabel is still initializing inside the current trade window.",
            )
        return TradeFrameClassification(
            offered_phase,
            True,
            False,
            (
                "window_peer_changing"
                if offered_phase == TRADE_WINDOW_PHASE_PEER_CHANGING
                else "window_open_unsubmitted"
            ),
            "",
        )
    if observation.trade_partner_usable:
        if not observation.trade_partner_text:
            return TradeFrameClassification(
                TRADE_WINDOW_PHASE_LOADING,
                False,
                True,
                "window_partner_label_initializing",
                "The TradePartner label is still initializing.",
            )
        if not own_label_ready:
            return TradeFrameClassification(
                TRADE_WINDOW_PHASE_LOADING,
                False,
                True,
                "window_own_offer_field_initializing",
                "YourOfferLabel is still initializing inside the current trade window.",
            )
        return TradeFrameClassification(
            TRADE_WINDOW_PHASE_PEER_SUBMITTED,
            True,
            False,
            "window_peer_submitted",
            "",
        )
    return TradeFrameClassification(
        TRADE_WINDOW_PHASE_LOADING,
        False,
        True,
        "window_partner_field_initializing",
        "The trade window is still initializing its peer offer field.",
    )


def validate_request_observation(
    observation: TradeRequestObservation,
    expected_requester_name: str,
    expected_root_id: int = 0,
) -> tuple[bool, str]:
    classification = classify_request_observation(
        observation,
        expected_requester_name,
        expected_root_id,
    )
    if classification.phase == TRADE_REQUEST_PHASE_PENDING:
        return True, ""
    return False, classification.reason


def validate_window_observation(
    observation: TradeWindowObservation,
    expected_partner_name: str,
    expected_root_id: int = 0,
) -> tuple[bool, str]:
    classification = classify_window_observation(
        observation,
        expected_partner_name,
        expected_root_id,
    )
    if classification.phase in (
        TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
        TRADE_WINDOW_PHASE_PEER_SUBMITTED,
    ):
        return True, ""
    return False, classification.reason


def _validate_window_observation_for_phases(
    observation: TradeWindowObservation,
    expected_partner_name: str,
    expected_root_id: int,
    allowed_phases: tuple[str, ...],
) -> tuple[bool, str]:
    classification = classify_window_observation(
        observation,
        expected_partner_name,
        expected_root_id,
    )
    if classification.phase in allowed_phases:
        return True, ""
    return False, classification.reason


def _request_observation_surface_absent(observation: TradeRequestObservation) -> bool:
    return bool(
        not observation.trade_window_usable
        and not observation.view_button_usable
        and not observation.caption_usable
        and not observation.decline_button_usable
        and not observation.offered_items_usable
        and not observation.your_offer_label_usable
        and not observation.trade_partner_usable
    )


def _window_observation_surface_absent(observation: TradeWindowObservation) -> bool:
    return bool(
        not observation.root_usable
        and not observation.offered_items_usable
        and not observation.your_offer_label_usable
        and not observation.trade_partner_usable
        and not observation.request_view_usable
        and not observation.request_caption_usable
        and not observation.request_decline_usable
    )


def _local_identity_from_snapshot(
    snapshot: TradeLocalSnapshot,
    observed_at_ms: int,
) -> TradeParticipantIdentity | None:
    account = str(snapshot.account_key or "").strip().lower()
    character = str(snapshot.character_name or "").strip()
    if not account or not character or int(snapshot.agent_id) <= 0:
        return None
    return TradeParticipantIdentity(
        slot_id=TRADE_LOCAL_ACCOUNT_SLOT,
        account_key=account,
        character_name=character,
        agent_id=int(snapshot.agent_id),
        map_id=int(snapshot.map_id),
        region=int(snapshot.region),
        district=int(snapshot.district),
        language=int(snapshot.language),
        party_id=int(snapshot.party_id),
        group_id=int(snapshot.group_id),
        isolated=bool(snapshot.isolated),
        map_ready=bool(snapshot.map_ready),
        in_outpost=bool(snapshot.in_outpost),
        live_presence=bool(snapshot.map_ready and snapshot.in_outpost),
        observed_at_ms=int(observed_at_ms),
        ready_guild_hall=bool(snapshot.ready_guild_hall),
    )


def _remote_identity_from_snapshot_with_reason(
    snapshot: TradeRemoteSnapshot,
    *,
    slot_id: str,
    observed_at_ms: int,
    max_age_ms: int,
    live_presence: bool,
) -> tuple[TradeParticipantIdentity | None, str]:
    account = str(snapshot.account_key or "").strip().lower()
    character = str(snapshot.character_name or "").strip()
    if not bool(snapshot.slot_active):
        return None, "The peer account slot is inactive."
    if not bool(snapshot.is_account) or bool(snapshot.is_hero) or bool(snapshot.is_pet) or bool(snapshot.is_npc):
        return None, "The peer shared-memory record is not an active player account."
    if not account:
        return None, "The peer account is missing from the shared-memory identity."
    if not character:
        return None, "The peer character is missing from the shared-memory identity."
    try:
        agent_id = int(snapshot.agent_id)
    except (TypeError, ValueError):
        return None, "The peer agent identity is missing or invalid."
    if agent_id <= 0:
        return None, "The peer agent identity is missing or invalid."
    try:
        map_id = int(snapshot.map_id)
    except (TypeError, ValueError):
        return None, "The peer map identity is missing or invalid."
    if map_id <= 0:
        return None, "The peer map identity is missing or invalid."
    current_tick = snapshot.current_tick
    last_updated = snapshot.last_updated_tick
    if (
        not isinstance(current_tick, int)
        or isinstance(current_tick, bool)
        or current_tick < 0
        or not isinstance(last_updated, int)
        or isinstance(last_updated, bool)
        or not 0 <= last_updated <= _TRADE_UINT32_MASK
    ):
        return None, "The peer publication time is invalid."
    age_ms = ((current_tick & _TRADE_UINT32_MASK) - (last_updated & _TRADE_UINT32_MASK)) & _TRADE_UINT32_MASK
    if age_ms >= _TRADE_UINT32_HALF_RANGE:
        return None, "The peer publication time is invalid or in the future."
    try:
        max_age_value = int(max_age_ms)
    except (TypeError, ValueError):
        return None, "The peer publication freshness limit is invalid."
    if max_age_value < 0:
        return None, "The peer publication freshness limit is invalid."
    if age_ms > max_age_value:
        return None, "The peer shared-memory presence is stale."
    return (
        TradeParticipantIdentity(
            slot_id=str(slot_id),
            account_key=account,
            character_name=character,
            agent_id=agent_id,
            map_id=map_id,
            region=int(snapshot.region),
            district=int(snapshot.district),
            language=int(snapshot.language),
            party_id=int(snapshot.party_id),
            group_id=int(snapshot.group_id),
            isolated=bool(snapshot.isolated),
            map_ready=bool(map_id > 0 and live_presence),
            in_outpost=bool(map_id > 0 and live_presence),
            live_presence=bool(live_presence),
            observed_at_ms=int(observed_at_ms),
        ),
        "",
    )


def _remote_identity_from_snapshot(
    snapshot: TradeRemoteSnapshot,
    *,
    slot_id: str,
    observed_at_ms: int,
    max_age_ms: int,
    live_presence: bool,
) -> TradeParticipantIdentity | None:
    identity, _reason = _remote_identity_from_snapshot_with_reason(
        snapshot,
        slot_id=slot_id,
        observed_at_ms=observed_at_ms,
        max_age_ms=max_age_ms,
        live_presence=live_presence,
    )
    return identity


@dataclass
class _PendingSubmitOperation:
    receipt: TradeQueuedAction
    gold: int
    expected_partner_name: str
    expected_root_id: int
    offered_item_ids: tuple[int, ...]
    live_gate: Callable[[], tuple[bool, str]]
    required_phase: str = ""
    click_queued: bool = False


class LiveTradeActionAdapter:
    """Supported game-thread trade adapter with exact pre-action revalidation."""

    def __init__(self, runtime: TradeLiveActionRuntime) -> None:
        self._runtime = runtime
        self._pending_submit: _PendingSubmitOperation | None = None

    def _now_ms(self) -> int:
        clock = self._runtime.now_ms
        if clock is not None:
            return int(clock())
        return int(time.monotonic() * 1000)

    def observe_request(
        self,
        expected_requester_name: str,
        expected_root_id: int = 0,
    ) -> TradeRequestObservation:
        try:
            observation = self._runtime.observe_request()
        except Exception:
            return TradeRequestObservation(
                trade_window_usable=False,
                view_button_usable=False,
                caption_usable=False,
                caption_text="",
                related_valid=False,
                view_frame_id=0,
                caption_frame_id=0,
                root_frame_id=0,
                decline_button_usable=False,
                decline_frame_id=0,
                offered_items_usable=False,
                your_offer_label_usable=False,
                observation_available=False,
                trade_partner_usable=False,
            )
        return observation

    def observe_trade_window(
        self,
        expected_partner_name: str,
        expected_root_id: int = 0,
    ) -> TradeWindowObservation:
        try:
            observation = self._runtime.observe_trade_window()
        except Exception:
            return TradeWindowObservation(
                root_usable=False,
                root_frame_id=0,
                offered_items_usable=False,
                offered_items_text="",
                offered_items_usable_inside_root=False,
                your_offer_label_usable=False,
                your_offer_label_usable_inside_root=False,
                request_view_usable=False,
                request_caption_usable=False,
                observation_available=False,
                request_decline_usable=False,
                trade_partner_usable=False,
                trade_partner_text="",
                trade_partner_usable_inside_root=False,
                trade_partner_frame_id=0,
            )
        return observation

    def is_item_offered(self, item_id: int) -> bool:
        try:
            return bool(self._runtime.is_item_offered(int(item_id)))
        except Exception:
            return False

    def is_item_offered_in_trade(self, item_id: int) -> bool:
        try:
            return bool(self._runtime.is_item_offered_in_trade(int(item_id)))
        except Exception:
            return False

    def _queue(
        self,
        label: str,
        operation: Callable[[TradeQueuedAction], None],
    ) -> TradeQueuedAction:
        receipt = TradeQueuedAction(label=label)

        def invoke() -> None:
            try:
                operation(receipt)
            except Exception as exc:
                receipt.reason = f"{label} failed: {type(exc).__name__}."
            finally:
                receipt.completed = True

        try:
            self._runtime.enqueue_game_thread(invoke)
        except Exception as exc:
            receipt.completed = True
            receipt.reason = f"{label} could not be queued: {type(exc).__name__}."
        return receipt

    @staticmethod
    def _gate_ok(live_gate: Callable[[], tuple[bool, str]]) -> tuple[bool, str]:
        try:
            allowed, reason = live_gate()
        except Exception as exc:
            return False, f"Live trade gate failed: {type(exc).__name__}."
        return bool(allowed), str(reason or "")

    def queue_open_window(
        self,
        peer_agent_id: int,
        expected_peer_character: str,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction:
        def operation(receipt: TradeQueuedAction) -> None:
            allowed, reason = self._gate_ok(live_gate)
            if not allowed:
                receipt.reason = reason
                return
            if int(peer_agent_id) <= 0:
                receipt.reason = "Peer agent identity is unavailable."
                return
            if not expected_peer_character:
                receipt.reason = "Expected peer character is unavailable."
                return
            try:
                window = self._runtime.observe_trade_window()
            except Exception as exc:
                receipt.reason = f"The trade window could not be observed before the request: {type(exc).__name__}."
                return
            try:
                request = self._runtime.observe_request()
            except Exception as exc:
                receipt.reason = f"The trade request could not be observed before the request: {type(exc).__name__}."
                return
            if not bool(window.observation_available) or not bool(request.observation_available):
                receipt.reason = "Both trade interfaces must be observable before the request is queued."
                return
            if not _window_observation_surface_absent(window) or not _request_observation_surface_absent(request):
                receipt.reason = "A trade window, request, or request/offer control is already visible."
                return
            if self._runtime.verify_open_peer is None:
                receipt.reason = "Fresh exact peer presence cannot be verified at the open cut."
                return
            try:
                peer_ok, peer_reason = self._runtime.verify_open_peer(
                    int(peer_agent_id),
                    str(expected_peer_character),
                )
            except Exception as exc:
                receipt.reason = f"Fresh exact peer verification failed: {type(exc).__name__}."
                return
            if not bool(peer_ok):
                receipt.reason = str(peer_reason or "The captured peer identity is no longer live.")
                return
            receipt.invoked = True
            receipt.success = bool(
                self._runtime.py_trade_call(
                    "open_trade_window",
                    (int(peer_agent_id),),
                )
            )
            if not receipt.success:
                receipt.reason = "The game did not accept the trade-window request."

        return self._queue(TRADE_ACTION_OPEN_WINDOW, operation)

    def queue_view_request(
        self,
        expected_requester_name: str,
        live_gate: Callable[[], tuple[bool, str]],
        *,
        expected_root_id: int = 0,
    ) -> TradeQueuedAction:
        def operation(receipt: TradeQueuedAction) -> None:
            allowed, reason = self._gate_ok(live_gate)
            if not allowed:
                receipt.reason = reason
                return
            observation = self._runtime.observe_request()
            valid, reason = validate_request_observation(
                observation,
                expected_requester_name,
                expected_root_id,
            )
            if not valid:
                receipt.reason = reason
                return
            receipt.invoked = True
            receipt.success = bool(self._runtime.click_frame("ViewButton"))
            if not receipt.success:
                receipt.reason = "The View button was not usable at the queued action cut."

        return self._queue(TRADE_ACTION_VIEW_REQUEST, operation)

    def queue_decline_request(
        self,
        expected_requester_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction:
        def operation(receipt: TradeQueuedAction) -> None:
            allowed, reason = self._gate_ok(live_gate)
            if not allowed:
                receipt.reason = reason
                return
            observation = self._runtime.observe_request()
            valid, reason = validate_request_observation(
                observation,
                expected_requester_name,
                expected_root_id,
            )
            if not valid:
                receipt.reason = reason
                return
            receipt.invoked = True
            receipt.success = bool(self._runtime.click_frame("DeclineButton"))
            if not receipt.success:
                receipt.reason = "The Decline button was not usable at the queued action cut."

        return self._queue(TRADE_ACTION_DECLINE_REQUEST, operation)

    def queue_offer_item(
        self,
        item_id: int,
        quantity: int,
        expected_partner_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
        *,
        required_phase: str = "",
    ) -> TradeQueuedAction:
        def operation(receipt: TradeQueuedAction) -> None:
            allowed, reason = self._gate_ok(live_gate)
            if not allowed:
                receipt.reason = reason
                return
            observation = self._runtime.observe_trade_window()
            allowed_phases = (
                (required_phase,)
                if required_phase
                else (
                    TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                    TRADE_WINDOW_PHASE_PEER_SUBMITTED,
                )
            )
            valid, reason = _validate_window_observation_for_phases(
                observation,
                expected_partner_name,
                expected_root_id,
                allowed_phases,
            )
            if not valid:
                receipt.reason = reason
                return
            if int(item_id) <= 0 or int(quantity) <= 0:
                receipt.reason = "Planned offer stack is invalid."
                return
            if not bool(self._runtime.is_item_eligible(int(item_id))):
                receipt.reason = "The planned outgoing item is no longer eligible."
                return
            receipt.invoked = True
            receipt.success = bool(
                self._runtime.py_trade_call(
                    "offer_item",
                    (int(item_id), int(quantity)),
                )
            )
            if not receipt.success:
                receipt.reason = "The trade window did not accept the offered item."

        return self._queue(TRADE_ACTION_OFFER_ITEM, operation)

    def queue_submit_offer(
        self,
        gold: int,
        expected_partner_name: str,
        expected_root_id: int,
        offered_item_ids: tuple[int, ...],
        live_gate: Callable[[], tuple[bool, str]],
        *,
        required_phase: str = "",
    ) -> TradeQueuedAction:
        receipt = TradeQueuedAction(label=TRADE_ACTION_SUBMIT_OFFER)
        pending = _PendingSubmitOperation(
            receipt=receipt,
            gold=int(gold),
            expected_partner_name=str(expected_partner_name),
            expected_root_id=int(expected_root_id),
            offered_item_ids=tuple(int(item_id) for item_id in offered_item_ids),
            live_gate=live_gate,
            required_phase=str(required_phase or ""),
        )
        self._pending_submit = pending
        if pending.gold <= 0:
            pending.click_queued = True
            self._enqueue_submit_click(pending)
            return receipt

        def set_gold() -> None:
            try:
                valid, reason = self._validate_submit_operation(pending)
                if not valid:
                    receipt.reason = reason
                    return
                receipt.invoked = True
                setter_succeeded = bool(
                    self._runtime.py_trade_call(
                        "submit_offer",
                        (pending.gold,),
                    )
                )
                receipt.gold_setter_completed_at_ms = self._now_ms()
                if not setter_succeeded:
                    receipt.reason = "The game did not accept the offered gold amount."
                    return
                receipt.gold_setter_succeeded = True
            except Exception as exc:
                receipt.reason = f"{TRADE_ACTION_SUBMIT_OFFER} gold setter failed: {type(exc).__name__}."
            finally:
                if not receipt.gold_setter_succeeded:
                    receipt.completed = True

        try:
            self._runtime.enqueue_game_thread(set_gold)
        except Exception as exc:
            receipt.completed = True
            receipt.reason = f"{TRADE_ACTION_SUBMIT_OFFER} gold setter could not be queued: {type(exc).__name__}."
        return receipt

    def _validate_submit_operation(
        self,
        pending: _PendingSubmitOperation,
    ) -> tuple[bool, str]:
        allowed, reason = self._gate_ok(pending.live_gate)
        if not allowed:
            return False, reason
        observation = self._runtime.observe_trade_window()
        allowed_phases = (
            (pending.required_phase,)
            if pending.required_phase
            else (
                TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                TRADE_WINDOW_PHASE_PEER_SUBMITTED,
            )
        )
        valid, reason = _validate_window_observation_for_phases(
            observation,
            pending.expected_partner_name,
            pending.expected_root_id,
            allowed_phases,
        )
        if not valid:
            return False, reason
        for item_id in pending.offered_item_ids:
            if not self._runtime.is_item_offered(int(item_id)):
                return False, "A planned offered item is not present in the PyTrade offer."
        if pending.gold < 0:
            return False, "Planned offered gold is invalid."
        return True, ""

    def _enqueue_submit_click(
        self,
        pending: _PendingSubmitOperation,
    ) -> None:
        receipt = pending.receipt

        def click_submit() -> None:
            try:
                valid, reason = self._validate_submit_operation(pending)
                if not valid:
                    receipt.reason = reason
                    return
                receipt.invoked = True
                receipt.submit_click_requested = True
                receipt.success = bool(self._runtime.click_frame("SubmitOfferButton"))
                if not receipt.success:
                    receipt.reason = "The Submit Offer button was not usable at the queued action cut."
            except Exception as exc:
                receipt.reason = f"{TRADE_ACTION_SUBMIT_OFFER} click failed: {type(exc).__name__}."
            finally:
                receipt.completed = True

        try:
            self._runtime.enqueue_game_thread(click_submit)
        except Exception as exc:
            receipt.completed = True
            receipt.reason = f"{TRADE_ACTION_SUBMIT_OFFER} click could not be queued: {type(exc).__name__}."

    def advance_submit_offer(
        self,
        receipt: TradeQueuedAction,
        now_ms: int,
    ) -> None:
        pending = self._pending_submit
        if (
            pending is None
            or pending.receipt is not receipt
            or pending.click_queued
            or receipt.completed
            or not receipt.gold_setter_succeeded
        ):
            return
        completed_at_ms = int(receipt.gold_setter_completed_at_ms)
        if completed_at_ms <= 0:
            return
        elapsed_ms = int(now_ms) - completed_at_ms
        if elapsed_ms < TRADE_SUBMIT_GOLD_DELAY_MS:
            return
        if elapsed_ms > TRADE_ACTION_RECEIPT_DEADLINE_MS:
            receipt.reason = "The delayed Submit Offer click expired before it could be queued."
            receipt.completed = True
            return
        pending.click_queued = True
        self._enqueue_submit_click(pending)

    def queue_accept_trade(
        self,
        expected_partner_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction:
        def operation(receipt: TradeQueuedAction) -> None:
            allowed, reason = self._gate_ok(live_gate)
            if not allowed:
                receipt.reason = reason
                return
            observation = self._runtime.observe_trade_window()
            valid, reason = _validate_window_observation_for_phases(
                observation,
                expected_partner_name,
                expected_root_id,
                (TRADE_WINDOW_PHASE_PEER_SUBMITTED,),
            )
            if not valid:
                receipt.reason = reason
                return
            click_accept = self._runtime.click_verified_accept
            if click_accept is None:
                receipt.reason = "Verified same-window Accept control is unavailable."
                return
            receipt.invoked = True
            receipt.success = bool(click_accept(expected_root_id))
            if not receipt.success:
                receipt.reason = (
                    "The Accept button did not verify inside the exact trade window at the queued action cut."
                )

        return self._queue(TRADE_ACTION_ACCEPT_TRADE, operation)

    def queue_cancel_verified(
        self,
        expected_partner_name: str,
        expected_root_id: int,
        live_gate: Callable[[], tuple[bool, str]],
    ) -> TradeQueuedAction:
        def operation(receipt: TradeQueuedAction) -> None:
            allowed, reason = self._gate_ok(live_gate)
            if not allowed:
                receipt.reason = reason
                return
            observation = self._runtime.observe_trade_window()
            valid, reason = _validate_window_observation_for_phases(
                observation,
                expected_partner_name,
                expected_root_id,
                (
                    TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                    TRADE_WINDOW_PHASE_PEER_SUBMITTED,
                ),
            )
            if not valid:
                receipt.reason = reason
                return
            click = self._runtime.click_verified_cancel
            if click is None:
                receipt.reason = "Verified same-window Cancel control is unavailable."
                return
            receipt.invoked = True
            receipt.success = bool(click(expected_root_id))
            if not receipt.success:
                receipt.reason = (
                    "The Cancel button did not verify inside the exact trade window at the queued action cut."
                )

        return self._queue(TRADE_ACTION_CANCEL_VERIFIED, operation)


def _request_role_accounts(
    request: TradeBatchRequest,
) -> tuple[str, str, str, str]:
    if request.local_role == TRADE_ROLE_SENDER:
        return (
            request.local_account_key,
            request.local_character_name,
            request.peer_account_key,
            request.peer_character_name,
        )
    return (
        request.peer_account_key,
        request.peer_character_name,
        request.local_account_key,
        request.local_character_name,
    )


def build_batch_plan_payload(request: TradeBatchRequest) -> dict[str, object]:
    if request.local_role not in (TRADE_ROLE_SENDER, TRADE_ROLE_RECEIVER):
        raise TradeProtocolError("Trading role must be sender or receiver.")
    batch = request.batch
    if not batch.items and int(batch.gold_amount) <= 0:
        raise TradeProtocolError("A trade batch requires items or gold.")
    sender_account, sender_character, receiver_account, receiver_character = _request_role_accounts(request)
    rule_item_totals = {
        int(model_id): int(quantity)
        for model_id, quantity in request.rule_item_totals.items()
        if int(model_id) > 0 and int(quantity) > 0
    }
    if not rule_item_totals:
        for stack in batch.items:
            model_id = int(stack.model_id)
            rule_item_totals[model_id] = rule_item_totals.get(model_id, 0) + int(stack.quantity)
    rule_gold_total = max(
        int(batch.gold_amount),
        int(request.rule_gold_total),
    )
    payload: dict[str, object] = {
        "v": 1,
        "run_id": str(request.run_id or ""),
        "session_id": request.session_id,
        "txn_id": request.txn_id,
        "rule_id": batch.rule_id,
        "batch_index": int(batch.batch_index),
        "sender_slot": batch.sender_slot,
        "receiver_slot": batch.receiver_slot,
        "sender_account": sender_account.strip(),
        "sender_character": sender_character.strip(),
        "receiver_account": receiver_account.strip(),
        "receiver_character": receiver_character.strip(),
        "gold_amount": int(batch.gold_amount),
        "gold_direction": str(batch.gold_direction),
        "rule_gold_total": rule_gold_total,
        "rule_batch_count": max(1, int(request.rule_batch_count)),
        "rule_item_totals": [
            {"model_id": model_id, "quantity": quantity} for model_id, quantity in sorted(rule_item_totals.items())
        ],
        "items": [
            {
                "model_id": int(stack.model_id),
                "variant_key": str(stack.variant_key),
                "quantity": int(stack.quantity),
            }
            for stack in batch.items
        ],
    }
    if request.central_run_digest:
        payload.update(
            {
                "central_run_digest": request.central_run_digest,
                "central_run_generation": int(request.central_run_generation),
                "central_pair_index": int(request.central_pair_index),
                "central_pair_id": request.central_pair_id,
            }
        )
    return payload


def _serialize_item_totals(
    totals: Mapping[int, int],
) -> list[dict[str, int]]:
    normalized: dict[int, int] = {}
    for model_id, quantity in totals.items():
        safe_model = int(model_id)
        safe_quantity = int(quantity)
        if safe_model <= 0 or safe_quantity < 0:
            continue
        normalized[safe_model] = normalized.get(safe_model, 0) + safe_quantity
    return [{"model_id": model_id, "quantity": normalized[model_id]} for model_id in sorted(normalized)]


def build_prepare_request_payload(
    request: TradeBatchRequest,
) -> dict[str, object]:
    if not request.prepare_remote_sender:
        raise TradeProtocolError("A remote prepare request must be marked as a prepare request.")
    batch = request.batch
    sender_account, sender_character, receiver_account, receiver_character = _request_role_accounts(request)
    payload: dict[str, object] = {
        "v": 1,
        "message_type": "prepare_request",
        "run_id": str(request.run_id or ""),
        "session_id": request.session_id,
        "txn_id": request.txn_id,
        "rule_id": batch.rule_id,
        "batch_index": 0,
        "sender_slot": batch.sender_slot,
        "receiver_slot": batch.receiver_slot,
        "sender_account": sender_account.strip(),
        "sender_character": sender_character.strip(),
        "receiver_account": receiver_account.strip(),
        "receiver_character": receiver_character.strip(),
        "coordinator_account": request.local_account_key.strip(),
        "coordinator_character": request.local_character_name.strip(),
        "gold_direction": str(batch.gold_direction),
        "rule_gold_total": max(0, int(request.rule_gold_total)),
        "requested_items": _serialize_item_totals(request.rule_item_totals),
        "completed_rule_items": _serialize_item_totals(request.completed_rule_item_totals),
        "gold_already_paid": bool(request.gold_already_paid),
        "expires_in_ms": max(1, int(request.expires_in_ms)),
    }
    if request.central_run_digest:
        payload.update(
            {
                "central_run_digest": request.central_run_digest,
                "central_run_generation": int(request.central_run_generation),
                "central_pair_index": int(request.central_pair_index),
                "central_pair_id": request.central_pair_id,
            }
        )
    return payload


def _expected_batch_items(
    batch: TradePlannedBatch,
) -> dict[tuple[int, str], int]:
    expected: dict[tuple[int, str], int] = {}
    for stack in batch.items:
        key = (int(stack.model_id), str(stack.variant_key))
        expected[key] = expected.get(key, 0) + int(stack.quantity)
    return expected


def parse_rule_item_totals(
    plan_payload: Mapping[str, object],
) -> dict[int, int] | None:
    raw_totals = plan_payload.get("rule_item_totals")
    if not isinstance(raw_totals, list):
        return None
    totals: dict[int, int] = {}
    for raw_entry in raw_totals:
        if not isinstance(raw_entry, Mapping):
            return None
        model_id = raw_entry.get("model_id")
        quantity = raw_entry.get("quantity")
        if (
            not isinstance(model_id, int)
            or isinstance(model_id, bool)
            or model_id <= 0
            or not isinstance(quantity, int)
            or isinstance(quantity, bool)
            or quantity <= 0
        ):
            return None
        totals[model_id] = totals.get(model_id, 0) + quantity
    return totals


def _parse_central_request_fields(
    payload: Mapping[str, object],
) -> tuple[bool, str, str, int, int, str]:
    keys = (
        "central_run_digest",
        "central_run_generation",
        "central_pair_index",
        "central_pair_id",
    )
    present = [key in payload for key in keys]
    if not any(present):
        return True, "", "", 0, -1, ""
    if not all(present):
        return False, "The central trading request fields are incomplete.", "", 0, -1, ""
    digest = str(payload.get("central_run_digest", "") or "").lower()
    generation = payload.get("central_run_generation")
    pair_index = payload.get("central_pair_index")
    pair_id = str(payload.get("central_pair_id", "") or "").lower()
    if (
        len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
        or not isinstance(generation, int)
        or isinstance(generation, bool)
        or generation <= 0
        or not isinstance(pair_index, int)
        or isinstance(pair_index, bool)
        or pair_index < 0
        or len(pair_id) != 16
        or any(character not in "0123456789abcdef" for character in pair_id)
    ):
        return False, "The central trading request fields are malformed.", "", 0, -1, ""
    return True, "", digest, int(generation), int(pair_index), pair_id


def parse_trade_plan_payload(
    plan_payload: Mapping[str, object],
    *,
    session_id: str,
    txn_id: str,
    local_role: str,
    coordinator: bool,
    local_slot: str,
    peer_slot: str,
    local_account_key: str,
    local_character_name: str,
    peer_account_key: str,
    peer_character_name: str,
    expires_in_ms: int,
) -> tuple[TradeBatchRequest | None, str]:
    if local_role not in (TRADE_ROLE_SENDER, TRADE_ROLE_RECEIVER):
        return None, "The local trading role is invalid."
    raw_items = plan_payload.get("items")
    if not isinstance(raw_items, list):
        return None, "The prepared trade item list is malformed."
    totals = parse_rule_item_totals(plan_payload)
    if totals is None:
        return None, "The prepared aggregate trade quantities are malformed."
    gold_direction = str(plan_payload.get("gold_direction", "") or "")
    if gold_direction not in (
        TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER,
        TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER,
    ):
        return None, "The prepared gold direction is invalid."
    gold_amount = _payload_int(plan_payload, "gold_amount", -1)
    rule_gold_total = _payload_int(plan_payload, "rule_gold_total", -1)
    rule_batch_count = _payload_int(plan_payload, "rule_batch_count", -1)
    batch_index = _payload_int(plan_payload, "batch_index", -1)
    if gold_amount < 0 or rule_gold_total < 0 or rule_batch_count < 1 or batch_index < 0:
        return None, "The prepared batch bounds are invalid."
    run_id = str(plan_payload.get("run_id", "") or "")
    if len(run_id) < 16 or len(run_id) > 64 or any(character not in "0123456789abcdef" for character in run_id):
        return None, "The prepared trading run identifier is invalid."
    sender_account = str(plan_payload.get("sender_account", "") or "").strip().lower()
    receiver_account = str(plan_payload.get("receiver_account", "") or "").strip().lower()
    sender_character = str(plan_payload.get("sender_character", "") or "").strip()
    receiver_character = str(plan_payload.get("receiver_character", "") or "").strip()
    if local_role == TRADE_ROLE_SENDER:
        expected_sender_account = local_account_key.strip().lower()
        expected_receiver_account = peer_account_key.strip().lower()
        expected_sender_character = local_character_name.strip()
        expected_receiver_character = peer_character_name.strip()
    else:
        expected_sender_account = peer_account_key.strip().lower()
        expected_receiver_account = local_account_key.strip().lower()
        expected_sender_character = peer_character_name.strip()
        expected_receiver_character = local_character_name.strip()
    if (
        sender_account != expected_sender_account
        or receiver_account != expected_receiver_account
        or sender_character != expected_sender_character
        or receiver_character != expected_receiver_character
    ):
        return None, "The prepared account or character identities do not match the exact roles."
    expected_sender_slot = local_slot if local_role == TRADE_ROLE_SENDER else peer_slot
    expected_receiver_slot = peer_slot if local_role == TRADE_ROLE_SENDER else local_slot
    if (
        str(plan_payload.get("sender_slot", "") or "") != expected_sender_slot
        or str(plan_payload.get("receiver_slot", "") or "") != expected_receiver_slot
    ):
        return None, "The prepared logical participant slots do not match the exact roles."
    offer_stacks: list[TradeOfferStack] = []
    batch_by_model: dict[int, int] = {}
    for raw_item in raw_items:
        if not isinstance(raw_item, Mapping):
            return None, "The prepared trade item entry is malformed."
        model_id = raw_item.get("model_id")
        quantity = raw_item.get("quantity")
        variant_key = str(raw_item.get("variant_key", "") or "")
        if (
            not isinstance(model_id, int)
            or isinstance(model_id, bool)
            or model_id <= 0
            or not isinstance(quantity, int)
            or isinstance(quantity, bool)
            or quantity <= 0
            or not variant_key
        ):
            return None, "The prepared trade item quantity is invalid."
        batch_by_model[model_id] = batch_by_model.get(model_id, 0) + quantity
        offer_stacks.append(
            TradeOfferStack(
                lot_key="",
                item_id=0,
                model_id=model_id,
                variant_key=variant_key,
                quantity=quantity,
                source_location="inventory",
            )
        )
    if any(totals.get(model_id, 0) < quantity for model_id, quantity in batch_by_model.items()):
        return None, "The prepared batch exceeds its aggregate item totals."
    batch = TradePlannedBatch(
        batch_index=batch_index,
        rule_id=str(plan_payload.get("rule_id", "") or ""),
        sender_slot=expected_sender_slot,
        receiver_slot=expected_receiver_slot,
        items=tuple(offer_stacks),
        gold_amount=gold_amount,
        gold_direction=gold_direction,
    )
    central_valid, central_reason, central_digest, central_generation, central_pair_index, central_pair_id = (
        _parse_central_request_fields(plan_payload)
    )
    if not central_valid:
        return None, central_reason
    return (
        TradeBatchRequest(
            session_id=session_id,
            txn_id=txn_id,
            local_role=local_role,
            coordinator=coordinator,
            local_slot=local_slot,
            peer_slot=peer_slot,
            local_account_key=local_account_key,
            local_character_name=local_character_name,
            peer_account_key=peer_account_key,
            peer_character_name=peer_character_name,
            batch=batch,
            expires_in_ms=max(1, int(expires_in_ms)),
            rule_item_totals=totals,
            rule_gold_total=rule_gold_total,
            rule_batch_count=rule_batch_count,
            run_id=run_id,
            central_run_digest=central_digest,
            central_run_generation=central_generation,
            central_pair_index=central_pair_index,
            central_pair_id=central_pair_id,
        ),
        "",
    )


def _payload_int(
    payload: Mapping[str, object],
    key: str,
    default: int = -1,
) -> int:
    value = payload.get(key, default)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    return default


def _serialize_outcome_receipt(receipt: TradeOutcomeReceipt) -> dict[str, object]:
    return {
        "session_id": receipt.session_id,
        "txn_id": receipt.txn_id,
        "batch_index": int(receipt.batch_index),
        "side": receipt.side,
        "account_key": receipt.account_key,
        "character_name": receipt.character_name,
        "plan_digest": receipt.plan_digest,
        "items": [
            {
                "model_id": int(item.model_id),
                "variant_key": str(item.variant_key),
                "signed_quantity": int(item.signed_quantity),
            }
            for item in receipt.items
        ],
        "gold_before": receipt.gold_before,
        "gold_after": receipt.gold_after,
        "observed_at_ms": int(receipt.observed_at_ms),
        "expires_at_ms": int(receipt.expires_at_ms),
    }


def deserialize_outcome_receipt(payload: Mapping[str, object]) -> TradeOutcomeReceipt | None:
    try:
        raw_items = payload.get("items")
        if not isinstance(raw_items, list):
            return None
        items: list[TradeItemDelta] = []
        for raw_item in raw_items:
            if not isinstance(raw_item, Mapping):
                return None
            model_id = raw_item.get("model_id")
            signed_quantity = raw_item.get("signed_quantity")
            if (
                not isinstance(model_id, int)
                or isinstance(model_id, bool)
                or not isinstance(signed_quantity, int)
                or isinstance(signed_quantity, bool)
            ):
                return None
            items.append(
                TradeItemDelta(
                    model_id=model_id,
                    variant_key=str(raw_item.get("variant_key", "") or ""),
                    signed_quantity=signed_quantity,
                )
            )
        gold_before = payload.get("gold_before")
        gold_after = payload.get("gold_after")
        observed_at_ms = payload.get("observed_at_ms")
        expires_at_ms = payload.get("expires_at_ms")
        batch_index = payload.get("batch_index")
        if (
            not isinstance(gold_before, int)
            or isinstance(gold_before, bool)
            or not isinstance(gold_after, int)
            or isinstance(gold_after, bool)
            or not isinstance(observed_at_ms, int)
            or isinstance(observed_at_ms, bool)
            or not isinstance(expires_at_ms, int)
            or isinstance(expires_at_ms, bool)
            or not isinstance(batch_index, int)
            or isinstance(batch_index, bool)
        ):
            return None
        return TradeOutcomeReceipt(
            session_id=str(payload.get("session_id", "") or ""),
            txn_id=str(payload.get("txn_id", "") or ""),
            batch_index=batch_index,
            side=str(payload.get("side", "") or ""),
            account_key=str(payload.get("account_key", "") or ""),
            character_name=str(payload.get("character_name", "") or ""),
            plan_digest=str(payload.get("plan_digest", "") or ""),
            items=tuple(items),
            gold_before=gold_before,
            gold_after=gold_after,
            observed_at_ms=observed_at_ms,
            expires_at_ms=expires_at_ms,
        )
    except Exception:
        return None


def _receipt_from_inventory_states(
    *,
    request: TradeBatchRequest,
    local_role: str,
    pre_state: TradeInventoryState,
    post_state: TradeInventoryState,
    observed_at_ms: int,
    plan_digest: str,
) -> TradeOutcomeReceipt:
    keys = set(pre_state.item_counts) | set(post_state.item_counts)
    deltas: list[TradeItemDelta] = []
    for model_id, variant_key in sorted(keys):
        before = int(pre_state.item_counts.get((model_id, variant_key), 0))
        after = int(post_state.item_counts.get((model_id, variant_key), 0))
        delta = after - before
        if delta != 0:
            deltas.append(
                TradeItemDelta(
                    model_id=int(model_id),
                    variant_key=variant_key,
                    signed_quantity=delta,
                )
            )
    return TradeOutcomeReceipt(
        session_id=request.session_id,
        txn_id=request.txn_id,
        batch_index=int(request.batch.batch_index),
        side=local_role,
        account_key=request.local_account_key,
        character_name=request.local_character_name,
        plan_digest=plan_digest,
        items=tuple(deltas),
        gold_before=int(pre_state.gold),
        gold_after=int(post_state.gold),
        observed_at_ms=int(observed_at_ms),
        expires_at_ms=int(observed_at_ms) + TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS,
    )


class TradeExecutionController:
    """Drive one bounded trade batch through exact gates and receipt checks."""

    def __init__(
        self,
        request: TradeBatchRequest,
        bindings: TradeExecutionBindings,
    ) -> None:
        self.request = request
        self.bindings = bindings
        self.state = TRADE_EXECUTION_IDLE
        self.reason = ""
        self.primary_failure_reason = ""
        self.primary_failure_code = ""
        self.primary_failure_stage = ""
        self.primary_failure_recorded_at_ms = -1
        self.secondary_outcome_reason = ""
        self.local_closure_observed = False
        self.local_closure_observed_at_ms = -1
        self.bilateral_closure_confirmed = False
        self.diagnostic_events: list[TradeDiagnosticEvent] = []
        self._diagnostic_event_keys: set[tuple[object, ...]] = set()
        self.window_root_id = 0
        self.channel: TradeProtocolChannel | None = None
        self.consent_tracker: TradeConsentTracker | None = None
        self.plan_payload: dict[str, object] = {}
        self.plan_digest = ""
        self.action_receipt: TradeQueuedAction | None = None
        self.action_started_at_ms = 0
        self.window_deadline_ms = 0
        self.completion_deadline_ms = 0
        self.outcome_observe_deadline_ms = 0
        self.response_deadline_ms = 0
        self.next_action_at_ms = 0
        self.pre_inventory_state: TradeInventoryState | None = None
        self.local_outcome_receipt: TradeOutcomeReceipt | None = None
        self.peer_outcome_receipt: TradeOutcomeReceipt | None = None
        self.peer_submitted = False
        self.local_submitted = False
        self.commit_started = False
        self.accept_queued = False
        self.local_submit_message_started = False
        self.local_outcome_message_started = False
        self.offer_index = 0
        self.offered_item_ids: list[int] = []
        self.offered_item_quantities: dict[int, int] = {}
        self.staged_offer_item_ids: list[int] = []
        self.staged_offer_quantities: dict[int, int] = {}
        self.staged_offer_model_ids: dict[int, int] = {}
        self.pending_offer_item_id = 0
        self.pending_offer_model_id = 0
        self.pending_offer_quantity = 0
        self.offer_observe_started_at_ms = 0
        self.offer_observe_deadline_ms = 0
        self.offer_flags_observed = False
        self.settlement_window_closed_at_ms = -1
        self.unresolved_marker_written = False
        self.unresolved_marker: TradeUnresolvedMarker | None = None
        self.runtime_quarantined = False
        self.replan_candidate = False
        self.storage_withdrawal_succeeded: bool = False
        self.plan_proposer_local = False
        self.open_target_local: TradeParticipantIdentity | None = None
        self.open_target_peer: TradeParticipantIdentity | None = None
        self.pending_request: TradeRequestIdentity | None = None
        self.cancel_window: TradeWindowIdentity | None = None
        self.cancel_request: TradeRequestIdentity | None = None
        self.cancel_reason = ""
        self.cancel_reason_code = "controller_stopped"
        self.cancel_message_started = False
        self.cancel_stop_delivered = False
        self.cancel_peer_closed = False
        self.cancel_closed_message_started = False
        self.cancel_closed_delivered = False
        self.cancel_action_session_id = ""
        self.cancel_action_txn_id = ""
        self.cancel_action_kind = ""
        self.cancel_notice_deadline_ms = 0
        self.cancel_deadline_ms = 0
        self.shutdown_requested = False
        self.request_phase = ""
        self.request_validation_code = ""
        self.window_phase = ""
        self.window_validation_code = ""
        self.local_window_ready = False
        self.local_window_ready_message_started = False
        self.local_window_ready_delivered = False
        self.peer_window_ready = False
        self.peer_window_ready_received_at_ms = -1
        self.window_peer_submitted_seen = False
        self._initialized = False
        self.terminal_outcome = TRADE_TERMINAL_OUTCOME_PENDING

    @property
    def peer_character_name(self) -> str:
        return self.request.peer_character_name

    @property
    def peer_account_key(self) -> str:
        return self.request.peer_account_key

    @property
    def terminal(self) -> bool:
        return self.state in TRADE_TERMINAL_STATES

    @property
    def storage_withdrawal_required(self) -> bool:
        return self.state == TRADE_EXECUTION_WAIT_STORAGE_WITHDRAWAL

    def _reason_private_values(self) -> tuple[str, ...]:
        return (
            self.request.local_account_key,
            self.request.local_character_name,
            self.request.peer_account_key,
            self.request.peer_character_name,
            self.request.session_id,
            self.request.txn_id,
            self.plan_digest,
        )

    def _safe_reason(
        self,
        reason: object,
        default: str,
        *,
        max_chars: int = 160,
    ) -> str:
        return sanitize_trade_reason(
            reason,
            private_values=self._reason_private_values(),
            default=default,
            max_chars=max_chars,
        )

    def pop_diagnostic_events(self) -> list[TradeDiagnosticEvent]:
        events = list(self.diagnostic_events)
        self.diagnostic_events.clear()
        return events

    def _debug_logging_enabled(self) -> bool:
        enabled = self.bindings.debug_enabled
        if enabled is None:
            return False
        try:
            return bool(enabled())
        except Exception:
            return False

    def _central_run_gate_reason(self, stage: str) -> str:
        gate = self.bindings.central_run_gate
        if gate is None:
            return ""
        try:
            allowed, reason = gate(self.request, str(stage))
        except Exception as exc:
            return f"Central trading run authorization failed: {type(exc).__name__}."
        if bool(allowed):
            return ""
        return self._safe_reason(
            reason,
            "Central trading run authorization is unavailable.",
        )

    def _record_diagnostic_event(
        self,
        event: str,
        stage: str,
        *,
        key: tuple[object, ...] | None = None,
        detail: str = "",
        failure_code: str = "",
        model_id: int = 0,
        planned_quantity: int = 0,
        elapsed_ms: int = -1,
        primary_flag: bool | None = None,
        secondary_flag: bool | None = None,
    ) -> bool:
        if not self._debug_logging_enabled():
            return False
        dedup_key = key or (event, stage, model_id, planned_quantity, primary_flag, secondary_flag)
        if dedup_key in self._diagnostic_event_keys:
            return False
        self._diagnostic_event_keys.add(dedup_key)
        safe_detail = (
            self._safe_reason(
                detail,
                "",
                max_chars=160,
            )
            if detail
            else ""
        )
        safe_code = (
            failure_code
            if failure_code and all(character.isalnum() or character == "_" for character in failure_code)
            else ""
        )
        self.diagnostic_events.append(
            TradeDiagnosticEvent(
                event=str(event or ""),
                stage=str(stage or self.state or ""),
                detail=safe_detail,
                failure_code=safe_code[:40],
                model_id=max(0, int(model_id)),
                planned_quantity=max(0, int(planned_quantity)),
                elapsed_ms=int(elapsed_ms),
                primary_flag=primary_flag,
                secondary_flag=secondary_flag,
            )
        )
        return True

    def _record_primary_failure(
        self,
        reason: object,
        *,
        code: str = "",
        stage: str = "",
    ) -> bool:
        if self.primary_failure_reason:
            return False
        safe_reason = self._safe_reason(
            reason,
            "Trading stopped before the exchange.",
        )
        failure_code = code if code in TRADE_PEER_CANCEL_REASON_LABELS else _peer_cancel_reason_code(safe_reason)
        self.primary_failure_reason = safe_reason
        self.primary_failure_code = failure_code
        self.primary_failure_stage = str(stage or self.state or "trade")
        self.primary_failure_recorded_at_ms = int(self.bindings.now_ms())
        self.reason = safe_reason
        self._record_diagnostic_event(
            "primary_failure",
            self.primary_failure_stage,
            key=("primary_failure",),
            detail=safe_reason,
            failure_code=failure_code,
        )
        return True

    def _record_secondary_outcome(
        self,
        reason: object,
        *,
        stage: str = "",
    ) -> str:
        safe_reason = self._safe_reason(
            reason,
            self.primary_failure_reason or "Trading outcome requires manual review.",
        )
        self.secondary_outcome_reason = safe_reason
        self._record_diagnostic_event(
            "secondary_outcome",
            stage or self.state,
            key=("secondary_outcome", stage or self.state, safe_reason),
            detail=safe_reason,
        )
        return safe_reason

    def _set_state(self, state: str, reason: str = "") -> None:
        self.state = state
        if reason:
            if not (self.primary_failure_reason and state in TRADE_FAILURE_STATES):
                self.reason = reason

    def _record_request_classification(
        self,
        classification: TradeFrameClassification,
    ) -> None:
        self.request_phase = classification.phase
        self.request_validation_code = classification.reason_code
        if classification.reason and not self.primary_failure_reason and not self.cancel_reason and not self.terminal:
            self.reason = classification.reason

    def _record_window_classification(
        self,
        classification: TradeFrameClassification,
    ) -> None:
        self.window_phase = classification.phase
        self.window_validation_code = classification.reason_code
        if classification.phase == TRADE_WINDOW_PHASE_PEER_SUBMITTED:
            self.window_peer_submitted_seen = True
        if classification.reason and not self.primary_failure_reason and not self.cancel_reason and not self.terminal:
            self.reason = classification.reason

    def _observe_request_classification(
        self,
        expected_requester_name: str,
        expected_root_id: int = 0,
    ) -> TradeFrameClassification:
        observation = self.bindings.action_adapter.observe_request(
            expected_requester_name,
            expected_root_id,
        )
        classification = classify_request_observation(
            observation,
            expected_requester_name,
            expected_root_id,
        )
        self._record_request_classification(classification)
        return classification

    def _observe_window_classification(
        self,
        expected_partner_name: str,
        expected_root_id: int = 0,
    ) -> TradeFrameClassification:
        observation = self.bindings.action_adapter.observe_trade_window(
            expected_partner_name,
            expected_root_id,
        )
        classification = classify_window_observation(
            observation,
            expected_partner_name,
            expected_root_id,
        )
        self._record_window_classification(classification)
        return classification

    def _window_ready_channel_active(self, now_ms: int) -> bool:
        channel = self.channel
        if channel is None:
            return False
        manager = self.bindings.protocol_manager
        active_channel = manager.get_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
        )
        claim = manager.claims.get_claim(
            manager.local_account_key,
            int(now_ms),
        )
        return bool(
            active_channel is channel
            and not channel.closed_reason
            and int(now_ms) < int(channel.expires_at_ms)
            and claim is not None
            and claim.owner_id == manager.local_owner_id
            and claim.session_id == self.request.session_id
        )

    def _window_ready_bilateral(self) -> bool:
        return bool(self.local_window_ready and self.local_window_ready_delivered and self.peer_window_ready)

    def _window_ready_active(self, now_ms: int) -> bool:
        return bool(self._window_ready_bilateral() and self._window_ready_channel_active(now_ms))

    def _fail_window_readiness(
        self,
        reason: str,
        now_ms: int,
        *,
        notify_peer: bool = True,
    ) -> None:
        if self.commit_started or self.local_submitted or self.accept_queued:
            self._quarantine(
                "window_readiness",
                reason or "Trade-window readiness changed after offer submission.",
            )
            return
        self._handle_precommit_failure(
            reason,
            now_ms,
            notify_peer=notify_peer,
        )

    def _live_pair(self) -> tuple[bool, str, TradeParticipantIdentity | None, TradeParticipantIdentity | None]:
        now_ms = int(self.bindings.now_ms())
        local_snapshot = self.bindings.get_local_snapshot()
        if local_snapshot is None:
            return False, "Local player identity is unavailable.", None, None
        local_identity = _local_identity_from_snapshot(local_snapshot, now_ms)
        if local_identity is None:
            return False, "Local account, character, or agent identity is unavailable.", None, None
        remote_snapshot: TradeRemoteSnapshot | None
        remote_lookup_reason = ""
        get_remote_snapshot_result = self.bindings.get_remote_snapshot_result
        if get_remote_snapshot_result is not None:
            try:
                remote_lookup = get_remote_snapshot_result(self.request.peer_account_key)
            except Exception:
                return False, "The peer account identity lookup failed.", None, None
            remote_snapshot = remote_lookup.snapshot
            remote_lookup_reason = str(remote_lookup.reason or "").strip()
        else:
            remote_snapshot = self.bindings.get_remote_snapshot(self.request.peer_account_key)
        if remote_snapshot is None:
            return (
                False,
                remote_lookup_reason or TRADE_REMOTE_IDENTITY_UNAVAILABLE_MESSAGE,
                None,
                None,
            )
        peer_identity, peer_identity_reason = _remote_identity_from_snapshot_with_reason(
            remote_snapshot,
            slot_id=self.request.peer_slot or remote_snapshot.account_key,
            observed_at_ms=now_ms,
            max_age_ms=self.bindings.peer_snapshot_max_age_ms,
            live_presence=False,
        )
        if peer_identity is None:
            return (
                False,
                peer_identity_reason or "The peer shared-memory identity is invalid.",
                None,
                None,
            )
        if local_identity.account_key != self.request.local_account_key.strip().lower():
            return False, "Local account does not match the planned participant.", None, None
        if local_identity.character_name != self.request.local_character_name:
            return False, "Local character does not match the planned participant.", None, None
        if peer_identity.account_key != self.request.peer_account_key.strip().lower():
            return False, "Peer account does not match the planned participant.", None, None
        if peer_identity.character_name != self.request.peer_character_name:
            return False, "Peer character does not match the planned participant.", None, None
        try:
            live_peer_ok, live_peer_reason = self.bindings.verify_live_peer(
                peer_identity.account_key,
                peer_identity.character_name,
                peer_identity.agent_id,
            )
        except Exception as exc:
            return False, f"Live peer verification failed: {type(exc).__name__}.", None, None
        if not bool(live_peer_ok):
            return (
                False,
                str(live_peer_reason or "The intended peer is not live in the current local instance."),
                None,
                None,
            )
        peer_identity = replace(
            peer_identity,
            map_ready=True,
            in_outpost=True,
            live_presence=True,
        )
        policy = trade_pair_policy_allows(
            local_identity,
            peer_identity,
            now_ms=now_ms,
            max_age_ms=self.bindings.peer_snapshot_max_age_ms,
        )
        if not policy.allowed:
            return False, policy.reason, local_identity, peer_identity
        return True, "", local_identity, peer_identity

    def _action_live_gate(self) -> tuple[bool, str]:
        if self.terminal:
            return False, self.reason or "Trading session is already terminal."
        if (
            self.shutdown_requested
            or self.cancel_reason
            or self.state
            in (
                TRADE_EXECUTION_CANCEL_WAIT,
                TRADE_EXECUTION_CANCEL_QUEUED,
                TRADE_EXECUTION_CANCEL_VERIFYING,
                TRADE_EXECUTION_CANCEL_HOLD,
            )
        ):
            return False, "Trading is cancelling; no further non-cancel game action may run."
        now_ms = int(self.bindings.now_ms())
        if self.channel is not None and int(now_ms) >= self.channel.expires_at_ms:
            return False, "Trading session expired."
        if self.action_started_at_ms > 0 and int(now_ms) - self.action_started_at_ms > TRADE_ACTION_RECEIPT_DEADLINE_MS:
            return False, "The queued trade action expired before its game-thread action cut."
        central_reason = self._central_run_gate_reason("action")
        if central_reason:
            return False, central_reason
        if self.commit_started:
            ownership_reason = self._exact_commit_ownership_reason(now_ms)
            if ownership_reason:
                return False, ownership_reason
            expected_marker_stage = ""
            if self.state == TRADE_EXECUTION_SUBMIT_QUEUED:
                expected_marker_stage = "submit_precommit"
            elif self.state == TRADE_EXECUTION_ACCEPT_QUEUED:
                expected_marker_stage = "accept_precommit"
            marker_ok, marker_reason = self._verify_current_persisted_marker(expected_marker_stage)
            if not marker_ok:
                return False, marker_reason
        allowed, reason, local, peer = self._live_pair()
        if not allowed or local is None or peer is None:
            return False, reason
        if self.state == TRADE_EXECUTION_VIEW_REQUEST_QUEUED and self.pending_request is not None:
            pending = self.pending_request
            observation = self.bindings.action_adapter.observe_request(
                pending.window.peer_character_name,
                pending.window.root_frame_id,
            )
            valid, observation_reason = validate_request_observation(
                observation,
                pending.window.peer_character_name,
                pending.window.root_frame_id,
            )
            if not valid:
                return False, observation_reason
            if (
                not self._captured_window_matches(pending.window, local, peer)
                or int(observation.view_frame_id) != int(pending.view_frame_id)
                or int(observation.caption_frame_id) != int(pending.caption_frame_id)
                or int(observation.decline_frame_id) != int(pending.decline_frame_id)
            ):
                return False, "The captured incoming trade request controls or identity changed before View."
        if self.state in (
            TRADE_EXECUTION_OFFERING,
            TRADE_EXECUTION_OFFER_QUEUED,
            TRADE_EXECUTION_SUBMITTING,
            TRADE_EXECUTION_SUBMIT_QUEUED,
            TRADE_EXECUTION_WAITING_PEER_SUBMIT,
            TRADE_EXECUTION_ACCEPT_QUEUED,
        ):
            if self.window_root_id <= 0 or not self._window_ready_active(now_ms):
                return False, "Both sides have not confirmed exact trade-window readiness."
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            accept_phase = self.state in (
                TRADE_EXECUTION_WAITING_PEER_SUBMIT,
                TRADE_EXECUTION_ACCEPT_QUEUED,
            )
            receiver_submit_phase = bool(
                self.request.local_role == TRADE_ROLE_RECEIVER
                and self.state
                in (
                    TRADE_EXECUTION_SUBMITTING,
                    TRADE_EXECUTION_SUBMIT_QUEUED,
                )
            )
            allowed_phases = (
                (TRADE_WINDOW_PHASE_PEER_SUBMITTED,)
                if accept_phase or receiver_submit_phase
                else (TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,)
            )
            if classification.phase not in allowed_phases:
                return False, (
                    classification.reason or "The verified trade window is no longer in an allowed action phase."
                )
            if self.window_peer_submitted_seen and classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED:
                return False, "The previously verified peer submitted-offer field changed."
            return True, ""
        return True, ""

    def _terminal_skip(self, state: str, reason: str) -> None:
        if self.terminal_outcome == TRADE_TERMINAL_OUTCOME_PENDING:
            lowered = str(reason or "").lower()
            timeout_reason = any(
                token in lowered
                for token in (
                    "expired",
                    "in time",
                    "timed out",
                    "timeout",
                    "did not return",
                    "did not complete",
                    "did not confirm",
                )
            )
            timeout_state = self.state in (
                TRADE_EXECUTION_WAITING_PREPARED_PLAN,
                TRADE_EXECUTION_COORDINATOR_WAITING_CONSENT,
                TRADE_EXECUTION_COORDINATOR_WAITING_READY,
                TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM,
            )
            safe_precommit_state = bool(
                state in (TRADE_EXECUTION_SKIPPED, TRADE_EXECUTION_BLOCKED)
                and not self.commit_started
                and not self.local_submitted
                and not self.accept_queued
                and self.unresolved_marker is None
                and not self.runtime_quarantined
            )
            bilateral_no_commit = bool(
                safe_precommit_state and bool(self.request.central_run_digest) and self.bilateral_closure_confirmed
            )
            local_no_commit = bool(
                safe_precommit_state
                and not timeout_reason
                and not timeout_state
                and (
                    self.state != TRADE_EXECUTION_WAIT_STORAGE_WITHDRAWAL
                    and self.window_root_id <= 0
                    and self.pending_request is None
                    and (self.action_receipt is None or not self.action_receipt.invoked)
                )
            )
            clean_no_commit = bilateral_no_commit or local_no_commit
            if clean_no_commit and self.request.central_run_digest:
                try:
                    clean_no_commit = bool(
                        self.bindings.read_unresolved_marker() is None and self._verified_closure_surfaces_absent()
                    )
                except Exception:
                    clean_no_commit = False
            self.terminal_outcome = (
                TRADE_TERMINAL_OUTCOME_NO_COMMIT if clean_no_commit else TRADE_TERMINAL_OUTCOME_STOPPED
            )
        if state in TRADE_FAILURE_STATES or self.primary_failure_reason:
            if not self._record_primary_failure(reason, stage=state):
                safe_reason = self._safe_reason(
                    reason,
                    self.primary_failure_reason,
                )
                if safe_reason and safe_reason != self.primary_failure_reason:
                    self._record_secondary_outcome(safe_reason, stage=state)
        self._close_channel(reason)
        self._set_state(state, reason)

    def _handle_precommit_response_timeout(
        self,
        reason: str,
        now_ms: int,
    ) -> None:
        channel_usable = bool(
            self.channel is not None
            and not self.channel.closed_reason
            and not self.channel.has_pending_outgoing_message
            and int(now_ms) < int(self.channel.expires_at_ms)
        )
        marker_clean = False
        if channel_usable and not self.unresolved_marker_written:
            try:
                marker_clean = self.bindings.read_unresolved_marker() is None
            except Exception:
                marker_clean = False
        safe_to_close = bool(
            channel_usable
            and marker_clean
            and not self.commit_started
            and not self.local_submitted
            and not self.accept_queued
            and self.unresolved_marker is None
            and not self.runtime_quarantined
            and self.window_root_id <= 0
            and self.pending_request is None
            and self.action_receipt is None
            and self._verified_closure_surfaces_absent()
        )
        if self.request.central_run_digest and safe_to_close:
            # Use the existing authenticated stop/closure exchange. It becomes
            # no_commit only after both sides confirm closure. Ordinary R1
            # keeps its existing timeout classification.
            self._handle_precommit_failure(
                reason,
                int(now_ms),
                notify_peer=True,
                allow_opened_close=False,
            )
            return
        self._terminal_skip(TRADE_EXECUTION_SKIPPED, reason)

    def _close_channel(self, reason: str) -> None:
        if self.channel is None:
            return
        self.bindings.protocol_manager.close_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
            reason,
        )
        self.channel = None

    def _marker_matches_identity(self, marker: TradeUnresolvedMarker | None) -> bool:
        return bool(
            marker is not None
            and marker.session_id == self.request.session_id
            and marker.txn_id == self.request.txn_id
            and int(marker.batch_index) == int(self.request.batch.batch_index)
            and marker.plan_digest == self.plan_digest
        )

    def _verify_current_persisted_marker(
        self,
        expected_stage: str = "",
    ) -> tuple[bool, str]:
        expected = self.unresolved_marker
        if not self.unresolved_marker_written or expected is None or not self._marker_matches_identity(expected):
            return False, "The verified unresolved-trade marker is not active for this commit."
        if expected_stage and expected.stage != expected_stage:
            return (
                False,
                f"The verified unresolved-trade marker is not at the expected {expected_stage} stage.",
            )
        try:
            readback = self.bindings.read_unresolved_marker()
        except Exception:
            return False, "The unresolved-trade marker could not be read from disk."
        if readback is None:
            return False, "The unresolved-trade marker is missing from disk."
        if readback.stage == "read_failed":
            return False, "The unresolved-trade marker could not be read from disk."
        if readback.stage == "malformed":
            return False, "The unresolved-trade marker on disk is malformed."
        if not self._marker_matches_identity(readback):
            return False, "The unresolved-trade marker on disk belongs to another trade."
        if expected_stage and readback.stage != expected_stage:
            return (
                False,
                f"The unresolved-trade marker on disk is not at the expected {expected_stage} stage.",
            )
        if readback != expected:
            return False, "The unresolved-trade marker on disk changed after it was verified."
        return True, ""

    def _incoming_channel_state_reason(self, now_ms: int) -> str:
        manager = self.bindings.protocol_manager
        channel = self.channel
        request = self.request
        if channel is None:
            return "The exact trading channel is no longer active."
        if manager.local_account_key != request.local_account_key.strip().lower() or not manager.local_owner_id:
            return "The local trading owner identity no longer matches this endpoint."
        active_channel = manager.get_channel(
            request.peer_account_key,
            request.session_id,
            request.txn_id,
        )
        if active_channel is not channel:
            return "The exact trading channel ownership changed."
        if str(channel.session_id or "") != request.session_id or str(channel.txn_id or "") != request.txn_id:
            return "The trading channel session or transaction does not match this endpoint."
        if str(channel.local_account_key or "").strip().lower() != request.local_account_key.strip().lower():
            return "The trading channel local account does not match this endpoint."
        if str(channel.peer_account_key or "").strip().lower() != request.peer_account_key.strip().lower():
            return "The trading channel peer account does not match this endpoint."
        if bool(getattr(channel, "closed_reason", "")):
            return "The trading channel is closed."
        if int(now_ms) >= int(channel.expires_at_ms):
            return "The trading session expired."
        return ""

    def _local_claim_ownership_reason(self, now_ms: int) -> str:
        manager = self.bindings.protocol_manager
        claim = manager.claims.get_claim(
            manager.local_account_key,
            int(now_ms),
        )
        if claim is None:
            return "The exact local trade claim is no longer active."
        if claim.owner_id != manager.local_owner_id:
            return "The local trade claim ownership changed."
        if claim.session_id != self.request.session_id:
            return "The local trade claim belongs to another session."
        if int(now_ms) >= int(claim.expires_at_ms):
            return "The exact local trade claim expired."
        return ""

    @staticmethod
    def _request_role_slots_reason(request: TradeBatchRequest) -> str:
        local_slot = str(request.local_slot or "").strip()
        peer_slot = str(request.peer_slot or "").strip()
        if not local_slot:
            return "The local logical participant slot is missing for the role-bound pair."
        if not peer_slot:
            return "The peer logical participant slot is missing for the role-bound pair."
        if local_slot == peer_slot:
            return "The local and peer logical participant slots are not distinct for the role-bound pair."
        if request.local_role == TRADE_ROLE_SENDER:
            sender_slot = local_slot
            receiver_slot = peer_slot
        elif request.local_role == TRADE_ROLE_RECEIVER:
            sender_slot = peer_slot
            receiver_slot = local_slot
        else:
            return "The local trading role is invalid for the role-bound pair."
        if (
            str(request.batch.sender_slot or "").strip() != sender_slot
            or str(request.batch.receiver_slot or "").strip() != receiver_slot
        ):
            return "The trade batch logical participant slots do not match the role-bound pair."
        return ""

    @staticmethod
    def _central_request_fields(
        request: TradeBatchRequest,
    ) -> tuple[str, int, int, str]:
        return (
            str(request.central_run_digest or ""),
            int(request.central_run_generation),
            int(request.central_pair_index),
            str(request.central_pair_id or ""),
        )

    def _central_fields_match_request(
        self,
        payload: Mapping[str, object],
    ) -> bool:
        valid, _reason, digest, generation, pair_index, pair_id = _parse_central_request_fields(payload)
        if not valid:
            return False
        original = self._central_request_fields(self.request)
        return original == (digest, generation, pair_index, pair_id)

    def _incoming_channel_slot_reason(self, *, bind_unbound_pair: bool) -> str:
        channel = self.channel
        if channel is None:
            return "The exact trading channel is no longer active."
        request_reason = self._request_role_slots_reason(self.request)
        if request_reason:
            return request_reason
        expected_local_slot = str(self.request.local_slot or "").strip()
        expected_peer_slot = str(self.request.peer_slot or "").strip()
        local_slot = str(channel.local_slot or "").strip()
        peer_slot = str(channel.peer_slot or "").strip()
        if not local_slot and not peer_slot:
            if not bind_unbound_pair:
                return "The local and peer logical participant slots are unbound for the role-bound pair."
            channel.local_slot = expected_local_slot
            channel.peer_slot = expected_peer_slot
            return ""
        if not local_slot:
            return "The local logical participant slot is unbound for the role-bound pair."
        if not peer_slot:
            return "The peer logical participant slot is unbound for the role-bound pair."
        if local_slot != expected_local_slot:
            return "The local logical participant slot does not match the role-bound pair."
        if peer_slot != expected_peer_slot:
            return "The peer logical participant slot does not match the role-bound pair."
        return ""

    def _exact_commit_ownership_reason(self, now_ms: int) -> str:
        state_reason = self._incoming_channel_state_reason(now_ms)
        if state_reason:
            return state_reason
        claim_reason = self._local_claim_ownership_reason(now_ms)
        if claim_reason:
            return claim_reason
        return self._incoming_channel_slot_reason(bind_unbound_pair=False)

    def _write_marker_and_verify(self, marker: TradeUnresolvedMarker) -> bool:
        try:
            written = bool(self.bindings.write_unresolved_marker(marker))
        except Exception:
            written = False
        if not written:
            return False
        try:
            readback = self.bindings.read_unresolved_marker()
        except Exception:
            readback = None
        if readback != marker:
            return False
        self.unresolved_marker = marker
        self.unresolved_marker_written = True
        return True

    def _persist_provisional_marker(self, stage: str, reason: str) -> bool:
        now_ms = int(self.bindings.now_ms())
        marker = TradeUnresolvedMarker(
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            batch_index=int(self.request.batch.batch_index),
            plan_digest=self.plan_digest,
            stage=stage,
            reason=reason,
            created_at_ms=now_ms,
        )
        return self._write_marker_and_verify(marker)

    def _mark_unresolved(self, stage: str, reason: str) -> None:
        now_ms = int(self.bindings.now_ms())
        created_at_ms = (
            int(self.unresolved_marker.created_at_ms)
            if self.unresolved_marker is not None and self._marker_matches_identity(self.unresolved_marker)
            else now_ms
        )
        persisted_reason = self.primary_failure_reason or reason
        marker = TradeUnresolvedMarker(
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            batch_index=int(self.request.batch.batch_index),
            plan_digest=self.plan_digest,
            stage=stage,
            reason=persisted_reason,
            created_at_ms=created_at_ms,
        )
        if not self._write_marker_and_verify(marker):
            self.runtime_quarantined = True
        self.runtime_quarantined = True
        self._close_channel(persisted_reason)
        self._set_state(TRADE_EXECUTION_QUARANTINED, persisted_reason)

    def _quarantine(self, stage: str, reason: str) -> None:
        if not self._record_primary_failure(reason, stage=stage):
            safe_reason = self._safe_reason(
                reason,
                self.primary_failure_reason,
            )
            if safe_reason and safe_reason != self.primary_failure_reason:
                self._record_secondary_outcome(safe_reason, stage=stage)
        self._record_diagnostic_event(
            "quarantined",
            stage,
            key=("quarantined", stage),
            detail=self.secondary_outcome_reason or self.primary_failure_reason,
        )
        self._mark_unresolved(stage, reason)

    def _start_action(
        self,
        receipt: TradeQueuedAction,
        next_state: str,
        now_ms: int,
    ) -> None:
        self.action_receipt = receipt
        self.action_started_at_ms = int(now_ms)
        self._set_state(next_state)

    def _start_sender_window(self, now_ms: int) -> None:
        allowed, reason, local, peer = self._live_pair()
        if not allowed or local is None or peer is None:
            self._terminal_skip(TRADE_EXECUTION_SKIPPED, reason or "Peer identity is unavailable.")
            return
        self.open_target_local = local
        self.open_target_peer = peer
        receipt = self.bindings.action_adapter.queue_open_window(
            peer.agent_id,
            self.request.peer_character_name,
            self._open_window_live_gate,
        )
        self._start_action(
            receipt,
            TRADE_EXECUTION_OPEN_WINDOW_QUEUED,
            now_ms,
        )

    @staticmethod
    def _identity_matches(
        current: TradeParticipantIdentity,
        captured: TradeParticipantIdentity,
    ) -> bool:
        return (
            current.slot_id == captured.slot_id
            and current.account_key == captured.account_key
            and current.character_name == captured.character_name
            and int(current.agent_id) == int(captured.agent_id)
            and int(current.map_id) == int(captured.map_id)
            and int(current.region) == int(captured.region)
            and int(current.district) == int(captured.district)
            and int(current.language) == int(captured.language)
            and int(current.party_id) == int(captured.party_id)
            and int(current.group_id) == int(captured.group_id)
            and bool(current.isolated) == bool(captured.isolated)
        )

    def _open_window_live_gate(self) -> tuple[bool, str]:
        if self.terminal or self.state != TRADE_EXECUTION_OPEN_WINDOW_QUEUED:
            return False, "The captured trade-window request is no longer pending."
        now_ms = int(self.bindings.now_ms())
        if self.channel is not None and now_ms >= int(self.channel.expires_at_ms):
            return False, "Trading session expired before the trade window was requested."
        allowed, reason, local, peer = self._live_pair()
        if not allowed or local is None or peer is None:
            return False, reason
        if (
            self.open_target_local is None
            or self.open_target_peer is None
            or not self._identity_matches(local, self.open_target_local)
            or not self._identity_matches(peer, self.open_target_peer)
        ):
            return False, "The fresh peer identity no longer matches the captured open target."
        return True, ""

    def _capture_window_identity(
        self,
        local: TradeParticipantIdentity,
        peer: TradeParticipantIdentity,
        root_frame_id: int | None = None,
    ) -> TradeWindowIdentity:
        return TradeWindowIdentity(
            root_frame_id=int(self.window_root_id if root_frame_id is None else root_frame_id),
            local_account_key=local.account_key,
            local_character_name=local.character_name,
            local_agent_id=int(local.agent_id),
            peer_account_key=peer.account_key,
            peer_character_name=peer.character_name,
            peer_agent_id=int(peer.agent_id),
            map_id=int(local.map_id),
            region=int(local.region),
            district=int(local.district),
            language=int(local.language),
            peer_map_id=int(peer.map_id),
            peer_region=int(peer.region),
            peer_district=int(peer.district),
            peer_language=int(peer.language),
        )

    def _capture_request_identity(
        self,
        observation: TradeRequestObservation,
        local: TradeParticipantIdentity,
        peer: TradeParticipantIdentity,
    ) -> TradeRequestIdentity:
        return TradeRequestIdentity(
            window=self._capture_window_identity(
                local,
                peer,
                observation.root_frame_id,
            ),
            view_frame_id=int(observation.view_frame_id),
            caption_frame_id=int(observation.caption_frame_id),
            decline_frame_id=int(observation.decline_frame_id),
        )

    @staticmethod
    def _captured_window_matches(
        captured: TradeWindowIdentity,
        local: TradeParticipantIdentity,
        peer: TradeParticipantIdentity,
    ) -> bool:
        return bool(
            local.account_key == captured.local_account_key
            and local.character_name == captured.local_character_name
            and int(local.agent_id) == int(captured.local_agent_id)
            and peer.account_key == captured.peer_account_key
            and peer.character_name == captured.peer_character_name
            and int(peer.agent_id) == int(captured.peer_agent_id)
            and int(local.map_id) == int(captured.map_id)
            and int(local.region) == int(captured.region)
            and int(local.district) == int(captured.district)
            and int(local.language) == int(captured.language)
            and int(peer.map_id) == int(captured.peer_map_id)
            and int(peer.region) == int(captured.peer_region)
            and int(peer.district) == int(captured.peer_district)
            and int(peer.language) == int(captured.peer_language)
        )

    def _cancel_live_gate(self) -> tuple[bool, str]:
        if self.terminal or self.state != TRADE_EXECUTION_CANCEL_QUEUED:
            return False, "The exact queued cancellation is no longer active for this transaction."
        if (
            self.cancel_action_session_id != self.request.session_id
            or self.cancel_action_txn_id != self.request.txn_id
            or self.cancel_action_kind not in (TRADE_ACTION_DECLINE_REQUEST, TRADE_ACTION_CANCEL_VERIFIED)
        ):
            return False, "The queued cancellation no longer matches this exact transaction."
        if self.channel is None:
            return False, "The exact trading channel is unavailable for cancellation."
        active_channel = self.bindings.protocol_manager.get_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
        )
        claim = self.bindings.protocol_manager.claims.get_claim(
            self.bindings.protocol_manager.local_account_key,
            int(self.bindings.now_ms()),
        )
        if (
            active_channel is None
            or active_channel is not self.channel
            or bool(active_channel.closed_reason)
            or claim is None
            or claim.owner_id != self.bindings.protocol_manager.local_owner_id
            or claim.session_id != self.request.session_id
        ):
            return False, "The exact trading channel or local claim changed before cancellation."
        captured_request = self.cancel_request
        captured = captured_request.window if captured_request is not None else self.cancel_window
        if captured is None or captured.root_frame_id <= 0:
            return False, "No verified trade window identity was captured for cancellation."
        allowed, reason, local, peer = self._live_pair()
        if not allowed or local is None or peer is None:
            return False, reason
        if not self._captured_window_matches(captured, local, peer):
            return False, "The live participant or map changed after the verified trade window was captured."
        if captured_request is not None:
            observation = self.bindings.action_adapter.observe_request(
                peer.character_name,
                captured.root_frame_id,
            )
            valid, observation_reason = validate_request_observation(
                observation,
                peer.character_name,
                captured.root_frame_id,
            )
            if not valid:
                return False, observation_reason
            if (
                int(observation.view_frame_id) != int(captured_request.view_frame_id)
                or int(observation.caption_frame_id) != int(captured_request.caption_frame_id)
                or int(observation.decline_frame_id) != int(captured_request.decline_frame_id)
            ):
                return False, "The pending trade request controls changed before Decline."
            return True, ""
        observation = self.bindings.action_adapter.observe_trade_window(
            peer.character_name,
            captured.root_frame_id,
        )
        valid, observation_reason = validate_window_observation(
            observation,
            peer.character_name,
            captured.root_frame_id,
        )
        if not valid:
            return False, observation_reason
        return True, ""

    def _begin_actions_after_agreement(self, now_ms: int) -> None:
        if (
            self.request.local_role == TRADE_ROLE_SENDER
            and self.request.requires_storage_withdrawal
            and not self.storage_withdrawal_succeeded
        ):
            self._set_state(
                TRADE_EXECUTION_WAIT_STORAGE_WITHDRAWAL,
                "Waiting for the planned MR storage withdrawal.",
            )
            return
        pre_state = self.bindings.capture_inventory_state()
        if pre_state is None:
            self._terminal_skip(
                TRADE_EXECUTION_SKIPPED,
                "Fresh pre-trade inventory and gold state could not be captured.",
            )
            return
        self.pre_inventory_state = pre_state
        if self.request.local_role == TRADE_ROLE_SENDER:
            self._start_sender_window(now_ms)
        else:
            self.pending_request = None
            self.window_root_id = 0
            self.window_deadline_ms = (
                int(self.channel.expires_at_ms)
                if self.channel is not None
                else now_ms
                + min(
                    int(self.request.expires_in_ms),
                    TRADE_EXECUTION_SESSION_TTL_MS,
                )
            )
            self._set_state(TRADE_EXECUTION_WAITING_REQUEST)

    def start(self) -> bool:
        if self._initialized:
            return not self.terminal
        self._initialized = True
        now_ms = int(self.bindings.now_ms())
        if int(self.request.expires_in_ms) <= 0:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "Trade session expiry must be positive.",
            )
            return False
        if (
            not self.request.prepare_remote_sender
            and not self.request.batch.items
            and int(self.request.batch.gold_amount) <= 0
        ):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "Trade batch has no items or gold.",
            )
            return False
        central_reason = self._central_run_gate_reason("admission")
        if central_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, central_reason)
            return False
        existing_marker = self.bindings.read_unresolved_marker()
        if existing_marker is not None and not (
            self.unresolved_marker_written and self._marker_matches_identity(existing_marker)
        ):
            self._set_state(
                TRADE_EXECUTION_QUARANTINED,
                "An unresolved trading transaction must be reconciled before another trade starts.",
            )
            return False
        allowed, reason, local_identity, peer_identity = self._live_pair()
        if not allowed or local_identity is None or peer_identity is None:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, reason)
            return False

        if self.request.local_role not in (TRADE_ROLE_SENDER, TRADE_ROLE_RECEIVER):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "Local trading role is invalid.",
            )
            return False
        self._record_diagnostic_event(
            "participants_validated",
            TRADE_EXECUTION_IDLE,
            key=("participants_validated",),
            detail="Fresh exact participants, party/group policy, map, and isolation gates passed.",
        )
        try:
            if self.request.coordinator:
                expires_at_ms = now_ms + int(self.request.expires_in_ms)
                self.channel = self.bindings.protocol_manager.open_channel(
                    session_id=self.request.session_id,
                    txn_id=self.request.txn_id,
                    peer_account_key=self.request.peer_account_key,
                    local_slot=self.request.local_slot,
                    peer_slot=self.request.peer_slot,
                    now_ms=now_ms,
                    expires_at_ms=expires_at_ms,
                    claim_local=True,
                )
                if self.request.prepare_remote_sender:
                    prepare_request = build_prepare_request_payload(self.request)
                    self.channel.start_message(
                        TRADE_PROTOCOL_KIND_PLAN,
                        prepare_request,
                        now_ms,
                    )
                    self._set_state(TRADE_EXECUTION_PREPARE_REQUEST_SENDING)
                    self._record_diagnostic_event(
                        "trade_initiated",
                        TRADE_EXECUTION_PREPARE_REQUEST_SENDING,
                        key=("trade_initiated",),
                        detail="Fresh transaction channel opened with exact peer claim.",
                    )
                    return True
                self.plan_payload = build_batch_plan_payload(self.request)
                self.plan_digest = compute_trade_plan_digest(self.plan_payload)
                self.plan_proposer_local = True
                self.consent_tracker = TradeConsentTracker(
                    session_id=self.request.session_id,
                    txn_id=self.request.txn_id,
                    plan_digest=self.plan_digest,
                    local_account_key=self.request.local_account_key,
                    local_character_name=self.request.local_character_name,
                    peer_account_key=self.request.peer_account_key,
                    peer_character_name=self.request.peer_character_name,
                    expires_at_ms=expires_at_ms,
                )
                self.consent_tracker.record_proposal(now_ms)
                proposal = build_trade_plan_proposal(
                    self.plan_payload,
                    session_id=self.request.session_id,
                    txn_id=self.request.txn_id,
                    expires_in_ms=int(self.request.expires_in_ms),
                    coordinator_account=self.request.local_account_key,
                    coordinator_character=self.request.local_character_name,
                )
                self.channel.start_message(
                    TRADE_PROTOCOL_KIND_PLAN,
                    proposal,
                    now_ms,
                )
                self._set_state(TRADE_EXECUTION_COORDINATOR_PLAN_SENDING)
                self._record_diagnostic_event(
                    "trade_initiated",
                    TRADE_EXECUTION_COORDINATOR_PLAN_SENDING,
                    key=("trade_initiated",),
                    detail="Fresh transaction channel opened with exact peer claim.",
                )
            else:
                self._set_state(
                    TRADE_EXECUTION_RESPONDER_WAITING_PLAN,
                    "Waiting for the exact trade plan proposal.",
                )
                self._record_diagnostic_event(
                    "trade_initiated",
                    TRADE_EXECUTION_RESPONDER_WAITING_PLAN,
                    key=("trade_initiated",),
                    detail="Incoming exact transaction channel accepted for local validation.",
                )
        except (TradeProtocolError, ValueError) as exc:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
            return False
        return True

    def _plan_participants_match_request(
        self,
        plan_payload: Mapping[str, object],
    ) -> bool:
        totals = parse_rule_item_totals(plan_payload)
        expected_totals = dict(self.request.rule_item_totals)
        if not expected_totals:
            for stack in self.request.batch.items:
                model_id = int(stack.model_id)
                expected_totals[model_id] = expected_totals.get(model_id, 0) + int(stack.quantity)
        sender_account, sender_character, receiver_account, receiver_character = _request_role_accounts(self.request)
        return (
            totals is not None
            and totals == expected_totals
            and str(plan_payload.get("sender_account", "")).strip() == sender_account.strip()
            and str(plan_payload.get("sender_character", "")).strip() == sender_character.strip()
            and str(plan_payload.get("receiver_account", "")).strip() == receiver_account.strip()
            and str(plan_payload.get("receiver_character", "")).strip() == receiver_character.strip()
            and str(plan_payload.get("session_id", "")) == self.request.session_id
            and str(plan_payload.get("txn_id", "")) == self.request.txn_id
            and str(plan_payload.get("run_id", "")) == str(self.request.run_id or "")
            and _payload_int(plan_payload, "batch_index") == int(self.request.batch.batch_index)
            and str(plan_payload.get("rule_id", "")) == self.request.batch.rule_id
            and _payload_int(plan_payload, "gold_amount") == int(self.request.batch.gold_amount)
            and str(plan_payload.get("gold_direction", "")) == str(self.request.batch.gold_direction)
            and _payload_int(plan_payload, "rule_gold_total")
            == max(int(self.request.batch.gold_amount), int(self.request.rule_gold_total))
            and _payload_int(plan_payload, "rule_batch_count") == max(1, int(self.request.rule_batch_count))
            and self._central_fields_match_request(plan_payload)
        )

    def _send_prepare_rejection(
        self,
        *,
        reason: str,
        now_ms: int,
    ) -> None:
        channel = self.channel or self.bindings.protocol_manager.get_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
        )
        self.channel = channel
        if channel is not None:
            payload = {
                "v": 1,
                "message_type": "prepare_rejected",
                "session_id": self.request.session_id,
                "txn_id": self.request.txn_id,
                "run_id": str(self.request.run_id or ""),
                "rule_id": self.request.batch.rule_id,
                "reason_code": _peer_cancel_reason_code(reason),
                "rejector_account": self.request.local_account_key,
                "rejector_character": self.request.local_character_name,
            }
            try:
                channel.start_message(
                    TRADE_PROTOCOL_KIND_PLAN,
                    payload,
                    now_ms,
                )
                self.reason = reason
                self._set_state(TRADE_EXECUTION_RESPONDER_REJECTION_SENDING)
                return
            except TradeProtocolError:
                pass
        self._terminal_skip(TRADE_EXECUTION_BLOCKED, reason)

    def _begin_prepare_request(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> None:
        payload = message.payload
        if (
            payload.get("v") != 1
            or str(payload.get("message_type", "")) != "prepare_request"
            or str(payload.get("session_id", "")) != self.request.session_id
            or str(payload.get("txn_id", "")) != self.request.txn_id
            or str(payload.get("coordinator_account", "")).strip() != self.request.peer_account_key.strip()
            or str(payload.get("coordinator_character", "")).strip() != self.request.peer_character_name.strip()
            or not self._central_fields_match_request(payload)
        ):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The remote prepare request header does not match the exact session and coordinator.",
            )
            return
        expires_in_ms = payload.get("expires_in_ms")
        if not isinstance(expires_in_ms, int) or isinstance(expires_in_ms, bool) or expires_in_ms <= 0:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The remote prepare request expiry is invalid.",
            )
            return
        expires_at_ms = int(now_ms) + min(
            int(expires_in_ms),
            TRADE_EXECUTION_SESSION_TTL_MS,
        )
        channel = self.bindings.protocol_manager.get_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
        )
        if channel is None:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The prepare request channel is unavailable.",
            )
            return
        self.channel = channel
        channel_state_reason = self._incoming_channel_state_reason(int(now_ms))
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        try:
            lifecycle_reason = str(self.bindings.incoming_lifecycle_block_reason() or "").strip()
        except Exception as exc:
            lifecycle_reason = f"Incoming trading lifecycle could not be verified: {type(exc).__name__}."
        if lifecycle_reason:
            self._send_prepare_rejection(reason=lifecycle_reason, now_ms=now_ms)
            return
        now_ms = int(self.bindings.now_ms())
        if now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The remote prepare request expired before local preparation.")
            return
        channel_state_reason = self._incoming_channel_state_reason(now_ms)
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        ttl_ms = expires_at_ms - now_ms
        claimed, claim_reason = self.bindings.protocol_manager.activate_local_claim(
            self.request.session_id,
            now_ms,
            ttl_ms,
        )
        if not claimed:
            self._send_prepare_rejection(reason=claim_reason, now_ms=now_ms)
            return
        try:
            prepared = self.bindings.prepare_remote_plan(
                payload,
                self.request.local_role,
                self.request.local_slot,
                self.request.peer_slot,
                self.request.session_id,
                self.request.txn_id,
            )
        except Exception as exc:
            prepared = TradePrepareResult(
                False,
                f"Remote sender preparation failed: {type(exc).__name__}.",
            )
        now_ms = int(self.bindings.now_ms())
        if now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The remote prepare request expired during local preparation.")
            return
        channel_state_reason = self._incoming_channel_state_reason(now_ms)
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        claim_reason = self._local_claim_ownership_reason(now_ms)
        if claim_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, claim_reason)
            return
        if not prepared.allowed or prepared.request is None:
            self._send_prepare_rejection(
                reason=prepared.reason or "The remote sender could not prepare an exact batch.",
                now_ms=now_ms,
            )
            return
        prepared_request = prepared.request
        if not prepared_request.batch.items and int(prepared_request.batch.gold_amount) <= 0:
            self._send_prepare_rejection(
                reason="The prepared batch has no items or gold.",
                now_ms=now_ms,
            )
            return
        prepared_slots_reason = self._request_role_slots_reason(prepared_request)
        original_slots_reason = self._request_role_slots_reason(self.request)
        if (
            prepared_request.session_id != self.request.session_id
            or prepared_request.txn_id != self.request.txn_id
            or prepared_request.local_role != TRADE_ROLE_SENDER
            or prepared_request.local_account_key.strip().lower() != self.request.local_account_key.strip().lower()
            or prepared_request.local_character_name.strip() != self.request.local_character_name.strip()
            or prepared_request.peer_account_key.strip().lower() != self.request.peer_account_key.strip().lower()
            or prepared_request.peer_character_name.strip() != self.request.peer_character_name.strip()
            or str(prepared_request.local_slot or "").strip() != str(self.request.local_slot or "").strip()
            or str(prepared_request.peer_slot or "").strip() != str(self.request.peer_slot or "").strip()
            or self._central_request_fields(prepared_request) != self._central_request_fields(self.request)
            or bool(prepared_slots_reason)
            or bool(original_slots_reason)
        ):
            self._send_prepare_rejection(
                reason=(
                    prepared_slots_reason
                    or original_slots_reason
                    or "The prepared batch does not match the exact role-bound participants."
                ),
                now_ms=now_ms,
            )
            return
        self.request = TradeBatchRequest(
            session_id=prepared_request.session_id,
            txn_id=prepared_request.txn_id,
            local_role=TRADE_ROLE_SENDER,
            coordinator=False,
            local_slot=prepared_request.local_slot,
            peer_slot=prepared_request.peer_slot,
            local_account_key=prepared_request.local_account_key,
            local_character_name=prepared_request.local_character_name,
            peer_account_key=prepared_request.peer_account_key,
            peer_character_name=prepared_request.peer_character_name,
            batch=prepared_request.batch,
            expires_in_ms=max(1, expires_at_ms - now_ms),
            requires_storage_withdrawal=bool(prepared_request.requires_storage_withdrawal),
            rule_item_totals=dict(prepared_request.rule_item_totals),
            rule_gold_total=int(prepared_request.rule_gold_total),
            rule_batch_count=max(1, int(prepared_request.rule_batch_count)),
            run_id=str(prepared_request.run_id or ""),
            central_run_digest=str(prepared_request.central_run_digest or ""),
            central_run_generation=int(prepared_request.central_run_generation),
            central_pair_index=int(prepared_request.central_pair_index),
            central_pair_id=str(prepared_request.central_pair_id or ""),
        )
        binding_now_ms = int(self.bindings.now_ms())
        if binding_now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The remote prepare request expired before channel binding.")
            return
        channel_state_reason = self._incoming_channel_state_reason(binding_now_ms)
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        claim_reason = self._local_claim_ownership_reason(binding_now_ms)
        if claim_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, claim_reason)
            return
        slot_reason = self._incoming_channel_slot_reason(bind_unbound_pair=True)
        if slot_reason:
            self._send_prepare_rejection(reason=slot_reason, now_ms=binding_now_ms)
            return
        channel.expires_at_ms = max(int(channel.expires_at_ms), expires_at_ms)
        now_ms = binding_now_ms
        try:
            self.plan_payload = build_batch_plan_payload(self.request)
            self.plan_digest = compute_trade_plan_digest(self.plan_payload)
            self.plan_proposer_local = True
            self.consent_tracker = TradeConsentTracker(
                session_id=self.request.session_id,
                txn_id=self.request.txn_id,
                plan_digest=self.plan_digest,
                local_account_key=self.request.local_account_key,
                local_character_name=self.request.local_character_name,
                peer_account_key=self.request.peer_account_key,
                peer_character_name=self.request.peer_character_name,
                expires_at_ms=expires_at_ms,
            )
            self.consent_tracker.record_proposal(now_ms)
            proposal = build_trade_plan_proposal(
                self.plan_payload,
                session_id=self.request.session_id,
                txn_id=self.request.txn_id,
                expires_in_ms=expires_at_ms - now_ms,
                coordinator_account=self.request.local_account_key,
                coordinator_character=self.request.local_character_name,
            )
            channel.start_message(
                TRADE_PROTOCOL_KIND_PLAN,
                proposal,
                now_ms,
            )
        except (TradeProtocolError, ValueError) as exc:
            self._send_prepare_rejection(reason=str(exc), now_ms=now_ms)
            return
        self._set_state(TRADE_EXECUTION_COORDINATOR_PLAN_SENDING)

    def _begin_coordinator_prepared_plan(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> None:
        payload = message.payload
        if str(payload.get("message_type", "")) == "prepare_rejected":
            reason = _peer_cancel_reason_label(payload.get("reason_code"))
            # Unlike a timeout, an exact authenticated pre-prepare rejection
            # establishes a terminal response from the actual sender.
            if self.request.central_run_digest:
                exact_rejection = (
                    set(payload)
                    == {
                        "v",
                        "message_type",
                        "session_id",
                        "txn_id",
                        "run_id",
                        "rule_id",
                        "reason_code",
                        "rejector_account",
                        "rejector_character",
                    }
                    and payload.get("v") == 1
                    and payload.get("session_id") == self.request.session_id
                    and payload.get("txn_id") == self.request.txn_id
                    and payload.get("run_id") == self.request.run_id
                    and payload.get("rule_id") == self.request.batch.rule_id
                    and payload.get("rejector_account") == self.request.peer_account_key
                    and payload.get("rejector_character") == self.request.peer_character_name
                    and payload.get("reason_code") in TRADE_PEER_CANCEL_REASON_LABELS
                    and not self._incoming_channel_state_reason(int(now_ms))
                    and not self.commit_started
                    and not self.local_submitted
                    and not self.accept_queued
                    and self.unresolved_marker is None
                    and self.window_root_id <= 0
                    and self.pending_request is None
                    and self.action_receipt is None
                )
                if exact_rejection:
                    try:
                        if self.bindings.read_unresolved_marker() is None and self._verified_closure_surfaces_absent():
                            self.terminal_outcome = TRADE_TERMINAL_OUTCOME_NO_COMMIT
                    except Exception:
                        pass
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                reason,
            )
            return
        plan_payload_raw = payload.get("plan")
        if not isinstance(plan_payload_raw, Mapping):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The remote sender returned a proposal without a prepared plan.",
            )
            return
        plan_payload = dict(plan_payload_raw)
        try:
            plan_digest = compute_trade_plan_digest(plan_payload)
        except TradeProtocolError as exc:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
            return
        valid, reason, _digest = verify_trade_plan_proposal(
            payload,
            expected_session_id=self.request.session_id,
            expected_txn_id=self.request.txn_id,
            expected_coordinator_account=self.request.peer_account_key,
            expected_coordinator_character=self.request.peer_character_name,
            expected_plan_digest=plan_digest,
        )
        if not valid:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, reason)
            return
        expires_in_ms = payload.get("expires_in_ms")
        if not isinstance(expires_in_ms, int) or isinstance(expires_in_ms, bool) or expires_in_ms <= 0:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The prepared plan expiry is invalid.",
            )
            return
        if (
            str(plan_payload.get("session_id", "")) != self.request.session_id
            or str(plan_payload.get("txn_id", "")) != self.request.txn_id
        ):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The prepared plan session does not match the prepare request.",
            )
            return
        expires_at_ms = int(now_ms) + min(
            int(expires_in_ms),
            TRADE_EXECUTION_SESSION_TTL_MS,
        )
        ownership_reason = self._exact_commit_ownership_reason(int(now_ms))
        if ownership_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, ownership_reason)
            return
        self.plan_payload = plan_payload
        self.plan_digest = plan_digest
        authorized = self.bindings.authorize_incoming_plan(
            plan_payload,
            TRADE_ROLE_RECEIVER,
            self.request.local_slot,
            self.request.peer_slot,
            None,
        )
        now_ms = int(self.bindings.now_ms())
        if now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The prepared plan expired during local authorization.")
            return
        ownership_reason = self._exact_commit_ownership_reason(now_ms)
        if ownership_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, ownership_reason)
            return
        if not authorized.allowed:
            self._send_responder_rejection(
                reason=authorized.reason or "The receiver rejected the prepared plan.",
                now_ms=now_ms,
            )
            return
        request, parse_reason = parse_trade_plan_payload(
            plan_payload,
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            local_role=TRADE_ROLE_RECEIVER,
            coordinator=True,
            local_slot=self.request.local_slot,
            peer_slot=self.request.peer_slot,
            local_account_key=self.request.local_account_key,
            local_character_name=self.request.local_character_name,
            peer_account_key=self.request.peer_account_key,
            peer_character_name=self.request.peer_character_name,
            expires_in_ms=max(1, expires_at_ms - now_ms),
        )
        if request is None:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, parse_reason)
            return
        if self._central_request_fields(request) != self._central_request_fields(self.request):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The prepared central run identity does not match this exact pair.",
            )
            return
        self.request = request
        now_ms = int(self.bindings.now_ms())
        if now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The prepared plan expired before consent.")
            return
        ownership_reason = self._exact_commit_ownership_reason(now_ms)
        if ownership_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, ownership_reason)
            return
        if self.channel is None:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The prepared-plan channel is unavailable.",
            )
            return
        self.channel.expires_at_ms = max(int(self.channel.expires_at_ms), expires_at_ms)
        self.plan_proposer_local = False
        self.consent_tracker = TradeConsentTracker(
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            plan_digest=self.plan_digest,
            local_account_key=self.request.local_account_key,
            local_character_name=self.request.local_character_name,
            peer_account_key=self.request.peer_account_key,
            peer_character_name=self.request.peer_character_name,
            expires_at_ms=expires_at_ms,
        )
        self.consent_tracker.record_proposal(now_ms)
        consent_payload = self.consent_tracker.build_local_consent(
            accepted=True,
            now_ms=now_ms,
        )
        try:
            self.channel.start_message(
                TRADE_PROTOCOL_KIND_CONSENT,
                consent_payload,
                now_ms,
            )
        except TradeProtocolError as exc:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
            return
        self._set_state(TRADE_EXECUTION_RESPONDER_CONSENT_SENDING)

    def _begin_responder_plan(
        self,
        event: TradeProtocolEvent,
        now_ms: int,
    ) -> None:
        message = event.message
        if message.kind != TRADE_PROTOCOL_KIND_PLAN:
            return
        if str(message.payload.get("message_type", "")) == "prepare_request":
            self._begin_prepare_request(message, now_ms)
            return
        plan_payload_raw = message.payload.get("plan")
        if not isinstance(plan_payload_raw, Mapping):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "Trade plan proposal is missing its plan payload.",
            )
            return
        plan_payload = dict(plan_payload_raw)
        self.plan_payload = plan_payload
        try:
            self.plan_digest = compute_trade_plan_digest(plan_payload)
        except TradeProtocolError as exc:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
            return
        valid, reason, _digest = verify_trade_plan_proposal(
            message.payload,
            expected_session_id=self.request.session_id,
            expected_txn_id=self.request.txn_id,
            expected_coordinator_account=self.request.peer_account_key,
            expected_coordinator_character=self.request.peer_character_name,
            expected_plan_digest=self.plan_digest,
        )
        if not valid:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, reason)
            return
        if not self._plan_participants_match_request(plan_payload):
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The proposed participants or batch do not match this account's exact plan.",
            )
            return
        expires_in_ms = message.payload.get("expires_in_ms")
        if not isinstance(expires_in_ms, int) or isinstance(expires_in_ms, bool) or expires_in_ms <= 0:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "Trade plan expiry is invalid.",
            )
            return
        expires_at_ms = int(now_ms) + min(
            int(expires_in_ms),
            TRADE_EXECUTION_SESSION_TTL_MS,
        )
        if int(now_ms) >= expires_at_ms:
            self._terminal_skip(
                TRADE_EXECUTION_SKIPPED,
                "Trade plan proposal already expired.",
            )
            return
        channel = self.bindings.protocol_manager.get_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
        )
        if channel is None:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                "The proposal channel is unavailable.",
            )
            return
        self.channel = channel
        channel_state_reason = self._incoming_channel_state_reason(int(now_ms))
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        authorized = self.bindings.authorize_incoming_plan(
            plan_payload,
            self.request.local_role,
            self.request.local_slot,
            self.request.peer_slot,
            None,
        )
        now_ms = int(self.bindings.now_ms())
        if now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The trade plan proposal expired during local authorization.")
            return
        channel_state_reason = self._incoming_channel_state_reason(now_ms)
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        if not authorized.allowed:
            self._send_responder_rejection(
                reason=authorized.reason or "Local trade authorization rejected the plan.",
                now_ms=now_ms,
            )
            return
        self.request = TradeBatchRequest(
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            local_role=self.request.local_role,
            coordinator=False,
            local_slot=self.request.local_slot,
            peer_slot=self.request.peer_slot,
            local_account_key=self.request.local_account_key,
            local_character_name=self.request.local_character_name,
            peer_account_key=self.request.peer_account_key,
            peer_character_name=self.request.peer_character_name,
            batch=self.request.batch,
            expires_in_ms=int(expires_in_ms),
            requires_storage_withdrawal=bool(authorized.requires_storage_withdrawal),
            approved_plan_payload=plan_payload,
            rule_item_totals=parse_rule_item_totals(plan_payload) or {},
            rule_gold_total=_payload_int(plan_payload, "rule_gold_total", 0),
            rule_batch_count=max(
                1,
                _payload_int(plan_payload, "rule_batch_count", 1),
            ),
            run_id=str(plan_payload.get("run_id", "") or ""),
            central_run_digest=str(self.request.central_run_digest or ""),
            central_run_generation=int(self.request.central_run_generation),
            central_pair_index=int(self.request.central_pair_index),
            central_pair_id=str(self.request.central_pair_id or ""),
        )
        ttl_ms = expires_at_ms - now_ms
        claimed, claim_reason = self.bindings.protocol_manager.activate_local_claim(
            self.request.session_id,
            now_ms,
            ttl_ms,
        )
        if not claimed:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, claim_reason)
            return
        now_ms = int(self.bindings.now_ms())
        if now_ms >= expires_at_ms:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, "The trade plan proposal expired before channel binding.")
            return
        channel_state_reason = self._incoming_channel_state_reason(now_ms)
        if channel_state_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, channel_state_reason)
            return
        claim_reason = self._local_claim_ownership_reason(now_ms)
        if claim_reason:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, claim_reason)
            return
        slot_reason = self._incoming_channel_slot_reason(bind_unbound_pair=True)
        if slot_reason:
            self._send_responder_rejection(reason=slot_reason, now_ms=now_ms)
            return
        channel.expires_at_ms = max(channel.expires_at_ms, expires_at_ms)
        self.consent_tracker = TradeConsentTracker(
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            plan_digest=self.plan_digest,
            local_account_key=self.request.local_account_key,
            local_character_name=self.request.local_character_name,
            peer_account_key=self.request.peer_account_key,
            peer_character_name=self.request.peer_character_name,
            expires_at_ms=expires_at_ms,
        )
        self.consent_tracker.record_proposal(now_ms)
        consent_payload = self.consent_tracker.build_local_consent(
            accepted=True,
            now_ms=now_ms,
        )
        try:
            channel.start_message(
                TRADE_PROTOCOL_KIND_CONSENT,
                consent_payload,
                now_ms,
            )
        except TradeProtocolError as exc:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
            return
        self._set_state(TRADE_EXECUTION_RESPONDER_CONSENT_SENDING)

    def _send_responder_rejection(self, *, reason: str, now_ms: int) -> None:
        channel = self.bindings.protocol_manager.get_channel(
            self.peer_account_key,
            self.request.session_id,
            self.request.txn_id,
        )
        self.channel = channel
        if channel is not None:
            try:
                payload = build_trade_consent_payload(
                    session_id=self.request.session_id,
                    txn_id=self.request.txn_id,
                    plan_digest=self.plan_digest or ("0" * 64),
                    accepted=False,
                    responder_account=self.request.local_account_key,
                    responder_character=self.request.local_character_name,
                    coordinator_account=self.request.peer_account_key,
                    coordinator_character=self.request.peer_character_name,
                    reason=reason,
                )
                channel.start_message(
                    TRADE_PROTOCOL_KIND_CONSENT,
                    payload,
                    now_ms,
                )
                self.reason = reason
                self._set_state(TRADE_EXECUTION_RESPONDER_REJECTION_SENDING)
                return
            except TradeProtocolError:
                pass
        self._terminal_skip(TRADE_EXECUTION_BLOCKED, reason)

    def handle_protocol_event(self, event: TradeProtocolEvent) -> None:
        if self.terminal:
            return
        if (
            event.peer_account_key != self.peer_account_key
            or event.session_id != self.request.session_id
            or event.txn_id != self.request.txn_id
        ):
            return
        now_ms = int(self.bindings.now_ms())
        message = event.message
        if (
            message.kind == TRADE_PROTOCOL_KIND_PLAN
            and self.request.coordinator
            and self.state == TRADE_EXECUTION_WAITING_PREPARED_PLAN
        ):
            self._begin_coordinator_prepared_plan(message, now_ms)
            return
        if (
            message.kind == TRADE_PROTOCOL_KIND_PLAN
            and not self.request.coordinator
            and self.state == TRADE_EXECUTION_RESPONDER_WAITING_PLAN
        ):
            self._begin_responder_plan(event, now_ms)
            return
        if message.kind == TRADE_PROTOCOL_KIND_CONSENT:
            self._handle_consent_message(message, now_ms)
            return
        if message.kind == TRADE_PROTOCOL_KIND_RECEIPT:
            self._handle_receipt_message(message, now_ms)
            return
        if message.kind == TRADE_PROTOCOL_KIND_CANCEL:
            self._handle_peer_cancel(message, now_ms)

    def _handle_consent_message(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> None:
        if self.consent_tracker is None or self.channel is None:
            return
        accepted_peer, reason = self.consent_tracker.receive_peer_consent(
            message.payload,
            now_ms=now_ms,
        )
        if not accepted_peer:
            self._terminal_skip(
                TRADE_EXECUTION_BLOCKED,
                reason or "The peer did not consent to the exact trade plan.",
            )
            return
        allowed, live_reason, _local, _peer = self._live_pair()
        if not allowed:
            self._terminal_skip(TRADE_EXECUTION_BLOCKED, live_reason)
            return

        if self.plan_proposer_local and self.state == TRADE_EXECUTION_COORDINATOR_WAITING_CONSENT:
            confirmation = self.consent_tracker.build_local_consent(
                accepted=True,
                now_ms=now_ms,
            )
            try:
                self.channel.start_message(
                    TRADE_PROTOCOL_KIND_CONSENT,
                    confirmation,
                    now_ms,
                )
            except TradeProtocolError as exc:
                self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
                return
            self._set_state(TRADE_EXECUTION_COORDINATOR_CONFIRM_SENDING)
            return

        if not self.plan_proposer_local and self.state == TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM:
            if not self.consent_tracker.is_agreed(now_ms):
                self._terminal_skip(
                    TRADE_EXECUTION_BLOCKED,
                    "Exact bilateral trade consent is incomplete.",
                )
                return
            ready_payload = {
                "type": "ready",
                "session_id": self.request.session_id,
                "txn_id": self.request.txn_id,
                "plan_digest": self.plan_digest,
                "role": self.request.local_role,
                "account_key": self.request.local_account_key,
                "character_name": self.request.local_character_name,
            }
            try:
                self.channel.start_message(
                    TRADE_PROTOCOL_KIND_RECEIPT,
                    ready_payload,
                    now_ms,
                )
            except TradeProtocolError as exc:
                self._terminal_skip(TRADE_EXECUTION_BLOCKED, str(exc))
                return
            self._set_state(TRADE_EXECUTION_RESPONDER_READY_SENDING)

    def _window_ready_receipt_payload(self) -> dict[str, object]:
        return {
            "v": 1,
            "type": TRADE_WINDOW_READY_RECEIPT_TYPE,
            "session_id": self.request.session_id,
            "txn_id": self.request.txn_id,
            "plan_digest": self.plan_digest,
            "batch_index": int(self.request.batch.batch_index),
            "role": self.request.local_role,
            "account_key": self.request.local_account_key,
            "character_name": self.request.local_character_name,
        }

    def _start_window_ready_receipt(
        self,
        now_ms: int,
        expected_root_id: int,
    ) -> None:
        if self.local_window_ready_message_started or self.local_window_ready:
            return
        channel = self.channel
        if (
            channel is None
            or bool(channel.closed_reason)
            or channel.has_pending_outgoing_message
            or not self._window_ready_channel_active(now_ms)
        ):
            self._fail_window_readiness(
                "Trade-window readiness could not use the exact active trading channel.",
                now_ms,
            )
            return
        classification = self._observe_window_classification(
            self.request.peer_character_name,
            expected_root_id,
        )
        if classification.phase not in (
            TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
            TRADE_WINDOW_PHASE_PEER_SUBMITTED,
        ):
            self._fail_window_readiness(
                classification.reason or "The opened trade window is not in a verified ready phase.",
                now_ms,
            )
            return
        if self.window_peer_submitted_seen and classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED:
            self._fail_window_readiness(
                "The peer's submitted-offer field changed before window readiness completed.",
                now_ms,
            )
            return
        allowed, reason, _local, _peer = self._live_pair()
        if not allowed:
            self._fail_window_readiness(reason, now_ms)
            return
        try:
            channel.start_message(
                TRADE_PROTOCOL_KIND_RECEIPT,
                self._window_ready_receipt_payload(),
                now_ms,
            )
        except TradeProtocolError as exc:
            self._fail_window_readiness(str(exc), now_ms)
            return
        self.local_window_ready = True
        self.local_window_ready_message_started = True
        self._record_diagnostic_event(
            "window_ready_sent",
            TRADE_EXECUTION_WINDOW_READY_SENDING,
            key=("window_ready_sent",),
            detail="Local exact same-root window and partner were verified before readiness.",
        )
        self._set_state(
            TRADE_EXECUTION_WINDOW_READY_SENDING,
            "Sending this account's exact trade-window readiness receipt.",
        )

    def _promote_window_ready_if_bilateral(self, now_ms: int) -> bool:
        if not self._window_ready_bilateral():
            return False
        if self.window_deadline_ms > 0 and int(now_ms) > self.window_deadline_ms:
            self._fail_window_readiness(
                "Both sides did not confirm trade-window readiness before the deadline.",
                now_ms,
            )
            return False
        if not self._window_ready_channel_active(now_ms):
            self._fail_window_readiness(
                "The exact trading channel or local claim ended before window readiness completed.",
                now_ms,
            )
            return False
        allowed, reason, _local, _peer = self._live_pair()
        if not allowed:
            self._fail_window_readiness(reason, now_ms)
            return False
        classification = self._observe_window_classification(
            self.request.peer_character_name,
            self.window_root_id,
        )
        if classification.phase not in (
            TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
            TRADE_WINDOW_PHASE_PEER_SUBMITTED,
        ):
            self._fail_window_readiness(
                classification.reason or "The verified trade window changed before both sides became ready.",
                now_ms,
            )
            return False
        if self.window_peer_submitted_seen and classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED:
            self._fail_window_readiness(
                "The peer's submitted-offer field changed before bilateral readiness completed.",
                now_ms,
            )
            return False
        self.next_action_at_ms = int(now_ms) + (
            TRADE_ACCEPT_DELAY_MS if self.request.local_role == TRADE_ROLE_RECEIVER else TRADE_SUBMIT_DELAY_MS
        )
        self._record_diagnostic_event(
            "window_ready_bilateral",
            TRADE_EXECUTION_WINDOW_READY,
            key=("window_ready_bilateral",),
            detail="Both authenticated readiness receipts and fresh local pair validation passed.",
        )
        self._set_state(
            TRADE_EXECUTION_WINDOW_READY,
            "Both sides confirmed their exact opened trade windows.",
        )
        return True

    def _window_ready_identifiers_match(
        self,
        payload: Mapping[str, object],
    ) -> bool:
        expected_peer_role = TRADE_ROLE_RECEIVER if self.request.local_role == TRADE_ROLE_SENDER else TRADE_ROLE_SENDER
        version = payload.get("v")
        batch_index = payload.get("batch_index")
        role = payload.get("role")
        account_key = payload.get("account_key")
        character_name = payload.get("character_name")
        session_id = payload.get("session_id")
        txn_id = payload.get("txn_id")
        plan_digest = payload.get("plan_digest")
        return bool(
            set(payload.keys()) == TRADE_WINDOW_READY_RECEIPT_KEYS
            and isinstance(version, int)
            and not isinstance(version, bool)
            and version == 1
            and str(payload.get("type", "")) == TRADE_WINDOW_READY_RECEIPT_TYPE
            and isinstance(session_id, str)
            and session_id == self.request.session_id
            and isinstance(txn_id, str)
            and txn_id == self.request.txn_id
            and isinstance(plan_digest, str)
            and plan_digest == self.plan_digest
            and isinstance(batch_index, int)
            and not isinstance(batch_index, bool)
            and batch_index == int(self.request.batch.batch_index)
            and isinstance(role, str)
            and role == expected_peer_role
            and isinstance(account_key, str)
            and account_key.strip().lower() == self.request.peer_account_key.strip().lower()
            and isinstance(character_name, str)
            and character_name == self.request.peer_character_name
        )

    def _validate_window_ready_receipt(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> tuple[bool, str]:
        payload = message.payload
        if not self._window_ready_identifiers_match(payload):
            return False, "The peer trade-window readiness receipt did not match the exact transaction."
        if self.consent_tracker is None or not self.consent_tracker.is_agreed(now_ms):
            return False, "Trade-window readiness arrived without exact bilateral plan consent."
        channel = self.channel
        if channel is None or not self._window_ready_channel_active(now_ms):
            return False, "The exact trading channel or local claim is not active for window readiness."
        try:
            received_at_ms = int(message.received_at_ms)
        except (TypeError, ValueError):
            return False, "The peer trade-window readiness receipt timestamp is malformed."
        if (
            received_at_ms <= 0
            or received_at_ms < int(channel.created_at_ms)
            or received_at_ms > int(now_ms)
            or int(now_ms) - received_at_ms > TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
        ):
            return False, "The peer trade-window readiness receipt is stale."
        allowed, reason, _local, _peer = self._live_pair()
        if not allowed:
            return False, reason or "The fresh live trade pair is unavailable."
        return True, ""

    def _handle_window_ready_message(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> None:
        if self.peer_window_ready and self._window_ready_identifiers_match(message.payload):
            return
        valid, reason = self._validate_window_ready_receipt(message, now_ms)
        if not valid:
            self.peer_window_ready = False
            self.peer_window_ready_received_at_ms = -1
            self._fail_window_readiness(
                reason or "The peer trade-window readiness receipt was not accepted.",
                now_ms,
            )
            return
        allowed_states = (
            TRADE_EXECUTION_COORDINATOR_CONFIRM_SENDING,
            TRADE_EXECUTION_COORDINATOR_WAITING_READY,
            TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM,
            TRADE_EXECUTION_RESPONDER_READY_SENDING,
            TRADE_EXECUTION_AGREED_START_ACTIONS,
            TRADE_EXECUTION_OPEN_WINDOW_QUEUED,
            TRADE_EXECUTION_WAITING_REQUEST,
            TRADE_EXECUTION_REQUEST_PENDING,
            TRADE_EXECUTION_VIEW_REQUEST_QUEUED,
            TRADE_EXECUTION_WAITING_TRADE_WINDOW,
            TRADE_EXECUTION_WINDOW_READY_SENDING,
            TRADE_EXECUTION_WAITING_PEER_WINDOW_READY,
        )
        if self.state not in allowed_states or self.commit_started:
            self._fail_window_readiness(
                "A trade-window readiness receipt arrived outside the pre-commit open phase.",
                now_ms,
            )
            return
        self.peer_window_ready = True
        self.peer_window_ready_received_at_ms = int(message.received_at_ms)
        self._record_diagnostic_event(
            "window_ready_receipt",
            self.state,
            key=("window_ready_receipt",),
            detail="Authenticated peer trade-window readiness receipt accepted.",
        )
        if self.state == TRADE_EXECUTION_WAITING_PEER_WINDOW_READY and self.local_window_ready_delivered:
            self._promote_window_ready_if_bilateral(now_ms)

    def _handle_receipt_message(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> None:
        payload = message.payload
        message_type = str(payload.get("type", "") or "")
        if message_type == TRADE_WINDOW_READY_RECEIPT_TYPE:
            self._handle_window_ready_message(message, now_ms)
            return
        if str(payload.get("session_id", "")) != self.request.session_id:
            return
        if str(payload.get("txn_id", "")) != self.request.txn_id:
            return
        if str(payload.get("plan_digest", "")) != self.plan_digest:
            return
        if message_type == "ready":
            if (
                self.plan_proposer_local
                and self.state == TRADE_EXECUTION_COORDINATOR_WAITING_READY
                and self.consent_tracker is not None
                and self.consent_tracker.is_agreed(now_ms)
                and str(payload.get("role", "")) != self.request.local_role
                and str(payload.get("account_key", "")).strip() == self.request.peer_account_key
                and str(payload.get("character_name", "")).strip() == self.request.peer_character_name
            ):
                allowed, reason, _local, _peer = self._live_pair()
                if not allowed:
                    self._terminal_skip(TRADE_EXECUTION_BLOCKED, reason)
                    return
                self._set_state(TRADE_EXECUTION_AGREED_START_ACTIONS)
            return
        if message_type == "offer_submitted":
            expected_peer_role = (
                TRADE_ROLE_RECEIVER if self.request.local_role == TRADE_ROLE_SENDER else TRADE_ROLE_SENDER
            )
            invalid_reason = ""
            if (
                str(payload.get("role", "")) != expected_peer_role
                or _payload_int(payload, "batch_index") != int(self.request.batch.batch_index)
                or str(payload.get("account_key", "")).strip().lower() != self.request.peer_account_key.strip().lower()
                or str(payload.get("character_name", "")).strip() != self.request.peer_character_name
            ):
                invalid_reason = "Offer-submission receipt identifiers did not match this exact transaction."
            channel = self.channel
            if not invalid_reason and (channel is None or not self._window_ready_channel_active(now_ms)):
                invalid_reason = "Offer-submission receipt arrived without the exact active trading channel and claim."
            if not invalid_reason and channel is not None:
                try:
                    received_at_ms = int(message.received_at_ms)
                except (TypeError, ValueError):
                    received_at_ms = 0
                if (
                    received_at_ms <= 0
                    or received_at_ms < int(channel.created_at_ms)
                    or received_at_ms > int(now_ms)
                    or int(now_ms) - received_at_ms > TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                ):
                    invalid_reason = "Offer-submission receipt is stale or has an invalid receipt time."
            if invalid_reason:
                if self.commit_started or self.local_submitted or self.accept_queued:
                    self._quarantine("offer_submitted_receipt", invalid_reason)
                else:
                    self._handle_precommit_failure(
                        invalid_reason,
                        now_ms,
                        notify_peer=False,
                    )
                return
            first_peer_submitted = not self.peer_submitted
            self.peer_submitted = True
            if first_peer_submitted:
                self._record_diagnostic_event(
                    "peer_offer_submitted_receipt",
                    self.state,
                    key=("peer_offer_submitted_receipt",),
                    detail="Authenticated peer offer-submission receipt accepted for this transaction.",
                )
            return
        if message_type == "outcome_receipt":
            raw_receipt = payload.get("receipt")
            if not isinstance(raw_receipt, Mapping):
                return
            receipt = deserialize_outcome_receipt(raw_receipt)
            if receipt is None:
                return
            if (
                receipt.session_id != self.request.session_id
                or receipt.txn_id != self.request.txn_id
                or receipt.batch_index != int(self.request.batch.batch_index)
                or receipt.plan_digest != self.plan_digest
                or receipt.account_key != self.request.peer_account_key
                or receipt.character_name != self.request.peer_character_name
            ):
                return
            expected_peer_side = (
                TRADE_ROLE_RECEIVER if self.request.local_role == TRADE_ROLE_SENDER else TRADE_ROLE_SENDER
            )
            if receipt.side != expected_peer_side:
                self._quarantine(
                    TRADE_EXECUTION_WAITING_PEER_OUTCOME,
                    "Peer outcome receipt declared the wrong side.",
                )
                return
            self.peer_outcome_receipt = receipt
            return
        if message_type == "cancel":
            self.cancel("The peer cancelled the trading session.")

    def _handle_peer_cancel(
        self,
        message: TradeProtocolMessage,
        now_ms: int,
    ) -> None:
        payload = message.payload
        phase = payload.get("phase")
        closed_value = payload.get("closed")
        expected_peer_role = TRADE_ROLE_RECEIVER if self.request.local_role == TRADE_ROLE_SENDER else TRADE_ROLE_SENDER
        if (
            str(payload.get("type", "")) != "cancel"
            or phase not in ("stop", "closed")
            or not isinstance(closed_value, bool)
            or bool(closed_value) != (phase == "closed")
            or str(payload.get("session_id", "")) != self.request.session_id
            or str(payload.get("txn_id", "")) != self.request.txn_id
            or str(payload.get("plan_digest", "")) != self.plan_digest
            or str(payload.get("role", "")) != expected_peer_role
            or str(payload.get("account_key", "")).strip().lower() != self.request.peer_account_key.strip().lower()
            or str(payload.get("character_name", "")) != self.request.peer_character_name
        ):
            return
        raw_code = payload.get("reason_code")
        reason_code = "controller_stopped"
        if isinstance(raw_code, str) and len(raw_code) <= 40 and raw_code in TRADE_PEER_CANCEL_REASON_LABELS:
            reason_code = raw_code
        reason = TRADE_PEER_CANCEL_REASON_LABELS[reason_code]
        if self.commit_started or self.local_submitted or self.accept_queued:
            self._record_primary_failure(
                reason,
                code=reason_code,
                stage="peer_cancel_after_commit",
            )
            self._quarantine(
                "peer_cancel_after_commit",
                "The peer cancelled after a local offer was submitted; reconcile manually.",
            )
            return
        self._record_primary_failure(
            reason,
            code=reason_code,
            stage="peer_cancel",
        )
        if phase == "closed":
            self.cancel_peer_closed = True
        if self.channel is not None and (
            bool(self.channel.closed_reason) or int(now_ms) >= int(self.channel.expires_at_ms)
        ):
            if self.state == TRADE_EXECUTION_CANCEL_HOLD:
                self._refresh_cancel_claim(int(now_ms))
            else:
                self._hold_expired_precommit(int(now_ms))
            return
        if self.state in (
            TRADE_EXECUTION_CANCEL_WAIT,
            TRADE_EXECUTION_CANCEL_QUEUED,
            TRADE_EXECUTION_CANCEL_VERIFYING,
            TRADE_EXECUTION_CANCEL_HOLD,
        ):
            if not self.cancel_reason:
                self._set_cancel_reason(reason, code=reason_code)
            if self.state != TRADE_EXECUTION_CANCEL_HOLD:
                self._advance_cancel_closure(now_ms)
            return
        self._set_cancel_reason(reason, code=reason_code)
        self.cancel_message_started = True
        self.cancel_stop_delivered = True
        self._handle_precommit_failure(
            reason,
            now_ms,
            notify_peer=False,
        )

    def _offer_candidate_for_stack(
        self,
        stack: TradeOfferStack,
    ) -> TradeOfferCandidate | None:
        candidates = self.bindings.get_offer_candidates()
        for candidate in candidates:
            if not candidate.eligible or candidate.quantity <= 0:
                continue
            if int(candidate.model_id) != int(stack.model_id):
                continue
            if str(candidate.variant_key) != str(stack.variant_key):
                continue
            candidate_item_id = int(candidate.item_id)
            used = self.offered_item_quantities.get(candidate_item_id, 0) + self.staged_offer_quantities.get(
                candidate_item_id, 0
            )
            if used > 0:
                continue
            if int(candidate.quantity) - used < int(stack.quantity):
                continue
            return candidate
        return None

    def _start_offer_action(self, now_ms: int) -> None:
        if self.window_root_id <= 0 or not self._window_ready_active(int(now_ms)):
            self._handle_precommit_failure(
                "Both sides have not confirmed exact trade-window readiness.",
                now_ms,
            )
            return
        classification = self._observe_window_classification(
            self.request.peer_character_name,
            self.window_root_id,
        )
        if classification.phase != TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED:
            if classification.waitable and (
                self.window_deadline_ms <= 0 or int(now_ms) <= int(self.window_deadline_ms)
            ):
                self.next_action_at_ms = int(now_ms) + TRADE_OFFER_OBSERVE_INTERVAL_MS
                return
            self._handle_precommit_failure(
                (
                    f"The verified trade window changed before offering: {classification.reason}"
                    if classification.reason
                    else "The verified trade window changed before offering."
                ),
                now_ms,
            )
            return
        if self.offer_index >= len(self.request.batch.items):
            self.next_action_at_ms = int(now_ms) + TRADE_SUBMIT_DELAY_MS
            self._set_state(
                TRADE_EXECUTION_VERIFY_OFFER,
                "Verifying the local offer before submission.",
            )
            return
        stack = self.request.batch.items[self.offer_index]
        candidate = self._offer_candidate_for_stack(stack)
        if candidate is None:
            self._handle_precommit_failure(
                "A planned outgoing stack does not match a fresh eligible inventory item.",
                now_ms,
            )
            return
        receipt = self.bindings.action_adapter.queue_offer_item(
            int(candidate.item_id),
            int(stack.quantity),
            self.request.peer_character_name,
            self.window_root_id,
            self._action_live_gate,
            required_phase=TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
        )
        self.pending_offer_item_id = int(candidate.item_id)
        self.pending_offer_model_id = int(stack.model_id)
        self.pending_offer_quantity = int(stack.quantity)
        self.offer_observe_started_at_ms = 0
        self.offer_observe_deadline_ms = 0
        self.offer_flags_observed = False
        self._start_action(
            receipt,
            TRADE_EXECUTION_OFFER_QUEUED,
            now_ms,
        )
        self._record_diagnostic_event(
            "offer_queued",
            TRADE_EXECUTION_OFFER_QUEUED,
            key=("offer_queued", self.offer_index),
            detail="Native item offer queued exactly once with the planned quantity.",
            model_id=self.pending_offer_model_id,
            planned_quantity=self.pending_offer_quantity,
        )

    def _verify_all_offered_items(self) -> bool:
        seen_item_ids: set[int] = set()
        for item_id in self.offered_item_ids:
            if int(item_id) in seen_item_ids:
                continue
            seen_item_ids.add(int(item_id))
            if not self.bindings.action_adapter.is_item_offered(int(item_id)):
                return False
        return True

    def _start_submit_action(self, now_ms: int) -> None:
        if self.window_root_id <= 0 or not self._window_ready_active(int(now_ms)):
            self._handle_precommit_failure(
                "Both sides have not confirmed exact trade-window readiness before submission.",
                now_ms,
            )
            return
        classification = self._observe_window_classification(
            self.request.peer_character_name,
            self.window_root_id,
        )
        required_phase = (
            TRADE_WINDOW_PHASE_PEER_SUBMITTED
            if self.request.local_role == TRADE_ROLE_RECEIVER
            else TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED
        )
        if classification.phase != required_phase or (
            self.request.local_role == TRADE_ROLE_RECEIVER and not self.peer_submitted
        ):
            if classification.waitable and (
                self.window_deadline_ms <= 0 or int(now_ms) <= int(self.window_deadline_ms)
            ):
                self.next_action_at_ms = int(now_ms) + TRADE_OFFER_OBSERVE_INTERVAL_MS
                return
            self._handle_precommit_failure(
                (
                    f"The verified trade window changed before submission: {classification.reason}"
                    if classification.reason
                    else "The verified trade window changed before submission."
                ),
                now_ms,
            )
            return
        if self.request.local_role == TRADE_ROLE_SENDER:
            if not self._verify_all_offered_items():
                self._handle_precommit_failure(
                    "The local offer does not contain every planned item; submission was not attempted.",
                    now_ms,
                )
                return
            offered_ids = tuple(dict.fromkeys(self.offered_item_ids))
        else:
            offered_ids = ()
        receiver_pays = self.request.batch.gold_direction == TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER
        local_submits_gold = (
            self.request.local_role == TRADE_ROLE_RECEIVER
            if receiver_pays
            else self.request.local_role == TRADE_ROLE_SENDER
        )
        allowed, reason, _local, _peer = self._live_pair()
        if not allowed:
            self._handle_precommit_failure(reason, now_ms)
            return
        if self.request.local_role == TRADE_ROLE_RECEIVER:
            authorized = self.bindings.authorize_incoming_plan(
                self.plan_payload,
                self.request.local_role,
                self.request.local_slot,
                self.request.peer_slot,
                None,
            )
            if not authorized.allowed:
                self.replan_candidate = True
                self._handle_precommit_failure(
                    authorized.reason or "Fresh receiver inventory rejected the agreed plan before commit.",
                    now_ms,
                )
                return
        if not self._persist_provisional_marker(
            "submit_precommit",
            "Offer submission is about to be queued; bilateral reconciliation has not completed.",
        ):
            self._handle_precommit_failure(
                "The unresolved-trade marker could not be persisted and verified; submission was not queued.",
                now_ms,
            )
            return
        self.commit_started = True
        receipt = self.bindings.action_adapter.queue_submit_offer(
            int(self.request.batch.gold_amount) if local_submits_gold else 0,
            self.request.peer_character_name,
            self.window_root_id,
            offered_ids,
            self._action_live_gate,
            required_phase=required_phase,
        )
        self._start_action(receipt, TRADE_EXECUTION_SUBMIT_QUEUED, now_ms)
        self._record_diagnostic_event(
            "submit_queued",
            TRADE_EXECUTION_SUBMIT_QUEUED,
            key=("submit_queued",),
            detail="Single native offer submission queued after exact current gates.",
        )

    def _advance_submit_action_receipt(self, now_ms: int) -> None:
        receipt = self.action_receipt
        if receipt is None:
            return
        if receipt.gold_setter_succeeded and int(receipt.gold_setter_completed_at_ms) > self.action_started_at_ms:
            self.action_started_at_ms = int(receipt.gold_setter_completed_at_ms)
        if (
            not receipt.completed
            and not receipt.submit_click_requested
            and int(now_ms) - self.action_started_at_ms > TRADE_ACTION_RECEIPT_DEADLINE_MS
        ):
            return
        advance = getattr(self.bindings.action_adapter, "advance_submit_offer", None)
        if not callable(advance):
            return
        try:
            advance(receipt, int(now_ms))
        except Exception as exc:
            self._quarantine(
                "submit_stage",
                f"Staged offer submission could not advance safely: {type(exc).__name__}.",
            )

    def _start_submit_receipt(self, now_ms: int) -> None:
        if self.channel is None:
            self._quarantine(
                TRADE_EXECUTION_SUBMIT_QUEUED,
                "The trading channel ended after local offer submission.",
            )
            return
        payload = {
            "type": "offer_submitted",
            "session_id": self.request.session_id,
            "txn_id": self.request.txn_id,
            "plan_digest": self.plan_digest,
            "batch_index": int(self.request.batch.batch_index),
            "role": self.request.local_role,
            "account_key": self.request.local_account_key,
            "character_name": self.request.local_character_name,
        }
        try:
            self.channel.start_message(
                TRADE_PROTOCOL_KIND_RECEIPT,
                payload,
                now_ms,
            )
        except TradeProtocolError as exc:
            self._quarantine(TRADE_EXECUTION_SUBMIT_QUEUED, str(exc))
            return
        self.local_submit_message_started = True
        self.response_deadline_ms = int(now_ms) + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
        self._record_diagnostic_event(
            "offer_submitted_receipt_queued",
            TRADE_EXECUTION_SUBMIT_RECEIPT_SENDING,
            key=("offer_submitted_receipt_queued",),
            detail="Authenticated offer-submission receipt queued for this exact transaction.",
        )
        self._set_state(TRADE_EXECUTION_SUBMIT_RECEIPT_SENDING)

    def _acceptance_reauthorization_context(
        self,
        now_ms: int,
    ) -> TradeInFlightAcceptanceContext | None:
        if self.request.local_role != TRADE_ROLE_RECEIVER:
            return None
        marker = self.unresolved_marker
        channel = self.channel
        manager = self.bindings.protocol_manager
        if (
            marker is None
            or not self.unresolved_marker_written
            or marker.stage != "submit_precommit"
            or channel is None
            or bool(channel.closed_reason)
            or int(now_ms) >= int(channel.expires_at_ms)
        ):
            return None
        claim = manager.claims.get_claim(
            manager.local_account_key,
            int(now_ms),
        )
        if (
            claim is None
            or claim.owner_id != manager.local_owner_id
            or claim.session_id != self.request.session_id
            or int(now_ms) >= int(claim.expires_at_ms)
        ):
            return None
        return TradeInFlightAcceptanceContext(
            controller_identity=id(self),
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            batch_index=int(self.request.batch.batch_index),
            plan_digest=self.plan_digest,
            local_role=self.request.local_role,
            local_slot=self.request.local_slot,
            peer_slot=self.request.peer_slot,
            local_account_key=self.request.local_account_key,
            local_character_name=self.request.local_character_name,
            peer_account_key=self.request.peer_account_key,
            peer_character_name=self.request.peer_character_name,
            window_root_id=int(self.window_root_id),
            expected_marker=marker,
            channel_created_at_ms=int(channel.created_at_ms),
            channel_expires_at_ms=int(channel.expires_at_ms),
            claim_owner_id=claim.owner_id,
            claim_session_id=claim.session_id,
            claim_expires_at_ms=int(claim.expires_at_ms),
            local_submitted=bool(self.local_submitted),
            peer_submitted=bool(self.peer_submitted),
        )

    def _start_accept(self, now_ms: int) -> None:
        if self.accept_queued:
            return
        if (
            not self.local_submitted
            or not self.peer_submitted
            or self.window_root_id <= 0
            or not self._window_ready_active(int(now_ms))
        ):
            self._quarantine(
                "accept_precheck",
                "Acceptance is unavailable because bilateral readiness or the exact submitted state is incomplete.",
            )
            return
        classification = self._observe_window_classification(
            self.request.peer_character_name,
            self.window_root_id,
        )
        if classification.phase != TRADE_WINDOW_PHASE_PEER_SUBMITTED or (
            self.window_peer_submitted_seen and classification.phase != TRADE_WINDOW_PHASE_PEER_SUBMITTED
        ):
            self._quarantine(
                "accept_precheck",
                classification.reason
                or "The peer's submitted offer is no longer verified; acceptance was not attempted.",
            )
            return
        allowed, reason, _local, _peer = self._live_pair()
        if not allowed:
            self._quarantine(
                "accept_precheck",
                f"Acceptance was not attempted after submission: {reason}",
            )
            return
        ownership_reason = self._exact_commit_ownership_reason(int(now_ms))
        if ownership_reason:
            self._quarantine(
                "accept_precheck",
                f"Acceptance was not attempted: {ownership_reason}",
            )
            return
        marker_ok, marker_reason = self._verify_current_persisted_marker(
            "submit_precommit",
        )
        if not marker_ok:
            self._quarantine(
                "accept_precheck",
                f"Acceptance was not attempted: {marker_reason}",
            )
            return
        if self.request.local_role == TRADE_ROLE_RECEIVER:
            acceptance_context = self._acceptance_reauthorization_context(int(now_ms))
            if acceptance_context is None:
                self._quarantine(
                    "accept_precheck",
                    "Acceptance was not attempted because the trusted local acceptance context was unavailable.",
                )
                return
            authorized = self.bindings.authorize_incoming_plan(
                self.plan_payload,
                self.request.local_role,
                self.request.local_slot,
                self.request.peer_slot,
                acceptance_context,
            )
            if not authorized.allowed:
                self._quarantine(
                    "accept_precheck",
                    authorized.reason or "Fresh receiver inventory rejected the agreed plan before acceptance.",
                )
                return
        if not self._persist_provisional_marker(
            "accept_precommit",
            "Trade acceptance is about to be queued; bilateral reconciliation has not completed.",
        ):
            self._quarantine(
                "accept_precommit",
                "The unresolved-trade marker could not be refreshed before acceptance.",
            )
            return
        receipt = self.bindings.action_adapter.queue_accept_trade(
            self.request.peer_character_name,
            self.window_root_id,
            self._action_live_gate,
        )
        self.accept_queued = True
        self._start_action(receipt, TRADE_EXECUTION_ACCEPT_QUEUED, now_ms)
        self._record_diagnostic_event(
            "accept_queued",
            TRADE_EXECUTION_ACCEPT_QUEUED,
            key=("accept_queued",),
            detail="Single acceptance queued after independent local and peer submission verification.",
        )

    def _capture_and_start_outcome_receipt(self, now_ms: int) -> None:
        if self.local_outcome_receipt is not None or self.local_outcome_message_started:
            return
        if self.outcome_observe_deadline_ms <= 0:
            self.outcome_observe_deadline_ms = int(now_ms) + TRADE_OUTCOME_OBSERVE_DEADLINE_MS
        post_state = self.bindings.capture_inventory_state()
        if post_state is None or self.pre_inventory_state is None:
            if int(now_ms) >= int(self.outcome_observe_deadline_ms):
                self._quarantine(
                    "post_trade_snapshot",
                    "Post-trade inventory and gold state did not become observable before the bounded deadline.",
                )
            else:
                self.next_action_at_ms = int(now_ms) + TRADE_OUTCOME_OBSERVE_INTERVAL_MS
            return
        if post_state == self.pre_inventory_state:
            if int(now_ms) >= int(self.outcome_observe_deadline_ms):
                self._quarantine(
                    "post_trade_snapshot",
                    "The verified closed trade showed no exact inventory and gold delta before the bounded deadline.",
                )
            else:
                self.next_action_at_ms = int(now_ms) + TRADE_OUTCOME_OBSERVE_INTERVAL_MS
            return
        receipt = _receipt_from_inventory_states(
            request=self.request,
            local_role=self.request.local_role,
            pre_state=self.pre_inventory_state,
            post_state=post_state,
            observed_at_ms=now_ms,
            plan_digest=self.plan_digest,
        )
        self.local_outcome_receipt = receipt
        self._record_diagnostic_event(
            "outcome_snapshot_captured",
            TRADE_EXECUTION_WAITING_TRADE_COMPLETION,
            key=("outcome_snapshot_captured",),
            detail="Fresh post-trade local inventory and gold snapshot captured for signed reconciliation.",
        )
        local_ok, local_reason = self._local_receipt_matches(receipt, now_ms)
        if not local_ok:
            self._quarantine("local_delta_mismatch", local_reason)
            return
        if self.channel is None:
            self._quarantine(
                "outcome_receipt_channel",
                "The trading channel ended before outcome receipts could be exchanged.",
            )
            return
        payload = {
            "type": "outcome_receipt",
            "session_id": self.request.session_id,
            "txn_id": self.request.txn_id,
            "plan_digest": self.plan_digest,
            "receipt": _serialize_outcome_receipt(receipt),
        }
        try:
            self.channel.start_message(
                TRADE_PROTOCOL_KIND_RECEIPT,
                payload,
                now_ms,
            )
        except TradeProtocolError as exc:
            self._quarantine("outcome_receipt_send", str(exc))
            return
        self.local_outcome_message_started = True
        self.response_deadline_ms = int(now_ms) + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
        self._set_state(TRADE_EXECUTION_OUTCOME_RECEIPT_SENDING)

    def _local_receipt_matches(
        self,
        receipt: TradeOutcomeReceipt,
        now_ms: int,
    ) -> tuple[bool, str]:
        expected_items = _expected_batch_items(self.request.batch)
        gold_amount = int(self.request.batch.gold_amount)
        receiver_pays = self.request.batch.gold_direction == TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER
        if self.request.local_role == TRADE_ROLE_SENDER:
            expected_items = {key: -quantity for key, quantity in expected_items.items()}
            expected_gold = gold_amount if receiver_pays else -gold_amount
        else:
            expected_gold = -gold_amount if receiver_pays else gold_amount
        deltas = {(item.model_id, item.variant_key): item.signed_quantity for item in receipt.items}
        if deltas != {key: quantity for key, quantity in expected_items.items() if quantity != 0}:
            return False, "Local signed item deltas do not match the agreed batch."
        if receipt.gold_before is None or receipt.gold_after is None:
            return False, "Local gold snapshot is missing."
        if int(receipt.gold_after) - int(receipt.gold_before) != expected_gold:
            return False, "Local gold delta does not match the agreed batch."
        age = int(now_ms) - int(receipt.observed_at_ms)
        if age < 0 or age > TRADE_PROTOCOL_SNAPSHOT_MAX_AGE_MS:
            return False, "Local outcome receipt is stale."
        return True, ""

    def _reconcile_outcomes(self, now_ms: int) -> None:
        if self.local_outcome_receipt is None or self.peer_outcome_receipt is None:
            return
        if self.request.local_role == TRADE_ROLE_SENDER:
            sender_receipt = self.local_outcome_receipt
            receiver_receipt = self.peer_outcome_receipt
            sender_account = self.request.local_account_key
            sender_character = self.request.local_character_name
            receiver_account = self.request.peer_account_key
            receiver_character = self.request.peer_character_name
        else:
            sender_receipt = self.peer_outcome_receipt
            receiver_receipt = self.local_outcome_receipt
            sender_account = self.request.peer_account_key
            sender_character = self.request.peer_character_name
            receiver_account = self.request.local_account_key
            receiver_character = self.request.local_character_name
        reconciliation = reconcile_bilateral_receipts(
            expected_items=_expected_batch_items(self.request.batch),
            expected_gold=int(self.request.batch.gold_amount),
            sender_receipt=sender_receipt,
            receiver_receipt=receiver_receipt,
            session_id=self.request.session_id,
            txn_id=self.request.txn_id,
            plan_digest=self.plan_digest,
            batch_index=int(self.request.batch.batch_index),
            sender_account_key=sender_account,
            sender_character_name=sender_character,
            receiver_account_key=receiver_account,
            receiver_character_name=receiver_character,
            now_ms=now_ms,
            gold_direction=self.request.batch.gold_direction,
        )
        if not reconciliation.ok:
            self._quarantine(
                "bilateral_reconciliation",
                reconciliation.reason,
            )
            return
        ownership_reason = self._exact_commit_ownership_reason(int(now_ms))
        if ownership_reason:
            self._quarantine(
                "bilateral_reconciliation",
                f"The marker was not cleared because {ownership_reason.lower()}",
            )
            return
        marker_ok, marker_reason = self._verify_current_persisted_marker(
            "accept_precommit",
        )
        expected_marker = self.unresolved_marker
        if not marker_ok or expected_marker is None:
            self._quarantine(
                "bilateral_reconciliation",
                f"The marker was not cleared: {marker_reason}",
            )
            return
        try:
            cleared = bool(
                self.bindings.clear_unresolved_marker(
                    self.request.session_id,
                    self.request.txn_id,
                    expected_marker,
                )
            )
        except Exception:
            cleared = False
        readback: TradeUnresolvedMarker | None
        try:
            readback = self.bindings.read_unresolved_marker()
        except Exception:
            readback = TradeUnresolvedMarker(
                session_id="",
                txn_id="",
                batch_index=-1,
                plan_digest="",
                stage="read_failed",
                reason="",
                created_at_ms=0,
            )
        if not cleared or readback is not None:
            self._quarantine(
                "marker_clear_failed",
                "Bilateral receipts matched, but the unresolved-trade marker could not be cleared and verified.",
            )
            return
        self.unresolved_marker_written = False
        self.unresolved_marker = None
        self.runtime_quarantined = False
        self._record_diagnostic_event(
            "bilateral_reconciliation",
            TRADE_EXECUTION_WAITING_PEER_OUTCOME,
            key=("bilateral_reconciliation",),
            detail="Exact bilateral signed item and gold deltas matched the agreed batch.",
        )
        self._close_channel("Trading batch completed and reconciled.")
        self.reason = ""
        self.terminal_outcome = TRADE_TERMINAL_OUTCOME_COMPLETE
        self._set_state(TRADE_EXECUTION_COMPLETE)

    def storage_withdrawal_completed(self, success: bool, reason: str = "") -> None:
        if self.state != TRADE_EXECUTION_WAIT_STORAGE_WITHDRAWAL:
            return
        if not success:
            self._terminal_skip(
                TRADE_EXECUTION_SKIPPED,
                reason or "Planned storage withdrawal did not complete; no trade was opened.",
            )
            return
        self.storage_withdrawal_succeeded = True
        now_ms = int(self.bindings.now_ms())
        if self.channel is not None and int(now_ms) >= self.channel.expires_at_ms:
            self._terminal_skip(
                TRADE_EXECUTION_SKIPPED,
                "Trade session expired during the planned storage withdrawal.",
            )
            return
        self._begin_actions_after_agreement(now_ms)

    def _set_cancel_reason(self, reason: str, *, code: str = "") -> None:
        if self.cancel_reason:
            return
        if self.primary_failure_reason:
            self.cancel_reason = self.primary_failure_reason
            self.cancel_reason_code = (
                self.primary_failure_code
                if self.primary_failure_code in TRADE_PEER_CANCEL_REASON_LABELS
                else _peer_cancel_reason_code(self.primary_failure_reason)
            )
            return
        safe_reason = self._safe_reason(
            reason,
            "Trading stopped before the exchange.",
            max_chars=TRADE_COORDINATED_REASON_MAX_CHARS,
        )
        self.cancel_reason = safe_reason
        self.cancel_reason_code = (
            code if code in TRADE_PEER_CANCEL_REASON_LABELS else _peer_cancel_reason_code(safe_reason)
        )
        self._record_primary_failure(
            safe_reason,
            code=self.cancel_reason_code,
            stage=self.state,
        )

    def _protect_cancel_claim(
        self,
        now_ms: int,
        *,
        extend_channel: bool,
    ) -> bool:
        manager = self.bindings.protocol_manager
        claimed, _claim_reason = manager.activate_local_claim(
            self.request.session_id,
            int(now_ms),
            TRADE_EXECUTION_SESSION_TTL_MS,
        )
        if not claimed:
            return False
        claim = manager.claims.get_claim(
            manager.local_account_key,
            int(now_ms),
        )
        exact_claim = bool(
            claim is not None
            and claim.owner_id == manager.local_owner_id
            and claim.session_id == self.request.session_id
        )
        if (
            exact_claim
            and extend_channel
            and self.channel is not None
            and not self.channel.closed_reason
            and int(now_ms) < int(self.channel.expires_at_ms)
        ):
            self.channel.expires_at_ms = max(
                int(self.channel.expires_at_ms),
                int(now_ms) + TRADE_EXECUTION_SESSION_TTL_MS,
            )
        return exact_claim

    def _refresh_cancel_claim(self, now_ms: int) -> bool:
        if self.channel is None:
            return False
        can_extend = bool(not self.channel.closed_reason and int(now_ms) < int(self.channel.expires_at_ms))
        return self._protect_cancel_claim(
            int(now_ms),
            extend_channel=can_extend,
        )

    def _cancel_payload(self, phase: str) -> dict[str, object]:
        code = (
            self.cancel_reason_code
            if self.cancel_reason_code in TRADE_PEER_CANCEL_REASON_LABELS
            else "controller_stopped"
        )
        return {
            "type": "cancel",
            "phase": phase,
            "closed": phase == "closed",
            "session_id": self.request.session_id,
            "txn_id": self.request.txn_id,
            "plan_digest": self.plan_digest,
            "role": self.request.local_role,
            "account_key": self.request.local_account_key,
            "character_name": self.request.local_character_name,
            "reason_code": code,
        }

    def _start_peer_cancel_notice(self, now_ms: int) -> None:
        if (
            self.cancel_message_started
            or self.channel is None
            or bool(self.channel.closed_reason)
            or self.channel.has_pending_outgoing_message
        ):
            return
        try:
            self.channel.start_message(
                TRADE_PROTOCOL_KIND_CANCEL,
                self._cancel_payload("stop"),
                int(now_ms),
            )
            self.cancel_message_started = True
        except TradeProtocolError:
            pass

    def _start_peer_cancel_closed(self, now_ms: int) -> None:
        if (
            self.cancel_closed_message_started
            or self.channel is None
            or bool(self.channel.closed_reason)
            or self.channel.has_pending_outgoing_message
        ):
            return
        try:
            self.channel.start_message(
                TRADE_PROTOCOL_KIND_CANCEL,
                self._cancel_payload("closed"),
                int(now_ms),
            )
            self.cancel_closed_message_started = True
        except TradeProtocolError:
            pass

    def _hold_cancel(self, reason: str, now_ms: int) -> None:
        self._refresh_cancel_claim(now_ms)
        if not self._record_primary_failure(reason, stage=TRADE_EXECUTION_CANCEL_HOLD):
            safe_reason = self._safe_reason(
                reason,
                self.primary_failure_reason,
            )
            if safe_reason and safe_reason != self.primary_failure_reason:
                self._record_secondary_outcome(
                    safe_reason,
                    stage=TRADE_EXECUTION_CANCEL_HOLD,
                )
        self._record_diagnostic_event(
            "cancel_held",
            TRADE_EXECUTION_CANCEL_HOLD,
            key=("cancel_held", self.secondary_outcome_reason),
            detail=self.secondary_outcome_reason or reason,
        )
        self._set_state(TRADE_EXECUTION_CANCEL_HOLD)

    def _hold_expired_precommit(self, now_ms: int) -> None:
        self._set_cancel_reason(
            "The trading session expired before bilateral closure could be verified.",
            code="session_expired",
        )
        self.cancel_message_started = True
        self.cancel_closed_message_started = True
        self.cancel_notice_deadline_ms = int(now_ms)
        claim_protected = self._refresh_cancel_claim(now_ms)
        reason = "The trading session expired before peer closure was confirmed; " "manual reconciliation is required."
        if not claim_protected:
            reason += " The exact local trade claim could not be reacquired."
        self._record_secondary_outcome(
            reason,
            stage=TRADE_EXECUTION_CANCEL_HOLD,
        )
        self._set_state(TRADE_EXECUTION_CANCEL_HOLD)

    @staticmethod
    def _request_surface_absent(observation: TradeRequestObservation) -> bool:
        return _request_observation_surface_absent(observation)

    @staticmethod
    def _window_surface_absent(observation: TradeWindowObservation) -> bool:
        return _window_observation_surface_absent(observation)

    def _local_closure_surfaces_absent(self) -> bool:
        request_root_id = self.cancel_request.window.root_frame_id if self.cancel_request is not None else 0
        window_root_id = self.cancel_window.root_frame_id if self.cancel_window is not None else 0
        request_observation = self.bindings.action_adapter.observe_request(
            self.request.peer_character_name,
            request_root_id,
        )
        window_observation = self.bindings.action_adapter.observe_trade_window(
            self.request.peer_character_name,
            window_root_id,
        )
        return bool(
            request_observation.observation_available
            and window_observation.observation_available
            and self._request_surface_absent(request_observation)
            and self._window_surface_absent(window_observation)
        )

    def _verified_closure_surfaces_absent(self) -> bool:
        allowed, _reason, _local, _peer = self._live_pair()
        if not allowed:
            return False
        return self._local_closure_surfaces_absent()

    def _record_local_closure(
        self,
        now_ms: int,
        *,
        verified: bool = False,
    ) -> bool:
        if self.local_closure_observed:
            return True
        if not verified and not self._local_closure_surfaces_absent():
            return False
        self.local_closure_observed = True
        self.local_closure_observed_at_ms = int(now_ms)
        self._record_diagnostic_event(
            "local_closure_verified",
            self.state,
            key=("local_closure_verified",),
            detail="The exact transaction-owned trade interfaces are absent locally.",
        )
        return True

    def _hold_precommit_failure(
        self,
        reason: str,
        now_ms: int,
        *,
        notify_peer: bool,
        wire_reason: str = "",
    ) -> None:
        safe_reason = self._safe_reason(
            reason,
            "Trading stopped before the exchange; manual review is required.",
        )
        self._set_cancel_reason(wire_reason or reason)
        self.cancel_window = None
        self.cancel_request = None
        self._refresh_cancel_claim(now_ms)
        if notify_peer:
            self._start_peer_cancel_notice(now_ms)
        elif not self.cancel_message_started:
            self.cancel_message_started = True
            self.cancel_stop_delivered = True
        self.cancel_notice_deadline_ms = int(now_ms) + TRADE_WINDOW_DEADLINE_MS
        self._record_secondary_outcome(
            safe_reason,
            stage=TRADE_EXECUTION_CANCEL_HOLD,
        )
        self._set_state(TRADE_EXECUTION_CANCEL_HOLD)

    def _begin_notice_closure_wait(
        self,
        reason: str,
        now_ms: int,
        *,
        notify_peer: bool,
    ) -> None:
        self._set_cancel_reason(reason)
        safe_reason = self.cancel_reason
        self.cancel_window = None
        self.cancel_request = None
        self._refresh_cancel_claim(now_ms)
        if notify_peer:
            self._start_peer_cancel_notice(now_ms)
        elif not self.cancel_message_started:
            self.cancel_message_started = True
            self.cancel_stop_delivered = True
        self.cancel_notice_deadline_ms = int(now_ms) + TRADE_WINDOW_DEADLINE_MS
        self.cancel_deadline_ms = int(now_ms) + TRADE_WINDOW_DEADLINE_MS
        self._set_state(TRADE_EXECUTION_CANCEL_VERIFYING, safe_reason)

    def _advance_cancel_closure(
        self,
        now_ms: int,
        *,
        local_closed: bool | None = None,
    ) -> None:
        if self.terminal or self.commit_started or self.local_submitted or self.accept_queued:
            return
        if self.state == TRADE_EXECUTION_CANCEL_HOLD:
            channel = self.channel
            channel_usable = bool(
                channel is not None and not channel.closed_reason and int(now_ms) < int(channel.expires_at_ms)
            )
            self._protect_cancel_claim(
                int(now_ms),
                extend_channel=channel_usable,
            )
            return
        if self.state not in (
            TRADE_EXECUTION_CANCEL_WAIT,
            TRADE_EXECUTION_CANCEL_QUEUED,
            TRADE_EXECUTION_CANCEL_VERIFYING,
        ):
            return
        if self.state == TRADE_EXECUTION_CANCEL_QUEUED:
            receipt = self.action_receipt
            if receipt is None or not receipt.completed:
                return
        channel = self.channel
        channel_usable = bool(
            channel is not None and not channel.closed_reason and int(now_ms) < int(channel.expires_at_ms)
        )
        closure_proven = self._record_local_closure(now_ms)
        if not self._protect_cancel_claim(
            int(now_ms),
            extend_channel=channel_usable,
        ):
            self._hold_cancel(
                "Cancellation is held because the exact local trade claim could not be kept.",
                now_ms,
            )
            return
        if not closure_proven:
            if not channel_usable:
                self._hold_cancel(
                    "Local trade-interface closure was not verified before the exact trading channel ended.",
                    now_ms,
                )
            elif int(now_ms) > self.cancel_deadline_ms > 0:
                self._hold_cancel(
                    "Cancellation is held because both local trade surfaces did not close in time.",
                    now_ms,
                )
            return
        if not channel_usable or channel is None:
            self._hold_cancel(
                "Local trade interfaces closed, but the exact trading channel ended before peer closure "
                "could be confirmed.",
                now_ms,
            )
            return
        if self.cancel_notice_deadline_ms <= 0:
            self.cancel_notice_deadline_ms = int(now_ms) + TRADE_WINDOW_DEADLINE_MS
        if not self.cancel_message_started:
            self._start_peer_cancel_notice(now_ms)
            if self.cancel_message_started:
                return
            if int(now_ms) > self.cancel_notice_deadline_ms:
                self._hold_cancel(
                    "Cancellation is held because its stop notice could not be started.",
                    now_ms,
                )
            return
        if not self.cancel_stop_delivered:
            if channel.has_pending_outgoing_message:
                if int(now_ms) > self.cancel_notice_deadline_ms:
                    self._hold_cancel(
                        "Local trade interfaces closed, but the peer did not acknowledge the cancellation stop "
                        "notice before the deadline.",
                        now_ms,
                    )
                return
            self.cancel_stop_delivered = True
            self.cancel_notice_deadline_ms = int(now_ms) + TRADE_WINDOW_DEADLINE_MS
        if not self.cancel_closed_message_started:
            if channel.has_pending_outgoing_message:
                if int(now_ms) > self.cancel_notice_deadline_ms:
                    self._hold_cancel(
                        "Cancellation is held because the channel could not send its closure confirmation.",
                        now_ms,
                    )
                return
            self._start_peer_cancel_closed(now_ms)
            if not self.cancel_closed_message_started:
                self._hold_cancel(
                    "Cancellation is held because its closure confirmation could not be started.",
                    now_ms,
                )
                return
            self.cancel_notice_deadline_ms = int(now_ms) + TRADE_WINDOW_DEADLINE_MS
            return
        if channel.has_pending_outgoing_message:
            if int(now_ms) > self.cancel_notice_deadline_ms:
                self._hold_cancel(
                    "Local trade interfaces closed, but the peer did not confirm closure before the deadline.",
                    now_ms,
                )
            return
        self.cancel_closed_delivered = True
        if self.cancel_peer_closed and self._verified_closure_surfaces_absent():
            self.bilateral_closure_confirmed = True
            self._record_diagnostic_event(
                "bilateral_closure_confirmed",
                TRADE_EXECUTION_CANCEL_VERIFYING,
                key=("bilateral_closure_confirmed",),
                detail="Fresh local closure and authenticated peer closure were both verified.",
            )
            self._terminal_skip(
                TRADE_EXECUTION_SKIPPED,
                self.cancel_reason or "Trading stopped before the exchange.",
            )
            return
        if int(now_ms) > self.cancel_notice_deadline_ms:
            self._hold_cancel(
                "Cancellation is held because the peer did not confirm closure in time.",
                now_ms,
            )

    def _finish_verified_closure(self, reason: str, now_ms: int) -> None:
        if self.terminal:
            return
        if self.commit_started or self.local_submitted or self.accept_queued:
            self._quarantine(
                "precommit_closure_after_submit",
                reason or "Trading cannot be closed after offer submission; reconcile manually.",
            )
            return
        if not self._record_local_closure(int(now_ms)):
            return
        if not self.cancel_reason:
            self._set_cancel_reason(reason or "Trading stopped before the exchange.")
        self._advance_cancel_closure(now_ms, local_closed=True)

    def _begin_verified_request_decline(
        self,
        reason: str,
        now_ms: int,
        *,
        notify_peer: bool = True,
        observation: TradeRequestObservation | None = None,
        expected_root_id: int = 0,
    ) -> None:
        safe_reason = self._safe_reason(
            reason,
            "Trading stopped before the exchange.",
            max_chars=TRADE_COORDINATED_REASON_MAX_CHARS,
        )
        if (
            self.channel is None
            or self.commit_started
            or self.local_submitted
            or self.accept_queued
            or self.request.local_role != TRADE_ROLE_RECEIVER
        ):
            self._hold_precommit_failure(
                f"{safe_reason} Manual review is required because the pending request cannot be closed safely.",
                now_ms,
                notify_peer=False,
                wire_reason=safe_reason,
            )
            return
        allowed, live_reason, local, peer = self._live_pair()
        if not allowed or local is None or peer is None:
            self._hold_precommit_failure(
                f"{safe_reason} Manual review is required because the live pair changed.",
                now_ms,
                notify_peer=notify_peer,
                wire_reason=safe_reason,
            )
            return
        expected_root = int(
            expected_root_id or (self.pending_request.window.root_frame_id if self.pending_request is not None else 0)
        )
        current = (
            observation
            if observation is not None
            else self.bindings.action_adapter.observe_request(
                peer.character_name,
                expected_root,
            )
        )
        valid, observation_reason = validate_request_observation(
            current,
            peer.character_name,
            expected_root,
        )
        if not valid:
            self._hold_precommit_failure(
                f"{safe_reason} Manual review is required because the pending request changed: {observation_reason}",
                now_ms,
                notify_peer=notify_peer,
                wire_reason=safe_reason,
            )
            return
        captured = self._capture_request_identity(current, local, peer)
        pending = self.pending_request
        if pending is not None and (
            not self._captured_window_matches(pending.window, local, peer)
            or int(current.root_frame_id) != int(pending.window.root_frame_id)
            or int(current.view_frame_id) != int(pending.view_frame_id)
            or int(current.caption_frame_id) != int(pending.caption_frame_id)
            or int(current.decline_frame_id) != int(pending.decline_frame_id)
        ):
            self._hold_precommit_failure(
                f"{safe_reason} Manual review is required because the pending request identity changed.",
                now_ms,
                notify_peer=notify_peer,
                wire_reason=safe_reason,
            )
            return
        self._set_cancel_reason(safe_reason)
        self.cancel_request = captured
        self.cancel_window = None
        self._refresh_cancel_claim(now_ms)
        if notify_peer:
            self._start_peer_cancel_notice(now_ms)
        elif not self.cancel_message_started:
            self.cancel_message_started = True
            self.cancel_stop_delivered = True
        self.cancel_notice_deadline_ms = int(now_ms) + TRADE_ACTION_RECEIPT_DEADLINE_MS + TRADE_WINDOW_DEADLINE_MS
        self.cancel_action_session_id = self.request.session_id
        self.cancel_action_txn_id = self.request.txn_id
        self.cancel_action_kind = TRADE_ACTION_DECLINE_REQUEST
        receipt = self.bindings.action_adapter.queue_decline_request(
            captured.window.peer_character_name,
            captured.window.root_frame_id,
            self._cancel_live_gate,
        )
        self.cancel_deadline_ms = int(now_ms) + TRADE_ACTION_RECEIPT_DEADLINE_MS
        self._start_action(
            receipt,
            TRADE_EXECUTION_CANCEL_QUEUED,
            now_ms,
        )
        self._record_diagnostic_event(
            "decline_queued",
            TRADE_EXECUTION_CANCEL_QUEUED,
            key=("decline_queued",),
            detail="Exact same-root pending request Decline queued once.",
        )

    def _handle_precommit_failure(
        self,
        reason: str,
        now_ms: int,
        *,
        notify_peer: bool = True,
        allow_opened_close: bool = True,
    ) -> None:
        if self.terminal:
            return
        if self.commit_started or self.local_submitted or self.accept_queued:
            self._quarantine(
                "precommit_failure_after_submit",
                reason or "Trading cannot be cancelled safely after offer submission.",
            )
            return
        self._record_primary_failure(
            reason,
            stage=self.state,
        )
        if self.channel is not None and (
            bool(self.channel.closed_reason) or int(now_ms) >= int(self.channel.expires_at_ms)
        ):
            self._hold_expired_precommit(int(now_ms))
            return
        self._set_cancel_reason(reason)
        safe_reason = self.cancel_reason
        self._refresh_cancel_claim(now_ms)
        self.cancel_notice_deadline_ms = int(now_ms) + TRADE_ACTION_RECEIPT_DEADLINE_MS + TRADE_WINDOW_DEADLINE_MS
        expected_root = self.pending_request.window.root_frame_id if self.pending_request is not None else 0
        window_observation = self.bindings.action_adapter.observe_trade_window(
            self.request.peer_character_name,
        )
        if (
            allow_opened_close
            and self.window_root_id > 0
            and validate_window_observation(
                window_observation,
                self.request.peer_character_name,
                self.window_root_id,
            )[0]
        ):
            self._begin_verified_cancel(
                safe_reason,
                now_ms,
                notify_peer=notify_peer,
            )
            return
        request_observation = self.bindings.action_adapter.observe_request(
            self.request.peer_character_name,
            expected_root,
        )
        if validate_request_observation(
            request_observation,
            self.request.peer_character_name,
            expected_root,
        )[0]:
            self._begin_verified_request_decline(
                safe_reason,
                now_ms,
                notify_peer=notify_peer,
                observation=request_observation,
                expected_root_id=expected_root or request_observation.root_frame_id,
            )
            return
        if self._verified_closure_surfaces_absent():
            self._begin_notice_closure_wait(
                safe_reason,
                now_ms,
                notify_peer=notify_peer,
            )
            return
        self._hold_precommit_failure(
            (
                f"{safe_reason} Manual review is required because the trade interface "
                "is wrong, stale, mixed, or unrelated."
            ),
            now_ms,
            notify_peer=notify_peer,
            wire_reason=safe_reason,
        )

    def _begin_verified_cancel(
        self,
        reason: str,
        now_ms: int,
        *,
        notify_peer: bool = True,
    ) -> None:
        if (
            self.window_root_id <= 0
            or self.channel is None
            or self.commit_started
            or self.local_submitted
            or self.accept_queued
        ):
            self._hold_precommit_failure(
                self._safe_reason(
                    reason,
                    "Cancellation cannot prove closure of the matching verified task.",
                ),
                now_ms,
                notify_peer=False,
            )
            return
        allowed, live_reason, local, peer = self._live_pair()
        if not allowed or local is None or peer is None:
            self._hold_precommit_failure(
                f"Cancellation is held because the verified pair changed: {live_reason}",
                now_ms,
                notify_peer=notify_peer,
                wire_reason=reason,
            )
            return
        self._set_cancel_reason(reason or "Trading was cancelled before offer submission.")
        self.cancel_window = self._capture_window_identity(local, peer)
        self.cancel_request = None
        self._refresh_cancel_claim(now_ms)
        self.cancel_notice_deadline_ms = int(now_ms) + TRADE_ACTION_RECEIPT_DEADLINE_MS + TRADE_WINDOW_DEADLINE_MS
        observation = self.bindings.action_adapter.observe_trade_window(
            self.cancel_window.peer_character_name,
            self.cancel_window.root_frame_id,
        )
        valid, observation_reason = validate_window_observation(
            observation,
            self.cancel_window.peer_character_name,
            self.cancel_window.root_frame_id,
        )
        if not valid:
            if self._local_closure_surfaces_absent():
                self._begin_notice_closure_wait(
                    self.cancel_reason,
                    now_ms,
                    notify_peer=notify_peer,
                )
                return
            self._hold_precommit_failure(
                f"Cancellation was not queued because the verified trade window changed: {observation_reason}",
                now_ms,
                notify_peer=notify_peer,
                wire_reason=self.cancel_reason,
            )
            return
        if notify_peer:
            self._start_peer_cancel_notice(now_ms)
        elif not self.cancel_message_started:
            self.cancel_message_started = True
            self.cancel_stop_delivered = True
        self.cancel_action_session_id = self.request.session_id
        self.cancel_action_txn_id = self.request.txn_id
        self.cancel_action_kind = TRADE_ACTION_CANCEL_VERIFIED
        receipt = self.bindings.action_adapter.queue_cancel_verified(
            self.cancel_window.peer_character_name,
            self.cancel_window.root_frame_id,
            self._cancel_live_gate,
        )
        self.cancel_deadline_ms = int(now_ms) + TRADE_ACTION_RECEIPT_DEADLINE_MS
        self._start_action(
            receipt,
            TRADE_EXECUTION_CANCEL_QUEUED,
            now_ms,
        )
        self._record_diagnostic_event(
            "cancel_click_queued",
            TRADE_EXECUTION_CANCEL_QUEUED,
            key=("cancel_click_queued",),
            detail="Exact same-root trade-window Cancel button queued once.",
        )

    def shutdown_for_lifecycle(self, reason: str = "") -> None:
        self.shutdown_requested = True
        if self.terminal:
            return
        detail = reason or "Merchant Rules stopped while trading was active."
        if self.commit_started or self.local_submitted or self.accept_queued:
            self._quarantine("lifecycle_disable_after_commit", detail)
            return
        self.cancel(detail)

    def cancel(self, reason: str = "") -> None:
        if self.terminal:
            return
        if self.commit_started or self.local_submitted or self.accept_queued:
            self._quarantine(
                "cancel_after_commit",
                reason or "Trading cannot be cancelled safely after offer submission.",
            )
            return
        if self.state in (
            TRADE_EXECUTION_CANCEL_WAIT,
            TRADE_EXECUTION_CANCEL_QUEUED,
            TRADE_EXECUTION_CANCEL_VERIFYING,
            TRADE_EXECUTION_CANCEL_HOLD,
        ):
            return
        now_ms = int(self.bindings.now_ms())
        self._set_cancel_reason(reason or "Trading was cancelled before offer submission.")
        if self.channel is not None and (
            bool(self.channel.closed_reason) or int(now_ms) >= int(self.channel.expires_at_ms)
        ):
            self._hold_expired_precommit(now_ms)
            return
        if self.window_root_id > 0 and self.channel is not None:
            self._begin_verified_cancel(self.cancel_reason, now_ms)
            return
        self._handle_precommit_failure(
            self.cancel_reason,
            now_ms,
            notify_peer=True,
        )

    def _check_action_receipt(
        self,
        now_ms: int,
        *,
        after_submit: bool = False,
        defer_failure: bool = False,
        precommit_failure: bool = False,
    ) -> int:
        """Return 0 while waiting, 1 on success, -1 on failure/uncertainty."""

        receipt = self.action_receipt
        if receipt is None:
            return -1
        if not receipt.completed:
            if int(now_ms) - self.action_started_at_ms > TRADE_ACTION_RECEIPT_DEADLINE_MS:
                if after_submit:
                    self._quarantine(
                        self.state,
                        f"{receipt.label} did not report completion after being queued.",
                    )
                elif defer_failure:
                    self.reason = f"{receipt.label} did not report completion; no further action was queued."
                elif precommit_failure:
                    self._handle_precommit_failure(
                        f"{receipt.label} did not report completion; manual closure is required.",
                        now_ms,
                    )
                else:
                    self._terminal_skip(
                        TRADE_EXECUTION_MANUAL_HOLD,
                        f"{receipt.label} did not report completion; no further action was queued.",
                    )
                return -1
            return 0
        if not receipt.invoked:
            if after_submit:
                self._quarantine(
                    self.state,
                    receipt.reason or f"{receipt.label} was not invoked after submission.",
                )
            elif defer_failure:
                self.reason = receipt.reason or f"{receipt.label} was not invoked."
            elif precommit_failure:
                self._handle_precommit_failure(
                    receipt.reason or f"{receipt.label} was not invoked.",
                    now_ms,
                )
            else:
                self._terminal_skip(
                    TRADE_EXECUTION_SKIPPED,
                    receipt.reason or f"{receipt.label} was not invoked.",
                )
            return -1
        if not receipt.success:
            if after_submit:
                self._quarantine(
                    self.state,
                    receipt.reason or f"{receipt.label} outcome is uncertain after submission.",
                )
            elif defer_failure:
                self.reason = receipt.reason or f"{receipt.label} did not complete successfully."
            elif precommit_failure:
                self._handle_precommit_failure(
                    receipt.reason or f"{receipt.label} did not complete successfully.",
                    now_ms,
                )
            else:
                self._terminal_skip(
                    TRADE_EXECUTION_MANUAL_HOLD,
                    receipt.reason or f"{receipt.label} did not complete successfully.",
                )
            return -1
        return 1

    def update(self, now_ms: int | None = None) -> None:
        if self.terminal:
            return
        current_ms = int(self.bindings.now_ms() if now_ms is None else now_ms)
        if self.channel is not None and (
            bool(self.channel.closed_reason) or int(current_ms) >= int(self.channel.expires_at_ms)
        ):
            if self.commit_started or self.local_submitted or self.accept_queued:
                self._quarantine(
                    "session_expired",
                    "The trading session expired after offer submission.",
                )
            elif self.state in (
                TRADE_EXECUTION_CANCEL_WAIT,
                TRADE_EXECUTION_CANCEL_QUEUED,
                TRADE_EXECUTION_CANCEL_VERIFYING,
                TRADE_EXECUTION_CANCEL_HOLD,
            ):
                self._advance_cancel_closure(current_ms)
            else:
                self._hold_expired_precommit(current_ms)
            return
        if (
            not self.commit_started
            and not self.cancel_reason
            and self.state
            not in (
                TRADE_EXECUTION_CANCEL_WAIT,
                TRADE_EXECUTION_CANCEL_QUEUED,
                TRADE_EXECUTION_CANCEL_VERIFYING,
                TRADE_EXECUTION_CANCEL_HOLD,
            )
        ):
            central_reason = self._central_run_gate_reason("async")
            if central_reason:
                self.cancel(central_reason)
                return
        if self.state in (
            TRADE_EXECUTION_CANCEL_WAIT,
            TRADE_EXECUTION_CANCEL_QUEUED,
            TRADE_EXECUTION_CANCEL_VERIFYING,
            TRADE_EXECUTION_CANCEL_HOLD,
        ):
            self._refresh_cancel_claim(current_ms)
            if self.state == TRADE_EXECUTION_CANCEL_WAIT:
                window_observation = self.bindings.action_adapter.observe_trade_window(
                    self.request.peer_character_name,
                )
                if validate_window_observation(
                    window_observation,
                    self.request.peer_character_name,
                )[0]:
                    self.window_root_id = int(window_observation.root_frame_id)
                    self._begin_verified_cancel(
                        self.cancel_reason,
                        current_ms,
                        notify_peer=not self.cancel_message_started,
                    )
                    return
                expected_root = self.pending_request.window.root_frame_id if self.pending_request is not None else 0
                request_observation = self.bindings.action_adapter.observe_request(
                    self.request.peer_character_name,
                    expected_root,
                )
                if validate_request_observation(
                    request_observation,
                    self.request.peer_character_name,
                    expected_root,
                )[0]:
                    self._begin_verified_request_decline(
                        self.cancel_reason,
                        current_ms,
                        notify_peer=not self.cancel_message_started,
                        observation=request_observation,
                        expected_root_id=expected_root,
                    )
                    return
                if self._local_closure_surfaces_absent():
                    self._begin_notice_closure_wait(
                        self.cancel_reason,
                        current_ms,
                        notify_peer=not self.cancel_message_started,
                    )
                    return
                if int(current_ms) > self.cancel_deadline_ms:
                    self._hold_cancel(
                        "Cancellation is held because a queued action did not yield a verified matching window.",
                        current_ms,
                    )
                return
            if self.state == TRADE_EXECUTION_CANCEL_QUEUED:
                self._start_peer_cancel_notice(current_ms)
                receipt = self.action_receipt
                if receipt is None:
                    self._hold_cancel(
                        "Cancellation is held because its queued receipt is unavailable.",
                        current_ms,
                    )
                    return
                if not receipt.completed:
                    if int(current_ms) > self.cancel_deadline_ms:
                        self._hold_cancel(
                            "Cancellation is held because the queued receipt was not confirmed in time.",
                            current_ms,
                        )
                    return
                if not receipt.invoked or not receipt.success:
                    if self._local_closure_surfaces_absent():
                        self._finish_verified_closure(
                            self.cancel_reason or "Trading stopped before the exchange.",
                            current_ms,
                        )
                    else:
                        self._hold_cancel(
                            receipt.reason or "Cancellation is held because the game did not confirm the request.",
                            current_ms,
                        )
                    return
                self.cancel_deadline_ms = int(current_ms) + TRADE_WINDOW_DEADLINE_MS
                self.next_action_at_ms = int(current_ms)
                self._set_state(TRADE_EXECUTION_CANCEL_VERIFYING)
                return
            if self.state == TRADE_EXECUTION_CANCEL_VERIFYING:
                self._start_peer_cancel_notice(current_ms)
                captured_request = self.cancel_request
                if captured_request is not None:
                    captured_window = captured_request.window
                    request_observation = self.bindings.action_adapter.observe_request(
                        captured_window.peer_character_name,
                        captured_window.root_frame_id,
                    )
                    if validate_request_observation(
                        request_observation,
                        captured_window.peer_character_name,
                        captured_window.root_frame_id,
                    )[0]:
                        if int(current_ms) > self.cancel_deadline_ms:
                            self._hold_cancel(
                                "Cancellation is held because the pending request did not close in time.",
                                current_ms,
                            )
                        return
                    window_observation = self.bindings.action_adapter.observe_trade_window(
                        captured_window.peer_character_name,
                        captured_window.root_frame_id,
                    )
                    if self._local_closure_surfaces_absent():
                        self._finish_verified_closure(
                            self.cancel_reason or "Pending trade request was declined.",
                            current_ms,
                        )
                        return
                    if request_observation.root_frame_id > 0 or window_observation.root_frame_id > 0:
                        self._hold_cancel(
                            "Cancellation is held because a different or ambiguous trade interface remained open.",
                            current_ms,
                        )
                        return
                    self._hold_cancel(
                        "Cancellation is held because closure of the pending request was not verified.",
                        current_ms,
                    )
                    return
                captured = self.cancel_window
                if captured is None:
                    if not self._local_closure_surfaces_absent():
                        self._hold_cancel(
                            "Cancellation is held because a trade interface appeared while closure was pending.",
                            current_ms,
                        )
                        return
                    self._finish_verified_closure(
                        self.cancel_reason or "Trading stopped before the interfaces opened.",
                        current_ms,
                    )
                    return
                if int(current_ms) < self.next_action_at_ms:
                    return
                self.next_action_at_ms = int(current_ms) + 100
                observation = self.bindings.action_adapter.observe_trade_window(
                    captured.peer_character_name,
                    captured.root_frame_id,
                )
                if self._local_closure_surfaces_absent():
                    self._finish_verified_closure(
                        self.cancel_reason or "Verified trading window was cancelled before submission.",
                        current_ms,
                    )
                    return
                if observation.root_usable and observation.root_frame_id != captured.root_frame_id:
                    self._hold_cancel(
                        "Cancellation is held because a different trade window is open; it was not touched.",
                        current_ms,
                    )
                    return
                if int(current_ms) > self.cancel_deadline_ms:
                    self._hold_cancel(
                        "Cancellation is held because closure of the verified trade window was not observed in time.",
                        current_ms,
                    )
                return
            self._start_peer_cancel_notice(current_ms)
            return

        if self.state == TRADE_EXECUTION_PREPARE_REQUEST_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self.response_deadline_ms = current_ms + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                self._set_state(TRADE_EXECUTION_WAITING_PREPARED_PLAN)
            return
        if self.state == TRADE_EXECUTION_WAITING_PREPARED_PLAN:
            if int(current_ms) > self.response_deadline_ms:
                self._handle_precommit_response_timeout(
                    "The remote sender did not return an exact prepared plan in time.",
                    current_ms,
                )
            return
        if self.state == TRADE_EXECUTION_COORDINATOR_PLAN_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self.response_deadline_ms = current_ms + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                self._set_state(TRADE_EXECUTION_COORDINATOR_WAITING_CONSENT)
            return
        if self.state == TRADE_EXECUTION_RESPONDER_REJECTION_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self._terminal_skip(TRADE_EXECUTION_BLOCKED, self.reason)
            return
        if self.state == TRADE_EXECUTION_RESPONDER_CONSENT_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self.response_deadline_ms = current_ms + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                self._set_state(TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM)
            return
        if self.state == TRADE_EXECUTION_COORDINATOR_CONFIRM_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self.response_deadline_ms = current_ms + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                self._set_state(TRADE_EXECUTION_COORDINATOR_WAITING_READY)
            return
        if self.state in (
            TRADE_EXECUTION_COORDINATOR_WAITING_CONSENT,
            TRADE_EXECUTION_COORDINATOR_WAITING_READY,
            TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM,
        ):
            if int(current_ms) > self.response_deadline_ms:
                if self.state == TRADE_EXECUTION_RESPONDER_WAITING_CONFIRM:
                    self._handle_precommit_response_timeout(
                        "The coordinator did not confirm exact consent in time.",
                        current_ms,
                    )
                else:
                    self._handle_precommit_response_timeout(
                        "The peer did not complete exact plan consent in time.",
                        current_ms,
                    )
            return
        if self.state == TRADE_EXECUTION_RESPONDER_READY_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self._set_state(TRADE_EXECUTION_AGREED_START_ACTIONS)
            return
        if self.state == TRADE_EXECUTION_AGREED_START_ACTIONS:
            self._begin_actions_after_agreement(current_ms)
            return
        if self.state == TRADE_EXECUTION_OPEN_WINDOW_QUEUED:
            result = self._check_action_receipt(current_ms)
            if result == 1:
                deadline_ms = current_ms + TRADE_WINDOW_DEADLINE_MS
                if self.channel is not None:
                    deadline_ms = min(deadline_ms, int(self.channel.expires_at_ms))
                self.window_deadline_ms = deadline_ms
                self.window_root_id = 0
                self._set_state(TRADE_EXECUTION_WAITING_TRADE_WINDOW)
            return
        if self.state == TRADE_EXECUTION_WAITING_REQUEST:
            if int(current_ms) < self.next_action_at_ms:
                return
            self.next_action_at_ms = int(current_ms) + 100
            request_classification = self._observe_request_classification(
                self.request.peer_character_name,
            )
            window_classification = self._observe_window_classification(
                self.request.peer_character_name,
            )
            if request_classification.phase == TRADE_REQUEST_PHASE_PENDING:
                allowed, reason, local, peer = self._live_pair()
                if not allowed or local is None or peer is None:
                    self._hold_precommit_failure(
                        f"{reason or 'Fresh exact participant presence is unavailable.'} "
                        "Manual review is required because the incoming request cannot be verified safely.",
                        current_ms,
                        notify_peer=True,
                    )
                    return
                request_observation = self.bindings.action_adapter.observe_request(
                    self.request.peer_character_name,
                )
                self.pending_request = self._capture_request_identity(
                    request_observation,
                    local,
                    peer,
                )
                self._record_diagnostic_event(
                    "request_verified",
                    TRADE_EXECUTION_REQUEST_PENDING,
                    key=("request_verified",),
                    detail="Canonical full requester Caption and same-root request controls were verified.",
                )
                self._set_state(
                    TRADE_EXECUTION_REQUEST_PENDING,
                    "Exact incoming trade request observed before View.",
                )
                return
            clear_window_conflict = bool(
                window_classification.phase
                in (
                    TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                    TRADE_WINDOW_PHASE_PEER_SUBMITTED,
                    TRADE_WINDOW_PHASE_PEER_CHANGING,
                    TRADE_WINDOW_PHASE_TRANSITIONAL,
                    TRADE_WINDOW_PHASE_CONTRADICTORY,
                )
                and window_classification.reason_code != "window_request_controls_visible"
            )
            if request_classification.phase == TRADE_REQUEST_PHASE_CONTRADICTORY or clear_window_conflict:
                self._hold_precommit_failure(
                    "An unexpected, mismatched, ambiguous, or already-open trade interface is visible "
                    "before any exact request is viewed.",
                    current_ms,
                    notify_peer=True,
                )
                return
            if self.window_deadline_ms > 0 and int(current_ms) > self.window_deadline_ms:
                self._handle_precommit_failure(
                    "No verified incoming trade request appeared before the trade-window deadline.",
                    current_ms,
                    notify_peer=True,
                )
            return
        if self.state == TRADE_EXECUTION_REQUEST_PENDING:
            if int(current_ms) < self.next_action_at_ms:
                return
            self.next_action_at_ms = int(current_ms) + 100
            pending = self.pending_request
            if pending is None:
                self._hold_cancel(
                    "The captured incoming trade request identity is unavailable; manual review is required.",
                    current_ms,
                )
                return
            request_classification = self._observe_request_classification(
                self.request.peer_character_name,
                pending.window.root_frame_id,
            )
            window_classification = self._observe_window_classification(
                self.request.peer_character_name,
            )
            if request_classification.phase != TRADE_REQUEST_PHASE_PENDING:
                if request_classification.phase == TRADE_REQUEST_PHASE_ABSENT:
                    self._handle_precommit_failure(
                        "The incoming trade request closed before it could be viewed.",
                        current_ms,
                        notify_peer=True,
                    )
                    return
                if request_classification.phase == TRADE_REQUEST_PHASE_LOADING:
                    if window_classification.phase in (
                        TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                        TRADE_WINDOW_PHASE_PEER_SUBMITTED,
                        TRADE_WINDOW_PHASE_PEER_CHANGING,
                        TRADE_WINDOW_PHASE_TRANSITIONAL,
                    ) or (
                        window_classification.phase == TRADE_WINDOW_PHASE_CONTRADICTORY
                        and window_classification.reason_code != "window_request_controls_visible"
                    ):
                        self._hold_precommit_failure(
                            "An unexpected trade interface appeared while the incoming request was initializing.",
                            current_ms,
                            notify_peer=True,
                        )
                        return
                    if self.window_deadline_ms > 0 and int(current_ms) > self.window_deadline_ms:
                        self._handle_precommit_failure(
                            "The incoming trade request did not become stable before View.",
                            current_ms,
                            notify_peer=True,
                        )
                    return
                self._hold_precommit_failure(
                    request_classification.reason
                    or "The incoming trade request changed before View; no button was clicked.",
                    current_ms,
                    notify_peer=True,
                )
                return
            request_observation = self.bindings.action_adapter.observe_request(
                self.request.peer_character_name,
                pending.window.root_frame_id,
            )
            allowed, reason, local, peer = self._live_pair()
            if not allowed or local is None or peer is None:
                self._hold_precommit_failure(
                    f"{reason} Manual review is required because the incoming request changed before View.",
                    current_ms,
                    notify_peer=True,
                )
                return
            fresh_pending = self._capture_request_identity(
                request_observation,
                local,
                peer,
            )
            if (
                not self._captured_window_matches(pending.window, local, peer)
                or int(fresh_pending.view_frame_id) != int(pending.view_frame_id)
                or int(fresh_pending.caption_frame_id) != int(pending.caption_frame_id)
                or int(fresh_pending.decline_frame_id) != int(pending.decline_frame_id)
            ):
                self._hold_precommit_failure(
                    "The exact incoming trade request identity changed before View; no button was clicked.",
                    current_ms,
                    notify_peer=True,
                )
                return
            self.pending_request = fresh_pending
            self._record_diagnostic_event(
                "view_queued",
                TRADE_EXECUTION_VIEW_REQUEST_QUEUED,
                key=("view_queued",),
                detail="Single View click queued after fresh exact same-root request revalidation.",
            )
            receipt = self.bindings.action_adapter.queue_view_request(
                self.request.peer_character_name,
                self._action_live_gate,
                expected_root_id=fresh_pending.window.root_frame_id,
            )
            self._start_action(
                receipt,
                TRADE_EXECUTION_VIEW_REQUEST_QUEUED,
                current_ms,
            )
            return
        if self.state == TRADE_EXECUTION_VIEW_REQUEST_QUEUED:
            result = self._check_action_receipt(
                current_ms,
                defer_failure=True,
            )
            if result == 1:
                deadline_ms = current_ms + TRADE_WINDOW_DEADLINE_MS
                if self.channel is not None:
                    deadline_ms = min(deadline_ms, int(self.channel.expires_at_ms))
                self.window_deadline_ms = deadline_ms
                self._set_state(TRADE_EXECUTION_WAITING_TRADE_WINDOW)
            elif result == -1:
                receipt = self.action_receipt
                if receipt is not None and not receipt.completed:
                    self._hold_precommit_failure(
                        self.reason or "The queued View action did not confirm completion; manual review is required.",
                        current_ms,
                        notify_peer=True,
                    )
                    return
                self._handle_precommit_failure(
                    self.reason or "The incoming trade request could not be viewed safely.",
                    current_ms,
                    notify_peer=True,
                    allow_opened_close=False,
                )
            return
        if self.state == TRADE_EXECUTION_WAITING_TRADE_WINDOW:
            if int(current_ms) < self.next_action_at_ms:
                return
            self.next_action_at_ms = int(current_ms) + 100
            if self.window_deadline_ms <= 0:
                self.window_deadline_ms = int(current_ms) + TRADE_WINDOW_DEADLINE_MS
            window_classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if window_classification.phase in (
                TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                TRADE_WINDOW_PHASE_PEER_SUBMITTED,
            ):
                allowed, live_reason, _local, _peer = self._live_pair()
                if not allowed:
                    self._hold_precommit_failure(
                        f"{live_reason} Manual review is required because the live "
                        "participant or map changed before trade actions.",
                        current_ms,
                        notify_peer=True,
                    )
                    return
                if (
                    self.window_peer_submitted_seen
                    and window_classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED
                ):
                    self._handle_precommit_failure(
                        "The peer's submitted-offer field changed while the trade window was opening.",
                        current_ms,
                        notify_peer=True,
                    )
                    return
                observation = self.bindings.action_adapter.observe_trade_window(
                    self.request.peer_character_name,
                    self.window_root_id,
                )
                self.window_root_id = int(observation.root_frame_id)
                self.pending_request = None
                self._record_diagnostic_event(
                    "window_verified",
                    TRADE_EXECUTION_WAITING_TRADE_WINDOW,
                    key=("window_verified",),
                    detail="Exact same-root trade window and canonical partner state were verified.",
                )
                self._start_window_ready_receipt(
                    current_ms,
                    self.window_root_id,
                )
                return
            if window_classification.phase == TRADE_WINDOW_PHASE_PEER_CHANGING:
                self._handle_precommit_failure(
                    "The peer offer entered a changing phase before trade-window readiness was verified.",
                    current_ms,
                    notify_peer=True,
                )
                return
            expected_request_root = self.pending_request.window.root_frame_id if self.pending_request is not None else 0
            request_classification = self._observe_request_classification(
                self.request.peer_character_name,
                expected_request_root,
            )
            if self.pending_request is not None and request_classification.phase == TRADE_REQUEST_PHASE_PENDING:
                if int(current_ms) > self.window_deadline_ms:
                    self._handle_precommit_failure(
                        "The incoming trade request remained in the pre-View phase after View timed out.",
                        current_ms,
                        notify_peer=True,
                    )
                return
            if window_classification.phase == TRADE_WINDOW_PHASE_CONTRADICTORY:
                self._hold_precommit_failure(
                    window_classification.reason
                    or "The trade window did not show the exact post-View partner phase; no trade action was taken.",
                    current_ms,
                    notify_peer=True,
                )
                return
            if int(current_ms) > self.window_deadline_ms:
                self._handle_precommit_failure(
                    "A verified trade window with the exact partner did not open in time.",
                    current_ms,
                    notify_peer=True,
                )
            return
        if self.state == TRADE_EXECUTION_WINDOW_READY_SENDING:
            if not self._window_ready_channel_active(current_ms):
                self._fail_window_readiness(
                    "The exact trading channel or local claim ended while sending window readiness.",
                    current_ms,
                )
                return
            if self.window_deadline_ms > 0 and int(current_ms) > self.window_deadline_ms:
                self._fail_window_readiness(
                    "Trade-window readiness did not complete before the deadline.",
                    current_ms,
                )
                return
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if classification.phase not in (
                TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                TRADE_WINDOW_PHASE_PEER_SUBMITTED,
            ) or (self.window_peer_submitted_seen and classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED):
                self._fail_window_readiness(
                    classification.reason
                    or "The trade window changed before the local readiness receipt was delivered.",
                    current_ms,
                )
                return
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self.local_window_ready_delivered = True
                self._set_state(
                    TRADE_EXECUTION_WAITING_PEER_WINDOW_READY,
                    "Waiting for the peer's explicit trade-window readiness receipt.",
                )
                self._promote_window_ready_if_bilateral(current_ms)
            return
        if self.state == TRADE_EXECUTION_WAITING_PEER_WINDOW_READY:
            if not self._window_ready_channel_active(current_ms):
                self._fail_window_readiness(
                    "The exact trading channel or local claim ended before the peer confirmed window readiness.",
                    current_ms,
                )
                return
            if self.window_deadline_ms > 0 and int(current_ms) > self.window_deadline_ms:
                self._fail_window_readiness(
                    "Both sides did not confirm trade-window readiness before the deadline.",
                    current_ms,
                )
                return
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if classification.phase not in (
                TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                TRADE_WINDOW_PHASE_PEER_SUBMITTED,
            ) or (self.window_peer_submitted_seen and classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED):
                self._fail_window_readiness(
                    classification.reason
                    or "The verified trade window changed while waiting for the peer readiness receipt.",
                    current_ms,
                )
                return
            if self.peer_window_ready:
                self._promote_window_ready_if_bilateral(current_ms)
            return
        if self.state == TRADE_EXECUTION_WINDOW_READY:
            if not self._window_ready_active(current_ms):
                self._handle_precommit_failure(
                    "Both sides are no longer confirmed ready on the exact trade channel.",
                    current_ms,
                )
                return
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            receiver_allowed = (
                TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,
                TRADE_WINDOW_PHASE_PEER_SUBMITTED,
            )
            allowed_phases = (
                receiver_allowed
                if self.request.local_role == TRADE_ROLE_RECEIVER
                else (TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED,)
            )
            if classification.phase not in allowed_phases:
                if classification.waitable and (
                    self.window_deadline_ms <= 0 or int(current_ms) <= int(self.window_deadline_ms)
                ):
                    self.next_action_at_ms = max(
                        int(self.next_action_at_ms),
                        int(current_ms) + TRADE_OFFER_OBSERVE_INTERVAL_MS,
                    )
                    return
                self._handle_precommit_failure(
                    (
                        f"The verified trade window changed before offering: {classification.reason}"
                        if classification.reason
                        else "The verified trade window changed before offering."
                    ),
                    current_ms,
                )
                return
            if int(current_ms) < self.next_action_at_ms:
                return
            if self.request.local_role == TRADE_ROLE_SENDER and self.request.batch.items:
                self.offer_index = 0
                self._set_state(TRADE_EXECUTION_OFFERING)
            elif self.request.local_role == TRADE_ROLE_SENDER:
                self._set_state(TRADE_EXECUTION_SUBMITTING)
            else:
                deadline_ms = int(current_ms) + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                if self.window_deadline_ms > 0:
                    deadline_ms = min(deadline_ms, int(self.window_deadline_ms))
                if self.channel is not None:
                    deadline_ms = min(deadline_ms, int(self.channel.expires_at_ms))
                self.response_deadline_ms = deadline_ms
                self.next_action_at_ms = 0
                self._set_state(
                    TRADE_EXECUTION_WAITING_SENDER_SUBMIT,
                    "Waiting for the sender's authenticated submission and exact submitted-partner UI.",
                )
            return
        if self.state == TRADE_EXECUTION_OFFERING:
            if int(current_ms) < self.next_action_at_ms:
                return
            self._start_offer_action(current_ms)
            return
        if self.state == TRADE_EXECUTION_OFFER_QUEUED:
            result = self._check_action_receipt(
                current_ms,
                precommit_failure=True,
            )
            if result != 1:
                return
            if self.offer_observe_started_at_ms <= 0:
                item_id = int(self.pending_offer_item_id)
                model_id = int(self.pending_offer_model_id)
                planned_quantity = int(self.pending_offer_quantity)
                if (
                    item_id <= 0
                    or planned_quantity <= 0
                    or item_id in self.staged_offer_item_ids
                    or item_id in self.offered_item_ids
                ):
                    self._handle_precommit_failure(
                        "Offered item identity could not be revalidated after the action.",
                        current_ms,
                    )
                    return
                self.staged_offer_item_ids.append(item_id)
                self.staged_offer_quantities[item_id] = planned_quantity
                self.staged_offer_model_ids[item_id] = model_id
                self.pending_offer_item_id = 0
                self.pending_offer_model_id = 0
                self.pending_offer_quantity = 0
                self._record_diagnostic_event(
                    "offer_native_result",
                    TRADE_EXECUTION_OFFER_QUEUED,
                    key=("offer_native_result", self.offer_index),
                    detail="Native offer returned success and was staged once for later primary verification.",
                    model_id=model_id,
                    planned_quantity=planned_quantity,
                    elapsed_ms=max(0, int(current_ms) - self.action_started_at_ms),
                )
                self.offer_index += 1
                if self.offer_index < len(self.request.batch.items):
                    self.next_action_at_ms = int(current_ms) + TRADE_OFFER_STEP_DELAY_MS
                    self._set_state(TRADE_EXECUTION_OFFERING)
                    return
                observe_deadline_ms = int(current_ms) + TRADE_ACTION_RECEIPT_DEADLINE_MS
                if self.window_deadline_ms > 0:
                    observe_deadline_ms = min(observe_deadline_ms, int(self.window_deadline_ms))
                if self.channel is not None:
                    observe_deadline_ms = min(observe_deadline_ms, int(self.channel.expires_at_ms))
                self.offer_observe_started_at_ms = int(current_ms)
                self.offer_observe_deadline_ms = observe_deadline_ms
                self.next_action_at_ms = int(current_ms) + TRADE_OFFER_SETTLE_MS
                self._record_diagnostic_event(
                    "offer_settle_wait",
                    TRADE_EXECUTION_OFFER_QUEUED,
                    key=("offer_settle_wait",),
                    detail="One bounded settling delay started after every planned stack was staged; no item will be offered again.",
                    model_id=model_id,
                    planned_quantity=planned_quantity,
                )
                return
            if int(current_ms) < self.next_action_at_ms:
                return
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if classification.phase != TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED:
                if classification.waitable and int(current_ms) <= self.offer_observe_deadline_ms:
                    self.next_action_at_ms = int(current_ms) + TRADE_OFFER_OBSERVE_INTERVAL_MS
                    return
                self._handle_precommit_failure(
                    classification.reason or "The verified trade window changed while observing the local offer.",
                    current_ms,
                )
                return
            if not self.staged_offer_item_ids:
                self._handle_precommit_failure(
                    "No staged planned item offers remained to verify.",
                    current_ms,
                )
                return
            debug_enabled = self._debug_logging_enabled()
            elapsed_ms = max(0, int(current_ms) - self.action_started_at_ms)
            missing_item_ids: list[int] = []
            for staged_index, staged_item_id in enumerate(self.staged_offer_item_ids):
                primary_offered = bool(self.bindings.action_adapter.is_item_offered(int(staged_item_id)))
                secondary_offered: bool | None = None
                if debug_enabled:
                    secondary_offered = bool(self.bindings.action_adapter.is_item_offered_in_trade(int(staged_item_id)))
                staged_model_id = int(self.staged_offer_model_ids.get(int(staged_item_id), 0))
                staged_quantity = int(self.staged_offer_quantities.get(int(staged_item_id), 0))
                self._record_diagnostic_event(
                    "offer_observe",
                    TRADE_EXECUTION_OFFER_QUEUED,
                    key=("offer_observe", staged_index, staged_item_id, primary_offered, secondary_offered),
                    detail="Bounded nonmutating observation of the existing offered-item state.",
                    model_id=staged_model_id,
                    planned_quantity=staged_quantity,
                    elapsed_ms=elapsed_ms,
                    primary_flag=primary_offered,
                    secondary_flag=secondary_offered,
                )
                if secondary_offered is not None and secondary_offered != primary_offered:
                    self._record_diagnostic_event(
                        "offer_flag_discrepancy",
                        TRADE_EXECUTION_OFFER_QUEUED,
                        key=("offer_flag_discrepancy", staged_index, staged_item_id),
                        detail="Primary and secondary offered-item flags differed; secondary flag is diagnostic only.",
                        model_id=staged_model_id,
                        planned_quantity=staged_quantity,
                        elapsed_ms=elapsed_ms,
                        primary_flag=primary_offered,
                        secondary_flag=secondary_offered,
                    )
                if not primary_offered:
                    missing_item_ids.append(int(staged_item_id))
            if missing_item_ids:
                if int(current_ms) >= self.offer_observe_deadline_ms:
                    self._handle_precommit_failure(
                        "The planned item offer was not observed in PyTrade before the bounded verify deadline; "
                        "no reoffer or submission was attempted.",
                        current_ms,
                    )
                    return
                self.next_action_at_ms = int(current_ms) + TRADE_OFFER_OBSERVE_INTERVAL_MS
                return
            if self.offer_observe_deadline_ms > 0 and int(current_ms) > self.offer_observe_deadline_ms:
                self._handle_precommit_failure(
                    "The offered-item observation completed after the bounded action deadline; submission was not "
                    "attempted.",
                    current_ms,
                )
                return
            for staged_item_id in self.staged_offer_item_ids:
                verified_item_id = int(staged_item_id)
                verified_quantity = int(self.staged_offer_quantities.get(verified_item_id, 0))
                self.offered_item_quantities[verified_item_id] = (
                    self.offered_item_quantities.get(verified_item_id, 0) + verified_quantity
                )
                if verified_item_id not in self.offered_item_ids:
                    self.offered_item_ids.append(verified_item_id)
            self.staged_offer_item_ids.clear()
            self.staged_offer_quantities.clear()
            self.staged_offer_model_ids.clear()
            self.offer_observe_started_at_ms = 0
            self.offer_observe_deadline_ms = 0
            self.offer_flags_observed = False
            self.next_action_at_ms = int(current_ms) + TRADE_SUBMIT_DELAY_MS
            self._set_state(TRADE_EXECUTION_VERIFY_OFFER)
            return
        if self.state == TRADE_EXECUTION_VERIFY_OFFER:
            if int(current_ms) < self.next_action_at_ms:
                return
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if (
                classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED
                and self.request.local_role == TRADE_ROLE_SENDER
            ):
                pass
            elif classification.waitable and int(current_ms) <= int(self.window_deadline_ms):
                self.next_action_at_ms = int(current_ms) + TRADE_OFFER_OBSERVE_INTERVAL_MS
                return
            else:
                self._handle_precommit_failure(
                    (
                        f"The verified trade window changed before submission: {classification.reason}"
                        if classification.reason
                        else "The verified trade window changed before submission."
                    ),
                    current_ms,
                )
                return
            if not self._verify_all_offered_items():
                self._handle_precommit_failure(
                    "The local offer does not contain every planned item; submission was not attempted.",
                    current_ms,
                )
                return
            self._set_state(TRADE_EXECUTION_SUBMITTING)
            return
        if self.state == TRADE_EXECUTION_SUBMITTING:
            if int(current_ms) < self.next_action_at_ms:
                return
            self._start_submit_action(current_ms)
            return
        if self.state == TRADE_EXECUTION_SUBMIT_QUEUED:
            self._advance_submit_action_receipt(current_ms)
            if self.terminal:
                return
            result = self._check_action_receipt(current_ms, after_submit=True)
            if result != 1:
                return
            self.local_submitted = True
            self._record_diagnostic_event(
                "submit_native_result",
                TRADE_EXECUTION_SUBMIT_QUEUED,
                key=("submit_native_result",),
                detail="Single native offer submission completed successfully.",
            )
            self._start_submit_receipt(current_ms)
            return
        if self.state == TRADE_EXECUTION_SUBMIT_RECEIPT_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self.response_deadline_ms = current_ms + TRADE_PROTOCOL_RESPONSE_DEADLINE_MS
                self._set_state(TRADE_EXECUTION_WAITING_PEER_SUBMIT)
            return
        if self.state == TRADE_EXECUTION_WAITING_SENDER_SUBMIT:
            if self.request.local_role != TRADE_ROLE_RECEIVER:
                self._handle_precommit_failure(
                    "Only the intended receiver may wait for the sender-first submission phase.",
                    current_ms,
                )
                return
            if not self._window_ready_active(current_ms):
                self._handle_precommit_failure(
                    "Both sides are no longer confirmed ready while waiting for sender submission.",
                    current_ms,
                )
                return
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if classification.phase == TRADE_WINDOW_PHASE_PEER_SUBMITTED:
                self.window_peer_submitted_seen = True
            elif classification.phase == TRADE_WINDOW_PHASE_OPEN_UNSUBMITTED:
                if self.window_peer_submitted_seen:
                    self._handle_precommit_failure(
                        "The previously verified sender submitted-offer field disappeared before receiver submission.",
                        current_ms,
                    )
                    return
            elif classification.phase == TRADE_WINDOW_PHASE_PEER_CHANGING:
                self._handle_precommit_failure(
                    "The sender offer entered a changing state before receiver submission; no stale offer was accepted.",
                    current_ms,
                )
                return
            elif classification.phase in (
                TRADE_WINDOW_PHASE_ABSENT,
                TRADE_WINDOW_PHASE_CONTRADICTORY,
            ):
                self._handle_precommit_failure(
                    classification.reason
                    or "The exact sender-submitted trade window changed before receiver submission.",
                    current_ms,
                )
                return
            if (
                classification.phase == TRADE_WINDOW_PHASE_PEER_SUBMITTED
                and self.peer_submitted
                and self._window_ready_active(current_ms)
            ):
                self.next_action_at_ms = int(current_ms) + TRADE_SUBMIT_DELAY_MS
                self._record_diagnostic_event(
                    "sender_submission_verified",
                    TRADE_EXECUTION_WAITING_SENDER_SUBMIT,
                    key=("sender_submission_verified",),
                    detail="Authenticated sender submission receipt and exact same-root submitted UI were both verified.",
                )
                self._set_state(
                    TRADE_EXECUTION_SUBMITTING,
                    "Sender submission was independently verified; receiver may prepare its own submission.",
                )
                return
            if self.response_deadline_ms > 0 and int(current_ms) > self.response_deadline_ms:
                self._handle_precommit_failure(
                    "The sender did not provide both an authenticated submission receipt and exact submitted-partner UI "
                    "before the receiver submission deadline; no receiver offer was submitted.",
                    current_ms,
                )
            return
        if self.state == TRADE_EXECUTION_WAITING_PEER_SUBMIT:
            classification = self._observe_window_classification(
                self.request.peer_character_name,
                self.window_root_id,
            )
            if classification.phase == TRADE_WINDOW_PHASE_PEER_CHANGING:
                self._quarantine(
                    "peer_changed_after_submit",
                    "The peer changed the submitted offer after local submission; reconcile manually.",
                )
                return
            if classification.phase in (
                TRADE_WINDOW_PHASE_ABSENT,
                TRADE_WINDOW_PHASE_CONTRADICTORY,
            ):
                self._quarantine(
                    "peer_window_after_submit",
                    classification.reason or "The verified trade window is no longer exact after local submission.",
                )
                return
            if (
                classification.phase == TRADE_WINDOW_PHASE_PEER_SUBMITTED
                and self.peer_submitted
                and self._window_ready_active(current_ms)
            ):
                self._record_diagnostic_event(
                    "bilateral_submitted",
                    TRADE_EXECUTION_WAITING_PEER_SUBMIT,
                    key=("bilateral_submitted",),
                    detail="Local and authenticated peer offer submissions plus exact submitted UI were verified.",
                )
                self._start_accept(current_ms)
                return
            if self.window_peer_submitted_seen and classification.phase != TRADE_WINDOW_PHASE_PEER_SUBMITTED:
                self._quarantine(
                    "peer_submitted_field_changed",
                    "The previously verified submitted-partner field changed after local submission.",
                )
                return
            if self.response_deadline_ms > 0 and int(current_ms) > self.response_deadline_ms:
                self._quarantine(
                    "peer_submit_timeout",
                    "The peer did not confirm both exact offer submission and submitted-partner UI after local submit; "
                    "no accept was attempted.",
                )
            return
        if self.state == TRADE_EXECUTION_ACCEPT_QUEUED:
            result = self._check_action_receipt(current_ms, after_submit=True)
            if result != 1:
                return
            self._record_diagnostic_event(
                "accept_native_result",
                TRADE_EXECUTION_ACCEPT_QUEUED,
                key=("accept_native_result",),
                detail="Single native trade acceptance completed successfully.",
            )
            self.completion_deadline_ms = current_ms + TRADE_TRADE_COMPLETION_DEADLINE_MS
            self.next_action_at_ms = current_ms + TRADE_COMPLETION_SETTLE_MS
            self._set_state(TRADE_EXECUTION_WAITING_TRADE_COMPLETION)
            return
        if self.state == TRADE_EXECUTION_WAITING_TRADE_COMPLETION:
            if int(current_ms) < self.next_action_at_ms:
                return
            self.next_action_at_ms = int(current_ms) + 150
            if self._verified_closure_surfaces_absent():
                self._record_local_closure(
                    int(current_ms),
                    verified=True,
                )
                if self.outcome_observe_deadline_ms <= 0:
                    self.outcome_observe_deadline_ms = int(current_ms) + TRADE_OUTCOME_OBSERVE_DEADLINE_MS
                self._record_diagnostic_event(
                    "trade_window_closed",
                    TRADE_EXECUTION_WAITING_TRADE_COMPLETION,
                    key=("trade_window_closed",),
                    detail="The exact trade request and window surfaces closed after acceptance; observing the outcome.",
                )
                self._capture_and_start_outcome_receipt(int(current_ms))
                return
            if int(current_ms) > self.completion_deadline_ms:
                self._quarantine(
                    "trade_completion_timeout",
                    "The trade window did not close after the single accept action.",
                )
            return
        if self.state == TRADE_EXECUTION_OUTCOME_RECEIPT_SENDING:
            if self.channel is not None and not self.channel.has_pending_outgoing_message:
                self._set_state(TRADE_EXECUTION_WAITING_PEER_OUTCOME)
            return
        if self.state == TRADE_EXECUTION_WAITING_PEER_OUTCOME:
            if self.peer_outcome_receipt is not None:
                self._reconcile_outcomes(current_ms)
                return
            if int(current_ms) > self.response_deadline_ms:
                self._quarantine(
                    "peer_outcome_timeout",
                    "The peer did not provide a fresh bilateral outcome receipt.",
                )
            return


def status_payload(controller: TradeExecutionController) -> dict[str, object]:
    return {
        "state": controller.state,
        "terminal": controller.terminal,
        "reason": controller.reason,
        "primary_failure_reason": controller.primary_failure_reason,
        "primary_failure_code": controller.primary_failure_code,
        "primary_failure_stage": controller.primary_failure_stage,
        "secondary_outcome_reason": controller.secondary_outcome_reason,
        "local_closure_observed": controller.local_closure_observed,
        "bilateral_closure_confirmed": controller.bilateral_closure_confirmed,
        "session_id": controller.request.session_id,
        "txn_id": controller.request.txn_id,
        "batch_index": int(controller.request.batch.batch_index),
        "window_root_id": controller.window_root_id,
        "storage_withdrawal_required": controller.storage_withdrawal_required,
    }


def is_trade_terminal_state(state: str) -> bool:
    return state in TRADE_TERMINAL_STATES
