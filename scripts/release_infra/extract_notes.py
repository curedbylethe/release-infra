#!/usr/bin/env python3
"""Extract the release notes body for a specific version from CHANGELOG.md."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent))

from release_infra.pr_context import _markdown_lines  # noqa: E402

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
    lines = list(_markdown_lines(changelog_text))
    start = None
    end = len(lines)
    for idx, (line, in_fence) in enumerate(lines):
        heading = None if in_fence else HEADING_RE.match(line)
        if heading:
            if start is not None:
                end = idx
                break
            if heading.group(1) == target:
                start = idx + 1
    if start is None:
        raise ExtractError(f"Version {target} not found in CHANGELOG.md.")

    # Re-append only referenced link definitions outside code fences.
    definitions = "\n".join("" if in_fence else line for line, in_fence in lines)
    all_defs = {m.group(1).lower(): m.group(0) for m in LINK_DEF_RE.finditer(definitions)}
    body_clean = "\n".join(
        line for line, in_fence in lines[start:end] if in_fence or not LINK_DEF_RE.match(line)
    ).strip()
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
