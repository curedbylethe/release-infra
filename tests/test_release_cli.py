#!/usr/bin/env python3
"""Integration tests for explicit release CLI, version files, release-it, and git-cliff."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from release_infra import cli, version_files  # noqa: E402

BIN_RELEASE = ROOT / "bin" / "release"
BIN_PREVIEW = ROOT / "bin" / "release-preview"


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_AUTHOR_DATE": "2026-12-01T12:00:00Z",
            "GIT_COMMITTER_DATE": "2026-12-01T12:00:00Z",
        }
    )
    res = subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, check=True, env=env)
    return res.stdout.strip()


def _make_repo_with_origin(tmp: Path) -> tuple[Path, Path, Path]:
    origin = tmp / "origin.git"
    repo = tmp / "repo"
    origin.mkdir()
    repo.mkdir()
    _git(origin, "init", "--bare", "-b", "main")
    _git(repo, "init", "-b", "main")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
    (repo / "package.json").write_text('{\n  "name": "demo",\n  "version": "0.1.0"\n}\n', encoding="utf-8")
    (repo / "Cargo.toml").write_text('[package]\nname = "demo"\nversion = "0.1.0"\n', encoding="utf-8")
    (repo / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        '    <key>CFBundleShortVersionString</key>\n'
        '    <string>0.1.0</string>\n'
        '</dict></plist>\n',
        encoding="utf-8",
    )
    (repo / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n\n## [0.1.0] - 2026-11-01\n\n- Initial release.\n",
        encoding="utf-8",
    )
    (repo / ".release-infra.json").write_text(
        json.dumps(
            {
                "default_branch": "main",
                "mode": "direct",
                "changelog": "CHANGELOG.md",
                "tag_prefix": "v",
                "version_files": [
                    {"path": "VERSION", "type": "plain"},
                    {"path": "package.json", "type": "json", "key": "version"},
                    {"path": "Cargo.toml", "type": "toml", "section": "package", "key": "version"},
                    {"path": "Info.plist", "type": "plist", "key": "CFBundleShortVersionString"},
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: initial release")
    _git(repo, "tag", "-a", "v0.1.0", "-m", "Release v0.1.0")
    _git(repo, "push", "-u", "origin", "main", "v0.1.0")

    # Add a feat! commit; explicit patch release MUST still produce 0.1.1!
    (repo / "feature.txt").write_text("breaking-looking feature\n", encoding="utf-8")
    _git(repo, "add", "feature.txt")
    _git(repo, "commit", "-m", "feat!: big breaking change (#7)")
    _git(repo, "push", "origin", "main")
    sha = _git(repo, "rev-parse", "HEAD")

    fixture = tmp / "prs.json"
    fixture.write_text(
        json.dumps(
            {
                "commits": {
                    sha: {
                        "number": 7,
                        "title": "feat!: big breaking change",
                        "body": "## Release notes\nUpdated command output.\n",
                        "url": "https://github.com/example/demo/pull/7",
                        "merged": True,
                        "mergeCommit": {"oid": sha},
                        "author": {"login": "alice"},
                        "labels": [{"name": "enhancement"}],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return repo, origin, fixture


class TestReleaseCLI(unittest.TestCase):
    def test_version_resolution_ignores_commit_types(self) -> None:
        self.assertEqual(cli.resolve_next_version("1.2.3", "patch"), "1.2.4")
        self.assertEqual(cli.resolve_next_version("1.2.3", "minor"), "1.3.0")
        self.assertEqual(cli.resolve_next_version("1.2.3", "major"), "2.0.0")
        self.assertEqual(cli.resolve_next_version("1.2.3", "1.5.0"), "1.5.0")
        self.assertEqual(cli.resolve_next_version("1.2.3", "2.0.0-rc.1"), "2.0.0-rc.1")
        with self.assertRaises(cli.ReleaseCLIError):
            cli.resolve_next_version("1.2.3", "not-a-version")
        with self.assertRaises(cli.ReleaseCLIError):
            cli.resolve_next_version("1.2.3", "2.0.0+build.2")

    def test_preview_and_dry_run_do_not_mutate_repo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, _, fixture = _make_repo_with_origin(Path(td))
            before_head = _git(repo, "rev-parse", "HEAD")
            before_tags = _git(repo, "tag", "--list")

            res = subprocess.run(
                [str(BIN_PREVIEW), "patch", "--repo", str(repo), "--pr-fixture", str(fixture), "--timestamp", "1796126400"],
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertIn("## [0.1.1] - 2026-12-01", res.stdout)
            self.assertIn("Updated command output.", res.stdout)

            dry = subprocess.run(
                [
                    str(BIN_RELEASE),
                    "patch",
                    "--repo",
                    str(repo),
                    "--pr-fixture",
                    str(fixture),
                    "--dry-run",
                    "--timestamp",
                    "1796126400",
                ],
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertIn("[dry-run] current=0.1.0 next=0.1.1 tag=v0.1.1", dry.stdout)
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), before_head)
            self.assertEqual(_git(repo, "tag", "--list"), before_tags)
            self.assertEqual(_git(repo, "status", "--porcelain"), "")

    def test_default_dry_run_rejects_missing_remote_tag_without_fetching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, origin, fixture = _make_repo_with_origin(Path(td))
            _git(origin, "tag", "v0.1.5", "main")
            before_refs = _git(repo, "show-ref")
            dry = subprocess.run(
                [str(BIN_RELEASE), "patch", "--repo", str(repo), "--pr-fixture", str(fixture), "--dry-run"],
                text=True, capture_output=True,
            )
            self.assertEqual(_git(repo, "show-ref"), before_refs)
            self.assertNotEqual(dry.returncode, 0)
            self.assertIn("fetch", dry.stderr.lower())

    def test_post_merge_tag_targets_merge_commit_and_checks_retries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, origin, _ = _make_repo_with_origin(root)
            merge_sha = _git(repo, "rev-parse", "HEAD")
            _git(repo, "commit", "--allow-empty", "-m", "unrelated later commit")
            _git(repo, "push", "origin", "main")
            later_sha = _git(repo, "rev-parse", "HEAD")
            workflow = ROOT / ".github/workflows/reusable-tag-release.yml"
            script = textwrap.dedent(workflow.read_text().split("        run: |\n", 1)[1])
            env = dict(os.environ, TAG="v0.1.1", DEFAULT_BRANCH="main", RELEASE_COMMIT=merge_sha,
                       GITHUB_OUTPUT=str(root / "output"))

            def run_tag_step(**overrides):
                return subprocess.run(
                    ["bash", "-c", "python3() { :; }\n" + script],
                    cwd=root, env={**env, **overrides}, text=True, capture_output=True,
                )

            missing_token = run_tag_step(REQUIRE_RELEASE_TOKEN="true", RELEASE_TOKEN="")
            self.assertNotEqual(missing_token.returncode, 0)
            self.assertIn("RELEASE_TOKEN is required", missing_token.stderr)
            first = run_tag_step()
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(_git(origin, "rev-parse", "v0.1.1^{commit}"), merge_sha)
            retry = run_tag_step()
            self.assertEqual(retry.returncode, 0, retry.stderr)
            wrong = run_tag_step(RELEASE_COMMIT=later_sha)
            self.assertNotEqual(wrong.returncode, 0)
            _git(repo, "checkout", "--detach")
            _git(repo, "commit", "--allow-empty", "-m", "off main")
            off_main = run_tag_step(TAG="v0.1.2", RELEASE_COMMIT=_git(repo, "rev-parse", "HEAD"))
            self.assertNotEqual(off_main.returncode, 0)
            self.assertEqual(_git(origin, "tag", "--list", "v0.1.2"), "")

    def test_direct_push_rejection_leaves_remote_tag_absent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, origin, fixture = _make_repo_with_origin(Path(td))
            other = Path(td) / "other"
            _git(repo, "clone", str(origin), str(other))
            _git(other, "commit", "--allow-empty", "-m", "concurrent update")
            _git(other, "push", "origin", "main")
            result = subprocess.run(
                [str(BIN_RELEASE), "patch", "--repo", str(repo), "--pr-fixture", str(fixture), "--no-fetch"],
                text=True, capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(_git(repo, "tag", "--list", "v0.1.1"), "v0.1.1")
            self.assertEqual(_git(origin, "tag", "--list", "v0.1.1"), "")

    def test_direct_mode_runs_real_release_it_and_updates_all_version_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, origin, fixture = _make_repo_with_origin(Path(td))
            env = os.environ.copy()
            env["RELEASE_INFRA_NO_VERIFY"] = "1"
            res = subprocess.run(
                [
                    str(BIN_RELEASE),
                    "patch",
                    "--repo",
                    str(repo),
                    "--mode",
                    "direct",
                    "--pr-fixture",
                    str(fixture),
                    "--no-fetch",
                    "--timestamp",
                    "1796126400",
                ],
                text=True,
                capture_output=True,
                check=False,
                env=env,
            )
            self.assertEqual(res.returncode, 0, msg=f"stdout={res.stdout}\nstderr={res.stderr}")
            # Explicit patch stayed 0.1.1 despite feat! commit.
            self.assertEqual((repo / "VERSION").read_text(encoding="utf-8").strip(), "0.1.1")
            self.assertEqual(json.loads((repo / "package.json").read_text(encoding="utf-8"))["version"], "0.1.1")
            self.assertIn('version = "0.1.1"', (repo / "Cargo.toml").read_text(encoding="utf-8"))
            self.assertIn("<string>0.1.1</string>", (repo / "Info.plist").read_text(encoding="utf-8"))
            cl = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
            self.assertIn("## [0.1.1] - 2026-12-01", cl)
            self.assertIn("- Initial release.", cl)
            self.assertIn("v0.1.1", _git(origin, "tag", "--list"))
            self.assertEqual(_git(repo, "rev-parse", "HEAD"), _git(origin, "rev-parse", "main"))

            # Duplicate tag rejected
            dup = subprocess.run(
                [str(BIN_RELEASE), "0.1.1", "--repo", str(repo), "--pr-fixture", str(fixture), "--no-fetch"],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(dup.returncode, 0)
            self.assertIn("already exists", dup.stderr)

    def test_pr_mode_creates_branch_without_tagging_or_moving_main(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, origin, fixture = _make_repo_with_origin(Path(td))
            main_before = _git(repo, "rev-parse", "main")
            res = subprocess.run(
                [
                    str(BIN_RELEASE),
                    "minor",
                    "--repo",
                    str(repo),
                    "--mode",
                    "pr",
                    "--pr-fixture",
                    str(fixture),
                    "--no-fetch",
                    "--no-pr",
                    "--timestamp",
                    "1796126400",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertEqual(_git(repo, "rev-parse", "--abbrev-ref", "HEAD"), "release/v0.2.0")
            self.assertEqual(_git(repo, "rev-parse", "main"), main_before)
            self.assertEqual(_git(origin, "rev-parse", "main"), main_before)
            self.assertNotIn("v0.2.0", _git(repo, "tag", "--list"))
            self.assertIn("refs/heads/release/v0.2.0", _git(origin, "show-ref"))
            self.assertEqual((repo / "VERSION").read_text(encoding="utf-8").strip(), "0.2.0")

    def test_dirty_tree_and_regex_version_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, _, fixture = _make_repo_with_origin(Path(td))
            (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
            dirty = subprocess.run(
                [str(BIN_RELEASE), "patch", "--repo", str(repo), "--pr-fixture", str(fixture), "--no-fetch"],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(dirty.returncode, 0)
            self.assertIn("not clean", dirty.stderr)

            (repo / "ver.go").write_text('const v = "1.0.0"\nconst w = "1.0.0"\n', encoding="utf-8")
            with self.assertRaises(version_files.VersionFileError):
                version_files.process_version_file(
                    repo,
                    {"path": "ver.go", "type": "regex", "pattern": r'"(\d+\.\d+\.\d+)"'},
                    "1.0.1",
                )

    def test_greenfield_changelog_staged_stale_branch_rejected_and_unreleased_preview(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            origin = root / "origin.git"
            repo = root / "repo"
            origin.mkdir()
            repo.mkdir()
            _git(origin, "init", "--bare", "-b", "main")
            _git(repo, "init", "-b", "main")
            _git(repo, "remote", "add", "origin", str(origin))
            _git(repo, "config", "user.name", "Test User")
            _git(repo, "config", "user.email", "test@example.com")
            (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
            (repo / ".release-infra.json").write_text(
                json.dumps(
                    {
                        "default_branch": "main",
                        "mode": "direct",
                        "changelog": "CHANGELOG.md",
                        "version_files": [{"path": "VERSION", "type": "plain"}],
                    }
                ),
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "chore: initial without changelog")
            _git(repo, "tag", "-a", "v0.1.0", "-m", "v0.1.0")
            _git(repo, "push", "-u", "origin", "main", "v0.1.0")

            (repo / "app.txt").write_text("hi\n", encoding="utf-8")
            _git(repo, "add", "app.txt")
            _git(repo, "commit", "-m", "feat: add app (#1)")
            sha = _git(repo, "rev-parse", "HEAD")
            _git(repo, "push", "origin", "main")

            fixture = root / "prs.json"
            fixture.write_text(
                json.dumps(
                    {
                        "commits": {
                            sha: {
                                "number": 1,
                                "title": "Add app",
                                "body": "",
                                "url": "https://github.com/example/demo/pull/1",
                                "merged": True,
                                "mergeCommit": {"oid": sha},
                                "author": {"login": "alice"},
                                "labels": [{"name": "enhancement"}],
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )

            # Preview with no version argument renders ## [Unreleased] with no date.
            prev = subprocess.run(
                [str(BIN_PREVIEW), "--repo", str(repo), "--pr-fixture", str(fixture)],
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertIn("## [Unreleased]\n", prev.stdout)
            self.assertNotIn("## [Unreleased] - ", prev.stdout)

            # Greenfield release creates, stages, and commits CHANGELOG.md.
            rel = subprocess.run(
                [
                    str(BIN_RELEASE),
                    "patch",
                    "--repo",
                    str(repo),
                    "--mode",
                    "direct",
                    "--pr-fixture",
                    str(fixture),
                    "--timestamp",
                    "1796126400",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(rel.returncode, 0, msg=f"stdout={rel.stdout}\nstderr={rel.stderr}")
            self.assertEqual(_git(repo, "status", "--porcelain"), "")
            committed_files = _git(repo, "show", "--name-only", "--format=", "HEAD")
            self.assertIn("CHANGELOG.md", committed_files)
            self.assertIn("VERSION", committed_files)

            # Stale local branch behind origin/main is rejected when fetching.
            clone2 = root / "clone2"
            _git(root, "clone", str(origin), str(clone2))
            _git(clone2, "config", "user.name", "Test User")
            _git(clone2, "config", "user.email", "test@example.com")
            (clone2 / "remote-only.txt").write_text("new\n", encoding="utf-8")
            _git(clone2, "add", "remote-only.txt")
            _git(clone2, "commit", "-m", "chore: advance origin")
            _git(clone2, "push", "origin", "main")

            stale = subprocess.run(
                [str(BIN_RELEASE), "patch", "--repo", str(repo), "--pr-fixture", str(fixture)],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn("not synced", stale.stderr)

    def test_custom_manifest_stage_files_bool_plugin_override_and_nested_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            (repo / "VERSION").write_text("0.1.0\n", encoding="utf-8")
            (repo / "Cargo.lock").write_text("lock-v0.1.0\n", encoding="utf-8")
            custom_manifest = repo / "custom-manifest.json"
            custom_manifest.write_text(
                json.dumps(
                    {
                        "version_files": [
                            {"path": "VERSION", "type": "plain", "stage_files": ["Cargo.lock"]}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (repo / ".release-it.json").write_text(json.dumps({"npm": False}), encoding="utf-8")
            manifest = cli.load_manifest(repo, custom_manifest)
            cfg_path = cli._write_merged_release_it_config(
                repo,
                manifest,
                manifest_path=custom_manifest,
                version="0.2.0",
                section_file=repo / "sec.md",
                mode="direct",
                no_push=True,
            )
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertFalse(cfg["npm"]["publish"])
                hooks = cfg["hooks"]["after:bump"]
                self.assertTrue(any("custom-manifest.json" in h for h in hooks))
                self.assertTrue(any("Cargo.lock" in h and h.startswith("git add -- ") for h in hooks))
            finally:
                cfg_path.unlink(missing_ok=True)

            nested = repo / "pkg.json"
            nested.write_text('{"meta": {"version": "9.9.9"}, "version": "1.0.0"}\n', encoding="utf-8")
            version_files.process_version_file(repo, {"path": "pkg.json", "type": "json", "key": "version"}, "1.1.0")
            parsed = json.loads(nested.read_text(encoding="utf-8"))
            self.assertEqual(parsed["meta"]["version"], "9.9.9")
            self.assertEqual(parsed["version"], "1.1.0")


if __name__ == "__main__":
    unittest.main()
