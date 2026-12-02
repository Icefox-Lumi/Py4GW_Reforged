"""Select, revalidate and account for admitted salvage work."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol

if TYPE_CHECKING:
    from Sources.icefox.MerchantRules.configuration import SalvageRule
    from Sources.icefox.MerchantRules.configuration import SellRule
    from Sources.icefox.MerchantRules.inventory_evidence import ArmorUpgradeIdentity
    from Sources.icefox.MerchantRules.inventory_evidence import ArmorUpgradeSnapshot
    from Sources.icefox.MerchantRules.inventory_evidence import InventoryItemInfo

type _Steps[T] = Generator[object, None, T]


class Candidate(Protocol):
    @property
    def item(self) -> InventoryItemInfo: ...

    @property
    def rule(self) -> SalvageRule: ...

    @property
    def rule_index(self) -> int: ...

    @property
    def reason(self) -> str: ...


class SlotResolution(Protocol):
    @property
    def selected_option(self) -> str: ...

    @property
    def matched_labels(self) -> tuple[str, ...]: ...


class TargetMatch(Protocol):
    @property
    def identifier(self) -> str: ...


class SalvageOutcome(Protocol):
    attempted: int
    completed: int
    unavailable: int
    depleted: int
    timeout_failures: int


class FormatLabels(Protocol):
    def __call__(self, labels: tuple[str, ...], /, *, limit: int) -> str: ...


class Result(Protocol):
    @property
    def success(self) -> bool: ...
    @property
    def reason(self) -> str: ...
    @property
    def status(self) -> str: ...
    @property
    def reserved_item_ids(self) -> tuple[int, ...]: ...


class ArmorBridge(Protocol):
    def salvage_exact_armor_upgrade(
        self, expected: ArmorUpgradeSnapshot, target: ArmorUpgradeIdentity, /, *, preferred_kit_id: int, timeout_ms: int
    ) -> _Steps[Result]: ...


class WeaponBridge(Protocol):
    def get_upgrade_for_option(self, item_id: int, option: object, /) -> tuple[str | None, str]: ...

    def salvage_exact_upgrade(
        self,
        item_id: int,
        option: object,
        /,
        *,
        expected_upgrade: str,
        preferred_kit_id: int,
        timeout_ms: int,
        debug_enabled: bool,
    ) -> _Steps[Result]: ...


class _BlockCheck(Protocol):
    def __call__(
        self,
        item: InventoryItemInfo,
        enabled_sell_rules: list[tuple[int, SellRule]],
        /,
        *,
        salvage_rule: SalvageRule,
        require_salvage_kit: bool,
        salvage_kit_id: int = ...,
        mode: str,
    ) -> str: ...


class _KitForOption(Protocol):
    def __call__(self, option: object, /, *, preferred_kit_id: int = ..., preferred_kit_model_id: int = ...) -> int: ...


class _Choice(Protocol):
    def __call__(self, item_id: int, /, *, timeout_ms: int = ...) -> _Steps[str]: ...


class _Warning[T](Protocol):
    def __call__(self, transaction: T, /, *, timeout_ms: int) -> _Steps[str]: ...


class _TransactionFactory[T](Protocol):
    def __call__(
        self,
        *,
        item_id: int,
        model_id: int,
        item_type_id: int,
        starting_quantity: int,
        kit_id: int,
        kit_model_id: int,
        selected_option: str,
        rule_index: int,
        rule: SalvageRule,
        mode: str,
        original_protection_rules: tuple[tuple[int, SellRule], ...],
        started: bool,
        materials_authorized: bool,
    ) -> T: ...


class _CandidateFactory[C](Protocol):
    def __call__(self, *, item: InventoryItemInfo, rule_index: int, rule: SalvageRule, reason: str) -> C: ...


class _OutcomeFactory[O](Protocol):
    def __call__(self, *, label: str, measure_label: str) -> O: ...


class _Stop[C](Protocol):
    def __call__(
        self,
        item: InventoryItemInfo,
        candidate: C,
        rules: list[tuple[int, SellRule]],
        /,
        *,
        mode: str,
        original_model_id: int,
        preferred_salvage_kit_id: int,
        preferred_salvage_kit_model_id: int,
    ) -> str: ...


class _SalvageOne[C](Protocol):
    def __call__(
        self,
        candidate: C,
        rules: list[tuple[int, SellRule]],
        /,
        *,
        auto_triggered: bool,
        preferred_salvage_kit_id: int,
        preferred_salvage_kit_model_id: int,
    ) -> _Steps[str]: ...


@dataclass(frozen=True)
class SalvageItemIO[P, T, M]:
    build_inventory_item_info: Callable[[], Callable[[int], InventoryItemInfo | None]]
    cancel_active_salvage_choice_dialog: Callable[[], Callable[[P], bool]]
    capture_armor_upgrade_snapshot: Callable[[], Callable[[int], tuple[ArmorUpgradeSnapshot | None, str]]]
    debug_log: Callable[[], Callable[[str], None]]
    format_compact_list: Callable[[], FormatLabels]
    format_inventory_item_log_label: Callable[[], Callable[[InventoryItemInfo], str]]
    format_salvage_rule_reference: Callable[[], Callable[[int, SalvageRule], str]]
    get_active_salvage_popup: Callable[[], Callable[[], P | None]]
    get_armor_upgrade_salvage_bridge: Callable[[], Callable[[], ArmorBridge]]
    get_auto_salvage_upgrade_slot_resolution: Callable[[], Callable[[SalvageRule, InventoryItemInfo], SlotResolution]]
    get_exact_upgrade_salvage_bridge: Callable[[], Callable[[], WeaponBridge]]
    get_inventory_item_ids: Callable[[], Callable[[], list[int]]]
    get_salvage_candidate_block_reason: Callable[[], _BlockCheck]
    get_salvage_kit_id_for_option: Callable[[], _KitForOption]
    get_salvage_kit_label: Callable[[], Callable[[int], str]]
    get_salvage_kit_model_id: Callable[[], Callable[[int], int]]
    get_salvage_rule_armor_upgrade_target_matches: Callable[
        [], Callable[[SalvageRule, InventoryItemInfo], Sequence[TargetMatch]]
    ]
    get_salvage_rule_filter_reason: Callable[[], Callable[[SalvageRule, InventoryItemInfo], str]]
    handle_material_salvage_choice_dialog: Callable[[], _Choice]
    mark_preview_dirty: Callable[[], Callable[[str], None]]
    queue_salvage_start: Callable[[], Callable[[int, int, int], _Steps[bool]]]
    reserve_execute_item_ids: Callable[[], Callable[[tuple[int, ...]], None]]
    salvage_flow_log: Callable[[], Callable[[str], None]]
    wait_and_confirm_materials_popup: Callable[[], _Warning[T]]
    debug_logging: Callable[[], bool]
    quantity_reader: Callable[[], Callable[[int], int]]
    wait: Callable[[], Callable[[int], _Steps[None]]]
    warning_type: Callable[[], M]
    console_log: Callable[[], Callable[[str, str, M], object]]
    module_name: Callable[[], str]
    salvage_option_materials: Callable[[], str]
    salvage_upgrade_options: Callable[[], frozenset[str]]
    rule_factory: Callable[[], type[SalvageRule]]
    slot_resolution_factory: Callable[[], Callable[[], SlotResolution]]
    upgrade_salvage_kit_model_ids: Callable[[], tuple[int, ...]]
    transaction_factory: Callable[[], _TransactionFactory[T]]
    get_salvage_option_label: Callable[[], Callable[[object], str]]
    is_auto_exact: Callable[[], Callable[[object], bool]]
    normalize_rarity_key: Callable[[], Callable[[str], str]]
    normalize_rule: Callable[[], Callable[[object], SalvageRule | None]]
    normalize_salvage_rule_mode: Callable[[], Callable[[object], str]]
    resolve_salvage_operation: Callable[[], Callable[[object], str]]
    safe_int: Callable[[], Callable[[object, int], int]]


@dataclass(frozen=True)
class SalvageStopIO:
    get_salvage_candidate_block_reason: Callable[[], _BlockCheck]
    get_salvage_kit_id_for_option: Callable[[], _KitForOption]
    salvage_option_default: Callable[[], str]
    rule_factory: Callable[[], type[SalvageRule]]
    normalize_rule: Callable[[], Callable[[object], SalvageRule | None]]
    resolve_salvage_operation: Callable[[], Callable[[object], str]]
    safe_int: Callable[[], Callable[[object, int], int]]


@dataclass(frozen=True)
class SalvageStackIO[C: Candidate, O: SalvageOutcome]:
    add_salvage_status_to_outcome: Callable[[], Callable[[O, str], None]]
    build_inventory_item_info: Callable[[], Callable[[int], InventoryItemInfo | None]]
    debug_log: Callable[[], Callable[[str], None]]
    get_salvage_stack_drain_stop_reason: Callable[[], _Stop[C]]
    salvage_candidate_allows_stack_drain: Callable[[], Callable[[C], bool]]
    salvage_one_item: Callable[[], _SalvageOne[C]]
    outcome_factory: Callable[[], _OutcomeFactory[O]]
    candidate_factory: Callable[[], _CandidateFactory[C]]
    rule_factory: Callable[[], type[SalvageRule]]
    normalize_rule: Callable[[], Callable[[object], SalvageRule | None]]
    safe_int: Callable[[], Callable[[object, int], int]]


def salvage_one_item_with_rule[P, T, M](
    candidate: Candidate,
    enabled_sell_rules: list[tuple[int, SellRule]],
    *,
    auto_triggered: bool = False,
    preferred_salvage_kit_id: int = 0,
    preferred_salvage_kit_model_id: int = 0,
    io: SalvageItemIO[P, T, M],
) -> Generator[object, None, str]:
    mode = "auto" if auto_triggered else "manual"
    item = candidate.item
    rule = io.normalize_rule()(candidate.rule) or io.rule_factory()()
    if io.get_salvage_rule_armor_upgrade_target_matches()(rule, item):
        io.reserve_execute_item_ids()((int(item.item_id),))
    live_item = io.build_inventory_item_info()(int(item.item_id))
    if live_item is None:
        return "missing_item"

    live_item_label = io.format_inventory_item_log_label()(live_item)
    preflight_block_reason = io.get_salvage_candidate_block_reason()(
        live_item,
        enabled_sell_rules,
        salvage_rule=rule,
        require_salvage_kit=False,
        mode=mode,
    )
    if preflight_block_reason:
        skip_message = f"MR Salvage recheck skipped {live_item_label} ({live_item.item_id}): {preflight_block_reason}"
        if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
            io.console_log()(io.module_name(), skip_message, io.warning_type())
        else:
            io.debug_log()(skip_message)
        return "blocked"

    configured_option = io.normalize_salvage_rule_mode()(rule.salvage_option)
    selected_option = io.resolve_salvage_operation()(configured_option)
    auto_slot_resolution = io.slot_resolution_factory()()
    if io.is_auto_exact()(configured_option):
        auto_slot_resolution = io.get_auto_salvage_upgrade_slot_resolution()(rule, live_item)
        if auto_slot_resolution.selected_option:
            selected_option = auto_slot_resolution.selected_option
    if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
        salvage_kit_id = io.get_salvage_kit_id_for_option()(
            selected_option,
            preferred_kit_id=preferred_salvage_kit_id,
            preferred_kit_model_id=preferred_salvage_kit_model_id,
        )
    else:
        salvage_kit_id = io.get_salvage_kit_id_for_option()(selected_option)
    block_reason = io.get_salvage_candidate_block_reason()(
        live_item,
        enabled_sell_rules,
        salvage_rule=rule,
        require_salvage_kit=True,
        salvage_kit_id=salvage_kit_id,
        mode=mode,
    )
    if block_reason:
        skip_message = f"MR Salvage recheck skipped {live_item_label} ({live_item.item_id}): {block_reason}"
        if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
            io.console_log()(io.module_name(), skip_message, io.warning_type())
        else:
            io.debug_log()(skip_message)
        return "blocked"

    item_id = int(live_item.item_id)
    starting_quantity = max(1, int(live_item.quantity))
    rarity_key = io.normalize_rarity_key()(str(live_item.rarity or ""))
    selection_reason = candidate.reason or io.get_salvage_rule_filter_reason()(rule, live_item)
    option_label = io.get_salvage_option_label()(configured_option)
    if io.is_auto_exact()(configured_option):
        if selected_option not in io.salvage_upgrade_options():
            skip_message = (
                f"MR Salvage recheck skipped {live_item_label} ({live_item.item_id}): "
                "specific upgrade salvage did not resolve to an upgrade slot"
            )
            if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
                io.console_log()(io.module_name(), skip_message, io.warning_type())
            else:
                io.debug_log()(skip_message)
            return "blocked"
        inferred_label = io.get_salvage_option_label()(selected_option)
        matched_label_text = io.format_compact_list()(auto_slot_resolution.matched_labels, limit=3)
        option_label = f"{option_label} -> {inferred_label}"
        if matched_label_text:
            selection_reason = f"{selection_reason}; inferred {inferred_label} from {matched_label_text}"
    io.debug_log()(
        f"MR Salvage starting {live_item_label} ({item_id}) using kit {int(salvage_kit_id)}; "
        f"{selection_reason}; {option_label}."
    )
    rule_reference = (
        io.format_salvage_rule_reference()(int(candidate.rule_index), rule)
        if int(candidate.rule_index) >= 0
        else "Salvage Rule"
    )
    io.salvage_flow_log()(
        f"MR Salvage matched {live_item_label} ({item_id}) with {rule_reference}: "
        f"requested={option_label}; kit={int(salvage_kit_id)} ({io.get_salvage_kit_label()(int(salvage_kit_id))})."
    )

    if selected_option in io.salvage_upgrade_options():
        armor_target_matches = io.get_salvage_rule_armor_upgrade_target_matches()(
            rule,
            live_item,
        )
        if armor_target_matches:
            if len(armor_target_matches) != 1:
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage skipped {live_item_label} ({item_id}): "
                    "specific upgrade salvage ambiguous: one rule matched both installed armor upgrades.",
                    io.warning_type(),
                )
                return "blocked"
            target_match = armor_target_matches[0]
            expected_armor, capture_reason = io.capture_armor_upgrade_snapshot()(item_id)
            if expected_armor is None:
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage skipped {live_item_label} ({item_id}): "
                    f"{capture_reason or 'exact armor-upgrade snapshot is unavailable'}.",
                    io.warning_type(),
                )
                return "blocked"
            expected_target = next(
                (
                    upgrade
                    for upgrade in expected_armor.upgrades
                    if upgrade.identifier == target_match.identifier and upgrade.option == selected_option
                ),
                None,
            )
            if expected_target is None:
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage skipped {live_item_label} ({item_id}): "
                    "selected exact armor target changed before extraction.",
                    io.warning_type(),
                )
                return "blocked"
            armor_bridge_result = yield from (
                io.get_armor_upgrade_salvage_bridge()().salvage_exact_armor_upgrade(
                    expected_armor,
                    expected_target,
                    preferred_kit_id=int(salvage_kit_id),
                    timeout_ms=5000,
                )
            )
            io.reserve_execute_item_ids()(tuple(getattr(armor_bridge_result, "reserved_item_ids", ()) or ()))
            armor_bridge_status = str(getattr(armor_bridge_result, "status", "") or "failed")
            armor_bridge_reason = str(getattr(armor_bridge_result, "reason", "") or "").strip()
            if not bool(getattr(armor_bridge_result, "success", False)):
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage skipped {live_item_label} ({item_id}): "
                    f"{armor_bridge_reason or 'exact armor-upgrade salvage failed'}.",
                    io.warning_type(),
                )
                return armor_bridge_status if armor_bridge_status in {"blocked", "failed"} else "failed"
            completion_detail = f" ({armor_bridge_reason})" if armor_bridge_reason else ""
            io.salvage_flow_log()(
                f"MR Salvage verified exact {expected_target.semantic_kind} removal "
                f"for item {item_id}{completion_detail}."
            )
            return armor_bridge_status if armor_bridge_status in {"processed", "salvaged"} else "processed"

        exact_bridge = io.get_exact_upgrade_salvage_bridge()()
        expected_upgrade, capture_reason = exact_bridge.get_upgrade_for_option(item_id, selected_option)
        if capture_reason or not expected_upgrade:
            io.console_log()(
                io.module_name(),
                f"MR Salvage skipped {live_item_label} ({item_id}): "
                f"{capture_reason or 'targeted upgrade slot is empty'}.",
                io.warning_type(),
            )
            return "blocked"
        bridge_result = yield from exact_bridge.salvage_exact_upgrade(
            item_id,
            selected_option,
            expected_upgrade=expected_upgrade,
            preferred_kit_id=int(salvage_kit_id),
            timeout_ms=5000,
            debug_enabled=bool(io.debug_logging()),
        )
        bridge_status = str(getattr(bridge_result, "status", "") or "failed")
        bridge_reason = str(getattr(bridge_result, "reason", "") or "").strip()
        if not bool(getattr(bridge_result, "success", False)):
            io.console_log()(
                io.module_name(),
                f"MR Salvage skipped {live_item_label} ({item_id}): "
                f"{bridge_reason or 'exact-upgrade salvage backend failed'}.",
                io.warning_type(),
            )
            return bridge_status if bridge_status in {"blocked", "failed"} else "failed"
        io.salvage_flow_log()(
            f"MR Salvage verified {io.get_salvage_option_label()(selected_option)} removal for item {item_id}."
        )
        return bridge_status if bridge_status in {"processed", "salvaged"} else "processed"

    else:
        salvage_kit_model_id = io.get_salvage_kit_model_id()(int(salvage_kit_id))
        uses_upgrade_kit_choice = int(salvage_kit_model_id) in io.upgrade_salvage_kit_model_ids()
        active_popup = io.get_active_salvage_popup()()
        if active_popup is not None:
            cancelled = io.cancel_active_salvage_choice_dialog()(active_popup)
            stale_popup_message = (
                f"MR Salvage found a stale salvage popup before starting item {item_id}; "
                f"it was {'cancelled' if cancelled else 'not safely cancellable'}. "
                "Run Preview again before Execute."
            )
            io.mark_preview_dirty()(stale_popup_message)
            io.console_log()(io.module_name(), stale_popup_message, io.warning_type())
            return "failed"

        started = yield from io.queue_salvage_start()(item_id, int(salvage_kit_id), 1)
        if not started:
            return "failed"
        materials_transaction = io.transaction_factory()(
            item_id=int(item_id),
            model_id=int(live_item.model_id),
            item_type_id=int(live_item.item_type_id),
            starting_quantity=int(starting_quantity),
            kit_id=int(salvage_kit_id),
            kit_model_id=int(salvage_kit_model_id),
            selected_option=str(selected_option),
            rule_index=int(candidate.rule_index),
            rule=rule,
            mode=mode,
            original_protection_rules=tuple(enabled_sell_rules),
            started=True,
            materials_authorized=selected_option == io.salvage_option_materials(),
        )
        choice_dialog_status = "not_visible"
        if uses_upgrade_kit_choice:
            choice_dialog_status = yield from io.handle_material_salvage_choice_dialog()(item_id)
            if choice_dialog_status not in {"handled", "not_visible"}:
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage could not select materials for item {item_id}: {choice_dialog_status}.",
                    io.warning_type(),
                )
                return "failed"
        if choice_dialog_status == "handled":
            materials_confirm_status = "handled"
        elif rarity_key in {"purple", "gold"}:
            if uses_upgrade_kit_choice:
                materials_confirm_status = yield from io.handle_material_salvage_choice_dialog()(
                    item_id,
                    timeout_ms=2500,
                )
            else:
                materials_confirm_status = yield from io.wait_and_confirm_materials_popup()(
                    materials_transaction,
                    timeout_ms=2500,
                )
            if materials_confirm_status != "handled":
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage did not find the materials confirmation for item {item_id}.",
                    io.warning_type(),
                )
                return "failed"
        else:
            popup_timeout_ms = 700
            if (
                rarity_key in {"white", "common"}
                and bool(getattr(live_item, "is_stackable", False))
                and selected_option == io.salvage_option_materials()
                and not uses_upgrade_kit_choice
            ):
                popup_timeout_ms = 50
            if uses_upgrade_kit_choice:
                materials_confirm_status = yield from io.handle_material_salvage_choice_dialog()(
                    item_id,
                    timeout_ms=popup_timeout_ms,
                )
            else:
                materials_confirm_status = yield from io.wait_and_confirm_materials_popup()(
                    materials_transaction,
                    timeout_ms=popup_timeout_ms,
                )
            if materials_confirm_status not in {"handled", "not_visible"}:
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage could not accept materials confirmation for item {item_id}: {materials_confirm_status}.",
                    io.warning_type(),
                )
                return "failed"

    waited_ms = 0
    while waited_ms <= 10000:
        yield from io.wait()(50)
        waited_ms += 50
        if item_id not in set(io.get_inventory_item_ids()()):
            io.debug_log()(f"MR Salvage completed {live_item_label} ({item_id}); item left inventory.")
            return "salvaged_item_gone"
        try:
            current_quantity = max(0, int(io.quantity_reader()(item_id)))
        except Exception:
            current_quantity = starting_quantity
        if current_quantity < starting_quantity:
            io.debug_log()(f"MR Salvage completed {live_item_label} ({item_id}); quantity dropped.")
            return "salvaged"
        current_item = io.build_inventory_item_info()(item_id)
        if current_item is not None and not bool(current_item.salvageable):
            io.debug_log()(f"MR Salvage processed {live_item_label} ({item_id}); item is no longer salvageable.")
            return "processed"
    io.console_log()(io.module_name(), f"MR Salvage timed out waiting for result on item {item_id}.", io.warning_type())
    return "failed"


def add_salvage_status_to_outcome(outcome: SalvageOutcome, status: str) -> None:
    safe_status = str(status or "")
    if safe_status in {"salvaged", "salvaged_item_gone", "processed"}:
        outcome.completed += 1
    elif safe_status == "missing_item":
        outcome.depleted += 1
    elif safe_status == "blocked":
        outcome.unavailable += 1
    else:
        outcome.timeout_failures += 1


def get_salvage_stack_drain_stop_reason(
    live_item: InventoryItemInfo | None,
    candidate: Candidate,
    enabled_sell_rules: list[tuple[int, SellRule]],
    *,
    mode: str,
    original_model_id: int,
    preferred_salvage_kit_id: int = 0,
    preferred_salvage_kit_model_id: int = 0,
    io: SalvageStopIO,
) -> str:
    if live_item is None:
        return "stack is gone"
    if int(live_item.model_id) != int(original_model_id):
        return "item changed"
    rule = io.normalize_rule()(candidate.rule) or io.rule_factory()()
    selected_option = io.resolve_salvage_operation()(getattr(rule, "salvage_option", io.salvage_option_default()))
    if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
        salvage_kit_id = io.get_salvage_kit_id_for_option()(
            selected_option,
            preferred_kit_id=preferred_salvage_kit_id,
            preferred_kit_model_id=preferred_salvage_kit_model_id,
        )
    else:
        salvage_kit_id = io.get_salvage_kit_id_for_option()(selected_option)
    return io.get_salvage_candidate_block_reason()(
        live_item,
        enabled_sell_rules,
        salvage_rule=rule,
        require_salvage_kit=True,
        salvage_kit_id=salvage_kit_id,
        mode=mode,
    )


def salvage_candidate_with_stack_drain[C: Candidate, O: SalvageOutcome](
    candidate: C,
    enabled_sell_rules: list[tuple[int, SellRule]],
    *,
    auto_triggered: bool = False,
    preferred_salvage_kit_id: int = 0,
    preferred_salvage_kit_model_id: int = 0,
    io: SalvageStackIO[C, O],
) -> Generator[object, None, O]:
    outcome = io.outcome_factory()(label="MR Salvage", measure_label="items")
    mode = "auto" if auto_triggered else "manual"
    original_item_id = max(0, io.safe_int()(getattr(candidate.item, "item_id", 0), 0))
    original_model_id = max(0, io.safe_int()(getattr(candidate.item, "model_id", 0), 0))
    drain_stack = io.salvage_candidate_allows_stack_drain()(candidate)
    max_attempts = max(1, int(getattr(candidate.item, "quantity", 1))) if drain_stack else 1
    rule = io.normalize_rule()(candidate.rule) or io.rule_factory()()

    for _attempt_index in range(max_attempts):
        live_item = io.build_inventory_item_info()(original_item_id)
        if live_item is None:
            if outcome.completed <= 0:
                outcome.depleted += 1
            else:
                io.debug_log()(f"MR Salvage stack drain stopped for item {original_item_id}: stack is gone.")
            break
        if int(live_item.model_id) != int(original_model_id):
            if outcome.completed <= 0:
                outcome.unavailable += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: "
                f"model changed from {original_model_id} to {int(live_item.model_id)}."
            )
            break

        before_quantity = max(1, int(live_item.quantity))
        live_candidate = io.candidate_factory()(
            item=live_item,
            rule_index=int(candidate.rule_index),
            rule=rule,
            reason=str(candidate.reason or ""),
        )
        status = yield from io.salvage_one_item()(
            live_candidate,
            enabled_sell_rules,
            auto_triggered=auto_triggered,
            preferred_salvage_kit_id=preferred_salvage_kit_id,
            preferred_salvage_kit_model_id=preferred_salvage_kit_model_id,
        )
        if not drain_stack:
            io.add_salvage_status_to_outcome()(outcome, status)
            break
        if status != "salvaged":
            if status == "salvaged_item_gone":
                outcome.completed += 1
                break
            io.add_salvage_status_to_outcome()(outcome, status)
            break

        live_after = io.build_inventory_item_info()(original_item_id)
        if live_after is None:
            outcome.completed += 1
            break
        if int(live_after.model_id) != int(original_model_id):
            outcome.completed += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: "
                f"model changed from {original_model_id} to {int(live_after.model_id)}."
            )
            break

        after_quantity = max(0, int(live_after.quantity))
        if after_quantity >= before_quantity:
            outcome.timeout_failures += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: "
                f"quantity did not decrease ({before_quantity} -> {after_quantity})."
            )
            break

        outcome.completed += 1
        if after_quantity <= 0:
            break

        stop_reason = io.get_salvage_stack_drain_stop_reason()(
            live_after,
            live_candidate,
            enabled_sell_rules,
            mode=mode,
            original_model_id=original_model_id,
            preferred_salvage_kit_id=preferred_salvage_kit_id,
            preferred_salvage_kit_model_id=preferred_salvage_kit_model_id,
        )
        if stop_reason:
            outcome.unavailable += 1
            io.debug_log()(f"MR Salvage stack drain stopped for item {original_item_id}: {stop_reason}.")
            break

    return outcome
