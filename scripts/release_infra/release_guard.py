#!/usr/bin/env python3
"""CI release preflight guard: tag, ancestry, version files, changelog, and duplicate release check."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent))

from release_infra import extract_notes, version_files  # noqa: E402

TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$")


class GuardError(RuntimeError):
    """Raised when a release preflight guard fails closed."""


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, check=False)
    if check and res.returncode != 0:
        raise GuardError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res


def validate_tag_syntax(tag: str) -> str:
    if not TAG_RE.fullmatch(tag):
        raise GuardError(f"Invalid release tag '{tag}'; expected vX.Y.Z or vX.Y.Z-prerelease.")
    return tag.removeprefix("v")


def validate_tag_on_branch(repo: Path, tag: str, branch_ref: str = "origin/main") -> None:
    if _git(repo, "cat-file", "-e", f"{tag}^{{commit}}", check=False).returncode != 0:
        raise GuardError(f"Tag '{tag}' does not resolve to a commit.")
    if _git(repo, "merge-base", "--is-ancestor", tag, branch_ref, check=False).returncode != 0:
        raise GuardError(f"Tag '{tag}' is not an ancestor of '{branch_ref}'.")


def check_github_release_state(
    github_repo: str,
    tag: str,
    token: str,
    *,
    api_base: str = "https://api.github.com",
    timeout: int = 20,
) -> str:
    """Return 'absent_or_draft' (HTTP 404 from /releases/tags/{tag}) or raise GuardError on published release or API error."""
    if not token:
        raise GuardError("GITHUB_TOKEN is required to check existing GitHub Releases (fail-closed).")
    url = f"{api_base.rstrip('/')}/repos/{github_repo}/releases/tags/{tag}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "release-infra-guard",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace")[:300]
        except OSError:
            body = ""
        finally:
            exc.close()
        if exc.code == 404:
            # GitHub REST /releases/tags/{tag} returns 404 for both absent and draft releases.
            return "absent_or_draft"
        raise GuardError(f"GitHub Release check failed with HTTP {exc.code}: {body}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise GuardError(f"GitHub Release check unreachable: {getattr(exc, 'reason', exc)}") from exc

    if data.get("draft") is True:
        return "absent_or_draft"
    raise GuardError(f"Release '{tag}' is already published in {github_repo}; refusing to overwrite.")


def run_preflight(
    *,
    repo: Path,
    tag: str,
    manifest_path: Path | None = None,
    branch_ref: str = "origin/main",
    check_ancestry: bool = True,
    github_repo: str | None = None,
    token: str | None = None,
    api_base: str = "https://api.github.com",
    skip_remote_release_check: bool = False,
    notes_out: Path | None = None,
) -> dict[str, Any]:
    version = validate_tag_syntax(tag)
    if check_ancestry:
        validate_tag_on_branch(repo, tag, branch_ref)

    manifest: dict[str, Any] = {}
    resolved_manifest = manifest_path if manifest_path is not None else repo / ".release-infra.json"
    if not resolved_manifest.is_absolute():
        resolved_manifest = repo / resolved_manifest
    if resolved_manifest.exists():
        manifest = json.loads(resolved_manifest.read_text(encoding="utf-8"))
    elif manifest_path is not None:
        raise GuardError(f"Manifest not found: {resolved_manifest}")

    specs = manifest.get("version_files", [])
    verified_files: list[str] = []
    if specs:
        try:
            verified_files = version_files.process_all(repo, specs, version, verify_only=True)
        except version_files.VersionFileError as exc:
            raise GuardError(str(exc)) from exc

    changelog_rel = str(manifest.get("changelog", "CHANGELOG.md"))
    changelog_path = repo / changelog_rel
    if not changelog_path.exists():
        raise GuardError(f"Changelog file not found: {changelog_path}")
    try:
        notes = extract_notes.extract_release_notes(changelog_path.read_text(encoding="utf-8"), version)
    except extract_notes.ExtractError as exc:
        raise GuardError(str(exc)) from exc
    if notes_out is not None:
        notes_out.write_text(notes, encoding="utf-8")

    release_state = "skipped"
    if not skip_remote_release_check:
        if not github_repo:
            raise GuardError("github_repo is required unless --skip-remote-release-check is set.")
        auth = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
        release_state = check_github_release_state(github_repo, tag, auth, api_base=api_base)

    return {
        "tag": tag,
        "version": version,
        "verified_files": verified_files,
        "changelog": changelog_rel,
        "notes_length": len(notes),
        "release_state": release_state,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify release tag, version files, changelog, and remote state.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--branch-ref", default="origin/main")
    parser.add_argument("--no-ancestry-check", action="store_true")
    parser.add_argument("--github-repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--api-base", default="https://api.github.com")
    parser.add_argument("--skip-remote-release-check", action="store_true")
    parser.add_argument("--notes-out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        result = run_preflight(
            repo=args.repo.resolve(),
            tag=args.tag,
            manifest_path=args.manifest,
            branch_ref=args.branch_ref,
            check_ancestry=not args.no_ancestry_check,
            github_repo=args.github_repo,
            api_base=args.api_base,
            skip_remote_release_check=args.skip_remote_release_check,
            notes_out=args.notes_out,
        )
    except GuardError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
