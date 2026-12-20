"""Reconcile storage moves against the observed source and destination quantities."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Generator
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol

if TYPE_CHECKING:
    from Sources.icefox.MerchantRules.planning import PlannedStorageTransfer

type Steps[T] = Generator[object, None, T]
type Delay = Callable[[int], Steps[None]]
type Debug = Callable[[str], None]
type SlotScan = Callable[[int], tuple[int, int | None, int]]
type SlotLookup = Callable[[int], int | None]
type MoveItem = Callable[[int, int, int, int], object]


@dataclass(frozen=True)
class QuantityObservation:
    """Report an observed quantity without collapsing failures to zero."""

    observed: bool
    quantity: int = 0
    reason: str = ""
    evidence_key: str = ""

    @classmethod
    def from_quantity(
        cls,
        quantity: int,
        *,
        reason: str = "",
        evidence_key: str = "",
    ) -> QuantityObservation:
        return cls(True, max(0, int(quantity)), str(reason or ""), str(evidence_key or ""))

    @classmethod
    def unavailable(cls, reason: str) -> QuantityObservation:
        return cls(False, 0, str(reason or "unavailable"), "")


@dataclass(frozen=True)
class TargetObservation:
    """Return the final bounded read-only observation and whether it reached target."""

    reached: bool
    observation: QuantityObservation


@dataclass(frozen=True)
class DestinationReceipt:
    """One queued MoveItem destination captured before ACTION processing."""

    item_id: int
    model_id: int
    bag_id: int
    slot: int
    bag_container_item: int
    quantity: int
    step_id: int = 0


@dataclass(frozen=True)
class DestinationAssignment:
    """Describe the exact destination slots that must receive a queued move."""

    observed: bool
    queued_quantity: int = 0
    receipts: tuple[DestinationReceipt, ...] = ()
    before_quantities: tuple[int, ...] = ()
    reason: str = ""
    evidence_key: str = ""

    @classmethod
    def unavailable(cls, reason: str) -> DestinationAssignment:
        return cls(False, 0, (), (), str(reason or "unavailable"), "")


@dataclass(frozen=True)
class ActionQueueSnapshot:
    """Describe an explicit, read-only observation of the ACTION queue."""

    observed: bool
    empty: bool = False
    names: tuple[str, ...] = ()
    next_step_id: int | None = None
    last_step_id: int | None = None
    reason: str = ""

    @classmethod
    def unavailable(cls, reason: str) -> ActionQueueSnapshot:
        return cls(False, False, (), None, None, str(reason or "unavailable"))


@dataclass(frozen=True)
class ActionReceiptObservation:
    """Report whether only the captured ACTION steps executed in order."""

    confirmed: bool
    reason: str = ""


type QuantityRead = Callable[[int], QuantityObservation]
type IntRead = Callable[[int], int]
type MaterialDestinationPrepare = Callable[[int, int, int, int, int], DestinationAssignment]
type DestinationCapture = Callable[[ActionQueueSnapshot, int, int, int, str], DestinationAssignment]
type MaterialDestinationCapture = Callable[[ActionQueueSnapshot, DestinationAssignment, int], DestinationAssignment]


class TransferCounts(Protocol):
    completed: int
    timeout_failures: int
    depleted: int
    dispatched: int
    load_failures: int


class MaterialProgress(Protocol):
    attempted: bool
    dispatched_quantity: int
    moved_quantity: int
    remaining_quantity: int
    abort_regular_fallback: bool
    authorization_blocked: bool


class MaterialStep(Protocol):
    def __call__(
        self,
        item_id: int,
        requested_quantity: int,
        /,
        *,
        planned_model_id: int,
        authorize_handoff: Callable[[int], bool],
    ) -> Steps[MaterialProgress]: ...


class MaterialTest(Protocol):
    def __call__(self, item_id: int, /, *, model_id: int) -> bool: ...


class RegularMove(Protocol):
    def __call__(self, item_id: int, /, *, ammount: int) -> object: ...


class ActionDrain(Protocol):
    def __call__(self, queue_name: str, /, *, timeout_ms: int, step_ms: int) -> Steps[bool]: ...


class ActionStepWait(Protocol):
    def __call__(
        self,
        assignment: DestinationAssignment,
        /,
        *,
        timeout_ms: int,
        step_ms: int,
    ) -> Steps[ActionReceiptObservation]: ...


class TargetWait(Protocol):
    def __call__(self, id: int, target: int, /, *, timeout_ms: int, step_ms: int) -> Steps[TargetObservation]: ...


class DestinationWait(Protocol):
    def __call__(
        self,
        assignment: DestinationAssignment,
        target: int,
        /,
        *,
        timeout_ms: int,
        step_ms: int,
    ) -> Steps[TargetObservation]: ...


@dataclass(frozen=True)
class TransferIO:
    """Resolve the live widget and inventory operations anew at each point of use."""

    deposit_direction: Callable[[], str]
    withdraw_direction: Callable[[], str]
    get_scoped_quantity: Callable[[], QuantityRead]
    get_global_quantity: Callable[[], QuantityRead]
    get_regular_deposit: Callable[[], RegularMove]
    get_regular_withdraw: Callable[[], RegularMove]
    get_action_drain: Callable[[], ActionDrain]
    get_action_step_wait: Callable[[], ActionStepWait]
    snapshot_action_queue: Callable[[], ActionQueueSnapshot | None]
    capture_pending_destination: DestinationCapture
    get_destination_target: Callable[[], DestinationWait]
    get_delay: Callable[[], Delay]
    get_debug: Callable[[], Debug]
    get_authorize_deposit: Callable[[], Callable[[PlannedStorageTransfer, int], bool] | None] | None = None
    get_authorize_withdraw: Callable[[], Callable[[PlannedStorageTransfer, int], bool] | None] | None = None


@dataclass(frozen=True)
class MaterialSlotIO:
    get_live_model: Callable[[], IntRead]
    get_classify: Callable[[], MaterialTest]
    is_known_material: Callable[[int], bool]
    get_slot_scan: Callable[[], SlotScan]
    get_slot_lookup: Callable[[], SlotLookup]
    max_stack: Callable[[], int]
    get_move_item: Callable[[], MoveItem | None]
    bag_id: Callable[[], int]
    get_prepare_destination: Callable[[], MaterialDestinationPrepare]
    get_capture_material_dispatch: Callable[[], MaterialDestinationCapture]
    snapshot_action_queue: Callable[[], ActionQueueSnapshot | None]
    get_action_drain: Callable[[], ActionDrain]
    get_action_step_wait: Callable[[], ActionStepWait]
    get_destination_target: Callable[[], DestinationWait]
    get_debug: Callable[[], Debug]


def _normalize_quantity_observation(value: object) -> QuantityObservation:
    if not isinstance(value, QuantityObservation):
        return QuantityObservation.unavailable("quantity callback returned malformed evidence")
    if not isinstance(value.observed, bool):
        return QuantityObservation.unavailable("quantity observation has malformed status")
    if type(value.quantity) is not int:
        return QuantityObservation.unavailable("quantity observation has malformed quantity")
    quantity = max(0, value.quantity)
    if value.observed:
        return QuantityObservation.from_quantity(
            quantity,
            reason=str(value.reason or ""),
            evidence_key=str(value.evidence_key or ""),
        )
    return QuantityObservation.unavailable(str(value.reason or "unavailable"))


def _normalize_target_observation(value: object) -> TargetObservation:
    if not isinstance(value, TargetObservation):
        return TargetObservation(
            False,
            QuantityObservation.unavailable("target wait returned malformed evidence"),
        )
    if type(value.reached) is not bool:
        return TargetObservation(
            False,
            QuantityObservation.unavailable("target wait has malformed reached status"),
        )
    return TargetObservation(
        value.reached,
        _normalize_quantity_observation(value.observation),
    )


def _normalize_action_queue_snapshot(value: object) -> ActionQueueSnapshot:
    if not isinstance(value, ActionQueueSnapshot):
        return ActionQueueSnapshot.unavailable("ACTION queue snapshot returned malformed evidence")
    if not isinstance(value.observed, bool) or not isinstance(value.empty, bool):
        return ActionQueueSnapshot.unavailable("ACTION queue snapshot has malformed status")
    if not isinstance(value.names, tuple) or any(not isinstance(name, str) for name in value.names):
        return ActionQueueSnapshot.unavailable("ACTION queue snapshot has malformed names")
    for name in ("next_step_id", "last_step_id"):
        step_id = getattr(value, name)
        if step_id is not None and (type(step_id) is not int or step_id < 0):
            return ActionQueueSnapshot.unavailable(f"ACTION queue snapshot has malformed {name}")
    if value.empty and value.names:
        return ActionQueueSnapshot.unavailable("empty ACTION queue snapshot included action names")
    return value


def _normalize_action_receipt_observation(value: object) -> ActionReceiptObservation:
    if not isinstance(value, ActionReceiptObservation):
        return ActionReceiptObservation(False, "ACTION receipt wait returned malformed evidence")
    if type(value.confirmed) is not bool:
        return ActionReceiptObservation(False, "ACTION receipt wait has malformed status")
    return ActionReceiptObservation(value.confirmed, str(value.reason or ""))


def _read_action_queue_snapshot(
    snapshot_action_queue: Callable[[], ActionQueueSnapshot | None],
) -> ActionQueueSnapshot:
    try:
        return _normalize_action_queue_snapshot(snapshot_action_queue())
    except Exception as exc:
        return ActionQueueSnapshot.unavailable(f"ACTION queue snapshot failed: {exc}")


def _settle_action_queue_before_dispatch(
    *,
    snapshot_action_queue: Callable[[], ActionQueueSnapshot | None],
    action_drain: Callable[[], ActionDrain],
) -> Steps[ActionQueueSnapshot]:
    snapshot = _read_action_queue_snapshot(snapshot_action_queue)
    if not snapshot.observed or snapshot.empty:
        return snapshot
    try:
        cleared = bool((yield from action_drain()("ACTION", timeout_ms=2000, step_ms=50)))
    except Exception as exc:
        return ActionQueueSnapshot.unavailable(f"ACTION queue settle wait failed: {exc}")
    if not cleared:
        return ActionQueueSnapshot.unavailable("ACTION queue did not settle before dispatch")
    settled = _read_action_queue_snapshot(snapshot_action_queue)
    if not settled.observed:
        return settled
    if not settled.empty:
        return ActionQueueSnapshot.unavailable("ACTION queue was not empty immediately before dispatch")
    return settled


def _normalize_destination_assignment(value: object) -> DestinationAssignment:
    if not isinstance(value, DestinationAssignment):
        return DestinationAssignment.unavailable("destination capture returned malformed evidence")
    if not isinstance(value.observed, bool):
        return DestinationAssignment.unavailable("destination assignment has malformed status")
    receipts = value.receipts if isinstance(value.receipts, tuple) else ()
    before_quantities = value.before_quantities if isinstance(value.before_quantities, tuple) else ()
    if value.observed:
        if not receipts or len(receipts) != len(before_quantities):
            return DestinationAssignment.unavailable("destination assignment has incomplete receipt evidence")
        try:
            queued_quantity = int(value.queued_quantity)
        except Exception:
            return DestinationAssignment.unavailable("destination queued quantity is malformed")
        if type(value.queued_quantity) is bool or type(value.queued_quantity) is not int or queued_quantity <= 0:
            return DestinationAssignment.unavailable("destination queued quantity is malformed")
        total_receipt_quantity = 0
        targets: set[tuple[int, int]] = set()
        previous_step_id: int | None = None
        for receipt in receipts:
            if not isinstance(receipt, DestinationReceipt):
                return DestinationAssignment.unavailable("destination assignment contains a malformed receipt")
            if (
                any(
                    type(field) is not int
                    for field in (
                        receipt.item_id,
                        receipt.model_id,
                        receipt.bag_id,
                        receipt.slot,
                        receipt.bag_container_item,
                        receipt.quantity,
                        receipt.step_id,
                    )
                )
                or receipt.item_id <= 0
                or receipt.bag_id <= 0
                or receipt.slot < 0
                or receipt.bag_container_item < 0
                or receipt.quantity <= 0
                or receipt.model_id <= 0
                or receipt.step_id < 0
            ):
                return DestinationAssignment.unavailable("destination receipt fields are malformed")
            if previous_step_id is not None and receipt.step_id != previous_step_id + 1:
                return DestinationAssignment.unavailable("destination receipt step IDs are not consecutive")
            previous_step_id = receipt.step_id
            target = (receipt.bag_id, receipt.slot)
            if target in targets:
                return DestinationAssignment.unavailable("destination receipt targets the same slot more than once")
            targets.add(target)
            total_receipt_quantity += receipt.quantity
        if total_receipt_quantity != queued_quantity:
            return DestinationAssignment.unavailable("destination queued quantity does not match its receipts")
        for before_quantity in before_quantities:
            if type(before_quantity) is not int or before_quantity < 0:
                return DestinationAssignment.unavailable("destination BEFORE quantity is malformed")
        return DestinationAssignment(
            True,
            queued_quantity,
            receipts,
            before_quantities,
            str(value.reason or ""),
            str(value.evidence_key or ""),
        )
    return DestinationAssignment.unavailable(str(value.reason or "unavailable"))


def _add_counter(counts: object, name: str, quantity: int) -> None:
    amount = max(0, int(quantity))
    if amount <= 0:
        return
    try:
        current = max(0, int(getattr(counts, name, 0)))
    except Exception:
        current = 0
    setattr(counts, name, current + amount)


def execute_transfers(
    transfers: list[PlannedStorageTransfer],
    *,
    phase_label: str,
    counts: TransferCounts,
    get_material_step: Callable[[], MaterialStep],
    io: TransferIO,
) -> Steps[None]:
    for transfer in transfers:
        item_id = int(transfer.item_id)
        quantity = max(0, int(transfer.quantity))
        transfer_label = str(transfer.label or f"Item {item_id}")
        transfer_model_id = max(0, int(getattr(transfer, "model_id", 0)))
        transfer_reason = str(getattr(transfer, "reason", "") or "")
        if quantity <= 0:
            continue

        def observe_source() -> QuantityObservation:
            try:
                return _normalize_quantity_observation(
                    (
                        io.get_scoped_quantity()(item_id)
                        if transfer.direction == io.deposit_direction()
                        else io.get_global_quantity()(item_id)
                    )
                )
            except Exception as exc:
                return QuantityObservation.unavailable(f"source read failed: {exc}")

        current_observation = observe_source()
        if not current_observation.observed:
            _add_counter(counts, "load_failures", quantity)
            io.get_debug()(
                f"{phase_label} transfer stopped before dispatch: direction={transfer.direction} "
                f"label={transfer_label} model={transfer_model_id} item_id={item_id} planned={quantity} "
                f"source_read=unavailable({current_observation.reason})"
                + (f" reason={transfer_reason}" if transfer_reason else "")
            )
            break
        current_quantity = max(0, int(current_observation.quantity))
        if current_quantity <= 0:
            io.get_debug()(
                f"{phase_label} transfer skipped: direction={transfer.direction} label={transfer_label} "
                f"model={transfer_model_id} item_id={item_id} planned={quantity} current=0"
                + (f" reason={transfer_reason}" if transfer_reason else "")
            )
            _add_counter(counts, "depleted", quantity)
            continue
        requested_quantity = min(current_quantity, quantity)
        depleted_quantity = max(0, quantity - current_quantity)
        if requested_quantity <= 0:
            io.get_debug()(
                f"{phase_label} transfer skipped: direction={transfer.direction} label={transfer_label} "
                f"model={transfer_model_id} item_id={item_id} planned={quantity} move=0"
                + (f" reason={transfer_reason}" if transfer_reason else "")
            )
            _add_counter(counts, "depleted", quantity)
            continue

        io.get_debug()(
            f"{phase_label} transfer: direction={transfer.direction} label={transfer_label} "
            f"model={transfer_model_id} item_id={item_id} planned={quantity} current={current_quantity} move={requested_quantity}"
            + (f" reason={transfer_reason}" if transfer_reason else "")
        )

        def authorize_deposit(handoff_quantity: int) -> bool:
            get_authorizer = getattr(io, "get_authorize_deposit", None)
            if not callable(get_authorizer):
                return False
            try:
                authorizer = get_authorizer()
                if not callable(authorizer):
                    return False
                return bool(authorizer(transfer, int(handoff_quantity)))
            except Exception:
                return False

        dispatch_exception = ""
        dispatch_possible = False
        moved = False
        queue_snapshot = ActionQueueSnapshot.unavailable("ACTION queue was not inspected before dispatch")
        if transfer.direction == io.withdraw_direction():

            def authorize_withdraw(handoff_quantity: int) -> bool:
                get_authorizer = getattr(io, "get_authorize_withdraw", None)
                if not callable(get_authorizer):
                    return True
                try:
                    authorizer = get_authorizer()
                    if not callable(authorizer):
                        return False
                    return bool(authorizer(transfer, int(handoff_quantity)))
                except Exception:
                    return False

            if not authorize_withdraw(requested_quantity):
                io.get_debug()(
                    f"{phase_label} withdrawal authorization denied: item_id={item_id} "
                    f"requested={requested_quantity} planned={quantity}"
                )
                _add_counter(counts, "timeout_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                yield from io.get_delay()(60)
                continue
            queue_snapshot = yield from _settle_action_queue_before_dispatch(
                snapshot_action_queue=io.snapshot_action_queue,
                action_drain=io.get_action_drain,
            )
            if not queue_snapshot.observed:
                _add_counter(counts, "load_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                io.get_debug()(
                    f"{phase_label} transfer stopped before dispatch: direction={transfer.direction} "
                    f"label={transfer_label} model={transfer_model_id} item_id={item_id} planned={quantity} "
                    f"move={requested_quantity} action_queue=unavailable({queue_snapshot.reason})"
                    + (f" reason={transfer_reason}" if transfer_reason else "")
                )
                break
            refreshed_observation = observe_source()
            if not refreshed_observation.observed:
                _add_counter(counts, "load_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                io.get_debug()(
                    f"{phase_label} transfer stopped before dispatch: direction={transfer.direction} "
                    f"label={transfer_label} model={transfer_model_id} item_id={item_id} planned={quantity} "
                    f"source_read=unavailable({refreshed_observation.reason}) after ACTION settle"
                    + (f" reason={transfer_reason}" if transfer_reason else "")
                )
                break
            refreshed_quantity = max(0, int(refreshed_observation.quantity))
            if refreshed_quantity <= 0:
                io.get_debug()(
                    f"{phase_label} transfer skipped: direction={transfer.direction} label={transfer_label} "
                    f"model={transfer_model_id} item_id={item_id} planned={quantity} current=0 after ACTION settle"
                    + (f" reason={transfer_reason}" if transfer_reason else "")
                )
                _add_counter(counts, "depleted", quantity)
                continue
            requested_quantity = min(refreshed_quantity, quantity)
            depleted_quantity = max(0, quantity - refreshed_quantity)
            if not authorize_withdraw(requested_quantity):
                io.get_debug()(
                    f"{phase_label} withdrawal authorization denied after ACTION settle: item_id={item_id} "
                    f"requested={requested_quantity} planned={quantity}"
                )
                _add_counter(counts, "timeout_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                yield from io.get_delay()(60)
                continue
            try:
                moved = bool(io.get_regular_withdraw()(item_id, ammount=requested_quantity))
            except Exception as exc:
                dispatch_exception = str(exc) or type(exc).__name__
                dispatch_possible = True
        elif transfer.direction == io.deposit_direction():
            if not authorize_deposit(requested_quantity):
                io.get_debug()(
                    f"{phase_label} deposit authorization denied: item_id={item_id} "
                    f"requested={requested_quantity} planned={quantity}"
                )
                _add_counter(counts, "timeout_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                yield from io.get_delay()(60)
                continue
            material_storage_result = yield from get_material_step()(
                item_id,
                requested_quantity,
                planned_model_id=transfer.model_id,
                authorize_handoff=authorize_deposit,
            )
            material_dispatched_quantity = max(
                0,
                int(
                    getattr(
                        material_storage_result,
                        "dispatched_quantity",
                        requested_quantity if material_storage_result.attempted else 0,
                    )
                ),
            )
            material_moved_quantity = min(
                material_dispatched_quantity,
                max(0, int(getattr(material_storage_result, "moved_quantity", 0))),
            )
            if material_dispatched_quantity > 0:
                _add_counter(counts, "dispatched", material_dispatched_quantity)
            if bool(getattr(material_storage_result, "authorization_blocked", False)):
                if material_moved_quantity > 0:
                    _add_counter(counts, "completed", material_moved_quantity)
                withheld_quantity = max(0, requested_quantity - material_moved_quantity)
                _add_counter(counts, "timeout_failures", withheld_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                io.get_debug()(
                    f"{phase_label} material deposit authorization denied: item_id={item_id} "
                    f"confirmed={material_moved_quantity} withheld={withheld_quantity}"
                )
                yield from io.get_delay()(60)
                if material_moved_quantity < material_dispatched_quantity:
                    break
                continue
            if material_storage_result.attempted:
                if material_moved_quantity > 0:
                    _add_counter(counts, "completed", material_moved_quantity)
                material_unsettled = bool(
                    material_storage_result.abort_regular_fallback
                    or material_moved_quantity < material_dispatched_quantity
                )
                if material_unsettled:
                    _add_counter(
                        counts,
                        "timeout_failures",
                        max(0, requested_quantity - material_moved_quantity),
                    )
                    _add_counter(counts, "depleted", depleted_quantity)
                    io.get_debug()(
                        f"{phase_label} material deposit unconfirmed: item_id={item_id} "
                        f"dispatched={material_dispatched_quantity} confirmed={material_moved_quantity}; "
                        "regular-storage fallback withheld"
                    )
                    yield from io.get_delay()(60)
                    break

                requested_quantity = max(0, int(material_storage_result.remaining_quantity))
                if requested_quantity <= 0:
                    _add_counter(counts, "depleted", depleted_quantity)
                    yield from io.get_delay()(60)
                    continue

            queue_snapshot = yield from _settle_action_queue_before_dispatch(
                snapshot_action_queue=io.snapshot_action_queue,
                action_drain=io.get_action_drain,
            )
            if not queue_snapshot.observed:
                _add_counter(counts, "load_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                io.get_debug()(
                    f"{phase_label} transfer stopped before dispatch: direction={transfer.direction} "
                    f"label={transfer_label} model={transfer_model_id} item_id={item_id} planned={quantity} "
                    f"move={requested_quantity} action_queue=unavailable({queue_snapshot.reason})"
                    + (f" reason={transfer_reason}" if transfer_reason else "")
                )
                break
            refreshed_observation = observe_source()
            if not refreshed_observation.observed:
                _add_counter(counts, "load_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                io.get_debug()(
                    f"{phase_label} transfer stopped before dispatch: direction={transfer.direction} "
                    f"label={transfer_label} model={transfer_model_id} item_id={item_id} planned={quantity} "
                    f"source_read=unavailable({refreshed_observation.reason}) after ACTION settle"
                    + (f" reason={transfer_reason}" if transfer_reason else "")
                )
                break
            refreshed_quantity = max(0, int(refreshed_observation.quantity))
            if refreshed_quantity <= 0:
                io.get_debug()(
                    f"{phase_label} transfer skipped: direction={transfer.direction} label={transfer_label} "
                    f"model={transfer_model_id} item_id={item_id} planned={quantity} current=0 after ACTION settle"
                    + (f" reason={transfer_reason}" if transfer_reason else "")
                )
                _add_counter(counts, "depleted", quantity)
                yield from io.get_delay()(60)
                continue
            requested_quantity = min(refreshed_quantity, requested_quantity)
            depleted_quantity = max(0, quantity - material_moved_quantity - refreshed_quantity)
            if not authorize_deposit(requested_quantity):
                io.get_debug()(
                    f"{phase_label} regular deposit authorization denied: item_id={item_id} "
                    f"requested={requested_quantity}"
                )
                _add_counter(counts, "timeout_failures", requested_quantity)
                _add_counter(counts, "depleted", depleted_quantity)
                yield from io.get_delay()(60)
                continue
            try:
                moved = bool(io.get_regular_deposit()(item_id, ammount=requested_quantity))
            except Exception as exc:
                dispatch_exception = str(exc) or type(exc).__name__
                dispatch_possible = True

        if not moved and not dispatch_possible:
            io.get_debug()(
                f"{phase_label} transfer queued-noop: direction={transfer.direction} label={transfer_label} "
                f"model={transfer_model_id} item_id={item_id} requested={requested_quantity}"
                + (f" reason={transfer_reason}" if transfer_reason else "")
            )
            _add_counter(counts, "timeout_failures", requested_quantity)
            _add_counter(counts, "depleted", depleted_quantity)
            continue

        try:
            destination_assignment = _normalize_destination_assignment(
                io.capture_pending_destination(
                    queue_snapshot,
                    item_id,
                    transfer_model_id,
                    requested_quantity,
                    transfer.direction,
                )
            )
        except Exception as exc:
            destination_assignment = DestinationAssignment.unavailable(f"pending destination capture failed: {exc}")
        dispatch_quantity = (
            min(requested_quantity, destination_assignment.queued_quantity)
            if destination_assignment.observed
            else requested_quantity
        )
        _add_counter(counts, "dispatched", dispatch_quantity)

        action_receipt = ActionReceiptObservation(False, "pending destination capture unavailable")
        if destination_assignment.observed:
            try:
                action_receipt = _normalize_action_receipt_observation(
                    (
                        yield from io.get_action_step_wait()(
                            destination_assignment,
                            timeout_ms=2000,
                            step_ms=50,
                        )
                    )
                )
            except Exception as exc:
                action_receipt = ActionReceiptObservation(
                    False,
                    f"ACTION receipt wait failed: {exc}",
                )

        final_target = TargetObservation(
            False,
            QuantityObservation.unavailable("destination receipt recheck did not run"),
        )
        if action_receipt.confirmed and destination_assignment.observed:
            try:
                final_target = _normalize_target_observation(
                    (
                        yield from io.get_destination_target()(
                            destination_assignment,
                            requested_quantity,
                            timeout_ms=2000,
                            step_ms=50,
                        )
                    )
                )
            except Exception as exc:
                final_target = TargetObservation(
                    False,
                    QuantityObservation.unavailable(f"destination receipt recheck failed: {exc}"),
                )

        target_observation = final_target.observation
        confirmed_quantity = 0
        settled = False
        if action_receipt.confirmed and destination_assignment.observed and target_observation.observed:
            confirmed_quantity = min(
                max(0, int(destination_assignment.queued_quantity)),
                max(0, int(target_observation.quantity)),
            )
            evidence_matches = bool(
                not destination_assignment.evidence_key
                or target_observation.evidence_key == destination_assignment.evidence_key
            )
            settled = bool(
                final_target.reached
                and destination_assignment.queued_quantity == requested_quantity
                and confirmed_quantity == requested_quantity
                and evidence_matches
            )

        if confirmed_quantity > 0:
            _add_counter(counts, "completed", confirmed_quantity)
        _add_counter(counts, "depleted", depleted_quantity)
        request_shortfall = max(0, requested_quantity - confirmed_quantity)
        if request_shortfall > 0:
            _add_counter(counts, "timeout_failures", request_shortfall)
        unconfirmed_quantity = max(0, dispatch_quantity - confirmed_quantity)
        not_queued_quantity = max(0, requested_quantity - dispatch_quantity)
        if destination_assignment.observed:
            result_quantity = (
                f"destination_receipts_after_wait={confirmed_quantity} "
                f"destination_queued={destination_assignment.queued_quantity}"
                if target_observation.observed
                else f"destination_receipts_after_wait=unavailable({target_observation.reason}) "
                f"destination_queued={destination_assignment.queued_quantity}"
            )
        else:
            result_quantity = f"destination_receipts_after_wait=unavailable({destination_assignment.reason})"
        error_suffix = ""
        if dispatch_exception:
            error_suffix += f" dispatch_error={dispatch_exception}"
        if action_receipt.reason:
            error_suffix += f" action_attribution_reason={action_receipt.reason}"
        if destination_assignment.reason:
            error_suffix += f" destination_reason={destination_assignment.reason}"
        if not settled:
            outcome_label = (
                "transfer unconfirmed"
                if not destination_assignment.observed
                or unconfirmed_quantity > 0
                or dispatch_exception
                or not action_receipt.confirmed
                else "transfer incomplete"
            )
            io.get_debug()(
                f"{phase_label} {outcome_label}: direction={transfer.direction} label={transfer_label} "
                f"model={transfer_model_id} item_id={item_id} requested={requested_quantity} "
                f"dispatched={dispatch_quantity} confirmed={confirmed_quantity} "
                f"unconfirmed={unconfirmed_quantity} not_queued={not_queued_quantity} "
                f"action_attribution={action_receipt.confirmed} "
                f"{result_quantity}{error_suffix}; stopped before retry, fallback, or dependent purchase"
                + (f" reason={transfer_reason}" if transfer_reason else "")
            )
            yield from io.get_delay()(60)
            break
        io.get_debug()(
            f"{phase_label} transfer result: direction={transfer.direction} label={transfer_label} "
            f"model={transfer_model_id} item_id={item_id} moved={confirmed_quantity} shortfall=0 "
            f"{result_quantity}{error_suffix}" + (f" reason={transfer_reason}" if transfer_reason else "")
        )
        yield from io.get_delay()(60)


def attempt_material_slot(
    item_id: int,
    quantity: int,
    *,
    planned_model_id: int,
    authorize_handoff: Callable[[int], bool] | None = None,
    result: MaterialProgress,
    io: MaterialSlotIO,
) -> Steps[None]:
    safe_planned_model_id = max(0, int(planned_model_id))
    try:
        live_model_id = max(0, int(io.get_live_model()(item_id)))
    except Exception:
        live_model_id = 0
    model_id = live_model_id if live_model_id > 0 else safe_planned_model_id
    if model_id <= 0:
        return
    if not io.get_classify()(item_id, model_id=model_id):
        if io.is_known_material(model_id):
            io.get_debug()(
                f"Material storage skipped: item_id={item_id} model={model_id} was not classified as a live material."
            )
        return

    current_storage_quantity, resolved_slot, storage_bag_size = io.get_slot_scan()(model_id)
    target_slot = resolved_slot
    if target_slot is None:
        target_slot = io.get_slot_lookup()(model_id)
    if target_slot is None:
        io.get_debug()(
            f"Material storage slot unresolved for item_id={item_id} model={model_id}; falling back to regular storage panes."
        )
        return
    if storage_bag_size > 0 and not (0 <= int(target_slot) < storage_bag_size):
        io.get_debug()(
            f"Material storage slot invalid for item_id={item_id} model={model_id}: "
            f"slot={int(target_slot)} bag_size={storage_bag_size}; falling back to regular storage panes."
        )
        return

    available_capacity = max(0, io.max_stack() - max(0, int(current_storage_quantity)))
    reported_full = available_capacity <= 0
    if reported_full:
        io.get_debug()(
            f"Material storage reported full for model={model_id}; using regular storage without a speculative move."
        )
        return

    material_move_quantity = min(quantity, available_capacity)
    if material_move_quantity <= 0:
        return

    move_item = io.get_move_item()
    if move_item is None:
        return

    io.get_debug()(
        f"Material storage deposit attempt: item_id={item_id} model={model_id} "
        f"storage={current_storage_quantity} "
        f"slot={int(target_slot)} move={material_move_quantity}"
    )
    try:
        authorized = bool(authorize_handoff(material_move_quantity)) if callable(authorize_handoff) else False
    except Exception:
        authorized = False
    if not authorized:
        result.authorization_blocked = True
        result.abort_regular_fallback = True
        result.remaining_quantity = max(0, quantity)
        io.get_debug()(
            f"Material storage deposit authorization denied: item_id={item_id} model={model_id} "
            f"requested={material_move_quantity}; regular storage fallback skipped."
        )
        return

    authorized_quantity = material_move_quantity
    queue_snapshot = yield from _settle_action_queue_before_dispatch(
        snapshot_action_queue=io.snapshot_action_queue,
        action_drain=io.get_action_drain,
    )
    if not queue_snapshot.observed or not queue_snapshot.empty:
        io.get_debug()(
            f"Material storage deposit not dispatched: item_id={item_id} model={model_id} "
            f"ACTION queue unavailable({queue_snapshot.reason or 'queue was not empty'})."
        )
        return

    current_storage_quantity, resolved_slot, storage_bag_size = io.get_slot_scan()(model_id)
    target_slot = resolved_slot
    if target_slot is None:
        target_slot = io.get_slot_lookup()(model_id)
    if target_slot is None:
        io.get_debug()(
            f"Material storage slot unresolved after ACTION settle for item_id={item_id} model={model_id}; "
            "falling back to regular storage panes."
        )
        return
    if storage_bag_size > 0 and not (0 <= int(target_slot) < storage_bag_size):
        io.get_debug()(
            f"Material storage slot invalid after ACTION settle for item_id={item_id} model={model_id}: "
            f"slot={int(target_slot)} bag_size={storage_bag_size}; falling back to regular storage panes."
        )
        return
    available_capacity = max(0, io.max_stack() - max(0, int(current_storage_quantity)))
    material_move_quantity = min(quantity, available_capacity, authorized_quantity)
    if material_move_quantity <= 0:
        io.get_debug()(
            f"Material storage reported full after ACTION settle for model={model_id}; "
            "using regular storage without a speculative move."
        )
        return

    try:
        material_bag_id = int(io.bag_id())
        destination_assignment = _normalize_destination_assignment(
            io.get_prepare_destination()(
                item_id,
                material_bag_id,
                int(target_slot),
                model_id,
                material_move_quantity,
            )
        )
    except Exception as exc:
        destination_assignment = DestinationAssignment.unavailable(f"material destination capture failed: {exc}")
        material_bag_id = 0
    if not destination_assignment.observed:
        io.get_debug()(
            f"Material storage destination unavailable: item_id={item_id} model={model_id} "
            f"slot={int(target_slot)} reason={destination_assignment.reason}; "
            "falling back to regular storage before dispatch."
        )
        return

    result.attempted = True
    result.dispatched_quantity = material_move_quantity
    dispatch_error = ""
    try:
        move_item(item_id, material_bag_id, int(target_slot), int(material_move_quantity))
    except Exception as exc:
        dispatch_error = str(exc) or type(exc).__name__

    try:
        destination_assignment = _normalize_destination_assignment(
            io.get_capture_material_dispatch()(
                queue_snapshot,
                destination_assignment,
                item_id,
            )
        )
    except Exception as exc:
        destination_assignment = DestinationAssignment.unavailable(f"material ACTION receipt capture failed: {exc}")

    action_receipt = ActionReceiptObservation(False, "material ACTION receipt was not captured")
    if destination_assignment.observed:
        try:
            action_receipt = _normalize_action_receipt_observation(
                (
                    yield from io.get_action_step_wait()(
                        destination_assignment,
                        timeout_ms=2000,
                        step_ms=50,
                    )
                )
            )
        except Exception as exc:
            action_receipt = ActionReceiptObservation(
                False,
                f"material ACTION receipt wait failed: {exc}",
            )

    final_target = TargetObservation(
        False,
        QuantityObservation.unavailable("material destination recheck did not run"),
    )
    if action_receipt.confirmed and destination_assignment.observed:
        try:
            final_target = _normalize_target_observation(
                (
                    yield from io.get_destination_target()(
                        destination_assignment,
                        material_move_quantity,
                        timeout_ms=2000,
                        step_ms=50,
                    )
                )
            )
        except Exception as exc:
            final_target = TargetObservation(
                False,
                QuantityObservation.unavailable(f"material destination recheck failed: {exc}"),
            )

    moved_quantity = 0
    settled = False
    if action_receipt.confirmed and destination_assignment.observed and final_target.observation.observed:
        moved_quantity = min(
            material_move_quantity,
            max(0, int(destination_assignment.queued_quantity)),
            max(0, int(final_target.observation.quantity)),
        )
        evidence_matches = bool(
            not destination_assignment.evidence_key
            or final_target.observation.evidence_key == destination_assignment.evidence_key
        )
        settled = bool(
            final_target.reached
            and destination_assignment.queued_quantity == material_move_quantity
            and moved_quantity == material_move_quantity
            and evidence_matches
        )
    result.moved_quantity = moved_quantity
    result.remaining_quantity = max(0, quantity - moved_quantity)
    unconfirmed_quantity = max(0, material_move_quantity - moved_quantity)
    error_suffix = f" dispatch_error={dispatch_error}" if dispatch_error else ""
    if action_receipt.reason:
        error_suffix += f" action_attribution_reason={action_receipt.reason}"
    if not settled:
        result.abort_regular_fallback = True
        observation_text = (
            f"observed={final_target.observation.quantity}"
            if final_target.observation.observed
            else f"unavailable({final_target.observation.reason})"
        )
        io.get_debug()(
            f"Material storage deposit unconfirmed: item_id={item_id} model={model_id} "
            f"dispatched={material_move_quantity} confirmed={moved_quantity} "
            f"unconfirmed={unconfirmed_quantity} "
            f"remaining={result.remaining_quantity} action_attribution={action_receipt.confirmed} "
            f"destination_receipts_after_wait={observation_text}{error_suffix}; "
            "regular storage fallback withheld"
        )
    else:
        observation_text = (
            f"destination_receipts_after_wait={final_target.observation.quantity}"
            if final_target.observation.observed
            else f"destination_receipts_after_wait=unavailable({final_target.observation.reason})"
        )
        io.get_debug()(
            f"Material storage deposit: item_id={item_id} model={model_id} "
            f"moved={moved_quantity} remaining={result.remaining_quantity} "
            f"{observation_text}{error_suffix}"
        )
