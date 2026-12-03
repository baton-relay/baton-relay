# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Cross-platform Connect HTTP+JSON client and dispatcher for Antigravity ConversationService."""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from baton_core.constants import EXIT_ERROR, EXIT_VALIDATION
from baton_core.errors import BatonError
from baton_core.storage import BatonStore, utc_now_iso

_SAFE_HANDOFF_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{4,64}$")

RECOGNIZED_MODEL_ALIASES = frozenset({"flash_lite", "flash", "pro"})
UNMAPPED_MODEL_PLACEHOLDERS = frozenset(
    {
        "",
        "none",
        "null",
        "inherit",
        "auto",
        "default",
        "unknown",
        "unmapped",
        "sonnet",
        "opus",
        "haiku",
        "fast",
        "balanced",
        "reasoning",
    }
)
DEFAULT_ENV_IDS = frozenset(
    {"", "default", "environment_default", "environment_unspecified", "unspecified"}
)
MAX_RECONCILE_PAGES = 100


class AntigravityRPCError(BatonError):
    """Structured error raised by Connect HTTP+JSON RPC transport or validation."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        ambiguous: bool = False,
        http_status: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code, message, EXIT_ERROR, details)
        self.ambiguous = ambiguous
        self.http_status = http_status


class AntigravityDispatchError(BatonError):
    """Structured error raised when dispatch preconditions or reconciliation fail closed."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code, message, EXIT_VALIDATION, details)


def validate_loopback_address(raw_address: str) -> str:
    """Validate host:port or http://host:port strictly targets local loopback."""
    cleaned = (raw_address or "").strip()
    if not cleaned:
        raise AntigravityRPCError("MISSING_LS_ADDRESS", "ANTIGRAVITY_LS_ADDRESS is required.")

    if "://" in cleaned:
        scheme, _ = cleaned.split("://", 1)
        if scheme.lower() != "http":
            raise AntigravityRPCError(
                "UNSUPPORTED_SCHEME",
                f"Only plain http:// loopback RPC is allowed, got scheme {scheme!r}.",
            )
        target = cleaned
    else:
        target = f"http://{cleaned}"

    parsed = urllib.parse.urlsplit(target)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise AntigravityRPCError(
            "INVALID_LS_ADDRESS",
            "ANTIGRAVITY_LS_ADDRESS must contain only host and port.",
        )

    host = parsed.hostname
    try:
        port = parsed.port
    except ValueError as exc:
        raise AntigravityRPCError("INVALID_LS_ADDRESS", "Invalid port in ANTIGRAVITY_LS_ADDRESS.") from exc

    if not host or port is None or not (1 <= port <= 65535):
        raise AntigravityRPCError(
            "INVALID_LS_ADDRESS",
            "ANTIGRAVITY_LS_ADDRESS must include a valid host and TCP port.",
        )

    host_low = host.lower()
    canonical_host = host_low
    if host_low not in ("localhost", "127.0.0.1", "::1"):
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError as exc:
            raise AntigravityRPCError(
                "NON_LOOPBACK_ADDRESS",
                f"Refusing non-loopback address host {host!r}.",
            ) from exc
        if ip_obj != ipaddress.IPv6Address("::1"):
            raise AntigravityRPCError(
                "NON_LOOPBACK_ADDRESS",
                f"Refusing non-loopback IP address {host!r}.",
            )
        canonical_host = "::1"

    if ":" in canonical_host:
        return f"http://[{canonical_host}]:{port}"
    return f"http://{canonical_host}:{port}"


def _load_env_model_map() -> dict[str, str] | None:
    raw = os.environ.get("ANTIGRAVITY_MODEL_MAP", "").strip()
    if raw:
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AntigravityDispatchError(
                "MODEL_MAPPING_MISSING",
                f"Invalid ANTIGRAVITY_MODEL_MAP JSON: {exc}",
            ) from exc
        if not isinstance(decoded, dict):
            raise AntigravityDispatchError("MODEL_MAPPING_MISSING", "ANTIGRAVITY_MODEL_MAP must be a JSON object.")
        return {str(k): str(v) for k, v in decoded.items()}
    return None


def resolve_model_id(model: str | None, *, model_map: Mapping[str, str] | None = None) -> str:
    """Validate explicit model ID or mapped alias; refuse missing/unmapped without fallback."""
    if not isinstance(model, str) or not model.strip():
        raise AntigravityDispatchError(
            "MODEL_MAPPING_MISSING",
            "Target model is missing; refusing dispatch without implicit fallback.",
        )

    cleaned = model.strip()
    low = cleaned.lower()
    effective_map = model_map if model_map is not None else _load_env_model_map()

    if effective_map is not None:
        if cleaned in effective_map or low in effective_map:
            mapped = str(effective_map.get(cleaned) or effective_map.get(low) or "").strip()
            if not mapped:
                raise AntigravityDispatchError(
                    "MODEL_MAPPING_MISSING",
                    f"Configured mapping for model {cleaned!r} is empty.",
                )
            return mapped
        if low in RECOGNIZED_MODEL_ALIASES or low in UNMAPPED_MODEL_PLACEHOLDERS:
            raise AntigravityDispatchError(
                "MODEL_MAPPING_MISSING",
                f"Model {cleaned!r} is missing from model mapping.",
            )
        return cleaned

    if low in RECOGNIZED_MODEL_ALIASES:
        env_override = os.environ.get(f"ANTIGRAVITY_MODEL_{low.upper()}", "").strip()
        return env_override or low
    if low in UNMAPPED_MODEL_PLACEHOLDERS:
        raise AntigravityDispatchError(
            "MODEL_MAPPING_MISSING",
            f"Unmapped model placeholder {cleaned!r}; refusing dispatch.",
        )
    return cleaned


def _is_non_default_environment(environment_id: Any) -> bool:
    if not isinstance(environment_id, str):
        return False
    cleaned = environment_id.strip()
    return cleaned.lower() not in DEFAULT_ENV_IDS


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if fp is not None:
            try:
                fp.close()
            except OSError:
                pass
        raise AntigravityRPCError(
            "REDIRECT_BLOCKED",
            f"HTTP {code} redirect is prohibited for local ConversationService RPC.",
            ambiguous=False,
            http_status=int(code),
        )


class AntigravityRPCClient:
    """Loopback-only Connect HTTP+JSON client for product.v1.ConversationService."""

    def __init__(
        self,
        address: str | None = None,
        csrf_token: str | None = None,
        *,
        timeout_seconds: float = 5.0,
    ) -> None:
        raw_addr = address if address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
        raw_tok = csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
        self.base_url = validate_loopback_address(raw_addr)
        token_clean = str(raw_tok or "").strip()
        if not token_clean:
            raise AntigravityRPCError("MISSING_CSRF_TOKEN", "ANTIGRAVITY_CSRF_TOKEN is required.")
        self._csrf_token = token_clean
        self.timeout_seconds = max(0.05, float(timeout_seconds))

    def __repr__(self) -> str:
        return f"AntigravityRPCClient(base_url={self.base_url!r}, timeout_seconds={self.timeout_seconds!r})"

    def _call(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/product.v1.ConversationService/{method}"
        body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": self._csrf_token,
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        timeout = self.timeout_seconds if timeout_seconds is None else max(0.05, float(timeout_seconds))
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw_resp = resp.read()
        except AntigravityRPCError:
            raise
        except TimeoutError as exc:
            raise AntigravityRPCError("RPC_TIMEOUT", f"{method} timed out.", ambiguous=True) from exc
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            try:
                exc.close()
            except OSError:
                pass
            raise AntigravityRPCError(
                "RPC_HTTP_ERROR",
                f"{method} failed with HTTP {code}.",
                ambiguous=(code >= 500),
                http_status=code,
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError) or "timed out" in str(exc.reason).lower():
                raise AntigravityRPCError("RPC_TIMEOUT", f"{method} timed out.", ambiguous=True) from exc
            raise AntigravityRPCError(
                "RPC_TRANSPORT_ERROR",
                f"{method} transport error: {type(exc.reason).__name__}.",
                ambiguous=True,
            ) from exc
        except (http.client.HTTPException, ConnectionError, OSError) as exc:
            raise AntigravityRPCError(
                "RPC_TRANSPORT_ERROR",
                f"{method} connection failure: {type(exc).__name__}.",
                ambiguous=True,
            ) from exc

        try:
            decoded = json.loads(raw_resp.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AntigravityRPCError(
                "RPC_INVALID_RESPONSE",
                f"{method} returned unreadable or invalid JSON.",
                ambiguous=True,
            ) from exc
        if not isinstance(decoded, dict):
            raise AntigravityRPCError(
                "RPC_INVALID_RESPONSE",
                f"{method} returned non-object JSON payload.",
                ambiguous=True,
            )
        return decoded

    def create_conversation(
        self,
        *,
        prompt: list[dict[str, Any]],
        tags: list[str] | None = None,
        model: str | None = None,
        project_id: str | None = None,
        environment_id: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"prompt": list(prompt)}
        if tags:
            payload["tags"] = list(tags)
        if model:
            payload["model"] = str(model)
        proj_clean = str(project_id).strip() if project_id is not None else ""
        if proj_clean:
            payload["projectId"] = proj_clean
            if _is_non_default_environment(environment_id):
                payload["environmentId"] = str(environment_id).strip()
        return self._call("CreateConversation", payload, timeout_seconds=timeout_seconds)

    def get_conversation(
        self,
        conversation_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        data = self._call(
            "GetConversation",
            {"conversationId": conversation_id},
            timeout_seconds=timeout_seconds,
        )
        conv = data.get("conversation")
        return conv if isinstance(conv, dict) else data

    def list_conversations(
        self,
        *,
        tags: list[str] | None = None,
        parent_conversation_id: str | None = "",
        include_archived: bool = True,
        page_token: str | None = None,
        page_size: int | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"includeArchived": bool(include_archived)}
        if parent_conversation_id is not None:
            payload["parentConversationId"] = parent_conversation_id
        if tags:
            payload["tags"] = list(tags)
        if page_token:
            payload["pageToken"] = page_token
        if page_size is not None:
            payload["pageSize"] = int(page_size)
        return self._call("ListConversations", payload, timeout_seconds=timeout_seconds)

    def update_conversation(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        archived: bool | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"conversationId": conversation_id}
        if title is not None:
            payload["title"] = title
        if archived is not None:
            payload["archived"] = bool(archived)
        return self._call("UpdateConversation", payload, timeout_seconds=timeout_seconds)


def _connect_store_db(store: BatonStore) -> sqlite3.Connection:
    conn = sqlite3.connect(
        str(store.db_path),
        timeout=store.busy_timeout_ms / 1000.0,
        isolation_level=None,
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {int(store.busy_timeout_ms)}")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def ensure_antigravity_tables(conn: sqlite3.Connection) -> None:
    """Create adapter-specific idempotency tables inside BatonStore SQLite DB."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS hook_delivery_state (
            handoff_id TEXT PRIMARY KEY,
            channel TEXT NOT NULL,
            conversation_id TEXT NOT NULL DEFAULT '',
            delivered_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hook_gate_warnings (
            conversation_id TEXT NOT NULL,
            action TEXT NOT NULL,
            step_idx INTEGER,
            warned_at TEXT NOT NULL,
            PRIMARY KEY (conversation_id, action)
        );
        """
    )


def claim_hook_delivery(
    store: BatonStore,
    handoff_id: str,
    *,
    channel: str,
    conversation_id: str = "",
) -> bool:
    """Atomically claim one-time resume delivery across SessionStart and initial prompt."""
    conn = _connect_store_db(store)
    try:
        ensure_antigravity_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO hook_delivery_state(handoff_id, channel, conversation_id, delivered_at)
            VALUES(?, ?, ?, ?)
            """,
            (handoff_id, channel, conversation_id, utc_now_iso()),
        )
        claimed = cur.rowcount == 1
        conn.execute("COMMIT")
        return claimed
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def get_hook_delivery(store: BatonStore, handoff_id: str) -> dict[str, Any] | None:
    conn = _connect_store_db(store)
    try:
        ensure_antigravity_tables(conn)
        row = conn.execute(
            "SELECT handoff_id, channel, conversation_id, delivered_at FROM hook_delivery_state WHERE handoff_id = ?",
            (handoff_id,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def lookup_dispatch_intent_by_tag(store: BatonStore, creation_tag: str) -> dict[str, Any] | None:
    conn = _connect_store_db(store)
    try:
        ensure_antigravity_tables(conn)
        row = conn.execute(
            """
            SELECT di.handoff_id, di.workspace_key, di.creation_tag, di.state AS intent_state,
                   di.target_session_id, h.status AS handoff_status
            FROM dispatch_intents di
            JOIN handoffs h ON h.handoff_id = di.handoff_id
            WHERE di.creation_tag = ?
            """,
            (creation_tag,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def _extract_tags(obj: Mapping[str, Any]) -> list[str]:
    tags: list[str] = []
    for candidate in (obj.get("tags"), (obj.get("metadata") or {}).get("tags") if isinstance(obj.get("metadata"), Mapping) else None):
        if isinstance(candidate, (list, tuple)):
            for item in candidate:
                if isinstance(item, str) and item.strip():
                    tags.append(item.strip())
    return tags


def _extract_parent_id(obj: Mapping[str, Any]) -> str:
    meta = obj.get("metadata") if isinstance(obj.get("metadata"), Mapping) else {}
    raw = obj.get("parentConversationId") or obj.get("parent_conversation_id") or meta.get("parentConversationId") or ""
    return str(raw).strip()


def _conversation_matches_tag_top_level(conv: Mapping[str, Any], creation_tag: str) -> bool:
    if _extract_parent_id(conv):
        return False
    return creation_tag in _extract_tags(conv)


def _extract_title(conv: Mapping[str, Any]) -> str:
    annotations = conv.get("annotations")
    if isinstance(annotations, Mapping) and "title" in annotations and annotations["title"] is not None:
        return str(annotations["title"])
    if conv.get("title") is not None:
        return str(conv["title"])
    return ""


class AntigravityDispatcher:
    """Safe, short-transaction Antigravity native handoff dispatcher and reconciler."""

    def __init__(
        self,
        store: BatonStore,
        client: AntigravityRPCClient | None = None,
        *,
        address: str | None = None,
        csrf_token: str | None = None,
        timeout_seconds: float = 2.0,
        model_map: Mapping[str, str] | None = None,
    ) -> None:
        self.store = store
        self._timeout_seconds = max(0.05, float(timeout_seconds))
        self.model_map = dict(model_map) if model_map is not None else None
        if client is not None:
            self._client: AntigravityRPCClient | None = client
        elif address is not None or csrf_token is not None:
            self._client = AntigravityRPCClient(
                address=address,
                csrf_token=csrf_token,
                timeout_seconds=self._timeout_seconds,
            )
        else:
            self._client = None

    def _require_client(self) -> AntigravityRPCClient:
        if self._client is None:
            self._client = AntigravityRPCClient(timeout_seconds=self._timeout_seconds)
        return self._client

    def claim_delivery_channel(
        self,
        handoff_id: str,
        *,
        channel: str,
        conversation_id: str = "",
    ) -> bool:
        """Record one-time delivery for SessionStart / initial_prompt deduplication."""
        return claim_hook_delivery(
            self.store,
            handoff_id,
            channel=channel,
            conversation_id=conversation_id,
        )

    def get_delivery_state(self, handoff_id: str) -> dict[str, Any] | None:
        return get_hook_delivery(self.store, handoff_id)

    def lookup_dispatch_by_tag(self, creation_tag: str) -> dict[str, Any] | None:
        return lookup_dispatch_intent_by_tag(self.store, creation_tag)

    def dispatch_handoff(
        self,
        worktree_root: Path,
        handoff_id: str,
        *,
        model: str | None = None,
        source_conversation_id: str | None = None,
        host_profile: str = "default",
        enabled_drivers: list[str] | None = None,
        project_id: str | None = None,
        environment_id: str | None = None,
        ttl_seconds: float = 30.0,
        now_epoch: float | None = None,
        model_map: Mapping[str, str] | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Execute fail-closed, short-lease dispatch without holding SQLite locks across RPC."""
        if not isinstance(handoff_id, str) or not _SAFE_HANDOFF_ID_RE.match(handoff_id):
            raise AntigravityDispatchError("INVALID_HANDOFF_ID", f"Unsafe or invalid handoff_id: {handoff_id!r}")

        ws_key = self.store.ensure_worktree(worktree_root)
        trusted = list(enabled_drivers) if enabled_drivers is not None else ["native", "t1", "t2"]
        host_session = (source_conversation_id or "").strip() or f"antigravity_{handoff_id}"
        self.store.bind_session_driver(
            workspace_key=ws_key,
            host_namespace="antigravity",
            host_profile=host_profile,
            host_session_id=host_session,
            enabled_drivers=trusted,
            requested_driver="native",
        )

        record = self.store.resolve_handoff_record(workspace_key=ws_key, handoff_id=handoff_id)
        if str(record.get("status")) != "ready":
            raise AntigravityDispatchError(
                "HANDOFF_NOT_READY",
                f"Handoff {handoff_id!r} is in state {record.get('status')!r}; expected 'ready'.",
                {"handoff_id": handoff_id, "status": record.get("status")},
            )

        _, manifest = self.store.load_verified_payload(record)
        if manifest.get("auto_relay_allowed") is not True:
            raise AntigravityDispatchError(
                "AUTO_RELAY_DISALLOWED",
                f"Auto-relay is disabled for handoff {handoff_id!r}: {manifest.get('auto_relay_reason')}",
                {"handoff_id": handoff_id, "reason": manifest.get("auto_relay_reason")},
            )

        effective_map = model_map if model_map is not None else self.model_map
        resolved_model = resolve_model_id(model, model_map=effective_map)
        client = self._require_client()

        eff_project = str(project_id).strip() if project_id is not None else ""
        eff_env = str(environment_id).strip() if environment_id is not None else ""
        if source_conversation_id and project_id is None and environment_id is None:
            src_conv = client.get_conversation(source_conversation_id, timeout_seconds=timeout_seconds)
            src_meta = src_conv.get("metadata") if isinstance(src_conv.get("metadata"), Mapping) else {}
            eff_project = str(src_conv.get("projectId") or src_meta.get("projectId") or "").strip()
            eff_env = str(src_conv.get("environmentId") or src_meta.get("environmentId") or "").strip()

        lease = self.store.acquire_lease(
            workspace_key=ws_key,
            driver="native",
            ttl_seconds=ttl_seconds,
            now_epoch=now_epoch,
        )
        try:
            creation_tag = self.store.reserve_dispatch_intent(
                handoff_id=handoff_id,
                workspace_key=ws_key,
                lease=lease,
            )
        except Exception:
            self.store.release_lease(lease, clear_pending=True)
            raise

        prompt = [{"text": f"Use baton-relay to resume handoff {handoff_id}."}]
        try:
            resp = client.create_conversation(
                prompt=prompt,
                tags=[creation_tag],
                model=resolved_model,
                project_id=eff_project or None,
                environment_id=eff_env or None,
                timeout_seconds=timeout_seconds,
            )
        except AntigravityRPCError as exc:
            if exc.ambiguous:
                self.store.mark_dispatch_outcome(handoff_id=handoff_id, state="unknown")
                self.store.release_lease(lease, clear_pending=False)
                return {
                    "ok": False,
                    "status": "unknown",
                    "handoff_id": handoff_id,
                    "workspace_key": ws_key,
                    "creation_tag": creation_tag,
                    "error_code": exc.code,
                    "message": exc.message,
                    "http_status": exc.http_status,
                }
            self.store.mark_dispatch_outcome(handoff_id=handoff_id, state="failed")
            self.store.release_lease(lease, clear_pending=True)
            raise

        conv_obj = resp.get("conversation") if isinstance(resp.get("conversation"), Mapping) else resp
        target_id = str(
            conv_obj.get("conversationId")
            or conv_obj.get("id")
            or resp.get("conversationId")
            or ""
        ).strip()
        if not target_id:
            self.store.mark_dispatch_outcome(handoff_id=handoff_id, state="unknown")
            self.store.release_lease(lease, clear_pending=False)
            return {
                "ok": False,
                "status": "unknown",
                "handoff_id": handoff_id,
                "workspace_key": ws_key,
                "creation_tag": creation_tag,
                "error_code": "RPC_INVALID_RESPONSE",
                "message": "CreateConversation response omitted conversationId.",
                "http_status": 200,
            }

        self.store.mark_dispatch_outcome(
            handoff_id=handoff_id,
            state="dispatched",
            target_session_id=target_id,
        )
        self.store.release_lease(lease, clear_pending=True)
        return {
            "ok": True,
            "status": "dispatched",
            "handoff_id": handoff_id,
            "workspace_key": ws_key,
            "creation_tag": creation_tag,
            "target_session_id": target_id,
            "model": resolved_model,
            "project_id": eff_project or None,
            "environment_id": (eff_env if (eff_project and _is_non_default_environment(eff_env)) else None),
        }

    def reconcile_unknown(
        self,
        handoff_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Reconcile an unknown dispatch intent across all paginated ListConversations results."""
        conn = _connect_store_db(self.store)
        try:
            row = conn.execute(
                "SELECT handoff_id, workspace_key, creation_tag, state, target_session_id "
                "FROM dispatch_intents WHERE handoff_id = ?",
                (handoff_id,),
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            raise AntigravityDispatchError(
                "DISPATCH_INTENT_NOT_FOUND",
                f"No dispatch intent recorded for handoff {handoff_id!r}.",
                {"handoff_id": handoff_id},
            )

        creation_tag = str(row["creation_tag"])
        client = self._require_client()
        matches: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()
        page_token: str | None = None
        pages_scanned = 0

        while True:
            if pages_scanned >= MAX_RECONCILE_PAGES:
                raise AntigravityDispatchError(
                    "RECONCILE_PAGINATION_LIMIT",
                    f"ListConversations pagination exceeded MAX_RECONCILE_PAGES ({MAX_RECONCILE_PAGES}).",
                    {"handoff_id": handoff_id, "pages_scanned": pages_scanned},
                )
            resp = client.list_conversations(
                tags=[creation_tag],
                parent_conversation_id="",
                include_archived=True,
                page_token=page_token,
                timeout_seconds=timeout_seconds,
            )
            pages_scanned += 1
            raw_items = resp.get("conversations")
            if not isinstance(raw_items, list):
                raw_items = resp.get("items") if isinstance(resp.get("items"), list) else []
            for item in raw_items:
                if not isinstance(item, Mapping):
                    continue
                if _conversation_matches_tag_top_level(item, creation_tag):
                    cid = str(item.get("conversationId") or item.get("id") or "").strip()
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        matches.append(dict(item))
            next_token = str(resp.get("nextPageToken") or "").strip()
            if not next_token:
                break
            if next_token in seen_tokens:
                raise AntigravityDispatchError(
                    "RECONCILE_PAGINATION_LOOP",
                    "ListConversations returned a repeated nextPageToken.",
                    {"handoff_id": handoff_id, "page_token": next_token},
                )
            seen_tokens.add(next_token)
            page_token = next_token

        if not matches:
            return {
                "ok": False,
                "status": "not_found",
                "resolution": "pending",
                "intent_state": str(row["state"]),
                "match_count": 0,
                "handoff_id": handoff_id,
                "creation_tag": creation_tag,
                "matches": [],
                "pages_scanned": pages_scanned,
            }

        if len(matches) >= 2:
            raise AntigravityDispatchError(
                "RECONCILE_AMBIGUOUS_MULTI_MATCH",
                f"Found {len(matches)} top-level conversations for tag {creation_tag!r}; manual intervention required.",
                {
                    "status": "ambiguous",
                    "resolution": "pending",
                    "intent_state": str(row["state"]),
                    "match_count": len(matches),
                    "handoff_id": handoff_id,
                    "creation_tag": creation_tag,
                    "conversation_ids": [str(m.get("conversationId") or m.get("id") or "") for m in matches],
                    "pages_scanned": pages_scanned,
                },
            )

        target_id = str(matches[0].get("conversationId") or matches[0].get("id") or "").strip()
        self.store.mark_dispatch_outcome(
            handoff_id=handoff_id,
            state="dispatched",
            target_session_id=target_id,
        )
        return {
            "ok": True,
            "status": "reconciled",
            "resolution": "bound",
            "intent_state": "dispatched",
            "match_count": 1,
            "handoff_id": handoff_id,
            "creation_tag": creation_tag,
            "target_session_id": target_id,
            "pages_scanned": pages_scanned,
        }

    def sync_source_title(
        self,
        source_conversation_id: str,
        expected_previous_title: str | None,
        new_title: str,
        *,
        handoff_id: str | None = None,
        archive: bool = False,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Update source conversation title only when claimed, idle, and not human-edited."""
        if handoff_id is not None:
            conn = _connect_store_db(self.store)
            try:
                hrow = conn.execute(
                    "SELECT status FROM handoffs WHERE handoff_id = ?",
                    (handoff_id,),
                ).fetchone()
            finally:
                conn.close()
            if hrow is None or str(hrow["status"]) not in ("in_progress", "consumed"):
                return {
                    "updated": False,
                    "reason": "target_not_claimed",
                    "handoff_id": handoff_id,
                    "handoff_status": str(hrow["status"]) if hrow is not None else "missing",
                }

        client = self._require_client()
        conv = client.get_conversation(source_conversation_id, timeout_seconds=timeout_seconds)
        run_state = str(conv.get("runState") or conv.get("run_state") or "").strip().upper()
        if any(marker in run_state for marker in ("RUNNING", "IN_PROGRESS", "EXECUTING", "ACTIVE")):
            return {
                "updated": False,
                "reason": "source_not_idle",
                "run_state": run_state,
            }

        current_title = _extract_title(conv)
        already_archived = bool(conv.get("archived"))
        if current_title == new_title:
            if not archive or already_archived:
                return {
                    "updated": False,
                    "reason": "already_synced",
                    "current_title": current_title,
                }
            client.update_conversation(
                source_conversation_id,
                title=None,
                archived=True,
                timeout_seconds=timeout_seconds,
            )
            return {
                "updated": True,
                "reason": "archived_only",
                "conversation_id": source_conversation_id,
                "title": current_title,
                "archived": True,
            }

        if expected_previous_title is not None and current_title != expected_previous_title:
            return {
                "updated": False,
                "reason": "human_title_preserved",
                "current_title": current_title,
            }

        client.update_conversation(
            source_conversation_id,
            title=new_title,
            archived=True if archive else None,
            timeout_seconds=timeout_seconds,
        )
        return {
            "updated": True,
            "reason": "updated",
            "conversation_id": source_conversation_id,
            "title": new_title,
            "archived": bool(archive),
        }


def claim_gate_warning(
    store: BatonStore,
    conversation_id: str,
    action: str,
    *,
    step_idx: int | None = None,
) -> bool:
    """Record per-(conversation_id, action) lookahead warning deduplication in state DB."""
    conn = _connect_store_db(store)
    try:
        ensure_antigravity_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO hook_gate_warnings(conversation_id, action, step_idx, warned_at)
            VALUES(?, ?, ?, ?)
            """,
            (conversation_id, action, step_idx, utc_now_iso()),
        )
        claimed = cur.rowcount == 1
        conn.execute("COMMIT")
        return claimed
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
