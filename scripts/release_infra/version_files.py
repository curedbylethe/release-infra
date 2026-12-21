#!/usr/bin/env python3
"""Declarative version-file updater and verifier (plain, json, toml, plist, regex)."""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


class VersionFileError(RuntimeError):
    """Raised when a version file cannot be read, updated, or verified uniquely."""


def normalize_version(version: str) -> str:
    return version.strip().removeprefix("v")


def _update_plain(path: Path, version: str, verify_only: bool) -> str:
    current = path.read_text(encoding="utf-8").strip()
    if verify_only:
        if current != version:
            raise VersionFileError(f"{path}: expected '{version}', found '{current}'.")
        return current
    path.write_text(f"{version}\n", encoding="utf-8")
    return version


def _find_top_level_json_string_span(raw: str, key: str) -> tuple[int, int] | None:
    """Return value content (start, end) span for a top-level string field in a JSON object."""
    depth = 0
    idx = 0
    length = len(raw)
    decoder = json.JSONDecoder()
    while idx < length:
        ch = raw[idx]
        if ch == '"':
            try:
                parsed, end = decoder.raw_decode(raw, idx)
            except json.JSONDecodeError:
                return None
            if depth == 1 and isinstance(parsed, str) and parsed == key:
                pos = end
                while pos < length and raw[pos] in " \t\r\n":
                    pos += 1
                if pos < length and raw[pos] == ":":
                    pos += 1
                    while pos < length and raw[pos] in " \t\r\n":
                        pos += 1
                    if pos < length and raw[pos] == '"':
                        _, val_end = decoder.raw_decode(raw, pos)
                        return pos + 1, val_end - 1
            idx = end
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        idx += 1
    return None


def _update_json(path: Path, version: str, key: str, verify_only: bool) -> str:
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if key not in data:
        raise VersionFileError(f"{path}: missing JSON key '{key}'.")
    current = str(data[key]).strip()
    if verify_only:
        if current != version:
            raise VersionFileError(f"{path}: expected {key}='{version}', found '{current}'.")
        return current
    span = _find_top_level_json_string_span(raw, key)
    if span is None:
        raise VersionFileError(f"{path}: expected top-level string field '{key}' to update.")
    start, end = span
    path.write_text(raw[:start] + version + raw[end:], encoding="utf-8")
    return version


def _update_toml(path: Path, version: str, section: str, key: str, verify_only: bool) -> str:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    current_section = ""
    found_idx: int | None = None
    found_value = ""
    section_re = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    key_re = re.compile(rf'^(\s*{re.escape(key)}\s*=\s*")([^"]*)(")(.*)$')

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        sec_m = section_re.match(line)
        if sec_m:
            current_section = sec_m.group(1).strip()
            continue
        if current_section == section:
            key_m = key_re.match(line)
            if key_m:
                if found_idx is not None:
                    raise VersionFileError(f"{path}: multiple '{key}' entries under [{section}].")
                found_idx = idx
                found_value = key_m.group(2)

    if found_idx is None:
        raise VersionFileError(f"{path}: missing '{key}' under [{section}].")
    if verify_only:
        if found_value != version:
            raise VersionFileError(f"{path}: expected [{section}].{key}='{version}', found '{found_value}'.")
        return found_value

    lines[found_idx] = key_re.sub(lambda m: f"{m.group(1)}{version}{m.group(3)}{m.group(4)}", lines[found_idx], count=1)
    path.write_text("".join(lines), encoding="utf-8")
    return version


def _update_plist(path: Path, version: str, key: str, verify_only: bool) -> str:
    raw_bytes = path.read_bytes()
    data = plistlib.loads(raw_bytes)
    if key not in data:
        raise VersionFileError(f"{path}: missing plist key '{key}'.")
    current = str(data[key]).strip()
    if verify_only:
        if current != version:
            raise VersionFileError(f"{path}: expected {key}='{version}', found '{current}'.")
        return current
    raw_text = raw_bytes.decode("utf-8")
    pattern = re.compile(rf"(<key>{re.escape(key)}</key>\s*<string>)([^<]*)(</string>)")
    updated, count = pattern.subn(lambda m: f"{m.group(1)}{version}{m.group(3)}", raw_text, count=1)
    if count != 1:
        raise VersionFileError(f"{path}: expected exactly one XML string entry for '{key}'.")
    path.write_text(updated, encoding="utf-8")
    return version


def _update_regex(path: Path, version: str, pattern_str: str, verify_only: bool) -> str:
    raw = path.read_text(encoding="utf-8")
    pattern = re.compile(pattern_str, re.MULTILINE)
    matches = list(pattern.finditer(raw))
    if len(matches) != 1:
        raise VersionFileError(f"{path}: pattern matched {len(matches)} times; expected exactly 1.")
    match = matches[0]
    if match.lastindex != 1:
        raise VersionFileError(f"{path}: regex pattern must define exactly one capture group for the version.")
    current = match.group(1)
    if verify_only:
        if current != version:
            raise VersionFileError(f"{path}: expected '{version}', found '{current}'.")
        return current
    start, end = match.span(1)
    path.write_text(raw[:start] + version + raw[end:], encoding="utf-8")
    return version


def process_version_file(repo: Path, spec: dict[str, Any], version: str, *, verify_only: bool = False) -> str:
    target = normalize_version(version)
    rel_path = spec.get("path")
    kind = spec.get("type")
    if not rel_path or not kind:
        raise VersionFileError(f"Version file spec requires 'path' and 'type': {spec}")
    path = repo / rel_path
    if not path.exists():
        raise VersionFileError(f"Version file not found: {path}")

    if kind == "plain":
        return _update_plain(path, target, verify_only)
    if kind == "json":
        return _update_json(path, target, str(spec.get("key", "version")), verify_only)
    if kind == "toml":
        return _update_toml(
            path,
            target,
            str(spec.get("section", "package")),
            str(spec.get("key", "version")),
            verify_only,
        )
    if kind == "plist":
        return _update_plist(path, target, str(spec.get("key", "CFBundleShortVersionString")), verify_only)
    if kind == "regex":
        pattern_str = spec.get("pattern")
        if not pattern_str:
            raise VersionFileError(f"{path}: regex version file requires 'pattern'.")
        return _update_regex(path, target, str(pattern_str), verify_only)
    raise VersionFileError(f"Unsupported version file type '{kind}' for {rel_path}.")


def process_all(repo: Path, specs: list[dict[str, Any]], version: str, *, verify_only: bool = False) -> list[str]:
    updated: list[str] = []
    for spec in specs:
        process_version_file(repo, spec, version, verify_only=verify_only)
        updated.append(str(spec["path"]))
        sync_cmd = spec.get("post_update_cmd")
        if not verify_only and sync_cmd:
            formatted = [part.replace("{version}", normalize_version(version)) for part in sync_cmd]
            res = subprocess.run(formatted, cwd=str(repo), text=True, capture_output=True, check=False)
            if res.returncode != 0:
                raise VersionFileError(f"post_update_cmd failed for {spec['path']}: {res.stderr.strip()}")
    return updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update or verify declared version files.")
    parser.add_argument("action", choices=("update", "verify"))
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--manifest", type=Path, default=Path(".release-infra.json"))
    parser.add_argument("--version", required=True)
    args = parser.parse_args(argv)

    manifest_path = args.manifest if args.manifest.is_absolute() else args.repo / args.manifest
    if not manifest_path.exists():
        print(f"error: manifest not found: {manifest_path}", file=sys.stderr)
        return 1
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    specs = manifest.get("version_files", [])
    try:
        paths = process_all(args.repo, specs, args.version, verify_only=(args.action == "verify"))
    except VersionFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"action": args.action, "version": normalize_version(args.version), "files": paths}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
