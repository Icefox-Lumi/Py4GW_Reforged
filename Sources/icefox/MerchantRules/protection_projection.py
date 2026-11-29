"""Project configured Sell protections into editor rows and navigation targets."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol

if TYPE_CHECKING:
    from Sources.icefox.MerchantRules.configuration import SellRule
    from Sources.icefox.MerchantRules.configuration import WeaponModThresholdRule
    from Sources.icefox.MerchantRules.configuration import WeaponModVariantThresholdRule

type _Get[T] = Callable[[], T]


class _Row(Protocol):
    @property
    def owner_rule_kind(self) -> str: ...

    @property
    def owner_rule_order(self) -> int: ...

    @property
    def owner_rule_enabled(self) -> bool: ...

    @property
    def filter_key(self) -> str: ...

    @property
    def value_sort_key(self) -> str: ...

    @property
    def search_text(self) -> str: ...


class _RowFactory[R: _Row](Protocol):
    def __call__(
        self,
        *,
        source_label: str,
        filter_key: str,
        protection_type_label: str,
        value_label: str,
        value_sort_key: str,
        owner_rule_index: int,
        owner_rule_kind: str,
        owner_rule_kind_label: str,
        owner_rule_label: str,
        owner_rule_enabled: bool,
        owner_rule_order: int,
        search_text: str,
        subsection_anchor: str,
        target_key: str,
        requires_advanced: bool,
    ) -> R: ...


class _EquipmentLabel(Protocol):
    def __call__(
        self,
        model_id: object,
        rule_kind: str,
        *,
        include_standalone_weapon_mods: bool = False,
        include_standalone_runes: bool = False,
    ) -> str: ...


@dataclass(frozen=True)
class ProjectionPolicy:
    """Resolve widget policies and constants at their original use sites."""

    sell_rule: _Get[Callable[[SellRule], SellRule | None]]
    requirement_range: _Get[Callable[[object, object], tuple[int, int]]]
    active_range: _Get[Callable[[object, object], bool]]
    variant_key: _Get[Callable[[object], str]]
    SELL_KIND_WEAPONS: _Get[str]
    SELL_KIND_ARMOR: _Get[str]
    SELL_RULE_WORKSPACE_LABELS: _Get[dict[str, str]]
    SELL_KIND_LABELS: _Get[dict[str, str]]
    SELL_RULE_WORKSPACE_ORDER: _Get[tuple[str, ...]]
    PROTECTION_FILTER_ALL: _Get[str]
    PROTECTION_FILTER_MODELS: _Get[str]
    PROTECTION_FILTER_WEAPON_TYPES: _Get[str]
    PROTECTION_FILTER_REQUIREMENTS: _Get[str]
    PROTECTION_FILTER_WEAPON_MODS: _Get[str]
    PROTECTION_FILTER_RUNES: _Get[str]
    SELL_PROTECTION_ANCHOR_MODELS: _Get[str]
    SELL_PROTECTION_ANCHOR_WEAPON_TYPES: _Get[str]
    SELL_PROTECTION_ANCHOR_REQUIREMENTS: _Get[str]
    SELL_PROTECTION_ANCHOR_WEAPON_MODS: _Get[str]
    SELL_PROTECTION_ANCHOR_RUNES: _Get[str]
    SELL_PROTECTION_TARGET_KEY_ALL_WEAPONS_REQUIREMENT: _Get[str]


@dataclass(frozen=True)
class RowIO[R: _Row]:
    """Supply the current Sell list, canonical row factory and widget formatters."""

    rules: _Get[list[SellRule]]
    row: _Get[_RowFactory[R]]
    reference: _Get[Callable[[int, SellRule], str]]
    order: _Get[Callable[[int, str], int]]
    equipment: _Get[_EquipmentLabel]
    weapon_type: _Get[Callable[[int], str]]
    generic: _Get[Callable[[str], str]]
    rune: _Get[Callable[[str], str]]
    threshold: _Get[Callable[[WeaponModThresholdRule], str]]
    variant: _Get[Callable[[object], str]]
    variant_threshold: _Get[Callable[[WeaponModVariantThresholdRule], str]]


def default_jump(rule: SellRule, *, policy: ProjectionPolicy) -> tuple[str, str]:
    """Choose the first stored protection as the rule's editor destination."""

    normalized_rule = policy.sell_rule()(rule)
    if normalized_rule is None or normalized_rule.kind not in (policy.SELL_KIND_WEAPONS(), policy.SELL_KIND_ARMOR()):
        return "", ""

    if normalized_rule.blacklist_model_ids:
        first_model_id = int(normalized_rule.blacklist_model_ids[0])
        return policy.SELL_PROTECTION_ANCHOR_MODELS(), f"model:{first_model_id}"

    if normalized_rule.kind == policy.SELL_KIND_WEAPONS():
        if normalized_rule.blacklist_item_type_ids:
            first_item_type_id = int(normalized_rule.blacklist_item_type_ids[0])
            return policy.SELL_PROTECTION_ANCHOR_WEAPON_TYPES(), f"item_type:{first_item_type_id}"
        if normalized_rule.protected_weapon_requirement_rules:
            for first_requirement_rule in normalized_rule.protected_weapon_requirement_rules:
                if not policy.active_range()(
                    getattr(first_requirement_rule, "min_requirement", 0),
                    getattr(first_requirement_rule, "max_requirement", 0),
                ):
                    continue
                return (
                    policy.SELL_PROTECTION_ANCHOR_REQUIREMENTS(),
                    f"requirement_model:{int(first_requirement_rule.model_id)}",
                )
        if policy.active_range()(
            getattr(normalized_rule, "all_weapons_min_requirement", 0),
            getattr(normalized_rule, "all_weapons_max_requirement", 0),
        ):
            return (
                policy.SELL_PROTECTION_ANCHOR_REQUIREMENTS(),
                policy.SELL_PROTECTION_TARGET_KEY_ALL_WEAPONS_REQUIREMENT(),
            )
        if normalized_rule.protected_weapon_mod_identifiers:
            first_identifier = str(normalized_rule.protected_weapon_mod_identifiers[0])
            return policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(), f"identifier:{first_identifier}"
        if normalized_rule.protected_weapon_mod_thresholds:
            first_threshold_rule = normalized_rule.protected_weapon_mod_thresholds[0]
            return (
                policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(),
                f"threshold:{str(first_threshold_rule.identifier)}:{int(first_threshold_rule.min_value)}",
            )
        if normalized_rule.protected_weapon_mod_variants:
            first_variant_rule = normalized_rule.protected_weapon_mod_variants[0]
            return policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(), f"variant:{policy.variant_key()(first_variant_rule)}"
        if normalized_rule.protected_weapon_mod_variant_thresholds:
            first_threshold_rule = normalized_rule.protected_weapon_mod_variant_thresholds[0]
            return (
                policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(),
                f"variant_threshold:{policy.variant_key()(first_threshold_rule)}:{int(first_threshold_rule.min_value)}",
            )
        return "", ""

    if normalized_rule.protected_rune_identifiers:
        first_identifier = str(normalized_rule.protected_rune_identifiers[0])
        return policy.SELL_PROTECTION_ANCHOR_RUNES(), f"identifier:{first_identifier}"
    return "", ""


def build_entries[R: _Row](*, policy: ProjectionPolicy, io: RowIO[R]) -> list[R]:
    """Build canonical rows for eligible Sell rules, then sort them for display."""

    entries: list[R] = []
    for index, raw_rule in enumerate(io.rules()):
        result = policy.sell_rule()(raw_rule)
        if result is None or result.kind not in (policy.SELL_KIND_WEAPONS(), policy.SELL_KIND_ARMOR()):
            continue
        normalized_rule = result

        owner_kind_label = policy.SELL_RULE_WORKSPACE_LABELS().get(
            normalized_rule.kind,
            policy.SELL_KIND_LABELS().get(normalized_rule.kind, "Sell"),
        )
        owner_rule_label = io.reference()(index, normalized_rule)
        owner_rule_order = io.order()(index, normalized_rule.kind)
        owner_enabled = bool(normalized_rule.enabled)

        def append_entry(
            filter_key: str,
            protection_type_label: str,
            value_label: str,
            value_sort_key: str = "",
            *,
            subsection_anchor: str,
            target_key: str = "",
            requires_advanced: bool = True,
        ) -> None:
            safe_value = str(value_label or "").strip()
            if not safe_value:
                return
            search_text = " ".join(
                part.lower()
                for part in (
                    "sell rule",
                    protection_type_label,
                    safe_value,
                    owner_rule_label,
                    owner_kind_label,
                    str(owner_rule_order),
                )
                if str(part or "").strip()
            )
            entries.append(
                io.row()(
                    source_label="Sell Rule",
                    filter_key=filter_key,
                    protection_type_label=protection_type_label,
                    value_label=safe_value,
                    value_sort_key=str(value_sort_key or safe_value).lower(),
                    owner_rule_index=int(index),
                    owner_rule_kind=str(normalized_rule.kind),
                    owner_rule_kind_label=owner_kind_label,
                    owner_rule_label=owner_rule_label,
                    owner_rule_enabled=owner_enabled,
                    owner_rule_order=owner_rule_order,
                    search_text=search_text,
                    subsection_anchor=str(subsection_anchor),
                    target_key=str(target_key or ""),
                    requires_advanced=bool(requires_advanced),
                )
            )

        for model_id in normalized_rule.blacklist_model_ids:
            append_entry(
                policy.PROTECTION_FILTER_MODELS(),
                "Kept Model",
                io.equipment()(
                    model_id,
                    normalized_rule.kind,
                    include_standalone_weapon_mods=normalized_rule.kind == policy.SELL_KIND_WEAPONS(),
                    include_standalone_runes=bool(normalized_rule.include_standalone_runes),
                ),
                f"{int(model_id):09d}",
                subsection_anchor=policy.SELL_PROTECTION_ANCHOR_MODELS(),
                target_key=f"model:{int(model_id)}",
            )

        if normalized_rule.kind == policy.SELL_KIND_WEAPONS():
            for item_type_id in normalized_rule.blacklist_item_type_ids:
                append_entry(
                    policy.PROTECTION_FILTER_WEAPON_TYPES(),
                    "Kept Weapon Type",
                    io.weapon_type()(item_type_id),
                    f"{int(item_type_id):04d}",
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_WEAPON_TYPES(),
                    target_key=f"item_type:{int(item_type_id)}",
                )

            all_weapons_min_requirement, all_weapons_max_requirement = policy.requirement_range()(
                getattr(normalized_rule, "all_weapons_min_requirement", 0),
                getattr(normalized_rule, "all_weapons_max_requirement", 0),
            )
            if policy.active_range()(all_weapons_min_requirement, all_weapons_max_requirement):
                perfect_suffix = (
                    " perfect" if bool(getattr(normalized_rule, "all_weapons_perfect_stats_only", False)) else ""
                )
                append_entry(
                    policy.PROTECTION_FILTER_REQUIREMENTS(),
                    "Requirement Keep",
                    f"All weapons{perfect_suffix} req {all_weapons_min_requirement}-{all_weapons_max_requirement}",
                    f"global-{all_weapons_min_requirement:02d}-{all_weapons_max_requirement:02d}",
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_REQUIREMENTS(),
                    target_key=policy.SELL_PROTECTION_TARGET_KEY_ALL_WEAPONS_REQUIREMENT(),
                )

            for requirement_rule in normalized_rule.protected_weapon_requirement_rules:
                min_requirement, max_requirement = policy.requirement_range()(
                    getattr(requirement_rule, "min_requirement", 0),
                    getattr(requirement_rule, "max_requirement", 0),
                )
                if not policy.active_range()(min_requirement, max_requirement):
                    continue
                perfect_suffix = " perfect" if bool(getattr(requirement_rule, "perfect_stats_only", False)) else ""
                append_entry(
                    policy.PROTECTION_FILTER_REQUIREMENTS(),
                    "Requirement Keep",
                    f"{io.equipment()(requirement_rule.model_id, policy.SELL_KIND_WEAPONS())}{perfect_suffix} req {min_requirement}-{max_requirement}",
                    f"{int(requirement_rule.model_id):09d}-{min_requirement:02d}-{max_requirement:02d}",
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_REQUIREMENTS(),
                    target_key=f"requirement_model:{int(requirement_rule.model_id)}",
                )

            for identifier in normalized_rule.protected_weapon_mod_identifiers:
                append_entry(
                    policy.PROTECTION_FILTER_WEAPON_MODS(),
                    "Kept Weapon Upgrade",
                    io.generic()(identifier),
                    str(identifier),
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(),
                    target_key=f"identifier:{str(identifier)}",
                )

            for threshold_rule in normalized_rule.protected_weapon_mod_thresholds:
                identifier = str(threshold_rule.identifier or "").strip()
                min_value = int(threshold_rule.min_value)
                append_entry(
                    policy.PROTECTION_FILTER_WEAPON_MODS(),
                    "Kept Weapon Upgrade Roll",
                    io.threshold()(threshold_rule),
                    f"{identifier}:{min_value:04d}",
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(),
                    target_key=f"threshold:{identifier}:{min_value}",
                )

            for variant_rule in normalized_rule.protected_weapon_mod_variants:
                variant_key = policy.variant_key()(variant_rule)
                append_entry(
                    policy.PROTECTION_FILTER_WEAPON_MODS(),
                    "Kept Weapon Upgrade Variant",
                    io.variant()(variant_rule),
                    variant_key,
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(),
                    target_key=f"variant:{variant_key}",
                )

            for threshold_rule in normalized_rule.protected_weapon_mod_variant_thresholds:
                variant_key = policy.variant_key()(threshold_rule)
                min_value = int(threshold_rule.min_value)
                append_entry(
                    policy.PROTECTION_FILTER_WEAPON_MODS(),
                    "Kept Weapon Upgrade Variant Roll",
                    io.variant_threshold()(threshold_rule),
                    f"{variant_key}:{min_value:04d}",
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_WEAPON_MODS(),
                    target_key=f"variant_threshold:{variant_key}:{min_value}",
                )
        else:
            for identifier in normalized_rule.protected_rune_identifiers:
                append_entry(
                    policy.PROTECTION_FILTER_RUNES(),
                    "Kept Rune / Insignia",
                    io.rune()(identifier),
                    str(identifier),
                    subsection_anchor=policy.SELL_PROTECTION_ANCHOR_RUNES(),
                    target_key=f"identifier:{str(identifier)}",
                )

    filter_sort_order = {
        policy.PROTECTION_FILTER_MODELS(): 0,
        policy.PROTECTION_FILTER_WEAPON_TYPES(): 1,
        policy.PROTECTION_FILTER_REQUIREMENTS(): 2,
        policy.PROTECTION_FILTER_WEAPON_MODS(): 3,
        policy.PROTECTION_FILTER_RUNES(): 4,
    }
    entries.sort(
        key=lambda entry: (
            (
                policy.SELL_RULE_WORKSPACE_ORDER().index(entry.owner_rule_kind)
                if entry.owner_rule_kind in policy.SELL_RULE_WORKSPACE_ORDER()
                else 99
            ),
            int(entry.owner_rule_order),
            filter_sort_order.get(entry.filter_key, 99),
            entry.value_sort_key,
        )
    )
    return entries


def matches(
    entry: _Row,
    *,
    policy: ProjectionPolicy,
    active_only: _Get[bool],
    owner_filter: _Get[str],
    type_filter: _Get[str],
    search: _Get[str],
) -> bool:
    """Match a projected row against the current Protections workspace filters."""

    if active_only() and not bool(entry.owner_rule_enabled):
        return False
    if owner_filter() != policy.PROTECTION_FILTER_ALL() and entry.owner_rule_kind != owner_filter():
        return False
    if type_filter() != policy.PROTECTION_FILTER_ALL() and entry.filter_key != type_filter():
        return False

    query = str(search() or "").strip().lower()
    if not query:
        return True
    return all(token in entry.search_text for token in query.split())
