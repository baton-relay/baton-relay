#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Cross-platform zero-dependency installer, hook merger, verifier, and uninstaller for Baton Relay."""

from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

try:
    from scripts import validate_plugin
except ImportError:
    _SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    import validate_plugin

ALL_HOSTS = ("auto", "antigravity", "claude", "codex", "gemini", "dsh", "cursor", "generic")
DETECT_ORDER = ("antigravity", "claude", "codex", "gemini", "dsh", "cursor")
STANDALONE_HOSTS = ("claude", "codex", "gemini", "dsh", "cursor", "generic")
HOOK_HOSTS = frozenset({"claude", "gemini"})

HOST_DOTDIRS: dict[str, tuple[str, ...]] = {
    "antigravity": (".gemini", "antigravity"),
    "claude": (".claude",),
    "codex": (".codex",),
    "gemini": (".gemini",),
    "dsh": (".dsh",),
    "cursor": (".cursor",),
}
HOST_BINS: dict[str, str] = {
    "antigravity": "agy",
    "claude": "claude",
    "codex": "codex",
    "gemini": "gemini",
    "dsh": "dsh",
    "cursor": "cursor",
}
DEFAULT_SKILL_RELS: dict[str, tuple[str, ...]] = {
    "claude": (".claude", "skills", "baton-relay"),
    "codex": (".codex", "skills", "baton-relay"),
    "gemini": (".gemini", "skills", "baton-relay"),
    "dsh": (".dsh", "skills", "baton-relay"),
    "cursor": (".cursor", "skills", "baton-relay"),
    "generic": (".agents", "skills", "baton-relay"),
}
SETTINGS_RELS: dict[str, tuple[str, ...]] = {
    "claude": (".claude", "settings.json"),
    "gemini": (".gemini", "settings.json"),
}
ADAPTER_UNIVERSAL_FILES: tuple[str, ...] = (
    "__init__.py",
    "claude_settings_snippet.json",
    "gemini_settings_snippet.json",
    "t1_hooks.py",
    "t2_loop.py",
    "t2_watchdog.py",
)


class InstallError(RuntimeError):
    """Structured installation or validation failure."""

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _is_skipped_name(name: str) -> bool:
    return name == "__pycache__" or name.endswith(".pyc") or name == ".DS_Store"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _safe_unlink_tree(target: Path, allowed_root: Path) -> int:
    """Safely remove target tree strictly inside allowed_root without rmtree."""
    root_res = allowed_root.resolve()
    if target.is_symlink():
        if not target.parent.resolve().is_relative_to(root_res):
            raise InstallError("UNSAFE_PATH", f"Refusing symlink outside {root_res}: {target}")
        target.unlink()
        return 1
    if not target.exists():
        return 0
    target_res = target.resolve()
    if target_res == root_res or not target_res.is_relative_to(root_res):
        raise InstallError("UNSAFE_PATH", f"Refusing deletion outside {root_res}: {target_res}")

    removed = 0
    for cur_root, dirs, files in os.walk(target_res, topdown=False, followlinks=False):
        cur_path = Path(cur_root)
        for fname in files:
            fp = cur_path / fname
            if fp.is_symlink():
                if not fp.parent.resolve().is_relative_to(root_res):
                    raise InstallError("UNSAFE_PATH", f"Refusing symlink escape: {fp}")
                fp.unlink()
            else:
                if not fp.resolve().is_relative_to(root_res):
                    raise InstallError("UNSAFE_PATH", f"Refusing file escape: {fp}")
                fp.unlink()
            removed += 1
        for dname in dirs:
            dp = cur_path / dname
            if dp.is_symlink():
                if not dp.parent.resolve().is_relative_to(root_res):
                    raise InstallError("UNSAFE_PATH", f"Refusing dir symlink escape: {dp}")
                dp.unlink()
            else:
                if not dp.resolve().is_relative_to(root_res):
                    raise InstallError("UNSAFE_PATH", f"Refusing dir escape: {dp}")
                dp.rmdir()
    target_res.rmdir()
    return removed


def _copy_tree_filtered(src_dir: Path, dst_dir: Path, *, exclude_top: frozenset[str] = frozenset()) -> int:
    if not src_dir.is_dir() or src_dir.is_symlink():
        raise InstallError("INVALID_SOURCE_DIR", f"Source directory missing or invalid: {src_dir}")
    src_res = src_dir.resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for cur_root, dirs, files in os.walk(src_res, followlinks=False):
        cur_path = Path(cur_root)
        rel_dir = cur_path.relative_to(src_res)
        dirs[:] = sorted(
            d
            for d in dirs
            if not _is_skipped_name(d) and not (rel_dir == Path(".") and d in exclude_top)
        )
        for dname in dirs:
            dp = cur_path / dname
            if dp.is_symlink():
                raise InstallError("SYMLINK_PROHIBITED", f"Symlink prohibited in source tree: {dp}")
            (dst_dir / rel_dir / dname).mkdir(parents=True, exist_ok=True)
        for fname in sorted(files):
            if _is_skipped_name(fname) or (rel_dir == Path(".") and fname in exclude_top):
                continue
            fp = cur_path / fname
            if fp.is_symlink():
                raise InstallError("SYMLINK_PROHIBITED", f"Symlink prohibited in source tree: {fp}")
            out_file = dst_dir / rel_dir / fname
            out_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fp, out_file)
            copied += 1
    return copied


def _resolve_source_layout(source_dir: Path) -> dict[str, Any]:
    src = source_dir.expanduser().resolve()
    repo_skill = src / "skills" / "baton-relay"
    if (repo_skill / "SKILL.md").is_file():
        kind = "repo"
        skill_dir = repo_skill
        adapters_dir = src / "adapters"
    elif (src / "SKILL.md").is_file():
        kind = "universal"
        skill_dir = src
        adapters_dir = src / "adapters"
    else:
        raise InstallError(
            "INVALID_SOURCE_DIR",
            f"Neither {repo_skill / 'SKILL.md'} nor {src / 'SKILL.md'} exists.",
            {"source_dir": str(src)},
        )

    uni_dir = adapters_dir / "universal"
    if not (adapters_dir / "__init__.py").is_file() or not (uni_dir / "t1_hooks.py").is_file() or not (uni_dir / "t2_loop.py").is_file():
        raise InstallError(
            "INVALID_SOURCE_DIR",
            f"Universal adapter files missing under {uni_dir}.",
            {"source_dir": str(src)},
        )

    has_entry = (
        (skill_dir / "scripts" / "baton.pyz").is_file()
        or ((skill_dir / "scripts" / "baton.py").is_file() and (skill_dir / "scripts" / "baton_core" / "__init__.py").is_file())
    )
    if not has_entry:
        raise InstallError(
            "INVALID_SOURCE_DIR",
            f"Skill scripts entrypoint missing under {skill_dir / 'scripts'}.",
            {"source_dir": str(src)},
        )

    return {
        "kind": kind,
        "source_root": src,
        "skill_dir": skill_dir,
        "adapters_dir": adapters_dir,
        "has_plugin_manifest": (src / "plugin.json").is_file() and (src / "hooks.json").is_file(),
    }


def detect_hosts(home_dir: Path, *, check_path: bool = True) -> list[str]:
    detected: list[str] = []
    for host in DETECT_ORDER:
        dot_path = home_dir.joinpath(*HOST_DOTDIRS[host])
        has_dir = dot_path.is_dir()
        has_bin = check_path and (shutil.which(HOST_BINS[host]) is not None)
        if has_dir or has_bin:
            detected.append(host)
    return detected


def _quote_win_arg(tok: str) -> str:
    if tok and not any(ch.isspace() or ch in '"&()^|<>' for ch in tok):
        return tok
    if any(ch.isspace() or ch == '"' for ch in tok):
        return subprocess.list2cmdline([tok])
    return f'"{tok}"'


def format_hook_command(python_exe: str, hook_script: Path, host: str, event: str) -> str:
    argv = [python_exe, "-B", "-X", "utf8", "-u", str(hook_script.resolve()), "--host", host, "--event", event]
    if os.name == "nt":
        return " ".join(_quote_win_arg(tok) for tok in argv)
    return shlex.join(argv)


def _is_baton_hook(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    name = str(entry.get("name") or "")
    cmd = str(entry.get("command") or "")
    return name.startswith("baton-t1-") or ("t1_hooks.py" in cmd)


def _load_settings_strict(settings_path: Path) -> tuple[dict[str, Any], bool]:
    if not settings_path.exists():
        return {}, False
    try:
        raw = settings_path.read_text(encoding="utf-8")
        obj = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        raise InstallError("INVALID_SETTINGS_JSON", f"Malformed settings JSON at {settings_path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise InstallError("INVALID_SETTINGS_SCHEMA", f"Settings root must be a JSON object: {settings_path}")
    if "hooks" in obj and not isinstance(obj["hooks"], dict):
        raise InstallError("INVALID_SETTINGS_SCHEMA", f"Settings 'hooks' field must be an object: {settings_path}")
    return obj, True


def _backup_settings(settings_path: Path) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cand = settings_path.with_name(f"{settings_path.name}.bak.{ts}")
    idx = 1
    while cand.exists():
        cand = settings_path.with_name(f"{settings_path.name}.bak.{ts}.{idx}")
        idx += 1
    shutil.copy2(settings_path, cand)
    return cand


def _build_desired_hooks(host: str, snippet_dir: Path, hook_script: Path, python_exe: str) -> dict[str, list[dict[str, Any]]]:
    snippet_path = snippet_dir / f"{host}_settings_snippet.json"
    if not snippet_path.is_file():
        raise InstallError("MISSING_HOOK_SNIPPET", f"Hook template missing: {snippet_path}")
    raw = json.loads(snippet_path.read_text(encoding="utf-8"))
    desired = copy.deepcopy(raw["hooks"])
    for event_name, groups in desired.items():
        for group in groups:
            for item in group.get("hooks", []):
                if isinstance(item, dict) and (item.get("type") == "command" or _is_baton_hook(item)):
                    item["command"] = format_hook_command(python_exe, hook_script, host, event_name)
    return desired


def _merge_hooks(settings: dict[str, Any], desired_hooks: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    out = copy.deepcopy(settings)
    hooks_obj = out.setdefault("hooks", {})
    for event_name, desired_groups in desired_hooks.items():
        raw_list = hooks_obj.get(event_name, [])
        if not isinstance(raw_list, list):
            raise InstallError("INVALID_SETTINGS_SCHEMA", f"Settings hooks.{event_name} must be a list.")
        cleaned: list[Any] = []
        insert_idx: int | None = None
        for idx, entry in enumerate(raw_list):
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                kept_sub = [h for h in entry["hooks"] if not _is_baton_hook(h)]
                if len(kept_sub) != len(entry["hooks"]) and insert_idx is None:
                    insert_idx = len(cleaned)
                if kept_sub:
                    new_group = copy.deepcopy(entry)
                    new_group["hooks"] = kept_sub
                    cleaned.append(new_group)
            elif _is_baton_hook(entry):
                if insert_idx is None:
                    insert_idx = len(cleaned)
            else:
                cleaned.append(copy.deepcopy(entry))
        pos = len(cleaned) if insert_idx is None else insert_idx
        for offset, grp in enumerate(desired_groups):
            cleaned.insert(pos + offset, copy.deepcopy(grp))
        hooks_obj[event_name] = cleaned
    return out


def _remove_baton_hooks(settings: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    out = copy.deepcopy(settings)
    hooks_obj = out.get("hooks")
    if not isinstance(hooks_obj, dict):
        return out, False
    new_hooks: dict[str, Any] = {}
    for event_name, raw_list in hooks_obj.items():
        if not isinstance(raw_list, list):
            new_hooks[event_name] = copy.deepcopy(raw_list)
            continue
        cleaned: list[Any] = []
        for entry in raw_list:
            if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                kept = [h for h in entry["hooks"] if not _is_baton_hook(h)]
                if kept:
                    grp = copy.deepcopy(entry)
                    grp["hooks"] = kept
                    cleaned.append(grp)
            elif not _is_baton_hook(entry):
                cleaned.append(copy.deepcopy(entry))
        if cleaned:
            new_hooks[event_name] = cleaned
    if new_hooks:
        out["hooks"] = new_hooks
    else:
        out.pop("hooks", None)
    return out, (out != settings)


def find_duplicates(home_dir: Path, *, check_agy_cli: bool = False) -> list[dict[str, Any]]:
    dups: list[dict[str, Any]] = []
    claude_skill = home_dir / ".claude" / "skills" / "baton-relay"
    claude_plugins = home_dir / ".claude" / "plugins"
    claude_plug_hits: list[str] = []
    if claude_plugins.is_dir():
        direct = claude_plugins / "baton-relay"
        if direct.exists():
            claude_plug_hits.append(str(direct))
        cache_dir = claude_plugins / "cache"
        if cache_dir.is_dir():
            for match in sorted(cache_dir.rglob("baton-relay")):
                claude_plug_hits.append(str(match))
        reg_file = claude_plugins / "installed_plugins.json"
        if reg_file.is_file():
            try:
                if "baton-relay" in reg_file.read_text(encoding="utf-8", errors="ignore"):
                    claude_plug_hits.append(str(reg_file))
            except OSError:
                pass
    if claude_skill.exists() and claude_plug_hits:
        dups.append({
            "host": "claude",
            "kind": "plugin_and_standalone",
            "paths": [str(claude_skill), *claude_plug_hits],
            "resolution": "Remove standalone ~/.claude/skills/baton-relay or uninstall the Claude plugin.",
        })

    ag_skill = home_dir / ".gemini" / "antigravity" / "skills" / "baton-relay"
    gem_skill = home_dir / ".gemini" / "skills" / "baton-relay"
    if ag_skill.exists() and gem_skill.exists():
        dups.append({
            "host": "gemini",
            "kind": "antigravity_and_gemini_skills",
            "paths": [str(ag_skill), str(gem_skill)],
            "resolution": "Keep only one baton-relay skill copy under .gemini or .gemini/antigravity.",
        })

    ag_plugins_dir = home_dir / ".gemini" / "antigravity" / "plugins"
    ag_plug_hits: list[str] = []
    if ag_plugins_dir.is_dir() and (ag_plugins_dir / "baton-relay").exists():
        ag_plug_hits.append(str(ag_plugins_dir / "baton-relay"))
    if check_agy_cli and shutil.which("agy"):
        proc = subprocess.run(["agy", "plugin", "list", "--json"], capture_output=True, text=True, check=False)
        if proc.returncode == 0 and "baton-relay" in proc.stdout:
            ag_plug_hits.append("agy:plugin:baton-relay")
    if ag_plug_hits and (ag_skill.exists() or gem_skill.exists()):
        paths = [str(p) for p in (ag_skill, gem_skill) if p.exists()] + ag_plug_hits
        dups.append({
            "host": "antigravity",
            "kind": "plugin_and_standalone",
            "paths": paths,
            "resolution": "Keep the native Antigravity plugin and remove duplicate standalone skill copies.",
        })
    return dups


def _clean_sub_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _verify_settings_hooks(settings_path: Path, expected_t1: Path) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    info: dict[str, Any] = {"path": str(settings_path), "baton_events": [], "checked_commands": 0}
    try:
        data, existed = _load_settings_strict(settings_path)
    except InstallError as exc:
        return [exc.message], info
    if not existed:
        return [], info
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return [], info

    expected_res = expected_t1.resolve()
    for event_name, groups in hooks.items():
        if not isinstance(groups, list):
            errors.append(f"Malformed hook list for event {event_name} in {settings_path}")
            continue
        event_hits = 0
        for grp in groups:
            candidates = grp.get("hooks", []) if isinstance(grp, dict) and isinstance(grp.get("hooks"), list) else [grp]
            for item in candidates:
                if not _is_baton_hook(item):
                    continue
                event_hits += 1
                info["baton_events"].append(event_name)
                cmd = str(item.get("command") or "").strip()
                if not cmd:
                    errors.append(f"Empty baton hook command for {event_name} in {settings_path}")
                    continue
                try:
                    tokens = shlex.split(cmd, posix=(os.name != "nt"))
                except ValueError as exc:
                    errors.append(f"Unparseable hook command for {event_name}: {exc}")
                    continue
                cleaned_toks = [
                    t[1:-1] if len(t) >= 2 and t[0] == '"' and t[-1] == '"' else t
                    for t in tokens
                ]
                t1_tok = next((t for t in cleaned_toks if Path(t).name == "t1_hooks.py"), None)
                if not t1_tok:
                    errors.append(f"Hook command missing t1_hooks.py target for {event_name}: {cmd}")
                    continue
                t1_path = Path(t1_tok)
                if not t1_path.is_absolute():
                    errors.append(f"Hook t1_hooks.py path must be absolute for {event_name}: {t1_tok}")
                elif not t1_path.is_file():
                    errors.append(f"Hook t1_hooks.py target missing on disk for {event_name}: {t1_tok}")
                elif t1_path.resolve() != expected_res:
                    errors.append(f"Hook t1_hooks.py points outside installed dir for {event_name}: {t1_tok}")
                info["checked_commands"] += 1
        if event_hits > 1:
            errors.append(f"Duplicate baton hook entries ({event_hits}) for event {event_name} in {settings_path}")
    return errors, info


def _resolve_standalone_paths(host: str, home_dir: Path, target_dir: Path | None) -> tuple[Path, Path | None]:
    skill_dir = target_dir.expanduser().resolve() if target_dir is not None else home_dir.joinpath(*DEFAULT_SKILL_RELS[host])
    settings_path = home_dir.joinpath(*SETTINGS_RELS[host]) if host in SETTINGS_RELS else None
    return skill_dir, settings_path


def _verify_standalone(
    host: str,
    skill_dir: Path,
    settings_path: Path | None,
) -> dict[str, Any]:
    errors: list[str] = []
    if not skill_dir.is_dir():
        errors.append(f"Installed skill directory missing: {skill_dir}")
    if not (skill_dir / "SKILL.md").is_file():
        errors.append(f"Missing SKILL.md at {skill_dir / 'SKILL.md'}")

    pyz = skill_dir / "scripts" / "baton.pyz"
    py = skill_dir / "scripts" / "baton.py"
    core_init = skill_dir / "scripts" / "baton_core" / "__init__.py"
    entry: Path | None = None
    if pyz.is_file():
        entry = pyz
    elif py.is_file() and core_init.is_file():
        entry = py
    else:
        errors.append(f"Missing baton entrypoint (scripts/baton.pyz or scripts/baton.py + baton_core) in {skill_dir}")

    t1_path = skill_dir / "adapters" / "universal" / "t1_hooks.py"
    t2_path = skill_dir / "adapters" / "universal" / "t2_loop.py"
    if not (skill_dir / "adapters" / "__init__.py").is_file():
        errors.append(f"Missing adapters/__init__.py in {skill_dir}")
    for fname in ADAPTER_UNIVERSAL_FILES:
        if not (skill_dir / "adapters" / "universal" / fname).is_file():
            errors.append(f"Missing adapters/universal/{fname} in {skill_dir}")

    version_ok = False
    t1_ok = False
    env = _clean_sub_env()
    if entry is not None:
        proc = subprocess.run(
            [sys.executable, "-B", str(entry), "--json", "version"],
            cwd=str(skill_dir),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            errors.append(f"baton version failed (exit {proc.returncode}): {proc.stderr.strip()}")
        else:
            try:
                vdata = json.loads(proc.stdout)
                version_ok = bool(vdata.get("ok") is True)
                if not version_ok:
                    errors.append("baton --json version returned ok != true")
            except json.JSONDecodeError as exc:
                errors.append(f"baton --json version invalid JSON: {exc}")

    if t1_path.is_file():
        t1_host = host if host in ("claude", "gemini", "codex", "dsh") else "claude"
        t1_ev = "BeforeTool" if t1_host == "gemini" else "PreToolUse"
        t1_proc = subprocess.run(
            [sys.executable, "-B", str(t1_path), "--host", t1_host, "--event", t1_ev],
            cwd=str(skill_dir),
            env=env,
            input="{}",
            capture_output=True,
            text=True,
            check=False,
        )
        if t1_proc.returncode != 0:
            errors.append(f"t1_hooks.py check failed (exit {t1_proc.returncode}): {t1_proc.stderr.strip()}")
        else:
            try:
                json.loads(t1_proc.stdout)
                t1_ok = True
            except json.JSONDecodeError as exc:
                errors.append(f"t1_hooks.py invalid JSON output: {exc}")

    hook_info: dict[str, Any] = {}
    if settings_path is not None and settings_path.exists():
        h_errs, hook_info = _verify_settings_hooks(settings_path, t1_path)
        errors.extend(h_errs)

    return {
        "host": host,
        "ok": len(errors) == 0,
        "installed_dir": str(skill_dir),
        "entrypoint": str(entry) if entry else None,
        "t1_hooks_path": str(t1_path),
        "t2_loop_path": str(t2_path),
        "version_ok": version_ok,
        "t1_import_ok": t1_ok,
        "hooks": hook_info,
        "errors": errors,
    }


def _install_standalone(
    host: str,
    layout: dict[str, Any],
    skill_dir: Path,
    settings_path: Path | None,
    *,
    with_hooks: bool,
    dry_run: bool,
) -> dict[str, Any]:
    warnings: list[str] = []
    hooks_updated = False
    backup_path: str | None = None
    planned_hooks: list[str] = []
    python_exe = os.path.abspath(sys.executable)
    target_t1 = skill_dir / "adapters" / "universal" / "t1_hooks.py"

    if with_hooks and host not in HOOK_HOSTS:
        warnings.append(f"--with-hooks applies only to claude and gemini; skipped hooks for {host}.")

    if with_hooks and host in HOOK_HOSTS and settings_path is not None:
        settings_obj, existed = _load_settings_strict(settings_path)
        snippet_dir = layout["adapters_dir"] / "universal"
        desired_hooks = _build_desired_hooks(host, snippet_dir, target_t1, python_exe)
        planned_hooks = sorted(desired_hooks.keys())
        if not dry_run:
            merged = _merge_hooks(settings_obj, desired_hooks)
            if existed:
                backup_path = str(_backup_settings(settings_path))
            _atomic_write_text(settings_path, json.dumps(merged, ensure_ascii=True, indent=2) + "\n")
            hooks_updated = True

    if dry_run:
        return {
            "host": host,
            "ok": True,
            "installed_dir": str(skill_dir),
            "adapters_synced": False,
            "hooks_updated": False,
            "backup_path": None,
            "planned_hooks": planned_hooks,
            "warnings": warnings,
        }

    exclude = frozenset({"adapters"}) if layout["kind"] == "universal" else frozenset()
    _copy_tree_filtered(layout["skill_dir"], skill_dir, exclude_top=exclude)

    dst_scripts = skill_dir / "scripts"
    src_scripts = layout["skill_dir"] / "scripts"
    if (src_scripts / "baton.pyz").is_file():
        stale_py = dst_scripts / "baton.py"
        if stale_py.exists():
            stale_py.unlink()
        stale_core = dst_scripts / "baton_core"
        if stale_core.exists():
            _safe_unlink_tree(stale_core, dst_scripts)
    else:
        stale_pyz = dst_scripts / "baton.pyz"
        if stale_pyz.exists():
            stale_pyz.unlink()

    dst_adapters = skill_dir / "adapters"
    dst_adapters.mkdir(parents=True, exist_ok=True)
    shutil.copy2(layout["adapters_dir"] / "__init__.py", dst_adapters / "__init__.py")
    _copy_tree_filtered(layout["adapters_dir"] / "universal", dst_adapters / "universal")

    return {
        "host": host,
        "ok": True,
        "installed_dir": str(skill_dir),
        "adapters_synced": True,
        "hooks_updated": hooks_updated,
        "backup_path": backup_path,
        "planned_hooks": planned_hooks,
        "warnings": warnings,
    }


def _uninstall_standalone(
    host: str,
    skill_dir: Path,
    settings_path: Path | None,
    home_dir: Path,
    *,
    target_override: bool,
    dry_run: bool,
) -> dict[str, Any]:
    warnings: list[str] = []
    hooks_updated = False
    backup_path: str | None = None
    removed_dir = False

    skill_res = skill_dir.resolve()
    home_res = home_dir.resolve()
    if skill_res == home_res or skill_res == skill_res.parent:
        raise InstallError("UNSAFE_PATH", f"Refusing uninstall on protected directory: {skill_res}")
    if target_override and skill_res.exists() and not (skill_res / "SKILL.md").is_file() and skill_res.name != "baton-relay":
        raise InstallError("UNSAFE_PATH", f"Target does not look like a baton-relay skill directory: {skill_res}")
    allowed_root = skill_res.parent

    hooks_changed = False
    cleaned_settings: dict[str, Any] = {}
    if settings_path is not None and settings_path.exists():
        cur_settings, _ = _load_settings_strict(settings_path)
        cleaned_settings, hooks_changed = _remove_baton_hooks(cur_settings)

    if not skill_res.exists() and not hooks_changed:
        warnings.append(f"No standalone baton-relay installation found for {host} at {skill_res}.")

    if dry_run:
        return {
            "host": host,
            "ok": True,
            "installed_dir": str(skill_res),
            "removed_dir": False,
            "would_remove_dir": skill_res.exists(),
            "hooks_updated": False,
            "would_update_hooks": hooks_changed,
            "backup_path": None,
            "warnings": warnings,
        }

    if settings_path is not None and settings_path.exists() and hooks_changed:
        backup_path = str(_backup_settings(settings_path))
        _atomic_write_text(settings_path, json.dumps(cleaned_settings, ensure_ascii=True, indent=2) + "\n")
        hooks_updated = True

    if skill_res.exists():
        _safe_unlink_tree(skill_res, allowed_root)
        removed_dir = True

    return {
        "host": host,
        "ok": True,
        "installed_dir": str(skill_res),
        "removed_dir": removed_dir,
        "hooks_updated": hooks_updated,
        "backup_path": backup_path,
        "warnings": warnings,
    }


def _antigravity_validate_step(source_root: Path, mode: str) -> str:
    if mode == validate_plugin.MODE_DIST:
        return f"agy plugin validate --strict {source_root}"
    val_script = Path(__file__).resolve().with_name("validate_plugin.py")
    return f"{Path(sys.executable).name} -B {val_script} --mode source {source_root}"


def _handle_antigravity(
    action: str,
    source_root: Path,
    home_dir: Path,
    *,
    has_plugin_manifest: bool,
    dry_run: bool,
    isolated_home: bool,
) -> dict[str, Any]:
    agy_bin = shutil.which("agy")
    mode = validate_plugin.detect_validate_mode(source_root)
    val_script = Path(__file__).resolve().with_name("validate_plugin.py")
    val_cmd = (
        validate_plugin.build_validate_command(source_root, mode=mode, agy_bin=agy_bin)
        if mode == validate_plugin.MODE_DIST
        else [sys.executable, "-B", str(val_script), "--mode", "source", "--json", str(source_root)]
    )
    inst_cmd = [agy_bin or "agy", "plugin", "install", str(source_root)]
    uninst_cmd = [agy_bin or "agy", "plugin", "uninstall", "baton-relay"]
    warnings: list[str] = []
    next_steps: list[str] = []

    if action in ("install", "dry_run"):
        if not has_plugin_manifest:
            raise InstallError(
                "MISSING_PLUGIN_MANIFEST",
                f"Antigravity plugin install requires plugin.json and hooks.json at {source_root}.",
            )
        if dry_run:
            if not agy_bin:
                warnings.append("agy CLI not found on PATH; showing planned plugin commands.")
            next_steps.append(_antigravity_validate_step(source_root, mode))
            next_steps.append(f"agy plugin install {source_root}")
            return {
                "host": "antigravity",
                "ok": True,
                "validate_mode": mode,
                "installed_dir": str(home_dir / ".gemini" / "antigravity"),
                "adapters_synced": False,
                "hooks_updated": False,
                "backup_path": None,
                "planned_commands": [val_cmd, inst_cmd],
                "warnings": warnings,
                "next_steps": next_steps,
            }
        if isolated_home or not agy_bin:
            reason = "isolated --home-dir set" if isolated_home else "agy CLI not found on PATH"
            warnings.append(f"Skipped invoking global agy plugin install ({reason}).")
            next_steps.append(_antigravity_validate_step(source_root, mode))
            next_steps.append(f"agy plugin install {source_root}")
            return {
                "host": "antigravity",
                "ok": bool(isolated_home),
                "validate_mode": mode,
                "installed_dir": str(home_dir / ".gemini" / "antigravity"),
                "adapters_synced": False,
                "hooks_updated": False,
                "backup_path": None,
                "warnings": warnings,
                "next_steps": next_steps,
            }
        val_res = validate_plugin.validate_plugin(source_root, mode=mode, agy_bin=agy_bin)
        if not val_res["ok"]:
            raise InstallError(
                "PLUGIN_VALIDATE_FAILED",
                str(val_res.get("message") or val_res.get("stderr") or "Antigravity plugin validation failed."),
                detail={
                    "validate_mode": mode,
                    "findings": val_res.get("findings", []),
                    "blocking_findings": val_res.get("blocking_findings", []),
                    "filtered_findings": val_res.get("filtered_findings", []),
                },
            )
        i_proc = subprocess.run(inst_cmd, capture_output=True, text=True, check=False)
        if i_proc.returncode != 0:
            raise InstallError("PLUGIN_INSTALL_FAILED", i_proc.stderr.strip() or i_proc.stdout.strip())
        return {
            "host": "antigravity",
            "ok": True,
            "validate_mode": mode,
            "validation": val_res,
            "installed_dir": str(home_dir / ".gemini" / "antigravity"),
            "adapters_synced": True,
            "hooks_updated": False,
            "backup_path": None,
            "warnings": warnings,
            "next_steps": next_steps,
        }

    if action == "verify":
        errors: list[str] = []
        plugin_installed = False
        if agy_bin and not isolated_home:
            l_proc = subprocess.run([agy_bin, "plugin", "list", "--json"], capture_output=True, text=True, check=False)
            if l_proc.returncode == 0:
                plugin_installed = "baton-relay" in l_proc.stdout
            else:
                errors.append(f"agy plugin list failed: {l_proc.stderr.strip()}")
        else:
            ag_plug = home_dir / ".gemini" / "antigravity" / "plugins" / "baton-relay"
            plugin_installed = ag_plug.exists()
        if not plugin_installed:
            errors.append("baton-relay Antigravity plugin not detected as installed.")
        return {
            "host": "antigravity",
            "ok": len(errors) == 0,
            "installed_dir": str(home_dir / ".gemini" / "antigravity"),
            "plugin_installed": plugin_installed,
            "errors": errors,
        }

    # uninstall
    if dry_run or isolated_home or not agy_bin:
        if not agy_bin:
            warnings.append("agy CLI not found on PATH.")
        return {
            "host": "antigravity",
            "ok": True,
            "installed_dir": str(home_dir / ".gemini" / "antigravity"),
            "removed_dir": False,
            "hooks_updated": False,
            "backup_path": None,
            "planned_commands": [uninst_cmd],
            "warnings": warnings,
        }
    u_proc = subprocess.run(uninst_cmd, capture_output=True, text=True, check=False)
    if u_proc.returncode != 0:
        warnings.append(u_proc.stderr.strip() or u_proc.stdout.strip() or "agy plugin uninstall returned non-zero")
    return {
        "host": "antigravity",
        "ok": u_proc.returncode == 0,
        "installed_dir": str(home_dir / ".gemini" / "antigravity"),
        "removed_dir": u_proc.returncode == 0,
        "hooks_updated": False,
        "backup_path": None,
        "warnings": warnings,
    }


def run_installer(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    home_dir = (args.home_dir or Path.home()).expanduser().resolve()
    source_dir = (args.source_dir or REPO_ROOT).expanduser().resolve()
    isolated_home = args.home_dir is not None
    check_path = not isolated_home
    detected_hosts = detect_hosts(home_dir, check_path=check_path)

    if args.verify:
        action = "verify"
    elif args.uninstall:
        action = "uninstall"
    elif args.dry_run:
        action = "dry_run"
    else:
        action = "install"

    warnings: list[str] = []
    next_steps: list[str] = []

    if args.host != "auto":
        targets = [args.host]
    elif args.target_dir is not None:
        targets = ["generic"]
    elif action == "verify":
        installed = [h for h in STANDALONE_HOSTS if home_dir.joinpath(*DEFAULT_SKILL_RELS[h]).exists()]
        if installed:
            targets = installed
        elif detected_hosts == ["antigravity"]:
            targets = ["antigravity"]
        else:
            targets = [h for h in detected_hosts if h in STANDALONE_HOSTS] or ["generic"]
    elif action == "uninstall":
        installed = [h for h in STANDALONE_HOSTS if home_dir.joinpath(*DEFAULT_SKILL_RELS[h]).exists()]
        targets = installed or (["antigravity"] if detected_hosts == ["antigravity"] else ["generic"])
    else:
        standalone_det = [h for h in detected_hosts if h in STANDALONE_HOSTS]
        if standalone_det:
            targets = standalone_det
            if "antigravity" in detected_hosts:
                ag_mode = validate_plugin.detect_validate_mode(source_dir)
                next_steps.append(_antigravity_validate_step(source_dir, ag_mode))
                next_steps.append(f"agy plugin install {source_dir}")
        elif "antigravity" in detected_hosts:
            targets = ["antigravity"]
        else:
            targets = ["generic"]

    if args.target_dir is not None and len(targets) > 1:
        raise InstallError("AMBIGUOUS_TARGET_DIR", "--target-dir requires a single target host (specify --host).")

    needs_standalone_layout = any(t != "antigravity" for t in targets)
    layout: dict[str, Any] | None = None
    if action in ("install", "dry_run") and needs_standalone_layout:
        layout = _resolve_source_layout(source_dir)

    results: list[dict[str, Any]] = []
    installed_dirs: dict[str, str] = {}
    backup_paths: dict[str, str] = {}

    for target in targets:
        if target == "antigravity":
            has_manifest = (
                layout["has_plugin_manifest"]
                if layout
                else ((source_dir / "plugin.json").is_file() and (source_dir / "hooks.json").is_file())
            )
            res = _handle_antigravity(
                action,
                source_dir,
                home_dir,
                has_plugin_manifest=has_manifest,
                dry_run=args.dry_run,
                isolated_home=isolated_home,
            )
        else:
            skill_dir, settings_path = _resolve_standalone_paths(target, home_dir, args.target_dir)
            if action == "verify":
                res = _verify_standalone(target, skill_dir, settings_path)
            elif action == "uninstall":
                res = _uninstall_standalone(
                    target,
                    skill_dir,
                    settings_path,
                    home_dir,
                    target_override=(args.target_dir is not None),
                    dry_run=args.dry_run,
                )
            else:
                assert layout is not None
                res = _install_standalone(
                    target,
                    layout,
                    skill_dir,
                    settings_path,
                    with_hooks=args.with_hooks,
                    dry_run=args.dry_run,
                )
        results.append(res)
        if res.get("installed_dir"):
            installed_dirs[target] = str(res["installed_dir"])
        if res.get("backup_path"):
            backup_paths[target] = str(res["backup_path"])
        warnings.extend(res.get("warnings") or [])
        next_steps.extend(res.get("next_steps") or [])

    duplicates = find_duplicates(home_dir, check_agy_cli=(check_path and "antigravity" in (detected_hosts + targets)))
    for dup in duplicates:
        warnings.append(f"Duplicate baton-relay install for {dup['host']}: {dup['resolution']}")

    all_ok = all(bool(r.get("ok")) for r in results)
    primary_dir = installed_dirs[targets[0]] if targets and targets[0] in installed_dirs else None
    primary_bak = next(iter(backup_paths.values()), None)
    adapters_synced = bool(results) and all(bool(r.get("adapters_synced")) for r in results if r.get("host") != "antigravity" or action == "install") if action == "install" else False
    if action == "install" and results:
        adapters_synced = all(bool(r.get("adapters_synced")) for r in results)
    hooks_updated = any(bool(r.get("hooks_updated")) for r in results)

    if action == "install" and all_ok:
        for t in targets:
            if t != "antigravity":
                next_steps.append(f"{Path(sys.executable).name} -B {Path(__file__).name} --host {t} --verify --json")

    verification = {"ok": all_ok, "hosts": {r["host"]: r for r in results}, "duplicates_found": bool(duplicates)} if action == "verify" else None

    payload: dict[str, Any] = {
        "ok": all_ok,
        "action": action,
        "dry_run": bool(args.dry_run),
        "host": args.host,
        "target_hosts": targets,
        "detected_hosts": detected_hosts,
        "installed_dir": primary_dir,
        "installed_dirs": installed_dirs,
        "adapters_synced": adapters_synced,
        "hooks_updated": hooks_updated,
        "backup_path": primary_bak,
        "backup_paths": backup_paths,
        "duplicates": duplicates,
        "verification": verification,
        "warnings": warnings,
        "next_steps": next_steps,
        "results": results,
    }
    return (0 if all_ok else 1), payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Cross-platform installer and verifier for Baton Relay")
    parser.add_argument("--host", choices=ALL_HOSTS, default="auto", help="Target host or auto-detect (default: auto)")
    parser.add_argument("--dry-run", action="store_true", help="Compute and print installation plan without modifying disk")
    parser.add_argument("--with-hooks", action="store_true", help="Merge T1 lifecycle hooks into claude/gemini settings.json")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="Verify installed skill, adapters, version check, hooks, and duplicates")
    mode.add_argument("--uninstall", action="store_true", help="Safely remove standalone install and baton-relay hooks")
    parser.add_argument("--json", action="store_true", help="Emit stable structured JSON output")
    parser.add_argument("--target-dir", type=Path, default=None, help="Override standalone target install directory")
    parser.add_argument("--home-dir", type=Path, default=None, help="Override user home directory for isolated installs")
    parser.add_argument("--source-dir", type=Path, default=None, help="Override repo or unpacked universal-skill source dir")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        rc, payload = run_installer(args)
    except InstallError as exc:
        err_payload: dict[str, Any] = {
            "ok": False,
            "action": "verify" if args.verify else ("uninstall" if args.uninstall else ("dry_run" if args.dry_run else "install")),
            "dry_run": bool(args.dry_run),
            "host": args.host,
            "detected_hosts": [],
            "installed_dir": None,
            "adapters_synced": False,
            "hooks_updated": False,
            "backup_path": None,
            "duplicates": [],
            "verification": None,
            "warnings": [],
            "next_steps": [],
            "error": {"code": exc.code, "message": exc.message, "detail": exc.detail},
        }
        if args.json:
            sys.stdout.write(json.dumps(err_payload, ensure_ascii=True, indent=2) + "\n")
        else:
            sys.stderr.write(f"[ERROR:{exc.code}] {exc.message}\n")
        return 1

    if args.json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True, indent=2) + "\n")
    else:
        status = "OK" if payload["ok"] else "FAIL"
        print(f"[{status}] action={payload['action']} targets={','.join(payload['target_hosts'])} installed_dir={payload['installed_dir']}")
        for w in payload["warnings"]:
            print(f"[WARN] {w}")
        for step in payload["next_steps"]:
            print(f"[NEXT] {step}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
