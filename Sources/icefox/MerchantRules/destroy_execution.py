"""Execute admitted destroy actions and account for observed changes to their source stacks."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Generator
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol
from typing import TypeGuard

if TYPE_CHECKING:
    from Sources.icefox.MerchantRules.planning import PlannedDestroyAction

type _Steps[T] = Generator[object, None, T]
type _Get[T] = Callable[[], T]


class DestroyCounts(Protocol):
    completed: int
    timeout_failures: int
    depleted: int


class SplitDestinationView(Protocol):
    @property
    def bag_id(self) -> int: ...

    @property
    def slot(self) -> int: ...


class _TargetWait(Protocol):
    def __call__(self, item_id: int, expected_quantity: int, /, *, timeout_ms: int, step_ms: int) -> _Steps[int]: ...


class _ConfirmationWait(Protocol):
    def __call__(
        self, previous_quantities: dict[int, int], /, *, timeout_ms: int, step_ms: int
    ) -> _Steps[tuple[set[int], set[int]]]: ...


@dataclass(frozen=True)
class DestroyIO:
    read_action_type: _Get[type[PlannedDestroyAction]]
    get_stack_quantities: _Get[Callable[[list[int]], dict[int, int]]]
    get_quantity: _Get[Callable[[int], int]]
    get_empty_slot: _Get[Callable[[], SplitDestinationView | None]]
    get_move: _Get[Callable[[int, int, int, int], object]]
    get_target_wait: _Get[_TargetWait]
    get_destroy: _Get[Callable[[int], object]]
    get_confirmation: _Get[_ConfirmationWait]
    get_wait: _Get[Callable[[int], _Steps[None]]]
    get_debug: _Get[Callable[[str], None]]
    read_timeout_ms: _Get[int]
    get_authorize: _Get[Callable[[PlannedDestroyAction, int], bool]] | None = None


def execute_destroy_actions(
    raw_actions: Sequence[PlannedDestroyAction | int],
    tracked_ids: list[int],
    *,
    counts: DestroyCounts,
    io: DestroyIO,
) -> Generator[object, None, None]:
    def is_strict_int(value: object) -> TypeGuard[int]:
        return isinstance(value, int) and not isinstance(value, bool)

    def is_valid_action(action: PlannedDestroyAction) -> bool:
        item_id = getattr(action, "item_id", None)
        model_id = getattr(action, "model_id", None)
        item_type_id = getattr(action, "item_type_id", None)
        source_quantity = getattr(action, "source_quantity", None)
        destroy_quantity = getattr(action, "quantity_to_destroy", None)
        keep_quantity = getattr(action, "keep_quantity", None)
        requires_split = getattr(action, "requires_split", None)
        include_protected = getattr(action, "include_protected", None)
        single_item_confirmed = getattr(action, "single_item_confirmed", None)
        clicked_protected_admitted = getattr(action, "clicked_protected_admitted", None)
        if (
            not is_strict_int(item_id)
            or int(item_id) <= 0
            or not is_strict_int(model_id)
            or int(model_id) <= 0
            or not is_strict_int(item_type_id)
            or int(item_type_id) < 0
            or not is_strict_int(source_quantity)
            or int(source_quantity) <= 0
            or not is_strict_int(destroy_quantity)
            or int(destroy_quantity) <= 0
            or not is_strict_int(keep_quantity)
            or int(keep_quantity) < 0
            or not isinstance(requires_split, bool)
            or not isinstance(include_protected, bool)
            or not isinstance(single_item_confirmed, bool)
            or not isinstance(clicked_protected_admitted, bool)
        ):
            return False
        if single_item_confirmed:
            return (
                not requires_split
                and int(keep_quantity) == 0
                and int(source_quantity) == int(destroy_quantity)
                and not include_protected
            )
        if clicked_protected_admitted:
            return False
        if requires_split:
            return int(keep_quantity) > 0 and int(source_quantity) == int(destroy_quantity) + int(keep_quantity)
        return int(keep_quantity) == 0 and int(source_quantity) == int(destroy_quantity)

    action_type = io.read_action_type()
    validated_actions: list[PlannedDestroyAction] = []
    for raw_action in raw_actions:
        if not isinstance(raw_action, action_type):
            counts.timeout_failures += 1
            io.get_debug()(f"Destroy rejected non-typed action: type={type(raw_action).__name__} value={raw_action!r}")
            continue
        if not is_valid_action(raw_action):
            counts.timeout_failures += 1
            io.get_debug()(f"Destroy rejected malformed action: item_id={getattr(raw_action, 'item_id', 0)}")
            continue
        validated_actions.append(raw_action)

    pre_destroy_quantities = io.get_stack_quantities()(tracked_ids)
    missing_item_count = max(0, len(tracked_ids) - len(pre_destroy_quantities))
    if missing_item_count > 0:
        counts.depleted += missing_item_count

    def is_authorized(action: PlannedDestroyAction, expected_quantity: int) -> bool:
        get_authorizer = getattr(io, "get_authorize", None)
        if not callable(get_authorizer):
            return False
        try:
            authorizer = get_authorizer()
            if not callable(authorizer):
                return False
            return authorizer(action, int(expected_quantity)) is True
        except Exception:
            return False

    destroy_queue = sorted(
        validated_actions,
        key=lambda action: (
            1 if bool(action.requires_split) else 0,
            str(action.label or "").lower(),
            int(action.item_id),
        ),
    )

    io.get_debug()(f"Destroy phase: planned_items={len(tracked_ids)} present_items={len(pre_destroy_quantities)}")
    for action in destroy_queue:
        item_id = int(action.item_id)
        current_quantity = max(0, int(io.get_quantity()(item_id)))
        if current_quantity <= 0:
            if int(pre_destroy_quantities.get(item_id, 0)) > 0:
                counts.depleted += 1
            io.get_debug()(f"Destroy skipped missing item: item_id={item_id}")
            continue

        planned_destroy_quantity = max(0, int(action.quantity_to_destroy))
        planned_source_quantity = max(0, int(action.source_quantity))
        planned_keep_quantity = max(0, int(action.keep_quantity))
        if planned_destroy_quantity <= 0:
            counts.timeout_failures += 1
            continue
        if current_quantity != planned_source_quantity:
            counts.timeout_failures += 1
            io.get_debug()(
                f"Destroy source quantity mismatch: item_id={item_id} planned={planned_source_quantity} current={current_quantity}"
            )
            continue

        if bool(action.requires_split):
            split_destination = io.get_empty_slot()()
            if split_destination is None:
                counts.timeout_failures += 1
                io.get_debug()(
                    f"Destroy split skipped: item_id={item_id} keep={planned_keep_quantity} destroy={planned_destroy_quantity} "
                    "no empty slot was available at execution time."
                )
                continue

            if not is_authorized(action, current_quantity):
                counts.timeout_failures += 1
                io.get_debug()(f"Destroy split authorization denied: item_id={item_id} current={current_quantity}")
                continue

            expected_source_quantity = planned_destroy_quantity
            io.get_move()(
                item_id,
                int(split_destination.bag_id),
                int(split_destination.slot),
                planned_keep_quantity,
            )
            updated_quantity = yield from io.get_target_wait()(
                item_id,
                expected_source_quantity,
                timeout_ms=io.read_timeout_ms(),
                step_ms=50,
            )
            if updated_quantity != expected_source_quantity or updated_quantity != planned_destroy_quantity:
                counts.timeout_failures += 1
                io.get_debug()(
                    f"Destroy split verification failed: item_id={item_id} expected={planned_destroy_quantity} "
                    f"observed={updated_quantity} keep={planned_keep_quantity}"
                )
                continue
            if not is_authorized(action, updated_quantity):
                counts.timeout_failures += 1
                io.get_debug()(
                    f"Destroy final authorization denied after split: item_id={item_id} remainder={updated_quantity}"
                )
                continue
            current_quantity = updated_quantity

        if current_quantity != planned_destroy_quantity:
            counts.timeout_failures += 1
            io.get_debug()(
                f"Destroy quantity mismatch: item_id={item_id} planned={planned_destroy_quantity} current={current_quantity}"
            )
            continue
        if not bool(action.requires_split) and not is_authorized(action, current_quantity):
            counts.timeout_failures += 1
            io.get_debug()(f"Destroy authorization denied: item_id={item_id} current={current_quantity}")
            continue

        io.get_destroy()(int(item_id))
        confirmed_item_ids, pending_item_ids = yield from io.get_confirmation()(
            {int(item_id): current_quantity},
            timeout_ms=io.read_timeout_ms(),
            step_ms=50,
        )
        if confirmed_item_ids:
            counts.completed += 1
        else:
            counts.timeout_failures += len(pending_item_ids) or 1
        yield from io.get_wait()(40)
