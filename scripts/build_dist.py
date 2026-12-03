#!/usr/bin/env python3
# Copyright 2026 Baton Relay Contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic release artifact packager and verifier for baton-relay."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import stat
import sys
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

try:
    from scripts.build_pyz import FIXED_ZIP_TIME, build_pyz_bytes
except ImportError:
    _SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    from build_pyz import FIXED_ZIP_TIME, build_pyz_bytes

ANTIGRAVITY_WHITELIST: tuple[str, ...] = (
    "LICENSE",
    "NOTICE",
    "adapters/__init__.py",
    "adapters/antigravity/__init__.py",
    "adapters/antigravity/hooks.py",
    "adapters/antigravity/launch_hook.cmd",
    "adapters/antigravity/rpc_client.py",
    "adapters/antigravity/run_hook.py",
    "assets/logo.svg",
    "hooks.json",
    "plugin.json",
    "rules/AGENTS.md",
    "skills/baton-relay/AGENTS.md",
    "skills/baton-relay/LICENSE",
    "skills/baton-relay/NOTICE",
    "skills/baton-relay/SKILL.md",
    "skills/baton-relay/references/HOST_ADAPTERS.md",
    "skills/baton-relay/references/PROTOCOL.md",
)
ANTIGRAVITY_REMAPPED: dict[str, str] = {
    "README.md": "adapters/antigravity/PLUGIN_README.md",
}
ANTIGRAVITY_EXECUTABLE_PATHS: frozenset[str] = frozenset({
    "adapters/antigravity/launch_hook.cmd",
})
ANTIGRAVITY_PYZ_REL = "skills/baton-relay/scripts/baton.pyz"


def _expected_zip_mode(arcname: str) -> int:
    if arcname.endswith(".pyz") or arcname in ANTIGRAVITY_EXECUTABLE_PATHS:
        return 0o100755
    return 0o100644

UNIVERSAL_WHITELIST: dict[str, str] = {
    "AGENTS.md": "skills/baton-relay/AGENTS.md",
    "LICENSE": "skills/baton-relay/LICENSE",
    "NOTICE": "skills/baton-relay/NOTICE",
    "SKILL.md": "skills/baton-relay/SKILL.md",
    "adapters/__init__.py": "adapters/__init__.py",
    "adapters/universal/__init__.py": "adapters/universal/__init__.py",
    "adapters/universal/claude_settings_snippet.json": "adapters/universal/claude_settings_snippet.json",
    "adapters/universal/gemini_settings_snippet.json": "adapters/universal/gemini_settings_snippet.json",
    "adapters/universal/t1_hooks.py": "adapters/universal/t1_hooks.py",
    "adapters/universal/t2_loop.py": "adapters/universal/t2_loop.py",
    "adapters/universal/t2_watchdog.py": "adapters/universal/t2_watchdog.py",
    "references/HOST_ADAPTERS.md": "skills/baton-relay/references/HOST_ADAPTERS.md",
    "references/PROTOCOL.md": "skills/baton-relay/references/PROTOCOL.md",
}
UNIVERSAL_PYZ_REL = "scripts/baton.pyz"
UNIVERSAL_ZIP_PREFIX = "baton-relay/"


def _safe_clean_dir(target: Path, out_dir: Path) -> None:
    """Safely remove an existing build directory strictly within out_dir."""
    out_res = out_dir.resolve()
    if target.is_symlink():
        if not target.parent.resolve().is_relative_to(out_res):
            raise ValueError(f"Refusing to unlink symlink outside {out_res}: {target}")
        target.unlink()
        return
    if not target.exists():
        return
    target_res = target.resolve()
    if target_res == out_res or not target_res.is_relative_to(out_res):
        raise ValueError(f"Refusing to clean path outside {out_res}: {target_res}")

    for root, dirs, files in os.walk(target_res, topdown=False, followlinks=False):
        root_path = Path(root)
        for fname in files:
            fp = root_path / fname
            if fp.is_symlink():
                if not fp.parent.resolve().is_relative_to(out_res):
                    raise ValueError(f"Refusing symlink escape during cleanup: {fp}")
                fp.unlink()
            else:
                if not fp.resolve().is_relative_to(out_res):
                    raise ValueError(f"Refusing file escape during cleanup: {fp}")
                fp.unlink()
        for dname in dirs:
            dp = root_path / dname
            if dp.is_symlink():
                if not dp.parent.resolve().is_relative_to(out_res):
                    raise ValueError(f"Refusing symlink dir escape during cleanup: {dp}")
                dp.unlink()
            else:
                if not dp.resolve().is_relative_to(out_res):
                    raise ValueError(f"Refusing dir escape during cleanup: {dp}")
                dp.rmdir()
    target_res.rmdir()


def _read_lf_bytes(src_path: Path) -> bytes:
    if not src_path.is_file() or src_path.is_symlink():
        raise FileNotFoundError(f"Required source file missing or invalid: {src_path}")
    return src_path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _collect_antigravity_map(repo_root: Path, pyz_bytes: bytes) -> dict[str, bytes]:
    entries: dict[str, bytes] = {}
    for rel in ANTIGRAVITY_WHITELIST:
        entries[rel] = _read_lf_bytes(repo_root / rel)
    for dst_rel, src_rel in ANTIGRAVITY_REMAPPED.items():
        entries[dst_rel] = _read_lf_bytes(repo_root / src_rel)
    entries[ANTIGRAVITY_PYZ_REL] = pyz_bytes
    return dict(sorted(entries.items(), key=lambda kv: kv[0]))


def _collect_universal_map(repo_root: Path, pyz_bytes: bytes) -> dict[str, bytes]:
    entries: dict[str, bytes] = {}
    for dst_rel, src_rel in UNIVERSAL_WHITELIST.items():
        entries[dst_rel] = _read_lf_bytes(repo_root / src_rel)
    entries[UNIVERSAL_PYZ_REL] = pyz_bytes
    return dict(sorted(entries.items(), key=lambda kv: kv[0]))


def _write_unpacked_tree(dest_root: Path, file_map: dict[str, bytes]) -> None:
    dest_root.mkdir(parents=True, exist_ok=True)
    for rel, data in file_map.items():
        target = dest_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if _expected_zip_mode(rel) == 0o100755:
            try:
                os.chmod(target, 0o755)
            except OSError:
                pass


def _write_deterministic_zip(zip_path: Path, file_map: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname in sorted(file_map.keys()):
            info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            mode = _expected_zip_mode(arcname)
            info.external_attr = mode << 16
            zf.writestr(info, file_map[arcname])
    raw = buf.getvalue()
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    zip_path.write_bytes(raw)
    return raw


def build_dist(repo_root: Path = REPO_ROOT, out_dir: Path | None = None) -> dict[str, Any]:
    """Build deterministic baton.pyz, antigravity-plugin, universal-skill, and SHA256SUMS."""
    repo_res = repo_root.resolve()
    out_res = (out_dir or (repo_res / "dist")).resolve()
    out_res.mkdir(parents=True, exist_ok=True)

    pyz_bytes = build_pyz_bytes(repo_res)
    ag_map = _collect_antigravity_map(repo_res, pyz_bytes)
    uni_map = _collect_universal_map(repo_res, pyz_bytes)

    ag_dir = out_res / "antigravity-plugin"
    uni_container = out_res / "universal-skill"
    uni_dir = uni_container / "baton-relay"
    _safe_clean_dir(ag_dir, out_res)
    _safe_clean_dir(uni_container, out_res)

    pyz_out = out_res / "baton.pyz"
    pyz_out.write_bytes(pyz_bytes)
    try:
        os.chmod(pyz_out, 0o755)
    except OSError:
        pass

    _write_unpacked_tree(ag_dir, ag_map)
    ag_zip_bytes = _write_deterministic_zip(out_res / "antigravity-plugin.zip", ag_map)

    _write_unpacked_tree(uni_dir, uni_map)
    uni_zip_map = {f"{UNIVERSAL_ZIP_PREFIX}{k}": v for k, v in uni_map.items()}
    uni_zip_bytes = _write_deterministic_zip(uni_container / "baton-relay.zip", uni_zip_map)

    artifacts = {
        "antigravity-plugin.zip": hashlib.sha256(ag_zip_bytes).hexdigest(),
        "baton.pyz": hashlib.sha256(pyz_bytes).hexdigest(),
        "universal-skill/baton-relay.zip": hashlib.sha256(uni_zip_bytes).hexdigest(),
    }
    sums_text = "".join(f"{digest}  {rel}\n" for rel, digest in sorted(artifacts.items()))
    (out_res / "SHA256SUMS").write_bytes(sums_text.encode("utf-8"))

    return {
        "out_dir": str(out_res),
        "checksums": artifacts,
    }


def _has_prohibited_part(rel_posix: str, prohibited_parts: frozenset[str]) -> bool:
    parts = rel_posix.split("/")
    if any(part in prohibited_parts for part in parts):
        return True
    if rel_posix.endswith(".pyc"):
        return True
    return False


def _verify_unpacked_tree(
    label: str,
    base_dir: Path,
    expected_map: dict[str, bytes],
    prohibited_parts: frozenset[str],
    expected_skill_rel: str,
    errors: list[str],
) -> None:
    if not base_dir.is_dir():
        errors.append(f"{label}: missing directory {base_dir}")
        return

    actual_files: dict[str, bytes] = {}
    skill_files: list[str] = []
    expected_dirs = {
        parent.as_posix()
        for rel in expected_map
        for parent in Path(rel).parents
        if parent != Path(".")
    }
    for root, dirs, files in os.walk(base_dir, followlinks=False):
        root_path = Path(root)
        for dname in sorted(dirs):
            dp = root_path / dname
            rel_d = dp.relative_to(base_dir).as_posix()
            if dp.is_symlink():
                errors.append(f"{label}: symlink prohibited: {rel_d}")
            if _has_prohibited_part(rel_d, prohibited_parts) or rel_d not in expected_dirs:
                errors.append(f"{label}: prohibited or unexpected directory present: {rel_d}")
        for fname in sorted(files):
            fp = root_path / fname
            rel_f = fp.relative_to(base_dir).as_posix()
            if fp.is_symlink():
                errors.append(f"{label}: symlink prohibited: {rel_f}")
                continue
            if _has_prohibited_part(rel_f, prohibited_parts):
                errors.append(f"{label}: prohibited file present: {rel_f}")
            if fname == "SKILL.md":
                skill_files.append(rel_f)
            actual_files[rel_f] = fp.read_bytes()

    if skill_files != [expected_skill_rel]:
        errors.append(f"{label}: expected single SKILL.md at {expected_skill_rel!r}, found {skill_files}")

    missing = sorted(set(expected_map.keys()) - set(actual_files.keys()))
    extra = sorted(set(actual_files.keys()) - set(expected_map.keys()))
    if missing:
        errors.append(f"{label}: missing expected files: {missing}")
    if extra:
        errors.append(f"{label}: unexpected extra files: {extra}")

    for rel in sorted(set(expected_map.keys()) & set(actual_files.keys())):
        if actual_files[rel] != expected_map[rel]:
            errors.append(f"{label}: byte mismatch at {rel}")


def _verify_zip_bundle(
    label: str,
    zip_path: Path,
    expected_map: dict[str, bytes],
    prohibited_parts: frozenset[str],
    expected_skill_arc: str,
    errors: list[str],
) -> None:
    if not zip_path.is_file():
        errors.append(f"{label}: missing archive {zip_path}")
        return

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            names = [info.filename for info in infos]
            expected_names = sorted(expected_map.keys())
            if names != expected_names:
                missing = sorted(set(expected_names) - set(names))
                extra = sorted(set(names) - set(expected_names))
                if missing or extra:
                    errors.append(f"{label}: archive member mismatch missing={missing} extra={extra}")
                else:
                    errors.append(f"{label}: archive members are not deterministically sorted")

            skill_arcs = [name for name in names if name.endswith("/SKILL.md") or name == "SKILL.md"]
            if skill_arcs != [expected_skill_arc]:
                errors.append(f"{label}: expected single SKILL.md at {expected_skill_arc!r}, found {skill_arcs}")

            for info in infos:
                if _has_prohibited_part(info.filename, prohibited_parts):
                    errors.append(f"{label}: prohibited archive member {info.filename}")
                if info.date_time != FIXED_ZIP_TIME:
                    errors.append(f"{label}: non-deterministic timestamp on {info.filename}: {info.date_time}")
                if info.create_system != 3:
                    errors.append(f"{label}: non-Unix create_system on {info.filename}: {info.create_system}")
                expected_mode = _expected_zip_mode(info.filename)
                if (info.external_attr >> 16) != expected_mode:
                    errors.append(f"{label}: unexpected mode on {info.filename}: {oct(info.external_attr >> 16)}")
                if info.filename in expected_map and zf.read(info.filename) != expected_map[info.filename]:
                    errors.append(f"{label}: byte mismatch inside archive for {info.filename}")
    except zipfile.BadZipFile as exc:
        errors.append(f"{label}: corrupt zip archive {zip_path}: {exc}")


def verify_dist(repo_root: Path = REPO_ROOT, out_dir: Path | None = None) -> list[str]:
    """Verify unpacked dist bundles, archives, 3-way baton.pyz equality, and SHA256SUMS."""
    repo_res = repo_root.resolve()
    out_res = (out_dir or (repo_res / "dist")).resolve()
    errors: list[str] = []

    expected_pyz = build_pyz_bytes(repo_res)
    try:
        ag_map = _collect_antigravity_map(repo_res, expected_pyz)
        uni_map = _collect_universal_map(repo_res, expected_pyz)
    except FileNotFoundError as exc:
        return [str(exc)]

    pyz_targets = (
        out_res / "baton.pyz",
        out_res / "antigravity-plugin" / ANTIGRAVITY_PYZ_REL,
        out_res / "universal-skill" / "baton-relay" / UNIVERSAL_PYZ_REL,
    )
    for target in pyz_targets:
        if not target.is_file():
            errors.append(f"Missing baton.pyz copy: {target}")
        elif target.read_bytes() != expected_pyz:
            errors.append(f"baton.pyz byte mismatch at {target}")

    top_pyz = out_res / "baton.pyz"
    if top_pyz.is_file():
        with zipfile.ZipFile(top_pyz, "r") as zf:
            for info in zf.infolist():
                if info.date_time != FIXED_ZIP_TIME:
                    errors.append(f"baton.pyz non-deterministic timestamp on {info.filename}")
                if info.filename.endswith(".pyc") or "__pycache__" in info.filename:
                    errors.append(f"baton.pyz contains bytecode: {info.filename}")

    ag_prohibited = frozenset({"src", "baton_core", "baton.py", ".claude-plugin", "universal", "tests", "__pycache__"})
    uni_prohibited = frozenset({"src", "baton_core", "baton.py", "plugin.json", "hooks.json", "antigravity", "__pycache__"})

    _verify_unpacked_tree(
        "dist/antigravity-plugin",
        out_res / "antigravity-plugin",
        ag_map,
        ag_prohibited,
        "skills/baton-relay/SKILL.md",
        errors,
    )
    _verify_zip_bundle(
        "dist/antigravity-plugin.zip",
        out_res / "antigravity-plugin.zip",
        ag_map,
        ag_prohibited,
        "skills/baton-relay/SKILL.md",
        errors,
    )

    ag_dir = out_res / "antigravity-plugin"
    ag_zip = out_res / "antigravity-plugin.zip"
    for req_rel in ("README.md", "assets/logo.svg", "rules/AGENTS.md", "adapters/antigravity/launch_hook.cmd"):
        if req_rel not in ag_map:
            errors.append(f"dist/antigravity-plugin: missing required manifest asset {req_rel}")
        if not (ag_dir / req_rel).is_file():
            errors.append(f"dist/antigravity-plugin: missing required unpacked asset {req_rel}")
    if "AGENTS.md" in ag_map or (ag_dir / "AGENTS.md").exists():
        errors.append("dist/antigravity-plugin: root AGENTS.md must not exist in Antigravity bundle")

    unpacked_launcher = ag_dir / "adapters" / "antigravity" / "launch_hook.cmd"
    if unpacked_launcher.is_file():
        if b"\r" in unpacked_launcher.read_bytes():
            errors.append("dist/antigravity-plugin: launch_hook.cmd must preserve LF line endings")
        if os.name != "nt":
            st_mode = unpacked_launcher.stat().st_mode
            if (stat.S_IFMT(st_mode) | stat.S_IMODE(st_mode)) != 0o100755:
                errors.append(
                    f"dist/antigravity-plugin: launch_hook.cmd mode must be 0o100755, got {oct(stat.S_IMODE(st_mode))}"
                )

    if ag_zip.is_file():
        try:
            with zipfile.ZipFile(ag_zip, "r") as zf:
                z_names = set(zf.namelist())
                for req_rel in ("README.md", "assets/logo.svg", "rules/AGENTS.md", "adapters/antigravity/launch_hook.cmd"):
                    if req_rel not in z_names:
                        errors.append(f"dist/antigravity-plugin.zip: missing required archive member {req_rel}")
                if "AGENTS.md" in z_names:
                    errors.append("dist/antigravity-plugin.zip: root AGENTS.md must not exist in archive")
                if "adapters/antigravity/launch_hook.cmd" in z_names:
                    linfo = zf.getinfo("adapters/antigravity/launch_hook.cmd")
                    if (linfo.external_attr >> 16) != 0o100755:
                        errors.append(
                            f"dist/antigravity-plugin.zip: launch_hook.cmd external_attr must be 0o100755, got {oct(linfo.external_attr >> 16)}"
                        )
                    if b"\r" in zf.read("adapters/antigravity/launch_hook.cmd"):
                        errors.append("dist/antigravity-plugin.zip: launch_hook.cmd must preserve LF line endings")
        except zipfile.BadZipFile:
            pass

    uni_zip_map = {f"{UNIVERSAL_ZIP_PREFIX}{k}": v for k, v in uni_map.items()}
    _verify_unpacked_tree(
        "dist/universal-skill/baton-relay",
        out_res / "universal-skill" / "baton-relay",
        uni_map,
        uni_prohibited,
        "SKILL.md",
        errors,
    )
    _verify_zip_bundle(
        "dist/universal-skill/baton-relay.zip",
        out_res / "universal-skill" / "baton-relay.zip",
        uni_zip_map,
        uni_prohibited,
        "baton-relay/SKILL.md",
        errors,
    )

    sums_path = out_res / "SHA256SUMS"
    expected_rels = ("antigravity-plugin.zip", "baton.pyz", "universal-skill/baton-relay.zip")
    if not sums_path.is_file():
        errors.append(f"Missing SHA256SUMS: {sums_path}")
    else:
        raw_sums = sums_path.read_bytes()
        if b"\r" in raw_sums:
            errors.append("SHA256SUMS must use LF line endings")
        parsed_rows: list[tuple[str, str]] = []
        for line in raw_sums.decode("utf-8").splitlines():
            if not line:
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2:
                errors.append(f"Malformed SHA256SUMS line: {line!r}")
                continue
            parsed_rows.append((parts[1], parts[0]))
        if [r for r, _ in parsed_rows] != list(expected_rels):
            errors.append(f"SHA256SUMS entries mismatch: {[r for r, _ in parsed_rows]} != {list(expected_rels)}")
        for rel, expected_digest in parsed_rows:
            fp = out_res / rel
            if not fp.is_file():
                errors.append(f"SHA256SUMS target missing: {rel}")
            else:
                actual_digest = hashlib.sha256(fp.read_bytes()).hexdigest()
                if actual_digest != expected_digest:
                    errors.append(f"SHA256SUMS digest mismatch for {rel}: {actual_digest} != {expected_digest}")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build or verify deterministic baton-relay distribution bundles")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root path")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output dist directory (default: <repo>/dist)")
    parser.add_argument("--verify", action="store_true", help="Verify existing dist artifacts against repo sources")
    args = parser.parse_args(argv)

    repo_res = args.repo_root.resolve()
    out_res = (args.out_dir or (repo_res / "dist")).resolve()

    if args.verify:
        errors = verify_dist(repo_root=repo_res, out_dir=out_res)
        if errors:
            for err in errors:
                sys.stderr.write(f"[FAIL] {err}\n")
            return 1
        print(f"[OK] Verified deterministic dist bundles and SHA256SUMS in {out_res}")
        return 0

    result = build_dist(repo_root=repo_res, out_dir=out_res)
    for rel, digest in sorted(result["checksums"].items()):
        print(f"[OK] {rel} sha256:{digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
