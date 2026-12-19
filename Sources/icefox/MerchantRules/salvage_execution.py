"""Select, revalidate and account for admitted salvage work."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING
from typing import Literal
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


@dataclass(frozen=True)
class SalvageActionAuthorization:
    clicked: bool
    original_protection_rules: tuple[tuple[int, SellRule], ...]
    expected_item_id: int
    expected_model_id: int
    expected_item_type_id: int
    expected_quantity: int


@dataclass(frozen=True)
class SalvageActionCheck:
    status: Literal["allowed", "missing_item", "blocked"]
    item: InventoryItemInfo | None = None
    quantity: int | None = None
    salvageable: bool | None = None
    reason: str = ""
    failure_kind: Literal["", "policy", "uncertain"] = ""


class ArmorBridge(Protocol):
    def salvage_exact_armor_upgrade(
        self,
        expected: ArmorUpgradeSnapshot,
        target: ArmorUpgradeIdentity,
        /,
        *,
        preferred_kit_id: int,
        timeout_ms: int,
        authorization: SalvageActionAuthorization,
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
        authorization: SalvageActionAuthorization,
    ) -> _Steps[Result]: ...


class _ActionCheck(Protocol):
    def __call__(
        self,
        authorization: SalvageActionAuthorization,
        /,
        *,
        observe_quantity: bool = False,
        allow_missing: bool = False,
    ) -> SalvageActionCheck: ...


class _QueueSalvageStart(Protocol):
    def __call__(
        self,
        item_id: int,
        salvage_kit_id: int,
        attempt: int,
        /,
        *,
        authorization: SalvageActionAuthorization,
    ) -> _Steps[Literal["started", "blocked", "failed"]]: ...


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


class _Choice[T](Protocol):
    def __call__(self, transaction: T, /, *, timeout_ms: int = ...) -> _Steps[str]: ...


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
        authorization: SalvageActionAuthorization,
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
        authorization: SalvageActionAuthorization | None = None,
        prechecked_item: InventoryItemInfo | None = None,
    ) -> _Steps[str]: ...


@dataclass(frozen=True)
class SalvageItemIO[P, T, M]:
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
    get_salvage_action_check: Callable[[], _ActionCheck]
    get_salvage_candidate_block_reason: Callable[[], _BlockCheck]
    get_salvage_kit_id_for_option: Callable[[], _KitForOption]
    get_salvage_kit_label: Callable[[], Callable[[int], str]]
    get_salvage_kit_model_id: Callable[[], Callable[[int], int]]
    get_salvage_rule_armor_upgrade_target_matches: Callable[
        [], Callable[[SalvageRule, InventoryItemInfo], Sequence[TargetMatch]]
    ]
    get_salvage_rule_filter_reason: Callable[[], Callable[[SalvageRule, InventoryItemInfo], str]]
    handle_material_salvage_choice_dialog: Callable[[], _Choice[T]]
    mark_preview_dirty: Callable[[], Callable[[str], None]]
    queue_salvage_start: Callable[[], _QueueSalvageStart]
    reserve_execute_item_ids: Callable[[], Callable[[tuple[int, ...]], None]]
    salvage_flow_log: Callable[[], Callable[[str], None]]
    wait_and_confirm_materials_popup: Callable[[], _Warning[T]]
    debug_logging: Callable[[], bool]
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
    debug_log: Callable[[], Callable[[str], None]]
    get_salvage_action_check: Callable[[], _ActionCheck]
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
    authorization: SalvageActionAuthorization | None = None,
    prechecked_item: InventoryItemInfo | None = None,
    io: SalvageItemIO[P, T, M],
) -> Generator[object, None, str]:
    mode = "auto" if auto_triggered else "manual"
    item = candidate.item
    frozen_candidate_rule = deepcopy(candidate.rule)
    rule = deepcopy(io.normalize_rule()(frozen_candidate_rule) or io.rule_factory()())

    if (authorization is None) != (prechecked_item is None):
        io.debug_log()(
            f"MR Salvage blocked for item {getattr(item, 'item_id', 0)}: "
            "authorization and prechecked item must be supplied together or both omitted."
        )
        return "blocked"
    if authorization is None:
        try:
            frozen_original_rules = deepcopy(tuple(enabled_sell_rules))
        except Exception as exc:
            io.debug_log()(f"MR Salvage blocked: could not freeze original protection rules: {exc}")
            return "blocked"
        raw_item_id = getattr(item, "item_id", None)
        raw_model_id = getattr(item, "model_id", None)
        raw_item_type_id = getattr(item, "item_type_id", None)
        raw_quantity = getattr(item, "quantity", None)
        raw_rule_index = getattr(candidate, "rule_index", None)
        if (
            type(raw_item_id) is not int
            or raw_item_id <= 0
            or type(raw_model_id) is not int
            or raw_model_id <= 0
            or type(raw_item_type_id) is not int
            or raw_item_type_id < 0
            or type(raw_quantity) is not int
            or raw_quantity <= 0
            or type(raw_rule_index) is not int
        ):
            io.debug_log()(
                f"MR Salvage blocked for item {raw_item_id!r}: candidate identity, quantity or rule index is malformed."
            )
            return "blocked"
        authorization = SalvageActionAuthorization(
            clicked=raw_rule_index < 0,
            original_protection_rules=frozen_original_rules,
            expected_item_id=raw_item_id,
            expected_model_id=raw_model_id,
            expected_item_type_id=raw_item_type_id,
            expected_quantity=raw_quantity,
        )
    if not isinstance(authorization, SalvageActionAuthorization):
        io.debug_log()("MR Salvage blocked: authorization record is malformed.")
        return "blocked"
    if (
        type(authorization.clicked) is not bool
        or not isinstance(authorization.original_protection_rules, tuple)
        or type(authorization.expected_item_id) is not int
        or authorization.expected_item_id <= 0
        or type(authorization.expected_model_id) is not int
        or authorization.expected_model_id <= 0
        or type(authorization.expected_item_type_id) is not int
        or authorization.expected_item_type_id < 0
        or type(authorization.expected_quantity) is not int
        or authorization.expected_quantity <= 0
    ):
        io.debug_log()("MR Salvage blocked: authorization identity or expected quantity is malformed.")
        return "blocked"
    for protection_entry in authorization.original_protection_rules:
        if (
            not isinstance(protection_entry, tuple)
            or len(protection_entry) != 2
            or type(protection_entry[0]) is not int
            or protection_entry[1] is None
        ):
            io.debug_log()("MR Salvage blocked: frozen original protection rules are malformed.")
            return "blocked"

    def validate_allowed_check(
        check: object,
        *,
        expected_quantity: int | None = None,
        require_salvageable: bool = False,
    ) -> bool:
        if not isinstance(check, SalvageActionCheck):
            return False
        if check.status != "allowed" or check.item is None or check.failure_kind != "":
            return False
        if type(check.quantity) is not int or check.quantity < 0:
            return False
        if expected_quantity is not None and check.quantity != expected_quantity:
            return False
        if type(check.salvageable) is not bool:
            return False
        if require_salvageable and check.salvageable is not True:
            return False
        observed = check.item
        if type(getattr(observed, "item_id", None)) is not int or observed.item_id != authorization.expected_item_id:
            return False
        if type(getattr(observed, "model_id", None)) is not int or observed.model_id != authorization.expected_model_id:
            return False
        if (
            type(getattr(observed, "item_type_id", None)) is not int
            or observed.item_type_id != authorization.expected_item_type_id
        ):
            return False
        if type(getattr(observed, "quantity", None)) is not int or observed.quantity != check.quantity:
            return False
        if type(getattr(observed, "salvageable", None)) is not bool or observed.salvageable is not check.salvageable:
            return False
        return True

    def read_action_check(*, observe_quantity: bool, allow_missing: bool) -> SalvageActionCheck | None:
        try:
            check = io.get_salvage_action_check()(
                authorization,
                observe_quantity=observe_quantity,
                allow_missing=allow_missing,
            )
        except Exception as exc:
            io.debug_log()(f"MR Salvage action check failed for item {authorization.expected_item_id}: {exc}")
            return None
        if not isinstance(check, SalvageActionCheck):
            io.debug_log()(
                f"MR Salvage action check returned malformed result for item {authorization.expected_item_id}."
            )
            return None
        return check

    if io.get_salvage_rule_armor_upgrade_target_matches()(rule, item):
        io.reserve_execute_item_ids()((int(item.item_id),))

    admitted_salvageable = True
    if prechecked_item is not None:
        prechecked_quantity = getattr(prechecked_item, "quantity", None)
        if (
            type(getattr(prechecked_item, "item_id", None)) is not int
            or prechecked_item.item_id != authorization.expected_item_id
            or type(getattr(prechecked_item, "model_id", None)) is not int
            or prechecked_item.model_id != authorization.expected_model_id
            or type(getattr(prechecked_item, "item_type_id", None)) is not int
            or prechecked_item.item_type_id != authorization.expected_item_type_id
            or type(prechecked_quantity) is not int
            or prechecked_quantity != authorization.expected_quantity
            or getattr(prechecked_item, "salvageable", None) is not True
        ):
            io.debug_log()(
                f"MR Salvage blocked for item {authorization.expected_item_id}: "
                "prechecked item is malformed or does not match the authorization."
            )
            return "blocked"
        live_item = prechecked_item
    else:
        initial_check = read_action_check(observe_quantity=False, allow_missing=True)
        if initial_check is None:
            return "blocked"
        if initial_check.status == "missing_item":
            io.debug_log()(f"MR Salvage missing item {authorization.expected_item_id}: item is absent from inventory.")
            return "missing_item"
        if initial_check.status == "blocked":
            initial_item = initial_check.item
            initial_label = (
                io.format_inventory_item_log_label()(initial_item)
                if initial_item is not None
                else f"item {authorization.expected_item_id}"
            )
            skip_message = (
                f"MR Salvage recheck skipped {initial_label} ({authorization.expected_item_id}): "
                f"{initial_check.reason or 'salvage action is blocked'}"
            )
            if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
                io.console_log()(io.module_name(), skip_message, io.warning_type())
            else:
                io.debug_log()(skip_message)
            return "blocked"
        if not validate_allowed_check(
            initial_check,
            expected_quantity=authorization.expected_quantity,
            require_salvageable=True,
        ):
            io.debug_log()(
                f"MR Salvage blocked for item {authorization.expected_item_id}: "
                "initial action check returned an inconsistent or unverified item."
            )
            return "blocked"
        assert initial_check.item is not None
        live_item = initial_check.item
        admitted_salvageable = initial_check.salvageable is True

    live_item_label = io.format_inventory_item_log_label()(live_item)
    original_protection_rules = list(authorization.original_protection_rules)
    preflight_block_reason = io.get_salvage_candidate_block_reason()(
        live_item,
        original_protection_rules,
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
        original_protection_rules,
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

    kit_action_check = read_action_check(observe_quantity=False, allow_missing=False)
    if kit_action_check is None or kit_action_check.status == "blocked":
        reason = (
            kit_action_check.reason
            if kit_action_check is not None and kit_action_check.reason
            else "target could not be revalidated after salvage kit selection"
        )
        skip_message = f"MR Salvage recheck skipped {live_item_label} ({live_item.item_id}): {reason}"
        if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
            io.console_log()(io.module_name(), skip_message, io.warning_type())
        else:
            io.debug_log()(skip_message)
        return "blocked"
    if not validate_allowed_check(
        kit_action_check,
        expected_quantity=authorization.expected_quantity,
        require_salvageable=True,
    ):
        skip_message = (
            f"MR Salvage recheck skipped {live_item_label} ({live_item.item_id}): "
            "post-kit action check returned an inconsistent or unverified item."
        )
        if max(0, io.safe_int()(preferred_salvage_kit_id, 0)) > 0:
            io.console_log()(io.module_name(), skip_message, io.warning_type())
        else:
            io.debug_log()(skip_message)
        return "blocked"
    assert kit_action_check.item is not None
    live_item = kit_action_check.item
    live_item_label = io.format_inventory_item_log_label()(live_item)
    admitted_salvageable = admitted_salvageable and kit_action_check.salvageable is True

    item_id = int(live_item.item_id)
    starting_quantity = authorization.expected_quantity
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
                    authorization=authorization,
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
            authorization=authorization,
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

        start_status = yield from io.queue_salvage_start()(
            item_id,
            int(salvage_kit_id),
            1,
            authorization=authorization,
        )
        if start_status == "blocked":
            io.debug_log()(f"MR Salvage start blocked for item {item_id} before native action.")
            return "blocked"
        if start_status != "started":
            io.debug_log()(f"MR Salvage start failed for item {item_id}: {start_status}.")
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
            original_protection_rules=authorization.original_protection_rules,
            authorization=authorization,
            started=True,
            materials_authorized=selected_option == io.salvage_option_materials(),
        )
        if uses_upgrade_kit_choice:
            if rarity_key in {"purple", "gold"}:
                materials_timeout_ms = 1200 + 2500
                require_handled = True
            else:
                materials_timeout_ms = 1200 + 700
                require_handled = False
            materials_confirm_status = yield from io.handle_material_salvage_choice_dialog()(
                materials_transaction,
                timeout_ms=materials_timeout_ms,
            )
            if materials_confirm_status == "blocked":
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage blocked materials confirmation for item {item_id}: " f"{materials_confirm_status}.",
                    io.warning_type(),
                )
                return "blocked"
            if require_handled and materials_confirm_status != "handled":
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage did not find the materials confirmation for item {item_id}.",
                    io.warning_type(),
                )
                return "failed"
            if not require_handled and materials_confirm_status not in {"handled", "not_visible"}:
                io.console_log()(
                    io.module_name(),
                    f"MR Salvage could not accept materials confirmation for item {item_id}: "
                    f"{materials_confirm_status}.",
                    io.warning_type(),
                )
                return "failed"
        elif rarity_key in {"purple", "gold"}:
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
            ):
                popup_timeout_ms = 50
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
        observation_check = read_action_check(observe_quantity=True, allow_missing=True)
        if observation_check is None:
            return "failed"
        if observation_check.status == "blocked":
            io.debug_log()(
                f"MR Salvage completion unverified for {live_item_label} ({item_id}): "
                f"{observation_check.reason or 'blocked observation'}"
            )
            return "failed"
        if observation_check.status == "missing_item":
            if (
                observation_check.item is not None
                or observation_check.quantity is not None
                or observation_check.salvageable is not None
                or observation_check.failure_kind != ""
            ):
                io.debug_log()(
                    f"MR Salvage completion malformed for {live_item_label} ({item_id}): "
                    "inconsistent missing-item result."
                )
                return "failed"
            if starting_quantity == 1:
                io.debug_log()(f"MR Salvage completed {live_item_label} ({item_id}); conclusive final-unit absence.")
                return "salvaged_item_gone"
            io.debug_log()(
                f"MR Salvage stack drain failed for {live_item_label} ({item_id}): "
                "whole multi-unit stack disappeared after one start."
            )
            return "failed"
        if observation_check.status != "allowed" or not validate_allowed_check(
            observation_check,
            expected_quantity=None,
            require_salvageable=False,
        ):
            io.debug_log()(
                f"MR Salvage completion malformed for {live_item_label} ({item_id}): "
                "inconsistent observation result."
            )
            return "failed"
        assert observation_check.quantity is not None
        observed_quantity = observation_check.quantity
        if observed_quantity == starting_quantity - 1:
            io.debug_log()(
                f"MR Salvage completed {live_item_label} ({item_id}); exact quantity decrement "
                f"{starting_quantity} -> {observed_quantity}."
            )
            return "salvaged"
        if observed_quantity < starting_quantity - 1:
            io.debug_log()(
                f"MR Salvage failed for {live_item_label} ({item_id}); contradictory quantity "
                f"{starting_quantity} -> {observed_quantity}."
            )
            return "failed"
        if observed_quantity == starting_quantity:
            if observation_check.salvageable is False:
                if admitted_salvageable is True:
                    io.debug_log()(
                        f"MR Salvage processed {live_item_label} ({item_id}); item is no longer salvageable."
                    )
                    return "processed"
                io.debug_log()(
                    f"MR Salvage failed for {live_item_label} ({item_id}): "
                    "processed transition lacked an admitted salvageable state."
                )
                return "failed"
            continue
        io.debug_log()(
            f"MR Salvage failed for {live_item_label} ({item_id}); quantity increased "
            f"{starting_quantity} -> {observed_quantity}."
        )
        return "failed"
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
    frozen_candidate_rule = deepcopy(candidate.rule)
    rule = deepcopy(io.normalize_rule()(frozen_candidate_rule) or io.rule_factory()())
    original_protection_rules = deepcopy(tuple(enabled_sell_rules))

    def blocked_check(reason: str) -> SalvageActionCheck:
        return SalvageActionCheck(status="blocked", reason=reason, failure_kind="uncertain")

    def read_action_check(authorization: SalvageActionAuthorization) -> SalvageActionCheck:
        try:
            check = io.get_salvage_action_check()(
                authorization,
                observe_quantity=False,
                allow_missing=True,
            )
        except Exception as exc:
            io.debug_log()(f"MR Salvage stack action check failed for item {authorization.expected_item_id}: {exc}")
            return blocked_check(str(exc))
        if not isinstance(check, SalvageActionCheck):
            return blocked_check("salvage action check returned malformed result")
        return check

    def valid_allowed_check(
        check: SalvageActionCheck,
        authorization: SalvageActionAuthorization,
    ) -> bool:
        if check.status != "allowed" or check.item is None or check.failure_kind != "":
            return False
        if type(check.quantity) is not int or check.quantity != authorization.expected_quantity:
            return False
        if check.salvageable is not True:
            return False
        observed = check.item
        if type(getattr(observed, "item_id", None)) is not int or observed.item_id != authorization.expected_item_id:
            return False
        if type(getattr(observed, "model_id", None)) is not int or observed.model_id != authorization.expected_model_id:
            return False
        if (
            type(getattr(observed, "item_type_id", None)) is not int
            or observed.item_type_id != authorization.expected_item_type_id
        ):
            return False
        if type(getattr(observed, "quantity", None)) is not int or observed.quantity != check.quantity:
            return False
        if type(getattr(observed, "salvageable", None)) is not bool or observed.salvageable is not True:
            return False
        return True

    def valid_policy_blocked_remainder(
        check: SalvageActionCheck,
        authorization: SalvageActionAuthorization,
    ) -> bool:
        if check.status != "blocked" or check.failure_kind != "policy":
            return False
        if check.item is None or type(check.quantity) is not int or check.quantity != authorization.expected_quantity:
            return False
        if type(check.salvageable) is not bool:
            return False
        observed = check.item
        if type(getattr(observed, "item_id", None)) is not int or observed.item_id != authorization.expected_item_id:
            return False
        if type(getattr(observed, "model_id", None)) is not int or observed.model_id != authorization.expected_model_id:
            return False
        if (
            type(getattr(observed, "item_type_id", None)) is not int
            or observed.item_type_id != authorization.expected_item_type_id
        ):
            return False
        if type(getattr(observed, "quantity", None)) is not int or observed.quantity != check.quantity:
            return False
        if type(getattr(observed, "salvageable", None)) is not bool or observed.salvageable is not check.salvageable:
            return False
        return True

    raw_item_id = getattr(candidate.item, "item_id", None)
    raw_model_id = getattr(candidate.item, "model_id", None)
    raw_item_type_id = getattr(candidate.item, "item_type_id", None)
    raw_quantity = getattr(candidate.item, "quantity", None)
    raw_rule_index = getattr(candidate, "rule_index", None)
    if (
        type(raw_item_id) is not int
        or raw_item_id <= 0
        or type(raw_model_id) is not int
        or raw_model_id <= 0
        or type(raw_item_type_id) is not int
        or raw_item_type_id < 0
        or type(raw_quantity) is not int
        or raw_quantity <= 0
        or type(raw_rule_index) is not int
    ):
        outcome.unavailable += 1
        io.debug_log()(
            f"MR Salvage stack drain stopped for item {original_item_id}: "
            "candidate identity, quantity or rule index is malformed."
        )
        return outcome

    max_attempts = raw_quantity if drain_stack else 1
    authorization = SalvageActionAuthorization(
        clicked=raw_rule_index < 0,
        original_protection_rules=original_protection_rules,
        expected_item_id=raw_item_id,
        expected_model_id=raw_model_id,
        expected_item_type_id=raw_item_type_id,
        expected_quantity=raw_quantity,
    )
    current_check = read_action_check(authorization)
    if current_check.status == "missing_item":
        if (
            current_check.item is not None
            or current_check.quantity is not None
            or current_check.salvageable is not None
            or current_check.failure_kind != ""
        ):
            outcome.unavailable += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: malformed missing-item result."
            )
            return outcome
        if outcome.completed == 0:
            outcome.depleted += 1
        else:
            outcome.timeout_failures += 1
        io.debug_log()(f"MR Salvage stack drain stopped for item {original_item_id}: stack is absent.")
        return outcome
    if not valid_allowed_check(current_check, authorization):
        outcome.unavailable += 1
        io.debug_log()(
            f"MR Salvage stack drain stopped for item {original_item_id}: "
            f"{current_check.reason or 'initial action check did not allow salvage'}."
        )
        return outcome

    for _attempt_index in range(max_attempts):
        assert current_check.item is not None
        live_item = current_check.item
        live_candidate = io.candidate_factory()(
            item=live_item,
            rule_index=raw_rule_index,
            rule=deepcopy(rule),
            reason=str(candidate.reason or ""),
        )
        status = yield from io.salvage_one_item()(
            live_candidate,
            list(original_protection_rules),
            auto_triggered=auto_triggered,
            preferred_salvage_kit_id=preferred_salvage_kit_id,
            preferred_salvage_kit_model_id=preferred_salvage_kit_model_id,
            authorization=authorization,
            prechecked_item=live_item,
        )
        if not drain_stack:
            io.add_salvage_status_to_outcome()(outcome, status)
            break
        if status == "processed":
            outcome.completed += 1
            io.debug_log()(f"MR Salvage stack drain stopped for item {original_item_id}: processed terminal state.")
            break
        if status == "salvaged_item_gone":
            if authorization.expected_quantity == 1:
                outcome.completed += 1
            else:
                outcome.timeout_failures += 1
                io.debug_log()(
                    f"MR Salvage stack drain failed for item {original_item_id}: "
                    "conclusive disappearance after one start with multiple units expected."
                )
            break
        if status != "salvaged":
            io.add_salvage_status_to_outcome()(outcome, status)
            break

        outcome.completed += 1
        if authorization.expected_quantity == 1:
            break

        expected_remainder = authorization.expected_quantity - 1
        next_authorization = replace(authorization, expected_quantity=expected_remainder)
        next_check = read_action_check(next_authorization)
        if next_check.status == "missing_item":
            outcome.timeout_failures += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: "
                f"verified remainder {expected_remainder} unexpectedly disappeared."
            )
            break
        if next_check.status == "blocked":
            if valid_policy_blocked_remainder(next_check, next_authorization):
                outcome.unavailable += 1
                io.debug_log()(
                    f"MR Salvage stack drain stopped for item {original_item_id}: "
                    f"{next_check.reason or 'known policy denial on verified remainder'}."
                )
            else:
                outcome.timeout_failures += 1
                io.debug_log()(
                    f"MR Salvage stack drain stopped for item {original_item_id}: "
                    f"remainder observation was uncertain or contradictory: "
                    f"{next_check.reason or next_check.failure_kind or 'unverified'}."
                )
            break
        if not valid_allowed_check(next_check, next_authorization):
            outcome.timeout_failures += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: "
                "fresh continuation check returned a malformed or contradictory result."
            )
            break

        assert next_check.item is not None
        try:
            stop_reason = io.get_salvage_stack_drain_stop_reason()(
                next_check.item,
                live_candidate,
                list(original_protection_rules),
                mode=mode,
                original_model_id=original_model_id,
                preferred_salvage_kit_id=preferred_salvage_kit_id,
                preferred_salvage_kit_model_id=preferred_salvage_kit_model_id,
            )
        except Exception as exc:
            outcome.timeout_failures += 1
            io.debug_log()(
                f"MR Salvage stack drain stopped for item {original_item_id}: "
                f"stop-reason check failed after a verified unit: {exc}"
            )
            break
        if stop_reason:
            outcome.unavailable += 1
            io.debug_log()(f"MR Salvage stack drain stopped for item {original_item_id}: {stop_reason}.")
            break

        authorization = next_authorization
        current_check = next_check

    return outcome
