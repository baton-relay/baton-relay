# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Pure-stdlib T2 hop watchdog with wall/idle timeouts, watermark early-stop, and tree cleanup."""

from __future__ import annotations

import math
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable


def _ensure_core_path() -> None:
    try:
        import baton_core  # noqa: F401
        return
    except ImportError:
        pass
    repo_root = Path(__file__).resolve().parents[2]
    for cand in (
        repo_root / "src",
        repo_root / "scripts" / "baton.pyz",
        repo_root / "scripts",
        repo_root / "dist" / "baton.pyz",
        repo_root / "skills" / "baton-relay" / "scripts",
    ):
        if (cand.is_dir() and (cand / "baton_core").is_dir()) or (cand.is_file() and cand.suffix == ".pyz"):
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return


_ensure_core_path()

from baton_core.errors import ValidationError  # noqa: E402

WATCHDOG_EARLY_STOP_MODES = frozenset({"off", "hard_stop", "soft_handoff"})
WATCHDOG_STOP_REASONS = frozenset(
    {
        "hop_timeout",
        "idle_timeout",
        "watermark_hard_stop",
        "watermark_soft_handoff",
    }
)


def _check_positive_optional(val: float | None, name: str) -> float | None:
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValidationError("INVALID_WATCHDOG_CONFIG", f"{name} must be a finite number > 0.")
    fval = float(val)
    if not math.isfinite(fval) or fval <= 0.0:
        raise ValidationError("INVALID_WATCHDOG_CONFIG", f"{name} must be a finite number > 0, got {val!r}.")
    return fval


def _check_non_negative(val: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValidationError("INVALID_WATCHDOG_CONFIG", f"{name} must be a finite number >= 0.")
    fval = float(val)
    if not math.isfinite(fval) or fval < 0.0:
        raise ValidationError("INVALID_WATCHDOG_CONFIG", f"{name} must be a finite number >= 0, got {val!r}.")
    return fval


@dataclass(frozen=True)
class WatchdogConfig:
    """Validated per-hop T2 watchdog configuration."""

    hop_timeout_seconds: float | None = None
    idle_timeout_seconds: float | None = None
    watermark_early_stop: str = "off"
    watermark_grace_seconds: float = 0.0
    terminate_grace_seconds: float = 1.5

    def __post_init__(self) -> None:
        hop = _check_positive_optional(self.hop_timeout_seconds, "hop_timeout_seconds")
        idle = _check_positive_optional(self.idle_timeout_seconds, "idle_timeout_seconds")
        mode = str(self.watermark_early_stop or "").strip()
        if mode not in WATCHDOG_EARLY_STOP_MODES:
            raise ValidationError(
                "INVALID_WATCHDOG_CONFIG",
                f"watermark_early_stop must be one of {sorted(WATCHDOG_EARLY_STOP_MODES)}, got {self.watermark_early_stop!r}.",
            )
        wgrace = _check_non_negative(self.watermark_grace_seconds, "watermark_grace_seconds")
        tgrace = _check_non_negative(self.terminate_grace_seconds, "terminate_grace_seconds")
        object.__setattr__(self, "hop_timeout_seconds", hop)
        object.__setattr__(self, "idle_timeout_seconds", idle)
        object.__setattr__(self, "watermark_early_stop", mode)
        object.__setattr__(self, "watermark_grace_seconds", wgrace)
        object.__setattr__(self, "terminate_grace_seconds", tgrace)

    def is_enabled(self) -> bool:
        return (
            self.hop_timeout_seconds is not None
            or self.idle_timeout_seconds is not None
            or self.watermark_early_stop != "off"
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WatchdogTrip:
    """Immutable record emitted when HopWatchdog trips a guarded child hop."""

    reason: str
    stop_reason: str
    elapsed_seconds: float
    idle_seconds: float
    gate_action: str
    effective_tokens: int | None
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def spawn_kwargs_for_process_tree() -> dict[str, Any]:
    """Return subprocess.Popen kwargs that isolate child trees for reliable cleanup."""
    if os.name == "nt":
        flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flag} if flag else {}
    return {"start_new_session": True}


def terminate_process_tree(proc: subprocess.Popen[Any], *, grace_seconds: float = 1.5) -> None:
    """Terminate a child process and all of its descendants using stdlib primitives only."""
    grace = max(0.0, float(grace_seconds))
    pid = getattr(proc, "pid", None)
    if pid is None:
        return

    if os.name == "nt":
        if proc.poll() is None:
            if grace > 0.0:
                try:
                    soft = subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=min(2.0, max(0.5, grace)),
                    )
                    if soft.returncode == 0:
                        try:
                            proc.wait(timeout=grace)
                        except subprocess.TimeoutExpired:
                            pass
                except (OSError, subprocess.SubprocessError):
                    pass
            if proc.poll() is None:
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=5.0,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=min(1.5, grace) if grace > 0.0 else 0.2)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                pass
        return

    pgid: int | None = None
    try:
        pgid = os.getpgid(pid)
    except (OSError, AttributeError):
        pgid = None

    if proc.poll() is None:
        try:
            if pgid is not None:
                os.killpg(pgid, signal.SIGTERM)
            else:
                proc.terminate()
        except (ProcessLookupError, OSError):
            pass
        if grace > 0.0:
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                pass

    # Force-kill any surviving grandchildren in the child process group.
    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
    elif proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        pass


class HopWatchdog:
    """In-hop watchdog tracking wall clock, output/telemetry liveness, and context watermarks."""

    def __init__(
        self,
        config: WatchdogConfig,
        *,
        mono_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self._clock = mono_clock
        now = float(self._clock())
        self.started_at = now
        self.last_activity_at = now
        self.last_activity_source = "start"
        self.activity_events = 0
        self._watermark_triggered_at: float | None = None
        self._watermark_trigger_action: str | None = None
        self._watermark_trigger_tokens: int | None = None
        self._trip: WatchdogTrip | None = None
        self._lock = threading.Lock()

    def note_activity(self, source: str = "output", *, now: float | None = None) -> None:
        """Refresh the idle timer upon stdout, stderr, or telemetry progress."""
        ts = float(self._clock() if now is None else now)
        with self._lock:
            if ts >= self.last_activity_at:
                self.last_activity_at = ts
            self.last_activity_source = str(source or "output")
            self.activity_events += 1

    def _matches_watermark(self, gate_action: str) -> str | None:
        mode = self.config.watermark_early_stop
        if mode == "off":
            return None
        if gate_action == "hard_stop":
            return "watermark_hard_stop"
        if mode == "soft_handoff" and gate_action == "soft_handoff":
            return "watermark_soft_handoff"
        return None

    def evaluate(
        self,
        *,
        gate_action: str = "unknown",
        effective_tokens: int | None = None,
        now: float | None = None,
    ) -> WatchdogTrip | None:
        """Evaluate wall timeout, idle timeout, and watermark early-stop conditions."""
        ts = float(self._clock() if now is None else now)
        with self._lock:
            if self._trip is not None:
                return self._trip
            elapsed = max(0.0, ts - self.started_at)
            idle = max(0.0, ts - self.last_activity_at)

            if self.config.hop_timeout_seconds is not None and elapsed >= self.config.hop_timeout_seconds:
                self._trip = WatchdogTrip(
                    reason="hop_timeout",
                    stop_reason="hop_timeout",
                    elapsed_seconds=round(elapsed, 4),
                    idle_seconds=round(idle, 4),
                    gate_action=str(gate_action),
                    effective_tokens=effective_tokens,
                    detail=f"Hop wall time {elapsed:.3f}s reached hop_timeout_seconds={self.config.hop_timeout_seconds:.3f}s.",
                )
                return self._trip

            if self.config.idle_timeout_seconds is not None and idle >= self.config.idle_timeout_seconds:
                self._trip = WatchdogTrip(
                    reason="idle_timeout",
                    stop_reason="idle_timeout",
                    elapsed_seconds=round(elapsed, 4),
                    idle_seconds=round(idle, 4),
                    gate_action=str(gate_action),
                    effective_tokens=effective_tokens,
                    detail=f"No output or telemetry activity for {idle:.3f}s (idle_timeout_seconds={self.config.idle_timeout_seconds:.3f}s).",
                )
                return self._trip

            wm_reason = self._matches_watermark(str(gate_action))
            if wm_reason is not None:
                if self._watermark_triggered_at is None:
                    self._watermark_triggered_at = ts
                self._watermark_trigger_action = str(gate_action)
                self._watermark_trigger_tokens = effective_tokens
                grace_elapsed = max(0.0, ts - self._watermark_triggered_at)
                if grace_elapsed >= self.config.watermark_grace_seconds:
                    self._trip = WatchdogTrip(
                        reason=wm_reason,
                        stop_reason=wm_reason,
                        elapsed_seconds=round(elapsed, 4),
                        idle_seconds=round(idle, 4),
                        gate_action=str(gate_action),
                        effective_tokens=effective_tokens,
                        detail=(
                            f"Gate action {gate_action!r} tripped watermark_early_stop={self.config.watermark_early_stop!r} "
                            f"after {grace_elapsed:.3f}s grace (tokens={effective_tokens})."
                        ),
                    )
                    return self._trip
            else:
                self._watermark_triggered_at = None
                self._watermark_trigger_action = None
                self._watermark_trigger_tokens = None

            return None

    def snapshot(self, *, now: float | None = None) -> dict[str, Any]:
        """Return a structured, JSON-serializable summary of watchdog state for this hop."""
        ts = float(self._clock() if now is None else now)
        with self._lock:
            elapsed = max(0.0, ts - self.started_at)
            idle = max(0.0, ts - self.last_activity_at)
            trip = self._trip
            return {
                "enabled": self.config.is_enabled(),
                "tripped": trip is not None,
                "reason": trip.reason if trip is not None else None,
                "detail": trip.detail if trip is not None else None,
                "elapsed_seconds": round(trip.elapsed_seconds if trip is not None else elapsed, 4),
                "idle_seconds": round(trip.idle_seconds if trip is not None else idle, 4),
                "activity_events": self.activity_events,
                "last_activity_source": self.last_activity_source,
                "watermark_grace_started": self._watermark_triggered_at is not None,
                "config": self.config.to_dict(),
            }
