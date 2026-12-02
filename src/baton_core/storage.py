# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Four-domain SQLite coordination store with atomic CAS leases and immutable handoffs."""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .constants import (
    DRIVER_PRIORITY,
    HANDOFF_STATUSES,
    MAX_MANIFEST_BYTES,
    STATE_DB_SCHEMA_VERSION,
    VALID_DRIVERS,
)
from .errors import (
    LEASE_LOST,
    STATE_DIR_INSIDE_WORKTREE,
    AlreadyClaimedError,
    AmbiguousHandoffError,
    LeaseConflictError,
    UnknownEffectError,
    ValidationError,
)
from .git_baseline import resolve_worktree_root


@dataclass(frozen=True)
class LeaseHandle:
    workspace_key: str
    owner_token: str = ""
    driver: str = "t2"
    generation: int = 1
    expires_at: float = 0.0
    owner_pid: int | None = None

    @property
    def worktree_id(self) -> str:
        return self.workspace_key


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_handoff_id() -> str:
    """Generate a collision-free handoff ID safe under same-second concurrency."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"ho_{stamp}_{secrets.token_hex(8)}"


def default_state_dir() -> Path:
    """Return user-local writable state dir outside any target repository."""
    env_dir = (os.environ.get("BATON_STATE_DIR") or os.environ.get("PLUGIN_DATA") or "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if os.name == "nt":
        raw_base = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(raw_base) if raw_base else (Path.home() / "AppData" / "Local")
    else:
        raw_base = os.environ.get("XDG_STATE_HOME", "").strip()
        base = Path(raw_base) if raw_base else (Path.home() / ".local" / "state")
    return (base.expanduser() / "baton-relay").resolve()


def validate_external_state_dir(
    state_dir: Path | str,
    worktree: Path | str | None,
    *,
    allow_in_tree: bool = False,
) -> Path:
    """Resolve state_dir and verify it lies strictly outside the target worktree."""
    logical_state = Path(state_dir).expanduser().resolve()
    real_state = Path(os.path.realpath(logical_state))
    if worktree is None or allow_in_tree:
        return real_state
    logical_wt = Path(worktree).expanduser().resolve()
    real_wt = Path(os.path.realpath(logical_wt))
    if (
        real_state == real_wt
        or real_state.is_relative_to(real_wt)
        or logical_state == logical_wt
        or logical_state.is_relative_to(logical_wt)
    ):
        raise ValidationError(
            STATE_DIR_INSIDE_WORKTREE,
            (
                f"State directory ({real_state}) must reside outside worktree "
                f"({real_wt}) to avoid GIT_WORKTREE_DRIFT."
            ),
            {"state_dir": str(real_state), "worktree": str(real_wt)},
        )
    return real_state


WIN_LONG_PATH_THRESHOLD = 240


def to_win_long_path(path: Path | str, *, _platform: str | None = None) -> str:
    """Add Windows extended-length prefix (\\\\?\\ or \\\\?\\UNC\\) when path >=240 chars."""
    raw = os.fspath(path)
    plat = os.name if _platform is None else _platform
    if plat != "nt":
        return raw
    if raw.startswith(("\\\\?\\", "\\\\.\\")):
        return raw
    if os.name == "nt":
        norm = os.path.abspath(raw)
    else:
        replaced = raw.replace("/", "\\")
        norm = ntpath.normpath(replaced)
    if norm.startswith(("\\\\?\\", "\\\\.\\")):
        return norm
    if len(norm) < WIN_LONG_PATH_THRESHOLD:
        return norm
    if norm.startswith("\\\\"):
        return "\\\\?\\UNC\\" + norm[2:]
    return "\\\\?\\" + norm


def _make_atomic_temp_path(target: Path) -> Path:
    """Build a short sibling temp filename (.name.tmp_<8hex>) to stay compact on Windows."""
    return target.parent / f".{target.name}.tmp_{secrets.token_hex(4)}"


def _unlink_quiet(path_str: str) -> None:
    try:
        os.unlink(path_str)
    except OSError:
        pass


def _atomic_write_exclusive(target: Path, data: bytes) -> None:
    """Write bytes atomically to a brand-new path; fails if target already exists."""
    os.makedirs(to_win_long_path(target.parent), exist_ok=True)
    tmp = _make_atomic_temp_path(target)
    tmp_fs = to_win_long_path(tmp)
    target_fs = to_win_long_path(target)
    fd = os.open(tmp_fs, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        _unlink_quiet(tmp_fs)
        raise
    else:
        os.close(fd)

    # Atomic non-overwriting publish: link + unlink on POSIX/NTFS, strict check + rename fallback
    try:
        if hasattr(os, "link"):
            os.link(tmp_fs, target_fs)
            _unlink_quiet(tmp_fs)
            return
    except FileExistsError:
        _unlink_quiet(tmp_fs)
        raise
    except OSError:
        # Fallback if filesystem disallows hard links
        pass

    if os.path.exists(target_fs):
        _unlink_quiet(tmp_fs)
        raise FileExistsError(f"Immutable target already exists: {target}")
    try:
        os.replace(tmp_fs, target_fs)
    except Exception:
        _unlink_quiet(tmp_fs)
        raise


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Atomically write or replace a file with Windows long-path protection."""
    os.makedirs(to_win_long_path(target.parent), exist_ok=True)
    tmp = _make_atomic_temp_path(target)
    tmp_fs = to_win_long_path(tmp)
    target_fs = to_win_long_path(target)
    fd = os.open(tmp_fs, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=False) as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        _unlink_quiet(tmp_fs)
        raise
    else:
        os.close(fd)
    try:
        os.replace(tmp_fs, target_fs)
    except Exception:
        _unlink_quiet(tmp_fs)
        raise


def _atomic_write_view(target: Path, data: bytes) -> None:
    """Atomically replace a read-only convenience view (e.g., latest.md)."""
    atomic_write_bytes(target, data)


class BatonStore:
    """SQLite-backed four-domain state coordinator stored strictly outside worktrees."""

    def __init__(
        self,
        state_dir: Path | None = None,
        *,
        busy_timeout_ms: int = 3000,
        worktree_root: Path | str | None = None,
        allow_in_tree_state: bool = False,
    ) -> None:
        target = Path(state_dir).expanduser().resolve() if state_dir is not None else default_state_dir()
        if worktree_root is not None:
            target = validate_external_state_dir(
                target, worktree_root, allow_in_tree=allow_in_tree_state
            )
        self.state_dir = target
        os.makedirs(to_win_long_path(self.state_dir), exist_ok=True)
        self.db_path = self.state_dir / "baton_state.sqlite3"
        self.snapshots_dir = self.state_dir / "snapshots"
        os.makedirs(to_win_long_path(self.snapshots_dir), exist_ok=True)
        self.busy_timeout_ms = busy_timeout_ms
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            to_win_long_path(self.db_path),
            timeout=self.busy_timeout_ms / 1000.0,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS worktrees (
                    worktree_real_path TEXT PRIMARY KEY,
                    workspace_key TEXT NOT NULL UNIQUE,
                    active_automation_driver TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS session_bindings (
                    workspace_key TEXT NOT NULL,
                    host_namespace TEXT NOT NULL,
                    host_profile TEXT NOT NULL,
                    host_session_id TEXT NOT NULL,
                    selected_driver TEXT NOT NULL,
                    in_flight INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (workspace_key, host_namespace, host_profile, host_session_id)
                );
                CREATE TABLE IF NOT EXISTS leases (
                    workspace_key TEXT PRIMARY KEY,
                    owner_token TEXT NOT NULL DEFAULT '',
                    driver TEXT NOT NULL DEFAULT 't2',
                    generation INTEGER NOT NULL DEFAULT 1,
                    expires_at REAL NOT NULL,
                    last_seen_epoch REAL NOT NULL DEFAULT 0,
                    pending_handoff_id TEXT NOT NULL DEFAULT '',
                    owner_pid INTEGER,
                    updated_at TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS handoffs (
                    handoff_id TEXT PRIMARY KEY,
                    workspace_key TEXT NOT NULL,
                    chain_id TEXT NOT NULL,
                    relay_seq INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    snapshot_rel_path TEXT NOT NULL,
                    manifest_rel_path TEXT NOT NULL,
                    snapshot_sha256 TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    snapshot_bytes INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    claimed_by TEXT NOT NULL DEFAULT '',
                    claimed_at TEXT NOT NULL DEFAULT '',
                    superseded_by TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_handoffs_ws_status
                    ON handoffs(workspace_key, status, created_at);
                CREATE TABLE IF NOT EXISTS dispatch_intents (
                    handoff_id TEXT PRIMARY KEY,
                    workspace_key TEXT NOT NULL,
                    creation_tag TEXT NOT NULL UNIQUE,
                    state TEXT NOT NULL,
                    target_session_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute("BEGIN IMMEDIATE")
            existing_lease_cols = {
                str(r["name"]) for r in conn.execute("PRAGMA table_info(leases)").fetchall()
            }
            lease_migrations = (
                ("owner_token", "TEXT NOT NULL DEFAULT ''"),
                ("driver", "TEXT NOT NULL DEFAULT 't2'"),
                ("generation", "INTEGER NOT NULL DEFAULT 1"),
                ("last_seen_epoch", "REAL NOT NULL DEFAULT 0"),
                ("pending_handoff_id", "TEXT NOT NULL DEFAULT ''"),
                ("owner_pid", "INTEGER"),
                ("updated_at", "TEXT NOT NULL DEFAULT ''"),
            )
            for col_name, col_def in lease_migrations:
                if col_name not in existing_lease_cols:
                    conn.execute(f"ALTER TABLE leases ADD COLUMN {col_name} {col_def}")
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(STATE_DB_SCHEMA_VERSION),),
                )
            elif int(row["value"]) != STATE_DB_SCHEMA_VERSION:
                conn.execute("ROLLBACK")
                raise LeaseConflictError(
                    "INCOMPATIBLE_STATE_VERSION",
                    f"Unsupported state DB schema version: {row['value']}",
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # --- Domain 1: Worktree ---
    def ensure_worktree(self, worktree_root: Path) -> str:
        """Bind a canonical worktree root to a random workspace_key."""
        validate_external_state_dir(self.state_dir, worktree_root)
        canonical = str(resolve_worktree_root(worktree_root))
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT workspace_key FROM worktrees WHERE worktree_real_path = ?",
                (canonical,),
            ).fetchone()
            if row:
                conn.execute("COMMIT")
                return str(row["workspace_key"])
            ws_key = f"ws_{secrets.token_hex(12)}"
            conn.execute(
                "INSERT INTO worktrees(worktree_real_path, workspace_key, created_at) VALUES(?, ?, ?)",
                (canonical, ws_key, utc_now_iso()),
            )
            conn.execute("COMMIT")
            return ws_key
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # --- Domain 2: Session ---
    def bind_session_driver(
        self,
        *,
        workspace_key: str,
        host_namespace: str,
        host_profile: str,
        host_session_id: str,
        enabled_drivers: list[str],
        requested_driver: str,
    ) -> str:
        """Select and lock a session driver respecting native > t1 > t2 and worktree exclusivity."""
        if requested_driver not in VALID_DRIVERS:
            raise ValidationError("INVALID_DRIVER", f"Unsupported driver: {requested_driver!r}")
        trusted_enabled = [d for d in DRIVER_PRIORITY if d in enabled_drivers]
        if not trusted_enabled or requested_driver not in trusted_enabled:
            raise LeaseConflictError(
                "DRIVER_NOT_ENABLED",
                f"Driver {requested_driver!r} is not authorized by trusted config.",
            )

        preferred = trusted_enabled[0]
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            wt_row = conn.execute(
                "SELECT active_automation_driver FROM worktrees WHERE workspace_key = ?",
                (workspace_key,),
            ).fetchone()
            if wt_row is None:
                raise ValidationError("UNKNOWN_WORKSPACE", f"Unknown workspace_key: {workspace_key}")

            active_auto = str(wt_row["active_automation_driver"])
            # Globally prohibit native automation and T2 running concurrently on the same worktree
            if (active_auto == "native" and requested_driver == "t2") or (
                active_auto == "t2" and requested_driver == "native"
            ):
                raise LeaseConflictError(
                    "WORKTREE_DRIVER_MUTEX",
                    f"Cannot run {requested_driver!r} while {active_auto!r} owns automation on this worktree.",
                    {"active_driver": active_auto, "requested_driver": requested_driver},
                )

            sess_row = conn.execute(
                """
                SELECT selected_driver, in_flight FROM session_bindings
                WHERE workspace_key=? AND host_namespace=? AND host_profile=? AND host_session_id=?
                """,
                (workspace_key, host_namespace, host_profile, host_session_id),
            ).fetchone()

            if sess_row is not None:
                locked = str(sess_row["selected_driver"])
                in_flight = int(sess_row["in_flight"])
                if locked != requested_driver:
                    if in_flight:
                        raise LeaseConflictError(
                            "IN_FLIGHT_DISPATCH_LOCKED",
                            f"Driver {locked!r} has an in-flight dispatch and cannot be preempted by {requested_driver!r}.",
                        )
                    raise LeaseConflictError(
                        "SESSION_DRIVER_LOCKED",
                        f"Session is already locked to driver {locked!r}; refusing {requested_driver!r}.",
                    )
                conn.execute("COMMIT")
                return locked

            if requested_driver != preferred:
                raise LeaseConflictError(
                    "DRIVER_PRIORITY_DEFERRED",
                    f"Higher-priority trusted driver {preferred!r} takes precedence over {requested_driver!r}.",
                    {"preferred_driver": preferred, "requested_driver": requested_driver},
                )

            conn.execute(
                """
                INSERT INTO session_bindings(
                    workspace_key, host_namespace, host_profile, host_session_id,
                    selected_driver, in_flight, updated_at
                ) VALUES(?, ?, ?, ?, ?, 0, ?)
                """,
                (workspace_key, host_namespace, host_profile, host_session_id, preferred, utc_now_iso()),
            )
            if preferred in ("native", "t2") and not active_auto:
                conn.execute(
                    "UPDATE worktrees SET active_automation_driver = ? WHERE workspace_key = ?",
                    (preferred, workspace_key),
                )
            conn.execute("COMMIT")
            return preferred
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # --- Domain 3: Lease ---
    def acquire_lease(
        self,
        worktree_id: str | None = None,
        owner_pid: int | None = None,
        ttl_seconds: float = 30.0,
        *,
        workspace_key: str | None = None,
        driver: str = "t2",
        now_epoch: float | None = None,
        owner_token: str | None = None,
    ) -> LeaseHandle:
        """Acquire a short-transaction CAS lease. Never performs RPC inside DB lock."""
        target_key = workspace_key if workspace_key is not None else worktree_id
        if not target_key or (
            workspace_key is not None and worktree_id is not None and workspace_key != worktree_id
        ):
            raise ValidationError("INVALID_WORKSPACE_KEY", "A single valid workspace_key is required.")
        if driver not in VALID_DRIVERS:
            raise ValidationError("INVALID_DRIVER", f"Unsupported driver: {driver!r}")
        ttl = float(ttl_seconds)
        if ttl <= 0:
            raise ValidationError("INVALID_TTL", f"Lease ttl_seconds must be positive: {ttl_seconds!r}")
        now = time.time() if now_epoch is None else float(now_epoch)
        token = (
            owner_token.strip()
            if isinstance(owner_token, str) and owner_token.strip()
            else secrets.token_hex(16)
        )
        now_iso = utc_now_iso()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT owner_token, driver, generation, expires_at, last_seen_epoch, pending_handoff_id "
                "FROM leases WHERE workspace_key = ?",
                (target_key,),
            ).fetchone()

            if row is not None:
                last_seen = float(row["last_seen_epoch"])
                expires_at = float(row["expires_at"])
                pending_id = str(row["pending_handoff_id"])
                prev_gen = int(row["generation"])
                prev_driver = str(row["driver"])

                if now < last_seen:
                    raise LeaseConflictError(
                        "CLOCK_REGRESSION",
                        "System clock jumped backward relative to stored lease timestamp; inspect/reconcile required.",
                        {"now": now, "last_seen_epoch": last_seen},
                    )
                if now < expires_at:
                    raise LeaseConflictError(
                        "LEASE_HELD",
                        f"Lease already held by driver {prev_driver!r} (generation {prev_gen}).",
                        {"generation": prev_gen, "expires_at": expires_at},
                    )
                if pending_id:
                    raise UnknownEffectError(
                        f"Expired lease still has pending handoff {pending_id!r}; reconcile before creating another.",
                        {"pending_handoff_id": pending_id, "generation": prev_gen},
                    )
                new_gen = prev_gen + 1
                conn.execute(
                    """
                    UPDATE leases
                    SET owner_token=?, driver=?, generation=?, expires_at=?, last_seen_epoch=?,
                        pending_handoff_id='', owner_pid=?, updated_at=?
                    WHERE workspace_key=?
                    """,
                    (token, driver, new_gen, now + ttl, now, owner_pid, now_iso, target_key),
                )
            else:
                new_gen = 1
                conn.execute(
                    """
                    INSERT INTO leases(
                        workspace_key, owner_token, driver, generation, expires_at,
                        last_seen_epoch, pending_handoff_id, owner_pid, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, '', ?, ?)
                    """,
                    (target_key, token, driver, new_gen, now + ttl, now, owner_pid, now_iso),
                )
            conn.execute("COMMIT")
            return LeaseHandle(target_key, token, driver, new_gen, now + ttl, owner_pid)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def renew_lease(
        self,
        lease: LeaseHandle,
        *,
        ttl_seconds: float = 30.0,
        now_epoch: float | None = None,
    ) -> LeaseHandle:
        """Atomically renew an active lease via CAS on workspace, owner_token, and generation."""
        ttl = float(ttl_seconds)
        if ttl <= 0:
            raise ValidationError("INVALID_TTL", f"Lease ttl_seconds must be positive: {ttl_seconds!r}")
        if not lease.owner_token:
            raise LeaseConflictError(LEASE_LOST, "Cannot renew lease without an owner_token.")
        now = time.time() if now_epoch is None else float(now_epoch)
        new_expires = now + ttl
        now_iso = utc_now_iso()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                UPDATE leases
                SET expires_at = ?, last_seen_epoch = ?, updated_at = ?
                WHERE workspace_key = ?
                  AND owner_token = ?
                  AND generation = ?
                  AND expires_at > ?
                """,
                (
                    new_expires,
                    now,
                    now_iso,
                    lease.workspace_key,
                    lease.owner_token,
                    lease.generation,
                    now,
                ),
            )
            if cur.rowcount != 1:
                raise LeaseConflictError(
                    LEASE_LOST,
                    f"Lease lost or expired for workspace {lease.workspace_key!r} (generation {lease.generation}).",
                    {"workspace_key": lease.workspace_key, "generation": lease.generation, "now": now},
                )
            conn.execute("COMMIT")
            return LeaseHandle(
                workspace_key=lease.workspace_key,
                owner_token=lease.owner_token,
                driver=lease.driver,
                generation=lease.generation,
                expires_at=new_expires,
                owner_pid=lease.owner_pid,
            )
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def verify_and_mark_pending(self, lease: LeaseHandle, handoff_id: str) -> None:
        """Verify lease generation and bind a pending dispatch intent before any external RPC."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT owner_token, generation FROM leases WHERE workspace_key = ?",
                (lease.workspace_key,),
            ).fetchone()
            if row is None or row["owner_token"] != lease.owner_token or int(row["generation"]) != lease.generation:
                raise LeaseConflictError(
                    "LEASE_GENERATION_MISMATCH",
                    "Lease ownership or generation changed before commit.",
                )
            conn.execute(
                "UPDATE leases SET pending_handoff_id = ? WHERE workspace_key = ?",
                (handoff_id, lease.workspace_key),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def release_lease(self, lease: LeaseHandle, *, clear_pending: bool = True) -> None:
        """Release lease atomically only if owner_token and generation still match."""
        if not lease.owner_token:
            return
        now_iso = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if clear_pending:
                conn.execute(
                    """
                    UPDATE leases
                    SET expires_at = 0, pending_handoff_id = '', updated_at = ?
                    WHERE workspace_key = ? AND owner_token = ? AND generation = ?
                    """,
                    (now_iso, lease.workspace_key, lease.owner_token, lease.generation),
                )
            else:
                conn.execute(
                    """
                    UPDATE leases
                    SET expires_at = 0, updated_at = ?
                    WHERE workspace_key = ? AND owner_token = ? AND generation = ?
                    """,
                    (now_iso, lease.workspace_key, lease.owner_token, lease.generation),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # --- Domain 4: Handoff Effect & Immutable Snapshots ---
    def get_latest_handoff_record(self, *, workspace_key: str) -> dict[str, Any] | None:
        """Return the most recently created handoff record within workspace_key."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM handoffs WHERE workspace_key = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (workspace_key,),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def get_active_in_progress_handoff(self, *, workspace_key: str) -> dict[str, Any] | None:
        """Return the newest active status='in_progress' handoff within workspace_key."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM handoffs WHERE workspace_key = ? AND status = 'in_progress' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (workspace_key,),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def save_handoff(
        self,
        *,
        handoff_id: str,
        workspace_key: str,
        chain_id: str,
        relay_seq: int,
        snapshot_markdown: str,
        manifest: dict[str, Any],
        status: str = "ready",
        supersede_handoff_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist immutable snapshot + manifest exclusively and register status."""
        if status not in HANDOFF_STATUSES:
            raise ValidationError("INVALID_HANDOFF_STATUS", f"Unsupported handoff status: {status!r}")
        snap_bytes = snapshot_markdown.encode("utf-8")
        manifest_bytes = json.dumps(manifest, ensure_ascii=True, indent=2, sort_keys=True).encode("utf-8")
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise ValidationError(
                "MANIFEST_TOO_LARGE",
                f"Manifest size ({len(manifest_bytes)} B) exceeds limit ({MAX_MANIFEST_BYTES} B).",
            )

        snap_sha = hashlib.sha256(snap_bytes).hexdigest()
        manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

        ws_dir = self.snapshots_dir / workspace_key
        snap_rel = f"snapshots/{workspace_key}/{handoff_id}.md"
        manifest_rel = f"snapshots/{workspace_key}/{handoff_id}.manifest.json"

        _atomic_write_exclusive(self.state_dir / snap_rel, snap_bytes)
        _atomic_write_exclusive(self.state_dir / manifest_rel, manifest_bytes)
        # Update read-only human preview view without ever trusting it as source of truth
        _atomic_write_view(ws_dir / "latest.md", snap_bytes)

        now_iso = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO handoffs(
                    handoff_id, workspace_key, chain_id, relay_seq, status,
                    snapshot_rel_path, manifest_rel_path, snapshot_sha256, manifest_sha256,
                    snapshot_bytes, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    handoff_id,
                    workspace_key,
                    chain_id,
                    relay_seq,
                    status,
                    snap_rel,
                    manifest_rel,
                    snap_sha,
                    manifest_sha,
                    len(snap_bytes),
                    now_iso,
                ),
            )
            if supersede_handoff_id:
                conn.execute(
                    """
                    UPDATE handoffs
                    SET status = 'superseded', superseded_by = ?
                    WHERE handoff_id = ? AND workspace_key = ? AND status = 'in_progress'
                    """,
                    (handoff_id, supersede_handoff_id, workspace_key),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

        return {
            "handoff_id": handoff_id,
            "workspace_key": workspace_key,
            "chain_id": chain_id,
            "relay_seq": relay_seq,
            "status": status,
            "superseded_handoff_id": supersede_handoff_id,
            "snapshot_sha256": snap_sha,
            "manifest_sha256": manifest_sha,
            "snapshot_bytes": len(snap_bytes),
            "snapshot_path": str(self.state_dir / snap_rel),
            "manifest_path": str(self.state_dir / manifest_rel),
            "created_at": now_iso,
        }

    def resolve_handoff_record(
        self,
        *,
        workspace_key: str,
        handoff_id: str | None = None,
    ) -> dict[str, Any]:
        """Look up a handoff record strictly within workspace_key. Explicit ID always wins."""
        conn = self._connect()
        try:
            if handoff_id:
                row = conn.execute(
                    "SELECT * FROM handoffs WHERE handoff_id = ? AND workspace_key = ?",
                    (handoff_id, workspace_key),
                ).fetchone()
                if row is None:
                    raise ValidationError(
                        "HANDOFF_NOT_FOUND",
                        f"Handoff {handoff_id!r} not found for this worktree.",
                        {"handoff_id": handoff_id},
                    )
                return dict(row)

            rows = conn.execute(
                "SELECT * FROM handoffs WHERE workspace_key = ? AND status = 'ready' ORDER BY created_at DESC",
                (workspace_key,),
            ).fetchall()
            if not rows:
                raise ValidationError(
                    "HANDOFF_NOT_FOUND",
                    "No ready handoff found for this worktree.",
                )
            if len(rows) > 1:
                raise AmbiguousHandoffError(
                    f"Multiple ready handoffs ({len(rows)}) exist for this worktree; pass --id explicitly.",
                    {"candidate_ids": [str(r["handoff_id"]) for r in rows]},
                )
            return dict(rows[0])
        finally:
            conn.close()

    def load_verified_payload(self, record: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Read snapshot and manifest from protected store and verify full SHA-256 integrity."""
        snap_path = self.state_dir / str(record["snapshot_rel_path"])
        manifest_path = self.state_dir / str(record["manifest_rel_path"])

        snap_bytes = Path(to_win_long_path(snap_path)).read_bytes()
        manifest_bytes = Path(to_win_long_path(manifest_path)).read_bytes()
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise ValidationError("MANIFEST_TOO_LARGE", "Stored manifest exceeds hard bound.")

        actual_snap_sha = hashlib.sha256(snap_bytes).hexdigest()
        actual_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
        if actual_snap_sha != str(record["snapshot_sha256"]):
            raise ValidationError(
                "SNAPSHOT_DIGEST_MISMATCH",
                "Stored snapshot digest does not match protected registry record.",
            )
        if actual_manifest_sha != str(record["manifest_sha256"]):
            raise ValidationError(
                "MANIFEST_DIGEST_MISMATCH",
                "Stored manifest digest does not match protected registry record.",
            )
        return snap_bytes.decode("utf-8"), json.loads(manifest_bytes.decode("utf-8"))

    def claim_handoff_atomic(
        self,
        *,
        handoff_id: str,
        workspace_key: str,
        claimer_id: str,
    ) -> dict[str, Any]:
        """Atomically transition a handoff from ready -> in_progress exactly once."""
        now_iso = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, claimed_by, claimed_at FROM handoffs WHERE handoff_id = ? AND workspace_key = ?",
                (handoff_id, workspace_key),
            ).fetchone()
            if row is None:
                raise ValidationError("HANDOFF_NOT_FOUND", f"Handoff {handoff_id!r} not found.")

            status = str(row["status"])
            if status != "ready":
                raise AlreadyClaimedError(
                    f"Handoff {handoff_id!r} cannot be claimed in state {status!r}.",
                    {
                        "handoff_id": handoff_id,
                        "status": status,
                        "claimed_by": str(row["claimed_by"]),
                        "claimed_at": str(row["claimed_at"]),
                    },
                )

            conn.execute(
                """
                UPDATE handoffs
                SET status = 'in_progress', claimed_by = ?, claimed_at = ?
                WHERE handoff_id = ? AND workspace_key = ? AND status = 'ready'
                """,
                (claimer_id, now_iso, handoff_id, workspace_key),
            )
            conn.execute("COMMIT")
            return {
                "handoff_id": handoff_id,
                "status": "in_progress",
                "claimed_by": claimer_id,
                "claimed_at": now_iso,
            }
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def reserve_dispatch_intent(
        self,
        *,
        handoff_id: str,
        workspace_key: str,
        lease: LeaseHandle,
    ) -> str:
        """Persist unique creation intent with immutable creation_tag prior to RPC."""
        creation_tag = f"baton-relay:{handoff_id}:{secrets.token_hex(6)}"
        now_iso = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT owner_token, generation FROM leases WHERE workspace_key = ?",
                (workspace_key,),
            ).fetchone()
            if row is None or row["owner_token"] != lease.owner_token or int(row["generation"]) != lease.generation:
                raise LeaseConflictError("LEASE_GENERATION_MISMATCH", "Lease invalid when reserving dispatch intent.")

            existing = conn.execute(
                "SELECT state, creation_tag FROM dispatch_intents WHERE handoff_id = ?",
                (handoff_id,),
            ).fetchone()
            if existing is not None:
                raise UnknownEffectError(
                    f"Dispatch intent already exists for {handoff_id!r} in state {existing['state']!r}.",
                    {"handoff_id": handoff_id, "state": str(existing["state"]), "creation_tag": str(existing["creation_tag"])},
                )

            conn.execute(
                """
                INSERT INTO dispatch_intents(
                    handoff_id, workspace_key, creation_tag, state, created_at, updated_at
                ) VALUES(?, ?, ?, 'reserved', ?, ?)
                """,
                (handoff_id, workspace_key, creation_tag, now_iso, now_iso),
            )
            conn.execute(
                "UPDATE leases SET pending_handoff_id = ? WHERE workspace_key = ?",
                (handoff_id, workspace_key),
            )
            conn.execute("COMMIT")
            return creation_tag
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def mark_dispatch_outcome(
        self,
        *,
        handoff_id: str,
        state: str,
        target_session_id: str = "",
    ) -> None:
        """Record final or unknown outcome of an external dispatch attempt."""
        if state not in ("dispatched", "unknown", "cancelled", "failed"):
            raise ValidationError("INVALID_INTENT_STATE", f"Invalid dispatch state: {state!r}")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                UPDATE dispatch_intents
                SET state = ?, target_session_id = ?, updated_at = ?
                WHERE handoff_id = ?
                """,
                (state, target_session_id, utc_now_iso(), handoff_id),
            )
            if state in ("dispatched", "cancelled", "failed"):
                conn.execute(
                    "UPDATE leases SET pending_handoff_id = '' WHERE pending_handoff_id = ?",
                    (handoff_id,),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
