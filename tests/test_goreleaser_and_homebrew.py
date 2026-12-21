#!/usr/bin/env python3
"""Integration tests for GoReleaser OSS configs, release_guard, and homebrew_tap."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from release_infra import homebrew_tap, release_guard  # noqa: E402

GO_CFG = ROOT / "configs" / "goreleaser" / "go.yaml"
PREBUILT_CFG = ROOT / "configs" / "goreleaser" / "prebuilt-publish.yaml"


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, check=True, env=env).stdout.strip()


def _goreleaser_bin() -> str:
    found = shutil.which("goreleaser")
    if not found:
        raise RuntimeError("goreleaser binary is required on PATH for Stage 03 integration tests.")
    return found


class TestGoReleaserAndHomebrew(unittest.TestCase):
    def test_goreleaser_check_and_snapshot_runs(self) -> None:
        gl = _goreleaser_bin()

        for cfg in (GO_CFG, PREBUILT_CFG):
            res = subprocess.run([gl, "check", "-f", str(cfg)], text=True, capture_output=True, check=False)
            self.assertEqual(res.returncode, 0, msg=f"goreleaser check failed for {cfg}: {res.stdout}\n{res.stderr}")

        # 1. Native Go OSS snapshot run with --release-notes
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            _git(repo, "remote", "add", "origin", "https://github.com/example/godemo.git")
            (repo / "go.mod").write_text("module example.com/godemo\n\ngo 1.24\n", encoding="utf-8")
            (repo / "main.go").write_text('package main\nfunc main() {}\n', encoding="utf-8")
            (repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
            (repo / "notes.md").write_text("### Added\n\n- Custom release notes body.\n", encoding="utf-8")
            cfg = GO_CFG.read_text(encoding="utf-8")
            (repo / ".goreleaser.yaml").write_text(cfg, encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "chore: initial")
            _git(repo, "tag", "-a", "v0.1.0", "-m", "v0.1.0")

            res = subprocess.run(
                [gl, "release", "--snapshot", "--clean", "--release-notes", "notes.md"],
                cwd=str(repo),
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"go snapshot failed:\n{res.stdout}\n{res.stderr}")
            checksums = repo / "dist" / "SHA256SUMS"
            self.assertTrue(checksums.exists(), "GoReleaser must generate dist/SHA256SUMS")
            self.assertIn("godemo_", checksums.read_text(encoding="utf-8"))
            self.assertNotIn("skipping changelog", res.stdout.lower())

        # 2. Prebuilt artifact OSS snapshot run with RELEASE_STAGE_DIR outside repo (clean tree)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            stage = root / "dist-stage"
            stage.mkdir()
            _git(repo, "init", "-b", "main")
            _git(repo, "remote", "add", "origin", "https://github.com/example/rustdemo.git")
            artifact = stage / "rustdemo-0.2.0-x86_64-unknown-linux-gnu.tar.gz"
            artifact.write_bytes(b"fake-release-archive")
            (repo / "notes.md").write_text("### Fixed\n\n- Prebuilt release notes preserved.\n", encoding="utf-8")
            (repo / ".goreleaser.yaml").write_text(PREBUILT_CFG.read_text(encoding="utf-8"), encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "chore: initial")
            _git(repo, "tag", "-a", "v0.2.0", "-m", "v0.2.0")

            env = os.environ.copy()
            env["RELEASE_STAGE_DIR"] = str(stage)
            res = subprocess.run(
                [gl, "release", "--snapshot", "--clean", "--release-notes", "notes.md"],
                cwd=str(repo),
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=f"prebuilt snapshot failed:\n{res.stdout}\n{res.stderr}")
            checksums = repo / "dist" / "SHA256SUMS"
            self.assertTrue(checksums.exists(), "Prebuilt GoReleaser must generate dist/SHA256SUMS")
            expected_sha = hashlib.sha256(b"fake-release-archive").hexdigest()
            self.assertIn(expected_sha, checksums.read_text(encoding="utf-8"))
            self.assertIn("rustdemo-0.2.0-x86_64-unknown-linux-gnu.tar.gz", checksums.read_text(encoding="utf-8"))
            # Remove GoReleaser's dist output and verify repo had no untracked stage dir.
            shutil.rmtree(repo / "dist")
            self.assertEqual(_git(repo, "status", "--porcelain"), "")

    def test_release_guard_states_and_fail_closed(self) -> None:
        class Handler(http.server.BaseHTTPRequestHandler):
            mode = "absent"

            def do_GET(self) -> None:  # noqa: N802
                if self.mode == "absent":
                    body = b'{"message":"Not Found"}'
                    code = 404
                elif self.mode == "draft":
                    body = b'{"draft":true,"tag_name":"v1.0.0"}'
                    code = 200
                elif self.mode == "published":
                    body = b'{"draft":false,"tag_name":"v1.0.0"}'
                    code = 200
                else:
                    body = b'{"message":"Internal Server Error"}'
                    code = 500
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            api_base = f"http://127.0.0.1:{server.server_port}"
            Handler.mode = "absent"
            self.assertEqual(
                release_guard.check_github_release_state("o/r", "v1.0.0", "tok", api_base=api_base),
                "absent_or_draft",
            )
            Handler.mode = "draft"
            self.assertEqual(
                release_guard.check_github_release_state("o/r", "v1.0.0", "tok", api_base=api_base),
                "absent_or_draft",
            )
            Handler.mode = "published"
            with self.assertRaises(release_guard.GuardError):
                release_guard.check_github_release_state("o/r", "v1.0.0", "tok", api_base=api_base)
            Handler.mode = "error"
            with self.assertRaises(release_guard.GuardError):
                release_guard.check_github_release_state("o/r", "v1.0.0", "tok", api_base=api_base)
        finally:
            server.shutdown()
            server.server_close()

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            (repo / "VERSION").write_text("1.0.0\n", encoding="utf-8")
            (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [1.0.0] - 2026-12-01\n\n- Initial.\n", encoding="utf-8")
            (repo / ".release-infra.json").write_text(
                json.dumps({"version_files": [{"path": "VERSION", "type": "plain"}]}),
                encoding="utf-8",
            )
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "chore: initial")
            _git(repo, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
            _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

            # Valid preflight
            notes_out = repo / "extracted.md"
            info = release_guard.run_preflight(
                repo=repo,
                tag="v1.0.0",
                skip_remote_release_check=True,
                notes_out=notes_out,
            )
            self.assertEqual(info["version"], "1.0.0")
            self.assertIn("- Initial.", notes_out.read_text(encoding="utf-8"))

            # Tag off origin/main rejected
            _git(repo, "checkout", "-b", "side")
            (repo / "side.txt").write_text("s\n", encoding="utf-8")
            _git(repo, "add", "side.txt")
            _git(repo, "commit", "-m", "side")
            _git(repo, "tag", "-a", "v1.0.1", "-m", "v1.0.1")
            with self.assertRaises(release_guard.GuardError):
                release_guard.run_preflight(repo=repo, tag="v1.0.1", skip_remote_release_check=True)

            # Version mismatch rejected
            (repo / "VERSION").write_text("2.0.0\n", encoding="utf-8")
            with self.assertRaises(release_guard.GuardError):
                release_guard.run_preflight(repo=repo, tag="v1.0.0", skip_remote_release_check=True)

            # Missing changelog section rejected
            (repo / "VERSION").write_text("1.0.0\n", encoding="utf-8")
            (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
            with self.assertRaises(release_guard.GuardError):
                release_guard.run_preflight(repo=repo, tag="v1.0.0", skip_remote_release_check=True)

    def test_homebrew_tap_updates_and_idempotency(self) -> None:
        new_sha = "a" * 64
        arm_sha = "b" * 64
        intel_sha = "c" * 64
        rev = "d" * 40

        tarball_formula = (
            'class Engentic < Formula\n'
            '  desc "Install shared skills"\n'
            '  homepage "https://github.com/curedbylethe/Engentic"\n'
            '  url "https://github.com/curedbylethe/Engentic/archive/refs/tags/v0.7.0.tar.gz"\n'
            f'  sha256 "{"0" * 64}"\n'
            '  license "Apache-2.0"\n'
            '\n'
            '  bottle do\n'
            '    root_url "https://github.com/curedbylethe/homebrew-tap/releases/download/engentic-0.7.0"\n'
            f'    sha256 cellar: :any_skip_relocation, arm64_tahoe: "{"1" * 64}"\n'
            '  end\n'
            '\n'
            '  depends_on "go" => :build\n'
            'end\n'
        )
        out1 = homebrew_tap.update_tarball_formula(
            tarball_formula,
            version="v0.8.0",
            url="https://github.com/curedbylethe/Engentic/archive/refs/tags/v0.8.0.tar.gz",
            sha256=new_sha,
        )
        out2 = homebrew_tap.update_tarball_formula(
            out1,
            version="0.8.0",
            url="https://github.com/curedbylethe/Engentic/archive/refs/tags/v0.8.0.tar.gz",
            sha256=new_sha,
        )
        self.assertEqual(out1, out2)
        self.assertNotIn("bottle do", out1)
        self.assertIn(new_sha, out1)
        self.assertIn("v0.8.0.tar.gz", out1)

        git_formula = (
            'class Poros < Formula\n'
            '  url "https://github.com/curedbylethe/poros.git",\n'
            '      tag:      "v1.0.2",\n'
            f'      revision: "{"0" * 40}"\n'
            '\n'
            '  bottle do\n'
            f'    sha256 cellar: :any_skip_relocation, arm64_tahoe: "{"2" * 64}"\n'
            '  end\n'
            'end\n'
        )
        gout = homebrew_tap.update_git_tag_formula(git_formula, version="1.0.3", tag="v1.0.3", revision=rev)
        self.assertEqual(gout, homebrew_tap.update_git_tag_formula(gout, version="1.0.3", tag="v1.0.3", revision=rev))
        self.assertNotIn("bottle do", gout)
        self.assertIn('tag:      "v1.0.3"', gout)
        self.assertIn(rev, gout)

        cask = (
            'cask "demo" do\n'
            '  version "1.0.0"\n'
            '  on_macos do\n'
            f'    sha256 arm:   "{"0" * 64}",\n'
            f'           intel: "{"1" * 64}"\n'
            '  end\n'
            'end\n'
        )
        for digests in ({"arm_sha256": arm_sha}, {"intel_sha256": intel_sha}, {"sha256": arm_sha}):
            with self.subTest(digests=digests), self.assertRaises(homebrew_tap.TapError):
                homebrew_tap.update_cask(cask, version="1.1.0", **digests)
        single_cask = f'  version "1.0.0"\n  sha256 "{"0" * 64}"\n'
        self.assertIn(arm_sha, homebrew_tap.update_cask(single_cask, version="1.1.0", sha256=arm_sha))
        cout = homebrew_tap.update_cask(cask, version="1.1.0", arm_sha256=arm_sha, intel_sha256=intel_sha)
        self.assertEqual(
            cout,
            homebrew_tap.update_cask(cout, version="1.1.0", arm_sha256=arm_sha, intel_sha256=intel_sha),
        )
        self.assertIn('version "1.1.0"', cout)
        self.assertIn(arm_sha, cout)
        self.assertIn(intel_sha, cout)

    def test_cask_checksums_support_both_key_orders(self) -> None:
        old = {"arm": "a" * 64, "intel": "b" * 64}
        new = {"arm": "c" * 64, "intel": "d" * 64}
        cases = (
            (("arm", "intel"), ",\n         "),
            (("intel", "arm"), ", "),
            (("arm", "intel"), ', # example intel: "sample"\n         '),
            (("intel", "arm"), ", # Intel\r\n         # Apple Silicon follows\r\n         "),
        )
        for order, separator in cases:
            with self.subTest(order=order, separator=separator):
                declaration = separator.join(f'{arch}: "{old[arch]}"' for arch in order)
                expected = separator.join(f'{arch}: "{new[arch]}"' for arch in order)
                # A Ruby hash elsewhere must not be mistaken for the checksum declaration.
                unrelated = f'  livecheck_values = {{intel: "{old["intel"]}"}}\n'
                cask = f'  version "1.0.0"\n{unrelated}  sha256 {declaration}\n'
                for arch in order:
                    with self.subTest(digest=arch), self.assertRaises(homebrew_tap.TapError):
                        homebrew_tap.update_cask(cask, version="2.0.0", **{f"{arch}_sha256": new[arch]})
                self.assertEqual(
                    homebrew_tap.update_cask(cask, version="2.0.0", arm_sha256=new["arm"], intel_sha256=new["intel"]),
                    f'  version "2.0.0"\n{unrelated}  sha256 {expected}\n',
                )

    def test_cask_rejects_unparsed_checksum_continuation(self) -> None:
        cask = f'  version "1.0.0"\n  sha256 arm: "{"a" * 64}", # Apple Silicon\n         intel: :no_check\n'
        with self.assertRaises(homebrew_tap.TapError):
            homebrew_tap.update_cask(cask, version="2.0.0", arm_sha256="b" * 64)

    def test_sync_tap_branch_reuses_remote_branch_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            origin = root / "tap.git"
            tap = root / "tap"
            origin.mkdir()
            tap.mkdir()
            _git(origin, "init", "--bare", "-b", "main")
            _git(tap, "init", "-b", "main")
            _git(tap, "remote", "add", "origin", str(origin))
            formula = tap / "Formula" / "demo.rb"
            formula.parent.mkdir(parents=True)
            formula.write_text('version "1.0.0"\n', encoding="utf-8")
            _git(tap, "add", ".")
            _git(tap, "commit", "-m", "initial")
            _git(tap, "push", "-u", "origin", "main")

            first = homebrew_tap.sync_tap_branch(
                tap,
                branch="bump-demo-v1.1.0",
                title="demo 1.1.0",
                target_file=formula,
                update=lambda _: 'version "1.1.0"\n',
            )
            self.assertTrue(first)
            head_first = _git(tap, "rev-parse", "HEAD")

            # Re-run with identical content: idempotent no-op, no extra commit.
            second = homebrew_tap.sync_tap_branch(
                tap,
                branch="bump-demo-v1.1.0",
                title="demo 1.1.0",
                target_file=formula,
                update=lambda _: 'version "1.1.0"\n',
            )
            self.assertFalse(second)
            self.assertEqual(_git(tap, "rev-parse", "HEAD"), head_first)

            # Retry from main with updated digest on existing remote branch.
            _git(tap, "checkout", "main")
            third = homebrew_tap.sync_tap_branch(
                tap,
                branch="bump-demo-v1.1.0",
                title="demo 1.1.0",
                target_file=formula,
                update=lambda _: 'version "1.1.0"\n# updated\n',
            )
            self.assertTrue(third)
            self.assertIn("# updated", formula.read_text(encoding="utf-8"))

            formula.write_text(
                '  url "https://example.com/old.tar.gz"\n  sha256 "' + "a" * 64 + '"\n# reviewer edit\n',
                encoding="utf-8",
            )
            _git(tap, "add", ".")
            _git(tap, "commit", "-m", "preserve reviewer edit")
            _git(tap, "push", "origin", "bump-demo-v1.1.0")
            _git(tap, "checkout", "main")
            formula.write_text(
                '  url "https://example.com/old.tar.gz"\n  sha256 "' + "a" * 64 + '"\n',
                encoding="utf-8",
            )
            _git(tap, "add", ".")
            _git(tap, "commit", "-m", "default formula")
            real_run = subprocess.run

            def stub_gh(cmd, **kwargs):
                if cmd[0] == "gh":
                    return subprocess.CompletedProcess(cmd, 0, stdout="https://example.com/pull/1")
                return real_run(cmd, **kwargs)

            with mock.patch.object(homebrew_tap.subprocess, "run", side_effect=stub_gh):
                result = homebrew_tap.main([
                    "tarball-formula", "--file", str(formula), "--version", "1.1.0",
                    "--url", "https://example.com/new.tar.gz", "--sha256", "b" * 64,
                    "--open-pr", "--tap-repo", str(tap), "--name", "demo",
                ])
            self.assertEqual(result, 0)
            self.assertIn("# reviewer edit", formula.read_text(encoding="utf-8"))
            self.assertIn("new.tar.gz", formula.read_text(encoding="utf-8"))

            # Relative paths (matching reusable-distribute-homebrew.yml) must succeed.
            orig_cwd = Path.cwd()
            os.chdir(root)
            try:
                fourth = homebrew_tap.sync_tap_branch(
                    Path("tap"),
                    branch="bump-demo-v1.1.0",
                    title="demo 1.1.0",
                    target_file=Path("tap/Formula/demo.rb"),
                    update=lambda _: 'version "1.1.0"\n# rel\n',
                )
            finally:
                os.chdir(orig_cwd)
            self.assertTrue(fourth)
            self.assertIn("# rel", formula.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
