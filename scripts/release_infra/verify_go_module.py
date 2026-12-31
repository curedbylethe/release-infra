"""Verify a published root module independently of the publisher's checkout."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from release_infra.release_guard import GuardError, validate_tag_syntax  # noqa: E402

ATTEMPTS = 8


def verify(tag: str) -> None:
    validate_tag_syntax(tag)
    env = dict(os.environ, GOENV="off", GOWORK="off", GOTOOLCHAIN="local", GOFLAGS="",
               GOPROXY="https://proxy.golang.org", GOPRIVATE="", GONOPROXY="none",
               GOSUMDB="sum.golang.org", GONOSUMDB="none")
    manifest = subprocess.check_output(["go", "mod", "edit", "-json", "go.mod"], env=env)
    module = (json.loads(manifest).get("Module") or {}).get("Path")
    if not module:
        raise ValueError("Missing module path in go.mod")

    query = f"{module}@{tag}"
    with tempfile.TemporaryDirectory() as work:
        env["GOMODCACHE"] = str(Path(work) / "cache")
        for attempt in range(1, ATTEMPTS + 1):
            print(f"Downloading {query} via proxy.golang.org ({attempt}/{ATTEMPTS})", flush=True)
            try:
                result = subprocess.run(
                    ["go", "mod", "download", "-json", query],
                    cwd=work, env=env, stdout=subprocess.PIPE, text=True, timeout=40,
                )
            except subprocess.TimeoutExpired:
                print("Download timed out", file=sys.stderr)
            else:
                if result.returncode == 0:
                    data = json.loads(result.stdout)
                    if (data.get("Path") != module or data.get("Version") != tag
                            or not data.get("Sum") or not data.get("GoModSum") or data.get("Error")):
                        raise ValueError(f"Unexpected module identity or missing checksums for {query}")
                    print(f"Verified {query} {data['Sum']} {data['GoModSum']}")
                    return
                print(result.stdout, file=sys.stderr)
            if attempt < ATTEMPTS:
                time.sleep(30)
    raise RuntimeError(f"Could not verify {query}. Retry only the failed verification job.")


if __name__ == "__main__":
    try:
        verify(sys.argv[1])
    except (GuardError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
