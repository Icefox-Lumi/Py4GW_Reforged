"""Purchasing decisions for admitted Merchant Rules operations."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Generator
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Protocol
from typing import cast

if TYPE_CHECKING:
    from Sources.icefox.MerchantRules.gold_transactions import GoldTopUpResult
    from Sources.icefox.MerchantRules.planning import PlannedMaterialBuy
    from Sources.icefox.MerchantRules.planning import PlannedScrollTraderBuy
    from Sources.icefox.MerchantRules.planning import PlannedTraderBuy
    from Sources.icefox.MerchantRules.planning import PurchaseTargetCleanup

type _Steps[T] = Generator[object, None, T]
type _Get[T] = Callable[[], T]


class _Outcome(Protocol):
    attempted: int
    completed: int
    unavailable: int
    quote_failures: int
    timeout_failures: int
    load_failures: int
    gold_blocked: int
    dispatched: int


class _MakeOutcome[O](Protocol):
    def __call__(self, *, label: str, measure_label: str, attempted: int) -> O: ...


class _Fund(Protocol):
    def __call__(self, price: int, /, *, purpose: str) -> _Steps[GoldTopUpResult]: ...


class _Ceiling(Protocol):
    def __call__(self, count: int | None, target: int, remaining: int, /, *, batch_size: int = 1) -> int | None: ...


class _Apply(Protocol):
    def __call__(self, cleanup: PurchaseTargetCleanup, /, *, label: str) -> bool: ...


class _Offers(Protocol):
    def __call__(self, fallback_items: list[int] | None = None, /) -> list[int]: ...


class _WaitCount[T, R](Protocol):
    def __call__(self, key: T, count: int, /, *, timeout_ms: int, step_ms: int) -> _Steps[R]: ...


class _Drain(Protocol):
    def __call__(self, name: str, /, *, timeout_ms: int, step_ms: int) -> _Steps[bool]: ...


class QuoteWait(Protocol):
    def __call__(
        self, request: Callable[[int], object], item_id: int, /, *, timeout_ms: int, step_ms: int
    ) -> _Steps[int]: ...


class TransactionWait(Protocol):
    def __call__(self, *, timeout_ms: int, step_ms: int) -> _Steps[bool]: ...


class TraderInteraction(Protocol):
    def __call__(
        self, x: float, y: float, /, *, inventory_timeout_ms: int, inventory_step_ms: int
    ) -> _Steps[list[int]]: ...


class _Refresh(Protocol):
    def __call__(
        self, coords: tuple[float, float], /, *, using_existing_trader_items: bool, phase_label: str
    ) -> _Steps[list[int]]: ...


@dataclass(frozen=True)
class _BuyerIO[O: _Outcome]:
    outcome: _Get[_MakeOutcome[O]]
    debug: _Get[Callable[[str], None]]
    fund: _Get[_Fund]
    ceiling: _Get[_Ceiling]
    apply_cleanup: _Get[_Apply]
    wait: _Get[Callable[[int], _Steps[None]]]


@dataclass(frozen=True)
class _TraderIO[O: _Outcome, L](_BuyerIO[O]):
    console_log: _Get[Callable[[str, str, L], object]]
    module_name: _Get[str]
    warning: _Get[L]
    interact: _Get[TraderInteraction]
    wait_quote: _Get[QuoteWait]
    wait_transaction: _Get[TransactionWait]
    request_quote: _Get[Callable[[int], object]]
    trader_buy: _Get[Callable[[int, int], object]]
    refresh: _Get[_Refresh]
    format_coords: _Get[Callable[[tuple[float, float]], str]]


@dataclass(frozen=True)
class StockBuyIO[O: _Outcome](_BuyerIO[O]):
    merchant_offers: _Get[_Offers]
    find_offered_model: _Get[Callable[[list[int], int], int]]
    model_label: _Get[Callable[[int], str]]
    value: _Get[Callable[[int], int]]
    model_count: _Get[Callable[[int], int]]
    merchant_buy: _Get[Callable[[int, int], object]]
    drain: _Get[_Drain]
    wait_model_count: _Get[_WaitCount[int, int]]


@dataclass(frozen=True)
class MaterialBuyIO[O: _Outcome, L](_TraderIO[O, L]):
    find_offered_model: _Get[Callable[[list[int], int], int]]
    model_id_for_item: _Get[Callable[[int], int]]
    inventory: _Get[object | None]
    quantity: _Get[Callable[[int], int]]
    material_batch_size: _Get[Callable[[int], int]]


@dataclass(frozen=True)
class RuneBuyIO[O: _Outcome, L](_TraderIO[O, L]):
    rune_identifiers: _Get[Callable[[int], tuple[str, ...]]]
    rune_count: _Get[Callable[[str], int | None]]
    wait_rune_count: _Get[_WaitCount[str, int | None]]
    rune_identifier: _Get[Callable[[object], str]]


@dataclass(frozen=True)
class ScrollBuyIO[O: _Outcome, L](_TraderIO[O, L]):
    find_offered_model: _Get[Callable[[list[int], int], int]]
    model_count: _Get[Callable[[int], int]]
    wait_model_count: _Get[_WaitCount[int, int]]
    model_id_for_item: _Get[Callable[[int], int]]
    is_scroll_model: _Get[Callable[[int], bool]]
    safe_int: _Get[Callable[[object, int], int]]
    scroll_service_label: _Get[Callable[[], str]]


def get_live_target_purchase_ceiling(
    current_count: int | None,
    target_count: int,
    remaining_authorized: int,
    *,
    batch_size: int = 1,
) -> int | None:
    """Return the live shortage bounded by the already-authorized plan quantity."""
    if current_count is None:
        return None
    safe_target = max(0, int(target_count))
    safe_remaining = max(0, int(remaining_authorized))
    live_shortage = max(0, safe_target - max(0, int(current_count)))
    safe_batch_size = max(1, int(batch_size))
    if live_shortage > 0 and safe_batch_size > 1:
        live_shortage = ((live_shortage + safe_batch_size - 1) // safe_batch_size) * safe_batch_size
    return min(safe_remaining, live_shortage)


def find_offered_model_item_id(
    offered_items: list[int],
    model_id: int,
    *,
    model_id_for_item: _Get[Callable[[int], int]],
) -> int:
    safe_model_id = max(0, int(model_id))
    if safe_model_id <= 0:
        return 0
    for offered_item_id in list(offered_items or []):
        try:
            if int(model_id_for_item()(int(offered_item_id))) == safe_model_id:
                return int(offered_item_id)
        except Exception:
            continue
    return 0


def get_merchant_offered_items(
    fallback_items: list[int] | None = None,
    *,
    debug: _Get[Callable[[str], None]],
    read_offers: _Get[Callable[[], list[int]]],
) -> list[int]:
    try:
        live_items = list(read_offers()())
        if live_items:
            return live_items
    except Exception as exc:
        debug()(f"Merchant offer refresh failed: {exc}")
    return list(fallback_items or [])


def get_trader_offered_items(
    fallback_items: list[int] | None = None,
    *,
    debug: _Get[Callable[[str], None]],
    read_offers: _Get[Callable[[], list[int]]],
) -> list[int]:
    try:
        live_items = list(read_offers()())
        if live_items:
            return live_items
    except Exception as exc:
        debug()(f"Trader offer refresh failed: {exc}")
    return list(fallback_items or [])


def refresh_trader_items_after_gold_top_up[L](
    coords: tuple[float, float],
    *,
    using_existing_trader_items: bool,
    phase_label: str,
    console_log: _Get[Callable[[str, str, L], object]],
    module_name: _Get[str],
    warning: _Get[L],
    interact: _Get[TraderInteraction],
    trader_offers: _Get[_Offers],
) -> _Steps[list[int]]:
    if using_existing_trader_items:
        refreshed_items = trader_offers()()
        if refreshed_items:
            return refreshed_items
        console_log()(
            module_name(),
            f"{phase_label} stopped after Xunlai gold top-up because the trader window changed.",
            warning(),
        )
        return []
    x, y = coords
    refreshed_items = yield from interact()(
        x,
        y,
        inventory_timeout_ms=2500,
        inventory_step_ms=10,
    )
    return list(refreshed_items or [])


def buy_merchant_model[O: _Outcome](
    model_id: int,
    quantity: int,
    *,
    offered_items: list[int] | None = None,
    cleanup: PurchaseTargetCleanup | None = None,
    live_target_count: int | None = None,
    io: StockBuyIO[O],
) -> _Steps[O]:
    safe_quantity = max(0, int(quantity))
    outcome = io.outcome()(
        label="Merchant stock",
        measure_label="items",
        attempted=safe_quantity,
    )
    if safe_quantity <= 0:
        return outcome

    effective_live_target_count = live_target_count
    if effective_live_target_count is None and cleanup is not None:
        cleanup_target_count = max(0, int(getattr(cleanup, "target_count", 0)))
        if cleanup_target_count > 0:
            effective_live_target_count = cleanup_target_count

    current_offers = io.merchant_offers()(offered_items)
    matched_item_id = io.find_offered_model()(current_offers, model_id)
    if matched_item_id <= 0:
        io.debug()(f"Merchant stock buy skipped: model={model_id} quantity={quantity} was not offered.")
        outcome.unavailable += safe_quantity
        return outcome

    io.debug()(f"Merchant stock buy: model={model_id} quantity={safe_quantity}")
    target_reached_after_purchase = False
    for _ in range(safe_quantity):
        current_offers = io.merchant_offers()(current_offers)
        matched_item_id = io.find_offered_model()(current_offers, model_id)
        if matched_item_id <= 0:
            outcome.unavailable += safe_quantity - outcome.completed
            io.debug()(f"Merchant stock buy stopped: model={model_id} is no longer offered.")
            break

        buy_price = int(io.value()(matched_item_id)) * 2
        if buy_price <= 0:
            outcome.quote_failures += 1
            break

        gold_result = yield from io.fund()(
            buy_price,
            purpose=f"merchant stock {model_id}",
        )
        if gold_result.opened_storage:
            current_offers = io.merchant_offers()()
            matched_item_id = io.find_offered_model()(current_offers, model_id)
            if matched_item_id <= 0:
                outcome.load_failures += 1
                io.debug()(f"Merchant stock buy stopped after Xunlai top-up: model={model_id} merchant offers changed.")
                break
            buy_price = int(io.value()(matched_item_id)) * 2
            if buy_price <= 0:
                outcome.quote_failures += 1
                break
            gold_result = yield from io.fund()(
                buy_price,
                purpose=f"merchant stock {model_id}",
            )
            if not gold_result.ready:
                outcome.gold_blocked += 1
                break
        if not gold_result.ready:
            outcome.gold_blocked += 1
            io.debug()(
                f"Merchant stock buy blocked by gold: model={model_id} price={buy_price} "
                f"carried={gold_result.carried_gold} storage={gold_result.storage_gold} reason={gold_result.reason}"
            )
            break

        try:
            before_count = max(0, int(io.model_count()(int(model_id))))
        except Exception as exc:
            remaining = max(0, safe_quantity - outcome.completed)
            if effective_live_target_count is not None:
                outcome.load_failures += remaining
                io.debug()(
                    f"Merchant stock buy stopped because the live carried count could not be read "
                    f"for model={model_id}: {exc}"
                )
            else:
                outcome.load_failures += 1
                io.debug()(f"Merchant stock buy could not read inventory count for model={model_id}: {exc}")
            break
        if effective_live_target_count is not None:
            remaining_authorized = max(0, safe_quantity - outcome.completed)
            live_ceiling = io.ceiling()(
                before_count,
                effective_live_target_count,
                remaining_authorized,
            )
            if live_ceiling is None:
                outcome.load_failures += remaining_authorized
                io.debug()(
                    f"Merchant stock buy stopped because the live carried count could not be read "
                    f"for model={model_id}."
                )
                break
            if live_ceiling <= 0:
                io.debug()(
                    f"Merchant stock buy stopped at live target: model={model_id} carried={before_count} "
                    f"target={max(0, int(effective_live_target_count))}."
                )
                break
        io.merchant_buy()(matched_item_id, buy_price)
        outcome.dispatched += 1
        queue_cleared = yield from io.drain()("ACTION", timeout_ms=1500, step_ms=50)
        if not queue_cleared:
            outcome.timeout_failures += 1
            break
        after_count = yield from io.wait_model_count()(
            int(model_id),
            before_count + 1,
            timeout_ms=1500,
            step_ms=50,
        )
        if after_count <= before_count:
            outcome.timeout_failures += 1
            io.debug()(
                f"Merchant stock buy verification failed: model={model_id} before={before_count} after={after_count}."
            )
            break
        outcome.completed += 1
        if effective_live_target_count is not None and after_count >= max(0, int(effective_live_target_count)):
            target_reached_after_purchase = True
        yield from io.wait()(40)

    if cleanup is not None:
        if effective_live_target_count is None:
            cleanup_ready = outcome.completed >= safe_quantity
        else:
            cleanup_ready = outcome.completed > 0 and target_reached_after_purchase
        if cleanup_ready:
            io.apply_cleanup()(cleanup, label=io.model_label()(model_id))

    io.debug()(
        f"Merchant stock buy completed: model={model_id} completed={outcome.completed}/{safe_quantity} "
        f"unavailable={outcome.unavailable} gold_blocked={outcome.gold_blocked}"
    )
    return outcome


def buy_planned_materials[O: _Outcome, L](
    coords: tuple[float, float],
    material_buys: list[PlannedMaterialBuy],
    *,
    phase_label: str = "Material buys",
    trader_items: list[int] | None = None,
    io: MaterialBuyIO[O, L],
) -> _Steps[O]:
    """Execute planned material purchases with model-aware unit authorization and verified gains."""

    outcome = io.outcome()(
        label=phase_label,
        measure_label="items",
        attempted=sum(max(0, int(planned_buy.quantity)) for planned_buy in material_buys),
    )
    if not material_buys:
        return outcome

    def _read_carried_material_count(model_id: int) -> int | None:
        inventory_api = io.inventory()
        get_model_count: Callable[[int], object] | None = (
            getattr(inventory_api, "GetModelCount", None) if inventory_api is not None else None
        )
        if not callable(get_model_count):
            io.debug()(f"{phase_label} cannot verify material buys because GetModelCount is unavailable.")
            return None
        try:
            raw_count = get_model_count(int(model_id))
            if raw_count is None:
                io.debug()(f"{phase_label} carried count read returned no value for model={model_id}.")
                return None
            return max(0, int(cast(int, raw_count)))
        except Exception as exc:
            io.debug()(f"{phase_label} carried count read failed for model={model_id}: {exc}")
            return None

    def _read_trader_offer_quantity(item_id: int, model_id: int) -> int | None:
        try:
            quantity = max(0, int(io.quantity()(int(item_id)) or 0))
        except Exception as exc:
            io.debug()(f"{phase_label} offer quantity read failed for model={model_id} item_id={item_id}: {exc}")
            return None
        if quantity <= 0:
            io.debug()(f"{phase_label} offer quantity was unavailable for model={model_id} item_id={item_id}.")
            return None
        return quantity

    def _wait_for_carried_material_count_increase(
        model_id: int,
        previous_count: int,
        *,
        timeout_ms: int = 1000,
        step_ms: int = 50,
    ) -> _Steps[int | None]:
        waited_ms = 0
        current_count = _read_carried_material_count(model_id)
        while waited_ms <= max(0, int(timeout_ms)):
            if current_count is None:
                return None
            if current_count > previous_count:
                return current_count
            if waited_ms >= max(0, int(timeout_ms)):
                break
            waited_ms += max(1, int(step_ms))
            yield from io.wait()(max(1, int(step_ms)))
            current_count = _read_carried_material_count(model_id)
        return current_count

    io.debug()(
        f"{phase_label}: coords={io.format_coords()(coords)} planned_targets={len(material_buys)} "
        f"planned_units={sum(max(0, int(buy.quantity)) for buy in material_buys)}"
    )
    using_existing_trader_items = trader_items is not None
    if trader_items is None:
        x, y = coords
        trader_items = yield from io.interact()(
            x,
            y,
            inventory_timeout_ms=2500,
            inventory_step_ms=10,
        )
    else:
        trader_items = list(trader_items)
    if not trader_items:
        io.console_log()(io.module_name(), f"{phase_label} inventory did not load.", io.warning())
        outcome.load_failures += 1
        io.debug()(f"{phase_label}: trader inventory failed to load at {io.format_coords()(coords)}.")
        return outcome

    for planned_buy in material_buys:
        trader_item_id = 0
        for candidate in trader_items:
            if int(io.model_id_for_item()(candidate)) == int(planned_buy.model_id):
                trader_item_id = int(candidate)
                break
        if trader_item_id <= 0:
            outcome.unavailable += max(0, int(planned_buy.quantity))
            io.console_log()(
                io.module_name(),
                f"Crafting material target {planned_buy.model_id} was not offered by the trader.",
                io.warning(),
            )
            continue

        requested_units = max(0, int(planned_buy.quantity))
        if requested_units <= 0:
            continue
        try:
            transaction_units = int(io.material_batch_size()(planned_buy.model_id))
            planned_batch_size = int(planned_buy.batch_size)
        except Exception as exc:
            outcome.load_failures += requested_units
            io.debug()(
                f"{phase_label} stopped because material transaction units could not be resolved: "
                f"model={planned_buy.model_id} error={exc}"
            )
            continue
        if transaction_units <= 0 or planned_batch_size <= 0 or transaction_units != planned_batch_size:
            outcome.load_failures += requested_units
            io.debug()(
                f"{phase_label} stopped because material transaction units disagree with the plan: "
                f"model={planned_buy.model_id} transaction_units={transaction_units} "
                f"planned_batch_size={planned_batch_size}."
            )
            continue

        completed_for_target = 0
        dispatched_units = 0
        target_count = max(0, int(getattr(planned_buy.cleanup, "target_count", 0)))
        target_guard_active = target_count > 0
        target_reached_after_purchase = False
        while dispatched_units < requested_units:
            remaining_authorized_units = max(0, requested_units - dispatched_units)
            if transaction_units > remaining_authorized_units:
                io.debug()(
                    f"{phase_label} stopped before overbuy because one material transaction exceeds "
                    f"remaining authorization: model={planned_buy.model_id} "
                    f"transaction_units={transaction_units} remaining={remaining_authorized_units}."
                )
                break
            offered_quantity = _read_trader_offer_quantity(trader_item_id, planned_buy.model_id)
            if offered_quantity is None:
                outcome.load_failures += 1
                break

            quoted_value = yield from io.wait_quote()(
                io.request_quote(),
                trader_item_id,
                timeout_ms=750,
                step_ms=10,
            )
            if quoted_value <= 0:
                outcome.quote_failures += 1
                break
            gold_result = yield from io.fund()(
                quoted_value,
                purpose=f"{phase_label} {planned_buy.model_id}",
            )
            if gold_result.opened_storage:
                trader_items = yield from io.refresh()(
                    coords,
                    using_existing_trader_items=using_existing_trader_items,
                    phase_label=phase_label,
                )
                if not trader_items:
                    outcome.load_failures += 1
                    break
                trader_item_id = io.find_offered_model()(trader_items, planned_buy.model_id)
                if trader_item_id <= 0:
                    outcome.unavailable += remaining_authorized_units
                    break
                offered_quantity = _read_trader_offer_quantity(trader_item_id, planned_buy.model_id)
                if offered_quantity is None:
                    outcome.load_failures += 1
                    break
                quoted_value = yield from io.wait_quote()(
                    io.request_quote(),
                    trader_item_id,
                    timeout_ms=750,
                    step_ms=10,
                )
                if quoted_value <= 0:
                    outcome.quote_failures += 1
                    break
                gold_result = yield from io.fund()(
                    quoted_value,
                    purpose=f"{phase_label} {planned_buy.model_id}",
                )
                if not gold_result.ready:
                    outcome.gold_blocked += 1
                    break
            if not gold_result.ready:
                outcome.gold_blocked += 1
                io.debug()(
                    f"{phase_label} blocked by gold: model={planned_buy.model_id} quote={quoted_value} "
                    f"carried={gold_result.carried_gold} storage={gold_result.storage_gold} "
                    f"reason={gold_result.reason}"
                )
                break

            before_count = _read_carried_material_count(planned_buy.model_id)
            if before_count is None:
                outcome.load_failures += remaining_authorized_units if target_guard_active else 1
                break
            if target_guard_active:
                live_ceiling = io.ceiling()(
                    before_count,
                    target_count,
                    remaining_authorized_units,
                    batch_size=transaction_units,
                )
                if live_ceiling is None:
                    outcome.load_failures += remaining_authorized_units
                    io.debug()(
                        f"{phase_label} stopped because the live carried count could not be read "
                        f"for model={planned_buy.model_id}."
                    )
                    break
                if live_ceiling <= 0:
                    io.debug()(
                        f"{phase_label} stopped at live target: model={planned_buy.model_id} carried={before_count} "
                        f"target={target_count}."
                    )
                    break
                if transaction_units > live_ceiling:
                    outcome.unavailable += remaining_authorized_units
                    io.debug()(
                        f"{phase_label} stopped before overbuy: model={planned_buy.model_id} "
                        f"live_ceiling={live_ceiling} transaction_units={transaction_units} "
                        f"offer_quantity={offered_quantity}."
                    )
                    break
            final_offered_quantity = _read_trader_offer_quantity(trader_item_id, planned_buy.model_id)
            if final_offered_quantity is None:
                outcome.load_failures += 1
                break
            # The trader pseudo-item quantity is only a positive sanity signal; the model-aware
            # transaction size is the material-unit authorization boundary.
            if final_offered_quantity != transaction_units:
                io.debug()(
                    f"{phase_label} observed a trader offer pseudo-quantity different from the "
                    f"canonical material transaction units: model={planned_buy.model_id} "
                    f"transaction_units={transaction_units} offer_quantity={final_offered_quantity}."
                )
            if target_guard_active:
                final_live_ceiling = io.ceiling()(
                    before_count,
                    target_count,
                    remaining_authorized_units,
                    batch_size=transaction_units,
                )
                if final_live_ceiling is None or final_live_ceiling <= 0:
                    io.debug()(f"{phase_label} stopped at the final live target check: model={planned_buy.model_id}.")
                    break
                if transaction_units > final_live_ceiling:
                    outcome.unavailable += remaining_authorized_units
                    io.debug()(
                        f"{phase_label} stopped before dispatch because the canonical transaction exceeds "
                        f"the live target ceiling: model={planned_buy.model_id} "
                        f"live_ceiling={final_live_ceiling} transaction_units={transaction_units} "
                        f"offer_quantity={final_offered_quantity}."
                    )
                    break
            try:
                dispatch_result = io.trader_buy()(trader_item_id, quoted_value)
            except Exception as exc:
                outcome.load_failures += 1
                io.debug()(
                    f"{phase_label} dispatch failed before authorization was consumed: "
                    f"model={planned_buy.model_id} error={exc}"
                )
                break
            if dispatch_result is False:
                outcome.timeout_failures += 1
                io.debug()(
                    f"{phase_label} dispatch was rejected before authorization was consumed: "
                    f"model={planned_buy.model_id}."
                )
                break
            dispatched_units += transaction_units
            completed = yield from io.wait_transaction()(
                timeout_ms=750,
                step_ms=10,
            )
            if not completed:
                outcome.timeout_failures += 1
                break
            after_count = yield from _wait_for_carried_material_count_increase(
                planned_buy.model_id,
                before_count,
            )
            verified_gain = 0 if after_count is None else max(0, int(after_count) - int(before_count))
            if verified_gain <= 0:
                outcome.timeout_failures += 1
                io.debug()(
                    f"{phase_label} buy verification failed: model={planned_buy.model_id} "
                    f"before={before_count} after={after_count} "
                    f"expected_transaction_units={transaction_units} offer_quantity={final_offered_quantity}."
                )
                break
            verification_remaining = max(0, requested_units - completed_for_target)
            counted_gain = min(verified_gain, verification_remaining)
            completed_for_target += counted_gain
            outcome.completed += counted_gain
            if target_guard_active and after_count is not None and after_count >= target_count:
                target_reached_after_purchase = True
            if verified_gain != transaction_units:
                io.debug()(
                    f"{phase_label} buy verified unusual gain: model={planned_buy.model_id} "
                    f"gain={verified_gain} transaction_units={transaction_units} "
                    f"offer_quantity={final_offered_quantity}."
                )
            yield from io.wait()(40)

        if target_guard_active:
            cleanup_ready = completed_for_target > 0 and target_reached_after_purchase
        else:
            cleanup_ready = requested_units > 0 and completed_for_target >= requested_units
        if cleanup_ready:
            io.apply_cleanup()(planned_buy.cleanup, label=planned_buy.label)

    io.debug()(
        f"{phase_label}: completed={outcome.completed}/{outcome.attempted} quote_failures={outcome.quote_failures} "
        f"timeouts={outcome.timeout_failures} unavailable_targets={outcome.unavailable} "
        f"gold_blocked={outcome.gold_blocked} load_failures={outcome.load_failures}"
    )
    return outcome


def buy_planned_rune_trader_items[O: _Outcome, L](
    coords: tuple[float, float],
    rune_buys: list[PlannedTraderBuy],
    *,
    phase_label: str = "Rune trader buys",
    trader_items: list[int] | None = None,
    io: RuneBuyIO[O, L],
) -> _Steps[O]:
    outcome = io.outcome()(
        label=phase_label,
        measure_label="items",
        attempted=sum(max(0, int(planned_buy.quantity)) for planned_buy in rune_buys),
    )
    if not rune_buys:
        return outcome

    io.debug()(
        f"{phase_label}: coords={io.format_coords()(coords)} "
        f"planned_targets={len(rune_buys)} planned_items={outcome.attempted}"
    )
    using_existing_trader_items = trader_items is not None
    if trader_items is None:
        x, y = coords
        trader_items = yield from io.interact()(
            x,
            y,
            inventory_timeout_ms=2500,
            inventory_step_ms=10,
        )
    else:
        trader_items = list(trader_items)
    if not trader_items:
        io.console_log()(io.module_name(), f"{phase_label} inventory did not load.", io.warning())
        outcome.load_failures += 1
        io.debug()(f"{phase_label}: trader inventory failed to load at {io.format_coords()(coords)}.")
        return outcome

    for planned_buy in rune_buys:
        safe_identifier = io.rune_identifier()(planned_buy.identifier)
        if not safe_identifier:
            continue

        trader_item_id = 0
        for candidate in trader_items:
            candidate_identifiers = io.rune_identifiers()(int(candidate))
            if safe_identifier in candidate_identifiers:
                trader_item_id = int(candidate)
                break
        if trader_item_id <= 0:
            outcome.unavailable += max(0, int(planned_buy.quantity))
            io.console_log()(
                io.module_name(),
                f"{planned_buy.label} was not offered by the Rune Trader.",
                io.warning(),
            )
            continue

        completed_for_target = 0
        target_count = max(0, int(getattr(planned_buy.cleanup, "target_count", 0)))
        target_guard_active = target_count > 0
        target_reached_after_purchase = False
        for _ in range(max(0, int(planned_buy.quantity))):
            quoted_value = yield from io.wait_quote()(
                io.request_quote(),
                trader_item_id,
                timeout_ms=750,
                step_ms=10,
            )
            if quoted_value <= 0:
                outcome.quote_failures += 1
                break
            gold_result = yield from io.fund()(
                quoted_value,
                purpose=f"{phase_label} {planned_buy.label}",
            )
            if gold_result.opened_storage:
                trader_items = yield from io.refresh()(
                    coords,
                    using_existing_trader_items=using_existing_trader_items,
                    phase_label=phase_label,
                )
                if not trader_items:
                    outcome.load_failures += 1
                    break
                trader_item_id = 0
                for candidate in trader_items:
                    candidate_identifiers = io.rune_identifiers()(int(candidate))
                    if safe_identifier in candidate_identifiers:
                        trader_item_id = int(candidate)
                        break
                if trader_item_id <= 0:
                    outcome.unavailable += 1
                    break
                quoted_value = yield from io.wait_quote()(
                    io.request_quote(),
                    trader_item_id,
                    timeout_ms=750,
                    step_ms=10,
                )
                if quoted_value <= 0:
                    outcome.quote_failures += 1
                    break
                gold_result = yield from io.fund()(
                    quoted_value,
                    purpose=f"{phase_label} {planned_buy.label}",
                )
                if not gold_result.ready:
                    outcome.gold_blocked += 1
                    break
            if not gold_result.ready:
                outcome.gold_blocked += 1
                io.debug()(
                    f"{phase_label} blocked by gold: identifier={safe_identifier} quote={quoted_value} "
                    f"carried={gold_result.carried_gold} storage={gold_result.storage_gold} "
                    f"reason={gold_result.reason}"
                )
                break

            remaining_authorized = max(0, int(planned_buy.quantity) - completed_for_target)
            try:
                before_count = io.rune_count()(safe_identifier)
            except Exception as exc:
                outcome.load_failures += remaining_authorized if target_guard_active else 1
                io.debug()(
                    f"{phase_label} stopped because the live rune count could not be read "
                    f"for identifier={safe_identifier}: {exc}"
                )
                break
            if before_count is None:
                outcome.load_failures += remaining_authorized if target_guard_active else 1
                io.debug()(
                    f"{phase_label} stopped because the live rune count could not be read "
                    f"for identifier={safe_identifier}."
                )
                break
            before_count = max(0, int(before_count))
            if target_guard_active:
                live_ceiling = io.ceiling()(
                    before_count,
                    target_count,
                    remaining_authorized,
                )
                if live_ceiling is None:
                    outcome.load_failures += remaining_authorized
                    break
                if live_ceiling <= 0:
                    io.debug()(
                        f"{phase_label} stopped at live target: identifier={safe_identifier} "
                        f"carried={before_count} target={target_count}."
                    )
                    break
            io.trader_buy()(trader_item_id, quoted_value)
            completed = yield from io.wait_transaction()(
                timeout_ms=750,
                step_ms=10,
            )
            if not completed:
                outcome.timeout_failures += 1
                break
            try:
                after_count = yield from io.wait_rune_count()(
                    safe_identifier,
                    before_count + 1,
                    timeout_ms=1500,
                    step_ms=50,
                )
            except Exception as exc:
                outcome.load_failures += 1
                io.debug()(
                    f"{phase_label} stopped because the live rune count could not be verified "
                    f"for identifier={safe_identifier}: {exc}"
                )
                break
            if after_count is None or after_count <= before_count:
                outcome.timeout_failures += 1
                io.debug()(
                    f"{phase_label} buy verification failed: identifier={safe_identifier} "
                    f"before={before_count} after={after_count}."
                )
                break
            outcome.completed += 1
            completed_for_target += 1
            if target_guard_active and after_count >= target_count:
                target_reached_after_purchase = True
            yield from io.wait()(40)

        if target_guard_active:
            cleanup_ready = completed_for_target > 0 and target_reached_after_purchase
        else:
            cleanup_ready = int(planned_buy.quantity) > 0 and completed_for_target >= int(planned_buy.quantity)
        if cleanup_ready:
            io.apply_cleanup()(planned_buy.cleanup, label=planned_buy.label)

    io.debug()(
        f"{phase_label}: completed={outcome.completed}/{outcome.attempted} "
        f"unavailable={outcome.unavailable} quote_failures={outcome.quote_failures} "
        f"timeouts={outcome.timeout_failures} gold_blocked={outcome.gold_blocked} "
        f"load_failures={outcome.load_failures}"
    )
    return outcome


def buy_planned_scroll_trader_items[O: _Outcome, L](
    coords: tuple[float, float],
    scroll_buys: list[PlannedScrollTraderBuy],
    *,
    phase_label: str = "Scroll trader buys",
    trader_items: list[int] | None = None,
    io: ScrollBuyIO[O, L],
) -> _Steps[O]:
    outcome = io.outcome()(
        label=phase_label,
        measure_label="items",
        attempted=sum(max(0, int(planned_buy.quantity)) for planned_buy in scroll_buys),
    )
    if not scroll_buys:
        return outcome

    io.debug()(
        f"{phase_label}: coords={io.format_coords()(coords)} "
        f"planned_targets={len(scroll_buys)} planned_items={outcome.attempted}"
    )
    using_existing_trader_items = trader_items is not None
    if trader_items is None:
        x, y = coords
        trader_items = yield from io.interact()(
            x,
            y,
            inventory_timeout_ms=2500,
            inventory_step_ms=10,
        )
    else:
        trader_items = list(trader_items)
    if not trader_items:
        io.console_log()(io.module_name(), f"{phase_label} inventory did not load.", io.warning())
        outcome.load_failures += 1
        io.debug()(f"{phase_label}: trader inventory failed to load at {io.format_coords()(coords)}.")
        return outcome

    for planned_buy in scroll_buys:
        safe_model_id = max(0, io.safe_int()(planned_buy.model_id, 0))
        if safe_model_id <= 0 or not io.is_scroll_model()(safe_model_id):
            outcome.unavailable += max(0, int(planned_buy.quantity))
            continue

        trader_item_id = 0
        for candidate in trader_items:
            if int(io.model_id_for_item()(candidate)) == safe_model_id:
                trader_item_id = int(candidate)
                break
        if trader_item_id <= 0:
            outcome.unavailable += max(0, int(planned_buy.quantity))
            io.console_log()(
                io.module_name(),
                f"{planned_buy.label} was not offered by the {io.scroll_service_label()()}.",
                io.warning(),
            )
            continue

        completed_for_target = 0
        target_count = max(0, int(getattr(planned_buy.cleanup, "target_count", 0)))
        target_guard_active = target_count > 0
        target_reached_after_purchase = False
        for _ in range(max(0, int(planned_buy.quantity))):
            quoted_value = yield from io.wait_quote()(
                io.request_quote(),
                trader_item_id,
                timeout_ms=750,
                step_ms=10,
            )
            if quoted_value <= 0:
                outcome.quote_failures += 1
                break
            gold_result = yield from io.fund()(
                quoted_value,
                purpose=f"{phase_label} {planned_buy.model_id}",
            )
            if gold_result.opened_storage:
                trader_items = yield from io.refresh()(
                    coords,
                    using_existing_trader_items=using_existing_trader_items,
                    phase_label=phase_label,
                )
                if not trader_items:
                    outcome.load_failures += 1
                    break
                trader_item_id = io.find_offered_model()(trader_items, safe_model_id)
                if trader_item_id <= 0:
                    outcome.unavailable += 1
                    break
                quoted_value = yield from io.wait_quote()(
                    io.request_quote(),
                    trader_item_id,
                    timeout_ms=750,
                    step_ms=10,
                )
                if quoted_value <= 0:
                    outcome.quote_failures += 1
                    break
                gold_result = yield from io.fund()(
                    quoted_value,
                    purpose=f"{phase_label} {planned_buy.model_id}",
                )
                if not gold_result.ready:
                    outcome.gold_blocked += 1
                    break
            if not gold_result.ready:
                outcome.gold_blocked += 1
                io.debug()(
                    f"{phase_label} blocked by gold: model={safe_model_id} quote={quoted_value} "
                    f"carried={gold_result.carried_gold} storage={gold_result.storage_gold} "
                    f"reason={gold_result.reason}"
                )
                break

            remaining_authorized = max(0, int(planned_buy.quantity) - completed_for_target)
            try:
                before_count = max(0, int(io.model_count()(safe_model_id)))
            except Exception as exc:
                outcome.load_failures += remaining_authorized if target_guard_active else 1
                io.debug()(
                    f"{phase_label} stopped because the live carried count could not be read "
                    f"for model={safe_model_id}: {exc}"
                )
                break
            if target_guard_active:
                live_ceiling = io.ceiling()(
                    before_count,
                    target_count,
                    remaining_authorized,
                )
                if live_ceiling is None:
                    outcome.load_failures += remaining_authorized
                    break
                if live_ceiling <= 0:
                    io.debug()(
                        f"{phase_label} stopped at live target: model={safe_model_id} carried={before_count} "
                        f"target={target_count}."
                    )
                    break
            io.trader_buy()(trader_item_id, quoted_value)
            completed = yield from io.wait_transaction()(
                timeout_ms=750,
                step_ms=10,
            )
            if not completed:
                outcome.timeout_failures += 1
                break
            after_count = yield from io.wait_model_count()(
                safe_model_id,
                before_count + 1,
                timeout_ms=1500,
                step_ms=50,
            )
            if after_count <= before_count:
                outcome.timeout_failures += 1
                io.debug()(
                    f"{phase_label} buy verification failed: model={safe_model_id} "
                    f"before={before_count} after={after_count}."
                )
                break
            outcome.completed += 1
            completed_for_target += 1
            if target_guard_active and after_count >= target_count:
                target_reached_after_purchase = True
            yield from io.wait()(40)

        if target_guard_active:
            cleanup_ready = completed_for_target > 0 and target_reached_after_purchase
        else:
            cleanup_ready = int(planned_buy.quantity) > 0 and completed_for_target >= int(planned_buy.quantity)
        if cleanup_ready:
            io.apply_cleanup()(planned_buy.cleanup, label=planned_buy.label)

    io.debug()(
        f"{phase_label}: completed={outcome.completed}/{outcome.attempted} "
        f"unavailable={outcome.unavailable} quote_failures={outcome.quote_failures} "
        f"timeouts={outcome.timeout_failures} gold_blocked={outcome.gold_blocked} "
        f"load_failures={outcome.load_failures}"
    )
    return outcome
