"""Select Identify candidates and execute and account for admitted item transactions."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Generator
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol

if TYPE_CHECKING:
    from Sources.icefox.MerchantRules.inventory_evidence import InventoryItemInfo

type _Get[T] = Callable[[], T]
type _Steps[T] = Generator[object, None, T]


class Counts(Protocol):
    attempted: int
    completed: int
    depleted: int
    unavailable: int
    timeout_failures: int


class _Drain(Protocol):
    def __call__(self, queue_name: str, *, timeout_ms: int, step_ms: int) -> _Steps[bool]: ...


@dataclass(frozen=True)
class ItemIO:
    get_build: _Get[Callable[[int], InventoryItemInfo | None]]
    get_reason: _Get[Callable[[InventoryItemInfo], str]]
    get_normalize: _Get[Callable[[str], str]]
    get_label: _Get[Callable[[str], str]]
    get_validate: _Get[Callable[[int, int], tuple[int, str]]]
    read_default_kit: Callable[[], int]
    get_invalidate: _Get[Callable[[int], None]]
    get_debug: _Get[Callable[[str], None]]
    enqueue: Callable[[int, int], None]
    get_drain: _Get[_Drain]
    get_wait: _Get[Callable[[int], _Steps[None]]]
    read_timeout: Callable[[], int]
    read_ids: Callable[[], list[int]]
    warn: Callable[[Callable[[], str]], None]


def format_summary(outcome: Counts, blocked_counts: dict[str, int], *, subject: str) -> str:
    parts: list[str] = []
    if outcome.completed > 0:
        parts.append(f"{subject} processed {outcome.completed} item(s).")
    elif outcome.attempted > 0:
        parts.append(f"{subject} found matching items, but none were confirmed identified.")
    else:
        parts.append(f"{subject} found no matching unidentified items.")
    if outcome.timeout_failures > 0:
        parts.append(f"{outcome.timeout_failures} identify timeout/failure(s).")
    if outcome.depleted > 0:
        parts.append(f"{outcome.depleted} item(s) were already gone.")
    for reason, count in sorted(blocked_counts.items()):
        if count > 0:
            parts.append(f"Skipped {count} {reason}.")
    return " ".join(parts)


def select_candidates(
    items: list[InventoryItemInfo],
    *,
    rarity_keys: set[str] | None,
    get_configured: _Get[Callable[[list[InventoryItemInfo]], list[InventoryItemInfo]]],
    get_normalize: _Get[Callable[[str], str]],
) -> list[InventoryItemInfo]:
    if rarity_keys is None:
        return get_configured()(items)
    safe_rarity_keys = {get_normalize()(key) for key in rarity_keys if get_normalize()(key)}
    return [
        item
        for item in items
        if int(item.item_id) > 0
        and not bool(item.identified)
        and get_normalize()(str(item.rarity or "")) in safe_rarity_keys
    ]


def identify_item(
    item: InventoryItemInfo,
    *,
    rarity_keys: set[str] | None,
    preferred_id_kit_id: int,
    preferred_id_kit_model_id: int,
    io: ItemIO,
) -> _Steps[str]:
    live_item = io.get_build()(int(item.item_id))
    if live_item is None:
        return "missing_item"
    if bool(live_item.identified):
        return "identified"

    if rarity_keys is None:
        selection_reason = io.get_reason()(live_item)
    else:
        live_rarity_key = io.get_normalize()(str(live_item.rarity or ""))
        selection_reason = (
            f"selected exact rarity {io.get_label()(live_rarity_key)}" if live_rarity_key in rarity_keys else ""
        )
    if not selection_reason:
        io.get_debug()(f"MR Identify recheck skipped {live_item.name} ({live_item.item_id}): no longer selected.")
        return "blocked"

    id_kit_id = max(0, int(preferred_id_kit_id))
    if id_kit_id > 0:
        id_kit_id, kit_reason = io.get_validate()(
            id_kit_id,
            max(0, int(preferred_id_kit_model_id)),
        )
        if id_kit_id <= 0:
            io.get_debug()(f"MR Identify skipped {live_item.name} ({live_item.item_id}): {kit_reason}")
            return "no_kit"
    else:
        id_kit_id = io.read_default_kit()
    if id_kit_id <= 0:
        io.get_debug()(f"MR Identify skipped {live_item.name} ({live_item.item_id}): no ID kit found.")
        return "no_kit"

    item_id = int(live_item.item_id)
    io.get_invalidate()(item_id)
    io.get_debug()(
        f"MR Identify starting {live_item.name} ({item_id}) using ID kit {int(id_kit_id)}; {selection_reason}."
    )

    io.enqueue(item_id, id_kit_id)
    queue_drained = yield from io.get_drain()("IDENTIFY", timeout_ms=5000, step_ms=50)
    if not queue_drained:
        io.warn(lambda: f"MR Identify timed out starting item {item_id}.")
        return "failed"

    waited_ms = 0
    while waited_ms <= io.read_timeout():
        yield from io.get_wait()(50)
        waited_ms += 50
        if item_id not in set(io.read_ids()):
            io.get_debug()(f"MR Identify stopped tracking {live_item.name} ({item_id}); item left inventory.")
            return "missing_item"
        current_item = io.get_build()(item_id)
        if current_item is not None and bool(current_item.identified):
            io.get_invalidate()(item_id)
            io.get_debug()(f"MR Identify completed {current_item.name} ({item_id}).")
            return "identified"

    io.warn(lambda: f"MR Identify timed out waiting for item {item_id} to become identified.")
    return "failed"


def account_result(
    status: str,
    outcome: Counts,
    blocked_counts: dict[str, int],
    *,
    preferred_id_kit_id: int,
) -> None:
    if status == "identified":
        outcome.completed += 1
        return
    if status == "missing_item":
        outcome.depleted += 1
        return
    if status == "no_kit":
        outcome.unavailable += 1
        blocked_label = (
            "item(s): clicked ID kit unavailable" if max(0, int(preferred_id_kit_id)) > 0 else "item(s): no ID kit"
        )
        blocked_counts[blocked_label] = blocked_counts.get(blocked_label, 0) + 1
        return
    if status == "blocked":
        outcome.unavailable += 1
        blocked_counts["item(s): no longer match selected rarity"] = (
            blocked_counts.get("item(s): no longer match selected rarity", 0) + 1
        )
        return
    outcome.timeout_failures += 1
