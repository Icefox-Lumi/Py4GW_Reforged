"""Own one Merchant Rules leader's request state across UI, frame and message callbacks."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


@dataclass
class MultiboxAccountStatus:
    """Track one follower's request lifecycle, summary counts, and terminal success state."""

    email: str
    display_name: str = ""
    state: str = "idle"
    status_label: str = ""
    summary: str = ""
    detail: str = ""
    primary_count: int = 0
    secondary_count: int = 0
    success: bool = False


class _StatusUpdate(Protocol):
    def __call__(
        self,
        account_email: str,
        *,
        state: str,
        status_label: str = "",
        summary: str = "",
        detail: str = "",
        primary_count: int = 0,
        secondary_count: int = 0,
        success: bool = False,
    ) -> None: ...


class _Send(Protocol):
    def __call__(
        self,
        receiver_email: str,
        opcode: int,
        request_id: str,
        status_label: str,
        extra2: str = "",
        extra3: str = "",
    ) -> bool: ...


@dataclass(frozen=True)
class BatchBindings:
    get_normalize_email: Callable[[], Callable[[object], str]]
    get_status_type: Callable[[], type[MultiboxAccountStatus]]
    get_display_name: Callable[[], Callable[[str], str]]
    read_generation: Callable[[], int]
    wall_time: Callable[[], float]
    get_active_email_map: Callable[[], Callable[[], dict[str, str]]]
    include_protected: Callable[[], bool]
    instant_destroy: Callable[[], bool]
    get_debug: Callable[[], Callable[[str], None]]
    get_build_profile: Callable[[], Callable[[], dict[str, object]]]
    get_write_profile: Callable[[], Callable[[str, dict[str, object]], str]]
    get_send: Callable[[], _Send]
    reload_opcode: Callable[[], int]
    preview_opcode: Callable[[], int]
    execute_result_opcode: Callable[[], int]
    execute_opcode: Callable[[], int]
    status_opcode: Callable[[], int]
    error_opcode: Callable[[], int]
    single_or_preview_timeout: Callable[[], int]
    execute_map_timeout: Callable[[], int]
    get_next_request_id: Callable[[], Callable[[str], str]]
    get_clear: Callable[[], Callable[[], None]]
    get_set_status: Callable[[], _StatusUpdate]


class MultiboxBatchSession:
    """The widget supplies each initial field at its original initialization point."""

    statuses: dict[str, MultiboxAccountStatus]
    active_request_id: str
    active_action: str
    active_profile_generation: int | None
    pending_accounts: list[str]
    running_email: str
    running_started_at_ms: int
    running_accounts: dict[str, int]
    request_counter: int

    def __init__(self, bindings: BatchBindings) -> None:
        self._bindings = bindings

    def is_running(self) -> bool:
        return bool(self.running_accounts)

    def next_request_id(self, action: str) -> str:
        self.request_counter += 1
        return f"{str(action or 'merchant').strip()}_{int(self._bindings.wall_time() * 1000)}_{self.request_counter}"

    def set_status(
        self,
        email: str,
        *,
        state: str,
        status_label: str = "",
        summary: str = "",
        detail: str = "",
        primary_count: int = 0,
        secondary_count: int = 0,
        success: bool = False,
    ) -> None:
        normalized_email = self._bindings.get_normalize_email()(email)
        if not normalized_email:
            return
        status = self.statuses.get(normalized_email)
        if status is None:
            status = self._bindings.get_status_type()(
                email=normalized_email,
                display_name=self._bindings.get_display_name()(normalized_email),
            )
            self.statuses[normalized_email] = status
        else:
            status.display_name = self._bindings.get_display_name()(normalized_email) or status.display_name
        status.state = str(state or "idle")
        status.status_label = str(status_label or "").strip()
        status.summary = str(summary or "").strip()
        status.detail = str(detail or "").strip()
        status.primary_count = max(0, int(primary_count))
        status.secondary_count = max(0, int(secondary_count))
        status.success = bool(success)

    def clear_runtime(self) -> None:
        self.pending_accounts = []
        self.running_email = ""
        self.running_started_at_ms = 0
        self.running_accounts = {}

    def start_sync(self, selected_emails: list[str]) -> None:
        self.active_action = "sync"
        self.active_request_id = self._bindings.get_next_request_id()("sync")
        self.active_profile_generation = int(self._bindings.read_generation())
        self._bindings.get_clear()()
        payload = self._bindings.get_build_profile()()
        for account_email in selected_emails:
            self._bindings.get_set_status()(
                account_email,
                state="running",
                status_label="Syncing",
                summary="Writing leader live config to follower config.",
            )
            try:
                self._bindings.get_write_profile()(
                    account_email,
                    payload,
                )
                send_succeeded = self._bindings.get_send()(
                    account_email,
                    self._bindings.reload_opcode(),
                    self.active_request_id,
                    "Sync",
                )
                if send_succeeded:
                    self._bindings.get_set_status()(
                        account_email,
                        state="synced",
                        status_label="Synced",
                        summary="Live config written and reload requested.",
                        success=True,
                    )
                else:
                    self._bindings.get_set_status()(
                        account_email,
                        state="error",
                        status_label="Reload Not Queued",
                        summary="Live config was written, but the follower reload request was not queued.",
                        detail="Shared-memory send failed before enqueue.",
                        success=False,
                    )
            except Exception as exc:
                self._bindings.get_set_status()(
                    account_email,
                    state="error",
                    status_label="Sync Failed",
                    summary="Could not sync Merchant Rules live config.",
                    detail=str(exc),
                    success=False,
                )

    def start_batch(self, action: str, opcode: int, selected_emails: list[str]) -> None:
        self.active_action = str(action or "").strip() or "preview"
        self.active_request_id = self._bindings.get_next_request_id()(self.active_action)
        self.active_profile_generation = int(self._bindings.read_generation())
        self._bindings.get_clear()()
        include_protected_flag = "1" if self._bindings.include_protected() else "0"
        instant_destroy_flag = "1" if self._bindings.instant_destroy() else "0"
        if opcode == self._bindings.preview_opcode():
            active_email_map = self._bindings.get_active_email_map()()
            started_at_ms = int(self._bindings.wall_time() * 1000)
            for account_email in selected_emails:
                normalized_email = self._bindings.get_normalize_email()(account_email)
                target_email = active_email_map.get(normalized_email, "")
                if not target_email:
                    self._bindings.get_set_status()(
                        account_email,
                        state="error",
                        status_label="Unavailable",
                        summary="Selected account is no longer active.",
                        success=False,
                    )
                    continue
                send_succeeded = self._bindings.get_send()(
                    target_email,
                    self._bindings.preview_opcode(),
                    self.active_request_id,
                    "Preview",
                    include_protected_flag,
                    instant_destroy_flag,
                )
                if not send_succeeded:
                    self._bindings.get_set_status()(
                        account_email,
                        state="error",
                        status_label="Request Not Queued",
                        summary="Remote preview request was not queued.",
                        detail="Shared-memory send failed before enqueue.",
                        success=False,
                    )
                    continue
                self.running_accounts[normalized_email] = started_at_ms
                self._bindings.get_set_status()(
                    account_email,
                    state="running",
                    status_label="Running",
                    summary="Remote preview in progress.",
                    success=False,
                )
            return

        active_email_map = self._bindings.get_active_email_map()()
        started_at_ms = int(self._bindings.wall_time() * 1000)
        for account_email in selected_emails:
            normalized_email = self._bindings.get_normalize_email()(account_email)
            target_email = active_email_map.get(normalized_email, "")
            if not target_email:
                self._bindings.get_set_status()(
                    account_email,
                    state="error",
                    status_label="Unavailable",
                    summary="Selected account is no longer active.",
                    success=False,
                )
                continue
            send_succeeded = self._bindings.get_send()(
                target_email,
                self._bindings.execute_opcode(),
                self.active_request_id,
                "Execute",
                include_protected_flag,
                instant_destroy_flag,
            )
            if not send_succeeded:
                self._bindings.get_set_status()(
                    account_email,
                    state="error",
                    status_label="Request Not Queued",
                    summary="Remote execute request was not queued.",
                    detail="Shared-memory send failed before enqueue.",
                    success=False,
                )
                continue
            self.running_accounts[normalized_email] = started_at_ms
            self._bindings.get_set_status()(
                account_email,
                state="pending",
                status_label="Queued",
                summary="Remote execute request queued.",
                success=False,
            )

    def advance(self) -> None:
        if self.active_action not in ("preview", "execute"):
            return
        if self.active_profile_generation is not None and int(self.active_profile_generation) != int(
            self._bindings.read_generation()
        ):
            self._bindings.get_debug()(
                "Discarded stale Merchant Rules multibox batch after a profile generation change."
            )
            self._bindings.get_clear()()
            return
        current_time_ms = int(self._bindings.wall_time() * 1000)
        if self.active_action == "execute" and self.running_email:
            elapsed_ms = max(0, current_time_ms - int(self.running_started_at_ms))
            if elapsed_ms >= self._bindings.single_or_preview_timeout():
                timed_out_email = self.running_email
                normalized_timeout_email = self._bindings.get_normalize_email()(timed_out_email)
                self.running_email = ""
                self.running_started_at_ms = 0
                self.running_accounts.pop(normalized_timeout_email, None)
                self._bindings.get_debug()(
                    f"Merchant Rules multibox timeout: action=execute follower={normalized_timeout_email} "
                    f"request_id={self.active_request_id}"
                )
                self._bindings.get_set_status()(
                    timed_out_email,
                    state="error",
                    status_label="Timed Out",
                    summary="No response received from follower.",
                    detail="The follower did not answer the Merchant Rules request in time.",
                    success=False,
                )

        timeout_ms = (
            self._bindings.execute_map_timeout()
            if self.active_action == "execute"
            else self._bindings.single_or_preview_timeout()
        )
        for normalized_email, last_update_at_ms in list(self.running_accounts.items()):
            elapsed_ms = max(0, current_time_ms - int(last_update_at_ms))
            if elapsed_ms < timeout_ms:
                continue
            self.running_accounts.pop(normalized_email, None)
            self._bindings.get_debug()(
                f"Merchant Rules multibox timeout: action={self.active_action} follower={normalized_email} "
                f"request_id={self.active_request_id}"
            )
            detail = (
                "The follower did not report execute progress or completion in time."
                if self.active_action == "execute"
                else "The follower did not answer the Merchant Rules preview request in time."
            )
            self._bindings.get_set_status()(
                normalized_email,
                state="error",
                status_label="Timed Out",
                summary="No response received from follower.",
                detail=detail,
                success=False,
            )

        if self.active_action == "execute" and not self.running_email and self.pending_accounts:
            active_email_map = self._bindings.get_active_email_map()()
            include_protected_flag = "1" if self._bindings.include_protected() else "0"
            instant_destroy_flag = "1" if self._bindings.instant_destroy() else "0"
            pending_accounts = list(self.pending_accounts)
            self.pending_accounts = []
            for index, account_email in enumerate(pending_accounts):
                normalized_email = self._bindings.get_normalize_email()(account_email)
                target_email = active_email_map.get(normalized_email, "")
                if not target_email:
                    self._bindings.get_set_status()(
                        account_email,
                        state="error",
                        status_label="Unavailable",
                        summary="Selected account is no longer active.",
                        success=False,
                    )
                    continue
                send_succeeded = self._bindings.get_send()(
                    target_email,
                    self._bindings.execute_opcode(),
                    self.active_request_id,
                    "Execute",
                    include_protected_flag,
                    instant_destroy_flag,
                )
                if not send_succeeded:
                    self._bindings.get_set_status()(
                        account_email,
                        state="error",
                        status_label="Request Not Queued",
                        summary="Remote execute request was not queued.",
                        detail="Shared-memory send failed before enqueue.",
                        success=False,
                    )
                    continue
                self.running_email = normalized_email
                self.running_started_at_ms = current_time_ms
                self.running_accounts[normalized_email] = current_time_ms
                self._bindings.get_set_status()(
                    account_email,
                    state="running",
                    status_label="Running",
                    summary="Remote execute in progress.",
                    success=False,
                )
                self.pending_accounts = pending_accounts[index + 1 :]
                break

    def handle_result(
        self,
        sender_email: str,
        *,
        request_id: str,
        opcode: int,
        primary_count: int,
        secondary_count: int,
        success_flag: bool,
        status_label: str,
        summary: str,
        detail: str,
    ) -> bool:
        normalized_email = self._bindings.get_normalize_email()(sender_email)
        if not normalized_email:
            return False
        if request_id and self.active_request_id and request_id != self.active_request_id:
            self._bindings.get_debug()(
                f"Ignored Merchant Rules multibox result from {normalized_email}: "
                f"request_id={request_id} current={self.active_request_id}"
            )
            return False
        if self.active_profile_generation is not None and int(self.active_profile_generation) != int(
            self._bindings.read_generation()
        ):
            self._bindings.get_debug()(
                f"Ignored stale Merchant Rules multibox result from {normalized_email}: "
                f"request_id={request_id} generation={self.active_profile_generation} "
                f"current_generation={self._bindings.read_generation()}"
            )
            return False

        current_time_ms = int(self._bindings.wall_time() * 1000)
        if opcode == self._bindings.status_opcode():
            status_key = str(status_label or "").strip().lower()
            state = "running"
            if status_key == "waiting":
                state = "waiting"
            elif status_key == "starting":
                state = "starting"
            self.running_accounts[normalized_email] = current_time_ms
            self._bindings.get_set_status()(
                normalized_email,
                state=state,
                status_label=status_label or "Running",
                summary=summary,
                detail=detail,
                primary_count=primary_count,
                secondary_count=secondary_count,
                success=False,
            )
            self._bindings.get_debug()(
                f"Accepted Merchant Rules multibox status from {normalized_email}: opcode={int(opcode)} "
                f"request_id={request_id} status={status_label}"
            )
            return True

        state = "preview_result"
        if opcode == self._bindings.execute_result_opcode():
            state = "execute_result"
        elif opcode == self._bindings.error_opcode():
            state = "error"

        self._bindings.get_set_status()(
            normalized_email,
            state=state,
            status_label=status_label or ("Error" if state == "error" else "Done"),
            summary=summary,
            detail=detail,
            primary_count=primary_count,
            secondary_count=secondary_count,
            success=bool(success_flag) and state != "error",
        )
        self._bindings.get_debug()(
            f"Accepted Merchant Rules multibox result from {normalized_email}: opcode={int(opcode)} "
            f"request_id={request_id} status={status_label} success={bool(success_flag)}"
        )
        if normalized_email == self._bindings.get_normalize_email()(self.running_email):
            self.running_email = ""
            self.running_started_at_ms = 0
        self.running_accounts.pop(normalized_email, None)
        return True
