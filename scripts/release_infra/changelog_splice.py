#!/usr/bin/env python3
"""Splice a rendered version section into CHANGELOG.md while preserving existing history."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent))

from release_infra.pr_context import _markdown_lines  # noqa: E402

VERSION_HEADING_RE = re.compile(r"^##[ \t]+\[?([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)\]?(?:\s|$)", re.MULTILINE)
UNRELEASED_HEADING_RE = re.compile(r"^##[ \t]+\[Unreleased\][ \t]*(?=\r?$)", re.MULTILINE | re.IGNORECASE)
ANY_H2_RE = re.compile(r"^##[ \t]+", re.MULTILINE)
DEFAULT_HEADER = """# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]
"""


class SpliceError(RuntimeError):
    """Raised when splicing a changelog section would corrupt or duplicate history."""


def normalize_version(version: str) -> str:
    return version.strip().removeprefix("v")


def _unreleased_bounds(text: str) -> tuple[int, int, int] | None:
    m = UNRELEASED_HEADING_RE.search(text)
    if not m:
        return None
    body_start = m.end()
    next_h2 = ANY_H2_RE.search(text, body_start)
    body_end = next_h2.start() if next_h2 else len(text)
    return m.start(), body_start, body_end


def splice_changelog(
    existing: str,
    section: str,
    version: str,
    *,
    unreleased_policy: str = "fail",
) -> str:
    if unreleased_policy not in {"fail", "keep", "absorb"}:
        raise SpliceError(f"Unknown unreleased_policy: {unreleased_policy}")
    target = normalize_version(version)
    first_newline = existing.find("\n")
    newline = "\r\n" if first_newline > 0 and existing[first_newline - 1] == "\r" else "\n"
    blank_line = newline * 2
    clean_section = newline.join(section.strip().splitlines()) + newline
    if not clean_section.startswith("## "):
        raise SpliceError("Rendered section must start with a level-2 Markdown heading ('## ').")

    if not existing.strip():
        return DEFAULT_HEADER + "\n" + clean_section

    # Mask fenced lines so heading offsets still index the original text.
    searchable = "".join(
        re.sub(r"[^\r\n]", " ", raw) if in_fence else raw
        for raw, (_, in_fence) in zip(existing.splitlines(keepends=True), _markdown_lines(existing), strict=True)
    )
    versions = list(VERSION_HEADING_RE.finditer(searchable))
    if any(match.group(1) == target for match in versions):
        raise SpliceError(f"Version {target} already exists in CHANGELOG.md.")

    bounds = _unreleased_bounds(searchable)
    if bounds is not None:
        _, body_start, body_end = bounds
        unreleased_body = existing[body_start:body_end].strip()
        prefix = existing[:body_start]
        suffix = existing[body_end:]

        if unreleased_body:
            if unreleased_policy == "fail":
                raise SpliceError(
                    "Manual content exists under '## [Unreleased]'. "
                    "Pass --keep-unreleased or --absorb-unreleased explicitly."
                )
            if unreleased_policy == "keep":
                kept = existing[:body_end]
                separator = "" if kept.endswith("\n") else blank_line
                return kept + separator + clean_section + (newline + suffix if suffix else "")
            merged_section = clean_section.rstrip("\r\n") + blank_line + "### Notes" + blank_line + unreleased_body + newline
            return prefix + blank_line + merged_section + (newline + suffix if suffix else "")

        return prefix + blank_line + clean_section + (newline + suffix if suffix else "")

    if versions:
        at = versions[0].start()
        head = existing[:at]
        tail = existing[at:]
        sep = "" if head.endswith(blank_line) else (newline if head.endswith("\n") else blank_line)
        return head + sep + clean_section + newline + tail

    # No [Unreleased] and no version headings: append after existing header/intro.
    sep = "" if existing.endswith(blank_line) else (newline if existing.endswith("\n") else blank_line)
    return existing + sep + clean_section


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Splice a release section into CHANGELOG.md safely.")
    parser.add_argument("changelog", type=Path)
    parser.add_argument("section", type=Path)
    parser.add_argument("--version", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--keep-unreleased", action="store_true")
    mode.add_argument("--absorb-unreleased", action="store_true")
    args = parser.parse_args(argv)

    policy = "keep" if args.keep_unreleased else ("absorb" if args.absorb_unreleased else "fail")
    existing = args.changelog.read_bytes().decode("utf-8") if args.changelog.exists() else ""
    section = args.section.read_text(encoding="utf-8")
    try:
        updated = splice_changelog(existing, section, args.version, unreleased_policy=policy)
    except SpliceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    args.changelog.write_bytes(updated.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
