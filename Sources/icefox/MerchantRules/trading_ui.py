"""Trading workspace presentation for Merchant Rules.

The UI mutates only canonical Trading records supplied by the widget host. It
has no native trade authority and never reads runtime item names.
"""

from typing import Any
from typing import Protocol

from Sources.icefox.MerchantRules.trading_rules import TRADE_ENDPOINT_ACCOUNT_CURRENT
from Sources.icefox.MerchantRules.trading_rules import TRADE_ENDPOINT_EXACT_CHARACTER
from Sources.icefox.MerchantRules.trading_rules import TRADE_ENDPOINT_KINDS
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER
from Sources.icefox.MerchantRules.trading_rules import TRADE_GOLD_DIRECTIONS
from Sources.icefox.MerchantRules.trading_rules import TRADE_LOCAL_ACCOUNT_SLOT
from Sources.icefox.MerchantRules.trading_rules import TRADE_MAX_CARRIED_GOLD
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_ALL
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_LABELS
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODE_SEND_QUANTITY
from Sources.icefox.MerchantRules.trading_rules import TRADE_MODES
from Sources.icefox.MerchantRules.trading_rules import TradeItemRule
from Sources.icefox.MerchantRules.trading_rules import TradeParticipantBinding
from Sources.icefox.MerchantRules.trading_rules import TradeRule
from Sources.icefox.MerchantRules.trading_rules import TrustedCoordinatorPermission
from Sources.icefox.MerchantRules.trading_rules import make_trade_rule_id
from Sources.icefox.MerchantRules.trading_rules import normalize_trade_gold_direction

TRADE_ENDPOINT_LABELS: tuple[str, ...] = (
    "Account current character",
    "Exact character",
)

TRADE_GOLD_DIRECTION_LABELS: dict[str, str] = {
    TRADE_GOLD_DIRECTION_SENDER_TO_RECEIVER: "Sender pays receiver",
    TRADE_GOLD_DIRECTION_RECEIVER_TO_SENDER: "Receiver pays sender",
}


class TradingUIHost(Protocol):
    def get_trading_rules(self) -> list[TradeRule]: ...

    def set_trading_rules(self, rules: list[TradeRule]) -> None: ...

    def get_trading_bindings(self) -> list[TradeParticipantBinding]: ...

    def set_trading_bindings(
        self,
        bindings: list[TradeParticipantBinding],
    ) -> None: ...

    def get_trading_ui_status_lines(self) -> list[str]: ...

    def get_trading_ui_preview_lines(self) -> list[str]: ...

    def get_trading_model_label(self, model_id: int) -> str: ...

    def get_trading_account_options(self) -> list[tuple[str, str]]: ...

    def get_trading_item_picker_rule_id(self) -> str: ...

    def set_trading_item_picker_rule_id(self, rule_id: str) -> None: ...

    def get_trading_item_search_text(self) -> str: ...

    def set_trading_item_search_text(self, text: str) -> None: ...

    def search_trading_catalog(
        self,
        query: str,
        limit: int = 40,
    ) -> list[tuple[int, str]]: ...

    def has_trading_unresolved_marker(self) -> bool: ...

    def is_trading_reconciliation_armed(self) -> bool: ...

    def arm_trading_reconciliation(self) -> None: ...

    def cancel_trading_reconciliation(self) -> None: ...

    def confirm_trading_reconciliation(self) -> None: ...

    def is_trading_ui_busy(self) -> bool: ...

    def run_trading_now_from_ui(self) -> None: ...

    def cancel_trading_now_from_ui(self) -> None: ...

    def get_trading_trust_status_line(self) -> str: ...

    def get_trading_trust_account_options(self) -> list[tuple[str, str]]: ...

    def get_trading_trust_draft(self) -> tuple[str, bool, bool]: ...

    def select_trading_trust_draft_account(self, account_digest: str) -> None: ...

    def clear_trading_trust_draft(self) -> None: ...

    def set_trading_trust_draft_permissions(
        self,
        *,
        allow_gold: bool,
        allow_xunlai: bool,
    ) -> None: ...

    def get_trading_trusted_coordinators(
        self,
    ) -> list[TrustedCoordinatorPermission]: ...

    def get_trading_trust_label(self, account_digest: str) -> str: ...

    def save_trading_trusted_coordinator(
        self,
        account_digest: str,
        *,
        allow_gold: bool,
        allow_xunlai: bool,
    ) -> None: ...

    def set_trading_trusted_coordinator_permissions(
        self,
        account_digest: str,
        *,
        allow_gold: bool,
        allow_xunlai: bool,
    ) -> None: ...

    def revoke_trading_trusted_coordinator(
        self,
        account_digest: str,
    ) -> None: ...


def _safe_int(raw: str, default: int = 0) -> int:
    text = str(raw or "").strip()
    try:
        return int(text)
    except ValueError:
        return default


def _next_slot_id(bindings: list[TradeParticipantBinding]) -> str:
    existing = {binding.slot_id for binding in bindings}
    suffix = 1
    while f"slot_{suffix}" in existing:
        suffix += 1
    return f"slot_{suffix}"


def _next_rule_id(rules: list[TradeRule]) -> str:
    existing = {rule.rule_id for rule in rules}
    index = 0
    while True:
        candidate = make_trade_rule_id(index, "ui")
        if candidate not in existing:
            return candidate
        index += 1


def _draw_binding_editor(
    imgui: Any,
    host: TradingUIHost,
    bindings: list[TradeParticipantBinding],
) -> None:
    imgui.text_wrapped("Participant bindings stay in this account's live profile and are removed from shared profiles.")
    account_options = [
        (str(account_key or "").strip(), str(label or "Account"))
        for account_key, label in host.get_trading_account_options()
        if str(account_key or "").strip()
    ]
    if not any(key == "" for key, _label in account_options):
        account_options.insert(0, ("", "Choose an active account"))
    changed = False
    updated: list[TradeParticipantBinding] = []
    for index, binding in enumerate(bindings):
        imgui.separator()
        imgui.text_wrapped(f"Logical slot: {binding.slot_id}")
        option_keys = [key for key, _label in account_options]
        option_labels = [label for _key, label in account_options]
        if binding.account_key and binding.account_key not in option_keys:
            option_keys.append(binding.account_key)
            option_labels.append("Saved account (not currently visible)")
        selected_account_index = option_keys.index(binding.account_key) if binding.account_key in option_keys else 0
        chosen_account_index = int(
            imgui.combo(
                f"Account (from the active Merchant Rules multibox list)##mr_trade_binding_account_{index}",
                selected_account_index,
                option_labels,
            )
        )
        account_key = option_keys[max(0, min(chosen_account_index, len(option_keys) - 1))] if option_keys else ""
        if account_key:
            imgui.text_wrapped("This account binding stays local and is never written to shared profiles.")
        else:
            imgui.text_wrapped("Choose an active account. The account key is not typed manually.")
        endpoint_index = 1 if binding.endpoint_kind == TRADE_ENDPOINT_EXACT_CHARACTER else 0
        selected_endpoint = int(
            imgui.combo(
                f"Destination##mr_trade_binding_endpoint_{index}",
                endpoint_index,
                TRADE_ENDPOINT_LABELS,
            )
        )
        endpoint_kind = TRADE_ENDPOINT_KINDS[max(0, min(selected_endpoint, len(TRADE_ENDPOINT_KINDS) - 1))]
        character_name = ""
        if endpoint_kind == TRADE_ENDPOINT_EXACT_CHARACTER:
            character_name = imgui.input_text(
                f"Exact character name (local only)##mr_trade_binding_character_{index}",
                binding.character_name,
            )
        remove_clicked = bool(imgui.button(f"Remove Binding##mr_trade_binding_remove_{index}"))
        if remove_clicked:
            changed = True
            continue
        new_binding = TradeParticipantBinding(
            slot_id=binding.slot_id,
            account_key=str(account_key or "").strip(),
            endpoint_kind=endpoint_kind,
            character_name=str(character_name or "").strip(),
        )
        if new_binding != binding:
            changed = True
        updated.append(new_binding)
    imgui.separator()
    if imgui.button("Add Participant Binding##mr_trade_binding_add"):
        updated.append(
            TradeParticipantBinding(
                slot_id=_next_slot_id(updated),
                account_key="",
                endpoint_kind=TRADE_ENDPOINT_ACCOUNT_CURRENT,
            )
        )
        changed = True
    if changed:
        host.set_trading_bindings(updated)


def _draw_trust_editor(
    imgui: Any,
    host: TradingUIHost,
) -> None:
    imgui.text_wrapped(host.get_trading_trust_status_line())
    account_options = [
        (str(digest or "").strip().lower(), str(label or "Coordinator"))
        for digest, label in host.get_trading_trust_account_options()
        if str(digest or "").strip()
    ]
    option_digests = [""]
    option_digests.extend(digest for digest, _label in account_options)
    option_labels = ["Choose an active coordinator account"]
    option_labels.extend(label for _digest, label in account_options)
    draft_digest, allow_gold, allow_xunlai = host.get_trading_trust_draft()
    selected_index = option_digests.index(draft_digest) if draft_digest in option_digests else 0
    chosen_index = int(
        imgui.combo(
            "Trusted coordinator account##mr_trade_trust_account",
            selected_index,
            option_labels,
        )
    )
    if not 0 <= chosen_index < len(option_digests):
        host.clear_trading_trust_draft()
        draft_digest, allow_gold, allow_xunlai = host.get_trading_trust_draft()
    else:
        chosen_digest = option_digests[chosen_index]
        if chosen_digest != draft_digest:
            if chosen_digest:
                host.select_trading_trust_draft_account(chosen_digest)
            else:
                host.clear_trading_trust_draft()
            draft_digest, allow_gold, allow_xunlai = host.get_trading_trust_draft()
    if draft_digest:
        selected_gold = bool(
            imgui.checkbox(
                "Allow approved gold transfers##mr_trade_trust_add_gold",
                allow_gold,
            )
        )
        selected_xunlai = bool(
            imgui.checkbox(
                "Allow approved regular Xunlai withdrawals##mr_trade_trust_add_xunlai",
                allow_xunlai,
            )
        )
        if selected_gold != allow_gold or selected_xunlai != allow_xunlai:
            host.set_trading_trust_draft_permissions(
                allow_gold=selected_gold,
                allow_xunlai=selected_xunlai,
            )
            draft_digest, allow_gold, allow_xunlai = host.get_trading_trust_draft()
        if imgui.button("Save Trusted Coordinator##mr_trade_trust_add") and draft_digest:
            host.save_trading_trusted_coordinator(
                draft_digest,
                allow_gold=selected_gold,
                allow_xunlai=selected_xunlai,
            )

    trusted = host.get_trading_trusted_coordinators()
    if not trusted:
        return
    for index, entry in enumerate(trusted):
        imgui.separator()
        imgui.text_wrapped(f"{index + 1}. {host.get_trading_trust_label(entry.account_digest)}")
        gold_changed = bool(
            imgui.checkbox(
                f"Allow gold##mr_trade_trust_gold_{index}",
                bool(entry.allow_gold),
            )
        )
        xunlai_changed = bool(
            imgui.checkbox(
                f"Allow regular Xunlai##mr_trade_trust_xunlai_{index}",
                bool(entry.allow_xunlai),
            )
        )
        if gold_changed != bool(entry.allow_gold) or xunlai_changed != bool(entry.allow_xunlai):
            host.set_trading_trusted_coordinator_permissions(
                entry.account_digest,
                allow_gold=gold_changed,
                allow_xunlai=xunlai_changed,
            )
        if imgui.button(f"Revoke Trusted Coordinator##mr_trade_trust_revoke_{index}"):
            host.revoke_trading_trusted_coordinator(entry.account_digest)


def _selected_rule_slots(
    singular_slot: str,
    selected_slots: tuple[str, ...],
) -> tuple[str, ...]:
    if selected_slots:
        return selected_slots
    return (singular_slot,) if singular_slot else ()


def _slot_checkbox_choices(
    bindings: list[TradeParticipantBinding],
    selected_slots: tuple[str, ...],
) -> list[str]:
    choices = [TRADE_LOCAL_ACCOUNT_SLOT]
    choices.extend(binding.slot_id for binding in bindings)
    for slot in selected_slots:
        if slot and slot not in choices:
            choices.append(slot)
    return choices


def _toggle_slot(
    ordered_choices: list[str],
    selected_slots: tuple[str, ...],
    slot: str,
    enabled: bool,
) -> tuple[str, ...]:
    selected = set(selected_slots)
    if enabled:
        selected.add(slot)
    else:
        selected.discard(slot)
    return tuple(choice for choice in ordered_choices if choice in selected)


def _slot_display_label(slot: str) -> str:
    if slot == TRADE_LOCAL_ACCOUNT_SLOT:
        return "Local account slot (legacy)"
    return slot


def _draw_rule_editor(
    imgui: Any,
    host: TradingUIHost,
    rule: TradeRule,
    index: int,
    bindings: list[TradeParticipantBinding],
) -> TradeRule:
    enabled = bool(
        imgui.checkbox(
            f"Enabled##mr_trade_rule_enabled_{index}",
            bool(rule.enabled),
        )
    )
    name = imgui.input_text(
        f"Rule name##mr_trade_rule_name_{index}",
        rule.name,
    )
    sender_slots = _selected_rule_slots(rule.sender_slot, rule.sender_slots)
    receiver_slots = _selected_rule_slots(
        rule.receiver_slot,
        rule.receiver_slots,
    )
    sender_choices = _slot_checkbox_choices(bindings, sender_slots)
    receiver_choices = _slot_checkbox_choices(bindings, receiver_slots)

    imgui.text_wrapped("Senders (ordered pair expansion follows this stable slot order)")
    for slot in sender_choices:
        selected = slot in sender_slots
        toggled = bool(
            imgui.checkbox(
                f"{_slot_display_label(slot)}##mr_trade_rule_sender_{index}_{slot}",
                selected,
            )
        )
        if toggled != selected:
            sender_slots = _toggle_slot(
                sender_choices,
                sender_slots,
                slot,
                toggled,
            )
    imgui.text_wrapped("Receivers (each selected receiver gets the configured quantity and gold)")
    for slot in receiver_choices:
        selected = slot in receiver_slots
        toggled = bool(
            imgui.checkbox(
                f"{_slot_display_label(slot)}##mr_trade_rule_receiver_{index}_{slot}",
                selected,
            )
        )
        if toggled != selected:
            receiver_slots = _toggle_slot(
                receiver_choices,
                receiver_slots,
                slot,
                toggled,
            )
    sender_slot = sender_slots[0] if sender_slots else ""
    receiver_slot = receiver_slots[0] if receiver_slots else ""

    gold_direction = normalize_trade_gold_direction(rule.gold_direction)
    gold_direction_index = TRADE_GOLD_DIRECTIONS.index(gold_direction) if gold_direction in TRADE_GOLD_DIRECTIONS else 0
    gold_direction_labels = [TRADE_GOLD_DIRECTION_LABELS[direction] for direction in TRADE_GOLD_DIRECTIONS]
    selected_gold_direction = int(
        imgui.combo(
            f"Gold direction##mr_trade_rule_gold_direction_{index}",
            gold_direction_index,
            gold_direction_labels,
        )
    )
    gold_direction = TRADE_GOLD_DIRECTIONS[max(0, min(selected_gold_direction, len(TRADE_GOLD_DIRECTIONS) - 1))]
    gold_text = imgui.input_text(
        f"Gold amount per receiver##mr_trade_rule_gold_{index}",
        str(max(0, int(rule.gold_amount))),
    )
    gold_amount = max(
        0,
        min(TRADE_MAX_CARRIED_GOLD, _safe_int(str(gold_text or ""), 0)),
    )
    updated_items: list[TradeItemRule] = []
    for item_index, item in enumerate(rule.items):
        imgui.separator()
        model_id = int(item.model_id)
        imgui.text_wrapped(f"Catalog item: {host.get_trading_model_label(model_id)}")
        mode_labels = [TRADE_MODE_LABELS[mode] for mode in TRADE_MODES]
        mode_index = TRADE_MODES.index(item.mode) if item.mode in TRADE_MODES else 2
        selected_mode = int(
            imgui.combo(
                f"Mode##mr_trade_item_mode_{index}_{item_index}",
                mode_index,
                mode_labels,
            )
        )
        mode = TRADE_MODES[max(0, min(selected_mode, len(TRADE_MODES) - 1))]
        quantity = item.quantity
        if mode != TRADE_MODE_ALL:
            quantity_text = imgui.input_text(
                f"Quantity##mr_trade_item_quantity_{index}_{item_index}",
                str(max(0, int(item.quantity))),
            )
            quantity = max(0, _safe_int(str(quantity_text or ""), 0))
        from_xunlai = bool(
            imgui.checkbox(
                f"Allow planned regular Xunlai withdrawal##mr_trade_item_xunlai_{index}_{item_index}",
                bool(item.from_xunlai),
            )
        )
        remove_item = bool(imgui.button(f"Remove Item Row##mr_trade_item_remove_{index}_{item_index}"))
        if not remove_item and model_id > 0:
            updated_items.append(
                TradeItemRule(
                    model_id=model_id,
                    mode=mode,
                    quantity=0 if mode == TRADE_MODE_ALL else quantity,
                    from_xunlai=from_xunlai,
                )
            )
    picker_rule_id = host.get_trading_item_picker_rule_id()
    if imgui.button(f"Add Item Row##mr_trade_item_add_{index}"):
        picker_rule_id = rule.rule_id
        host.set_trading_item_picker_rule_id(rule.rule_id)
        host.set_trading_item_search_text("")
    if picker_rule_id == rule.rule_id:
        imgui.separator()
        imgui.text_wrapped("Search the existing Merchant Rules catalog, then select an item.")
        search_text = imgui.input_text(
            f"Catalog search##mr_trade_item_catalog_search_{index}",
            host.get_trading_item_search_text(),
        )
        normalized_search = str(search_text or "").strip()
        if normalized_search != host.get_trading_item_search_text():
            host.set_trading_item_search_text(normalized_search)
        existing_model_ids = {int(item.model_id) for item in updated_items}
        if normalized_search:
            results = host.search_trading_catalog(normalized_search, 40)
            if not results:
                imgui.text_wrapped("No matching items were found in the local catalog.")
            for model_id, label in results:
                if model_id in existing_model_ids:
                    continue
                if imgui.selectable(
                    f"{label}##mr_trade_item_catalog_result_{index}_{model_id}",
                    False,
                ):
                    updated_items.append(
                        TradeItemRule(
                            model_id=int(model_id),
                            mode=TRADE_MODE_SEND_QUANTITY,
                            quantity=1,
                            from_xunlai=False,
                        )
                    )
                    host.set_trading_item_picker_rule_id("")
                    host.set_trading_item_search_text("")
                    break
        else:
            imgui.text_wrapped("Type an item name to search.")
        if imgui.button(f"Close Item Search##mr_trade_item_catalog_close_{index}"):
            host.set_trading_item_picker_rule_id("")
            host.set_trading_item_search_text("")
    return TradeRule(
        rule_id=rule.rule_id,
        name=str(name or "").strip()[:80],
        enabled=enabled,
        sender_slot=sender_slot,
        receiver_slot=receiver_slot,
        items=tuple(updated_items),
        gold_amount=gold_amount,
        gold_direction=gold_direction,
        sender_slots=sender_slots,
        receiver_slots=receiver_slots,
    )


def draw_trading_workspace(host: TradingUIHost) -> None:
    """Draw the top-level Trading workspace using the owning widget's state."""

    imgui: Any = __import__("PyImGui")
    imgui.text_wrapped("Trading is disabled by default. Rules use logical participant slots and exact live identities.")
    for status_line in host.get_trading_ui_status_lines():
        if status_line:
            imgui.text_wrapped(status_line)
    imgui.separator()
    imgui.separator_text("Central Run Permissions")
    _draw_trust_editor(imgui, host)
    imgui.separator()
    imgui.separator_text("Participant Bindings")
    bindings = host.get_trading_bindings()
    _draw_binding_editor(imgui, host, bindings)
    bindings = host.get_trading_bindings()

    imgui.separator()
    imgui.separator_text("Trading Rules")
    rules = host.get_trading_rules()
    updated_rules: list[TradeRule] = []
    rules_changed = False
    move_down_index = -1
    for index, rule in enumerate(rules):
        imgui.separator()
        updated = _draw_rule_editor(imgui, host, rule, index, bindings)
        if updated != rule:
            rules_changed = True
        updated_rules.append(updated)
        if imgui.button(f"Move Rule Up##mr_trade_rule_up_{index}") and index > 0:
            updated_rules[-2], updated_rules[-1] = updated_rules[-1], updated_rules[-2]
            rules_changed = True
        imgui.same_line(0, 8)
        if imgui.button(f"Move Rule Down##mr_trade_rule_down_{index}") and index < len(rules) - 1:
            move_down_index = index
        imgui.same_line(0, 8)
        if imgui.button(f"Remove Rule##mr_trade_rule_remove_{index}"):
            updated_rules.pop()
            rules_changed = True
    if 0 <= move_down_index < len(updated_rules) - 1:
        updated_rules[move_down_index], updated_rules[move_down_index + 1] = (
            updated_rules[move_down_index + 1],
            updated_rules[move_down_index],
        )
        rules_changed = True
    if imgui.button("Add Trading Rule##mr_trade_rule_add"):
        updated_rules.append(
            TradeRule(
                rule_id=_next_rule_id(rules),
                enabled=False,
                sender_slot="",
                receiver_slot="",
                sender_slots=(),
                receiver_slots=(),
            )
        )
        rules_changed = True
    if rules_changed:
        host.set_trading_rules(updated_rules)

    imgui.separator()
    if host.has_trading_unresolved_marker():
        imgui.separator_text("Reconcile Unresolved Trade")
        imgui.text_wrapped(
            "Trading is quarantined. Check both accounts in the game before clearing this marker. "
            "Clearing does not retry the trade."
        )
        if not host.is_trading_reconciliation_armed():
            if imgui.button("I reviewed both accounts##merchant_rules_trading_reconcile_arm"):
                host.arm_trading_reconciliation()
        else:
            if imgui.button("Confirm Clear Unresolved Marker##merchant_rules_trading_reconcile_confirm"):
                host.confirm_trading_reconciliation()
            imgui.same_line(0, 8)
            if imgui.button("Cancel##merchant_rules_trading_reconcile_cancel"):
                host.cancel_trading_reconciliation()
        imgui.separator()
    imgui.separator_text("Trading Preview")
    preview_lines = host.get_trading_ui_preview_lines()
    if not preview_lines:
        imgui.text_wrapped("No trading preview is available for the current rules and participants.")
    else:
        for line in preview_lines:
            imgui.text_wrapped(line)
    imgui.separator()
    busy = host.is_trading_ui_busy()
    if imgui.button("Run Trading Now##merchant_rules_trading_run_now") and not busy:
        host.run_trading_now_from_ui()
    if busy:
        imgui.same_line(0, 8)
        if imgui.button("Cancel Trading##merchant_rules_trading_cancel"):
            host.cancel_trading_now_from_ui()
        imgui.same_line(0, 8)
        imgui.text_wrapped("Trading is running or cancelling.")
