#!/usr/bin/env python3
"""Collect GitHub PR metadata along first-parent history and emit git-cliff 2.14.2 context."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

GROUP_ORDER = (
    "Breaking Changes",
    "Security",
    "Added",
    "Changed",
    "Performance",
    "Deprecated",
    "Removed",
    "Fixed",
    "Documentation",
    "Other Changes",
)

DEFAULT_LABEL_MAP: dict[str, str] = {
    "kind:security": "Security",
    "security": "Security",
    "kind:feature": "Added",
    "feature": "Added",
    "enhancement": "Added",
    "feat": "Added",
    "kind:changed": "Changed",
    "changed": "Changed",
    "kind:performance": "Performance",
    "performance": "Performance",
    "perf": "Performance",
    "kind:deprecated": "Deprecated",
    "deprecated": "Deprecated",
    "kind:removed": "Removed",
    "removed": "Removed",
    "kind:fix": "Fixed",
    "fix": "Fixed",
    "bug": "Fixed",
    "kind:docs": "Documentation",
    "docs": "Documentation",
    "documentation": "Documentation",
}

DEFAULT_BREAKING_LABELS = ("breaking-change", "breaking", "kind:breaking")
DEFAULT_SKIP_LABELS = ("changelog:skip", "skip-changelog", "no-changelog", "skip-release-notes")
DEFAULT_RELEASE_COMMIT_RE = r"^chore(\(release\))?: (release |prepare release )?v[0-9]"
DEFAULT_BOT_LOGINS = ("dependabot[bot]", "renovate[bot]", "github-actions[bot]")

TITLE_PREFIX_MAP = {
    "feat": "Added",
    "fix": "Fixed",
    "perf": "Performance",
    "security": "Security",
    "docs": "Documentation",
    "doc": "Documentation",
    "refactor": "Changed",
    "change": "Changed",
    "remove": "Removed",
    "deprecate": "Deprecated",
}

SEMVER_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")
CONVENTIONAL_PREFIX_RE = re.compile(r"^([a-zA-Z]+)(?:\([^)]*\))?(!)?:\s*(.+)$")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
PR_REF_RE = re.compile(r"\(#(\d+)\)\s*$")
MERGE_PR_RE = re.compile(r"^Merge pull request #(\d+)\b")
EMPTY_PLACEHOLDERS = {"", "n/a", "none", "_none_", "- none", "tbd", "todo"}
REMOTE_KEYS = ("github", "gitlab", "gitea", "bitbucket", "azure_devops")


class ChangelogError(RuntimeError):
    """Raised when changelog context collection or validation fails closed."""


def run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise ChangelogError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def parse_github_repo(remote_url: str) -> str | None:
    cleaned = remote_url.strip().removesuffix(".git")
    match = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+)$", cleaned)
    return match.group(1) if match else None


def detect_github_repo(repo: Path) -> str | None:
    res = run_git(repo, "remote", "get-url", "origin", check=False)
    if res.returncode != 0:
        return None
    return parse_github_repo(res.stdout)


def find_previous_tag(repo: Path, to_ref: str = "HEAD") -> str | None:
    res = run_git(
        repo,
        "describe",
        "--tags",
        "--abbrev=0",
        "--first-parent",
        "--match",
        "v[0-9]*",
        to_ref,
        check=False,
    )
    if res.returncode != 0:
        return None
    tag = res.stdout.strip()
    return tag if SEMVER_TAG_RE.match(tag) else None


def list_first_parent_commits(repo: Path, from_ref: str | None, to_ref: str) -> list[dict[str, Any]]:
    rev_range = f"{from_ref}..{to_ref}" if from_ref else to_ref
    sep = "\x1f"
    rec = "\x1e"
    fmt = f"%H{sep}%P{sep}%an{sep}%ae{sep}%at{sep}%cn{sep}%ce{sep}%ct{sep}%s{sep}%b{rec}"
    res = run_git(repo, "log", "--first-parent", "--reverse", f"--format={fmt}", rev_range)
    commits: list[dict[str, Any]] = []
    for chunk in res.stdout.split(rec):
        chunk = chunk.strip("\n")
        if not chunk:
            continue
        parts = chunk.split(sep, 9)
        if len(parts) < 10:
            continue
        sha, parents, an, ae, at, cn, ce, ct, subject, body = parts
        parent_list = [p for p in parents.split() if p]
        commits.append(
            {
                "id": sha,
                "parents": parent_list,
                "merge_commit": len(parent_list) > 1,
                "author_name": an,
                "author_email": ae,
                "author_ts": int(at),
                "committer_name": cn,
                "committer_email": ce,
                "committer_ts": int(ct),
                "subject": subject.strip(),
                "body": body.strip(),
            }
        )
    return commits


def _empty_remote() -> dict[str, Any]:
    return {
        "username": None,
        "pr_author": None,
        "pr_title": None,
        "pr_number": None,
        "pr_numbers": [],
        "pr_labels": [],
        "is_first_time": False,
    }


def fetch_github_prs_for_commits(
    github_repo: str,
    commit_shas: list[str],
    token: str,
    api_url: str = "https://api.github.com/graphql",
    timeout: int = 30,
    max_retries: int = 3,
    batch_size: int = 25,
) -> dict[str, list[dict[str, Any]]]:
    if not commit_shas:
        return {}
    if not token:
        raise ChangelogError(
            "GITHUB_TOKEN is required to fetch PR metadata (fail-closed). "
            "Pass --offline-fallback for non-strict local preview only."
        )
    if "/" not in github_repo:
        raise ChangelogError(f"Invalid GitHub repository '{github_repo}'; expected owner/repo")
    owner, name = github_repo.split("/", 1)
    ident_re = re.compile(r"^[A-Za-z0-9._-]+$")
    sha_re = re.compile(r"^[0-9a-fA-F]{40}$")
    if not ident_re.match(owner) or not ident_re.match(name):
        raise ChangelogError(f"Invalid GitHub repository identifier '{github_repo}'.")
    for sha in commit_shas:
        if not sha_re.match(sha):
            raise ChangelogError(f"Invalid commit SHA '{sha}'; expected 40 hex characters.")
    result: dict[str, list[dict[str, Any]]] = {}

    for start in range(0, len(commit_shas), batch_size):
        batch = commit_shas[start : start + batch_size]
        fields = []
        for idx, sha in enumerate(batch):
            fields.append(
                f'c{idx}: object(oid: "{sha}") {{ ... on Commit {{ '
                "associatedPullRequests(first: 10) { pageInfo { hasNextPage } nodes { "
                "number title body url merged mergedAt baseRefName "
                "mergeCommit { oid } "
                "author { login } "
                "labels(first: 30) { pageInfo { hasNextPage } nodes { name } } "
                "} } } }"
            )
        query = f'query {{ repository(owner: "{owner}", name: "{name}") {{ ' + " ".join(fields) + " } }"
        payload = json.dumps({"query": query}).encode("utf-8")

        response_data: dict[str, Any] | None = None
        last_error: str = ""
        for attempt in range(max_retries):
            req = urllib.request.Request(
                api_url,
                data=payload,
                method="POST",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "release-infra-pr-context",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
                if parsed.get("errors"):
                    raise ChangelogError(f"GitHub GraphQL errors: {parsed['errors']}")
                repo_obj = (parsed.get("data") or {}).get("repository")
                if repo_obj is None:
                    raise ChangelogError(f"GitHub repository '{github_repo}' returned null")
                response_data = repo_obj
                break
            except urllib.error.HTTPError as exc:
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:400]
                except OSError:
                    err_body = exc.reason if isinstance(exc.reason, str) else ""
                finally:
                    exc.close()
                last_error = f"HTTP {exc.code}: {err_body}"
                if exc.code in (401, 403, 404):
                    if exc.code == 403 and "secondary rate limit" in err_body.lower() and attempt + 1 < max_retries:
                        time.sleep(2**attempt)
                        continue
                    raise ChangelogError(f"GitHub API request failed ({last_error})") from exc
                if exc.code in (429, 500, 502, 503, 504) and attempt + 1 < max_retries:
                    time.sleep(2**attempt)
                    continue
                raise ChangelogError(f"GitHub API request failed ({last_error})") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = str(getattr(exc, "reason", exc))
                if attempt + 1 < max_retries:
                    time.sleep(2**attempt)
                    continue
                raise ChangelogError(f"GitHub API unreachable: {last_error}") from exc
            except json.JSONDecodeError as exc:
                raise ChangelogError(f"GitHub API returned invalid JSON: {exc}") from exc

        if response_data is None:
            raise ChangelogError(f"GitHub API request exhausted retries: {last_error}")

        for idx, sha in enumerate(batch):
            node = response_data.get(f"c{idx}")
            assoc = node.get("associatedPullRequests") if isinstance(node, dict) else None
            pr_nodes = assoc.get("nodes") if isinstance(assoc, dict) else None
            if not isinstance(pr_nodes, list):
                raise ChangelogError(f"GitHub GraphQL response is missing PR association data for commit {sha[:7]}.")
            if (assoc.get("pageInfo") or {}).get("hasNextPage"):
                raise ChangelogError(f"Commit {sha[:7]} has more than 10 associated PRs; refusing to truncate.")
            for pr in pr_nodes:
                if pr and ((pr.get("labels") or {}).get("pageInfo") or {}).get("hasNextPage"):
                    raise ChangelogError(f"PR #{pr.get('number')} has more than 30 labels; refusing to truncate.")
            result[sha] = [pr for pr in pr_nodes if pr and pr.get("merged")]

    return result


def load_pr_fixture(path: Path) -> dict[str, list[dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    raw_commits = data.get("commits", data) if isinstance(data, dict) else {}
    normalized: dict[str, list[dict[str, Any]]] = {}
    for key, value in raw_commits.items():
        if isinstance(value, dict):
            normalized[key] = [value]
        elif isinstance(value, list):
            normalized[key] = value
        else:
            normalized[key] = []
    return normalized


def _normalize_labels(pr: dict[str, Any]) -> list[str]:
    labels = pr.get("labels", [])
    if isinstance(labels, dict):
        nodes = labels.get("nodes") or []
        return [str(n["name"]).strip() for n in nodes if isinstance(n, dict) and n.get("name")]
    if isinstance(labels, list):
        out: list[str] = []
        for item in labels:
            if isinstance(item, dict) and item.get("name"):
                out.append(str(item["name"]).strip())
            elif isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


def _markdown_lines(body: str) -> Iterator[tuple[str, bool]]:
    fence = ""
    for line in body.splitlines():
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if match:
            marker, rest = match.groups()
            if fence and marker[0] == fence[0] and len(marker) >= len(fence) and not rest.strip():
                fence = ""
                yield line, True
                continue
            if not fence and (marker[0] == "~" or "`" not in rest):
                fence = marker
        yield line, bool(fence)


def _extract_sections(body: str) -> dict[str, str]:
    cleaned = HTML_COMMENT_RE.sub("", body or "")
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line, in_fence in _markdown_lines(cleaned):
        heading = None if in_fence else re.match(r"^#{1,4}\s+(.+?)\s*$", line)
        if heading:
            current = heading.group(1).strip().lower()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _clean_text(text: str) -> str:
    stripped = HTML_COMMENT_RE.sub("", text or "").strip()
    if stripped.lower() in EMPTY_PLACEHOLDERS:
        return ""
    lines = [ln.strip() for ln in stripped.splitlines() if ln.strip()]
    return " ".join(lines)


def _strip_conventional_prefix(title: str) -> tuple[str | None, bool, str]:
    match = CONVENTIONAL_PREFIX_RE.match(title.strip())
    if not match:
        return None, False, title.strip()
    return match.group(1).lower(), bool(match.group(2)), match.group(3).strip()


def _source_kind(commit: dict[str, Any], pr: dict[str, Any] | None) -> str:
    if pr is None:
        return "direct"
    if commit["merge_commit"] or MERGE_PR_RE.match(commit["subject"]):
        return "merge"
    merge_commit = pr.get("mergeCommit") or {}
    merge_oid = merge_commit.get("oid") if isinstance(merge_commit, dict) else None
    if merge_oid and merge_oid != commit["id"]:
        return "rebase"
    if PR_REF_RE.search(commit["subject"]) or (merge_oid and merge_oid == commit["id"]):
        return "squash"
    return "rebase"


def _select_pr(commit: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not candidates:
        return None
    merged = [pr for pr in candidates if pr.get("merged", True)]
    if not merged:
        return None
    for pr in merged:
        mc = pr.get("mergeCommit") or {}
        if isinstance(mc, dict) and mc.get("oid") == commit["id"]:
            return pr
    m = MERGE_PR_RE.match(commit["subject"]) or PR_REF_RE.search(commit["subject"])
    if m:
        num = int(m.group(1))
        for pr in merged:
            if int(pr["number"]) == num:
                return pr
    return merged[0]


def _pick_group(
    labels: list[str],
    is_breaking: bool,
    title_prefix: str | None,
    label_map: dict[str, str],
) -> tuple[str, bool]:
    if is_breaking:
        return "Breaking Changes", False
    groups = {label_map.get(label.lower()) for label in labels}
    for group in GROUP_ORDER:
        if group in groups:
            return group, False
    if title_prefix and title_prefix in TITLE_PREFIX_MAP:
        return TITLE_PREFIX_MAP[title_prefix], True
    return "Other Changes", True


def _extract_breaking_text(body: str, sections: dict[str, str]) -> str:
    for key in ("breaking changes", "breaking change", "breaking"):
        if key in sections:
            cleaned = _clean_text(sections[key])
            if cleaned:
                return cleaned
    for line, in_fence in _markdown_lines(HTML_COMMENT_RE.sub("", body or "")):
        if in_fence:
            continue
        m = re.match(r"^BREAKING[ -]CHANGE:\s*(.+)$", line.strip())
        if m:
            cleaned = _clean_text(m.group(1))
            if cleaned:
                return cleaned
    return ""


def _extract_migration_text(sections: dict[str, str]) -> str:
    for key in ("migration", "migration notes", "upgrade notes", "how to migrate"):
        if key in sections:
            cleaned = _clean_text(sections[key])
            if cleaned:
                return cleaned
    return ""


def _extract_summary(pr_title: str, sections: dict[str, str]) -> str:
    for key in ("release notes", "changelog", "summary"):
        if key in sections:
            cleaned = _clean_text(sections[key])
            if cleaned:
                return cleaned
    _, _, bare = _strip_conventional_prefix(pr_title)
    return bare or pr_title.strip()


def _detect_skip(labels: list[str], body: str, skip_labels: set[str]) -> bool:
    if any(lb.lower() in skip_labels for lb in labels):
        return True
    for line, in_fence in _markdown_lines(body or ""):
        if not in_fence and (
            "<!-- changelog:skip -->" in line.lower()
            or re.fullmatch(r"[ \t]*changelog:[ \t]*none[ \t]*", line, re.IGNORECASE)
        ):
            return True
    return False


def build_context(
    *,
    commits: list[dict[str, Any]],
    pr_map: dict[str, list[dict[str, Any]]],
    version: str,
    timestamp: int | None = None,
    github_repo: str | None = None,
    label_map: dict[str, str] | None = None,
    breaking_labels: list[str] | tuple[str, ...] = DEFAULT_BREAKING_LABELS,
    skip_labels: list[str] | tuple[str, ...] = DEFAULT_SKIP_LABELS,
    release_commit_re: str = DEFAULT_RELEASE_COMMIT_RE,
    exclude_bots: bool = True,
    bot_logins: list[str] | tuple[str, ...] = DEFAULT_BOT_LOGINS,
    offline_fallback: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if label_map is not None and not isinstance(label_map, dict):
        raise ChangelogError("label_map must be an object.")
    effective_labels = {key.lower(): group for key, group in (label_map or DEFAULT_LABEL_MAP).items()}
    for label, group in effective_labels.items():
        if group not in GROUP_ORDER:
            raise ChangelogError(f"Unsupported changelog group {group!r} for label {label!r}.")
    breaking_set = {lb.lower() for lb in breaking_labels}
    breaking_set.update(label for label, group in effective_labels.items() if group == "Breaking Changes")
    skip_set = {lb.lower() for lb in skip_labels}
    bot_set = {b.lower() for b in bot_logins}
    release_re = re.compile(release_commit_re)

    seen_prs: set[int] = set()
    entries: list[dict[str, Any]] = []
    warnings: list[str] = []
    skipped_release_commits = 0
    skipped_prs: list[int] = []
    deduped_commits = 0
    direct_commits: list[str] = []
    unlabeled_prs: list[int] = []
    contributors: set[str] = set()

    for commit in commits:
        subject = commit["subject"]
        if release_re.match(subject):
            skipped_release_commits += 1
            continue

        candidates = pr_map.get(commit["id"], [])
        pr = _select_pr(commit, candidates)
        if pr is not None:
            pr_num = int(pr["number"])
            if pr_num in seen_prs:
                deduped_commits += 1
                continue
            seen_prs.add(pr_num)

            labels = _normalize_labels(pr)
            pr_title = str(pr.get("title") or subject).strip()
            pr_body = str(pr.get("body") or "")
            sections = _extract_sections(pr_body)
            prefix, bang_breaking, _ = _strip_conventional_prefix(pr_title)
            breaking_text = _extract_breaking_text(pr_body, sections)
            is_breaking = (
                bang_breaking
                or any(lb.lower() in breaking_set for lb in labels)
                or bool(breaking_text)
                or ("breaking changes" in sections and bool(_clean_text(sections["breaking changes"])))
            )
            should_skip = _detect_skip(labels, pr_body, skip_set)
            if should_skip and is_breaking:
                raise ChangelogError(
                    f"PR #{pr_num} declares both changelog exclusion and breaking change; refusing to skip."
                )
            if should_skip:
                skipped_prs.append(pr_num)
                continue

            group, missing_label = _pick_group(labels, is_breaking, prefix, effective_labels)
            if missing_label:
                unlabeled_prs.append(pr_num)
                warnings.append(f"PR #{pr_num} has no mapped category label; placed in '{group}'.")

            summary = _extract_summary(pr_title, sections)
            migration_text = _extract_migration_text(sections)
            author_obj = pr.get("author")
            pr_author = author_obj.get("login") if isinstance(author_obj, dict) else None
            if pr_author and exclude_bots and pr_author.lower() in bot_set:
                pr_author_display = None
            else:
                pr_author_display = pr_author
                if pr_author:
                    contributors.add(pr_author)

            pr_url = pr.get("url") or (
                f"https://github.com/{github_repo}/pull/{pr_num}" if github_repo else f"#{pr_num}"
            )
            source_kind = _source_kind(commit, pr)

            gh_remote = _empty_remote()
            gh_remote.update(
                {
                    "username": pr_author_display,
                    "pr_author": pr_author_display,
                    "pr_title": pr_title,
                    "pr_number": pr_num,
                    "pr_numbers": [pr_num],
                    "pr_labels": labels,
                }
            )
            entry = {
                "id": commit["id"],
                "message": summary,
                "body": pr_body or None,
                "footers": [],
                "group": group,
                "breaking_description": breaking_text or None,
                "breaking": is_breaking,
                "scope": None,
                "links": [],
                "author": {
                    "name": commit["author_name"],
                    "email": commit["author_email"],
                    "timestamp": commit["author_ts"],
                },
                "committer": {
                    "name": commit["committer_name"],
                    "email": commit["committer_email"],
                    "timestamp": commit["committer_ts"],
                },
                "conventional": False,
                "merge_commit": commit["merge_commit"],
                "extra": {
                    "pr_summary": summary,
                    "pr_url": pr_url,
                    "source_kind": source_kind,
                    "breaking_notes": breaking_text or None,
                    "migration_notes": migration_text or None,
                },
                "github": gh_remote,
                "gitlab": _empty_remote(),
                "gitea": _empty_remote(),
                "bitbucket": _empty_remote(),
                "azure_devops": _empty_remote(),
            }
            entries.append(entry)
        else:
            short = commit["id"][:7]
            direct_commits.append(short)
            if not offline_fallback:
                warnings.append(f"Direct commit {short} has no associated PR; placed in 'Other Changes'.")
            prefix, bang_breaking, clean_subj = _strip_conventional_prefix(subject)
            breaking_text = _extract_breaking_text(commit["body"], _extract_sections(commit["body"]))
            is_breaking = bang_breaking or bool(breaking_text)
            group = "Breaking Changes" if is_breaking else "Other Changes"
            entry = {
                "id": commit["id"],
                "message": clean_subj or subject,
                "body": commit["body"] or None,
                "footers": [],
                "group": group,
                "breaking_description": breaking_text or None,
                "breaking": is_breaking,
                "scope": None,
                "links": [],
                "author": {
                    "name": commit["author_name"],
                    "email": commit["author_email"],
                    "timestamp": commit["author_ts"],
                },
                "committer": {
                    "name": commit["committer_name"],
                    "email": commit["committer_email"],
                    "timestamp": commit["committer_ts"],
                },
                "conventional": False,
                "merge_commit": commit["merge_commit"],
                "extra": {
                    "pr_summary": clean_subj or subject,
                    "pr_url": None,
                    "source_kind": "direct",
                    "breaking_notes": breaking_text or None,
                    "migration_notes": None,
                },
                "github": _empty_remote(),
                "gitlab": _empty_remote(),
                "gitea": _empty_remote(),
                "bitbucket": _empty_remote(),
                "azure_devops": _empty_remote(),
            }
            entries.append(entry)

    if offline_fallback:
        warnings.append("Offline fallback mode enabled; PR metadata was not fetched from GitHub.")

    ts = timestamp if timestamp is not None else int(dt.datetime.now(dt.timezone.utc).timestamp())
    tag_version = version if version.startswith("v") else f"v{version}"
    commit_id = commits[-1]["id"] if commits else None
    release_obj = {
        "version": tag_version,
        "message": None,
        "commits": entries,
        "commit_id": commit_id,
        "timestamp": ts,
        "previous": None,
        "repository": github_repo,
        "commit_range": None,
        "submodule_commits": {},
        "extra": {
            "offline_fallback": offline_fallback,
        },
        "bump_type": None,
        "github": {
            "contributors": [
                {
                    "username": login,
                    "pr_title": None,
                    "pr_number": None,
                    "pr_labels": [],
                    "is_first_time": False,
                }
                for login in sorted(contributors)
            ]
        },
        "gitlab": {"contributors": []},
        "gitea": {"contributors": []},
        "bitbucket": {"contributors": []},
        "azure_devops": {"contributors": []},
    }
    diagnostics = {
        "version": tag_version,
        "entry_count": len(entries),
        "skipped_release_commits": skipped_release_commits,
        "skipped_prs": skipped_prs,
        "deduped_commits": deduped_commits,
        "direct_commits": direct_commits,
        "unlabeled_prs": unlabeled_prs,
        "offline_fallback": offline_fallback,
        "warnings": warnings,
    }
    return [release_obj], diagnostics


def render_with_git_cliff(context_data: list[dict[str, Any]], cliff_config: Path) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tmp:
        json.dump(context_data, tmp)
        tmp_path = Path(tmp.name)
    try:
        res = subprocess.run(
            ["git-cliff", "--config", str(cliff_config), "--from-context", str(tmp_path)],
            text=True,
            capture_output=True,
            check=False,
        )
        if res.returncode != 0:
            raise ChangelogError(f"git-cliff failed: {res.stderr.strip()}")
        return res.stdout.strip() + "\n"
    finally:
        tmp_path.unlink(missing_ok=True)


def generate_release_section(
    *,
    repo: Path,
    version: str,
    cliff_config: Path,
    from_ref: str | None = None,
    to_ref: str = "HEAD",
    github_repo: str | None = None,
    pr_fixture: Path | None = None,
    offline_fallback: bool = False,
    strict: bool = False,
    timestamp: int | None = None,
    label_map: dict[str, str] | None = None,
    breaking_labels: list[str] | tuple[str, ...] = DEFAULT_BREAKING_LABELS,
    skip_labels: list[str] | tuple[str, ...] = DEFAULT_SKIP_LABELS,
    release_commit_re: str = DEFAULT_RELEASE_COMMIT_RE,
    token: str | None = None,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    if strict and offline_fallback:
        raise ChangelogError("--offline-fallback is forbidden when --strict is enabled.")
    base_ref = from_ref if from_ref is not None else find_previous_tag(repo, to_ref)
    commits = list_first_parent_commits(repo, base_ref, to_ref)
    resolved_repo = github_repo or detect_github_repo(repo)
    used_offline = False

    if pr_fixture is not None:
        pr_map = load_pr_fixture(pr_fixture)
    elif offline_fallback:
        pr_map = {}
        used_offline = True
    else:
        if not resolved_repo:
            raise ChangelogError("Could not detect GitHub repository from origin remote; pass --github-repo.")
        auth_token = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
        pr_map = fetch_github_prs_for_commits(resolved_repo, [c["id"] for c in commits], auth_token)

    context_data, diagnostics = build_context(
        commits=commits,
        pr_map=pr_map,
        version=version,
        timestamp=timestamp,
        github_repo=resolved_repo,
        label_map=label_map,
        breaking_labels=breaking_labels,
        skip_labels=skip_labels,
        release_commit_re=release_commit_re,
        offline_fallback=used_offline,
    )
    diagnostics["from_ref"] = base_ref
    diagnostics["to_ref"] = to_ref
    rendered = render_with_git_cliff(context_data, cliff_config)
    return rendered, context_data, diagnostics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect PR metadata and emit git-cliff context or Markdown.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--version", required=True)
    parser.add_argument("--from", dest="from_ref", default=None)
    parser.add_argument("--to", dest="to_ref", default="HEAD")
    parser.add_argument("--github-repo", default=None)
    parser.add_argument("--pr-fixture", type=Path, default=None)
    parser.add_argument("--cliff-config", type=Path, default=Path("configs/cliff.toml"))
    parser.add_argument("--offline-fallback", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--timestamp", type=int, default=None)
    parser.add_argument("--context-out", type=Path, default=None)
    parser.add_argument("--diagnostics-out", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        rendered, context_data, diagnostics = generate_release_section(
            repo=args.repo,
            version=args.version,
            cliff_config=args.cliff_config,
            from_ref=args.from_ref,
            to_ref=args.to_ref,
            github_repo=args.github_repo,
            pr_fixture=args.pr_fixture,
            offline_fallback=args.offline_fallback,
            strict=args.strict,
            timestamp=args.timestamp,
        )
    except ChangelogError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.context_out:
        args.context_out.write_text(json.dumps(context_data, indent=2) + "\n", encoding="utf-8")
    if args.diagnostics_out:
        args.diagnostics_out.write_text(json.dumps(diagnostics, indent=2) + "\n", encoding="utf-8")
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
