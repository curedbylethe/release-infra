#!/usr/bin/env python3
"""Tests for portable WinGet manifest generation, validation, and PR reuse."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from release_infra import winget_manifest  # noqa: E402

AMD64_SHA = "a" * 64
ARM64_SHA = "b" * 64


def _build(**overrides: object) -> dict[str, str]:
    kwargs: dict[str, object] = dict(
        version="1.2.3",
        tag="v1.2.3",
        source_repo="curedbylethe/Engentic",
        package_identifier="curedbylethe.Engentic",
        publisher="curedbylethe",
        package_name="Engentic",
        command="engentic",
        license_name="MIT",
        short_description="Install shared agent skills.",
        checksums={
            "engentic_1.2.3_windows_amd64.zip": AMD64_SHA,
            "engentic_1.2.3_windows_arm64.zip": ARM64_SHA,
        },
        amd64_asset="engentic_1.2.3_windows_amd64.zip",
        arm64_asset="engentic_1.2.3_windows_arm64.zip",
    )
    kwargs.update(overrides)
    return winget_manifest.build_manifests(**kwargs)  # type: ignore[arg-type]


class TestWingetManifest(unittest.TestCase):
    def test_generates_three_portable_manifests_per_arch(self) -> None:
        manifests = _build()
        self.assertEqual(
            sorted(manifests),
            [
                "curedbylethe.Engentic.installer.yaml",
                "curedbylethe.Engentic.locale.en-US.yaml",
                "curedbylethe.Engentic.yaml",
            ],
        )
        installer = manifests["curedbylethe.Engentic.installer.yaml"]
        self.assertIn("InstallerType: zip", installer)
        self.assertEqual(installer.count("NestedInstallerType: portable"), 2)
        self.assertIn("Architecture: x64", installer)
        self.assertIn("Architecture: arm64", installer)
        self.assertIn(f"InstallerSha256: {AMD64_SHA}", installer)
        self.assertIn(f"InstallerSha256: {ARM64_SHA}", installer)
        self.assertIn("engentic_1.2.3_windows_amd64.zip", installer)
        self.assertIn("engentic_1.2.3_windows_arm64.zip", installer)
        self.assertIn('PortableCommandAlias: "engentic"', installer)
        self.assertIn("UpgradeBehavior: uninstallPrevious", installer)
        locale = manifests["curedbylethe.Engentic.locale.en-US.yaml"]
        self.assertIn('Publisher: "curedbylethe"', locale)
        self.assertIn('License: "MIT"', locale)
        self.assertIn('ShortDescription: "Install shared agent skills."', locale)
        self.assertIn("ManifestType: defaultLocale", locale)
        winget_manifest.validate_manifests(
            manifests, version="1.2.3",
            checksums={
                "engentic_1.2.3_windows_amd64.zip": AMD64_SHA,
                "engentic_1.2.3_windows_arm64.zip": ARM64_SHA,
            },
        )

    def test_generation_is_idempotent(self) -> None:
        self.assertEqual(_build(), _build())

    def test_rejects_bad_identifier_and_missing_checksum(self) -> None:
        with self.assertRaises(winget_manifest.WingetError):
            _build(package_identifier="NoDots")
        with self.assertRaises(winget_manifest.WingetError):
            _build(package_identifier="curedbylethe/bad.Path")
        with self.assertRaises(winget_manifest.WingetError):
            _build(amd64_asset="not-in-sums.zip", arm64_asset=None)
        with self.assertRaises(winget_manifest.WingetError):
            _build(amd64_asset=None, arm64_asset=None)

    def test_rejects_non_zip_and_duplicate_arch(self) -> None:
        with self.assertRaises(winget_manifest.WingetError):
            _build(
                checksums={"engentic_1.2.3_windows_amd64.exe": AMD64_SHA},
                amd64_asset="engentic_1.2.3_windows_amd64.exe", arm64_asset=None,
            )
        with self.assertRaises(winget_manifest.WingetError):
            _build(single_asset="engentic_1.2.3_windows_amd64.zip", single_arch="x64")

    def test_manifest_relpath_matches_winget_pkgs_layout(self) -> None:
        rel = winget_manifest.manifest_relpath("curedbylethe.Engentic", "1.2.3")
        self.assertEqual(str(rel), "manifests/c/curedbylethe/Engentic/1.2.3")

    def test_validate_fails_on_unknown_sha(self) -> None:
        manifests = _build()
        tampered = {
            k: v.replace(AMD64_SHA, "c" * 64) for k, v in manifests.items()
        }
        with self.assertRaises(winget_manifest.WingetError):
            winget_manifest.validate_manifests(
                tampered, version="1.2.3",
                checksums={
                    "engentic_1.2.3_windows_amd64.zip": AMD64_SHA,
                    "engentic_1.2.3_windows_arm64.zip": ARM64_SHA,
                },
            )

    def test_validate_fails_on_swapped_arch_sha(self) -> None:
        manifests = _build()
        swapped = {
            k: v.replace(AMD64_SHA, "@@").replace(ARM64_SHA, AMD64_SHA).replace("@@", ARM64_SHA)
            for k, v in manifests.items()
        }
        with self.assertRaises(winget_manifest.WingetError):
            winget_manifest.validate_manifests(
                swapped, version="1.2.3",
                checksums={
                    "engentic_1.2.3_windows_amd64.zip": AMD64_SHA,
                    "engentic_1.2.3_windows_arm64.zip": ARM64_SHA,
                },
            )

    def test_sync_branch_and_pr_reuse_are_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            origin = base / "origin.git"
            fork = base / "fork"
            subprocess.run(["git", "init", "--bare", "-b", "master", str(origin)], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(origin), str(fork)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(fork), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(fork), "config", "user.name", "t"], check=True)
            (fork / "README.md").write_text("fork\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(fork), "add", "."], check=True)
            subprocess.run(["git", "-C", str(fork), "commit", "-m", "init"], check=True)
            subprocess.run(["git", "-C", str(fork), "push", "origin", "master"], check=True)

            manifests = _build()
            staged = base / "staged"
            winget_manifest.write_manifests(staged, manifests)
            rel_dir = winget_manifest.manifest_relpath("curedbylethe.Engentic", "1.2.3")
            files = {str(rel_dir / n): staged / n for n in manifests}

            changed1 = winget_manifest.sync_fork_branch(
                fork, branch="winget-engentic-v1.2.3", title="t", files=files)
            self.assertTrue(changed1)
            changed2 = winget_manifest.sync_fork_branch(
                fork, branch="winget-engentic-v1.2.3", title="t", files=files)
            self.assertFalse(changed2, "retry with identical manifests must be a no-op")

            # Fake `gh`: pr list returns an existing URL; assert no create call.
            bin_dir = base / "bin"
            bin_dir.mkdir()
            log = base / "gh.log"
            fake = bin_dir / "gh"
            fake.write_text(
                "#!/bin/sh\n"
                f'echo "$@" >> "{log}"\n'
                'case "$*" in *"pr list"*) echo "https://github.com/microsoft/winget-pkgs/pull/1";; esac\n',
                encoding="utf-8",
            )
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
            old_path = os.environ.get("PATH", "")
            os.environ["PATH"] = env["PATH"]
            try:
                url = winget_manifest.open_or_reuse_pr(
                    fork, branch="winget-engentic-v1.2.3", title="t", body="b",
                    target_repo="microsoft/winget-pkgs", head_owner="curedbylethe",
                )
            finally:
                os.environ["PATH"] = old_path
            self.assertEqual(url, "https://github.com/microsoft/winget-pkgs/pull/1")
            self.assertNotIn("pr create", log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
