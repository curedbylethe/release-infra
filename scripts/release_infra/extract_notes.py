#!/usr/bin/env python3
"""Extract the release notes body for a specific version from CHANGELOG.md."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HEADING_RE = re.compile(
    r"^##[ \t]+\[?([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)\]?(?=[ \t\r]|$)[^\r\n]*",
    re.MULTILINE,
)
LINK_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s+(\S+.*)$", re.MULTILINE)
LINK_REF_RE = re.compile(r"\[([^\]]+)\]\[([^\]]*)\]")


class ExtractError(RuntimeError):
    """Raised when a requested release section is missing or empty."""


def normalize_version(version: str) -> str:
    return version.strip().removeprefix("v")


def extract_release_notes(changelog_text: str, version: str) -> str:
    target = normalize_version(version)
    matches = list(HEADING_RE.finditer(changelog_text))
    target_idx: int | None = None
    for idx, match in enumerate(matches):
        if match.group(1) == target:
            target_idx = idx
            break
    if target_idx is None:
        raise ExtractError(f"Version {target} not found in CHANGELOG.md.")

    start = matches[target_idx].end()
    end = matches[target_idx + 1].start() if target_idx + 1 < len(matches) else len(changelog_text)
    body = changelog_text[start:end].strip()

    # Strip bottom link definitions if this was the last section; we re-append only referenced ones.
    all_defs = {m.group(1).lower(): m.group(0) for m in LINK_DEF_RE.finditer(changelog_text)}
    body_lines = [ln for ln in body.splitlines() if not LINK_DEF_RE.match(ln)]
    body_clean = "\n".join(body_lines).strip()
    if not body_clean:
        raise ExtractError(f"Release notes section for version {target} is empty.")

    referenced_defs: list[str] = []
    seen_refs: set[str] = set()
    for m in LINK_REF_RE.finditer(body_clean):
        key = (m.group(2) or m.group(1)).lower()
        if key in all_defs and key not in seen_refs:
            referenced_defs.append(all_defs[key])
            seen_refs.add(key)

    if referenced_defs:
        return body_clean + "\n\n" + "\n".join(referenced_defs) + "\n"
    return body_clean + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract one version section from CHANGELOG.md.")
    parser.add_argument("changelog", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    if not args.changelog.exists():
        print(f"error: changelog not found: {args.changelog}", file=sys.stderr)
        return 1
    try:
        notes = extract_release_notes(args.changelog.read_text(encoding="utf-8"), args.version)
    except ExtractError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.output:
        args.output.write_text(notes, encoding="utf-8")
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
