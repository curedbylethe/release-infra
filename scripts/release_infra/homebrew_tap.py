#!/usr/bin/env python3
"""Update Homebrew Formulas (tarball or git-tag) and Casks idempotently."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


class TapError(RuntimeError):
    """Raised when a Homebrew Formula or Cask cannot be updated safely."""


BOTTLE_BLOCK_RE = re.compile(r"\n  bottle do\n.*?  end\n", re.DOTALL)


def normalize_version(version: str) -> str:
    return version.strip().removeprefix("v")


def strip_bottle_block(content: str) -> str:
    return BOTTLE_BLOCK_RE.sub("\n", content)


def parse_checksums(path: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, filename = parts[0], parts[1].lstrip("*").strip()
        if re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            sums[filename] = digest.lower()
    return sums


def update_tarball_formula(content: str, *, version: str, url: str, sha256: str) -> str:
    ver = normalize_version(version)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        raise TapError(f"Invalid SHA-256 digest: '{sha256}'")
    updated = strip_bottle_block(content)
    updated, url_count = re.subn(
        r'^(\s*url\s+")[^"]+(")',
        lambda m: f"{m.group(1)}{url}{m.group(2)}",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    if url_count != 1:
        raise TapError("Tarball formula missing top-level url line.")
    updated, sha_count = re.subn(
        r'^(\s*sha256\s+")[0-9a-fA-F]{64}(")',
        lambda m: f"{m.group(1)}{sha256.lower()}{m.group(2)}",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    if sha_count != 1:
        raise TapError("Tarball formula missing top-level sha256 line.")
    updated = re.sub(
        r'^(\s*version\s+")[^"]+(")',
        lambda m: f"{m.group(1)}{ver}{m.group(2)}",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    return updated


def update_git_tag_formula(content: str, *, version: str, tag: str, revision: str) -> str:
    ver = normalize_version(version)
    if not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        raise TapError(f"Invalid git revision SHA: '{revision}'")
    updated = strip_bottle_block(content)
    updated, tag_count = re.subn(
        r'^(\s*tag:\s+")[^"]+(")',
        lambda m: f"{m.group(1)}{tag}{m.group(2)}",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    if tag_count != 1:
        raise TapError("Git-tag formula missing 'tag:' line.")
    updated, rev_count = re.subn(
        r'^(\s*revision:\s+")[0-9a-fA-F]{40}(")',
        lambda m: f"{m.group(1)}{revision.lower()}{m.group(2)}",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    if rev_count != 1:
        raise TapError("Git-tag formula missing 'revision:' line.")
    updated = re.sub(
        r'^(\s*version\s+")[^"]+(")',
        lambda m: f"{m.group(1)}{ver}{m.group(2)}",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    return updated


def update_cask(
    content: str,
    *,
    version: str,
    sha256: str | None = None,
    arm_sha256: str | None = None,
    intel_sha256: str | None = None,
) -> str:
    ver = normalize_version(version)
    updated, ver_count = re.subn(
        r'^(\s*version\s+")[^"]+(")',
        lambda m: f"{m.group(1)}{ver}{m.group(2)}",
        content,
        count=1,
        flags=re.MULTILINE,
    )
    if ver_count != 1:
        raise TapError("Cask missing version line.")

    declaration = re.search(r'^[ \t]*sha256[ \t]+(?=(?:arm|intel):)', updated, re.MULTILINE)
    if declaration:
        entry = re.compile(r'(arm|intel):[ \t]*"([^"\r\n]+)"')
        continuation = re.compile(r'[ \t]*,(?:\s|#[^\r\n]*)*')
        digests = {"arm": arm_sha256, "intel": intel_sha256}
        replacements = []
        offset = declaration.end()
        while True:
            match = entry.match(updated, offset)
            if not match:
                raise TapError("Cask has an incomplete architecture checksum declaration.")
            arch = match[1]
            if arch not in digests:
                raise TapError(f"Cask has multiple '{arch}:' SHA-256 entries.")
            digest = digests.pop(arch)
            if not digest:
                raise TapError(f"Cask requires --{arch}-sha256.")
            if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                raise TapError(f"Invalid {arch} SHA-256: '{digest}'")
            replacements.append((*match.span(2), digest.lower()))
            separator = continuation.match(updated, match.end())
            if not separator:
                break
            offset = separator.end()
        if any(digests.values()):
            raise TapError("Cask is missing an architecture checksum entry for a supplied digest.")
        for start, end, digest in reversed(replacements):
            updated = updated[:start] + digest + updated[end:]
    elif arm_sha256 or intel_sha256:
        raise TapError("Cask missing an architecture checksum declaration.")
    elif sha256:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
            raise TapError(f"Invalid SHA-256: '{sha256}'")
        updated, count = re.subn(
            r'^(\s*sha256\s+")[0-9a-fA-F]{64}(")',
            lambda m: f"{m.group(1)}{sha256.lower()}{m.group(2)}",
            updated,
            count=1,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise TapError("Cask missing sha256 line.")
    else:
        raise TapError("Cask update requires --sha256 or --arm-sha256/--intel-sha256.")
    return updated


def sync_tap_branch(tap_repo: Path, *, branch: str, title: str, target_file: Path, update: Callable[[str], str]) -> bool:
    """Switch to or create bump branch, update its target file, commit/push if changed. Returns True if pushed."""
    repo_root = tap_repo.resolve()
    try:
        relative_target = Path(os.path.abspath(target_file)).relative_to(os.path.abspath(tap_repo))
    except ValueError as exc:
        raise TapError(f"Target file '{target_file}' is outside tap repository '{tap_repo}'.") from exc

    check = subprocess.run(
        ["git", "-C", str(repo_root), "ls-remote", "--exit-code", "--heads", "origin", branch],
        text=True,
        capture_output=True,
        check=False,
    )
    if check.returncode == 0:
        subprocess.run(["git", "-C", str(repo_root), "fetch", "origin", f"refs/heads/{branch}"], check=True)
        subprocess.run(["git", "-C", str(repo_root), "checkout", "-B", branch, "FETCH_HEAD"], check=True)
    elif check.returncode == 2:
        subprocess.run(["git", "-C", str(repo_root), "checkout", "-B", branch], check=True)
    else:
        raise TapError(f"Could not check tap branch {branch!r}: {check.stderr.strip()}")

    resolved_target = (repo_root / relative_target).resolve()
    if not resolved_target.is_relative_to(repo_root):
        raise TapError(f"Target file '{target_file}' is outside tap repository '{tap_repo}'.")
    if not resolved_target.is_file():
        raise TapError(f"File not found: {target_file}")
    resolved_target.write_text(update(resolved_target.read_text(encoding="utf-8")), encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_root), "add", "--", str(resolved_target.relative_to(repo_root))], check=True)
    diff_res = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--cached", "--quiet"],
        check=False,
    )
    if diff_res.returncode == 0:
        return False

    subprocess.run(["git", "-C", str(repo_root), "config", "user.name", "github-actions[bot]"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_root), "config", "user.email", "4189824+github-actions[bot]@users.noreply.github.com"],
        check=True,
    )
    subprocess.run(["git", "-C", str(repo_root), "commit", "-m", title], check=True)
    subprocess.run(["git", "-C", str(repo_root), "push", "origin", branch], check=True)
    return True


def open_or_reuse_pr(
    tap_repo: Path,
    *,
    branch: str,
    title: str,
    body: str,
    target_file: Path,
    update: Callable[[str], str],
) -> str:
    sync_tap_branch(tap_repo, branch=branch, title=title, target_file=target_file, update=update)

    existing = subprocess.run(
        ["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "url", "--jq", ".[0].url // empty"],
        cwd=str(tap_repo),
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    if existing:
        return existing

    created = subprocess.run(
        ["gh", "pr", "create", "--title", title, "--body", body, "--head", branch],
        cwd=str(tap_repo),
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    return created


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update a Homebrew Formula or Cask file idempotently.")
    parser.add_argument("kind", choices=("tarball-formula", "git-formula", "cask"))
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--url", default=None)
    parser.add_argument("--sha256", default=None)
    parser.add_argument("--tag", default=None)
    parser.add_argument("--revision", default=None)
    parser.add_argument("--checksums", type=Path, default=None)
    parser.add_argument("--arm-asset", default=None)
    parser.add_argument("--intel-asset", default=None)
    parser.add_argument("--single-asset", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--tap-repo", type=Path, default=None)
    parser.add_argument("--name", default=None)
    parser.add_argument("--open-pr", action="store_true")
    args = parser.parse_args(argv)

    def update(content: str) -> str:
        if args.kind == "tarball-formula":
            if not args.url or not args.sha256:
                raise TapError("tarball-formula requires --url and --sha256.")
            return update_tarball_formula(content, version=args.version, url=args.url, sha256=args.sha256)
        elif args.kind == "git-formula":
            tag = args.tag or f"v{normalize_version(args.version)}"
            if not args.revision:
                raise TapError("git-formula requires --revision.")
            return update_git_tag_formula(content, version=args.version, tag=tag, revision=args.revision)
        else:
            arm_sha = None
            intel_sha = None
            single_sha = args.sha256
            if args.checksums:
                sums = parse_checksums(args.checksums)
                if args.arm_asset:
                    if args.arm_asset not in sums:
                        raise TapError(f"Asset '{args.arm_asset}' not found in {args.checksums}.")
                    arm_sha = sums[args.arm_asset]
                if args.intel_asset:
                    if args.intel_asset not in sums:
                        raise TapError(f"Asset '{args.intel_asset}' not found in {args.checksums}.")
                    intel_sha = sums[args.intel_asset]
                if args.single_asset:
                    if args.single_asset not in sums:
                        raise TapError(f"Asset '{args.single_asset}' not found in {args.checksums}.")
                    single_sha = sums[args.single_asset]
            return update_cask(
                content,
                version=args.version,
                sha256=single_sha,
                arm_sha256=arm_sha,
                intel_sha256=intel_sha,
            )

    try:
        if args.open_pr and not args.dry_run:
            if not args.tap_repo or not args.name:
                raise TapError("--open-pr requires --tap-repo and --name.")
            ver = normalize_version(args.version)
            url = open_or_reuse_pr(
                args.tap_repo,
                branch=f"bump-{args.name}-v{ver}",
                title=f"{args.name} {ver}",
                body=f"Bump `{args.name}` to `{ver}`.",
                target_file=args.file,
                update=update,
            )
            print(url)
            return 0
        if not args.file.is_file():
            raise TapError(f"File not found: {args.file}")
        updated = update(args.file.read_text(encoding="utf-8"))
    except TapError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        sys.stdout.write(updated)
        return 0

    args.file.write_text(updated, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
