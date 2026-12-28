"""Deterministic Merchant Rules trading allocation without runtime imports.

This module turns canonical trade rules and fresh peer snapshots into bounded
offer batches and run-scoped reservations. It never performs a game action.
"""

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from dataclasses import field
from typing import TypeGuard

from Sources.icefox.MerchantRules.trading_rules import TRADE_ALLOWED_STORAGE_LOCATIONS
from Sources.icefox.MerchantRules.trading_rules import TRADE_DEFAULT_MAX_OFFER_STACKS
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
from Sources.icefox.MerchantRules.trading_rules import TRADE_LOCAL_ACCOUNT_SLOT
from Sources.icefox.MerchantRules.trading_rules import TRADE_LOCATION_INVENTORY
from Sources.icefox.MerchantRules.trading_rules import TRADE_MAX_CARRIED_GOLD
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_ALL
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_KEEP_QUANTITY
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_RESTOCK_TARGET
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_SEND_QUANTITY
from Sources.icefox.MerchantRules.trading_rules import TradeItemRule
from Sources.icefox.MerchantRules.trading_rules import TradeParticipantBinding
from Sources.icefox.MerchantRules.trading_rules import TradeRule
from Sources.icefox.MerchantRules.trading_rules import detect_trade_cycle_blockers
from Sources.icefox.MerchantRules.trading_rules import expand_trade_rules
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_participant_bindings
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_rules
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_slot
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_gold_direction
from Sources.icefox.MerchantRules.trading_rules import peer_identity_matches_slot
from Sources.icefox.MerchantRules.trading_rules import trade_rule_block_reason

TRADE_PLAN_STATUS_PLANNED = "planned"
TRADE_PLAN_STATUS_PROVISIONAL = "provisional"
TRADE_PLAN_STATUS_SKIPPED = "skipped"
TRADE_PLAN_STATUS_BLOCKED = "blocked"

TRADE_RESERVATION_PLANNED = "planned"
TRADE_RESERVATION_HELD = "held"

TRADE_RESERVATION_OUTGOING = "outgoing"
TRADE_RESERVATION_INCOMING = "incoming"

TRADE_PEER_FRESHNESS_FRESH = "fresh"
TRADE_PEER_FRESHNESS_MISSING = "missing"
TRADE_PEER_FRESHNESS_UNAVAILABLE = "unavailable"
TRADE_PEER_FRESHNESS_IDENTITY_MISMATCH = "identity_mismatch"
TRADE_PEER_FRESHNESS_STALE = "stale"


@dataclass(frozen=True)
class TradeInventoryLot:
    """Describe one eligible or protected inventory stack from a fresh snapshot."""

    lot_key: str
    item_id: int
    model_id: int
    quantity: int
    location: str = TRADE_LOCATION_INVENTORY
    eligible: bool = False
    variant_key: str = ""
    protected_quantity: int = 0
    sort_index: int = 0


@dataclass(frozen=True)
class TradePeerSnapshot:
    """Fresh local identity, inventory, capacity, storage, and gold state for one slot."""

    slot_id: str
    account_key: str
    character_name: str
    inventory_counts: Mapping[int, int] = field(default_factory=dict)
    capacity_by_model: Mapping[int, int] = field(default_factory=dict)
    bag_free_slots: int | None = None
    storage_open: bool = False
    storage_reliable: bool = False
    gold: int | None = None
    gold_reserved: int = 0
    gold_cap: int = TRADE_MAX_CARRIED_GOLD
    freshness_state: str = TRADE_PEER_FRESHNESS_FRESH
    freshness_reason: str = ""


@dataclass(frozen=True)
class TradePlanningContext:
    """Inputs for one deterministic trading plan pass."""

    rules: Sequence[TradeRule]
    participant_bindings: Sequence[TradeParticipantBinding]
    local_account_key: str
    local_character_name: str
    lots_by_slot: Mapping[str, Sequence[TradeInventoryLot]]
    peers: Mapping[str, TradePeerSnapshot]
    stack_capacity_by_model: Mapping[int, int] = field(default_factory=dict)
    max_offer_stacks: int = TRADE_DEFAULT_MAX_OFFER_STACKS
    allowed_storage_locations: tuple[str, ...] = TRADE_ALLOWED_STORAGE_LOCATIONS
    paid_gold_rule_ids: frozenset[str] = field(default_factory=frozenset)
    completed_rule_item_totals: Mapping[str, Mapping[int, int]] = field(default_factory=dict)
    remote_sender_slots: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class TradeItemAllocation:
    lot_key: str
    item_id: int
    model_id: int
    variant_key: str
    quantity: int
    location: str


@dataclass(frozen=True)
class TradeOfferStack:
    lot_key: str
    item_id: int
    model_id: int
    variant_key: str
    quantity: int
    source_location: str


@dataclass(frozen=True)
class TradeStorageWithdrawal:
    lot_key: str
    item_id: int
    model_id: int
    quantity: int
    location: str


@dataclass(frozen=True)
class TradePlannedBatch:
    batch_index: int
    rule_id: str
    sender_slot: str
    receiver_slot: str
    items: tuple[TradeOfferStack, ...]
    gold_amount: int = 0
    storage_withdrawals: tuple[TradeStorageWithdrawal, ...] = ()
    gold_direction: str = TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER


@dataclass(frozen=True)
class TradeItemReservation:
    participant_slot: str
    rule_id: str
    model_id: int
    lot_key: str
    item_id: int
    quantity: int
    status: str
    location: str
    variant_key: str = ""


@dataclass(frozen=True)
class TradeGoldReservation:
    participant_slot: str
    peer_slot: str
    rule_id: str
    amount: int
    direction: str
    status: str


@dataclass(frozen=True)
class TradeRulePlan:
    rule_id: str
    name: str
    sender_slot: str
    receiver_slot: str
    status: str
    reason: str
    gold_amount: int
    batches: tuple[TradePlannedBatch, ...] = ()
    item_quantity: int = 0
    provisional: bool = False


@dataclass
class TradePlan:
    rule_results: list[TradeRulePlan] = field(default_factory=list)
    batches: list[TradePlannedBatch] = field(default_factory=list)
    outgoing_reservations: list[TradeItemReservation] = field(default_factory=list)
    incoming_reservations: list[TradeItemReservation] = field(default_factory=list)
    gold_reservations: list[TradeGoldReservation] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def has_actions(self) -> bool:
        return bool(self.batches)

    @property
    def has_held_reservations(self) -> bool:
        return bool(
            any(reservation.status == TRADE_RESERVATION_HELD for reservation in self.outgoing_reservations)
            or any(reservation.status == TRADE_RESERVATION_HELD for reservation in self.gold_reservations)
        )


@dataclass
class _MutableLot:
    slot_id: str
    lot: TradeInventoryLot
    remaining: int


@dataclass(frozen=True)
class _RowCandidate:
    row: TradeItemRule
    quantity: int
    candidates: tuple[tuple[_MutableLot, int], ...]


@dataclass(frozen=True)
class _PairGoldDecision:
    amount: int = 0
    reason: str = ""
    valid: bool = False
    first_rule_index: int = -1


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _safe_non_negative_int(value: object) -> int:
    if _is_int(value):
        return max(0, int(value))
    return 0


def _lot_sort_key(lot: TradeInventoryLot) -> tuple[int, int, int, str]:
    priority = 0 if lot.location == TRADE_LOCATION_INVENTORY else 1
    return (priority, lot.sort_index, lot.item_id, lot.lot_key)


def _prepare_lots(
    lots: Iterable[TradeInventoryLot],
) -> dict[str, _MutableLot]:
    ordered = sorted(
        (lot for lot in lots if lot.model_id > 0 and lot.quantity > 0),
        key=_lot_sort_key,
    )
    states: dict[str, _MutableLot] = {}
    for index, lot in enumerate(ordered):
        base_key = str(lot.lot_key or f"{lot.item_id}:{lot.model_id}:{index}")
        lot_key = base_key
        suffix = 2
        while lot_key in states:
            lot_key = f"{base_key}#{suffix}"
            suffix += 1
        protected = min(
            lot.quantity,
            max(0, int(lot.protected_quantity)),
        )
        states[lot_key] = _MutableLot(
            slot_id="",
            lot=TradeInventoryLot(
                lot_key=lot_key,
                item_id=max(0, int(lot.item_id)),
                model_id=int(lot.model_id),
                quantity=int(lot.quantity),
                location=str(lot.location or TRADE_LOCATION_INVENTORY),
                eligible=bool(lot.eligible),
                variant_key=str(lot.variant_key or ""),
                protected_quantity=protected,
                sort_index=int(lot.sort_index),
            ),
            remaining=max(0, int(lot.quantity) - protected),
        )
    return states


def _validated_snapshot(
    context: TradePlanningContext,
    slot_id: str,
    bindings: Sequence[TradeParticipantBinding],
) -> TradePeerSnapshot | None:
    snapshot, _reason = _validated_snapshot_with_reason(
        context,
        slot_id,
        bindings,
    )
    return snapshot


def _validated_snapshot_with_reason(
    context: TradePlanningContext,
    slot_id: str,
    bindings: Sequence[TradeParticipantBinding],
) -> tuple[TradePeerSnapshot | None, str]:
    snapshot = context.peers.get(slot_id)
    if snapshot is None:
        return None, TRADE_PEER_FRESHNESS_MISSING
    if not peer_identity_matches_slot(
        slot_id,
        bindings,
        local_account_key=context.local_account_key,
        local_character_name=context.local_character_name,
        peer_account_key=snapshot.account_key,
        peer_character_name=snapshot.character_name,
    ):
        return None, TRADE_PEER_FRESHNESS_IDENTITY_MISMATCH
    if snapshot.freshness_state == TRADE_PEER_FRESHNESS_STALE:
        return None, TRADE_PEER_FRESHNESS_STALE
    if snapshot.freshness_state in (
        TRADE_PEER_FRESHNESS_MISSING,
        TRADE_PEER_FRESHNESS_UNAVAILABLE,
    ):
        return None, snapshot.freshness_state
    return snapshot, ""


def _snapshot_block_reason(
    participant_label: str,
    failure_code: str,
    snapshot: TradePeerSnapshot | None,
) -> str:
    label = str(participant_label or "Participant")
    if failure_code == TRADE_PEER_FRESHNESS_IDENTITY_MISMATCH:
        return f"{label} live snapshot identity does not match the participant binding."
    if failure_code == TRADE_PEER_FRESHNESS_STALE:
        if snapshot is not None and snapshot.freshness_reason:
            return snapshot.freshness_reason
        return f"{label} live snapshot is stale."
    return f"{label} live snapshot is unavailable."


def _snapshot_counts(snapshot: TradePeerSnapshot | None) -> dict[int, int]:
    if snapshot is None:
        return {}
    return {int(model_id): _safe_non_negative_int(quantity) for model_id, quantity in snapshot.inventory_counts.items()}


def _snapshot_capacity(
    snapshot: TradePeerSnapshot,
    model_id: int,
) -> int | None:
    raw_value = snapshot.capacity_by_model.get(model_id)
    if not _is_int(raw_value) or int(raw_value) < 0:
        return None
    return int(raw_value)


def _allowed_states(
    states: Mapping[str, _MutableLot],
    row: TradeItemRule,
    allowed_storage_locations: tuple[str, ...],
) -> list[_MutableLot]:
    allowed: list[_MutableLot] = []
    for state in states.values():
        lot = state.lot
        if lot.model_id != row.model_id or not lot.eligible:
            continue
        if lot.location == TRADE_LOCATION_INVENTORY:
            allowed.append(state)
            continue
        if row.from_xunlai and lot.location in allowed_storage_locations:
            allowed.append(state)
    return allowed


def _protected_total(states: Sequence[_MutableLot]) -> int:
    return sum(state.lot.protected_quantity for state in states)


def _apply_keep_reservation(
    states: Sequence[_MutableLot],
    *,
    keep_quantity: int,
    already_reserved: int,
) -> int:
    protected = _protected_total(states)
    extra_needed = max(0, keep_quantity - protected)
    delta = max(0, extra_needed - already_reserved)
    if delta <= 0:
        return already_reserved
    remaining_delta = delta
    for state in states:
        if remaining_delta <= 0:
            break
        take = min(state.remaining, remaining_delta)
        state.remaining -= take
        remaining_delta -= take
    return max(already_reserved, extra_needed)


def _row_desired_quantity(
    row: TradeItemRule,
    available_quantity: int,
    receiver_count: int,
    completed_quantity: int = 0,
) -> int:
    if row.mode in (TRADE_MODE_ALL, TRADE_MODE_KEEP_QUANTITY):
        return available_quantity
    if row.mode == TRADE_MODE_SEND_QUANTITY:
        remaining_target = max(
            0,
            int(row.quantity) - max(0, int(completed_quantity)),
        )
        return min(remaining_target, available_quantity)
    if row.mode == TRADE_MODE_RESTOCK_TARGET:
        deficit = max(0, int(row.quantity) - max(0, receiver_count))
        return min(deficit, available_quantity)
    return min(max(0, int(row.quantity)), available_quantity)


def _zero_quantity_note(
    row: TradeItemRule,
    *,
    available_quantity: int,
    receiver_count: int,
    completed_quantity: int,
) -> str:
    model_id = int(row.model_id)
    if row.mode == TRADE_MODE_SEND_QUANTITY:
        remaining = max(0, int(row.quantity) - max(0, int(completed_quantity)))
        if remaining <= 0:
            return f"Model {model_id} Send Quantity is fulfilled for this run."
    if row.mode == TRADE_MODE_RESTOCK_TARGET:
        if max(0, int(receiver_count)) >= max(0, int(row.quantity)):
            return f"Model {model_id} receiver target is met for this run."
    if row.mode == TRADE_MODE_KEEP_QUANTITY and available_quantity <= 0:
        return f"Model {model_id} is retained by its keep or protection floor."
    return f"No eligible unprotected stock remains for model {model_id}."


def _select_candidates(
    states: Sequence[_MutableLot],
    desired_quantity: int,
) -> tuple[tuple[_MutableLot, int], ...]:
    remaining = max(0, desired_quantity)
    selected: list[tuple[_MutableLot, int]] = []
    for state in states:
        if remaining <= 0:
            break
        take = min(state.remaining, remaining)
        if take <= 0:
            continue
        selected.append((state, take))
        remaining -= take
    return tuple(selected)


def _commit_candidates(
    candidates: Sequence[tuple[_MutableLot, int]],
    quantity_limit: int,
) -> list[TradeItemAllocation]:
    remaining = max(0, quantity_limit)
    allocations: list[TradeItemAllocation] = []
    for state, available in candidates:
        if remaining <= 0:
            break
        take = min(available, remaining, state.remaining)
        if take <= 0:
            continue
        state.remaining -= take
        remaining -= take
        allocations.append(
            TradeItemAllocation(
                lot_key=state.lot.lot_key,
                item_id=state.lot.item_id,
                model_id=state.lot.model_id,
                variant_key=state.lot.variant_key,
                quantity=take,
                location=state.lot.location,
            )
        )
    return allocations


def _stack_capacity(
    stack_capacity_by_model: Mapping[int, int],
    model_id: int,
) -> int:
    raw_value = stack_capacity_by_model.get(model_id)
    if _is_int(raw_value) and int(raw_value) > 0:
        return int(raw_value)
    return 1


def _make_offer_stacks(
    allocations: Sequence[TradeItemAllocation],
    stack_capacity_by_model: Mapping[int, int],
) -> list[TradeOfferStack]:
    stacks: list[TradeOfferStack] = []
    for allocation in allocations:
        capacity = _stack_capacity(
            stack_capacity_by_model,
            allocation.model_id,
        )
        remaining = allocation.quantity
        while remaining > 0:
            quantity = min(capacity, remaining)
            stacks.append(
                TradeOfferStack(
                    lot_key=allocation.lot_key,
                    item_id=allocation.item_id,
                    model_id=allocation.model_id,
                    variant_key=allocation.variant_key,
                    quantity=quantity,
                    source_location=allocation.location,
                )
            )
            remaining -= quantity
    return stacks


def _storage_withdrawals_for_batch(
    stacks: Sequence[TradeOfferStack],
) -> tuple[TradeStorageWithdrawal, ...]:
    totals: dict[str, TradeStorageWithdrawal] = {}
    order: list[str] = []
    for stack in stacks:
        if stack.source_location == TRADE_LOCATION_INVENTORY:
            continue
        existing = totals.get(stack.lot_key)
        if existing is None:
            order.append(stack.lot_key)
            totals[stack.lot_key] = TradeStorageWithdrawal(
                lot_key=stack.lot_key,
                item_id=stack.item_id,
                model_id=stack.model_id,
                quantity=stack.quantity,
                location=stack.source_location,
            )
            continue
        totals[stack.lot_key] = TradeStorageWithdrawal(
            lot_key=existing.lot_key,
            item_id=existing.item_id,
            model_id=existing.model_id,
            quantity=existing.quantity + stack.quantity,
            location=existing.location,
        )
    return tuple(totals[lot_key] for lot_key in order)


def _combined_reason(reasons: Iterable[str]) -> str:
    unique: list[str] = []
    for reason in reasons:
        text = str(reason or "").strip()
        if text and text not in unique:
            unique.append(text)
    return "; ".join(unique)


def _rule_gold_decisions(
    rules: Sequence[TradeRule],
    cycle_blockers: Mapping[int, str],
    context: TradePlanningContext,
    bindings: Sequence[TradeParticipantBinding],
) -> tuple[dict[int, _PairGoldDecision], dict[tuple[str, str], list[int]]]:
    pair_indices: dict[tuple[str, str], list[int]] = {}
    for index, rule in enumerate(rules):
        if not rule.enabled or index in cycle_blockers:
            continue
        sender_slot = normalize_trade_slot(rule.sender_slot)
        receiver_slot = normalize_trade_slot(rule.receiver_slot)
        if not sender_slot or not receiver_slot or sender_slot == receiver_slot:
            continue
        pair_indices.setdefault((sender_slot, receiver_slot), []).append(index)

    local_account = str(context.local_account_key or "").strip().lower()
    local_slots = {TRADE_LOCAL_ACCOUNT_SLOT}
    for binding in bindings:
        if binding.account_key and str(binding.account_key).strip().lower() == local_account:
            local_slots.add(binding.slot_id)

    decisions: dict[int, _PairGoldDecision] = {}
    payer_gold_committed: dict[str, int] = {}
    payee_gold_committed: dict[str, int] = {}
    for pair, indices in pair_indices.items():
        for index in indices:
            rule = rules[index]
            if rule.gold_amount <= 0:
                decisions[index] = _PairGoldDecision(
                    valid=True,
                    first_rule_index=index,
                )
                continue
            if rule.rule_id in context.paid_gold_rule_ids:
                decisions[index] = _PairGoldDecision(
                    valid=True,
                    first_rule_index=index,
                )
                continue
            amount = int(rule.gold_amount)
            direction = normalize_trade_gold_direction(rule.gold_direction)
            payer_slot = pair[0] if direction == TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER else pair[1]
            payee_slot = pair[1] if payer_slot == pair[0] else pair[0]
            payer_snapshot = _validated_snapshot(context, payer_slot, bindings)
            payee_snapshot = _validated_snapshot(context, payee_slot, bindings)
            if payer_snapshot is None or payee_snapshot is None:
                decisions[index] = _PairGoldDecision(
                    amount=amount,
                    reason="Gold transfer requires fresh identities and gold snapshots for both participants.",
                    first_rule_index=index,
                )
                continue
            payer_is_local = payer_slot in local_slots
            payee_is_local = payee_slot in local_slots
            if (payer_is_local and payer_snapshot.gold is None) or (payee_is_local and payee_snapshot.gold is None):
                decisions[index] = _PairGoldDecision(
                    amount=amount,
                    reason="Gold transfer requires a fresh local gold balance.",
                    first_rule_index=index,
                )
                continue

            if payer_snapshot.gold is not None:
                payer_available = max(
                    0,
                    int(payer_snapshot.gold)
                    - _safe_non_negative_int(payer_snapshot.gold_reserved)
                    - payer_gold_committed.get(payer_slot, 0),
                )
                if amount > payer_available:
                    decisions[index] = _PairGoldDecision(
                        amount=amount,
                        reason="Payer does not have enough unreserved gold for the agreed transfer.",
                        first_rule_index=index,
                    )
                    continue
            if payee_snapshot.gold is not None:
                payee_cap = min(
                    TRADE_MAX_CARRIED_GOLD,
                    max(0, _safe_non_negative_int(payee_snapshot.gold_cap)),
                )
                payee_room = max(
                    0,
                    payee_cap - int(payee_snapshot.gold) - payee_gold_committed.get(payee_slot, 0),
                )
                if amount > payee_room:
                    decisions[index] = _PairGoldDecision(
                        amount=amount,
                        reason="Payee cannot hold the agreed gold transfer.",
                        first_rule_index=index,
                    )
                    continue

            payer_gold_committed[payer_slot] = payer_gold_committed.get(payer_slot, 0) + amount
            payee_gold_committed[payee_slot] = payee_gold_committed.get(payee_slot, 0) + amount
            decisions[index] = _PairGoldDecision(
                amount=amount,
                valid=True,
                first_rule_index=index,
            )
    return decisions, pair_indices


def _append_item_reservation(
    reservations: list[TradeItemReservation],
    *,
    participant_slot: str,
    rule_id: str,
    allocations: Sequence[TradeItemAllocation],
    status: str,
) -> None:
    for allocation in allocations:
        reservations.append(
            TradeItemReservation(
                participant_slot=participant_slot,
                rule_id=rule_id,
                model_id=allocation.model_id,
                lot_key=allocation.lot_key,
                item_id=allocation.item_id,
                quantity=allocation.quantity,
                status=status,
                location=allocation.location,
                variant_key=allocation.variant_key,
            )
        )


def _append_incoming_reservations(
    reservations: list[TradeItemReservation],
    *,
    receiver_slot: str,
    rule_id: str,
    allocations: Sequence[TradeItemAllocation],
    status: str,
) -> None:
    totals: dict[tuple[int, str], int] = {}
    order: list[tuple[int, str]] = []
    for allocation in allocations:
        key = (int(allocation.model_id), str(allocation.variant_key or ""))
        if key not in totals:
            order.append(key)
            totals[key] = 0
        totals[key] += allocation.quantity
    for model_id, variant_key in order:
        reservations.append(
            TradeItemReservation(
                participant_slot=receiver_slot,
                rule_id=rule_id,
                model_id=model_id,
                lot_key="",
                item_id=0,
                quantity=totals[(model_id, variant_key)],
                status=status,
                location=TRADE_LOCATION_INVENTORY,
                variant_key=variant_key,
            )
        )


def _provisional_item_quantity(
    rule: TradeRule,
    sender_snapshot: TradePeerSnapshot,
    receiver_snapshot: TradePeerSnapshot,
    completed_items: Mapping[int, int],
) -> int:
    """Estimate remote-sender stock from aggregate counts only; never allocate lots."""

    estimate = 0
    for row in rule.items:
        sender_count = max(
            0,
            int(sender_snapshot.inventory_counts.get(row.model_id, 0)),
        )
        if row.mode == TRADE_MODE_KEEP_QUANTITY:
            sender_count = max(0, sender_count - max(0, int(row.quantity)))
        receiver_count = max(
            0,
            int(receiver_snapshot.inventory_counts.get(row.model_id, 0)),
        )
        completed_quantity = max(
            0,
            int(completed_items.get(row.model_id, 0)),
        )
        estimate += _row_desired_quantity(
            row,
            sender_count,
            receiver_count,
            completed_quantity,
        )
    return estimate


def plan_trades(context: TradePlanningContext) -> TradePlan:
    """Build bounded trade batches and deterministic run-scoped reservations."""

    rules = expand_trade_rules(normalize_trade_rules(list(context.rules)))
    bindings = normalize_trade_participant_bindings(list(context.participant_bindings))
    cycle_blockers = detect_trade_cycle_blockers(rules)
    rule_gold, pair_indices = _rule_gold_decisions(
        rules,
        cycle_blockers,
        context,
        bindings,
    )
    local_account = str(context.local_account_key or "").strip().lower()
    local_slots = {TRADE_LOCAL_ACCOUNT_SLOT}
    for binding in bindings:
        if binding.account_key and str(binding.account_key).strip().lower() == local_account:
            local_slots.add(binding.slot_id)
    max_offer_stacks = max(1, int(context.max_offer_stacks))
    allowed_storage = tuple(context.allowed_storage_locations)

    plan = TradePlan()
    provisional_rule_indices: set[int] = set()
    lots_by_slot: dict[str, dict[str, _MutableLot]] = {}
    for slot_id, raw_lots in context.lots_by_slot.items():
        normalized_slot = normalize_trade_slot(slot_id)
        states = _prepare_lots(raw_lots)
        for state in states.values():
            state.slot_id = normalized_slot
        lots_by_slot[normalized_slot] = states

    simulated_counts: dict[str, dict[int, int]] = {
        normalize_trade_slot(slot_id): _snapshot_counts(snapshot) for slot_id, snapshot in context.peers.items()
    }
    used_capacity: dict[tuple[str, int], int] = {}
    keep_reserved: dict[tuple[str, int, bool], int] = {}
    incoming_models: dict[str, set[int]] = {}

    for index, rule in enumerate(rules):
        sender_slot = normalize_trade_slot(rule.sender_slot)
        receiver_slot = normalize_trade_slot(rule.receiver_slot)
        pair_decision = rule_gold.get(index)

        if not rule.enabled:
            plan.rule_results.append(
                TradeRulePlan(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    status=TRADE_PLAN_STATUS_SKIPPED,
                    reason="Rule is disabled.",
                    gold_amount=0,
                )
            )
            continue

        base_reasons: list[str] = []
        config_reason = trade_rule_block_reason(
            rule,
            bindings,
            local_account_key=context.local_account_key,
            local_character_name=context.local_character_name,
        )
        if config_reason:
            base_reasons.append(config_reason)
        cycle_reason = cycle_blockers.get(index, "")
        if cycle_reason:
            base_reasons.append(cycle_reason)
        if pair_decision is not None and pair_decision.reason:
            base_reasons.append(pair_decision.reason)

        sender_snapshot, sender_snapshot_failure = _validated_snapshot_with_reason(
            context,
            sender_slot,
            bindings,
        )
        receiver_snapshot, receiver_snapshot_failure = _validated_snapshot_with_reason(
            context,
            receiver_slot,
            bindings,
        )
        if sender_snapshot is None:
            base_reasons.append(
                _snapshot_block_reason(
                    "Sender",
                    sender_snapshot_failure,
                    context.peers.get(sender_slot),
                )
            )
        if receiver_snapshot is None:
            base_reasons.append(
                _snapshot_block_reason(
                    "Receiver",
                    receiver_snapshot_failure,
                    context.peers.get(receiver_slot),
                )
            )

        sender_states = lots_by_slot.get(sender_slot, {})
        if not rule.has_requests:
            plan.rule_results.append(
                TradeRulePlan(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    status=TRADE_PLAN_STATUS_SKIPPED,
                    reason="No item or gold transfer is planned.",
                    gold_amount=0,
                )
            )
            continue
        sender_lots_known = sender_slot in lots_by_slot
        if (
            sender_snapshot is not None
            and not sender_lots_known
            and sender_slot in {normalize_trade_slot(slot) for slot in context.remote_sender_slots}
            and receiver_snapshot is not None
            and not base_reasons
        ):
            completed_items = context.completed_rule_item_totals.get(
                rule.rule_id,
                {},
            )
            estimated_quantity = _provisional_item_quantity(
                rule,
                sender_snapshot,
                receiver_snapshot,
                completed_items,
            )
            provisional_gold_amount = 0
            if pair_decision is not None and pair_decision.valid and pair_decision.amount > 0:
                direction = normalize_trade_gold_direction(rule.gold_direction)
                gold_payer_slot = sender_slot if direction == TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER else receiver_slot
                if gold_payer_slot in local_slots:
                    provisional_gold_amount = pair_decision.amount
                    gold_payee_slot = receiver_slot if gold_payer_slot == sender_slot else sender_slot
                    plan.gold_reservations.append(
                        TradeGoldReservation(
                            participant_slot=gold_payer_slot,
                            peer_slot=gold_payee_slot,
                            rule_id=rule.rule_id,
                            amount=provisional_gold_amount,
                            direction=TRADE_RESERVATION_OUTGOING,
                            status=TRADE_RESERVATION_HELD,
                        )
                    )
            provisional_rule_indices.add(index)
            plan.rule_results.append(
                TradeRulePlan(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    status=TRADE_PLAN_STATUS_PROVISIONAL,
                    reason=(
                        "Provisional only: the remote sender must prepare the exact batch "
                        "from fresh local lots, protections, storage, and gold."
                    ),
                    gold_amount=provisional_gold_amount,
                    item_quantity=estimated_quantity,
                    provisional=True,
                )
            )
            continue
        if sender_snapshot is None or (bool(rule.items) and not sender_lots_known):
            reason = _combined_reason(base_reasons or ["Sender has no eligible inventory snapshot."])
            plan.rule_results.append(
                TradeRulePlan(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    status=TRADE_PLAN_STATUS_BLOCKED,
                    reason=reason,
                    gold_amount=0,
                )
            )
            continue

        row_candidates: list[_RowCandidate] = []
        row_notes: list[str] = []
        row_block_reasons: list[str] = []
        completed_items = context.completed_rule_item_totals.get(
            rule.rule_id,
            {},
        )
        for row in rule.items:
            allowed = _allowed_states(sender_states, row, allowed_storage)
            if row.mode == TRADE_MODE_KEEP_QUANTITY and allowed:
                keep_key = (sender_slot, row.model_id, bool(row.from_xunlai))
                keep_reserved[keep_key] = _apply_keep_reservation(
                    allowed,
                    keep_quantity=max(0, int(row.quantity)),
                    already_reserved=keep_reserved.get(keep_key, 0),
                )
            available_total = sum(state.remaining for state in allowed)
            receiver_count = simulated_counts.get(receiver_slot, {}).get(
                row.model_id,
                0,
            )
            desired = _row_desired_quantity(
                row,
                available_total,
                receiver_count,
                max(0, int(completed_items.get(row.model_id, 0))),
            )
            candidates = _select_candidates(allowed, desired)
            selected_quantity = sum(quantity for _state, quantity in candidates)
            row_candidates.append(
                _RowCandidate(
                    row=row,
                    quantity=selected_quantity,
                    candidates=candidates,
                )
            )
            if row.model_id in incoming_models.get(sender_slot, set()):
                row_block_reasons.append("This row would forward an item received in the same run.")
            if selected_quantity <= 0:
                row_notes.append(
                    _zero_quantity_note(
                        row,
                        available_quantity=available_total,
                        receiver_count=receiver_count,
                        completed_quantity=max(
                            0,
                            int(completed_items.get(row.model_id, 0)),
                        ),
                    )
                )
                continue
            storage_lots = {
                state.lot.lot_key for state, _quantity in candidates if state.lot.location != TRADE_LOCATION_INVENTORY
            }
            if storage_lots:
                if not (sender_snapshot.storage_open and sender_snapshot.storage_reliable):
                    row_block_reasons.append("Required Xunlai storage is not open with a reliable scan.")
                elif sender_snapshot.bag_free_slots is None or sender_snapshot.bag_free_slots < len(storage_lots):
                    row_block_reasons.append("Not enough verified free bag slots for the planned Xunlai withdrawal.")

        capacity_block = False
        planned_limits: dict[int, int] = {}
        if not base_reasons and not row_block_reasons:
            for candidate in row_candidates:
                if candidate.quantity <= 0:
                    continue
                assert receiver_snapshot is not None
                capacity = _snapshot_capacity(
                    receiver_snapshot,
                    candidate.row.model_id,
                )
                if capacity is None:
                    base_reasons.append(f"Receiver capacity is unknown for model {candidate.row.model_id}.")
                    capacity_block = True
                    continue
                used = used_capacity.get(
                    (receiver_slot, candidate.row.model_id),
                    0,
                )
                remaining_capacity = max(0, capacity - used)
                if remaining_capacity <= 0:
                    base_reasons.append(f"Receiver has no remaining capacity for model {candidate.row.model_id}.")
                    capacity_block = True
                    continue
                planned_quantity = min(
                    candidate.quantity,
                    remaining_capacity,
                )
                planned_limits[candidate.row.model_id] = planned_quantity
                if planned_quantity < candidate.quantity:
                    row_notes.append(
                        f"Model {candidate.row.model_id} is limited by receiver capacity to {planned_quantity}."
                    )

        blocking_reasons = _combined_reason([*base_reasons, *row_block_reasons])
        if blocking_reasons or capacity_block:
            held_allocations: list[TradeItemAllocation] = []
            for candidate in row_candidates:
                if candidate.quantity <= 0:
                    continue
                held_allocations.extend(
                    _commit_candidates(
                        candidate.candidates,
                        candidate.quantity,
                    )
                )
            _append_item_reservation(
                plan.outgoing_reservations,
                participant_slot=sender_slot,
                rule_id=rule.rule_id,
                allocations=held_allocations,
                status=TRADE_RESERVATION_HELD,
            )
            reason = _combined_reason([blocking_reasons, *row_notes])
            plan.rule_results.append(
                TradeRulePlan(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    status=TRADE_PLAN_STATUS_BLOCKED,
                    reason=reason or "Trade rule is blocked by a safety gate.",
                    gold_amount=0,
                )
            )
            continue

        planned_allocations: list[TradeItemAllocation] = []
        planned_by_model: dict[int, int] = {}
        for candidate in row_candidates:
            planned_quantity = planned_limits.get(
                candidate.row.model_id,
                0,
            )
            if planned_quantity <= 0:
                continue
            committed = _commit_candidates(
                candidate.candidates,
                planned_quantity,
            )
            committed_quantity = sum(allocation.quantity for allocation in committed)
            if committed_quantity <= 0:
                continue
            planned_allocations.extend(committed)
            planned_by_model[candidate.row.model_id] = (
                planned_by_model.get(candidate.row.model_id, 0) + committed_quantity
            )
            used_capacity[(receiver_slot, candidate.row.model_id)] = (
                used_capacity.get(
                    (receiver_slot, candidate.row.model_id),
                    0,
                )
                + committed_quantity
            )
            simulated_counts.setdefault(receiver_slot, {})[candidate.row.model_id] = (
                simulated_counts.setdefault(receiver_slot, {}).get(
                    candidate.row.model_id,
                    0,
                )
                + committed_quantity
            )
            simulated_counts.setdefault(sender_slot, {})[candidate.row.model_id] = max(
                0,
                simulated_counts.setdefault(sender_slot, {}).get(
                    candidate.row.model_id,
                    0,
                )
                - committed_quantity,
            )
            incoming_models.setdefault(receiver_slot, set()).add(candidate.row.model_id)

        item_quantity = sum(allocation.quantity for allocation in planned_allocations)
        assigned_gold = 0
        if item_quantity > 0:
            _append_item_reservation(
                plan.outgoing_reservations,
                participant_slot=sender_slot,
                rule_id=rule.rule_id,
                allocations=planned_allocations,
                status=TRADE_RESERVATION_PLANNED,
            )
            _append_incoming_reservations(
                plan.incoming_reservations,
                receiver_slot=receiver_slot,
                rule_id=rule.rule_id,
                allocations=planned_allocations,
                status=TRADE_RESERVATION_PLANNED,
            )
            if pair_decision is not None and pair_decision.valid and pair_decision.amount > 0:
                assigned_gold = pair_decision.amount

            stacks = _make_offer_stacks(
                planned_allocations,
                context.stack_capacity_by_model,
            )
            rule_batches: list[TradePlannedBatch] = []
            for offset in range(0, len(stacks), max_offer_stacks):
                batch_stacks = tuple(stacks[offset : offset + max_offer_stacks])
                batch_gold = assigned_gold if offset == 0 else 0
                batch = TradePlannedBatch(
                    batch_index=len(plan.batches),
                    rule_id=rule.rule_id,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    items=batch_stacks,
                    gold_amount=batch_gold,
                    storage_withdrawals=_storage_withdrawals_for_batch(batch_stacks),
                    gold_direction=normalize_trade_gold_direction(rule.gold_direction),
                )
                plan.batches.append(batch)
                rule_batches.append(batch)
            if assigned_gold > 0:
                gold_payer_slot = (
                    sender_slot
                    if normalize_trade_gold_direction(rule.gold_direction) == TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
                    else receiver_slot
                )
                gold_payee_slot = receiver_slot if gold_payer_slot == sender_slot else sender_slot
                plan.gold_reservations.append(
                    TradeGoldReservation(
                        participant_slot=gold_payer_slot,
                        peer_slot=gold_payee_slot,
                        rule_id=rule.rule_id,
                        amount=assigned_gold,
                        direction=TRADE_RESERVATION_OUTGOING,
                        status=TRADE_RESERVATION_PLANNED,
                    )
                )
                plan.gold_reservations.append(
                    TradeGoldReservation(
                        participant_slot=gold_payee_slot,
                        peer_slot=gold_payer_slot,
                        rule_id=rule.rule_id,
                        amount=assigned_gold,
                        direction=TRADE_RESERVATION_INCOMING,
                        status=TRADE_RESERVATION_PLANNED,
                    )
                )
            plan.rule_results.append(
                TradeRulePlan(
                    rule_id=rule.rule_id,
                    name=rule.name,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    status=TRADE_PLAN_STATUS_PLANNED,
                    reason=_combined_reason(row_notes),
                    gold_amount=assigned_gold,
                    batches=tuple(rule_batches),
                    item_quantity=item_quantity,
                )
            )
            continue

        if rule.is_gold_only:
            if pair_decision is not None and pair_decision.valid and pair_decision.amount > 0:
                assigned_gold = pair_decision.amount
                batch = TradePlannedBatch(
                    batch_index=len(plan.batches),
                    rule_id=rule.rule_id,
                    sender_slot=sender_slot,
                    receiver_slot=receiver_slot,
                    items=(),
                    gold_amount=assigned_gold,
                    gold_direction=normalize_trade_gold_direction(rule.gold_direction),
                )
                plan.batches.append(batch)
                gold_payer_slot = (
                    sender_slot
                    if normalize_trade_gold_direction(rule.gold_direction) == TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
                    else receiver_slot
                )
                gold_payee_slot = receiver_slot if gold_payer_slot == sender_slot else sender_slot
                plan.gold_reservations.extend(
                    [
                        TradeGoldReservation(
                            participant_slot=gold_payer_slot,
                            peer_slot=gold_payee_slot,
                            rule_id=rule.rule_id,
                            amount=assigned_gold,
                            direction=TRADE_RESERVATION_OUTGOING,
                            status=TRADE_RESERVATION_PLANNED,
                        ),
                        TradeGoldReservation(
                            participant_slot=gold_payee_slot,
                            peer_slot=gold_payer_slot,
                            rule_id=rule.rule_id,
                            amount=assigned_gold,
                            direction=TRADE_RESERVATION_INCOMING,
                            status=TRADE_RESERVATION_PLANNED,
                        ),
                    ]
                )
                plan.rule_results.append(
                    TradeRulePlan(
                        rule_id=rule.rule_id,
                        name=rule.name,
                        sender_slot=sender_slot,
                        receiver_slot=receiver_slot,
                        status=TRADE_PLAN_STATUS_PLANNED,
                        reason="Gold-only transfer is planned.",
                        gold_amount=assigned_gold,
                        batches=(batch,),
                    )
                )
            else:
                gold_reason = (
                    pair_decision.reason
                    if pair_decision is not None and pair_decision.reason
                    else "The gold transfer was already assigned to an earlier rule for this receiver."
                )
                plan.rule_results.append(
                    TradeRulePlan(
                        rule_id=rule.rule_id,
                        name=rule.name,
                        sender_slot=sender_slot,
                        receiver_slot=receiver_slot,
                        status=TRADE_PLAN_STATUS_SKIPPED,
                        reason=gold_reason,
                        gold_amount=0,
                    )
                )
            continue

        skip_reason = _combined_reason(row_notes or ["No eligible item quantity is available for this rule."])
        plan.rule_results.append(
            TradeRulePlan(
                rule_id=rule.rule_id,
                name=rule.name,
                sender_slot=sender_slot,
                receiver_slot=receiver_slot,
                status=TRADE_PLAN_STATUS_SKIPPED,
                reason=skip_reason,
                gold_amount=0,
            )
        )

    planned_gold_rule_ids = {result.rule_id for result in plan.rule_results if result.gold_amount > 0}
    for rule_index, decision in rule_gold.items():
        if not decision.valid or decision.amount <= 0:
            continue
        if rule_index in provisional_rule_indices:
            continue
        rule = rules[rule_index]
        if rule.rule_id in planned_gold_rule_ids:
            continue
        gold_payer_slot = (
            rule.sender_slot
            if normalize_trade_gold_direction(rule.gold_direction) == TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
            else rule.receiver_slot
        )
        gold_payee_slot = rule.receiver_slot if gold_payer_slot == rule.sender_slot else rule.sender_slot
        plan.gold_reservations.append(
            TradeGoldReservation(
                participant_slot=gold_payer_slot,
                peer_slot=gold_payee_slot,
                rule_id=rule.rule_id,
                amount=decision.amount,
                direction=TRADE_RESERVATION_OUTGOING,
                status=TRADE_RESERVATION_HELD,
            )
        )
    return plan


def outgoing_reservation_item_ids(plan: TradePlan) -> set[int]:
    return {
        int(reservation.item_id)
        for reservation in plan.outgoing_reservations
        if reservation.item_id > 0 and reservation.quantity > 0
    }


def outgoing_reservation_item_ids_for_participants(
    plan: TradePlan,
    participant_slots: Iterable[str],
) -> set[int]:
    allowed_slots = {normalize_trade_slot(slot) for slot in participant_slots if normalize_trade_slot(slot)}
    return {
        int(reservation.item_id)
        for reservation in plan.outgoing_reservations
        if reservation.participant_slot in allowed_slots and reservation.item_id > 0 and reservation.quantity > 0
    }


def incoming_reservation_requirements(
    plan: TradePlan,
    participant_slots: Iterable[str],
) -> dict[tuple[int, str], int]:
    allowed_slots = {normalize_trade_slot(slot) for slot in participant_slots if normalize_trade_slot(slot)}
    requirements: dict[tuple[int, str], int] = {}
    for reservation in plan.incoming_reservations:
        if reservation.participant_slot not in allowed_slots:
            continue
        if reservation.quantity <= 0 or reservation.model_id <= 0:
            continue
        key = (int(reservation.model_id), str(reservation.variant_key or ""))
        requirements[key] = requirements.get(key, 0) + int(reservation.quantity)
    return requirements


def outgoing_reserved_gold_amount(
    plan: TradePlan,
    participant_slots: Iterable[str],
) -> int:
    allowed_slots = {normalize_trade_slot(slot) for slot in participant_slots if normalize_trade_slot(slot)}
    return sum(
        max(0, int(reservation.amount))
        for reservation in plan.gold_reservations
        if reservation.participant_slot in allowed_slots
        and reservation.direction == TRADE_RESERVATION_OUTGOING
        and reservation.amount > 0
    )


def incoming_reservation_counts(
    plan: TradePlan,
    participant_slot: str,
) -> dict[int, int]:
    normalized_slot = normalize_trade_slot(participant_slot)
    totals: dict[int, int] = {}
    for reservation in plan.incoming_reservations:
        if reservation.participant_slot != normalized_slot:
            continue
        totals[reservation.model_id] = totals.get(reservation.model_id, 0) + reservation.quantity
    return totals


def plan_requires_storage(plan: TradePlan) -> bool:
    return any(batch.storage_withdrawals for batch in plan.batches)


def planned_batches_for_pair(
    plan: TradePlan,
    sender_slot: str,
    receiver_slot: str,
) -> list[TradePlannedBatch]:
    normalized_sender = normalize_trade_slot(sender_slot)
    normalized_receiver = normalize_trade_slot(receiver_slot)
    return [
        batch
        for batch in plan.batches
        if batch.sender_slot == normalized_sender and batch.receiver_slot == normalized_receiver
    ]


def pair_has_planned_actions(
    plan: TradePlan,
    sender_slot: str,
    receiver_slot: str,
) -> bool:
    return bool(planned_batches_for_pair(plan, sender_slot, receiver_slot))


def local_slot() -> str:
    return TRADE_LOCAL_ACCOUNT_SLOT
