"""Public proxy verification must never fall back to a checkout or another version."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from release_infra import verify_go_module as proxy  # noqa: E402

MODULE = "example.org/lib/v2"
TAG = "v2.1.0"
OK = dict(Path=MODULE, Version=TAG, Sum="h1:zip", GoModSum="h1:mod")


class TestGoModule(unittest.TestCase):
    def setUp(self):
        manifest = json.dumps({"Module": {"Path": MODULE}})
        self.edit = self.mock("subprocess.check_output", return_value=manifest)
        self.download = self.mock("subprocess.run")
        self.sleep = self.mock("time.sleep")

    def mock(self, name, **kwargs):
        patcher = patch(f"{proxy.__name__}.{name}", **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_exact_download_after_propagation(self):
        self.download.side_effect = [
            subprocess.TimeoutExpired("go", 40),
            subprocess.CompletedProcess([], 1, "404"),
            subprocess.CompletedProcess([], 0, json.dumps(OK)),
        ]
        proxy.verify(TAG)
        self.assertEqual(self.sleep.call_count, 2)
        args, kwargs = self.download.call_args
        self.assertEqual(args[0], ["go", "mod", "download", "-json", f"{MODULE}@{TAG}"])
        env = kwargs["env"]
        self.assertEqual(env["GOPROXY"], "https://proxy.golang.org")
        self.assertEqual(env["GOSUMDB"], "sum.golang.org")
        self.assertEqual(env["GOWORK"], "off")
        self.assertEqual(Path(env["GOMODCACHE"]).parent, Path(kwargs["cwd"]))
        self.assertFalse(Path(kwargs["cwd"]).exists())

    def test_exhaustion_is_a_verification_failure(self):
        self.download.return_value = subprocess.CompletedProcess([], 1, "404")
        with self.assertRaisesRegex(RuntimeError, "Retry only"):
            proxy.verify(TAG)
        self.assertEqual(self.download.call_count, 8)
        self.assertEqual(self.sleep.call_count, 7)

    def test_mismatch_and_incomplete_download_fail_closed(self):
        for field in ("Path", "Version", "Sum", "GoModSum"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                data = {**OK, field: ""}
                self.download.return_value = subprocess.CompletedProcess([], 0, json.dumps(data))
                proxy.verify(TAG)
        self.sleep.assert_not_called()

    def test_invalid_queries_never_download(self):
        with self.assertRaises(proxy.GuardError):
            proxy.verify("latest")
        self.edit.return_value = "{}"
        with self.assertRaises(ValueError):
            proxy.verify(TAG)
        self.download.assert_not_called()
