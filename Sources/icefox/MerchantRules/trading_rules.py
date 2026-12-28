"""Canonical Merchant Rules trading records without runtime dependencies.

Rules reference logical participant slots. Real account and character bindings
stay in live profiles and are removed from shareable profile exports.
"""

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from hashlib import md5
import re
from typing import Any
from typing import Literal
from typing import TypeGuard

TRADE_MODE_ALL = "trade_all"
TRADE_MODE_KEEP_QUANTITY = "keep_quantity"
TRADE_MODE_SEND_QUANTITY = "send_quantity"
TRADE_MODE_RESTOCK_TARGET = "restock_target_quantity"

TradeMode = Literal[
    "trade_all",
    "keep_quantity",
    "send_quantity",
    "restock_target_quantity",
]

TRADE_MODES: tuple[str, ...] = (
    TRADE_MODE_ALL,
    TRADE_MODE_KEEP_QUANTITY,
    TRADE_MODE_SEND_QUANTITY,
    TRADE_MODE_RESTOCK_TARGET,
)

TRADE_MODE_LABELS: dict[str, str] = {
    TRADE_MODE_ALL: "Trade All",
    TRADE_MODE_KEEP_QUANTITY: "Keep Quantity",
    TRADE_MODE_SEND_QUANTITY: "Send Quantity",
    TRADE_MODE_RESTOCK_TARGET: "Restock to Target Quantity",
}

TRADE_ENDPOINT_ACCOUNT_CURRENT = "account_current_character"
TRADE_ENDPOINT_EXACT_CHARACTER = "exact_character"

TRADE_ENDPOINT_KINDS: tuple[str, ...] = (
    TRADE_ENDPOINT_ACCOUNT_CURRENT,
    TRADE_ENDPOINT_EXACT_CHARACTER,
)

TRADE_LOCATION_INVENTORY = "inventory"
TRADE_LOCATION_XUNLAI = "xunlai"
TRADE_LOCATION_MATERIAL_STORAGE = "material_storage"

TRADE_ALLOWED_STORAGE_LOCATIONS: tuple[str, ...] = (TRADE_LOCATION_XUNLAI,)

TRADE_LOCAL_ACCOUNT_SLOT = "local_account"
TRADE_MAX_CARRIED_GOLD = 100_000
TRADE_DEFAULT_MAX_OFFER_STACKS = 7

TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER = "sender_to_receiver"
TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER = "receiver_to_sender"
TRADE_GOLD_DIRECTIONS: tuple[str, ...] = (
    TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER,
    TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER,
)

TRADE_TRUST_SCHEMA = "merchant_rules_trading_trust_v1"
TRADE_PRIVATE_TRUST_PROFILE_KEYS: tuple[str, ...] = (
    "trade_trusted_coordinators",
    "trading_trusted_coordinators",
    "trade_trust_state",
    "central_run_context",
)
TRADE_CENTRAL_RUN_MAX_TTL_MS = 300_000
TRADE_CENTRAL_CONTROL_TTL_MS = 20_000
TRADE_CENTRAL_ADMISSION_TIMEOUT_MS = 15_000
TRADE_CENTRAL_PAIR_ADMISSION_TIMEOUT_MS = 15_000
TRADE_CENTRAL_PAIR_RESULT_TIMEOUT_MS = 45_000
TRADE_CENTRAL_MAX_PAIR_ATTEMPTS = 64
TRADE_CENTRAL_MAX_COMPLETED_RUNS = 256
TRADE_CENTRAL_MAX_SEQUENCE = 1_000_000

_SLOT_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_RULE_ID_PATTERN = re.compile(r"[^A-Za-z0-9_.-]+")
_ACCOUNT_DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class TradeItemRule:
    model_id: int
    mode: str = TRADE_MODE_SEND_QUANTITY
    quantity: int = 0
    from_xunlai: bool = False


@dataclass(frozen=True)
class TradeRule:
    rule_id: str = ""
    name: str = ""
    enabled: bool = False
    sender_slot: str = TRADE_LOCAL_ACCOUNT_SLOT
    receiver_slot: str = ""
    items: tuple[TradeItemRule, ...] = field(default_factory=tuple)
    gold_amount: int = 0
    gold_direction: str = TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
    sender_slots: tuple[str, ...] = field(default_factory=tuple)
    receiver_slots: tuple[str, ...] = field(default_factory=tuple)

    @property
    def has_requests(self) -> bool:
        return bool(self.items) or self.gold_amount > 0

    @property
    def is_gold_only(self) -> bool:
        return not self.items and self.gold_amount > 0


@dataclass(frozen=True)
class TradeParticipantBinding:
    slot_id: str
    account_key: str = ""
    endpoint_kind: str = TRADE_ENDPOINT_ACCOUNT_CURRENT
    character_name: str = ""

    @property
    def is_resolved(self) -> bool:
        if not self.account_key:
            return False
        if self.endpoint_kind == TRADE_ENDPOINT_EXACT_CHARACTER:
            return bool(self.character_name)
        return True


@dataclass(frozen=True)
class TradeResolvedParticipant:
    slot_id: str
    account_key: str
    character_name: str
    endpoint_kind: str
    is_local: bool


@dataclass(frozen=True)
class TrustedCoordinatorPermission:
    """One local account-owned coordinator trust entry without raw account text."""

    account_digest: str
    allow_gold: bool = False
    allow_xunlai: bool = False


@dataclass(frozen=True)
class TradeCentralPairSpec:
    """One immutable expanded rule pair in deterministic coordinator order."""

    pair_index: int
    pair_id: str
    rule_id: str
    sender_slot: str
    receiver_slot: str
    sender_account_key: str
    receiver_account_key: str


@dataclass(frozen=True)
class TradeRunEffectiveContext:
    """Immutable local run snapshot; this never replaces saved profile state."""

    run_id: str
    generation: int
    run_digest: str
    coordinator_account_key: str
    coordinator_character_name: str
    local_account_key: str
    local_character_name: str
    rules: tuple[TradeRule, ...]
    participant_bindings: tuple[TradeParticipantBinding, ...]
    pair_specs: tuple[TradeCentralPairSpec, ...]
    expires_at_ms: int
    accepted_at_ms: int
    allow_gold: bool
    allow_xunlai: bool


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _safe_int(value: object, default: int = 0) -> int:
    if _is_int(value):
        return int(value)
    return default


def _safe_quantity(value: object) -> int:
    return max(0, _safe_int(value, 0))


def normalize_trade_endpoint_kind(raw_value: object) -> str:
    value = str(raw_value or "").strip()
    if value in TRADE_ENDPOINT_KINDS:
        return value
    return TRADE_ENDPOINT_ACCOUNT_CURRENT


def normalize_trade_mode(raw_value: object) -> str:
    value = str(raw_value or "").strip()
    if value in TRADE_MODES:
        return value
    return TRADE_MODE_SEND_QUANTITY


def normalize_trade_gold_direction(raw_value: object) -> str:
    value = str(raw_value or "").strip()
    if value in TRADE_GOLD_DIRECTIONS:
        return value
    return TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER


def normalize_trade_rule_name(raw_value: object) -> str:
    value = " ".join(str(raw_value or "").split())
    return value[:80]


def normalize_trade_slot(raw_value: object) -> str:
    value = str(raw_value or "").strip()
    if value == TRADE_LOCAL_ACCOUNT_SLOT:
        return value
    if not value:
        return ""
    if _SLOT_PATTERN.fullmatch(value):
        return value
    cleaned = _RULE_ID_PATTERN.sub("_", value).strip("._-")
    return cleaned[:64]


def normalize_trade_rule_id(raw_value: object) -> str:
    value = _RULE_ID_PATTERN.sub("-", str(raw_value or "").strip()).strip("-.")
    return value[:72]


def make_trade_rule_id(index: int, seed: object = "") -> str:
    digest = md5((str(seed) + ":" + str(index)).encode("utf-8")).hexdigest()[:8]
    return f"trade-{index + 1}-{digest}"


def _ensure_unique_rule_id(rule_id: str, seen_ids: set[str], fallback: str) -> str:
    base = rule_id or fallback
    candidate = base
    suffix = 2
    while candidate in seen_ids:
        candidate = f"{base}-{suffix}"
        suffix += 1
    seen_ids.add(candidate)
    return candidate


def _normalize_trade_slot_list(
    raw_value: object,
    *,
    fallback_slot: str,
) -> tuple[str, ...]:
    if raw_value is None or (isinstance(raw_value, (list, tuple)) and len(raw_value) == 0 and bool(fallback_slot)):
        raw_slots: object = (fallback_slot,)
    elif isinstance(raw_value, (list, tuple)):
        raw_slots = raw_value
    else:
        raw_slots = (raw_value,)
    normalized: list[str] = []
    for raw_slot in raw_slots:
        slot = normalize_trade_slot(raw_slot)
        if slot and slot not in normalized:
            normalized.append(slot)
    return tuple(normalized)


def _coerce_mapping(entry: object, *, label: str) -> Mapping[str, object]:
    if isinstance(entry, Mapping):
        return entry
    if isinstance(entry, (TradeRule, TradeItemRule, TradeParticipantBinding)):
        return {field_name: getattr(entry, field_name) for field_name in entry.__dataclass_fields__}
    raise ValueError(f"Merchant Rules {label} entries must be objects.")


def normalize_trade_item_rules(raw_items: object) -> tuple[TradeItemRule, ...]:
    if raw_items is None:
        return ()
    if not isinstance(raw_items, (list, tuple)):
        raise ValueError("Merchant Rules trade rule items must be a list.")

    normalized: list[TradeItemRule] = []
    seen_model_ids: set[int] = set()
    for raw_item in raw_items:
        entry = _coerce_mapping(raw_item, label="trade item")
        model_id = _safe_int(entry.get("model_id", 0), 0)
        if model_id <= 0 or model_id in seen_model_ids:
            continue
        seen_model_ids.add(model_id)
        mode = normalize_trade_mode(entry.get("mode", TRADE_MODE_SEND_QUANTITY))
        quantity = 0 if mode == TRADE_MODE_ALL else _safe_quantity(entry.get("quantity", 0))
        normalized.append(
            TradeItemRule(
                model_id=model_id,
                mode=mode,
                quantity=quantity,
                from_xunlai=bool(entry.get("from_xunlai", False)),
            )
        )
    return tuple(normalized)


def normalize_trade_rules(raw_rules: object) -> list[TradeRule]:
    if raw_rules is None:
        return []
    if not isinstance(raw_rules, (list, tuple)):
        raise ValueError("Merchant Rules trade_rules must be a list.")

    normalized: list[TradeRule] = []
    seen_ids: set[str] = set()
    for index, raw_rule in enumerate(raw_rules):
        entry = _coerce_mapping(raw_rule, label="trade rule")
        raw_id = normalize_trade_rule_id(entry.get("rule_id", ""))
        name = normalize_trade_rule_name(entry.get("name", ""))
        sender_slot = normalize_trade_slot(entry.get("sender_slot", TRADE_LOCAL_ACCOUNT_SLOT))
        receiver_slot = normalize_trade_slot(entry.get("receiver_slot", ""))
        sender_slots = _normalize_trade_slot_list(
            entry.get("sender_slots"),
            fallback_slot=sender_slot,
        )
        receiver_slots = _normalize_trade_slot_list(
            entry.get("receiver_slots"),
            fallback_slot=receiver_slot,
        )
        if sender_slots:
            sender_slot = sender_slots[0]
        if receiver_slots:
            receiver_slot = receiver_slots[0]
        items = normalize_trade_item_rules(entry.get("items", []))
        gold_amount = min(
            TRADE_MAX_CARRIED_GOLD,
            _safe_quantity(entry.get("gold_amount", 0)),
        )
        gold_direction = normalize_trade_gold_direction(
            entry.get("gold_direction", TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER)
        )
        fallback_id = make_trade_rule_id(index, name or sender_slot + receiver_slot)
        rule_id = _ensure_unique_rule_id(raw_id, seen_ids, fallback_id)
        normalized.append(
            TradeRule(
                rule_id=rule_id,
                name=name,
                enabled=bool(entry.get("enabled", False)),
                sender_slot=sender_slot,
                receiver_slot=receiver_slot,
                items=items,
                gold_amount=gold_amount,
                gold_direction=gold_direction,
                sender_slots=sender_slots,
                receiver_slots=receiver_slots,
            )
        )
    return normalized


def serialize_trade_item_rules(
    items: Iterable[TradeItemRule],
) -> list[dict[str, object]]:
    return [
        {
            "model_id": int(item.model_id),
            "mode": normalize_trade_mode(item.mode),
            "quantity": max(0, int(item.quantity)) if normalize_trade_mode(item.mode) != TRADE_MODE_ALL else 0,
            "from_xunlai": bool(item.from_xunlai),
        }
        for item in items
    ]


def serialize_trade_rules(rules: Iterable[TradeRule]) -> list[dict[str, object]]:
    return [
        {
            "rule_id": normalize_trade_rule_id(rule.rule_id),
            "name": normalize_trade_rule_name(rule.name),
            "enabled": bool(rule.enabled),
            "sender_slot": normalize_trade_slot(rule.sender_slot),
            "receiver_slot": normalize_trade_slot(rule.receiver_slot),
            "sender_slots": list(
                _normalize_trade_slot_list(
                    rule.sender_slots,
                    fallback_slot=normalize_trade_slot(rule.sender_slot),
                )
            ),
            "receiver_slots": list(
                _normalize_trade_slot_list(
                    rule.receiver_slots,
                    fallback_slot=normalize_trade_slot(rule.receiver_slot),
                )
            ),
            "items": serialize_trade_item_rules(rule.items),
            "gold_amount": min(
                TRADE_MAX_CARRIED_GOLD,
                max(0, int(rule.gold_amount)),
            ),
            "gold_direction": normalize_trade_gold_direction(rule.gold_direction),
        }
        for rule in rules
    ]


def trade_rule_pair_id(
    rule: TradeRule,
    sender_slot: str,
    receiver_slot: str,
) -> str:
    """Return a stable pair ID while preserving simple single-pair rule IDs."""

    normalized_sender = normalize_trade_slot(sender_slot)
    normalized_receiver = normalize_trade_slot(receiver_slot)
    sender_slots = _normalize_trade_slot_list(
        rule.sender_slots,
        fallback_slot=rule.sender_slot,
    )
    receiver_slots = _normalize_trade_slot_list(
        rule.receiver_slots,
        fallback_slot=rule.receiver_slot,
    )
    multi_select = len(sender_slots) > 1 or len(receiver_slots) > 1
    if not multi_select:
        return normalize_trade_rule_id(rule.rule_id)
    base = normalize_trade_rule_id(rule.rule_id) or "trade-pair"
    digest = md5(f"{base}|{normalized_sender}|{normalized_receiver}".encode("utf-8")).hexdigest()[:8]
    return f"{base[:56]}-{digest}"


def expand_trade_rules(rules: Iterable[TradeRule]) -> list[TradeRule]:
    """Expand selected senders and receivers into deterministic ordered pairs."""

    expanded: list[TradeRule] = []
    seen_pair_ids: set[str] = set()
    for rule in normalize_trade_rules(list(rules)):
        sender_slots = _normalize_trade_slot_list(
            rule.sender_slots,
            fallback_slot=rule.sender_slot,
        )
        receiver_slots = _normalize_trade_slot_list(
            rule.receiver_slots,
            fallback_slot=rule.receiver_slot,
        )
        pairs = [(sender_slot, receiver_slot) for sender_slot in sender_slots for receiver_slot in receiver_slots]
        if not pairs:
            pairs = [(rule.sender_slot, rule.receiver_slot)]
        for sender_slot, receiver_slot in pairs:
            pair_id = trade_rule_pair_id(rule, sender_slot, receiver_slot)
            unique_id = pair_id
            suffix = 2
            while unique_id in seen_pair_ids:
                unique_id = f"{pair_id[:65]}-{suffix}"
                suffix += 1
            seen_pair_ids.add(unique_id)
            expanded.append(
                TradeRule(
                    rule_id=unique_id,
                    name=rule.name,
                    enabled=rule.enabled,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    items=rule.items,
                    gold_amount=rule.gold_amount,
                    gold_direction=rule.gold_direction,
                )
            )
    return expanded


def duplicate_trade_account_bindings(
    bindings: Iterable[TradeParticipantBinding],
    *,
    local_account_key: str,
) -> set[str]:
    """Return slots whose account is assigned more than once."""

    slot_by_account: dict[str, str] = {}
    duplicate_slots: set[str] = set()
    for binding in normalize_trade_participant_bindings(list(bindings)):
        account = str(binding.account_key or "").strip().lower()
        if not account:
            continue
        prior_slot = slot_by_account.get(account)
        if prior_slot is not None and prior_slot != binding.slot_id:
            duplicate_slots.add(prior_slot)
            duplicate_slots.add(binding.slot_id)
            continue
        slot_by_account[account] = binding.slot_id
    return duplicate_slots


def normalize_trade_participant_bindings(
    raw_bindings: object,
) -> list[TradeParticipantBinding]:
    if raw_bindings is None:
        return []
    if not isinstance(raw_bindings, (list, tuple)):
        raise ValueError("Merchant Rules trade_participant_bindings must be a list.")

    normalized: list[TradeParticipantBinding] = []
    seen_slots: set[str] = set()
    for raw_binding in raw_bindings:
        entry = _coerce_mapping(raw_binding, label="trade participant binding")
        slot_id = normalize_trade_slot(entry.get("slot_id", ""))
        if not slot_id or slot_id == TRADE_LOCAL_ACCOUNT_SLOT or slot_id in seen_slots:
            continue
        seen_slots.add(slot_id)
        endpoint_kind = normalize_trade_endpoint_kind(entry.get("endpoint_kind", TRADE_ENDPOINT_ACCOUNT_CURRENT))
        account_key = str(entry.get("account_key", "") or "").strip().lower()
        character_name = str(entry.get("character_name", "") or "").strip()
        if endpoint_kind != TRADE_ENDPOINT_EXACT_CHARACTER:
            character_name = ""
        normalized.append(
            TradeParticipantBinding(
                slot_id=slot_id,
                account_key=account_key,
                endpoint_kind=endpoint_kind,
                character_name=character_name,
            )
        )
    return normalized


def serialize_trade_participant_bindings(
    bindings: Iterable[TradeParticipantBinding],
) -> list[dict[str, object]]:
    return [
        {
            "slot_id": normalize_trade_slot(binding.slot_id),
            "account_key": str(binding.account_key or "").strip(),
            "endpoint_kind": normalize_trade_endpoint_kind(binding.endpoint_kind),
            "character_name": (
                str(binding.character_name or "").strip()
                if normalize_trade_endpoint_kind(binding.endpoint_kind) == TRADE_ENDPOINT_EXACT_CHARACTER
                else ""
            ),
        }
        for binding in bindings
        if normalize_trade_slot(binding.slot_id) and normalize_trade_slot(binding.slot_id) != TRADE_LOCAL_ACCOUNT_SLOT
    ]


def normalize_trusted_coordinator_permissions(
    raw_entries: object,
) -> list[TrustedCoordinatorPermission]:
    """Normalize already-validated local trust entries and remove duplicates."""

    if raw_entries is None:
        return []
    if not isinstance(raw_entries, (list, tuple)):
        raise ValueError("Merchant Rules trusted coordinator entries must be a list.")
    normalized: list[TrustedCoordinatorPermission] = []
    seen_digests: set[str] = set()
    for raw_entry in raw_entries:
        if isinstance(raw_entry, TrustedCoordinatorPermission):
            entry: Mapping[str, object] = {
                "account_digest": raw_entry.account_digest,
                "allow_gold": raw_entry.allow_gold,
                "allow_xunlai": raw_entry.allow_xunlai,
            }
        elif isinstance(raw_entry, Mapping):
            entry = raw_entry
        else:
            raise ValueError("Merchant Rules trusted coordinator entries must be objects.")
        digest = str(entry.get("account_digest", "") or "").strip().lower()
        allow_gold = entry.get("allow_gold", False)
        allow_xunlai = entry.get("allow_xunlai", False)
        if (
            _ACCOUNT_DIGEST_PATTERN.fullmatch(digest) is None
            or not isinstance(allow_gold, bool)
            or not isinstance(allow_xunlai, bool)
        ):
            raise ValueError("Merchant Rules trusted coordinator entry is malformed.")
        if digest in seen_digests:
            continue
        seen_digests.add(digest)
        normalized.append(
            TrustedCoordinatorPermission(
                account_digest=digest,
                allow_gold=bool(allow_gold),
                allow_xunlai=bool(allow_xunlai),
            )
        )
    return normalized


def serialize_trusted_coordinator_permissions(
    entries: Iterable[TrustedCoordinatorPermission],
) -> list[dict[str, object]]:
    return [
        {
            "account_digest": entry.account_digest,
            "allow_gold": bool(entry.allow_gold),
            "allow_xunlai": bool(entry.allow_xunlai),
        }
        for entry in normalize_trusted_coordinator_permissions(list(entries))
    ]


def strip_private_trade_trust(
    payload: Mapping[str, object],
) -> dict[str, object]:
    """Return a profile copy with local-only trust and run state removed."""

    sanitized = dict(payload)
    for key in TRADE_PRIVATE_TRUST_PROFILE_KEYS:
        sanitized.pop(key, None)
    return sanitized


def strip_private_trade_bindings(
    payload: Mapping[str, object],
) -> dict[str, object]:
    """Return a profile payload copy without local account or character bindings."""

    shareable = strip_private_trade_trust(payload)
    shareable["trade_participant_bindings"] = []
    return shareable


def trade_binding_map(
    bindings: Iterable[TradeParticipantBinding],
) -> dict[str, TradeParticipantBinding]:
    return {binding.slot_id: binding for binding in normalize_trade_participant_bindings(list(bindings))}


def _slot_account_key(
    slot_id: str,
    binding_map: Mapping[str, TradeParticipantBinding],
    local_account_key: str,
) -> str:
    if slot_id == TRADE_LOCAL_ACCOUNT_SLOT:
        return str(local_account_key or "").strip()
    binding = binding_map.get(slot_id)
    if binding is None:
        return ""
    return str(binding.account_key or "").strip()


def slot_is_resolved(
    slot_id: str,
    bindings: Iterable[TradeParticipantBinding],
    *,
    local_account_key: str,
    local_character_name: str,
) -> bool:
    normalized_slot = normalize_trade_slot(slot_id)
    if normalized_slot == TRADE_LOCAL_ACCOUNT_SLOT:
        return bool(str(local_account_key or "").strip() and str(local_character_name or "").strip())
    binding_map = trade_binding_map(bindings)
    binding = binding_map.get(normalized_slot)
    return bool(binding is not None and binding.is_resolved)


def peer_identity_matches_slot(
    slot_id: str,
    bindings: Iterable[TradeParticipantBinding],
    *,
    local_account_key: str,
    local_character_name: str,
    peer_account_key: str,
    peer_character_name: str,
) -> bool:
    """Check an exact live identity against a logical slot binding."""

    normalized_slot = normalize_trade_slot(slot_id)
    actual_account = str(peer_account_key or "").strip()
    actual_character = str(peer_character_name or "").strip()
    if not actual_account or not actual_character:
        return False

    if normalized_slot == TRADE_LOCAL_ACCOUNT_SLOT:
        expected_account = str(local_account_key or "").strip()
        expected_character = str(local_character_name or "").strip()
        return bool(
            expected_account
            and expected_character
            and actual_account == expected_account
            and actual_character == expected_character
        )

    binding = trade_binding_map(bindings).get(normalized_slot)
    if binding is None or not binding.account_key:
        return False
    if actual_account != binding.account_key:
        return False
    if binding.endpoint_kind == TRADE_ENDPOINT_EXACT_CHARACTER:
        return bool(binding.character_name and actual_character == binding.character_name)
    return True


def resolve_trade_participant(
    slot_id: str,
    bindings: Iterable[TradeParticipantBinding],
    *,
    local_account_key: str,
    local_character_name: str,
    peer_account_key: str,
    peer_character_name: str,
) -> TradeResolvedParticipant | None:
    normalized_slot = normalize_trade_slot(slot_id)
    if not peer_identity_matches_slot(
        normalized_slot,
        bindings,
        local_account_key=local_account_key,
        local_character_name=local_character_name,
        peer_account_key=peer_account_key,
        peer_character_name=peer_character_name,
    ):
        return None
    if normalized_slot == TRADE_LOCAL_ACCOUNT_SLOT:
        return TradeResolvedParticipant(
            slot_id=normalized_slot,
            account_key=str(peer_account_key or "").strip(),
            character_name=str(peer_character_name or "").strip(),
            endpoint_kind=TRADE_ENDPOINT_ACCOUNT_CURRENT,
            is_local=True,
        )
    binding = trade_binding_map(bindings).get(normalized_slot)
    if binding is None:
        return None
    return TradeResolvedParticipant(
        slot_id=normalized_slot,
        account_key=str(peer_account_key or "").strip(),
        character_name=str(peer_character_name or "").strip(),
        endpoint_kind=binding.endpoint_kind,
        is_local=False,
    )


def trade_rule_block_reason(
    rule: TradeRule,
    bindings: Iterable[TradeParticipantBinding],
    *,
    local_account_key: str,
    local_character_name: str,
) -> str:
    """Return the first local rule authorization problem, or an empty string."""

    if not rule.enabled:
        return "Rule is disabled."
    sender_slots = _normalize_trade_slot_list(
        rule.sender_slots,
        fallback_slot=rule.sender_slot,
    )
    receiver_slots = _normalize_trade_slot_list(
        rule.receiver_slots,
        fallback_slot=rule.receiver_slot,
    )
    if not sender_slots or not receiver_slots:
        return "Choose a sender and receiver."
    if not rule.has_requests:
        return "No item or gold transfer is planned."
    if not rule.items and int(rule.gold_amount) <= 0:
        return "No item or gold transfer is planned."

    normalized_bindings = normalize_trade_participant_bindings(list(bindings))
    binding_map = trade_binding_map(normalized_bindings)
    duplicate_slots = duplicate_trade_account_bindings(
        normalized_bindings,
        local_account_key=local_account_key,
    )
    selected_sender_accounts: list[str] = []
    for sender_slot in sender_slots:
        if sender_slot in duplicate_slots:
            return "Two logical participant slots use the same account."
        if not slot_is_resolved(
            sender_slot,
            normalized_bindings,
            local_account_key=local_account_key,
            local_character_name=local_character_name,
        ):
            return "Sender character is not ready or its destination is not bound."
        sender_account = _slot_account_key(
            sender_slot,
            binding_map,
            local_account_key,
        )
        if sender_account and sender_account in selected_sender_accounts:
            return "Two selected sender slots use the same account."
        if sender_account:
            selected_sender_accounts.append(sender_account)
    selected_receiver_accounts: list[str] = []
    for receiver_slot in receiver_slots:
        if receiver_slot in duplicate_slots:
            return "Two logical participant slots use the same account."
        if not slot_is_resolved(
            receiver_slot,
            normalized_bindings,
            local_account_key=local_account_key,
            local_character_name=local_character_name,
        ):
            return "Receiver destination is not bound."
        receiver_account = _slot_account_key(
            receiver_slot,
            binding_map,
            local_account_key,
        )
        if receiver_account and receiver_account in selected_receiver_accounts:
            return "Two selected receiver slots use the same account."
        if receiver_account:
            selected_receiver_accounts.append(receiver_account)
    if set(selected_sender_accounts) & set(selected_receiver_accounts):
        return "Sender and receiver selections must not share an account."

    for sender_slot in sender_slots:
        sender_account = _slot_account_key(
            sender_slot,
            binding_map,
            local_account_key,
        )
        for receiver_slot in receiver_slots:
            if sender_slot == receiver_slot:
                return "Sender and receiver must be different accounts."
            receiver_account = _slot_account_key(
                receiver_slot,
                binding_map,
                local_account_key,
            )
            if sender_account and sender_account == receiver_account:
                return "Sender and receiver must be different accounts."
    return ""


def detect_trade_cycle_blockers(
    rules: Sequence[TradeRule],
) -> dict[int, str]:
    """Block later rules that would close a directed participant cycle."""

    accepted_edges: list[tuple[str, str]] = []
    blockers: dict[int, str] = {}

    def has_path(start: str, target: str) -> bool:
        pending = [start]
        visited: set[str] = set()
        while pending:
            current = pending.pop()
            if current == target:
                return True
            if current in visited:
                continue
            visited.add(current)
            for source, destination in accepted_edges:
                if source == current and destination not in visited:
                    pending.append(destination)
        return False

    for index, rule in enumerate(rules):
        if not rule.enabled:
            continue
        sender_slot = normalize_trade_slot(rule.sender_slot)
        receiver_slot = normalize_trade_slot(rule.receiver_slot)
        if not sender_slot or not receiver_slot or sender_slot == receiver_slot:
            continue
        if has_path(receiver_slot, sender_slot):
            blockers[index] = "This transfer would form a participant cycle."
            continue
        accepted_edges.append((sender_slot, receiver_slot))
    return blockers


def has_enabled_trade_rules(rules: Iterable[TradeRule]) -> bool:
    return any(rule.enabled and rule.has_requests for rule in normalize_trade_rules(list(rules)))


def trade_payload_contains_private_bindings(payload: Mapping[str, object]) -> bool:
    raw_bindings = payload.get("trade_participant_bindings", [])
    return bool(raw_bindings)


def normalize_trade_payload_fields(
    raw_payload: Mapping[str, object],
) -> dict[str, object]:
    """Normalize the additive flat trading keys used by MR profiles."""

    return {
        "trade_rules": serialize_trade_rules(normalize_trade_rules(raw_payload.get("trade_rules", []))),
        "trade_participant_bindings": serialize_trade_participant_bindings(
            normalize_trade_participant_bindings(raw_payload.get("trade_participant_bindings", []))
        ),
    }


def build_default_trade_payload_fields() -> dict[str, object]:
    return {
        "trade_rules": [],
        "trade_participant_bindings": [],
    }


def trade_value_type_name(value: Any) -> str:
    """Return a short diagnostic type name without rendering a private value."""

    return type(value).__name__
