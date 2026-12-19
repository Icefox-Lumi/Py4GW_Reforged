from __future__ import annotations

from typing import TYPE_CHECKING

import PySystem

from Py4GWCoreLib.enums_src.Whiteboard_enums import WhiteboardClaimStrength
from Py4GWCoreLib.enums_src.Whiteboard_enums import WhiteboardLockKind
from Py4GWCoreLib.enums_src.Whiteboard_enums import WhiteboardLockMode
from Py4GWCoreLib.enums_src.Whiteboard_enums import WhiteboardReentryPolicy

from ..py4gwcorelib_src.FrameCache import frame_cache
from .shared_memory_src.IntentSync import tick_elapsed
from .shared_memory_src.IntentSync import tick_is_expired

if TYPE_CHECKING:
    from .shared_memory_src.AllAccounts import HexRemovalClaimToken


MINION_LOCK_KEY = 0
MINION_LOCK_MIN_DURATION_MS = 500
RESURRECTION_LOCK_KEY = 0
RESURRECTION_LOCK_MIN_DURATION_MS = 1000
HEX_REMOVAL_LOCK_KEY = 0
HEX_REMOVAL_LOCK_MIN_DURATION_MS = 750
LOOT_LOCK_KEY = 0
LOOT_LOCK_MIN_DURATION_MS = 4000
BUFF_TARGET_LOCK_KEY = 0
BUFF_TARGET_LOCK_MIN_DURATION_MS = 1000
BLOOD_ENERGY_BUFF_LOCK_KEY = 1


@frame_cache(category="WhiteboardLocks", source_lib="OwnerContext")
def _owner_context() -> tuple[str, int]:
    from Py4GWCoreLib import GLOBAL_CACHE
    from Py4GWCoreLib import Player

    email = Player.GetAccountEmail() or ""
    if not email:
        return "", 0
    try:
        group_id = int(GLOBAL_CACHE.ShMem.GetAccountGroupByEmail(email))
    except Exception:
        group_id = 0
    return email, group_id


def get_hex_removal_owner_context() -> tuple[str, int]:
    """Read the current account and isolation group without frame caching."""
    try:
        from Py4GWCoreLib import GLOBAL_CACHE
        from Py4GWCoreLib import Player

        email = str(Player.GetAccountEmail() or "").strip()
        if not email:
            return "", 0
        group_id = int(GLOBAL_CACHE.ShMem.GetAccountGroupByEmail(email))
        return (email, group_id) if group_id > 0 else ("", 0)
    except Exception:
        return "", 0


def _skill_lock_duration_ms(skill_id: int, aftercast_delay: int = 250, minimum_ms: int = 500) -> int:
    from Py4GWCoreLib import GLOBAL_CACHE
    from Py4GWCoreLib.GlobalCache.shared_memory_src.Globals import SHMEM_INTENT_DEFAULT_PING_BUDGET_MS

    activation_ms = 0
    aftercast_ms = 0
    try:
        activation_ms = int((GLOBAL_CACHE.Skill.Data.GetActivation(skill_id) or 0) * 1000)
    except Exception:
        pass
    try:
        aftercast_ms = int((GLOBAL_CACHE.Skill.Data.GetAftercast(skill_id) or 0) * 1000)
    except Exception:
        pass
    if aftercast_ms <= 0:
        aftercast_ms = int(aftercast_delay)
    return (
        max(int(minimum_ms), activation_ms + aftercast_ms)
        + int(SHMEM_INTENT_DEFAULT_PING_BUDGET_MS)
    )


def is_minion_lock_blocked(corpse_agent_id: int, now_tick: int | None = None) -> bool:
    """True when another account already reserved this corpse for minion creation."""
    if corpse_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())
        return bool(GLOBAL_CACHE.ShMem.IsLockBlocked(
            int(WhiteboardLockKind.MINION_CORPSE),
            MINION_LOCK_KEY,
            int(corpse_agent_id),
            int(group_id),
            email,
            int(now_tick),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return False


def filter_unlocked_minion_corpses(corpse_agent_ids: list[int]) -> list[int]:
    """Return corpses not currently held by a Minion Lock."""
    if not corpse_agent_ids:
        return []
    now_tick = int(PySystem.get_tick_count64())
    return [
        int(corpse_id)
        for corpse_id in corpse_agent_ids
        if corpse_id and not is_minion_lock_blocked(int(corpse_id), now_tick)
    ]


def post_minion_lock(corpse_agent_id: int, skill_id: int = 0, aftercast_delay: int = 250) -> int:
    """Reserve a corpse for minion creation. Returns slot index or -1."""
    if corpse_agent_id <= 0:
        return -1
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return -1
        now = int(PySystem.get_tick_count64())
        expires_at = now + _skill_lock_duration_ms(
            int(skill_id),
            int(aftercast_delay),
            MINION_LOCK_MIN_DURATION_MS,
        )
        return int(GLOBAL_CACHE.ShMem.PostLock(
            email,
            int(WhiteboardLockKind.MINION_CORPSE),
            MINION_LOCK_KEY,
            int(corpse_agent_id),
            int(expires_at),
            int(group_id),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return -1


def is_resurrection_lock_blocked(dead_ally_agent_id: int, now_tick: int | None = None) -> bool:
    """True when another account already reserved this ally for resurrection."""
    if dead_ally_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())
        return bool(GLOBAL_CACHE.ShMem.IsLockBlocked(
            int(WhiteboardLockKind.RESURRECT_TARGET),
            RESURRECTION_LOCK_KEY,
            int(dead_ally_agent_id),
            int(group_id),
            email,
            int(now_tick),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return False


def filter_unlocked_resurrection_targets(dead_ally_agent_ids: list[int]) -> list[int]:
    """Return dead allies not currently held by a Resurrection Lock."""
    if not dead_ally_agent_ids:
        return []
    now_tick = int(PySystem.get_tick_count64())
    return [
        int(agent_id)
        for agent_id in dead_ally_agent_ids
        if agent_id and not is_resurrection_lock_blocked(int(agent_id), now_tick)
    ]


def get_resurrection_lock_owner(dead_ally_agent_id: int, now_tick: int | None = None) -> tuple[str, int]:
    """Return the effective owner email and slot for a resurrection target lock."""
    if dead_ally_agent_id <= 0:
        return "", -1
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return "", -1
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())

        winner = None
        for slot_index, intent in GLOBAL_CACHE.ShMem.GetAllAccounts().GetAllIntents():
            if int(intent.KindID) != int(WhiteboardLockKind.RESURRECT_TARGET):
                continue
            if int(intent.SkillID) != int(RESURRECTION_LOCK_KEY):
                continue
            if int(intent.TargetAgentID) != int(dead_ally_agent_id):
                continue
            if int(intent.IsolationGroupID) != int(group_id):
                continue
            if tick_is_expired(int(now_tick), int(intent.ExpiresAtTick)):
                continue
            candidate = (-tick_elapsed(int(now_tick), int(intent.PostedAtTick)), int(slot_index), intent.OwnerEmail or "")
            if winner is None or candidate < winner:
                winner = candidate

        if winner is None:
            return "", -1
        return winner[2], winner[1]
    except Exception:
        return "", -1


def post_resurrection_lock(dead_ally_agent_id: int, skill_id: int = 0, aftercast_delay: int = 250) -> int:
    """Reserve a dead ally for resurrection. Returns slot index or -1."""
    if dead_ally_agent_id <= 0:
        return -1
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return -1
        now = int(PySystem.get_tick_count64())

        owner_email, owner_slot = get_resurrection_lock_owner(dead_ally_agent_id, now)
        if owner_email:
            if owner_email == email:
                return int(owner_slot)
            return -1

        expires_at = now + _skill_lock_duration_ms(
            int(skill_id),
            int(aftercast_delay),
            RESURRECTION_LOCK_MIN_DURATION_MS,
        )
        return int(GLOBAL_CACHE.ShMem.PostLock(
            email,
            int(WhiteboardLockKind.RESURRECT_TARGET),
            RESURRECTION_LOCK_KEY,
            int(dead_ally_agent_id),
            int(expires_at),
            int(group_id),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return -1


RESURRECTION_SCROLL_STATE_TARGET = 0
RESURRECTION_SCROLL_STATE_TTL_MS = 3000

ACCOUNT_ISOLATION_POLICY_TARGET = 0
ACCOUNT_ISOLATION_POLICY_TTL_MS = 3000
ACCOUNT_ISOLATION_POLICY_REFRESH_MS = 1000
ACCOUNT_ISOLATION_POLICY_RETRY_MS = 250
_account_isolation_policy_last_publish: dict[str, tuple[bool, int]] = {}
_account_isolation_policy_last_failure: dict[str, tuple[bool, int]] = {}
_account_isolation_policy_failure_counts: dict[str, int] = {}


def _record_account_isolation_policy_publish_failure(email: str) -> None:
    """Emit bounded, identity-free diagnostics for actual policy-publication failures."""
    failures = _account_isolation_policy_failure_counts.get(email, 0) + 1
    _account_isolation_policy_failure_counts[email] = failures
    if failures not in (1, 3, 10):
        return
    try:
        try:
            message_type = PySystem.Console.MessageType.Warning
        except AttributeError:
            message_type = PySystem.Console.MessageType.Info
        PySystem.Console.Log(
            "Whiteboard",
            "Account isolation policy heartbeat retry pending.",
            message_type,
        )
    except Exception:
        pass


def publish_resurrection_scroll_state(enabled: bool, skip_if_res_available: bool) -> None:
    """Broadcast THIS account's resurrection-scroll state on the whiteboard.

    Not a claim — a per-account heartbeat: each owner posts its own slot (owner-keyed), the state is
    encoded in the KeyID bits (bit0 = enabled, bit1 = skip-if-res-available), and the slot self-
    expires. Call on an interval (tick) so the value stays fresh; a departed account simply stops
    broadcasting and drops out of :func:`read_resurrection_scroll_states`.
    """
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return
        now = int(PySystem.get_tick_count64())
        state_bits = (1 if enabled else 0) | (2 if skip_if_res_available else 0)
        # Refresh in place: drop our previous state slot, then post the current bits with a fresh TTL.
        GLOBAL_CACHE.ShMem.GetAllAccounts().ClearLockByOwnerKindTarget(
            email,
            int(WhiteboardLockKind.RESURRECTION_SCROLL_STATE),
            RESURRECTION_SCROLL_STATE_TARGET,
            int(group_id),
        )
        GLOBAL_CACHE.ShMem.PostLock(
            email,
            int(WhiteboardLockKind.RESURRECTION_SCROLL_STATE),
            int(state_bits),
            RESURRECTION_SCROLL_STATE_TARGET,
            now + RESURRECTION_SCROLL_STATE_TTL_MS,
            int(group_id),
            int(WhiteboardLockMode.SHARED),  # broadcast: every owner coexists, no exclusive contention
            255,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.SOFT),
        )
    except Exception:
        return


def read_resurrection_scroll_states() -> dict[str, tuple[bool, bool]]:
    """Map ``account_email -> (enabled, skip_if_res_available)`` from live whiteboard broadcasts.

    Keyed by owner email (unique), so callers just look up the accounts they care about; accounts
    with no live broadcast are absent and the caller defaults them. Expired slots are ignored.
    """
    out: dict[str, tuple[bool, bool]] = {}
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        now = int(PySystem.get_tick_count64())
        for _slot_index, intent in GLOBAL_CACHE.ShMem.GetAllAccounts().GetAllIntents():
            if int(intent.KindID) != int(WhiteboardLockKind.RESURRECTION_SCROLL_STATE):
                continue
            if tick_is_expired(now, int(intent.ExpiresAtTick)):
                continue
            owner = intent.OwnerEmail or ""
            if not owner:
                continue
            bits = int(intent.SkillID)
            out[owner] = (bool(bits & 1), bool(bits & 2))
    except Exception:
        return out
    return out


def publish_account_isolation_policy(enabled: bool, *, force: bool = False) -> bool:
    """Publish this account's desired isolation participation as a short-lived heartbeat."""
    email = ""
    desired = bool(enabled)
    now: int | None = None
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, _ = _owner_context()
        if not email:
            return False
        now = int(PySystem.get_tick_count64())
        previous_failure = _account_isolation_policy_last_failure.get(email)
        if previous_failure is not None and previous_failure[0] != desired:
            _account_isolation_policy_last_failure.pop(email, None)
            _account_isolation_policy_failure_counts.pop(email, None)
            previous_failure = None
        if (
            not force
            and previous_failure is not None
            and previous_failure[0] == desired
            and tick_elapsed(now, previous_failure[1]) < ACCOUNT_ISOLATION_POLICY_RETRY_MS
        ):
            return False

        previous = _account_isolation_policy_last_publish.get(email)
        if (
            not force
            and previous is not None
            and previous[0] == desired
            and tick_elapsed(now, previous[1]) < ACCOUNT_ISOLATION_POLICY_REFRESH_MS
        ):
            return True

        slot_index = GLOBAL_CACHE.ShMem.UpsertLockByOwnerKindTarget(
            email,
            int(WhiteboardLockKind.ACCOUNT_ISOLATION_POLICY),
            int(desired),
            ACCOUNT_ISOLATION_POLICY_TARGET,
            now + ACCOUNT_ISOLATION_POLICY_TTL_MS,
            0,
            int(WhiteboardLockMode.SHARED),
            255,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.SOFT),
        )
        if slot_index < 0:
            _account_isolation_policy_last_failure[email] = (desired, now)
            _record_account_isolation_policy_publish_failure(email)
            return False
        _account_isolation_policy_last_publish[email] = (desired, now)
        _account_isolation_policy_last_failure.pop(email, None)
        _account_isolation_policy_failure_counts.pop(email, None)
        return True
    except Exception:
        if email and now is not None:
            _account_isolation_policy_last_failure[email] = (desired, now)
            _record_account_isolation_policy_publish_failure(email)
        return False


def clear_account_isolation_policy() -> bool:
    """Remove this account's live isolation-policy heartbeat during owner cleanup."""
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, _ = _owner_context()
        if not email:
            return False
        GLOBAL_CACHE.ShMem.GetAllAccounts().ClearLockByOwnerKindTarget(
            email,
            int(WhiteboardLockKind.ACCOUNT_ISOLATION_POLICY),
            ACCOUNT_ISOLATION_POLICY_TARGET,
            0,
        )
        _account_isolation_policy_last_publish.pop(email, None)
        _account_isolation_policy_last_failure.pop(email, None)
        _account_isolation_policy_failure_counts.pop(email, None)
        return True
    except Exception:
        return False


def read_account_isolation_policies() -> dict[str, bool]:
    """Return live per-account isolation policy heartbeats keyed by account email."""
    out: dict[str, bool] = {}
    published_at: dict[str, int] = {}
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        now = int(PySystem.get_tick_count64())
        for _slot_index, intent in GLOBAL_CACHE.ShMem.GetAllAccounts().GetAllIntents():
            if int(intent.KindID) != int(WhiteboardLockKind.ACCOUNT_ISOLATION_POLICY):
                continue
            if tick_is_expired(now, int(intent.ExpiresAtTick)):
                continue
            owner = str(intent.OwnerEmail or '').strip()
            state = int(intent.SkillID)
            if not owner or state not in (0, 1):
                continue
            previous_tick = published_at.get(owner)
            posted_at = int(intent.PostedAtTick)
            if previous_tick is not None and tick_elapsed(posted_at, previous_tick) >= 0x80000000:
                continue
            out[owner] = bool(state)
            published_at[owner] = posted_at
    except Exception:
        return out
    return out


def is_hex_removal_lock_blocked(hexed_ally_agent_id: int, now_tick: int | None = None) -> bool:
    """True when another account already reserved this ally for hex removal."""
    if hexed_ally_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())
        return bool(GLOBAL_CACHE.ShMem.IsLockBlocked(
            int(WhiteboardLockKind.HEX_REMOVAL_TARGET),
            HEX_REMOVAL_LOCK_KEY,
            int(hexed_ally_agent_id),
            int(group_id),
            email,
            int(now_tick),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.NON_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return False


def filter_unlocked_hex_targets(hexed_ally_agent_ids: list[int]) -> list[int]:
    """Return hexed allies not currently held by a Hex Removal Lock."""
    if not hexed_ally_agent_ids:
        return []
    now_tick = int(PySystem.get_tick_count64())
    return [
        int(agent_id)
        for agent_id in hexed_ally_agent_ids
        if agent_id and not is_hex_removal_lock_blocked(int(agent_id), now_tick)
    ]


def post_hex_removal_lock(hexed_ally_agent_id: int, skill_id: int = 0, aftercast_delay: int = 250) -> int:
    """Atomically reserve a hexed ally. Returns the Intent slot or -1."""
    if isinstance(hexed_ally_agent_id, bool) or not isinstance(hexed_ally_agent_id, int) or hexed_ally_agent_id <= 0:
        return -1
    try:
        lease_duration_ms = _skill_lock_duration_ms(
            int(skill_id),
            int(aftercast_delay),
            HEX_REMOVAL_LOCK_MIN_DURATION_MS,
        )
        token = try_acquire_hex_removal_claim(
            int(hexed_ally_agent_id),
            lease_duration_ms,
        )
        return -1 if token is None else int(token.intent_slot_index)
    except Exception:
        return -1


def try_acquire_hex_removal_claim(
    target_agent_id: int,
    lease_duration_ms: int,
) -> HexRemovalClaimToken | None:
    """Acquire one exact common cleanse claim, failing closed on every owner error."""
    if (
        isinstance(target_agent_id, bool)
        or not isinstance(target_agent_id, int)
        or target_agent_id <= 0
        or isinstance(lease_duration_ms, bool)
        or not isinstance(lease_duration_ms, int)
        or lease_duration_ms <= 0
    ):
        return None
    email, group_id = get_hex_removal_owner_context()
    if not email or group_id <= 0:
        return None
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        result = GLOBAL_CACHE.ShMem.GetAllAccounts().TryAcquireHexRemovalTarget(
            email,
            target_agent_id,
            lease_duration_ms,
            group_id,
        )
        return result.token
    except Exception:
        return None


def hex_removal_claim_is_owned(token: HexRemovalClaimToken) -> bool:
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        return bool(GLOBAL_CACHE.ShMem.GetAllAccounts().IsHexRemovalClaimOwned(token))
    except Exception:
        return False


def renew_hex_removal_claim(
    token: HexRemovalClaimToken,
    lease_duration_ms: int,
) -> HexRemovalClaimToken | None:
    if isinstance(lease_duration_ms, bool) or not isinstance(lease_duration_ms, int):
        return None
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        result = GLOBAL_CACHE.ShMem.GetAllAccounts().RenewHexRemovalClaim(
            token,
            lease_duration_ms,
        )
        return result.token
    except Exception:
        return None


def release_hex_removal_claim(token: HexRemovalClaimToken) -> bool:
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        return bool(GLOBAL_CACHE.ShMem.GetAllAccounts().ReleaseHexRemovalClaim(token))
    except Exception:
        return False


def clear_hex_removal_lock(
    hexed_ally_agent_id: int,
    claim_token: HexRemovalClaimToken | None = None,
) -> bool:
    """Compatibility shim that requires the exact claim token to release."""
    try:
        if (
            isinstance(hexed_ally_agent_id, bool)
            or int(hexed_ally_agent_id) <= 0
            or claim_token is None
            or int(getattr(claim_token, "target_agent_id", 0)) != int(hexed_ally_agent_id)
        ):
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    return release_hex_removal_claim(claim_token)


def is_buff_target_lock_blocked(buffed_ally_agent_id: int, key_id: int = BUFF_TARGET_LOCK_KEY, now_tick: int | None = None) -> bool:
    """True when another account already reserved this ally for a shared buff cast."""
    if buffed_ally_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())
        return bool(GLOBAL_CACHE.ShMem.IsLockBlocked(
            int(WhiteboardLockKind.BUFF_TARGET),
            int(key_id),
            int(buffed_ally_agent_id),
            int(group_id),
            email,
            int(now_tick),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return False


def post_buff_target_lock(
    buffed_ally_agent_id: int,
    *,
    key_id: int = BUFF_TARGET_LOCK_KEY,
    skill_id: int = 0,
    aftercast_delay: int = 250,
) -> int:
    """Reserve an ally for a shared buff cast. Returns slot index or -1."""
    if buffed_ally_agent_id <= 0:
        return -1
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return -1
        now = int(PySystem.get_tick_count64())

        # Drop expired-but-not-yet-swept entries so a stale lock can't suppress a fresh POST.
        for slot_index, intent in GLOBAL_CACHE.ShMem.GetAllAccounts().GetAllIntents():
            if intent.OwnerEmail != email:
                continue
            if int(intent.KindID) != int(WhiteboardLockKind.BUFF_TARGET):
                continue
            if int(intent.SkillID) != int(key_id):
                continue
            if int(intent.TargetAgentID) != int(buffed_ally_agent_id):
                continue
            if int(intent.IsolationGroupID) != int(group_id):
                continue
            if tick_is_expired(now, int(intent.ExpiresAtTick)):
                continue
            return int(slot_index)

        expires_at = now + _skill_lock_duration_ms(
            int(skill_id),
            int(aftercast_delay),
            BUFF_TARGET_LOCK_MIN_DURATION_MS,
        )
        return int(GLOBAL_CACHE.ShMem.PostLock(
            email,
            int(WhiteboardLockKind.BUFF_TARGET),
            int(key_id),
            int(buffed_ally_agent_id),
            int(expires_at),
            int(group_id),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return -1


def claim_resurrection_target(dead_ally_agent_ids: list[int], skill_id: int = 0, aftercast_delay: int = 250) -> int:
    """Claim the first available dead ally through the whiteboard and return its agent id."""
    if not dead_ally_agent_ids:
        return 0
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return 0

        for dead_ally_id in dead_ally_agent_ids:
            now = int(PySystem.get_tick_count64())
            owner_email, _ = get_resurrection_lock_owner(int(dead_ally_id), now)
            if owner_email:
                if owner_email == email:
                    return int(dead_ally_id)
                continue

            lock_slot = post_resurrection_lock(
                int(dead_ally_id),
                skill_id=skill_id,
                aftercast_delay=aftercast_delay,
            )
            if lock_slot < 0:
                continue

            owner_email, owner_slot = get_resurrection_lock_owner(int(dead_ally_id))
            if owner_email == email and int(owner_slot) == int(lock_slot):
                return int(dead_ally_id)

            GLOBAL_CACHE.ShMem.GetAllAccounts().ClearLockByOwnerKindTarget(
                email,
                int(WhiteboardLockKind.RESURRECT_TARGET),
                int(dead_ally_id),
                int(group_id),
            )
    except Exception:
        return 0
    return 0


def filter_unlocked_buff_targets(ally_agent_ids: list[int], key_id: int = BUFF_TARGET_LOCK_KEY) -> list[int]:
    """Return allies not currently held by a buff-target lock for ``key_id``."""
    if not ally_agent_ids:
        return []
    now_tick = int(PySystem.get_tick_count64())
    return [
        int(agent_id)
        for agent_id in ally_agent_ids
        if agent_id and not is_buff_target_lock_blocked(int(agent_id), int(key_id), now_tick)
    ]


def is_loot_lock_blocked(item_agent_id: int, now_tick: int | None = None) -> bool:
    """True when another account already reserved this ground item for pickup."""
    if item_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())
        return bool(GLOBAL_CACHE.ShMem.IsLockBlocked(
            int(WhiteboardLockKind.LOOT_ITEM),
            LOOT_LOCK_KEY,
            int(item_agent_id),
            int(group_id),
            email,
            int(now_tick),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return False


def filter_unlocked_loot_items(item_agent_ids: list[int]) -> list[int]:
    """Return ground items not currently held by a loot lock."""
    if not item_agent_ids:
        return []
    now_tick = int(PySystem.get_tick_count64())
    return [
        int(agent_id)
        for agent_id in item_agent_ids
        if agent_id and not is_loot_lock_blocked(int(agent_id), now_tick)
    ]


def post_loot_lock(item_agent_id: int, minimum_ms: int = LOOT_LOCK_MIN_DURATION_MS) -> int:
    """Reserve a ground item for loot pickup. Returns slot index or -1."""
    if item_agent_id <= 0:
        return -1
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return -1
        now = int(PySystem.get_tick_count64())

        for slot_index, intent in GLOBAL_CACHE.ShMem.GetAllAccounts().GetAllIntents():
            if intent.OwnerEmail != email:
                continue
            if int(intent.KindID) != int(WhiteboardLockKind.LOOT_ITEM):
                continue
            if int(intent.TargetAgentID) != int(item_agent_id):
                continue
            if int(intent.IsolationGroupID) != int(group_id):
                continue
            if tick_is_expired(now, int(intent.ExpiresAtTick)):
                continue
            return int(slot_index)

        expires_at = now + max(int(minimum_ms), LOOT_LOCK_MIN_DURATION_MS)
        return int(GLOBAL_CACHE.ShMem.PostLock(
            email,
            int(WhiteboardLockKind.LOOT_ITEM),
            LOOT_LOCK_KEY,
            int(item_agent_id),
            int(expires_at),
            int(group_id),
            int(WhiteboardLockMode.EXCLUSIVE),
            1,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception:
        return -1


def clear_loot_lock(item_agent_id: int) -> bool:
    """Release the local loot lock early after a successful pickup or skip."""
    if item_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        cleared = int(GLOBAL_CACHE.ShMem.GetAllAccounts().ClearLockByOwnerKindTarget(
            email,
            int(WhiteboardLockKind.LOOT_ITEM),
            int(item_agent_id),
            int(group_id),
        ))
        return cleared > 0
    except Exception:
        return False

LOOT_SUPPRESSION_KEY_BASE = 1_000_000
LOOT_SUPPRESSION_DURATION_MS = 6 * 60 * 60 * 1000


def _loot_suppression_key(map_id: int | None = None) -> int:
    if map_id is None:
        try:
            from Py4GWCoreLib.Map import Map

            map_id = int(Map.GetMapID() or 0)
        except Exception:
            map_id = 0
    return LOOT_SUPPRESSION_KEY_BASE + max(0, int(map_id))


def is_loot_suppressed(item_agent_id: int, now_tick: int | None = None) -> bool:
    """True when this account already failed this drop in the current map.

    Unlike a loot claim, failure suppression deliberately includes locks posted by the
    same account.  That is what carries the terminal result from the Messaging widget
    back to independently loaded HeroAI and Botting loot selectors.
    """
    if item_agent_id <= 0:
        return False
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return False
        if now_tick is None:
            now_tick = int(PySystem.get_tick_count64())
        suppression_key = _loot_suppression_key()
        for _slot_index, intent in GLOBAL_CACHE.ShMem.GetAllAccounts().GetAllIntents():
            if intent.OwnerEmail != email:
                continue
            if int(intent.KindID) != int(WhiteboardLockKind.LOOT_ITEM):
                continue
            if int(intent.SkillID) != suppression_key:
                continue
            if int(intent.TargetAgentID) != int(item_agent_id):
                continue
            if int(intent.IsolationGroupID) != int(group_id):
                continue
            if int(intent.ExpiresAtTick) <= int(now_tick):
                continue
            return True
    except Exception as error:
        from Py4GWCoreLib import ConsoleLog, Console
        ConsoleLog("Loot suppression", f"Read failed: {error}", Console.MessageType.Error)
        return False
    return False


def post_loot_suppression(
    item_agent_id: int,
    duration_ms: int = LOOT_SUPPRESSION_DURATION_MS,
) -> int:
    """Suppress one failed drop for this account until map change (with TTL safety)."""
    if item_agent_id <= 0:
        return -1
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return -1
        now = int(PySystem.get_tick_count64())
        expires_at = now + max(int(duration_ms), LOOT_LOCK_MIN_DURATION_MS)
        suppression_key = _loot_suppression_key()
        all_accounts = GLOBAL_CACHE.ShMem.GetAllAccounts()

        for slot_index, intent in all_accounts.GetAllIntents():
            if intent.OwnerEmail != email:
                continue
            if int(intent.KindID) != int(WhiteboardLockKind.LOOT_ITEM):
                continue
            if int(intent.SkillID) != suppression_key:
                continue
            if int(intent.TargetAgentID) != int(item_agent_id):
                continue
            if int(intent.IsolationGroupID) != int(group_id):
                continue
            intent.ExpiresAtTick = max(int(intent.ExpiresAtTick), expires_at)
            return int(slot_index)

        return int(GLOBAL_CACHE.ShMem.PostLock(
            email,
            int(WhiteboardLockKind.LOOT_ITEM),
            suppression_key,
            int(item_agent_id),
            expires_at,
            int(group_id),
            int(WhiteboardLockMode.SHARED),
            255,
            int(WhiteboardReentryPolicy.OWNER_REENTRANT),
            int(WhiteboardClaimStrength.HARD),
        ))
    except Exception as error:
        from Py4GWCoreLib import ConsoleLog, Console
        ConsoleLog("Loot suppression", f"Publish failed: {error}", Console.MessageType.Error)
        return -1


def clear_loot_suppressions() -> int:
    """Clear this account's failed-drop suppressions after a real map change."""
    try:
        from Py4GWCoreLib import GLOBAL_CACHE

        email, group_id = _owner_context()
        if not email:
            return 0
        all_accounts = GLOBAL_CACHE.ShMem.GetAllAccounts()
        slots = [
            int(slot_index)
            for slot_index, intent in all_accounts.GetAllIntents()
            if intent.OwnerEmail == email
            and int(intent.KindID) == int(WhiteboardLockKind.LOOT_ITEM)
            and int(intent.SkillID) >= LOOT_SUPPRESSION_KEY_BASE
            and int(intent.IsolationGroupID) == int(group_id)
        ]
        for slot_index in slots:
            all_accounts.ClearIntent(slot_index)
        return len(slots)
    except Exception as error:
        from Py4GWCoreLib import ConsoleLog, Console
        ConsoleLog("Loot suppression", f"Cleanup failed: {error}", Console.MessageType.Error)
        return 0
