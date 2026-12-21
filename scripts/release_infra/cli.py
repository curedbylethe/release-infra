#!/usr/bin/env python3
"""Shell-independent explicit release and preview CLI wrapping release-it and git-cliff."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent))

from release_infra import changelog_splice, pr_context, release_guard, version_files  # noqa: E402

SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")
BUMP_KINDS = ("patch", "minor", "major")
DEFAULT_MANIFEST = {
    "default_branch": "main",
    "mode": "pr",
    "changelog": "CHANGELOG.md",
    "tag_prefix": "v",
    "version_files": [],
    "unreleased_policy": "fail",
}


class ReleaseCLIError(RuntimeError):
    """Raised when release preflight, versioning, or orchestration fails."""


def _run(cmd: list[str], cwd: Path, *, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    res = subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True, check=False, env=merged_env)
    if check and res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip()
        raise ReleaseCLIError(f"command failed ({' '.join(cmd)}): {detail}")
    return res


def load_manifest(repo: Path, manifest_arg: Path | None = None) -> dict[str, Any]:
    path = manifest_arg if manifest_arg is not None else repo / ".release-infra.json"
    if not path.is_absolute():
        path = repo / path
    data = dict(DEFAULT_MANIFEST)
    if path.exists():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ReleaseCLIError(f"{path}: manifest must be a JSON object.")
        data.update(loaded)
    elif manifest_arg is not None:
        raise ReleaseCLIError(f"Manifest not found: {path}")
    return data


def current_version_from_tags(repo: Path, ref: str = "HEAD") -> str:
    tag = pr_context.find_previous_tag(repo, ref)
    if tag is None:
        return "0.0.0"
    return tag.removeprefix("v")


def resolve_next_version(current: str, target: str) -> str:
    cur_m = SEMVER_RE.match(current)
    if not cur_m:
        raise ReleaseCLIError(f"Current version '{current}' is not valid semver.")
    major, minor, patch = int(cur_m.group(1)), int(cur_m.group(2)), int(cur_m.group(3))
    clean = target.strip()
    if clean == "patch":
        return f"{major}.{minor}.{patch + 1}"
    if clean == "minor":
        return f"{major}.{minor + 1}.0"
    if clean == "major":
        return f"{major + 1}.0.0"
    if not release_guard.TAG_RE.fullmatch(f"v{clean.removeprefix('v')}"):
        raise ReleaseCLIError(
            f"Invalid version or bump '{target}'. Expected patch, minor, major, or exact semver (e.g. 1.2.3 or 2.0.0-rc.1)."
        )
    return clean.removeprefix("v")


def _check_tag_absent(repo: Path, tag: str, *, fetch_remote: bool) -> None:
    local = _run(["git", "tag", "-l", tag], repo).stdout.strip()
    if local == tag:
        raise ReleaseCLIError(f"Tag '{tag}' already exists locally.")
    if fetch_remote:
        remote = _run(["git", "ls-remote", "--tags", "origin", f"refs/tags/{tag}"], repo, check=False)
        if remote.returncode == 0 and remote.stdout.strip():
            raise ReleaseCLIError(f"Tag '{tag}' already exists on remote origin.")


def _find_release_it_bin(repo: Path) -> str:
    candidates = [
        repo / "node_modules" / ".bin" / "release-it",
        REPO_ROOT / "node_modules" / ".bin" / "release-it",
    ]
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    found = shutil.which("release-it")
    if found:
        return found
    raise ReleaseCLIError("release-it binary not found. Run 'npm ci' in release-infra.")


def _check_clean_tree(repo: Path) -> None:
    status = _run(["git", "status", "--porcelain"], repo).stdout.strip()
    if status:
        raise ReleaseCLIError("Working tree is not clean. Commit or stash changes before releasing.")


def _current_branch(repo: Path) -> str:
    return _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo).stdout.strip()


def _cliff_config_path(manifest: dict[str, Any], repo: Path) -> Path:
    custom = manifest.get("cliff_config")
    if custom:
        p = Path(custom)
        return p if p.is_absolute() else repo / p
    return REPO_ROOT / "configs" / "cliff.toml"


def _write_merged_release_it_config(
    repo: Path,
    manifest: dict[str, Any],
    *,
    manifest_path: Path,
    version: str,
    section_file: Path,
    mode: str,
    no_push: bool,
) -> Path:
    base_path = REPO_ROOT / "configs" / "release-it.base.json"
    config = json.loads(base_path.read_text(encoding="utf-8"))
    override_path = repo / ".release-it.json"
    if override_path.exists():
        override = json.loads(override_path.read_text(encoding="utf-8"))
        for key, value in override.items():
            if isinstance(value, dict) and isinstance(config.get(key), dict):
                config[key].update(value)
            else:
                config[key] = value

    # Enforce separation-of-concerns invariants regardless of repo overrides (even if set to false).
    for section_name in ("github", "gitlab", "npm"):
        if not isinstance(config.get(section_name), dict):
            config[section_name] = {}
    config["github"]["release"] = False
    config["gitlab"]["release"] = False
    config["npm"]["publish"] = False
    config["npm"]["ignoreVersion"] = True

    tag_prefix = str(manifest.get("tag_prefix", "v"))
    git_cfg = config.setdefault("git", {})
    git_cfg["requireCleanWorkingDir"] = True
    git_cfg["tagName"] = f"{tag_prefix}${{version}}"
    git_cfg["tagAnnotation"] = f"Release {tag_prefix}${{version}}"
    git_cfg["commitMessage"] = f"chore(release): {tag_prefix}${{version}}"
    git_cfg["push"] = False if no_push else True
    git_cfg["tag"] = False if mode == "pr" else True
    # Note: release-it must not use conventional-changelog plugins to infer bumps.
    plugins = config.get("plugins")
    if isinstance(plugins, dict):
        plugins.pop("@release-it/conventional-changelog", None)

    changelog_rel = str(manifest.get("changelog", "CHANGELOG.md"))
    policy = str(manifest.get("unreleased_policy", "fail"))
    splice_flag = (
        ["--keep-unreleased"]
        if policy == "keep"
        else (["--absorb-unreleased"] if policy == "absorb" else [])
    )
    hooks: list[str] = []
    staged_paths: list[str] = [changelog_rel]
    if manifest_path.exists() and manifest.get("version_files"):
        for spec in manifest.get("version_files", []):
            rel = spec.get("path")
            if rel:
                staged_paths.append(str(rel))
            for extra_path in spec.get("stage_files", []) or []:
                if extra_path:
                    staged_paths.append(str(extra_path))
        hooks.append(
            " ".join(
                [
                    "python3",
                    shlex.quote(str(REPO_ROOT / "scripts/release_infra/version_files.py")),
                    "update",
                    "--repo",
                    ".",
                    "--manifest",
                    shlex.quote(str(manifest_path)),
                    "--version",
                    shlex.quote(version),
                ]
            )
        )
    splice_cmd = " ".join(
        shlex.quote(part)
        for part in [
            "python3",
            str(REPO_ROOT / "scripts/release_infra/changelog_splice.py"),
            changelog_rel,
            str(section_file),
            "--version",
            version,
            *splice_flag,
        ]
    )
    hooks.append(splice_cmd)
    hooks.append("git add -- " + " ".join(shlex.quote(p) for p in dict.fromkeys(staged_paths)))
    config.setdefault("hooks", {})["after:bump"] = hooks

    # Explicitly stage modified changelog and version files if package.json is absent.
    git_cfg["addUntrackedFiles"] = False
    git_cfg["commitArgs"] = ["--no-verify"] if os.environ.get("RELEASE_INFRA_NO_VERIFY") == "1" else []

    tmp = tempfile.NamedTemporaryFile("w", suffix=".release-it.json", encoding="utf-8", delete=False)
    json.dump(config, tmp, indent=2)
    tmp.close()
    return Path(tmp.name)


def cmd_preview(args: argparse.Namespace) -> int:
    repo = args.repo.resolve()
    manifest = load_manifest(repo, args.manifest)
    current = current_version_from_tags(repo, args.to_ref)
    target = args.version or "0.0.0-unreleased"
    next_version = resolve_next_version(current, target) if args.version else "Unreleased"

    try:
        rendered, _, diagnostics = pr_context.generate_release_section(
            repo=repo,
            version=next_version,
            cliff_config=_cliff_config_path(manifest, repo),
            from_ref=args.from_ref,
            to_ref=args.to_ref,
            github_repo=args.github_repo,
            pr_fixture=args.pr_fixture,
            offline_fallback=args.offline_fallback,
            strict=args.strict,
            timestamp=args.timestamp,
            label_map=manifest.get("label_map"),
        )
    except pr_context.ChangelogError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(rendered, end="")
    if args.json_diagnostics:
        print(json.dumps({"current_version": current, "next_version": next_version, **diagnostics}, indent=2), file=sys.stderr)
    elif diagnostics["warnings"]:
        for warning in diagnostics["warnings"]:
            print(f"warning: {warning}", file=sys.stderr)
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    repo = args.repo.resolve()
    manifest_path = (
        (args.manifest if args.manifest.is_absolute() else repo / args.manifest)
        if args.manifest is not None
        else repo / ".release-infra.json"
    )
    manifest = load_manifest(repo, args.manifest)
    mode = args.mode or str(manifest.get("mode", "pr"))
    if mode not in ("pr", "direct"):
        raise ReleaseCLIError(f"Unsupported mode '{mode}'; expected 'pr' or 'direct'.")

    if not args.dry_run:
        _check_clean_tree(repo)
    default_branch = str(manifest.get("default_branch", "main"))
    branch = _current_branch(repo)
    if not args.allow_branch and branch != default_branch:
        raise ReleaseCLIError(f"Must run on default branch '{default_branch}', currently on '{branch}'. Pass --allow-branch to override.")

    if not args.no_fetch:
        head_sha = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        if args.dry_run:
            remote_refs = dict(
                (ref, oid) for oid, ref in (
                    line.split() for line in _run(
                        ["git", "ls-remote", "--refs", "origin", f"refs/heads/{default_branch}", "refs/tags/*"], repo
                    ).stdout.splitlines()
                )
            )
            remote_sha = remote_refs.pop(f"refs/heads/{default_branch}", "")
            local_tags = dict(
                line.split() for line in _run(
                    ["git", "for-each-ref", "--format=%(refname) %(objectname)", "refs/tags"], repo
                ).stdout.splitlines()
            )
            for ref, oid in remote_refs.items():
                if local_tags.get(ref) != oid:
                    raise ReleaseCLIError(f"Local {ref} differs from origin. Fetch tags before retrying the dry run.")
        else:
            _run(["git", "fetch", "origin", default_branch, "--tags"], repo)
            remote_sha = _run(["git", "rev-parse", f"origin/{default_branch}"], repo).stdout.strip()
        if head_sha != remote_sha:
            raise ReleaseCLIError(
                f"Local HEAD ({head_sha[:7]}) is not synced with origin/{default_branch} ({remote_sha[:7]}). "
                "Pull or rebase before releasing."
            )

    current = current_version_from_tags(repo, "HEAD")
    next_version = resolve_next_version(current, args.target)
    tag = f"{manifest.get('tag_prefix', 'v')}{next_version}"
    release_guard.validate_tag_syntax(tag)
    _check_tag_absent(repo, tag, fetch_remote=not args.no_fetch)

    rendered, _, diagnostics = pr_context.generate_release_section(
        repo=repo,
        version=next_version,
        cliff_config=_cliff_config_path(manifest, repo),
        from_ref=args.from_ref,
        to_ref="HEAD",
        github_repo=args.github_repo,
        pr_fixture=args.pr_fixture,
        offline_fallback=args.offline_fallback,
        strict=not args.offline_fallback,
        timestamp=args.timestamp,
        label_map=manifest.get("label_map"),
    )

    if args.dry_run:
        # Validate version-file specs and changelog splice rules without mutating disk.
        if manifest.get("version_files"):
            for spec in manifest["version_files"]:
                rel = spec.get("path")
                if not rel or not (repo / str(rel)).exists():
                    raise ReleaseCLIError(f"Version file not found: {repo / str(rel)}")
        changelog_path = repo / str(manifest.get("changelog", "CHANGELOG.md"))
        existing_cl = changelog_path.read_bytes().decode("utf-8") if changelog_path.exists() else ""
        changelog_splice.splice_changelog(
            existing_cl,
            rendered,
            next_version,
            unreleased_policy=str(manifest.get("unreleased_policy", "fail")),
        )
        print(f"[dry-run] current={current} next={next_version} tag={tag} mode={mode}")
        print(rendered, end="")
        for warning in diagnostics["warnings"]:
            print(f"warning: {warning}", file=sys.stderr)
        return 0

    release_it_bin = _find_release_it_bin(repo)
    section_tmp = tempfile.NamedTemporaryFile("w", suffix=".section.md", encoding="utf-8", delete=False)
    section_tmp.write(rendered)
    section_tmp.close()
    section_path = Path(section_tmp.name)
    cfg_path: Path | None = None
    created_branch: str | None = None
    try:
        if mode == "pr":
            created_branch = f"release/{tag}"
            _run(["git", "checkout", "-b", created_branch], repo)

        cfg_path = _write_merged_release_it_config(
            repo,
            manifest,
            manifest_path=manifest_path,
            version=next_version,
            section_file=section_path,
            mode=mode,
            no_push=True,
        )

        # Stage only intended files via git add inside release-it or commit directly after bump.
        res = _run(
            [release_it_bin, next_version, "--ci", "--config", str(cfg_path)],
            repo,
        )
        if res.stdout.strip():
            print(res.stdout.strip())

        if not args.no_push:
            if mode == "pr":
                _run(["git", "push", "-u", "origin", created_branch or f"release/{tag}"], repo)
                if not args.no_pr:
                    pr_body_tmp = tempfile.NamedTemporaryFile("w", suffix=".pr.md", encoding="utf-8", delete=False)
                    pr_body_tmp.write(f"Prepare release `{tag}`.\n\n{rendered}")
                    pr_body_tmp.close()
                    try:
                        _run(
                            [
                                "gh",
                                "pr",
                                "create",
                                "--base",
                                default_branch,
                                "--head",
                                created_branch or f"release/{tag}",
                                "--title",
                                f"chore(release): {tag}",
                                "--body-file",
                                pr_body_tmp.name,
                            ],
                            repo,
                        )
                    finally:
                        Path(pr_body_tmp.name).unlink(missing_ok=True)
            else:
                _run(["git", "push", "--atomic", "origin", f"refs/heads/{branch}", f"refs/tags/{tag}"], repo)

        print(json.dumps({"current": current, "version": next_version, "tag": tag, "mode": mode}))
        return 0
    finally:
        section_path.unlink(missing_ok=True)
        if cfg_path is not None:
            cfg_path.unlink(missing_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Explicit release and preview CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    prev = sub.add_parser("preview", help="Preview changelog without modifying repository state.")
    prev.add_argument("version", nargs="?", default=None)
    prev.add_argument("--repo", type=Path, default=Path("."))
    prev.add_argument("--manifest", type=Path, default=None)
    prev.add_argument("--from", dest="from_ref", default=None)
    prev.add_argument("--to", dest="to_ref", default="HEAD")
    prev.add_argument("--github-repo", default=None)
    prev.add_argument("--pr-fixture", type=Path, default=None)
    prev.add_argument("--offline-fallback", action="store_true")
    prev.add_argument("--strict", action="store_true")
    prev.add_argument("--timestamp", type=int, default=None)
    prev.add_argument("--json-diagnostics", action="store_true")
    prev.set_defaults(func=cmd_preview)

    rel = sub.add_parser("release", help="Execute an explicit patch, minor, major, or exact-version release.")
    rel.add_argument("target", help="patch, minor, major, or exact semver (e.g. 1.2.3)")
    rel.add_argument("--repo", type=Path, default=Path("."))
    rel.add_argument("--manifest", type=Path, default=None)
    rel.add_argument("--mode", choices=("pr", "direct"), default=None)
    rel.add_argument("--from", dest="from_ref", default=None)
    rel.add_argument("--github-repo", default=None)
    rel.add_argument("--pr-fixture", type=Path, default=None)
    rel.add_argument("--offline-fallback", action="store_true")
    rel.add_argument("--timestamp", type=int, default=None)
    rel.add_argument("--dry-run", action="store_true")
    rel.add_argument("--no-fetch", action="store_true")
    rel.add_argument("--no-push", action="store_true")
    rel.add_argument("--no-pr", action="store_true")
    rel.add_argument("--allow-branch", action="store_true")
    rel.set_defaults(func=cmd_release)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ReleaseCLIError, pr_context.ChangelogError, release_guard.GuardError, version_files.VersionFileError, changelog_splice.SpliceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
