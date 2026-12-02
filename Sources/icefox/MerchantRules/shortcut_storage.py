"""Select clicked inventory transfers and sequence their confirmed storage operations."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Container
from collections.abc import Generator
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol

if TYPE_CHECKING:
    from Py4GWCoreLib.enums_src.Item_enums import ItemType
    from Sources.icefox.MerchantRules.inventory_evidence import InventoryItemInfo
    from Sources.icefox.MerchantRules.planning import PlannedStorageTransfer


class StorageOutcome(Protocol):
    @property
    def completed(self) -> int: ...
    @property
    def depleted(self) -> int: ...
    @property
    def timeout_failures(self) -> int: ...


class _ExecuteTransfers(Protocol):
    def __call__(
        self, moves: list[PlannedStorageTransfer], /, *, phase_label: str
    ) -> Generator[object, None, StorageOutcome]: ...


class _BuildTransfers(Protocol):
    def __call__(
        self,
        sources: list[InventoryItemInfo],
        /,
        *,
        model_id: int,
        item_name: str,
        capacity: int,
        key_prefix: str,
        reason: str,
    ) -> list[PlannedStorageTransfer]: ...


class _TransferBuilder(Protocol):
    def transfer_factory(self) -> type[PlannedStorageTransfer]: ...
    def storage_transfer_withdraw(self) -> str: ...
    def safe_int(self) -> Callable[[object, int], int]: ...


@dataclass(frozen=True)
class ShortcutSourceIO:
    all_crafting_material_model_ids: Callable[[], Container[int]]
    safe_int: Callable[[], Callable[[object, int], int]]
    item_type: Callable[[], type[ItemType]]
    get_item_type_enum: Callable[[], Callable[[InventoryItemInfo | None], ItemType]]
    armor_piece_types: Callable[[], frozenset[ItemType]]
    id_kit_model_ids: Callable[[], tuple[int, ...]]
    rune_standalone_kind: Callable[[], str]
    supported_salvage_kit_model_ids: Callable[[], tuple[int, ...]]
    weapon_like_item_types: Callable[[], frozenset[ItemType]]
    weapon_mod_standalone_kind: Callable[[], str]
    crafter_models: Callable[[], Container[int]]
    is_consumable_crafter_withdraw_candidate: Callable[[], Callable[[InventoryItemInfo | None, ItemType | None], bool]]
    is_tome_withdraw_candidate: Callable[[], Callable[[InventoryItemInfo | None, ItemType | None], bool]]
    xunlai_withdraw_alcohol_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_dp_remover_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_event_consumable_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_non_everlasting_tonic_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_party_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_summoning_stone_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_sweet_model_ids: Callable[[], frozenset[int]]
    xunlai_withdraw_usable_exact_model_ids: Callable[[], frozenset[int]]
    get_stackable_xunlai_withdraw_category_key: Callable[[], Callable[[InventoryItemInfo | None], str]]
    is_stackable_item: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    is_unsafe_stackable_xunlai_type: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    is_material_withdraw_candidate: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    is_stackable_xunlai_pane_withdraw_candidate: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    is_stackable_xunlai_source_match: Callable[[], Callable[[InventoryItemInfo, InventoryItemInfo], bool]]
    collect_inventory_items: Callable[[], Callable[[], list[InventoryItemInfo]]]
    debug_log: Callable[[], Callable[[str], None]]
    get_inventory_free_slot_count: Callable[[], Callable[[], int]]
    crafting_material_max_stack_size: Callable[[], int]
    stackable_destroy_max_stack_size: Callable[[], int]
    get_material_withdraw_capacity: Callable[[], Callable[[InventoryItemInfo], int | None]]
    get_stackable_withdraw_capacity: Callable[[], Callable[[InventoryItemInfo], int | None]]
    collect_storage_items: Callable[[], Callable[[], list[InventoryItemInfo]]]
    is_storage_open: Callable[[], Callable[[], bool]]
    get_xunlai_pane_material_sources: Callable[[], Callable[[InventoryItemInfo], list[InventoryItemInfo] | None]]
    get_xunlai_pane_withdraw_sources: Callable[[], Callable[[InventoryItemInfo], list[InventoryItemInfo] | None]]
    collect_material_storage_items: Callable[[], Callable[[], list[InventoryItemInfo]]]
    cleanup_blacklist_model_ids: Callable[[], object]
    normalize_keep_out: Callable[[], Callable[[object], list[int]]]


@dataclass(frozen=True)
class ShortcutActionIO:
    execute_storage_transfers: Callable[[], _ExecuteTransfers]
    get_live_item_for_action: Callable[[], Callable[[int, int], tuple[InventoryItemInfo | None, str]]]
    mark_preview_dirty: Callable[[], Callable[[str], None]]
    transfer_factory: Callable[[], type[PlannedStorageTransfer]]
    storage_transfer_deposit: Callable[[], str]
    safe_int: Callable[[], Callable[[object, int], int]]
    pause_inventory_plus: Callable[[], None]
    publish_status: Callable[[str], None]
    collect_inventory_items: Callable[[], Callable[[], list[InventoryItemInfo]]]
    debug_log: Callable[[], Callable[[str], None]]
    is_all_matching_deposit_candidate: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    is_all_matching_deposit_source_match: Callable[[], Callable[[InventoryItemInfo, InventoryItemInfo], bool]]
    build_material_withdraw_transfers: Callable[[], _BuildTransfers]
    get_xunlai_pane_withdraw_capacity: Callable[[], Callable[[InventoryItemInfo], int | None]]
    get_xunlai_pane_withdraw_sources: Callable[[], Callable[[InventoryItemInfo], list[InventoryItemInfo] | None]]
    is_xunlai_pane_withdraw_candidate: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    is_storage_open: Callable[[], Callable[[], bool]]
    clear_material_storage_count_cache: Callable[[], Callable[[str], None]]
    get_material_storage_material_sources: Callable[[], Callable[[InventoryItemInfo], list[InventoryItemInfo] | None]]
    get_material_withdraw_capacity: Callable[[], Callable[[InventoryItemInfo], int | None]]
    is_material_withdraw_candidate: Callable[[], Callable[[InventoryItemInfo | None], bool]]
    storage_transfer_withdraw: Callable[[], str]
    get_xunlai_pane_material_sources: Callable[[], Callable[[InventoryItemInfo], list[InventoryItemInfo] | None]]


@dataclass(frozen=True)
class TransferBuilderIO:
    transfer_factory: Callable[[], type[PlannedStorageTransfer]]
    storage_transfer_withdraw: Callable[[], str]
    safe_int: Callable[[], Callable[[object, int], int]]


def is_inventory_shortcut_material_withdraw_candidate(item: InventoryItemInfo | None, *, io: ShortcutSourceIO) -> bool:
    if item is None:
        return False
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0 or model_id not in io.all_crafting_material_model_ids():
        return False
    if bool(getattr(item, "is_weapon_like", False)) or bool(getattr(item, "is_armor_piece", False)):
        return False
    return bool(getattr(item, "is_material", False) or getattr(item, "is_rare_material", False))


def get_inventory_shortcut_item_type_enum(item: InventoryItemInfo | None, *, io: ShortcutSourceIO) -> ItemType:
    item_type_id = max(0, io.safe_int()(getattr(item, "item_type_id", 0), 0))
    for item_type in io.item_type():
        if int(item_type.value) == item_type_id:
            return item_type
    return io.item_type().Unknown


def is_inventory_shortcut_stackable_item(item: InventoryItemInfo | None) -> bool:
    if item is None:
        return False
    return bool(getattr(item, "is_stackable", False))


def is_inventory_shortcut_unsafe_stackable_xunlai_type(item: InventoryItemInfo | None, *, io: ShortcutSourceIO) -> bool:
    if item is None:
        return True
    if bool(getattr(item, "is_material", False)) or bool(getattr(item, "is_rare_material", False)):
        return True
    if bool(getattr(item, "is_weapon_like", False)) or bool(getattr(item, "is_armor_piece", False)):
        return True
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if (
        bool(getattr(item, "is_id_kit", False))
        or bool(getattr(item, "is_salvage_kit", False))
        or model_id in io.id_kit_model_ids()
        or model_id in io.supported_salvage_kit_model_ids()
    ):
        return True
    if str(getattr(item, "standalone_kind", "") or "") in {io.rune_standalone_kind(), io.weapon_mod_standalone_kind()}:
        return True
    item_type = io.get_item_type_enum()(item)
    blocked_item_types = {
        io.item_type().Bag,
        io.item_type().Bundle,
        io.item_type().CC_Shards,
        io.item_type().Costume,
        io.item_type().Costume_Headpiece,
        io.item_type().Dye,
        io.item_type().EquippableItem,
        io.item_type().Gold_Coin,
        io.item_type().Kit,
        io.item_type().Materials_Zcoins,
        io.item_type().Minipet,
        io.item_type().MartialWeapon,
        io.item_type().OffhandOrShield,
        io.item_type().Present,
        io.item_type().Quest_Item,
        io.item_type().Rune_Mod,
        io.item_type().Salvage,
        io.item_type().SpellcastingWeapon,
        io.item_type().Storybook,
        io.item_type().Weapon,
    }
    return bool(
        item_type in blocked_item_types
        or item_type in io.weapon_like_item_types()
        or item_type in io.armor_piece_types()
    )


def is_inventory_shortcut_consumable_crafter_withdraw_candidate(
    item: InventoryItemInfo | None, item_type: ItemType | None = None, *, io: ShortcutSourceIO
) -> bool:
    if item is None:
        return False
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0 or model_id not in io.crafter_models():
        return False
    if (item_type or io.get_item_type_enum()(item)) == io.item_type().Kit:
        return False
    if (
        bool(getattr(item, "is_salvage_kit", False))
        or model_id in io.supported_salvage_kit_model_ids()
        or bool(getattr(item, "is_id_kit", False))
        or model_id in io.id_kit_model_ids()
    ):
        return False
    return True


def is_inventory_shortcut_tome_withdraw_candidate(
    item: InventoryItemInfo | None, item_type: ItemType | None = None, *, io: ShortcutSourceIO
) -> bool:
    if item is None:
        return False
    if (item_type or io.get_item_type_enum()(item)) != io.item_type().Usable:
        return False
    return bool(getattr(item, "is_tome", False))


def get_inventory_shortcut_stackable_xunlai_withdraw_category_key(
    item: InventoryItemInfo | None, *, io: ShortcutSourceIO
) -> str:
    if item is None:
        return ""
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0:
        return ""
    item_type = io.get_item_type_enum()(item)
    if model_id in io.xunlai_withdraw_usable_exact_model_ids() and item_type != io.item_type().Usable:
        return ""
    if item_type == io.item_type().Trophy:
        return "type:trophy"
    if item_type == io.item_type().Key:
        return "type:key"
    if item_type == io.item_type().Scroll:
        return "type:scroll"
    if io.is_consumable_crafter_withdraw_candidate()(item, item_type):
        return "model:consumable_crafter"
    if item_type != io.item_type().Usable:
        return ""
    if io.is_tome_withdraw_candidate()(item, item_type):
        return "usable:tome"
    exact_model_categories: tuple[tuple[str, frozenset[int]], ...] = (
        ("model:dp_remover", io.xunlai_withdraw_dp_remover_model_ids()),
        ("model:alcohol", io.xunlai_withdraw_alcohol_model_ids()),
        ("model:sweet", io.xunlai_withdraw_sweet_model_ids()),
        ("model:party", io.xunlai_withdraw_party_model_ids()),
        ("model:non_everlasting_tonic", io.xunlai_withdraw_non_everlasting_tonic_model_ids()),
        ("model:summoning_stone", io.xunlai_withdraw_summoning_stone_model_ids()),
        ("model:event_consumable", io.xunlai_withdraw_event_consumable_model_ids()),
    )
    for category_key, model_ids in exact_model_categories:
        if model_id in model_ids:
            return category_key
    return ""


def is_inventory_shortcut_stackable_xunlai_pane_withdraw_candidate(
    item: InventoryItemInfo | None, *, io: ShortcutSourceIO
) -> bool:
    if item is None:
        return False
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    quantity = max(0, io.safe_int()(getattr(item, "quantity", 0), 0))
    if model_id <= 0 or quantity <= 0 or not io.is_stackable_item()(item):
        return False
    if io.is_unsafe_stackable_xunlai_type()(item):
        return False
    return bool(io.get_stackable_xunlai_withdraw_category_key()(item))


def is_inventory_shortcut_xunlai_pane_withdraw_candidate(
    item: InventoryItemInfo | None, *, io: ShortcutSourceIO
) -> bool:
    return bool(io.is_material_withdraw_candidate()(item) or io.is_stackable_xunlai_pane_withdraw_candidate()(item))


def count_inventory_shortcut_matching_material_quantity(
    item: InventoryItemInfo, items: list[InventoryItemInfo], *, io: ShortcutSourceIO
) -> int:
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0:
        return 0
    return sum(
        max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0))
        for candidate in items
        if max(0, io.safe_int()(getattr(candidate, "model_id", 0), 0)) == model_id
        and io.is_material_withdraw_candidate()(candidate)
    )


def is_inventory_shortcut_stackable_xunlai_source_match(
    item: InventoryItemInfo, candidate: InventoryItemInfo, *, io: ShortcutSourceIO
) -> bool:
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    item_type_id = max(0, io.safe_int()(getattr(item, "item_type_id", 0), 0))
    category_key = io.get_stackable_xunlai_withdraw_category_key()(item)
    if model_id <= 0:
        return False
    return bool(
        max(0, io.safe_int()(getattr(candidate, "model_id", 0), 0)) == model_id
        and max(0, io.safe_int()(getattr(candidate, "item_type_id", 0), 0)) == item_type_id
        and io.get_stackable_xunlai_withdraw_category_key()(candidate) == category_key
        and io.is_stackable_xunlai_pane_withdraw_candidate()(candidate)
    )


def count_inventory_shortcut_matching_stackable_xunlai_quantity(
    item: InventoryItemInfo, items: list[InventoryItemInfo], *, io: ShortcutSourceIO
) -> int:
    if not io.is_stackable_xunlai_pane_withdraw_candidate()(item):
        return 0
    return sum(
        max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0))
        for candidate in items
        if io.is_stackable_xunlai_source_match()(item, candidate)
    )


def get_inventory_shortcut_material_withdraw_capacity(item: InventoryItemInfo, *, io: ShortcutSourceIO) -> int | None:
    if not io.is_material_withdraw_candidate()(item):
        return None
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0:
        return None
    try:
        inventory_items = io.collect_inventory_items()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut withdraw capacity inventory scan failed: {exc}")
        return None
    try:
        free_slots = io.get_inventory_free_slot_count()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut withdraw free slot count failed: {exc}")
        return None
    if free_slots < 0:
        return None
    partial_stack_capacity = 0
    for candidate in inventory_items:
        if max(0, io.safe_int()(getattr(candidate, "model_id", 0), 0)) != model_id:
            continue
        if not io.is_material_withdraw_candidate()(candidate):
            continue
        quantity = max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0))
        if quantity <= 0:
            continue
        partial_stack_capacity += max(0, io.crafting_material_max_stack_size() - quantity)
    return max(0, partial_stack_capacity + (max(0, int(free_slots)) * io.crafting_material_max_stack_size()))


def get_inventory_shortcut_stackable_withdraw_capacity(item: InventoryItemInfo, *, io: ShortcutSourceIO) -> int | None:
    if not io.is_stackable_xunlai_pane_withdraw_candidate()(item):
        return None
    try:
        inventory_items = io.collect_inventory_items()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut stackable withdraw capacity inventory scan failed: {exc}")
        return None
    try:
        free_slots = io.get_inventory_free_slot_count()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut stackable withdraw free slot count failed: {exc}")
        return None
    if free_slots < 0:
        return None
    partial_stack_capacity = 0
    for candidate in inventory_items:
        if not io.is_stackable_xunlai_source_match()(item, candidate):
            continue
        quantity = max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0))
        if quantity <= 0:
            continue
        partial_stack_capacity += max(0, io.stackable_destroy_max_stack_size() - quantity)
    return max(0, partial_stack_capacity + (max(0, int(free_slots)) * io.stackable_destroy_max_stack_size()))


def get_inventory_shortcut_xunlai_pane_withdraw_capacity(
    item: InventoryItemInfo, *, io: ShortcutSourceIO
) -> int | None:
    if io.is_material_withdraw_candidate()(item):
        return io.get_material_withdraw_capacity()(item)
    if io.is_stackable_xunlai_pane_withdraw_candidate()(item):
        return io.get_stackable_withdraw_capacity()(item)
    return None


def get_inventory_shortcut_xunlai_pane_material_sources(
    item: InventoryItemInfo, *, io: ShortcutSourceIO
) -> list[InventoryItemInfo] | None:
    if not io.is_material_withdraw_candidate()(item):
        return []
    if not io.is_storage_open()():
        return None
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0:
        return []
    try:
        storage_items = io.collect_storage_items()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut Xunlai pane scan failed: {exc}")
        return None
    return _matching_material_sources(storage_items, model_id, io=io)


def _matching_material_sources(
    storage_items: list[InventoryItemInfo], model_id: int, *, io: ShortcutSourceIO
) -> list[InventoryItemInfo]:
    return [
        candidate
        for candidate in storage_items
        if max(0, io.safe_int()(getattr(candidate, "model_id", 0), 0)) == model_id
        and io.is_material_withdraw_candidate()(candidate)
        and max(0, io.safe_int()(getattr(candidate, "item_id", 0), 0)) > 0
        and max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0)) > 0
    ]


def get_inventory_shortcut_xunlai_pane_material_quantity(
    item: InventoryItemInfo, *, io: ShortcutSourceIO
) -> int | None:
    sources = io.get_xunlai_pane_material_sources()(item)
    if sources is None:
        return None
    return sum(max(0, io.safe_int()(getattr(source, "quantity", 0), 0)) for source in sources)


def get_inventory_shortcut_xunlai_pane_withdraw_sources(
    item: InventoryItemInfo, *, io: ShortcutSourceIO
) -> list[InventoryItemInfo] | None:
    if io.is_material_withdraw_candidate()(item):
        return io.get_xunlai_pane_material_sources()(item)
    if not io.is_stackable_xunlai_pane_withdraw_candidate()(item):
        return []
    if not io.is_storage_open()():
        return None
    try:
        storage_items = io.collect_storage_items()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut Xunlai pane stackable scan failed: {exc}")
        return None
    return [
        candidate
        for candidate in storage_items
        if io.is_stackable_xunlai_source_match()(item, candidate)
        and max(0, io.safe_int()(getattr(candidate, "item_id", 0), 0)) > 0
        and max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0)) > 0
    ]


def get_inventory_shortcut_xunlai_pane_withdraw_quantity(
    item: InventoryItemInfo, *, io: ShortcutSourceIO
) -> int | None:
    sources = io.get_xunlai_pane_withdraw_sources()(item)
    if sources is None:
        return None
    return sum(max(0, io.safe_int()(getattr(source, "quantity", 0), 0)) for source in sources)


def get_inventory_shortcut_material_storage_material_sources(
    item: InventoryItemInfo, *, io: ShortcutSourceIO
) -> list[InventoryItemInfo] | None:
    if not io.is_material_withdraw_candidate()(item):
        return []
    if not io.is_storage_open()():
        return None
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0:
        return []
    try:
        material_storage_items = io.collect_material_storage_items()()
    except Exception as exc:
        io.debug_log()(f"Inventory shortcut Material Storage scan failed: {exc}")
        return None
    return _matching_material_sources(material_storage_items, model_id, io=io)


def is_inventory_shortcut_deposit_keep_out(item: InventoryItemInfo, *, io: ShortcutSourceIO) -> bool:
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    return model_id > 0 and model_id in io.normalize_keep_out()(io.cleanup_blacklist_model_ids())


def is_inventory_shortcut_all_matching_deposit_candidate(
    item: InventoryItemInfo | None, *, io: ShortcutSourceIO
) -> bool:
    if item is None:
        return False
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    quantity = max(0, io.safe_int()(getattr(item, "quantity", 0), 0))
    if model_id <= 0 or quantity <= 0:
        return False
    if not io.is_stackable_item()(item):
        return False
    return bool(io.is_material_withdraw_candidate()(item) or io.is_stackable_xunlai_pane_withdraw_candidate()(item))


def is_inventory_shortcut_all_matching_deposit_source_match(
    item: InventoryItemInfo, candidate: InventoryItemInfo, *, io: ShortcutSourceIO
) -> bool:
    model_id = max(0, io.safe_int()(getattr(item, "model_id", 0), 0))
    if model_id <= 0:
        return False
    if max(0, io.safe_int()(getattr(candidate, "model_id", 0), 0)) != model_id:
        return False
    if max(0, io.safe_int()(getattr(candidate, "item_id", 0), 0)) <= 0:
        return False
    if max(0, io.safe_int()(getattr(candidate, "quantity", 0), 0)) <= 0:
        return False
    if not io.is_stackable_item()(candidate):
        return False
    if io.is_material_withdraw_candidate()(item):
        return io.is_material_withdraw_candidate()(candidate)
    if io.is_stackable_xunlai_pane_withdraw_candidate()(item):
        return io.is_stackable_xunlai_source_match()(item, candidate)
    return False


def run_inventory_shortcut_live_deposit(
    item_id: int, model_id: int, quantity: int, item_label: str, *, io: ShortcutActionIO
) -> Generator[object, None, None]:
    live_item, reason = io.get_live_item_for_action()(item_id, model_id)
    if live_item is None:
        io.publish_status(reason or f"Could not deposit {item_label}.")
        return

    live_quantity = max(1, io.safe_int()(getattr(live_item, "quantity", 1), 1))
    requested_quantity = max(1, io.safe_int()(quantity, 1))
    if live_quantity != requested_quantity:
        io.publish_status(f"Could not deposit {item_label} because its stack count changed.")
        return

    io.pause_inventory_plus()
    transfer = io.transfer_factory()(
        direction=io.storage_transfer_deposit(),
        key=f"right_click:{int(item_id)}",
        label=str(item_label or f"Item {int(item_id)}"),
        item_id=int(item_id),
        quantity=requested_quantity,
        model_id=max(0, int(model_id)),
        reason="Right-click shortcut",
    )
    outcome = yield from io.execute_storage_transfers()(
        [transfer],
        phase_label="Right-click Deposit",
    )
    if outcome.completed > 0:
        if int(outcome.completed) >= requested_quantity:
            message = f"Deposited {item_label}. Preview again before execution."
        else:
            message = (
                f"Deposited {int(outcome.completed)} of {requested_quantity} from {item_label}. "
                "Preview again before execution."
            )
        io.mark_preview_dirty()(message)
        return
    if outcome.depleted > 0:
        io.publish_status(f"{item_label} was already gone before it could be deposited.")
    else:
        io.publish_status(
            (
                f"Could not deposit {item_label}. It may not be storable, storage may be full, "
                "or storage is unavailable."
            )
        )


def run_inventory_shortcut_live_deposit_all_matching(
    item_id: int, model_id: int, item_name: str, *, io: ShortcutActionIO
) -> Generator[object, None, None]:
    live_item, reason = io.get_live_item_for_action()(item_id, model_id)
    if live_item is None:
        io.publish_status(reason or f"Could not deposit matching {item_name} stacks.")
        return
    if not io.is_all_matching_deposit_candidate()(live_item):
        io.publish_status(
            (f"Could not deposit all matching {item_name} stacks because the clicked item is no longer safe.")
        )
        return

    try:
        inventory_items = io.collect_inventory_items()()
    except Exception as exc:
        io.debug_log()(f"Right-click Deposit All Matching inventory scan failed: {exc}")
        io.publish_status(f"Could not read inventory stacks for {item_name}.")
        return

    source_items = [
        candidate for candidate in inventory_items if io.is_all_matching_deposit_source_match()(live_item, candidate)
    ]
    if not source_items:
        io.publish_status(f"No safe matching {item_name} stacks were found in your bags.")
        return

    transfers: list[PlannedStorageTransfer] = []
    for source_item in source_items:
        source_item_id = max(0, io.safe_int()(getattr(source_item, "item_id", 0), 0))
        source_quantity = max(0, io.safe_int()(getattr(source_item, "quantity", 0), 0))
        if source_item_id <= 0 or source_quantity <= 0:
            continue
        transfers.append(
            io.transfer_factory()(
                direction=io.storage_transfer_deposit(),
                key=f"right_click:deposit_all_matching:{int(source_item_id)}",
                label=str(item_name or f"Model {int(model_id)}"),
                item_id=int(source_item_id),
                quantity=int(source_quantity),
                model_id=max(0, int(model_id)),
                reason="Right-click Deposit All Matching shortcut",
            )
        )

    if not transfers:
        io.publish_status(f"No depositable matching {item_name} stacks were found in your bags.")
        return

    requested_quantity = sum(max(0, int(transfer.quantity)) for transfer in transfers)
    io.pause_inventory_plus()
    outcome = yield from io.execute_storage_transfers()(
        transfers,
        phase_label="Right-click Deposit All Matching",
    )
    if outcome.completed > 0:
        if int(outcome.completed) >= requested_quantity:
            message = f"Deposited all matching {item_name} stacks. Preview again before execution."
        else:
            message = (
                f"Deposited {int(outcome.completed)} of {requested_quantity} matching {item_name}. "
                "Preview again before execution."
            )
        io.mark_preview_dirty()(message)
        return
    if outcome.depleted > 0:
        io.publish_status(f"Matching {item_name} stacks were already gone before they could be deposited.")
    else:
        io.publish_status(
            (
                f"Could not deposit matching {item_name} stacks. They may not be storable, storage may be full, "
                "or storage is unavailable."
            )
        )


def build_inventory_shortcut_material_withdraw_transfers(
    source_items: list[InventoryItemInfo],
    *,
    model_id: int,
    item_name: str,
    capacity: int,
    key_prefix: str,
    reason: str,
    material_storage: bool = False,
    io: _TransferBuilder,
) -> list[PlannedStorageTransfer]:
    remaining_capacity = max(0, int(capacity))
    transfers: list[PlannedStorageTransfer] = []
    for source_item in source_items:
        if remaining_capacity <= 0:
            break
        source_item_id = max(0, io.safe_int()(getattr(source_item, "item_id", 0), 0))
        source_quantity = max(0, io.safe_int()(getattr(source_item, "quantity", 0), 0))
        if source_item_id <= 0 or source_quantity <= 0:
            continue
        move_quantity = min(source_quantity, remaining_capacity)
        if move_quantity <= 0:
            continue
        transfers.append(
            io.transfer_factory()(
                direction=io.storage_transfer_withdraw(),
                key=(
                    f"right_click:material_storage:model:{int(model_id)}"
                    if material_storage
                    else f"right_click:{key_prefix}:model:{int(model_id)}"
                ),
                label=str(item_name or f"Model {int(model_id)}"),
                item_id=int(source_item_id),
                quantity=int(move_quantity),
                model_id=max(0, int(model_id)),
                reason=(
                    "Right-click Material Storage withdraw."
                    if material_storage
                    else str(reason or "Right-click material withdraw.")
                ),
            )
        )
        remaining_capacity -= int(move_quantity)
    return transfers


def run_inventory_shortcut_live_xunlai_pane_withdraw(
    item_id: int, model_id: int, item_name: str, *, io: ShortcutActionIO
) -> Generator[object, None, None]:
    live_item, reason = io.get_live_item_for_action()(item_id, model_id)
    if live_item is None:
        io.publish_status(reason or f"Could not withdraw {item_name}.")
        return
    if not io.is_xunlai_pane_withdraw_candidate()(live_item):
        io.publish_status(f"Could not withdraw {item_name} because the clicked item is no longer safe.")
        return
    if not io.is_storage_open()():
        io.publish_status("Open Xunlai before using right-click pane withdraw.")
        return

    capacity = io.get_xunlai_pane_withdraw_capacity()(live_item)
    if capacity is None:
        io.publish_status(f"Could not withdraw {item_name} because inventory space could not be verified.")
        return
    if capacity <= 0:
        io.publish_status("Inventory full. Free space before withdrawing from Xunlai panes.")
        return

    source_items = io.get_xunlai_pane_withdraw_sources()(live_item)
    if source_items is None:
        io.publish_status(f"Could not read Xunlai panes for {item_name}.")
        return
    if not source_items:
        io.publish_status(f"No matching {item_name} stacks were found in Xunlai panes.")
        return

    transfers = io.build_material_withdraw_transfers()(
        source_items,
        model_id=model_id,
        item_name=item_name,
        capacity=int(capacity),
        key_prefix="xunlai_panes",
        reason="Right-click Xunlai pane withdraw.",
    )
    if not transfers:
        io.publish_status(f"No withdrawable {item_name} stacks were found in Xunlai panes.")
        return

    requested_quantity = sum(max(0, int(transfer.quantity)) for transfer in transfers)
    io.pause_inventory_plus()
    outcome = yield from io.execute_storage_transfers()(
        transfers,
        phase_label="Right-click Xunlai Withdraw",
    )
    if outcome.completed > 0:
        if int(outcome.completed) >= requested_quantity:
            message = (
                f"Withdrew {int(outcome.completed)} {item_name} from Xunlai panes. " "Preview again before execution."
            )
        else:
            message = (
                f"Withdrew {int(outcome.completed)} of {requested_quantity} {item_name} from Xunlai panes. "
                "Preview again before execution."
            )
        io.mark_preview_dirty()(message)
        return

    if outcome.depleted > 0:
        io.publish_status(f"{item_name} was already gone from Xunlai panes before it could be withdrawn.")
    elif outcome.timeout_failures > 0:
        io.publish_status(f"Could not confirm withdrawing {item_name} from Xunlai panes.")
    else:
        io.publish_status(f"Could not withdraw {item_name} from Xunlai panes.")


def run_inventory_shortcut_live_material_storage_withdraw(
    item_id: int, model_id: int, item_name: str, *, io: ShortcutActionIO
) -> Generator[object, None, None]:
    live_item, reason = io.get_live_item_for_action()(item_id, model_id)
    if live_item is None:
        io.publish_status(reason or f"Could not withdraw {item_name} from Material Storage.")
        return
    if not io.is_material_withdraw_candidate()(live_item):
        io.publish_status(
            (
                f"Could not withdraw {item_name} from Material Storage because the clicked item is no longer "
                "a crafting material."
            )
        )
        return
    if not io.is_storage_open()():
        io.publish_status("Open Xunlai before using right-click Material Storage withdraw.")
        return

    capacity = io.get_material_withdraw_capacity()(live_item)
    if capacity is None:
        io.publish_status(
            (f"Could not withdraw {item_name} from Material Storage because inventory space could not be verified.")
        )
        return
    if capacity <= 0:
        io.publish_status("Inventory full. Free space before withdrawing from Material Storage.")
        return

    source_items = io.get_material_storage_material_sources()(live_item)
    if source_items is None:
        io.clear_material_storage_count_cache()("Material Storage withdraw scan failed")
        io.publish_status(f"Could not read Material Storage for {item_name}.")
        return
    if not source_items:
        io.clear_material_storage_count_cache()("Material Storage withdraw found no matching sources")
        io.publish_status(f"No matching {item_name} stacks were found in Material Storage.")
        return

    transfers = build_inventory_shortcut_material_withdraw_transfers(
        source_items,
        model_id=model_id,
        item_name=item_name,
        capacity=capacity,
        key_prefix="material_storage",
        reason="Right-click Material Storage withdraw.",
        material_storage=True,
        io=io,
    )

    if not transfers:
        io.publish_status(f"No withdrawable {item_name} stacks were found in Material Storage.")
        return

    requested_quantity = sum(max(0, int(transfer.quantity)) for transfer in transfers)
    io.pause_inventory_plus()
    outcome = yield from io.execute_storage_transfers()(
        transfers,
        phase_label="Right-click Material Storage Withdraw",
    )
    if outcome.completed > 0:
        if int(outcome.completed) >= requested_quantity:
            message = (
                f"Withdrew {int(outcome.completed)} {item_name} from Material Storage. "
                "Preview again before execution."
            )
        else:
            message = (
                f"Withdrew {int(outcome.completed)} of {requested_quantity} {item_name} from Material Storage. "
                "Preview again before execution."
            )
        io.mark_preview_dirty()(message)
        return

    if outcome.depleted > 0:
        io.publish_status(f"{item_name} was already gone from Material Storage before it could be withdrawn.")
    elif outcome.timeout_failures > 0:
        io.publish_status(f"Could not confirm withdrawing {item_name} from Material Storage.")
    else:
        io.publish_status(f"Could not withdraw {item_name} from Material Storage.")


def run_inventory_shortcut_live_both_withdraw(
    item_id: int, model_id: int, item_name: str, *, io: ShortcutActionIO
) -> Generator[object, None, None]:
    live_item, reason = io.get_live_item_for_action()(item_id, model_id)
    if live_item is None:
        io.publish_status(reason or f"Could not withdraw {item_name} from both storage sources.")
        return
    if not io.is_material_withdraw_candidate()(live_item):
        io.publish_status(
            (
                f"Could not withdraw {item_name} from both storage sources because the clicked item is no longer "
                "a crafting material."
            )
        )
        return
    if not io.is_storage_open()():
        io.publish_status("Open Xunlai before using right-click combined withdraw.")
        return

    capacity = io.get_material_withdraw_capacity()(live_item)
    if capacity is None:
        io.publish_status(f"Could not withdraw {item_name} because inventory space could not be verified.")
        return
    if capacity <= 0:
        io.publish_status("Inventory full. Free space before withdrawing from storage.")
        return

    pane_source_items = io.get_xunlai_pane_material_sources()(live_item)
    if pane_source_items is None:
        io.publish_status(f"Could not read Xunlai panes for {item_name}.")
        return
    if not pane_source_items:
        io.publish_status(f"No matching {item_name} stacks were found in Xunlai panes.")
        return

    pane_transfers = io.build_material_withdraw_transfers()(
        pane_source_items,
        model_id=model_id,
        item_name=item_name,
        capacity=max(0, int(capacity)),
        key_prefix="both_xunlai_panes",
        reason="Right-click combined withdraw from Xunlai panes.",
    )
    if not pane_transfers:
        io.publish_status(f"No withdrawable {item_name} stacks were found in Xunlai panes.")
        return

    pane_requested = sum(max(0, int(transfer.quantity)) for transfer in pane_transfers)
    io.pause_inventory_plus()
    pane_outcome = yield from io.execute_storage_transfers()(
        pane_transfers,
        phase_label="Right-click Combined Withdraw: Xunlai Panes",
    )
    pane_completed = max(0, int(pane_outcome.completed))
    if pane_completed <= 0:
        if pane_outcome.depleted > 0:
            io.publish_status(
                (
                    f"{item_name} was already gone from Xunlai panes before it could be withdrawn. "
                    "Material Storage was not touched."
                )
            )
        elif pane_outcome.timeout_failures > 0:
            io.publish_status(
                (f"Could not confirm withdrawing {item_name} from Xunlai panes. " "Material Storage was not touched.")
            )
        else:
            io.publish_status(f"Could not withdraw {item_name} from Xunlai panes. Material Storage was not touched.")
        return

    pane_uncertain = (
        int(pane_outcome.timeout_failures) > 0 or int(pane_outcome.depleted) > 0 or pane_completed < pane_requested
    )
    if pane_uncertain:
        io.mark_preview_dirty()(
            f"Withdrew {pane_completed} of {pane_requested} {item_name} from Xunlai panes; "
            "Material Storage was not touched. Preview again before execution."
        )
        return

    remaining_capacity = io.get_material_withdraw_capacity()(live_item)
    if remaining_capacity is None:
        io.mark_preview_dirty()(
            f"Withdrew {pane_completed} {item_name} from Xunlai panes, but remaining inventory space "
            "could not be verified. Material Storage was not touched. Preview again before execution."
        )
        return
    if remaining_capacity <= 0:
        io.mark_preview_dirty()(
            f"Withdrew {pane_completed} {item_name} from Xunlai panes. Inventory is full, so Material Storage "
            "was not touched. Preview again before execution."
        )
        return

    material_storage_source_items = io.get_material_storage_material_sources()(live_item)
    if material_storage_source_items is None:
        io.mark_preview_dirty()(
            f"Withdrew {pane_completed} {item_name} from Xunlai panes, but Material Storage could not be read. "
            "Preview again before execution."
        )
        return
    if not material_storage_source_items:
        io.mark_preview_dirty()(
            f"Withdrew {pane_completed} {item_name} from Xunlai panes. No matching stacks were found in "
            "Material Storage. Preview again before execution."
        )
        return

    material_storage_transfers = io.build_material_withdraw_transfers()(
        material_storage_source_items,
        model_id=model_id,
        item_name=item_name,
        capacity=max(0, int(remaining_capacity)),
        key_prefix="both_material_storage",
        reason="Right-click combined withdraw from Material Storage.",
    )
    if not material_storage_transfers:
        io.mark_preview_dirty()(
            f"Withdrew {pane_completed} {item_name} from Xunlai panes. No withdrawable Material Storage stacks "
            "fit in the remaining inventory space. Preview again before execution."
        )
        return

    material_storage_requested = sum(max(0, int(transfer.quantity)) for transfer in material_storage_transfers)
    material_storage_outcome = yield from io.execute_storage_transfers()(
        material_storage_transfers,
        phase_label="Right-click Combined Withdraw: Material Storage",
    )
    material_storage_completed = max(0, int(material_storage_outcome.completed))
    if material_storage_completed > 0:
        if (
            material_storage_completed >= material_storage_requested
            and int(material_storage_outcome.timeout_failures) <= 0
            and int(material_storage_outcome.depleted) <= 0
        ):
            message = (
                f"Withdrew {pane_completed} {item_name} from Xunlai panes and "
                f"{material_storage_completed} from Material Storage. Preview again before execution."
            )
        else:
            message = (
                f"Withdrew {pane_completed} {item_name} from Xunlai panes and "
                f"{material_storage_completed} of {material_storage_requested} from Material Storage. "
                "Preview again before execution."
            )
        io.mark_preview_dirty()(message)
        return

    if material_storage_outcome.depleted > 0:
        message = (
            f"Withdrew {pane_completed} {item_name} from Xunlai panes, but the matching Material Storage stacks "
            "were already gone. Preview again before execution."
        )
    elif material_storage_outcome.timeout_failures > 0:
        message = (
            f"Withdrew {pane_completed} {item_name} from Xunlai panes, but Material Storage withdrawal could "
            "not be confirmed. Preview again before execution."
        )
    else:
        message = (
            f"Withdrew {pane_completed} {item_name} from Xunlai panes, but Material Storage withdrawal failed. "
            "Preview again before execution."
        )
    io.mark_preview_dirty()(message)
