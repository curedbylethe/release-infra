#!/usr/bin/env python3
"""Validate onboarding templates, language examples, action pins, and agent workflow sections."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from release_infra import cli  # noqa: E402

USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)(?:[ \t]*#[ \t]*(.*))?$", re.MULTILINE)
SHA_PIN_RE = re.compile(r"@[0-9a-f]{40}$")
FORBIDDEN_RELEASE_CMD_RE = re.compile(r"\bgh\s+release\s+(create|edit)\b")


class TestExamplesAndTemplates(unittest.TestCase):
    def test_all_goreleaser_configs_pass_check_without_deprecated_or_pro_keys(self) -> None:
        gl = shutil.which("goreleaser")
        if not gl:
            raise RuntimeError("goreleaser binary is required on PATH.")
        configs = sorted(list((ROOT / "configs" / "goreleaser").glob("*.yaml")) + list((ROOT / "examples").rglob(".goreleaser.yaml")))
        self.assertGreaterEqual(len(configs), 7)
        for cfg in configs:
            text = cfg.read_text(encoding="utf-8")
            self.assertNotIn("\nbrews:", text, f"{cfg} uses deprecated brews: block")
            self.assertNotIn("builder: prebuilt", text, f"{cfg} uses Pro-only prebuilt builder")
            self.assertNotIn("notarize:", text, f"{cfg} uses Pro-only notarize block")
            self.assertNotIn("disable: true", text, f"{cfg} sets changelog.disable: true")
            res = subprocess.run([gl, "check", "-f", str(cfg)], text=True, capture_output=True, check=False)
            self.assertEqual(res.returncode, 0, msg=f"goreleaser check failed for {cfg}: {res.stdout}\n{res.stderr}")

    def test_all_workflows_pass_actionlint_are_sha_pinned_and_avoid_gh_release_publish(self) -> None:
        actionlint = shutil.which("actionlint")
        if not actionlint:
            raise RuntimeError("actionlint binary is required on PATH.")
        workflows = sorted(
            list((ROOT / ".github" / "workflows").glob("*.yml"))
            + list((ROOT / "templates" / "onboarding").glob("*.yml"))
            + list((ROOT / "examples").rglob("*.yml"))
        )
        self.assertGreaterEqual(len(workflows), 15)
        res = subprocess.run([actionlint, *[str(w) for w in workflows]], text=True, capture_output=True, check=False)
        self.assertEqual(res.returncode, 0, msg=f"actionlint failed:\n{res.stdout}\n{res.stderr}")

        for wf in workflows:
            text = wf.read_text(encoding="utf-8")
            self.assertIsNone(FORBIDDEN_RELEASE_CMD_RE.search(text), f"{wf} calls gh release create/edit")
            for match in USES_RE.finditer(text):
                ref = match.group(1)
                self.assertRegex(ref, SHA_PIN_RE, f"{wf} uses unpinned action reference: {ref}")
                if not ref.startswith("curedbylethe/release-infra/.github/workflows/"):
                    self.assertRegex(match.group(2) or "", r"^v[0-9]+\.[0-9]+\.[0-9]+(?:[ -]|$)",
                                     f"{wf} is missing the action release version: {ref}")
            for line in text.splitlines():
                if "release_infra_ref:" in line and "${{" not in line:
                    ref_val = line.split("release_infra_ref:", 1)[1].split("#", 1)[0].strip()
                    if ref_val:
                        self.assertRegex(ref_val, r"^[0-9a-f]{40}$", f"{wf} has unpinned release_infra_ref: {ref_val}")
        for py_file in sorted((ROOT / "scripts").rglob("*.py")):
            self.assertIsNone(
                FORBIDDEN_RELEASE_CMD_RE.search(py_file.read_text(encoding="utf-8")),
                f"{py_file} calls gh release create/edit",
            )

    def test_all_json_templates_and_examples_parse_and_load(self) -> None:
        manifests = sorted(list((ROOT / "templates").rglob(".release-infra.json")) + list((ROOT / "examples").rglob(".release-infra.json")))
        self.assertGreaterEqual(len(manifests), 6)
        for path in manifests:
            loaded = cli.load_manifest(path.parent, path)
            self.assertIn("default_branch", loaded)
            self.assertIn("version_files", loaded)
        for path in sorted(list((ROOT / "configs").rglob("*.json")) + list((ROOT / "templates").rglob("*.json")) + list((ROOT / "examples").rglob("*.json"))):
            json.loads(path.read_text(encoding="utf-8"))

    def test_agent_workflow_sections_cover_required_contracts(self) -> None:
        sections = (ROOT / "templates" / "agents" / "workflow-release-sections.md").read_text(encoding="utf-8")
        self.assertIn("## Release methodology", sections)
        self.assertIn("## Pull request writing", sections)
        self.assertIn("release-preview", sections)
        self.assertIn("CHANGELOG.md", sections)
        self.assertIn("never determine the release version bump", sections.lower())
        self.assertIn("breaking-change", sections)
        self.assertIn("changelog:skip", sections)
        self.assertIn("/engentic-release", sections)
        self.assertIn("must not", sections.lower())


if __name__ == "__main__":
    unittest.main()
