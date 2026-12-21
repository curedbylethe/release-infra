#!/usr/bin/env python3
"""Unit and real git-cliff integration tests for the PR-derived changelog engine."""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from release_infra import changelog_splice, extract_notes, pr_context  # noqa: E402

CLIFF_CONFIG = ROOT / "configs" / "cliff.toml"


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=True,
        env={
            "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_AUTHOR_DATE": "2026-12-01T12:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-01T12:00:00Z",
        },
    )
    return res.stdout.strip()


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "remote", "add", "origin", "https://github.com/example/demo.git")
    (path / "README.md").write_text("# demo\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "chore: initial commit")
    _git(path, "tag", "-a", "v0.1.0", "-m", "v0.1.0")


class TestChangelogEngine(unittest.TestCase):
    def test_merge_strategies_labels_body_and_real_git_cliff(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_repo(repo)

            # 1. Squash merge commit
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(repo, "commit", "-m", "feat: add widget export (#10)")
            squash_sha = _git(repo, "rev-parse", "HEAD")

            # 2. Merge commit with branch noise commits (excluded by --first-parent)
            _git(repo, "checkout", "-b", "feat/noise")
            (repo / "b1.txt").write_text("1\n", encoding="utf-8")
            _git(repo, "add", "b1.txt")
            _git(repo, "commit", "-m", "wip: intermediate commit 1")
            (repo / "b2.txt").write_text("2\n", encoding="utf-8")
            _git(repo, "add", "b2.txt")
            _git(repo, "commit", "-m", "fixup: intermediate commit 2")
            _git(repo, "checkout", "main")
            _git(repo, "merge", "--no-ff", "feat/noise", "-m", "Merge pull request #11 from example/feat-noise")
            merge_sha = _git(repo, "rev-parse", "HEAD")

            # 3. Rebase-and-merge (two commits associated with PR #12 -> dedup to 1)
            (repo / "c1.txt").write_text("1\n", encoding="utf-8")
            _git(repo, "add", "c1.txt")
            _git(repo, "commit", "-m", "part 1")
            rebase_sha_1 = _git(repo, "rev-parse", "HEAD")
            (repo / "c2.txt").write_text("2\n", encoding="utf-8")
            _git(repo, "add", "c2.txt")
            _git(repo, "commit", "--author=dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>", "-m", "part 2")
            rebase_sha_2 = _git(repo, "rev-parse", "HEAD")

            # 4. Release commit (skipped)
            (repo / "VERSION").write_text("0.1.1\n", encoding="utf-8")
            _git(repo, "add", "VERSION")
            _git(repo, "commit", "-m", "chore(release): v0.1.1")

            # 5. Direct commit without PR (kept in Other Changes, never dropped)
            (repo / "hotfix.txt").write_text("h\n", encoding="utf-8")
            _git(repo, "add", "hotfix.txt")
            _git(repo, "commit", "-m", "fix: direct emergency tweak")
            direct_sha = _git(repo, "rev-parse", "HEAD")

            # 6. Excluded PR via label
            (repo / "ci.txt").write_text("ci\n", encoding="utf-8")
            _git(repo, "add", "ci.txt")
            _git(repo, "commit", "-m", "chore: tidy workflow (#13)")
            skip_sha = _git(repo, "rev-parse", "HEAD")

            # 7. Unlabeled PR (kept + warning)
            (repo / "u.txt").write_text("u\n", encoding="utf-8")
            _git(repo, "add", "u.txt")
            _git(repo, "commit", "-m", "Add mystery command (#14)")
            unlabeled_sha = _git(repo, "rev-parse", "HEAD")

            fixture = repo / "pr-fixture.json"
            fixture.write_text(
                json.dumps(
                    {
                        "commits": {
                            squash_sha: {
                                "number": 10,
                                "title": "feat: add widget export",
                                "body": (
                                    "<!-- comment ignored -->\n"
                                    "## Release notes\n"
                                    "Export widgets as portable JSON bundles.\n\n"
                                    "## Migration\n"
                                    "Run `demo export --format=json` instead of `--json`.\n"
                                ),
                                "url": "https://github.com/example/demo/pull/10",
                                "merged": True,
                                "mergeCommit": {"oid": squash_sha},
                                "author": {"login": "alice"},
                                "labels": [{"name": "kind:feature"}],
                            },
                            merge_sha: {
                                "number": 11,
                                "title": "Change default timeout",
                                "body": "## Breaking changes\nDefault timeout dropped from 30s to 10s.\n",
                                "url": "https://github.com/example/demo/pull/11",
                                "merged": True,
                                "mergeCommit": {"oid": merge_sha},
                                "author": {"login": "bob"},
                                "labels": [{"name": "breaking-change"}],
                            },
                            rebase_sha_1: {
                                "number": 12,
                                "title": "Fix crash on empty input",
                                "body": "",
                                "url": "https://github.com/example/demo/pull/12",
                                "merged": True,
                                "mergeCommit": {"oid": rebase_sha_2},
                                "author": {"login": "dependabot[bot]"},
                                "labels": [{"name": "bug"}],
                            },
                            rebase_sha_2: {
                                "number": 12,
                                "title": "Fix crash on empty input",
                                "body": "",
                                "url": "https://github.com/example/demo/pull/12",
                                "merged": True,
                                "mergeCommit": {"oid": rebase_sha_2},
                                "author": {"login": "dependabot[bot]"},
                                "labels": [{"name": "bug"}],
                            },
                            skip_sha: {
                                "number": 13,
                                "title": "chore: tidy workflow",
                                "body": "",
                                "url": "https://github.com/example/demo/pull/13",
                                "merged": True,
                                "mergeCommit": {"oid": skip_sha},
                                "author": {"login": "carol"},
                                "labels": [{"name": "changelog:skip"}],
                            },
                            unlabeled_sha: {
                                "number": 14,
                                "title": "Add mystery command",
                                "body": "## Release notes\n_None_\n",
                                "url": "https://github.com/example/demo/pull/14",
                                "merged": True,
                                "mergeCommit": {"oid": unlabeled_sha},
                                "author": {"login": "dave"},
                                "labels": [],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )

            rendered, ctx, diag = pr_context.generate_release_section(
                repo=repo,
                version="0.2.0",
                cliff_config=CLIFF_CONFIG,
                pr_fixture=fixture,
                timestamp=1796126400,
            )

            self.assertEqual(diag["skipped_release_commits"], 1)
            self.assertEqual(diag["deduped_commits"], 1)
            self.assertEqual(diag["skipped_prs"], [13])
            self.assertEqual(diag["direct_commits"], [direct_sha[:7]])
            self.assertEqual(diag["unlabeled_prs"], [14])
            self.assertEqual(len(ctx[0]["commits"]), 5)

            self.assertIn("## [0.2.0] - 2026-12-01", rendered)
            self.assertIn("### Breaking Changes", rendered)
            self.assertIn("Default timeout dropped from 30s to 10s.", rendered)
            self.assertIn("### Added", rendered)
            self.assertIn("Export widgets as portable JSON bundles. ([#10](https://github.com/example/demo/pull/10)) by @alice", rendered)
            self.assertIn("**Migration:** Run `demo export --format=json` instead of `--json`.", rendered)
            self.assertIn("### Fixed", rendered)
            self.assertEqual(rendered.count("#12"), 1)
            self.assertNotIn("dependabot[bot]", rendered)
            self.assertIn("Fix crash on empty input ([#12](https://github.com/example/demo/pull/12))\n", rendered)
            self.assertNotIn("wip: intermediate", rendered)
            self.assertNotIn("tidy workflow", rendered)
            self.assertIn("### Other Changes", rendered)
            self.assertIn("Add mystery command", rendered)
            self.assertIn(direct_sha[:7], rendered)
            self.assertNotIn("_None_", rendered)
            self.assertLess(rendered.index("### Breaking Changes"), rendered.index("### Added"))
            self.assertLess(rendered.index("### Added"), rendered.index("### Fixed"))
            self.assertLess(rendered.index("### Fixed"), rendered.index("### Other Changes"))

    def test_skip_and_breaking_conflict_fails_loudly(self) -> None:
        commits = [
            {
                "id": "a" * 40,
                "parents": ["b" * 40],
                "merge_commit": False,
                "author_name": "Dev",
                "author_email": "dev@example.com",
                "author_ts": 1700000000,
                "committer_name": "Dev",
                "committer_email": "dev@example.com",
                "committer_ts": 1700000000,
                "subject": "feat!: remove old flag (#99)",
                "body": "",
            }
        ]
        pr_map = {
            "a" * 40: [
                {
                    "number": 99,
                    "title": "feat!: remove old flag",
                    "body": "",
                    "url": "https://github.com/example/demo/pull/99",
                    "merged": True,
                    "author": {"login": "dev"},
                    "labels": ["changelog:skip"],
                }
            ]
        }
        with self.assertRaises(pr_context.ChangelogError):
            pr_context.build_context(commits=commits, pr_map=pr_map, version="1.0.0")

        pr = pr_map["a" * 40][0]
        pr["title"] = "Remove old flag"
        pr["labels"].append("Incompatible")
        with self.assertRaisesRegex(pr_context.ChangelogError, "both changelog exclusion and breaking"):
            pr_context.build_context(
                commits=commits, pr_map=pr_map, version="1.0.0",
                label_map={"incompatible": "Breaking Changes"},
            )

        pr["body"] = "~~~text\nBREAKING CHANGE: sample only\n~~~\n"
        entries, _ = pr_context.build_context(commits=commits, pr_map=pr_map, version="1.0.0")
        self.assertEqual(entries[0]["commits"], [])
        pr["body"] += "BREAKING CHANGE: remove old flag\n"
        with self.assertRaisesRegex(pr_context.ChangelogError, "both changelog exclusion and breaking"):
            pr_context.build_context(commits=commits, pr_map=pr_map, version="1.0.0")

    def test_graphql_requires_commit_and_pr_nodes(self) -> None:
        sha = "a" * 40
        with patch.object(pr_context.urllib.request, "urlopen") as urlopen:
            response = urlopen.return_value.__enter__.return_value
            for node in (None, {}, {"associatedPullRequests": {}}, {"associatedPullRequests": {"nodes": {}}}):
                with self.subTest(node=node):
                    response.read.return_value = json.dumps({"data": {"repository": {"c0": node}}}).encode()
                    with self.assertRaises(pr_context.ChangelogError):
                        pr_context.fetch_github_prs_for_commits("example/demo", [sha], token="test")

            node = {"associatedPullRequests": {"nodes": []}}
            response.read.return_value = json.dumps({"data": {"repository": {"c0": node}}}).encode()
            self.assertEqual(pr_context.fetch_github_prs_for_commits("example/demo", [sha], token="test"), {sha: []})

    def test_api_failure_fails_closed_and_offline_fallback_warns(self) -> None:
        class FailHandler(http.server.BaseHTTPRequestHandler):
            status_code = 500

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                body = b'{"message":"boom"}'
                self.send_response(self.status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        for code in (401, 403, 429, 500):
            FailHandler.status_code = code
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FailHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/graphql"
                with self.assertRaisesRegex(pr_context.ChangelogError, f"HTTP {code}"):
                    pr_context.fetch_github_prs_for_commits(
                        "example/demo",
                        ["a" * 40],
                        token="fake-token",
                        api_url=url,
                        max_retries=1,
                    )
            finally:
                server.shutdown()
                server.server_close()

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _init_repo(repo)
            (repo / "x.txt").write_text("x\n", encoding="utf-8")
            _git(repo, "add", "x.txt")
            _git(repo, "commit", "-m", "feat: offline item")

            with self.assertRaises(pr_context.ChangelogError):
                pr_context.generate_release_section(
                    repo=repo,
                    version="0.1.1",
                    cliff_config=CLIFF_CONFIG,
                    offline_fallback=True,
                    strict=True,
                )

            with self.assertRaises(pr_context.ChangelogError):
                pr_context.generate_release_section(
                    repo=repo,
                    version="0.1.1",
                    cliff_config=CLIFF_CONFIG,
                    token="",
                )

            rendered, _, diag = pr_context.generate_release_section(
                repo=repo,
                version="0.1.1",
                cliff_config=CLIFF_CONFIG,
                offline_fallback=True,
                timestamp=1796126400,
            )
            self.assertTrue(diag["offline_fallback"])
            self.assertIn("offline fallback mode", rendered.lower())

    def test_splice_preserves_history_across_all_four_formats(self) -> None:
        section = "## [0.8.0] - 2026-12-21\n\n### Added\n\n- Added feature X ([#1](https://github.com/o/r/pull/1)) by @alice\n"

        # 1. Keep a Changelog with [Unreleased] (Engentic style)
        engentic = "# Changelog\n\n## [Unreleased]\n\n## [0.7.0] - 2026-12-21\n\n### Added\n\n- Old entry byte-exact.\n"
        out = changelog_splice.splice_changelog(engentic, section, "0.8.0")
        self.assertTrue(out.endswith("## [0.7.0] - 2026-12-21\n\n### Added\n\n- Old entry byte-exact.\n"))
        self.assertLess(out.index("## [Unreleased]"), out.index("## [0.8.0]"))
        self.assertLess(out.index("## [0.8.0]"), out.index("## [0.7.0]"))

        # 2. Keep a Changelog without [Unreleased] (Televim style)
        televim = "# Changelog\n\nIntro line.\n\n## [0.17.0] - 2026-11-22\n\n### Added\n\n- Televim history.\n"
        out = changelog_splice.splice_changelog(televim, section, "0.8.0")
        self.assertTrue(out.startswith("# Changelog\n\nIntro line.\n\n## [0.8.0]"))
        self.assertTrue(out.endswith("## [0.17.0] - 2026-11-22\n\n### Added\n\n- Televim history.\n"))

        # 3. Unbracketed headings (Hypomnema style)
        hypomnema = "# Changelog\n\n## 0.2.0 - 2026-12-20\n\n- Keep archives.\n\n## 0.1.0\n\n- Initial.\n"
        out = changelog_splice.splice_changelog(hypomnema, section, "0.8.0")
        self.assertTrue(out.endswith("## 0.2.0 - 2026-12-20\n\n- Keep archives.\n\n## 0.1.0\n\n- Initial.\n"))

        # 4. Greenfield empty file
        out = changelog_splice.splice_changelog("", section, "0.8.0")
        self.assertIn("## [Unreleased]", out)
        self.assertIn("## [0.8.0] - 2026-12-21", out)

        # Duplicate version refused
        with self.assertRaises(changelog_splice.SpliceError):
            changelog_splice.splice_changelog(engentic, section, "0.7.0")

        # Manual [Unreleased] guard
        with_notes = "# Changelog\n\n## [Unreleased]\n\n- Manual note.\n\n## [0.7.0] - 2026-12-21\n\n- Old.\n"
        with self.assertRaises(changelog_splice.SpliceError):
            changelog_splice.splice_changelog(with_notes, section, "0.8.0")
        kept = changelog_splice.splice_changelog(with_notes, section, "0.8.0", unreleased_policy="keep")
        self.assertLess(kept.index("- Manual note."), kept.index("## [0.8.0]"))
        absorbed = changelog_splice.splice_changelog(with_notes, section, "0.8.0", unreleased_policy="absorb")
        self.assertLess(absorbed.index("## [0.8.0]"), absorbed.index("- Manual note."))
        self.assertLess(absorbed.index("- Manual note."), absorbed.index("## [0.7.0]"))

    def test_fenced_example_is_not_a_skip_directive(self) -> None:
        block = "````markdown\n```\n````text\nChangelog: none\n<!-- changelog:skip -->\n````\n"
        self.assertFalse(pr_context._detect_skip([], block, set()))
        self.assertTrue(pr_context._detect_skip([], block + "Changelog: none\n", set()))

    def test_splice_cli_preserves_crlf_history(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            changelog = Path(td) / "CHANGELOG.md"
            section = Path(td) / "section.md"
            changelog.write_bytes(b"# Changelog\r\n\r\n## [Unreleased]\r\n\r\n## [1.0.0]\r\n\r\n- old  \r\n")
            section.write_bytes(b"## [1.1.0]\n\n- new\n")
            self.assertEqual(changelog_splice.main([str(changelog), str(section), "--version", "1.1.0"]), 0)
            self.assertIn(b"## [1.0.0]\r\n\r\n- old  \r\n", changelog.read_bytes())
            self.assertIn(b"## [1.1.0]\r\n\r\n- new\r\n", changelog.read_bytes())

    def test_splice_uses_only_headings_outside_fences(self) -> None:
        for newline in ("\n", "\r\n"):
            for unreleased, example_version in ((True, "0.1.0"), (False, "1.0.0")):
                with self.subTest(newline=newline, unreleased=unreleased):
                    prefix = ["# Changelog", ""]
                    if unreleased:
                        prefix.extend(["## [Unreleased]", ""])
                    prefix.extend(["~~~~markdown", f"## [{example_version}]", "~~~~", "", ""])
                    head = newline.join(prefix)
                    history = newline.join(("## [0.9.0]", "", "- Old  ", ""))
                    section = "## [1.0.0]\n\n- Release"
                    result = changelog_splice.splice_changelog(
                        head + history, section, "1.0.0", unreleased_policy="keep",
                    )
                    self.assertTrue(result.startswith(head + "## [1.0.0]" + newline))
                    self.assertTrue(result.endswith(history))
                    self.assertEqual(extract_notes.extract_release_notes(result, "1.0.0"), "- Release\n")
                    with self.assertRaisesRegex(changelog_splice.SpliceError, "already exists"):
                        changelog_splice.splice_changelog(result, section, "1.0.0")

    def test_keep_unreleased_without_final_newline(self) -> None:
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=newline):
                original = newline.join(("## [Unreleased]", "", "- Manual"))
                result = changelog_splice.splice_changelog(
                    original, "## [1.0.0]\n\n- Release", "1.0.0", unreleased_policy="keep",
                )
                self.assertTrue(result.startswith(original + newline * 2 + "## [1.0.0]"))
                self.assertEqual(extract_notes.extract_release_notes(result, "1.0.0"), "- Release\n")

    def test_extract_notes_ignores_fenced_version_headings(self) -> None:
        example = "````markdown\n```\n## [0.1.0]\n[example]: https://example.com\n````\n"
        changelog = "## [1.0.0]\n" + example + "- Final bullet\n## [0.9.0]\n- Old\n"
        self.assertEqual(extract_notes.extract_release_notes(changelog, "1.0.0"), example + "- Final bullet\n")
        with self.assertRaises(extract_notes.ExtractError):
            extract_notes.extract_release_notes(changelog, "0.1.0")

    def test_undated_release_note_keeps_first_line(self) -> None:
        for heading in ("## [1.2.3]", "## 1.2.3"):
            with self.subTest(heading=heading):
                self.assertEqual(
                    extract_notes.extract_release_notes(heading + "\n- first\n- second\n", "1.2.3"),
                    "- first\n- second\n",
                )

    def test_category_mapping_is_validated_and_uses_group_precedence(self) -> None:
        with self.assertRaisesRegex(pr_context.ChangelogError, "Fixes"):
            pr_context.build_context(commits=[], pr_map={}, version="1.2.3", label_map={"bug": "Fixes"})
        self.assertEqual(
            pr_context._pick_group(["bug", "security"], False, None, pr_context.DEFAULT_LABEL_MAP),
            ("Security", False),
        )

    def test_extract_notes_round_trip_and_links(self) -> None:
        changelog = (
            "# Changelog\n\n"
            "## [Unreleased]\n\n"
            "## [1.2.0] - 2026-12-21\n\n"
            "### Added\n\n"
            "- New mode see [guide][my-guide].\n\n"
            "## 1.1.0 - 2026-12-01\n\n"
            "- Previous unbracketed entry.\n\n"
            "[my-guide]: https://example.com/guide\n"
            "[unused]: https://example.com/unused\n"
        )
        notes = extract_notes.extract_release_notes(changelog, "v1.2.0")
        self.assertIn("- New mode see [guide][my-guide].", notes)
        self.assertIn("[my-guide]: https://example.com/guide", notes)
        self.assertNotIn("[unused]:", notes)
        self.assertNotIn("Previous unbracketed entry", notes)

        prev = extract_notes.extract_release_notes(changelog, "1.1.0")
        self.assertEqual(prev.strip(), "- Previous unbracketed entry.")

        with self.assertRaises(extract_notes.ExtractError):
            extract_notes.extract_release_notes(changelog, "9.9.9")

        empty_cl = "## [1.0.0] - 2026-12-01\n\n## [0.9.0] - 2026-11-01\n\n- ok\n"
        with self.assertRaises(extract_notes.ExtractError):
            extract_notes.extract_release_notes(empty_cl, "1.0.0")

    def test_fenced_code_hash_does_not_truncate_release_notes(self) -> None:
        body = "## Release notes\nRun check:\n```sh\n# comment inside code\ndemo check\n```\n"
        sections = pr_context._extract_sections(body)
        self.assertIn("release notes", sections)
        self.assertIn("# comment inside code", sections["release notes"])
        self.assertNotIn("comment inside code", sections)


if __name__ == "__main__":
    unittest.main()
