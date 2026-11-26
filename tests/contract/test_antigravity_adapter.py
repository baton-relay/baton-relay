# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Contract tests for Antigravity RPC client, dispatcher, lifecycle hooks, and mutex."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity import (  # noqa: E402
    AntigravityDispatchError,
    AntigravityDispatcher,
    AntigravityRPCClient,
    AntigravityRPCError,
    handle_post_invocation,
    handle_pre_invocation,
    handle_pre_tool_use,
    handle_session_start,
    handle_stop,
    validate_loopback_address,
)
from adapters.universal.t2_loop import run_t2_loop  # noqa: E402
from baton_core.constants import EXIT_LEASE_CONFLICT  # noqa: E402
from baton_core.errors import LeaseConflictError, UnknownEffectError  # noqa: E402
from baton_core.plan import init_plan, mark_baton_done  # noqa: E402
from baton_core.snapshot import pack_handoff, resume_handoff  # noqa: E402
from baton_core.storage import BatonStore  # noqa: E402

PY_EXE = sys.executable


def _init_git_repo(repo_dir: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Antigravity Test",
            "GIT_AUTHOR_EMAIL": "ag-test@baton-relay.local",
            "GIT_COMMITTER_NAME": "Antigravity Test",
            "GIT_COMMITTER_EMAIL": "ag-test@baton-relay.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    subprocess.run(["git", "-C", str(repo_dir), "init", "-b", "main"], env=env, check=True, capture_output=True)
    (repo_dir / "work.py").write_text("STEP = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "work.py"], env=env, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "init"], env=env, check=True, capture_output=True)


def _pack_sample(store: BatonStore, wt: Path, *, auto_relay: bool = True, awaiting_review: bool = False) -> dict[str, Any]:
    return pack_handoff(
        store,
        wt,
        {
            "goal": "Implement Antigravity adapter contract safely",
            "checkpoint": "Core storage verified and ready for relay",
            "decisions": ["Keep SQLite transactions strictly outside HTTP RPC"],
            "artifacts": ["work.py"],
            "open_issues": ["Verify reconciliation across paginated listings"],
            "next_actions": ["Run contract test suite and confirm single-claim invariants"],
            "focus": "work.py#L1-L1",
        },
        auto_relay=auto_relay,
        awaiting_review=awaiting_review,
    )


class _FakeConversationServer:
    """Thread-safe local Connect HTTP+JSON fake server for product.v1.ConversationService."""

    def __init__(self, expected_csrf: str = "csrf-loopback-test-token") -> None:
        self.expected_csrf = expected_csrf
        self.lock = threading.Lock()
        self.calls: list[dict[str, Any]] = []
        self.create_mode = "ok"
        self.create_delay = 0.0
        self.next_conv_seq = 1
        self.conversations: dict[str, dict[str, Any]] = {}
        self.list_pages: list[dict[str, Any]] | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> str:
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                self.close_connection = True
                length = int(self.headers.get("Content-Length") or 0)
                raw_body = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    body = {}

                prefix = "/product.v1.ConversationService/"
                method = self.path[len(prefix) :] if self.path.startswith(prefix) else self.path

                if self.headers.get("x-antigravity-csrf-token") != parent.expected_csrf:
                    self._send_json(403, {"code": "permission_denied", "message": "invalid csrf"})
                    return

                with parent.lock:
                    parent.calls.append(
                        {
                            "method": method,
                            "headers": {k.lower(): v for k, v in self.headers.items()},
                            "body": body,
                        }
                    )
                    mode = parent.create_mode
                    delay = parent.create_delay

                if method == "CreateConversation":
                    if mode == "redirect_302":
                        self.send_response(302)
                        self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if mode == "sleep":
                        time.sleep(delay)
                        self._send_json(200, {"conversationId": "conv_late"})
                        return
                    if mode == "http_500":
                        self._send_json(500, {"code": "internal", "message": "server exploded"})
                        return
                    if mode == "http_400":
                        self._send_json(400, {"code": "invalid_argument", "message": "bad request"})
                        return
                    if mode == "invalid_json":
                        raw = b"{not-valid-json"
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    if mode == "drop_connection":
                        self.connection.close()
                        return
                    if mode == "missing_conv_id":
                        self._send_json(200, {"status": "created_without_id"})
                        return
                    with parent.lock:
                        cid = f"conv_target_{parent.next_conv_seq}"
                        parent.next_conv_seq += 1
                        conv = {
                            "conversationId": cid,
                            "tags": list(body.get("tags") or []),
                            "model": body.get("model"),
                            "parentConversationId": "",
                            "archived": False,
                            "runState": "RUN_STATE_IDLE",
                            "annotations": {"title": "Target Session"},
                        }
                        if "projectId" in body:
                            conv["projectId"] = body["projectId"]
                        if "environmentId" in body:
                            conv["environmentId"] = body["environmentId"]
                        parent.conversations[cid] = conv
                    self._send_json(200, {"conversationId": cid, "conversation": conv})
                    return

                if method == "GetConversation":
                    cid = str(body.get("conversationId") or "")
                    with parent.lock:
                        conv = parent.conversations.get(cid)
                    if conv is None:
                        self._send_json(404, {"code": "not_found", "message": "missing conversation"})
                        return
                    self._send_json(200, {"conversation": dict(conv)})
                    return

                if method == "ListConversations":
                    token = str(body.get("pageToken") or "")
                    with parent.lock:
                        if parent.list_pages is not None:
                            idx = int(token) if token.isdigit() else 0
                            page = parent.list_pages[idx] if idx < len(parent.list_pages) else {"conversations": []}
                            self._send_json(200, page)
                            return
                        items = [dict(c) for c in parent.conversations.values()]
                    self._send_json(200, {"conversations": items})
                    return

                if method == "UpdateConversation":
                    cid = str(body.get("conversationId") or "")
                    with parent.lock:
                        conv = parent.conversations.get(cid)
                        if conv is None:
                            self._send_json(404, {"code": "not_found", "message": "missing conversation"})
                            return
                        if "title" in body:
                            conv.setdefault("annotations", {})["title"] = body["title"]
                            conv["title"] = body["title"]
                        if "archived" in body:
                            conv["archived"] = bool(body["archived"])
                        updated = dict(conv)
                    self._send_json(200, {"conversation": updated})
                    return

                self._send_json(404, {"code": "unimplemented", "message": f"unknown method {method}"})

            def _send_json(self, status: int, data: dict[str, Any]) -> None:
                raw = json.dumps(data, ensure_ascii=True).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return

        class _QuietThreadingHTTPServer(http.server.ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def handle_error(self, request: Any, client_address: Any) -> None:
                return

        self._httpd = _QuietThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        host, port = self._httpd.server_address
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def calls_for(self, method: str) -> list[dict[str, Any]]:
        with self.lock:
            return [c for c in self.calls if c["method"] == method]


class AntigravityAdapterContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = _FakeConversationServer()
        self.base_url = self.server.start()
        self.client = AntigravityRPCClient(
            address=self.base_url,
            csrf_token=self.server.expected_csrf,
            timeout_seconds=2.0,
        )

    def tearDown(self) -> None:
        self.server.stop()

    def test_1_loopback_address_guard_redirect_and_csrf_secrecy(self) -> None:
        self.assertEqual(validate_loopback_address("127.0.0.1:4123"), "http://127.0.0.1:4123")
        self.assertEqual(validate_loopback_address("http://localhost:4123"), "http://localhost:4123")
        self.assertEqual(validate_loopback_address("[::1]:4123"), "http://[::1]:4123")

        bad_addrs = [
            ("", "MISSING_LS_ADDRESS"),
            ("https://127.0.0.1:4123", "UNSUPPORTED_SCHEME"),
            ("http://192.168.1.50:4123", "NON_LOOPBACK_ADDRESS"),
            ("http://8.8.8.8:4123", "NON_LOOPBACK_ADDRESS"),
            ("http://remote.example.com:4123", "NON_LOOPBACK_ADDRESS"),
            ("http://user:pass@127.0.0.1:4123", "INVALID_LS_ADDRESS"),
            ("http://127.0.0.1:4123/extra", "INVALID_LS_ADDRESS"),
        ]
        for addr, expected_code in bad_addrs:
            with self.assertRaises(AntigravityRPCError) as ctx:
                validate_loopback_address(addr)
            self.assertEqual(ctx.exception.code, expected_code, f"Failed for {addr!r}")

        with self.assertRaises(AntigravityRPCError) as csrf_err:
            AntigravityRPCClient(address=self.base_url, csrf_token="  ")
        self.assertEqual(csrf_err.exception.code, "MISSING_CSRF_TOKEN")

        secret_tok = "super-secret-csrf-998877"
        client_secret = AntigravityRPCClient(address=self.base_url, csrf_token=secret_tok)
        self.assertNotIn(secret_tok, repr(client_secret))
        self.assertNotIn(secret_tok, str(client_secret))

        # Server rejects wrong CSRF -> error message must never leak secret token
        with self.assertRaises(AntigravityRPCError) as auth_err:
            client_secret.create_conversation(prompt=[{"text": "ping"}])
        self.assertEqual(auth_err.exception.http_status, 403)
        self.assertFalse(auth_err.exception.ambiguous)
        self.assertNotIn(secret_tok, str(auth_err.exception))
        self.assertNotIn(secret_tok, json.dumps(auth_err.exception.to_dict()))

        # HTTP 302 redirect is explicitly blocked
        self.server.create_mode = "redirect_302"
        with self.assertRaises(AntigravityRPCError) as redir_err:
            self.client.create_conversation(prompt=[{"text": "ping"}])
        self.assertEqual(redir_err.exception.code, "REDIRECT_BLOCKED")
        self.assertFalse(redir_err.exception.ambiguous)

    def test_2_create_conversation_payload_and_model_mapping_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            dispatcher = AntigravityDispatcher(store, self.client)

            # Missing or unmapped model placeholder MUST fail closed with zero RPC calls
            s_fail = _pack_sample(store, wt, auto_relay=True)
            for bad_model in (None, "", "inherit", "auto", "default", "sonnet", "unmapped"):
                with self.assertRaises(AntigravityDispatchError) as m_err:
                    dispatcher.dispatch_handoff(
                        wt,
                        s_fail["handoff_id"],
                        model=bad_model,
                    )
                self.assertEqual(m_err.exception.code, "MODEL_MAPPING_MISSING")
            self.assertEqual(self.server.calls_for("CreateConversation"), [])

            # Mapped model alias with custom model_map & projectId + non-default environmentId
            res_proj = dispatcher.dispatch_handoff(
                wt,
                s_fail["handoff_id"],
                model="pro",
                model_map={"pro": "gemini-4-pro-mapped"},
                project_id="proj_alpha",
                environment_id="env_custom_gpu",
            )
            self.assertEqual(res_proj["status"], "dispatched")
            body1 = self.server.calls_for("CreateConversation")[-1]["body"]
            self.assertEqual(body1["model"], "gemini-4-pro-mapped")
            self.assertEqual(body1["projectId"], "proj_alpha")
            self.assertEqual(body1["environmentId"], "env_custom_gpu")
            self.assertEqual(body1["prompt"], [{"text": f"Use baton-relay to resume handoff {s_fail['handoff_id']}."}])
            self.assertEqual(body1["tags"], [res_proj["creation_tag"]])

            # With projectId + default environmentId -> omits environmentId
            s_def = _pack_sample(store, wt, auto_relay=True)
            dispatcher.dispatch_handoff(
                wt,
                s_def["handoff_id"],
                model="gemini-explicit-v4",
                project_id="proj_beta",
                environment_id="default",
            )
            body2 = self.server.calls_for("CreateConversation")[-1]["body"]
            self.assertEqual(body2["projectId"], "proj_beta")
            self.assertNotIn("environmentId", body2)

            # Plain conversation discovered via GetConversation -> omits both projectId & environmentId
            self.server.conversations["conv_plain_src"] = {
                "conversationId": "conv_plain_src",
                "runState": "RUN_STATE_IDLE",
            }
            s_plain = _pack_sample(store, wt, auto_relay=True)
            dispatcher.dispatch_handoff(
                wt,
                s_plain["handoff_id"],
                model="gemini-explicit-v4",
                source_conversation_id="conv_plain_src",
                environment_id=None,
            )
            body3 = self.server.calls_for("CreateConversation")[-1]["body"]
            self.assertNotIn("projectId", body3)
            self.assertNotIn("environmentId", body3)
            self.assertEqual(len(self.server.calls_for("GetConversation")), 1)

    def test_3_fault_injection_marks_unknown_and_locks_pending_lease(self) -> None:
        fault_cases = [
            ("sleep", 0.15, 0.05),
            ("http_500", 0.0, 2.0),
            ("invalid_json", 0.0, 2.0),
            ("drop_connection", 0.0, 2.0),
        ]
        for mode, delay, timeout in fault_cases:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                wt = root / "wt"
                wt.mkdir()
                _init_git_repo(wt)
                store = BatonStore(state_dir=root / "state")
                ws_key = store.ensure_worktree(wt)
                snap = _pack_sample(store, wt, auto_relay=True)

                self.server.create_mode = mode
                self.server.create_delay = delay
                dispatcher = AntigravityDispatcher(store, self.client, timeout_seconds=timeout)
                res = dispatcher.dispatch_handoff(
                    wt,
                    snap["handoff_id"],
                    model="gemini-explicit",
                    ttl_seconds=1.0,
                    now_epoch=1000.0,
                    timeout_seconds=timeout,
                )
                self.assertEqual(res["status"], "unknown", f"Expected unknown for {mode}")

                # Even long after lease expiry, pending_handoff_id blocks any blind second creation!
                with self.assertRaises(UnknownEffectError):
                    store.acquire_lease(workspace_key=ws_key, driver="native", ttl_seconds=10.0, now_epoch=5000.0)

        # Deterministic HTTP 400 marks intent 'failed' and clears pending lock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)
            snap = _pack_sample(store, wt, auto_relay=True)

            self.server.create_mode = "http_400"
            dispatcher = AntigravityDispatcher(store, self.client)
            with self.assertRaises(AntigravityRPCError) as err400:
                dispatcher.dispatch_handoff(wt, snap["handoff_id"], model="gemini-explicit", now_epoch=1000.0)
            self.assertFalse(err400.exception.ambiguous)
            lease_after = store.acquire_lease(workspace_key=ws_key, driver="native", ttl_seconds=10.0, now_epoch=1005.0)
            self.assertEqual(lease_after.generation, 2)
            store.release_lease(lease_after, clear_pending=True)

    def test_4_paginated_reconciliation_zero_one_archived_and_multi_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            ws_key = store.ensure_worktree(wt)
            dispatcher = AntigravityDispatcher(store, self.client)

            self.server.create_mode = "http_500"
            snap = _pack_sample(store, wt, auto_relay=True)
            unknown_res = dispatcher.dispatch_handoff(
                wt,
                snap["handoff_id"],
                model="gemini-explicit",
                now_epoch=1000.0,
            )
            tag = unknown_res["creation_tag"]

            # Case A: 0 top-level matches (ignores wrong tag & subagent with parentConversationId)
            self.server.list_pages = [
                {
                    "conversations": [
                        {"conversationId": "conv_other", "tags": ["baton-relay:other:00"], "parentConversationId": ""},
                        {"conversationId": "conv_sub", "tags": [tag], "parentConversationId": "conv_root"},
                    ],
                    "nextPageToken": "1",
                },
                {"conversations": [], "nextPageToken": ""},
            ]
            r0 = dispatcher.reconcile_unknown(snap["handoff_id"])
            self.assertEqual(r0["status"], "not_found")
            self.assertEqual(r0["matches"], [])
            for call in self.server.calls_for("ListConversations"):
                self.assertTrue(call["body"]["includeArchived"])
                self.assertEqual(call["body"]["parentConversationId"], "")
                self.assertEqual(call["body"]["tags"], [tag])
            with self.assertRaises(UnknownEffectError):
                store.acquire_lease(workspace_key=ws_key, driver="native", now_epoch=2000.0)

            # Case B: >=2 matches across pages -> RECOMPILE/RECONCILE_AMBIGUOUS_MULTI_MATCH & keeps pending locked
            self.server.list_pages = [
                {"conversations": [{"conversationId": "conv_dup_1", "metadata": {"tags": [tag]}, "parentConversationId": ""}], "nextPageToken": "1"},
                {"conversations": [{"conversationId": "conv_dup_2", "tags": [tag], "parentConversationId": "", "archived": True}], "nextPageToken": ""},
            ]
            with self.assertRaises(AntigravityDispatchError) as multi_err:
                dispatcher.reconcile_unknown(snap["handoff_id"])
            self.assertEqual(multi_err.exception.code, "RECONCILE_AMBIGUOUS_MULTI_MATCH")
            with self.assertRaises(UnknownEffectError):
                store.acquire_lease(workspace_key=ws_key, driver="native", now_epoch=2001.0)

            # Case C: 1 archived match on page 2 -> reconciled & clears pending lock
            self.server.list_pages = [
                {"conversations": [{"conversationId": "conv_noise", "tags": ["unrelated"], "parentConversationId": ""}], "nextPageToken": "1"},
                {"conversations": [{"conversationId": "conv_archived_p2", "metadata": {"tags": [tag]}, "parentConversationId": "", "archived": True}], "nextPageToken": ""},
            ]
            r1 = dispatcher.reconcile_unknown(snap["handoff_id"])
            self.assertEqual(r1["status"], "reconciled")
            self.assertEqual(r1["target_session_id"], "conv_archived_p2")
            self.assertEqual(r1["pages_scanned"], 2)
            next_lease = store.acquire_lease(workspace_key=ws_key, driver="native", now_epoch=2002.0)
            self.assertEqual(next_lease.generation, 2)
            store.release_lease(next_lease, clear_pending=True)

    def test_5_source_title_sync_preserves_human_edits_and_omits_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            dispatcher = AntigravityDispatcher(store, self.client)
            snap = _pack_sample(store, wt, auto_relay=True)

            self.server.conversations["conv_src"] = {
                "conversationId": "conv_src",
                "tags": ["existing-user-tag"],
                "runState": "RUN_STATE_RUNNING",
                "archived": False,
                "annotations": {"title": "Initial Title"},
            }

            # Unclaimed handoff blocks sync
            unclaimed = dispatcher.sync_source_title(
                "conv_src", "Initial Title", "[Relay] Initial Title", handoff_id=snap["handoff_id"]
            )
            self.assertFalse(unclaimed["updated"])
            self.assertEqual(unclaimed["reason"], "target_not_claimed")

            # Claim handoff; running source still blocks sync
            resume_handoff(store, wt, handoff_id=snap["handoff_id"], claimer_id="target_agent")
            not_idle = dispatcher.sync_source_title(
                "conv_src", "Initial Title", "[Relay] Initial Title", handoff_id=snap["handoff_id"]
            )
            self.assertFalse(not_idle["updated"])
            self.assertEqual(not_idle["reason"], "source_not_idle")

            # Source idle & matches expected title -> updates ONLY title (no tags, no archived)
            self.server.conversations["conv_src"]["runState"] = "RUN_STATE_IDLE"
            ok_sync = dispatcher.sync_source_title(
                "conv_src", "Initial Title", "[Relay] Initial Title", handoff_id=snap["handoff_id"]
            )
            self.assertTrue(ok_sync["updated"])
            upd_body = self.server.calls_for("UpdateConversation")[-1]["body"]
            self.assertEqual(upd_body, {"conversationId": "conv_src", "title": "[Relay] Initial Title"})
            self.assertNotIn("tags", upd_body)
            self.assertNotIn("archived", upd_body)

            # Second sync with same target title is idempotent no-op
            calls_before = len(self.server.calls_for("UpdateConversation"))
            idem = dispatcher.sync_source_title(
                "conv_src", "Initial Title", "[Relay] Initial Title", handoff_id=snap["handoff_id"]
            )
            self.assertFalse(idem["updated"])
            self.assertEqual(idem["reason"], "already_synced")
            self.assertEqual(len(self.server.calls_for("UpdateConversation")), calls_before)

            # Human-edited title MUST be preserved
            self.server.conversations["conv_src"]["annotations"]["title"] = "Human Renamed Session"
            preserved = dispatcher.sync_source_title(
                "conv_src", "[Relay] Initial Title", "[Relay 2] Initial Title", handoff_id=snap["handoff_id"]
            )
            self.assertFalse(preserved["updated"])
            self.assertEqual(preserved["reason"], "human_title_preserved")
            self.assertEqual(preserved["current_title"], "Human Renamed Session")
            self.assertEqual(len(self.server.calls_for("UpdateConversation")), calls_before)

    def test_6_lifecycle_hooks_and_run_hook_subprocess(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            outside = root / "outside"
            wt.mkdir()
            outside.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            dispatcher = AntigravityDispatcher(store, self.client)

            # --- SessionStart: untrusted / unmatched -> {} ---
            self.assertEqual(handle_session_start({"conversationId": "c0", "tags": ["untrusted-tag"]}, store=store), {})

            # Dispatch 1: tag-bound once when initialPromptSent=False
            s1 = _pack_sample(store, wt, auto_relay=True)
            d1 = dispatcher.dispatch_handoff(wt, s1["handoff_id"], model="gemini-explicit")
            tag1 = d1["creation_tag"]
            ss1 = handle_session_start(
                {"conversationId": d1["target_session_id"], "tags": [tag1], "initialPromptSent": False},
                store=store,
            )
            expected_instr = f"Use baton-relay to resume handoff {s1['handoff_id']}."
            self.assertEqual(ss1["hookSpecificOutput"]["additionalContext"], expected_instr)
            self.assertNotIn("STEP = 1", json.dumps(ss1))
            # Replay MUST be suppressed
            self.assertEqual(
                handle_session_start(
                    {"conversationId": d1["target_session_id"], "tags": [tag1], "initialPromptSent": False},
                    store=store,
                ),
                {},
            )

            # Dispatch 2: dedup with initialPromptSent=True suppresses SessionStart forever
            s2 = _pack_sample(store, wt, auto_relay=True)
            d2 = dispatcher.dispatch_handoff(wt, s2["handoff_id"], model="gemini-explicit")
            tag2 = d2["creation_tag"]
            self.assertEqual(
                handle_session_start(
                    {"conversationId": d2["target_session_id"], "metadata": {"tags": [tag2]}, "initialPromptSent": True},
                    store=store,
                ),
                {},
            )
            self.assertEqual(
                handle_session_start(
                    {"conversationId": d2["target_session_id"], "tags": [tag2], "initialPromptSent": False},
                    store=store,
                ),
                {},
            )

            # --- PreToolUse: soft advisory only, never blocks ---
            big_file = wt / "huge.txt"
            big_file.write_bytes(b"X" * (50 * 1024))
            (outside / "outside_huge.txt").write_bytes(b"Y" * (60 * 1024))

            small_res = handle_pre_tool_use(
                {"tool_name": "read_file", "tool_input": {"file_path": "work.py", "StartLine": 1, "EndLine": 10}, "worktree": str(wt)},
                store=store,
            )
            self.assertEqual(small_res, {"decision": "allow"})

            over_lines = handle_pre_tool_use(
                {"tool_name": "view_file", "tool_input": {"file_path": "work.py", "StartLine": 1, "EndLine": 650}, "worktree": str(wt)},
                store=store,
            )
            self.assertEqual(over_lines["decision"], "allow")
            self.assertIn("Large read advisory", over_lines["hookSpecificOutput"]["additionalContext"])

            over_bytes = handle_pre_tool_use(
                {"tool_name": "read_file", "tool_input": {"file_path": "huge.txt"}, "worktree": str(wt)},
                store=store,
            )
            self.assertEqual(over_bytes["decision"], "allow")
            self.assertIn("Large read advisory", over_bytes["hookSpecificOutput"]["additionalContext"])

            escaped = handle_pre_tool_use(
                {"tool_name": "read_file", "tool_input": {"file_path": "../outside/outside_huge.txt"}, "worktree": str(wt)},
                store=store,
            )
            self.assertEqual(escaped, {"decision": "allow"})

            # --- PostInvocation + PreInvocation: telemetry, subagent skip, and deduped lookahead ---
            sub_pre = handle_pre_invocation(
                {
                    "conversationId": "conv_sub_1",
                    "parentConversationId": "conv_root_1",
                    "observations": [
                        {"input_tokens": 90_000, "cached_tokens": 0, "cache_semantics": "included_in_input", "usage_scope": "single_turn"},
                        {"input_tokens": 96_000, "cached_tokens": 0, "cache_semantics": "included_in_input", "usage_scope": "single_turn"},
                    ],
                },
                store=store,
            )
            self.assertEqual(sub_pre, {"injectSteps": [], "terminationBehavior": ""})

            for step, tok in ((1, 80_100), (2, 85_100)):
                post = handle_post_invocation(
                    {
                        "conversationId": "conv_top_1",
                        "stepIdx": step,
                        "usage": {"input_tokens": tok, "cached_tokens": 0, "output_tokens": 200},
                        "cache_semantics": "included_in_input",
                        "usage_scope": "single_turn",
                        "stage": "coding",
                    },
                    store=store,
                )
                self.assertEqual(post, {"injectSteps": [], "terminationBehavior": ""})

            pre1 = handle_pre_invocation({"conversationId": "conv_top_1", "stepIdx": 3}, store=store)
            self.assertEqual(pre1["terminationBehavior"], "")
            self.assertEqual(len(pre1["injectSteps"]), 1)
            self.assertIn("soft_warn", pre1["injectSteps"][0]["text"])

            pre2 = handle_pre_invocation({"conversationId": "conv_top_1", "stepIdx": 4}, store=store)
            self.assertEqual(pre2, {"injectSteps": [], "terminationBehavior": ""})

            # --- Stop: strict preconditions vs valid dispatch & run_hook.py subprocess ---
            stop_wt = root / "stop_wt"
            stop_wt.mkdir()
            _init_git_repo(stop_wt)
            ws_stop = store.ensure_worktree(stop_wt)
            init_plan(
                store,
                ws_stop,
                goal="Verify Stop gating",
                batons=[
                    {"id": "B1", "title": "First", "exit_gate": "B1 done"},
                    {"id": "B2", "title": "Second", "exit_gate": "B2 done"},
                ],
            )
            s_ready = _pack_sample(store, stop_wt, auto_relay=True)
            self.server.conversations["conv_stop_src"] = {
                "conversationId": "conv_stop_src",
                "runState": "RUN_STATE_IDLE",
            }
            calls_before_stop = len(self.server.calls_for("CreateConversation"))

            base_stop = {
                "conversationId": "conv_stop_src",
                "worktree": str(stop_wt),
                "handoffId": s_ready["handoff_id"],
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "continuationActive": False,
                "autoRelayEnabled": True,
                "reentrantDispatchAllowed": True,
                "model": "gemini-explicit",
            }
            blocked_variants = [
                {**base_stop, "parentConversationId": "conv_parent"},
                {**base_stop, "nesting_depth": 1},
                {**base_stop, "terminationReason": "MAX_TOKENS"},
                {**base_stop, "fullyIdle": False},
                {**base_stop, "continuationActive": True},
                {**base_stop, "autoRelayEnabled": False},
                {**base_stop, "awaitingReview": True},
                {**base_stop, "reentrantDispatchAllowed": False},
            ]
            for bad_payload in blocked_variants:
                self.assertEqual(handle_stop(bad_payload, store=store, dispatcher=dispatcher), {"decision": "allow"})
            self.assertEqual(len(self.server.calls_for("CreateConversation")), calls_before_stop)

            # Awaiting review snapshot on separate worktree blocks Stop dispatch even if Stop payload enables autoRelayEnabled
            review_wt = root / "review_wt"
            review_wt.mkdir()
            _init_git_repo(review_wt)
            ws_rev = store.ensure_worktree(review_wt)
            init_plan(
                store,
                ws_rev,
                goal="Verify awaiting review stop",
                batons=[
                    {"id": "B1", "title": "First", "exit_gate": "B1 done"},
                    {"id": "B2", "title": "Second", "exit_gate": "B2 done"},
                ],
            )
            mark_baton_done(store, ws_rev, "B1", awaiting_review=True)
            s_review = _pack_sample(store, review_wt, auto_relay=True, awaiting_review=True)
            self.assertEqual(
                handle_stop(
                    {**base_stop, "worktree": str(review_wt), "handoffId": s_review["handoff_id"]},
                    store=store,
                    dispatcher=dispatcher,
                ),
                {"decision": "allow"},
            )
            self.assertEqual(len(self.server.calls_for("CreateConversation")), calls_before_stop)

            # Valid top-level Stop dispatch via run_hook.py subprocess for all 5 events
            sub_env = dict(os.environ)
            sub_env["BATON_STATE_DIR"] = str(store.state_dir)
            sub_env["ANTIGRAVITY_LS_ADDRESS"] = self.base_url
            sub_env["ANTIGRAVITY_CSRF_TOKEN"] = self.server.expected_csrf
            sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
            hook_script = str(REPO_ROOT / "adapters" / "antigravity" / "run_hook.py")

            for ev_name, ev_payload in (
                ("SessionStart", {"conversationId": "cli_c0", "tags": []}),
                ("PreToolUse", {"tool_name": "read_file", "tool_input": {"file_path": "work.py", "limit": 5}}),
                ("PreInvocation", {"conversationId": "cli_c0"}),
                ("PostInvocation", {"conversationId": "cli_c0", "stepIdx": 1}),
                ("Stop", base_stop),
            ):
                proc = subprocess.run(
                    [PY_EXE, "-B", "-X", "utf8", "-u", hook_script, "--event", ev_name],
                    input=json.dumps(ev_payload),
                    text=True,
                    capture_output=True,
                    env=sub_env,
                    cwd=str(stop_wt),
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                parsed_out = json.loads(proc.stdout.strip())
                self.assertIsInstance(parsed_out, dict)
                if ev_name in ("PreToolUse", "Stop"):
                    self.assertEqual(parsed_out["decision"], "allow")
                elif ev_name in ("PreInvocation", "PostInvocation"):
                    self.assertIn("injectSteps", parsed_out)
                    self.assertIn("terminationBehavior", parsed_out)

            self.assertEqual(len(self.server.calls_for("CreateConversation")), calls_before_stop + 1)
            self.assertEqual(list((REPO_ROOT / "adapters").rglob("__pycache__")), [])

    def test_7_four_domain_worktree_mutex_native_vs_t2(self) -> None:
        # Direction A: native binds first -> t2_loop raises WORKTREE_DRIVER_MUTEX (exit 5)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            snap = _pack_sample(store, wt, auto_relay=True)
            dispatcher = AntigravityDispatcher(store, self.client)
            dispatcher.dispatch_handoff(wt, snap["handoff_id"], model="gemini-explicit")

            with self.assertRaises(LeaseConflictError) as ctx_a:
                run_t2_loop(
                    store=store,
                    worktree=wt,
                    runner="claude",
                    initial_prompt="continue",
                    allow_headless_exec=True,
                    dry_run=True,
                )
            self.assertEqual(ctx_a.exception.code, "WORKTREE_DRIVER_MUTEX")
            self.assertEqual(ctx_a.exception.exit_code, EXIT_LEASE_CONFLICT)

        # Direction B: t2 binds first -> AntigravityDispatcher raises WORKTREE_DRIVER_MUTEX (exit 5)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt = root / "wt"
            wt.mkdir()
            _init_git_repo(wt)
            store = BatonStore(state_dir=root / "state")
            snap = _pack_sample(store, wt, auto_relay=True)
            run_t2_loop(
                store=store,
                worktree=wt,
                runner="codex",
                initial_prompt="start",
                allow_headless_exec=True,
                dry_run=True,
            )

            dispatcher = AntigravityDispatcher(store, self.client)
            with self.assertRaises(LeaseConflictError) as ctx_b:
                dispatcher.dispatch_handoff(wt, snap["handoff_id"], model="gemini-explicit")
            self.assertEqual(ctx_b.exception.code, "WORKTREE_DRIVER_MUTEX")
            self.assertEqual(ctx_b.exception.exit_code, EXIT_LEASE_CONFLICT)


if __name__ == "__main__":
    unittest.main()
