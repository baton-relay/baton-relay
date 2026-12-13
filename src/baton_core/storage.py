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
    DEFAULT_STALE_READY_TTL_SEC,
    DISPATCH_SEND_STATES,
    DRIVER_PRIORITY,
    HANDOFF_STATUSES,
    LANE_STATUSES,
    MAX_LANE_LABEL_LEN,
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
    SupersedeAlreadyClaimedError,
    SupersededRevokedError,
    UnknownEffectError,
    ValidationError,
)
from .git_baseline import resolve_worktree_root
from .lanes import (
    build_ordered_snapshot_name,
    extract_lane_label,
    format_age_short,
    format_short_ref,
    hash_claim_token,
    normalize_lane_label,
    parse_iso_to_epoch,
    parse_short_ref,
)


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
                CREATE TABLE IF NOT EXISTS lanes (
                    workspace_key TEXT NOT NULL,
                    chain_id TEXT NOT NULL,
                    lane_no INTEGER NOT NULL,
                    lane_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    UNIQUE(workspace_key, lane_no),
                    UNIQUE(workspace_key, chain_id)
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
                    superseded_by TEXT NOT NULL DEFAULT '',
                    lane_no INTEGER NOT NULL DEFAULT 0,
                    lane_label TEXT NOT NULL DEFAULT '',
                    generation INTEGER NOT NULL DEFAULT 1,
                    source_conv_id TEXT,
                    source_slot TEXT,
                    claim_token_hash TEXT,
                    held INTEGER NOT NULL DEFAULT 0,
                    revoked_by TEXT,
                    parent_handoff_id TEXT,
                    extra_json TEXT,
                    owner_id TEXT NOT NULL DEFAULT '',
                    target_conv_id TEXT NOT NULL DEFAULT ''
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
                CREATE TABLE IF NOT EXISTS dispatch_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    handoff_id TEXT NOT NULL,
                    workspace_key TEXT NOT NULL,
                    generation INTEGER NOT NULL DEFAULT 1,
                    channel TEXT NOT NULL,
                    send_state TEXT NOT NULL,
                    target_kind TEXT,
                    target_id TEXT,
                    claim_token_hash TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS baton_plans (
                    workspace_key TEXT NOT NULL,
                    chain_id TEXT NOT NULL DEFAULT '',
                    plan_json TEXT NOT NULL,
                    lifecycle_state TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (workspace_key, chain_id)
                );
                """
            )
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            if row is not None:
                stored_ver = int(row["value"])
                if stored_ver < 1 or stored_ver > STATE_DB_SCHEMA_VERSION:
                    conn.execute("ROLLBACK")
                    raise LeaseConflictError(
                        "INCOMPATIBLE_STATE_VERSION",
                        f"Unsupported state DB schema version: {row['value']}",
                    )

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

            existing_ho_cols = {
                str(r["name"]) for r in conn.execute("PRAGMA table_info(handoffs)").fetchall()
            }
            handoff_migrations = (
                ("lane_no", "INTEGER NOT NULL DEFAULT 0"),
                ("lane_label", "TEXT NOT NULL DEFAULT ''"),
                ("generation", "INTEGER NOT NULL DEFAULT 1"),
                ("source_conv_id", "TEXT"),
                ("source_slot", "TEXT"),
                ("claim_token_hash", "TEXT"),
                ("held", "INTEGER NOT NULL DEFAULT 0"),
                ("revoked_by", "TEXT"),
                ("parent_handoff_id", "TEXT"),
                ("extra_json", "TEXT"),
                ("owner_id", "TEXT NOT NULL DEFAULT ''"),
                ("target_conv_id", "TEXT NOT NULL DEFAULT ''"),
            )
            for col_name, col_def in handoff_migrations:
                if col_name not in existing_ho_cols:
                    conn.execute(f"ALTER TABLE handoffs ADD COLUMN {col_name} {col_def}")

            conn.execute(
                "UPDATE handoffs SET owner_id = claimed_by WHERE owner_id = '' AND claimed_by != ''"
            )
            self._migrate_baton_plans_table(conn)
            self._backfill_legacy_lanes_and_generations(conn)

            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_handoffs_ws_chain_seq_gen "
                "ON handoffs(workspace_key, chain_id, relay_seq, generation)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_handoffs_source_slot "
                "ON handoffs(workspace_key, source_conv_id, source_slot)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_handoffs_lane "
                "ON handoffs(workspace_key, lane_no, relay_seq)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_dispatch_attempts_handoff "
                "ON dispatch_attempts(handoff_id, created_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_dispatch_attempts_ws_state "
                "ON dispatch_attempts(workspace_key, send_state, updated_at)"
            )

            if row is None:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(STATE_DB_SCHEMA_VERSION),),
                )
            elif int(row["value"]) < STATE_DB_SCHEMA_VERSION:
                conn.execute(
                    "UPDATE meta SET value = ? WHERE key = 'schema_version'",
                    (str(STATE_DB_SCHEMA_VERSION),),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _migrate_baton_plans_table(self, conn: sqlite3.Connection) -> None:
        """Idempotently migrate legacy single-PK baton_plans(workspace_key) to composite PK."""
        cols_info = conn.execute("PRAGMA table_info(baton_plans)").fetchall()
        if not cols_info:
            return
        col_names = {str(r["name"]) for r in cols_info}
        pk_cols = [str(r["name"]) for r in sorted(cols_info, key=lambda r: int(r["pk"])) if int(r["pk"]) > 0]
        if "chain_id" in col_names and pk_cols == ["workspace_key", "chain_id"]:
            return
        now_iso = utc_now_iso()
        conn.execute(
            """
            CREATE TABLE baton_plans__v2 (
                workspace_key TEXT NOT NULL,
                chain_id TEXT NOT NULL DEFAULT '',
                plan_json TEXT NOT NULL,
                lifecycle_state TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (workspace_key, chain_id)
            )
            """
        )
        chain_expr = "COALESCE(chain_id, '')" if "chain_id" in col_names else "''"
        json_expr = "plan_json" if "plan_json" in col_names else "'{}'"
        state_expr = "COALESCE(lifecycle_state, 'active')" if "lifecycle_state" in col_names else "'active'"
        created_expr = f"COALESCE(created_at, '{now_iso}')" if "created_at" in col_names else f"'{now_iso}'"
        updated_expr = f"COALESCE(updated_at, '{now_iso}')" if "updated_at" in col_names else f"'{now_iso}'"
        conn.execute(
            f"""
            INSERT OR REPLACE INTO baton_plans__v2(
                workspace_key, chain_id, plan_json, lifecycle_state, created_at, updated_at
            )
            SELECT workspace_key, {chain_expr}, {json_expr}, {state_expr}, {created_expr}, {updated_expr}
            FROM baton_plans
            """
        )
        conn.execute("DROP TABLE baton_plans")
        conn.execute("ALTER TABLE baton_plans__v2 RENAME TO baton_plans")

    def _backfill_legacy_lanes_and_generations(self, conn: sqlite3.Connection) -> None:
        """Backfill lanes table and unique generations for legacy handoff rows."""
        dup_groups = conn.execute(
            """
            SELECT workspace_key, chain_id, relay_seq, generation
            FROM handoffs
            GROUP BY workspace_key, chain_id, relay_seq, generation
            HAVING COUNT(*) > 1
            """
        ).fetchall()
        for grp in dup_groups:
            rows = conn.execute(
                """
                SELECT handoff_id FROM handoffs
                WHERE workspace_key = ? AND chain_id = ? AND relay_seq = ? AND generation = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (grp["workspace_key"], grp["chain_id"], grp["relay_seq"], grp["generation"]),
            ).fetchall()
            for idx, r in enumerate(rows[1:], start=1):
                conn.execute(
                    "UPDATE handoffs SET generation = generation + ? WHERE handoff_id = ?",
                    (idx, r["handoff_id"]),
                )

        chains = conn.execute(
            """
            SELECT workspace_key, chain_id, MIN(created_at) AS first_created, MIN(rowid) AS first_rid
            FROM handoffs
            GROUP BY workspace_key, chain_id
            ORDER BY workspace_key ASC, first_created ASC, first_rid ASC
            """
        ).fetchall()
        now_iso = utc_now_iso()
        for ch in chains:
            ws = str(ch["workspace_key"])
            cid = str(ch["chain_id"])
            existing = conn.execute(
                "SELECT lane_no, lane_label FROM lanes WHERE workspace_key = ? AND chain_id = ?",
                (ws, cid),
            ).fetchone()
            if existing is None:
                next_no = int(
                    conn.execute(
                        "SELECT COALESCE(MAX(lane_no), 0) + 1 FROM lanes WHERE workspace_key = ?",
                        (ws,),
                    ).fetchone()[0]
                )
                first_ts = str(ch["first_created"] or now_iso)
                conn.execute(
                    """
                    INSERT INTO lanes(workspace_key, chain_id, lane_no, lane_label, created_at, updated_at, status)
                    VALUES(?, ?, ?, '', ?, ?, 'active')
                    """,
                    (ws, cid, next_no, first_ts, now_iso),
                )
                lane_no_val = next_no
                lane_lbl = ""
            else:
                lane_no_val = int(existing["lane_no"])
                lane_lbl = str(existing["lane_label"] or "")
            conn.execute(
                """
                UPDATE handoffs
                SET lane_no = ?, lane_label = CASE WHEN lane_label = '' THEN ? ELSE lane_label END
                WHERE workspace_key = ? AND chain_id = ? AND lane_no = 0
                """,
                (lane_no_val, lane_lbl, ws, cid),
            )

    def _ensure_lane_in_tx(
        self,
        conn: sqlite3.Connection,
        *,
        workspace_key: str,
        chain_id: str,
        lane_label: str = "",
        created_at: str | None = None,
        lane_no: int | None = None,
        status: str = "active",
    ) -> dict[str, Any]:
        if status not in LANE_STATUSES:
            raise ValidationError("INVALID_LANE_STATUS", f"Unsupported lane status: {status!r}")
        norm_label = normalize_lane_label(lane_label, max_len=MAX_LANE_LABEL_LEN)
        now_iso = utc_now_iso()
        row = conn.execute(
            "SELECT * FROM lanes WHERE workspace_key = ? AND chain_id = ?",
            (workspace_key, chain_id),
        ).fetchone()
        if row is not None:
            resolved_label = norm_label if norm_label else str(row["lane_label"] or "")
            if norm_label and norm_label != str(row["lane_label"] or ""):
                conn.execute(
                    "UPDATE lanes SET lane_label = ?, updated_at = ? WHERE workspace_key = ? AND chain_id = ?",
                    (resolved_label, now_iso, workspace_key, chain_id),
                )
                row = conn.execute(
                    "SELECT * FROM lanes WHERE workspace_key = ? AND chain_id = ?",
                    (workspace_key, chain_id),
                ).fetchone()
            return dict(row)

        if lane_no is not None:
            assigned_no = int(lane_no)
            if assigned_no < 1:
                raise ValidationError("INVALID_LANE_NO", f"lane_no must be >= 1, got {lane_no!r}")
        else:
            assigned_no = int(
                conn.execute(
                    "SELECT COALESCE(MAX(lane_no), 0) + 1 FROM lanes WHERE workspace_key = ?",
                    (workspace_key,),
                ).fetchone()[0]
            )
        ts = str(created_at or now_iso)
        try:
            conn.execute(
                """
                INSERT INTO lanes(workspace_key, chain_id, lane_no, lane_label, created_at, updated_at, status)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_key, chain_id, assigned_no, norm_label, ts, now_iso, status),
            )
        except sqlite3.IntegrityError as exc:
            raise ValidationError(
                "LANE_CONFLICT",
                f"Lane conflict for workspace={workspace_key!r} chain={chain_id!r} lane_no={assigned_no}: {exc}",
            ) from exc
        created_row = conn.execute(
            "SELECT * FROM lanes WHERE workspace_key = ? AND chain_id = ?",
            (workspace_key, chain_id),
        ).fetchone()
        return dict(created_row)

    def ensure_lane(
        self,
        workspace_key: str,
        chain_id: str,
        lane_label: str = "",
        created_at: str | None = None,
        lane_no: int | None = None,
        *,
        status: str = "active",
    ) -> dict[str, Any]:
        """Atomically allocate or update a workspace-scoped short lane number."""
        if not workspace_key or not chain_id:
            raise ValidationError("INVALID_LANE_KEY", "workspace_key and chain_id must be non-empty.")
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lane = self._ensure_lane_in_tx(
                conn,
                workspace_key=workspace_key,
                chain_id=chain_id,
                lane_label=lane_label,
                created_at=created_at,
                lane_no=lane_no,
                status=status,
            )
            conn.execute("COMMIT")
            return lane
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def get_lane(
        self,
        workspace_key: str,
        *,
        chain_id: str | None = None,
        lane_no: int | None = None,
    ) -> dict[str, Any] | None:
        """Fetch a lane row by chain_id or lane_no within workspace_key."""
        conn = self._connect()
        try:
            if chain_id is not None:
                row = conn.execute(
                    "SELECT * FROM lanes WHERE workspace_key = ? AND chain_id = ?",
                    (workspace_key, chain_id),
                ).fetchone()
            elif lane_no is not None:
                row = conn.execute(
                    "SELECT * FROM lanes WHERE workspace_key = ? AND lane_no = ?",
                    (workspace_key, int(lane_no)),
                ).fetchone()
            else:
                return None
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def list_lanes(self, workspace_key: str, *, include_inactive: bool = True) -> list[dict[str, Any]]:
        """List all lanes for workspace_key ordered by lane_no ascending."""
        conn = self._connect()
        try:
            if include_inactive:
                rows = conn.execute(
                    "SELECT * FROM lanes WHERE workspace_key = ? ORDER BY lane_no ASC",
                    (workspace_key,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM lanes WHERE workspace_key = ? AND status = 'active' ORDER BY lane_no ASC",
                    (workspace_key,),
                ).fetchall()
            return [dict(r) for r in rows]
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
    def get_latest_handoff_record(
        self,
        *,
        workspace_key: str,
        chain_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return the most recently created handoff record within workspace_key (or chain_id)."""
        conn = self._connect()
        try:
            if chain_id:
                row = conn.execute(
                    "SELECT * FROM handoffs WHERE workspace_key = ? AND chain_id = ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (workspace_key, chain_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM handoffs WHERE workspace_key = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (workspace_key,),
                ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def get_active_in_progress_handoff(
        self,
        *,
        workspace_key: str,
        source_conv_id: str | None = None,
        chain_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return an active claimed/in_progress handoff scoped by source_conv_id or chain_id."""
        conn = self._connect()
        try:
            if source_conv_id:
                if chain_id:
                    row = conn.execute(
                        """
                        SELECT * FROM handoffs
                        WHERE workspace_key = ? AND chain_id = ?
                          AND status IN ('in_progress', 'claimed')
                          AND (owner_id = ? OR claimed_by = ? OR target_conv_id = ?)
                        ORDER BY created_at DESC, rowid DESC LIMIT 1
                        """,
                        (workspace_key, chain_id, source_conv_id, source_conv_id, source_conv_id),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT * FROM handoffs
                        WHERE workspace_key = ?
                          AND status IN ('in_progress', 'claimed')
                          AND (owner_id = ? OR claimed_by = ? OR target_conv_id = ?)
                        ORDER BY created_at DESC, rowid DESC LIMIT 1
                        """,
                        (workspace_key, source_conv_id, source_conv_id, source_conv_id),
                    ).fetchone()
            elif chain_id:
                row = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND chain_id = ?
                      AND status IN ('in_progress', 'claimed')
                    ORDER BY relay_seq DESC, generation DESC, rowid DESC LIMIT 1
                    """,
                    (workspace_key, chain_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND status IN ('in_progress', 'claimed')
                    ORDER BY created_at DESC, rowid DESC LIMIT 1
                    """,
                    (workspace_key,),
                ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def get_next_seq_for_chain(self, workspace_key: str, chain_id: str) -> int:
        """Return COALESCE(MAX(relay_seq), 0) + 1 for a given (workspace_key, chain_id)."""
        conn = self._connect()
        try:
            val = conn.execute(
                "SELECT COALESCE(MAX(relay_seq), 0) + 1 FROM handoffs WHERE workspace_key = ? AND chain_id = ?",
                (workspace_key, chain_id),
            ).fetchone()[0]
            return int(val)
        finally:
            conn.close()

    def get_source_slot_record(
        self,
        *,
        workspace_key: str,
        source_conv_id: str,
        source_slot: str | None = None,
    ) -> dict[str, Any] | None:
        """Return the newest non-revoked handoff for (workspace_key, source_conv_id, source_slot)."""
        slot = (source_slot or "").strip() or "default"
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT * FROM handoffs
                WHERE workspace_key = ? AND source_conv_id = ? AND source_slot = ?
                  AND status NOT IN ('revoked', 'cancelled', 'failed')
                ORDER BY generation DESC, rowid DESC LIMIT 1
                """,
                (workspace_key, source_conv_id, slot),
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
        lane_label: str = "",
        lane_no: int | None = None,
        generation: int | None = None,
        source_conv_id: str | None = None,
        source_slot: str | None = None,
        claim_token_hash: str | None = None,
        held: bool = False,
        parent_handoff_id: str | None = None,
        target_conv_id: str | None = None,
        owner_id: str | None = None,
        extra_json: dict[str, Any] | str | None = None,
        supersede_prev: bool = False,
        ordered_snapshot_name: bool = False,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        """Persist immutable snapshot + manifest exclusively and register status atomically."""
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
        now_iso = str(created_at or utc_now_iso())
        norm_source_conv = (source_conv_id or "").strip() or None
        norm_source_slot = ((source_slot or "").strip() or "default") if norm_source_conv else None
        norm_target_conv = (target_conv_id or "").strip()
        norm_owner = (owner_id or "").strip()
        norm_tok_hash = (claim_token_hash or "").strip() or None
        norm_parent = (parent_handoff_id or "").strip() or None
        if extra_json is None:
            extra_str: str | None = None
        elif isinstance(extra_json, str):
            extra_str = extra_json
        else:
            extra_str = json.dumps(extra_json, ensure_ascii=True, sort_keys=True)

        ws_dir = self.snapshots_dir / workspace_key
        written_files: list[Path] = []
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            resolved_chain_id = chain_id
            resolved_seq = int(relay_seq)
            resolved_gen = int(generation) if generation is not None else 1
            revoked_prev_id: str | None = None

            if norm_source_conv is not None:
                prev_slot = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND source_conv_id = ? AND source_slot = ?
                      AND status NOT IN ('revoked', 'cancelled', 'failed')
                    ORDER BY generation DESC, rowid DESC LIMIT 1
                    """,
                    (workspace_key, norm_source_conv, norm_source_slot),
                ).fetchone()
                if prev_slot is not None:
                    prev_status = str(prev_slot["status"])
                    prev_hid = str(prev_slot["handoff_id"])
                    if not supersede_prev:
                        raise ValidationError(
                            "DUPLICATE_SOURCE_SLOT",
                            (
                                f"Active handoff {prev_hid!r} already exists for source_conv_id={norm_source_conv!r} "
                                f"and source_slot={norm_source_slot!r}; pass --supersede-prev or use a new --source-slot."
                            ),
                            {
                                "existing_handoff_id": prev_hid,
                                "status": prev_status,
                                "chain_id": str(prev_slot["chain_id"]),
                                "seq": int(prev_slot["relay_seq"]),
                                "lane_no": int(prev_slot["lane_no"]),
                            },
                        )
                    if prev_status != "ready":
                        raise SupersedeAlreadyClaimedError(
                            (
                                f"Cannot supersede handoff {prev_hid!r}: already in state {prev_status!r} "
                                f"(owner={prev_slot['owner_id'] or prev_slot['claimed_by'] or 'unknown'})."
                            ),
                            {
                                "claimed_handoff_id": prev_hid,
                                "owner_id": str(prev_slot["owner_id"] or prev_slot["claimed_by"] or ""),
                                "chain_id": str(prev_slot["chain_id"]),
                                "seq": int(prev_slot["relay_seq"]),
                                "relay_seq": int(prev_slot["relay_seq"]),
                                "lane_no": int(prev_slot["lane_no"]),
                                "status": prev_status,
                            },
                        )
                    # Atomic in-place revocation and generation bump
                    cur_rev = conn.execute(
                        """
                        UPDATE handoffs
                        SET status = 'revoked', revoked_by = ?
                        WHERE handoff_id = ? AND workspace_key = ? AND status = 'ready'
                        """,
                        (handoff_id, prev_hid, workspace_key),
                    )
                    if cur_rev.rowcount != 1:
                        raise SupersedeAlreadyClaimedError(
                            f"Handoff {prev_hid!r} was claimed concurrently before supersede.",
                            {
                                "claimed_handoff_id": prev_hid,
                                "owner_id": str(prev_slot["owner_id"] or prev_slot["claimed_by"] or ""),
                                "chain_id": str(prev_slot["chain_id"]),
                                "seq": int(prev_slot["relay_seq"]),
                                "relay_seq": int(prev_slot["relay_seq"]),
                            },
                        )
                    revoked_prev_id = prev_hid
                    resolved_chain_id = str(prev_slot["chain_id"])
                    resolved_seq = int(prev_slot["relay_seq"])
                    resolved_gen = int(prev_slot["generation"]) + 1
                    if norm_parent is None and prev_slot["parent_handoff_id"]:
                        norm_parent = str(prev_slot["parent_handoff_id"])

            lane_row = self._ensure_lane_in_tx(
                conn,
                workspace_key=workspace_key,
                chain_id=resolved_chain_id,
                lane_label=lane_label,
                created_at=now_iso,
                lane_no=lane_no,
            )
            resolved_lane_no = int(lane_row["lane_no"])
            resolved_lane_label = str(lane_row["lane_label"] or "")

            ordered_name = build_ordered_snapshot_name(resolved_lane_no, resolved_seq, handoff_id)
            if ordered_snapshot_name:
                snap_rel = f"snapshots/{workspace_key}/{ordered_name}"
                manifest_rel = f"snapshots/{workspace_key}/{ordered_name[:-3]}.manifest.json"
            else:
                snap_rel = f"snapshots/{workspace_key}/{handoff_id}.md"
                manifest_rel = f"snapshots/{workspace_key}/{handoff_id}.manifest.json"

            snap_target = self.state_dir / snap_rel
            manifest_target = self.state_dir / manifest_rel
            _atomic_write_exclusive(snap_target, snap_bytes)
            written_files.append(snap_target)
            _atomic_write_exclusive(manifest_target, manifest_bytes)
            written_files.append(manifest_target)

            conn.execute(
                """
                INSERT INTO handoffs(
                    handoff_id, workspace_key, chain_id, relay_seq, status,
                    snapshot_rel_path, manifest_rel_path, snapshot_sha256, manifest_sha256,
                    snapshot_bytes, created_at, claimed_by, claimed_at, superseded_by,
                    lane_no, lane_label, generation, source_conv_id, source_slot,
                    claim_token_hash, held, revoked_by, parent_handoff_id, extra_json,
                    owner_id, target_conv_id
                ) VALUES(
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, '', '',
                    ?, ?, ?, ?, ?,
                    ?, ?, NULL, ?, ?,
                    ?, ?
                )
                """,
                (
                    handoff_id,
                    workspace_key,
                    resolved_chain_id,
                    resolved_seq,
                    status,
                    snap_rel,
                    manifest_rel,
                    snap_sha,
                    manifest_sha,
                    len(snap_bytes),
                    now_iso,
                    norm_owner,
                    resolved_lane_no,
                    resolved_lane_label,
                    resolved_gen,
                    norm_source_conv,
                    norm_source_slot,
                    norm_tok_hash,
                    1 if held else 0,
                    norm_parent,
                    extra_str,
                    norm_owner,
                    norm_target_conv,
                ),
            )
            if supersede_handoff_id:
                conn.execute(
                    """
                    UPDATE handoffs
                    SET status = 'superseded', superseded_by = ?
                    WHERE handoff_id = ? AND workspace_key = ? AND chain_id = ?
                      AND status IN ('in_progress', 'claimed')
                    """,
                    (handoff_id, supersede_handoff_id, workspace_key, resolved_chain_id),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            for fp in written_files:
                _unlink_quiet(to_win_long_path(fp))
            raise
        finally:
            conn.close()

        # Update read-only human preview view ONLY after atomic DB commit succeeds
        _atomic_write_view(ws_dir / "latest.md", snap_bytes)

        return {
            "handoff_id": handoff_id,
            "workspace_key": workspace_key,
            "chain_id": resolved_chain_id,
            "relay_seq": resolved_seq,
            "seq": resolved_seq,
            "lane_no": resolved_lane_no,
            "lane_label": resolved_lane_label,
            "generation": resolved_gen,
            "short_ref": format_short_ref(
                resolved_lane_no,
                resolved_seq,
                resolved_gen,
                include_gen=(resolved_gen > 1),
            ),
            "status": status,
            "held": bool(held),
            "superseded_handoff_id": supersede_handoff_id,
            "revoked_handoff_id": revoked_prev_id,
            "parent_handoff_id": norm_parent,
            "source_conv_id": norm_source_conv,
            "source_slot": norm_source_slot,
            "ordered_snapshot_name": ordered_name,
            "snapshot_sha256": snap_sha,
            "manifest_sha256": manifest_sha,
            "snapshot_bytes": len(snap_bytes),
            "snapshot_path": str(self.state_dir / snap_rel),
            "manifest_path": str(self.state_dir / manifest_rel),
            "created_at": now_iso,
        }

    def _row_mode(self, row: sqlite3.Row | dict[str, Any]) -> str:
        raw_extra = row["extra_json"] if "extra_json" in row.keys() else None
        if raw_extra:
            try:
                parsed = json.loads(str(raw_extra))
                if isinstance(parsed, dict) and parsed.get("relay_mode"):
                    return str(parsed["relay_mode"])
                if isinstance(parsed, dict) and parsed.get("mode"):
                    return str(parsed["mode"])
            except (ValueError, TypeError):
                pass
        return "continue"

    def _build_candidate_summary(
        self,
        row: sqlite3.Row | dict[str, Any],
        *,
        now_epoch: float,
    ) -> dict[str, Any]:
        lane_no = int(row["lane_no"] or 0)
        seq = int(row["relay_seq"] or 0)
        gen = int(row["generation"] or 1)
        label = str(row["lane_label"] or "")
        created_ep = parse_iso_to_epoch(str(row["created_at"] or ""))
        age_sec = max(0.0, now_epoch - created_ep) if created_ep is not None else 0.0
        short_ref = format_short_ref(lane_no, seq, gen, include_gen=(gen > 1))
        rec_cmd = f"baton resume --ref L{lane_no}" if lane_no > 0 else f"baton resume --id {row['handoff_id']}"
        return {
            "handoff_id": str(row["handoff_id"]),
            "chain_id": str(row["chain_id"]),
            "lane_no": lane_no,
            "lane_label": label,
            "seq": seq,
            "relay_seq": seq,
            "generation": gen,
            "short_ref": short_ref,
            "mode": self._row_mode(row),
            "status": str(row["status"]),
            "held": bool(int(row["held"] or 0)),
            "age_sec": round(age_sec, 1),
            "age": format_age_short(age_sec),
            "created_at": str(row["created_at"] or ""),
            "recommended_cmd": rec_cmd,
        }

    def _build_ambiguous_details(
        self,
        rows: list[sqlite3.Row],
        *,
        now_epoch: float,
        folded_stale_count: int = 0,
    ) -> tuple[str, dict[str, Any]]:
        ordered = sorted(
            rows,
            key=lambda r: (
                int(r["lane_no"] or 999999),
                -int(r["relay_seq"] or 0),
                -int(r["generation"] or 1),
            ),
        )
        candidates = [self._build_candidate_summary(r, now_epoch=now_epoch) for r in ordered]
        grouped: list[dict[str, Any]] = []
        by_lane: dict[int, dict[str, Any]] = {}
        for cand in candidates:
            lno = cand["lane_no"]
            if lno not in by_lane:
                grp = {
                    "lane_no": lno,
                    "lane_ref": f"L{lno}" if lno > 0 else "L0",
                    "lane_label": cand["lane_label"],
                    "candidates": [],
                }
                by_lane[lno] = grp
                grouped.append(grp)
            by_lane[lno]["candidates"].append(cand)
        lines = [
            f"{c['short_ref']} [{c['lane_label'] or '-'}] mode={c['mode']} status={c['status']} "
            f"age={c['age']} -> {c['recommended_cmd']}"
            for c in candidates
        ]
        msg = (
            f"Multiple ready handoffs ({len(candidates)}) exist for this worktree; "
            f"pass --ref L<n> or --id explicitly."
        )
        details: dict[str, Any] = {
            "candidate_ids": [c["handoff_id"] for c in candidates],
            "candidates": candidates,
            "lanes": grouped,
            "folded_stale_count": folded_stale_count,
            "formatted_candidates": "\n".join(lines),
        }
        return msg, details

    def resolve_handoff_record(
        self,
        *,
        workspace_key: str,
        handoff_id: str | None = None,
        chain_id: str | None = None,
        ref: str | None = None,
        claimer_id: str | None = None,
        owner_id: str | None = None,
        stale_ready_ttl_sec: float | None = DEFAULT_STALE_READY_TTL_SEC,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Resolve a handoff record within workspace_key with strict multi-lane priority."""
        actor = (owner_id if owner_id is not None else claimer_id) or ""
        actor = actor.strip()
        now_epoch = time.time() if now_ts is None else float(now_ts)

        resolved_hid = (handoff_id or "").strip() or None
        resolved_cid = (chain_id or "").strip() or None
        resolved_ref = (ref or "").strip() or None

        if resolved_ref and resolved_hid is None and resolved_ref.startswith("ho_"):
            resolved_hid = resolved_ref
            resolved_ref = None
        elif resolved_ref and resolved_cid is None and resolved_ref.startswith("chain_"):
            resolved_cid = resolved_ref
            resolved_ref = None

        conn = self._connect()
        try:
            # 1. Explicit handoff_id always wins (ignores staleness folding)
            if resolved_hid:
                row = conn.execute(
                    "SELECT * FROM handoffs WHERE handoff_id = ? AND workspace_key = ?",
                    (resolved_hid, workspace_key),
                ).fetchone()
                if row is None:
                    raise ValidationError(
                        "HANDOFF_NOT_FOUND",
                        f"Handoff {resolved_hid!r} not found for this worktree.",
                        {"handoff_id": resolved_hid},
                    )
                return dict(row)

            # 2. Explicit chain_id
            if resolved_cid:
                row = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND chain_id = ? AND status = 'ready'
                    ORDER BY relay_seq DESC, generation DESC, rowid DESC LIMIT 1
                    """,
                    (workspace_key, resolved_cid),
                ).fetchone()
                if row is None and actor:
                    row = conn.execute(
                        """
                        SELECT * FROM handoffs
                        WHERE workspace_key = ? AND chain_id = ?
                          AND status IN ('claimed', 'in_progress')
                          AND (owner_id = ? OR claimed_by = ?)
                        ORDER BY relay_seq DESC, generation DESC, rowid DESC LIMIT 1
                        """,
                        (workspace_key, resolved_cid, actor, actor),
                    ).fetchone()
                if row is None:
                    raise ValidationError(
                        "HANDOFF_NOT_FOUND",
                        f"No ready handoff found for chain {resolved_cid!r}.",
                        {"chain_id": resolved_cid},
                    )
                return dict(row)

            # 3-5. --ref L<n>#<s> -> L<n> -> <lane_label>
            if resolved_ref:
                parsed = parse_short_ref(resolved_ref)
                if parsed is not None and parsed["kind"] == "lane_seq":
                    lno = int(parsed["lane_no"])
                    seq = int(parsed["seq"])
                    gen = parsed.get("generation")
                    if gen is not None:
                        row = conn.execute(
                            """
                            SELECT * FROM handoffs
                            WHERE workspace_key = ? AND lane_no = ? AND relay_seq = ? AND generation = ?
                            LIMIT 1
                            """,
                            (workspace_key, lno, seq, int(gen)),
                        ).fetchone()
                    else:
                        row = conn.execute(
                            """
                            SELECT * FROM handoffs
                            WHERE workspace_key = ? AND lane_no = ? AND relay_seq = ?
                              AND status != 'revoked'
                            ORDER BY generation DESC, rowid DESC LIMIT 1
                            """,
                            (workspace_key, lno, seq),
                        ).fetchone()
                        if row is None:
                            row = conn.execute(
                                """
                                SELECT * FROM handoffs
                                WHERE workspace_key = ? AND lane_no = ? AND relay_seq = ?
                                ORDER BY generation DESC, rowid DESC LIMIT 1
                                """,
                                (workspace_key, lno, seq),
                            ).fetchone()
                    if row is None:
                        raise ValidationError(
                            "HANDOFF_NOT_FOUND",
                            f"Handoff reference {resolved_ref!r} not found for this worktree.",
                            {"ref": resolved_ref},
                        )
                    return dict(row)

                if parsed is not None and parsed["kind"] == "lane":
                    lno = int(parsed["lane_no"])
                    row = conn.execute(
                        """
                        SELECT * FROM handoffs
                        WHERE workspace_key = ? AND lane_no = ? AND status = 'ready'
                        ORDER BY relay_seq DESC, generation DESC, rowid DESC LIMIT 1
                        """,
                        (workspace_key, lno),
                    ).fetchone()
                    if row is None and actor:
                        row = conn.execute(
                            """
                            SELECT * FROM handoffs
                            WHERE workspace_key = ? AND lane_no = ?
                              AND status IN ('claimed', 'in_progress')
                              AND (owner_id = ? OR claimed_by = ?)
                            ORDER BY relay_seq DESC, generation DESC, rowid DESC LIMIT 1
                            """,
                            (workspace_key, lno, actor, actor),
                        ).fetchone()
                    if row is None:
                        raise ValidationError(
                            "HANDOFF_NOT_FOUND",
                            f"No ready handoff found in lane L{lno}.",
                            {"ref": resolved_ref, "lane_no": lno},
                        )
                    return dict(row)

                # Label match among active ready lane heads
                ready_rows = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND status = 'ready'
                    ORDER BY relay_seq DESC, generation DESC, rowid DESC
                    """,
                    (workspace_key,),
                ).fetchall()
                heads_by_chain: dict[str, sqlite3.Row] = {}
                for r in ready_rows:
                    cid = str(r["chain_id"])
                    if cid not in heads_by_chain:
                        heads_by_chain[cid] = r
                needle = resolved_ref.lower()
                exact = [r for r in heads_by_chain.values() if str(r["lane_label"] or "").strip().lower() == needle]
                matches = exact or [
                    r for r in heads_by_chain.values() if needle in str(r["lane_label"] or "").strip().lower()
                ]
                if not matches:
                    raise ValidationError(
                        "HANDOFF_NOT_FOUND",
                        f"No ready lane matching label {resolved_ref!r} found for this worktree.",
                        {"ref": resolved_ref},
                    )
                if len(matches) > 1:
                    msg, details = self._build_ambiguous_details(matches, now_epoch=now_epoch)
                    raise AmbiguousHandoffError(msg, details)
                return dict(matches[0])

            # 6. Bare resume: trusted runtime target match first
            if actor:
                targeted = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND status = 'ready' AND target_conv_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    """,
                    (workspace_key, actor),
                ).fetchall()
                if len(targeted) == 1:
                    return dict(targeted[0])
                if not targeted:
                    att_rows = conn.execute(
                        """
                        SELECT DISTINCT h.*
                        FROM handoffs h
                        JOIN dispatch_attempts a ON a.handoff_id = h.handoff_id
                        WHERE h.workspace_key = ? AND h.status = 'ready'
                          AND a.target_id = ?
                          AND a.send_state IN ('queued', 'reserved', 'sending', 'ack')
                        ORDER BY h.created_at DESC, h.rowid DESC
                        """,
                        (workspace_key, actor),
                    ).fetchall()
                    if len(att_rows) == 1:
                        return dict(att_rows[0])

            # Gather ready lane heads, excluding those explicitly targeted to another session
            all_ready = conn.execute(
                """
                SELECT * FROM handoffs
                WHERE workspace_key = ? AND status = 'ready'
                ORDER BY relay_seq DESC, generation DESC, rowid DESC
                """,
                (workspace_key,),
            ).fetchall()
            chain_heads: dict[str, sqlite3.Row] = {}
            for r in all_ready:
                cid = str(r["chain_id"])
                if cid not in chain_heads:
                    chain_heads[cid] = r

            # Check acknowledged dispatch targets so another session's targeted baton is not stolen bare
            ack_targets: dict[str, set[str]] = {}
            if chain_heads:
                att_ack = conn.execute(
                    """
                    SELECT handoff_id, target_id FROM dispatch_attempts
                    WHERE workspace_key = ? AND send_state = 'ack'
                      AND target_id IS NOT NULL AND target_id != ''
                    """,
                    (workspace_key,),
                ).fetchall()
                for ar in att_ack:
                    ack_targets.setdefault(str(ar["handoff_id"]), set()).add(str(ar["target_id"]))

            eligible: list[sqlite3.Row] = []
            for r in chain_heads.values():
                t_conv = str(r["target_conv_id"] or "").strip()
                if t_conv and t_conv != actor:
                    continue
                t_acks = ack_targets.get(str(r["handoff_id"]), set())
                if t_acks and actor not in t_acks:
                    continue
                eligible.append(r)

            fresh: list[sqlite3.Row] = []
            stale: list[sqlite3.Row] = []
            ttl = None if (stale_ready_ttl_sec is None or float(stale_ready_ttl_sec) <= 0) else float(stale_ready_ttl_sec)
            for r in eligible:
                if int(r["held"] or 0) == 1 or ttl is None:
                    fresh.append(r)
                    continue
                created_ep = parse_iso_to_epoch(str(r["created_at"] or ""))
                age = (now_epoch - created_ep) if created_ep is not None else 0.0
                if age <= ttl:
                    fresh.append(r)
                else:
                    stale.append(r)

            if not fresh:
                details_nf: dict[str, Any] = {"folded_stale_count": len(stale)}
                if stale:
                    details_nf["stale_candidate_ids"] = [str(r["handoff_id"]) for r in stale]
                raise ValidationError(
                    "HANDOFF_NOT_FOUND",
                    "No fresh ready handoff found for this worktree."
                    if stale
                    else "No ready handoff found for this worktree.",
                    details_nf,
                )
            if len(fresh) > 1:
                msg, details = self._build_ambiguous_details(
                    fresh, now_epoch=now_epoch, folded_stale_count=len(stale)
                )
                raise AmbiguousHandoffError(msg, details)
            return dict(fresh[0])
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
        claimer_id: str | None = None,
        owner_id: str | None = None,
        claim_token: str | None = None,
        allow_manual_override: bool = False,
        target_status: str = "in_progress",
        stale_ready_ttl_sec: float | None = DEFAULT_STALE_READY_TTL_SEC,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Atomically claim a ready handoff, supporting idempotent same-owner replay and token check."""
        if owner_id is not None and claimer_id is not None and owner_id != claimer_id:
            raise ValidationError(
                "CONFLICTING_OWNER_ID",
                "owner_id and claimer_id must match when both are provided.",
            )
        actor = (owner_id if owner_id is not None else claimer_id) or ""
        actor = actor.strip()
        if target_status not in ("claimed", "in_progress"):
            raise ValidationError("INVALID_TARGET_STATUS", f"Unsupported claim status: {target_status!r}")
        if now_ts is not None:
            now_epoch = float(now_ts)
            now_iso = datetime.fromtimestamp(now_epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            now_epoch = time.time()
            now_iso = utc_now_iso()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM handoffs WHERE handoff_id = ? AND workspace_key = ?",
                (handoff_id, workspace_key),
            ).fetchone()
            if row is None:
                raise ValidationError("HANDOFF_NOT_FOUND", f"Handoff {handoff_id!r} not found.")

            status = str(row["status"])
            existing_owner = str(row["owner_id"] or row["claimed_by"] or "").strip()

            if status == "revoked":
                raise SupersededRevokedError(
                    f"Handoff {handoff_id!r} was revoked by newer generation ({row['revoked_by'] or 'unknown'}).",
                    {
                        "handoff_id": handoff_id,
                        "status": status,
                        "revoked_by": str(row["revoked_by"] or ""),
                        "chain_id": str(row["chain_id"]),
                        "seq": int(row["relay_seq"]),
                        "generation": int(row["generation"]),
                    },
                )

            if status in ("claimed", "in_progress"):
                if actor and existing_owner == actor:
                    conn.execute("COMMIT")
                    return {
                        "handoff_id": handoff_id,
                        "workspace_key": workspace_key,
                        "chain_id": str(row["chain_id"]),
                        "relay_seq": int(row["relay_seq"]),
                        "seq": int(row["relay_seq"]),
                        "lane_no": int(row["lane_no"] or 0),
                        "lane_label": str(row["lane_label"] or ""),
                        "generation": int(row["generation"] or 1),
                        "status": status,
                        "claimed_by": existing_owner,
                        "owner_id": existing_owner,
                        "claimed_at": str(row["claimed_at"]),
                        "idempotent_replay": True,
                    }
                raise AlreadyClaimedError(
                    f"Handoff {handoff_id!r} is already owned by {existing_owner or 'another session'} ({status}).",
                    {
                        "handoff_id": handoff_id,
                        "status": status,
                        "claimed_by": existing_owner,
                        "owner_id": existing_owner,
                        "claimed_at": str(row["claimed_at"]),
                    },
                )

            if status != "ready":
                raise AlreadyClaimedError(
                    f"Handoff {handoff_id!r} cannot be claimed in state {status!r}.",
                    {
                        "handoff_id": handoff_id,
                        "status": status,
                        "claimed_by": existing_owner,
                        "owner_id": existing_owner,
                        "claimed_at": str(row["claimed_at"]),
                    },
                )

            # One-time claim token enforcement if protected on handoffs or dispatch_attempts
            valid_hashes: set[str] = set()
            row_hash = str(row["claim_token_hash"] or "").strip()
            if row_hash:
                valid_hashes.add(row_hash)
            att_hash_rows = conn.execute(
                """
                SELECT claim_token_hash FROM dispatch_attempts
                WHERE handoff_id = ? AND claim_token_hash IS NOT NULL AND claim_token_hash != ''
                """,
                (handoff_id,),
            ).fetchall()
            for ahr in att_hash_rows:
                valid_hashes.add(str(ahr["claim_token_hash"]).strip())

            if valid_hashes:
                if claim_token is not None:
                    actual_hash = hash_claim_token(claim_token)
                    if actual_hash not in valid_hashes:
                        raise ValidationError(
                            "INVALID_CLAIM_TOKEN",
                            f"Provided claim_token does not match handoff {handoff_id!r}.",
                            {"handoff_id": handoff_id},
                        )
                elif not allow_manual_override:
                    raise ValidationError(
                        "CLAIM_TOKEN_REQUIRED",
                        (
                            f"Handoff {handoff_id!r} is protected by a one-time claim token; "
                            "pass --claim-token or explicit manual override."
                        ),
                        {"handoff_id": handoff_id},
                    )

            cur = conn.execute(
                """
                UPDATE handoffs
                SET status = ?, claimed_by = ?, owner_id = ?, claimed_at = ?,
                    target_conv_id = CASE WHEN target_conv_id = '' THEN ? ELSE target_conv_id END
                WHERE handoff_id = ? AND workspace_key = ? AND status = 'ready'
                """,
                (target_status, actor, actor, now_iso, actor, handoff_id, workspace_key),
            )
            if cur.rowcount != 1:
                raise AlreadyClaimedError(
                    f"Handoff {handoff_id!r} was claimed concurrently.",
                    {"handoff_id": handoff_id},
                )
            conn.execute("COMMIT")
            created_ep = parse_iso_to_epoch(str(row["created_at"] or ""))
            is_stale = bool(
                stale_ready_ttl_sec is not None
                and float(stale_ready_ttl_sec) > 0
                and int(row["held"] or 0) == 0
                and created_ep is not None
                and (now_epoch - created_ep) > float(stale_ready_ttl_sec)
            )
            return {
                "handoff_id": handoff_id,
                "workspace_key": workspace_key,
                "chain_id": str(row["chain_id"]),
                "relay_seq": int(row["relay_seq"]),
                "seq": int(row["relay_seq"]),
                "lane_no": int(row["lane_no"] or 0),
                "lane_label": str(row["lane_label"] or ""),
                "generation": int(row["generation"] or 1),
                "status": target_status,
                "claimed_by": actor,
                "owner_id": actor,
                "claimed_at": now_iso,
                "idempotent_replay": False,
                "was_stale": is_stale,
            }
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def supersede_chain_predecessors(
        self,
        *,
        workspace_key: str,
        chain_id: str,
        superseded_by: str,
        exclude_handoff_id: str | None = None,
    ) -> int:
        """Mark prior active/ready records in the SAME chain_id as superseded (never sibling chains)."""
        excl = exclude_handoff_id or superseded_by
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """
                UPDATE handoffs
                SET status = 'superseded', superseded_by = ?
                WHERE workspace_key = ? AND chain_id = ?
                  AND handoff_id != ?
                  AND status IN ('ready', 'claimed', 'in_progress')
                """,
                (superseded_by, workspace_key, chain_id, excl),
            )
            count = int(cur.rowcount)
            conn.execute("COMMIT")
            return count
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def list_handoffs(
        self,
        workspace_key: str,
        *,
        chain_id: str | None = None,
        lane_no: int | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List handoffs for workspace_key with optional chain/lane/status filters."""
        clauses = ["workspace_key = ?"]
        params: list[Any] = [workspace_key]
        if chain_id is not None:
            clauses.append("chain_id = ?")
            params.append(chain_id)
        if lane_no is not None:
            clauses.append("lane_no = ?")
            params.append(int(lane_no))
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        params.append(max(1, int(limit)))
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM handoffs WHERE {' AND '.join(clauses)} "
                "ORDER BY lane_no ASC, relay_seq DESC, generation DESC, rowid DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_workspace_status_grouped(
        self,
        workspace_key: str,
        *,
        stale_ready_ttl_sec: float | None = DEFAULT_STALE_READY_TTL_SEC,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Return lanes grouped by lane_no ascending with active heads and staleness flags."""
        now_epoch = time.time() if now_ts is None else float(now_ts)
        ttl = None if (stale_ready_ttl_sec is None or float(stale_ready_ttl_sec) <= 0) else float(stale_ready_ttl_sec)
        conn = self._connect()
        try:
            lane_rows = conn.execute(
                "SELECT * FROM lanes WHERE workspace_key = ? ORDER BY lane_no ASC",
                (workspace_key,),
            ).fetchall()
            grouped_lanes: list[dict[str, Any]] = []
            for lr in lane_rows:
                cid = str(lr["chain_id"])
                ho_rows = conn.execute(
                    """
                    SELECT * FROM handoffs
                    WHERE workspace_key = ? AND chain_id = ?
                    ORDER BY relay_seq DESC, generation DESC, rowid DESC
                    """,
                    (workspace_key, cid),
                ).fetchall()
                head = None
                for hr in ho_rows:
                    if str(hr["status"]) != "revoked":
                        head = self._build_candidate_summary(hr, now_epoch=now_epoch)
                        head["stale"] = bool(
                            head["status"] == "ready"
                            and not head["held"]
                            and ttl is not None
                            and head["age_sec"] > ttl
                        )
                        break
                grouped_lanes.append(
                    {
                        "lane_no": int(lr["lane_no"]),
                        "lane_ref": f"L{int(lr['lane_no'])}",
                        "lane_label": str(lr["lane_label"] or ""),
                        "chain_id": cid,
                        "status": str(lr["status"]),
                        "handoff_count": len(ho_rows),
                        "latest": head,
                    }
                )
            return {
                "workspace_key": workspace_key,
                "lane_count": len(grouped_lanes),
                "lanes": grouped_lanes,
            }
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

    # --- Domain 5: Orthogonal Dispatch Attempts ---
    def create_dispatch_attempt(
        self,
        *,
        handoff_id: str,
        workspace_key: str,
        channel: str,
        send_state: str = "queued",
        generation: int = 1,
        target_kind: str | None = None,
        target_id: str | None = None,
        claim_token_hash: str | None = None,
        error: str | None = None,
        attempt_id: str | None = None,
    ) -> dict[str, Any]:
        """Record an orthogonal dispatch attempt without mutating handoff ownership."""
        if send_state not in DISPATCH_SEND_STATES:
            raise ValidationError(
                "INVALID_SEND_STATE",
                f"Unsupported dispatch send_state: {send_state!r}",
            )
        if not handoff_id or not workspace_key or not channel:
            raise ValidationError(
                "INVALID_DISPATCH_ATTEMPT",
                "handoff_id, workspace_key, and channel must be non-empty.",
            )
        att_id = (attempt_id or "").strip() or f"att_{secrets.token_hex(8)}"
        now_iso = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO dispatch_attempts(
                    attempt_id, handoff_id, workspace_key, generation, channel,
                    send_state, target_kind, target_id, claim_token_hash, error,
                    created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    att_id,
                    handoff_id,
                    workspace_key,
                    int(generation),
                    channel,
                    send_state,
                    target_kind,
                    target_id,
                    claim_token_hash,
                    error,
                    now_iso,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM dispatch_attempts WHERE attempt_id = ?",
                (att_id,),
            ).fetchone()
            conn.execute("COMMIT")
            return dict(row)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def update_dispatch_attempt(
        self,
        attempt_id: str,
        *,
        send_state: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
        claim_token_hash: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Update dispatch_attempts ONLY. Never mutates handoffs.owner_id or status."""
        if send_state is not None and send_state not in DISPATCH_SEND_STATES:
            raise ValidationError(
                "INVALID_SEND_STATE",
                f"Unsupported dispatch send_state: {send_state!r}",
            )
        now_iso = utc_now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM dispatch_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            if existing is None:
                raise ValidationError(
                    "DISPATCH_ATTEMPT_NOT_FOUND",
                    f"Dispatch attempt {attempt_id!r} not found.",
                    {"attempt_id": attempt_id},
                )
            new_state = send_state if send_state is not None else str(existing["send_state"])
            new_kind = target_kind if target_kind is not None else existing["target_kind"]
            new_target = target_id if target_id is not None else existing["target_id"]
            new_tok = claim_token_hash if claim_token_hash is not None else existing["claim_token_hash"]
            new_err = error if error is not None else existing["error"]
            conn.execute(
                """
                UPDATE dispatch_attempts
                SET send_state = ?, target_kind = ?, target_id = ?,
                    claim_token_hash = ?, error = ?, updated_at = ?
                WHERE attempt_id = ?
                """,
                (new_state, new_kind, new_target, new_tok, new_err, now_iso, attempt_id),
            )
            row = conn.execute(
                "SELECT * FROM dispatch_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            conn.execute("COMMIT")
            return dict(row)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def get_dispatch_attempt(self, attempt_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM dispatch_attempts WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def list_dispatch_attempts(
        self,
        *,
        handoff_id: str | None = None,
        workspace_key: str | None = None,
        send_state: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if handoff_id is not None:
            clauses.append("handoff_id = ?")
            params.append(handoff_id)
        if workspace_key is not None:
            clauses.append("workspace_key = ?")
            params.append(workspace_key)
        if send_state is not None:
            clauses.append("send_state = ?")
            params.append(send_state)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        conn = self._connect()
        try:
            rows = conn.execute(
                f"SELECT * FROM dispatch_attempts {where} ORDER BY created_at ASC, rowid ASC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # --- Domain 6: Chain-Scoped Baton Plans ---
    def save_plan(
        self,
        workspace_key: str,
        plan: dict[str, Any],
        *,
        chain_id: str = "",
    ) -> dict[str, Any]:
        """Atomically persist a baton plan keyed by (workspace_key, chain_id)."""
        cid = str(chain_id or "").strip()
        now_iso = utc_now_iso()
        stored = dict(plan)
        stored["workspace_key"] = workspace_key
        stored["chain_id"] = cid
        created_at = str(stored.get("created_at") or now_iso)
        updated_at = str(stored.get("updated_at") or now_iso)
        stored["created_at"] = created_at
        stored["updated_at"] = updated_at
        lifecycle_state = str(stored.get("lifecycle_state") or "active")
        raw_json = json.dumps(stored, ensure_ascii=True, sort_keys=True)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO baton_plans(
                    workspace_key, chain_id, plan_json, lifecycle_state, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_key, chain_id) DO UPDATE SET
                    plan_json = excluded.plan_json,
                    lifecycle_state = excluded.lifecycle_state,
                    updated_at = excluded.updated_at
                """,
                (workspace_key, cid, raw_json, lifecycle_state, created_at, updated_at),
            )
            conn.execute("COMMIT")
            return stored
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def load_plan(
        self,
        workspace_key: str,
        *,
        chain_id: str = "",
    ) -> dict[str, Any] | None:
        """Load a baton plan keyed by (workspace_key, chain_id)."""
        cid = str(chain_id or "").strip()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT plan_json FROM baton_plans WHERE workspace_key = ? AND chain_id = ?",
                (workspace_key, cid),
            ).fetchone()
            if row is None:
                return None
            return json.loads(str(row["plan_json"]))
        finally:
            conn.close()

    def delete_plan(self, workspace_key: str, *, chain_id: str = "") -> None:
        """Delete a baton plan keyed by (workspace_key, chain_id)."""
        cid = str(chain_id or "").strip()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM baton_plans WHERE workspace_key = ? AND chain_id = ?",
                (workspace_key, cid),
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
