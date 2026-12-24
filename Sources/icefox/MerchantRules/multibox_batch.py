"""Own one Merchant Rules leader's request state across UI, frame and message callbacks."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from typing import Protocol

EXECUTION_MODE_ALL_AT_ONCE = "all_at_once"
EXECUTION_MODE_STAGGERED = "staggered"
DEFAULT_EXECUTION_MODE = EXECUTION_MODE_ALL_AT_ONCE
EXECUTION_MODES: tuple[str, ...] = (
    EXECUTION_MODE_ALL_AT_ONCE,
    EXECUTION_MODE_STAGGERED,
)
MULTIBOX_ACTION_PREVIEW = "preview"
MULTIBOX_ACTION_EXECUTE = "execute"
MULTIBOX_ACTION_EXECUTE_HERE = "execute_here"
MULTIBOX_ACTION_RUN_DEPOSITS = "run_deposits"
MULTIBOX_EXECUTION_ACTIONS = frozenset(
    (
        MULTIBOX_ACTION_EXECUTE,
        MULTIBOX_ACTION_EXECUTE_HERE,
        MULTIBOX_ACTION_RUN_DEPOSITS,
    )
)
MULTIBOX_BATCH_ACTIONS = frozenset(
    (
        MULTIBOX_ACTION_PREVIEW,
        MULTIBOX_ACTION_EXECUTE,
        MULTIBOX_ACTION_EXECUTE_HERE,
        MULTIBOX_ACTION_RUN_DEPOSITS,
    )
)
MIN_STAGGER_DELAY_MS = 1000
MAX_STAGGER_DELAY_MS = 3000
RESULT_QUERY_PUBLISHED = "published"
RESULT_QUERY_RUNNING_CONFLICT = "running_conflict"
RESULT_QUERY_SEND_FAILED = "send_failed"
ResultQueryOutcome = Literal["published", "running_conflict", "send_failed"]
MULTIBOX_RESULT_QUERY_INTERVAL_MS = 3000
MULTIBOX_RESULT_QUERY_OUTSTANDING_MS = 1000
MULTIBOX_RESULT_QUERY_INITIAL_FRACTION = 0.10
MULTIBOX_RESULT_QUERY_MIN_INITIAL_DELAY_MS = 1000
MULTIBOX_RESULT_PREVIEW_RETENTION_MS = 45000
MULTIBOX_RESULT_EXECUTION_RETENTION_MS = 180000
MULTIBOX_RETAINED_RESULT_CAPACITY = 64


def normalize_execution_mode(raw_value: object) -> str:
    mode = str(raw_value or "").strip().lower()
    if mode == EXECUTION_MODE_STAGGERED:
        return EXECUTION_MODE_STAGGERED
    return EXECUTION_MODE_ALL_AT_ONCE


def normalize_batch_action(raw_value: object) -> str:
    action = str(raw_value or "").strip().lower()
    if action in MULTIBOX_BATCH_ACTIONS:
        return action
    return ""


def is_execution_action(raw_value: object) -> bool:
    return str(raw_value or "").strip().lower() in MULTIBOX_EXECUTION_ACTIONS


def uses_selected_execution_mode(raw_value: object) -> bool:
    return str(raw_value or "").strip().lower() in (
        MULTIBOX_ACTION_EXECUTE,
        MULTIBOX_ACTION_EXECUTE_HERE,
    )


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


@dataclass(frozen=True)
class MultiboxRetainedResult:
    """Immutable transport-ready terminal result retained for query replay."""

    leader_email: str
    request_id: str
    action_opcode: int
    result_opcode: int
    primary_count: int
    secondary_count: int
    success_flag: bool
    status_label: str
    summary: str
    detail: str
    expires_at_monotonic_ms: int


@dataclass(frozen=True)
class MultiboxOutstandingResultQuery:
    """The single global leader recovery query awaiting a response."""

    normalized_email: str
    query_id: str
    request_id: str
    action_opcode: int
    expires_at_ms: int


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


class _SendResultQuery(Protocol):
    def __call__(
        self,
        receiver_email: str,
        query_id: str,
        request_id: str,
        action_opcode: int,
    ) -> ResultQueryOutcome: ...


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
    get_shuffle_accounts: Callable[[], Callable[[list[str]], list[str]]]
    get_dispatch_delay_ms: Callable[[], Callable[[], int]]
    preview_result_opcode: Callable[[], int] = lambda: 101
    execute_here_opcode: Callable[[], int] = lambda: 4
    run_deposits_opcode: Callable[[], int] = lambda: 5
    query_opcode: Callable[[], int] = lambda: 6
    get_send_result_query: Callable[[], _SendResultQuery | None] = lambda: None


class MultiboxBatchSession:
    """The widget supplies each initial field at its original initialization point."""

    statuses: dict[str, MultiboxAccountStatus]
    active_request_id: str
    active_action: str
    active_command_opcode: int
    active_profile_generation: int | None
    active_execution_mode: str
    next_dispatch_at_ms: int
    pending_accounts: list[str]
    running_email: str
    running_started_at_ms: int
    running_accounts: dict[str, int]
    request_counter: int
    result_query_outstanding: MultiboxOutstandingResultQuery | None
    result_query_last_email: str
    result_query_next_at_ms: int
    result_query_sequence: int

    def __init__(self, bindings: BatchBindings) -> None:
        self._bindings = bindings

    def is_running(self) -> bool:
        return bool(self.running_accounts or self.pending_accounts or self.next_dispatch_at_ms > 0)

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
        self.active_command_opcode = 0
        self.active_execution_mode = DEFAULT_EXECUTION_MODE
        self.next_dispatch_at_ms = 0
        self.result_query_outstanding = None
        self.result_query_last_email = ""
        self.result_query_next_at_ms = 0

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

    def start_batch(
        self,
        action: str,
        opcode: int,
        selected_emails: list[str],
        *,
        execution_mode: str = DEFAULT_EXECUTION_MODE,
    ) -> None:
        normalized_action = normalize_batch_action(action)
        if not normalized_action:
            return
        self.active_action = normalized_action
        self.active_request_id = self._bindings.get_next_request_id()(self.active_action)
        self.active_profile_generation = int(self._bindings.read_generation())
        self._bindings.get_clear()()
        self.active_command_opcode = int(opcode)
        self.active_execution_mode = (
            normalize_execution_mode(execution_mode)
            if uses_selected_execution_mode(self.active_action)
            else DEFAULT_EXECUTION_MODE
        )
        include_protected_flag = "1" if self._bindings.include_protected() else "0"
        instant_destroy_flag = "1" if self._bindings.instant_destroy() else "0"
        if self.active_action == MULTIBOX_ACTION_PREVIEW:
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
                    self.active_command_opcode,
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
        execution_label = {
            MULTIBOX_ACTION_EXECUTE: "Execute",
            MULTIBOX_ACTION_EXECUTE_HERE: "Execute Here",
            MULTIBOX_ACTION_RUN_DEPOSITS: "Run Deposits Now",
        }.get(self.active_action, "Execute")
        execution_phrase = {
            MULTIBOX_ACTION_EXECUTE: "execute",
            MULTIBOX_ACTION_EXECUTE_HERE: "Execute Here",
            MULTIBOX_ACTION_RUN_DEPOSITS: "Run Deposits Now",
        }.get(self.active_action, "execute")
        sends_destroy_flags = self.active_action in (
            MULTIBOX_ACTION_EXECUTE,
            MULTIBOX_ACTION_EXECUTE_HERE,
        )
        execution_include_protected_flag = include_protected_flag if sends_destroy_flags else ""
        execution_instant_destroy_flag = instant_destroy_flag if sends_destroy_flags else ""
        if self.active_execution_mode == EXECUTION_MODE_STAGGERED:
            ordered_accounts = list(self._bindings.get_shuffle_accounts()(list(selected_emails)))
            self.pending_accounts = ordered_accounts
            for account_email in ordered_accounts:
                self._bindings.get_set_status()(
                    account_email,
                    state="waiting",
                    status_label="Waiting",
                    summary="Waiting for staggered dispatch.",
                    success=False,
                )
            self._dispatch_next_staggered_account(started_at_ms, self.active_command_opcode)
            return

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
                self.active_command_opcode,
                self.active_request_id,
                execution_label,
                execution_include_protected_flag,
                execution_instant_destroy_flag,
            )
            if not send_succeeded:
                self._bindings.get_set_status()(
                    account_email,
                    state="error",
                    status_label="Request Not Queued",
                    summary=f"Remote {execution_phrase} request was not queued.",
                    detail="Shared-memory send failed before enqueue.",
                    success=False,
                )
                continue
            self.running_accounts[normalized_email] = started_at_ms
            self._bindings.get_set_status()(
                account_email,
                state="pending",
                status_label="Queued",
                summary=f"Remote {execution_phrase} request queued.",
                success=False,
            )

    def _dispatch_next_staggered_account(self, current_time_ms: int, opcode: int) -> bool:
        self.next_dispatch_at_ms = 0
        if not self.pending_accounts:
            return False
        active_email_map = self._bindings.get_active_email_map()()
        include_protected_flag = "1" if self._bindings.include_protected() else "0"
        instant_destroy_flag = "1" if self._bindings.instant_destroy() else "0"
        execution_label = {
            MULTIBOX_ACTION_EXECUTE: "Execute",
            MULTIBOX_ACTION_EXECUTE_HERE: "Execute Here",
            MULTIBOX_ACTION_RUN_DEPOSITS: "Run Deposits Now",
        }.get(self.active_action, "Execute")
        execution_phrase = {
            MULTIBOX_ACTION_EXECUTE: "execute",
            MULTIBOX_ACTION_EXECUTE_HERE: "Execute Here",
            MULTIBOX_ACTION_RUN_DEPOSITS: "Run Deposits Now",
        }.get(self.active_action, "execute")
        sends_destroy_flags = self.active_action in (
            MULTIBOX_ACTION_EXECUTE,
            MULTIBOX_ACTION_EXECUTE_HERE,
        )
        execution_include_protected_flag = include_protected_flag if sends_destroy_flags else ""
        execution_instant_destroy_flag = instant_destroy_flag if sends_destroy_flags else ""
        while self.pending_accounts:
            account_email = self.pending_accounts.pop(0)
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
                int(opcode),
                self.active_request_id,
                execution_label,
                execution_include_protected_flag,
                execution_instant_destroy_flag,
            )
            if not send_succeeded:
                self._bindings.get_set_status()(
                    account_email,
                    state="error",
                    status_label="Request Not Queued",
                    summary=f"Remote {execution_phrase} request was not queued.",
                    detail="Shared-memory send failed before enqueue.",
                    success=False,
                )
                continue
            self.running_accounts[normalized_email] = current_time_ms
            self._bindings.get_set_status()(
                account_email,
                state="running",
                status_label="Running",
                summary=f"Remote {execution_phrase} in progress.",
                success=False,
            )
            if self.pending_accounts:
                raw_delay_ms = int(self._bindings.get_dispatch_delay_ms()())
                delay_ms = max(
                    MIN_STAGGER_DELAY_MS,
                    min(MAX_STAGGER_DELAY_MS, raw_delay_ms),
                )
                self.next_dispatch_at_ms = current_time_ms + delay_ms
            return True
        return False

    def _expected_active_action_opcode(self) -> int:
        action = normalize_batch_action(self.active_action)
        if action == MULTIBOX_ACTION_PREVIEW:
            return int(self._bindings.preview_opcode())
        if action == MULTIBOX_ACTION_EXECUTE:
            return int(self._bindings.execute_opcode())
        if action == MULTIBOX_ACTION_EXECUTE_HERE:
            return int(self._bindings.execute_here_opcode())
        if action == MULTIBOX_ACTION_RUN_DEPOSITS:
            return int(self._bindings.run_deposits_opcode())
        return 0

    def _active_command_opcode(self) -> int:
        expected = self._expected_active_action_opcode()
        if expected <= 0:
            return 0
        configured = int(getattr(self, "active_command_opcode", 0) or 0)
        if configured > 0 and configured != expected:
            return 0
        return configured if configured > 0 else expected

    def _result_opcode_matches_active_action(self, opcode: int) -> bool:
        if self._active_command_opcode() <= 0:
            return False
        action = normalize_batch_action(self.active_action)
        status_opcode = int(self._bindings.status_opcode())
        error_opcode = int(self._bindings.error_opcode())
        if action == MULTIBOX_ACTION_PREVIEW:
            return int(opcode) in (int(self._bindings.preview_result_opcode()), error_opcode)
        return int(opcode) in (
            status_opcode,
            int(self._bindings.execute_result_opcode()),
            error_opcode,
        )

    def _clear_result_query_account(self, normalized_email: str) -> None:
        outstanding = self.result_query_outstanding
        if outstanding is not None and outstanding.normalized_email == normalized_email:
            self.result_query_outstanding = None

    def _result_query_eligible(self, normalized_email: str, current_time_ms: int, timeout_ms: int) -> bool:
        timeout_value_ms = max(0, int(timeout_ms))
        if timeout_value_ms <= 0:
            return False
        started_at_ms = int(self.running_accounts[normalized_email])
        initial_delay_ms = min(
            timeout_value_ms,
            max(
                MULTIBOX_RESULT_QUERY_MIN_INITIAL_DELAY_MS,
                int(round(timeout_value_ms * MULTIBOX_RESULT_QUERY_INITIAL_FRACTION)),
            ),
        )
        return current_time_ms >= started_at_ms + initial_delay_ms

    def _select_result_query_account(self, current_time_ms: int, timeout_ms: int) -> str:
        emails = list(self.running_accounts.keys())
        if not emails:
            return ""
        start = 0
        last_email = str(getattr(self, "result_query_last_email", "") or "")
        if last_email in emails:
            start = (emails.index(last_email) + 1) % len(emails)
        ordered = emails[start:] + emails[:start]
        for normalized_email in ordered:
            if self._result_query_eligible(normalized_email, current_time_ms, timeout_ms):
                return normalized_email
        return ""

    def _advance_result_query(self, current_time_ms: int, timeout_ms: int) -> None:
        if not self.running_accounts:
            self.result_query_outstanding = None
            return

        outstanding = self.result_query_outstanding
        if outstanding is not None:
            if (
                outstanding.request_id != self.active_request_id
                or outstanding.normalized_email not in self.running_accounts
            ):
                self.result_query_outstanding = None
            elif current_time_ms < int(outstanding.expires_at_ms):
                return
            else:
                self.result_query_outstanding = None

        if current_time_ms < int(self.result_query_next_at_ms):
            return

        normalized_email = self._select_result_query_account(current_time_ms, timeout_ms)
        if not normalized_email:
            return
        action_opcode = self._active_command_opcode()
        query_opcode = int(self._bindings.query_opcode())
        if action_opcode <= 0 or query_opcode <= 0:
            return

        receiver_email = ""
        try:
            active_email_map = self._bindings.get_active_email_map()()
            receiver_email = str(active_email_map.get(normalized_email, "") or "").strip()
        except Exception:
            receiver_email = ""

        query_id = ""
        send_result_query = self._bindings.get_send_result_query()
        if receiver_email and callable(send_result_query):
            self.result_query_sequence = max(0, int(getattr(self, "result_query_sequence", 0))) + 1
            query_id = f"q{self.result_query_sequence}_{self.active_request_id}"[:60]
            try:
                outcome_value = str(send_result_query(receiver_email, query_id, self.active_request_id, action_opcode))
            except Exception:
                outcome_value = RESULT_QUERY_SEND_FAILED
            outcome = (
                outcome_value
                if outcome_value
                in (
                    RESULT_QUERY_PUBLISHED,
                    RESULT_QUERY_RUNNING_CONFLICT,
                    RESULT_QUERY_SEND_FAILED,
                )
                else RESULT_QUERY_SEND_FAILED
            )
        else:
            outcome = RESULT_QUERY_SEND_FAILED

        self.result_query_last_email = normalized_email
        self.result_query_next_at_ms = current_time_ms + MULTIBOX_RESULT_QUERY_INTERVAL_MS
        if outcome == RESULT_QUERY_PUBLISHED:
            self.result_query_outstanding = MultiboxOutstandingResultQuery(
                normalized_email=normalized_email,
                query_id=query_id,
                request_id=self.active_request_id,
                action_opcode=action_opcode,
                expires_at_ms=current_time_ms + MULTIBOX_RESULT_QUERY_OUTSTANDING_MS,
            )
            self._bindings.get_debug()(
                f"Merchant Rules multibox result query published: follower={normalized_email} "
                f"request_id={self.active_request_id} action_opcode={action_opcode} "
                f"query_id={query_id}"
            )
        elif outcome == RESULT_QUERY_RUNNING_CONFLICT:
            self._bindings.get_debug()(
                f"Merchant Rules multibox result query deferred: follower={normalized_email} "
                f"request_id={self.active_request_id} action_opcode={action_opcode} "
                f"query_id={query_id} outcome={RESULT_QUERY_RUNNING_CONFLICT}"
            )
        else:
            self._bindings.get_debug()(
                f"Merchant Rules multibox result query failed: follower={normalized_email} "
                f"request_id={self.active_request_id} action_opcode={action_opcode}"
            )

    def advance(self) -> None:
        if self.active_action not in MULTIBOX_BATCH_ACTIONS:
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
        is_execution_batch = is_execution_action(self.active_action)
        timeout_ms = (
            self._bindings.execute_map_timeout() if is_execution_batch else self._bindings.single_or_preview_timeout()
        )
        for normalized_email, last_update_at_ms in list(self.running_accounts.items()):
            elapsed_ms = max(0, current_time_ms - int(last_update_at_ms))
            if elapsed_ms < timeout_ms:
                continue
            self.running_accounts.pop(normalized_email, None)
            self._clear_result_query_account(normalized_email)
            self._bindings.get_debug()(
                f"Merchant Rules multibox timeout: action={self.active_action} follower={normalized_email} "
                f"request_id={self.active_request_id}"
            )
            detail = (
                "The follower did not report deposit progress or completion in time."
                if self.active_action == MULTIBOX_ACTION_RUN_DEPOSITS
                else (
                    "The follower did not report execute progress or completion in time."
                    if is_execution_batch
                    else "The follower did not answer the Merchant Rules preview request in time."
                )
            )
            self._bindings.get_set_status()(
                normalized_email,
                state="error",
                status_label="Timed Out",
                summary="No response received from follower.",
                detail=detail,
                success=False,
            )

        if not is_execution_batch:
            self._advance_result_query(current_time_ms, timeout_ms)
            return
        if self.active_execution_mode != EXECUTION_MODE_STAGGERED:
            self.next_dispatch_at_ms = 0
            self._advance_result_query(current_time_ms, timeout_ms)
            return
        if not self.pending_accounts:
            self.next_dispatch_at_ms = 0
            self._advance_result_query(current_time_ms, timeout_ms)
            return
        if current_time_ms >= self.next_dispatch_at_ms:
            self._dispatch_next_staggered_account(current_time_ms, self.active_command_opcode)
        self._advance_result_query(current_time_ms, timeout_ms)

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
        incoming_request_id = str(request_id or "")
        current_time_ms = int(self._bindings.wall_time() * 1000)

        outstanding = self.result_query_outstanding
        if outstanding is not None and incoming_request_id == outstanding.query_id:
            if normalized_email == outstanding.normalized_email:
                self.result_query_outstanding = None
                self.result_query_last_email = normalized_email
                self._bindings.get_debug()(
                    f"Ignored Merchant Rules multibox query response from {normalized_email}: "
                    f"request_id={incoming_request_id} opcode={int(opcode)}"
                )
            return False

        if not self.active_request_id or not incoming_request_id or incoming_request_id != self.active_request_id:
            self._bindings.get_debug()(
                f"Ignored Merchant Rules multibox result from {normalized_email}: "
                f"request_id={incoming_request_id} current={self.active_request_id}"
            )
            return False
        if self.active_profile_generation is not None and int(self.active_profile_generation) != int(
            self._bindings.read_generation()
        ):
            self._bindings.get_debug()(
                f"Ignored stale Merchant Rules multibox result from {normalized_email}: "
                f"request_id={incoming_request_id} generation={self.active_profile_generation} "
                f"current_generation={self._bindings.read_generation()}"
            )
            return False
        if normalized_email not in self.running_accounts:
            self._bindings.get_debug()(
                f"Ignored Merchant Rules multibox duplicate, late, or post-timeout result from "
                f"{normalized_email}: request_id={incoming_request_id} opcode={int(opcode)}"
            )
            return False
        if not self._result_opcode_matches_active_action(opcode):
            self._bindings.get_debug()(
                f"Ignored incompatible Merchant Rules multibox result from {normalized_email}: "
                f"request_id={incoming_request_id} opcode={int(opcode)} action={self.active_action}"
            )
            return False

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
                f"request_id={incoming_request_id} status={status_label}"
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
            f"request_id={incoming_request_id} status={status_label} success={bool(success_flag)}"
        )
        if normalized_email == self._bindings.get_normalize_email()(self.running_email):
            self.running_email = ""
            self.running_started_at_ms = 0
        self._clear_result_query_account(normalized_email)
        self.running_accounts.pop(normalized_email, None)
        return True
