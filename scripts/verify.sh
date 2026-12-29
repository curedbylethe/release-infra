#!/usr/bin/env sh
set -eu

REPO_ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$REPO_ROOT"

echo "==> Python unit and integration tests"
python3 -m unittest discover -s tests -v

echo "==> Workflow pin policy tests"
node --test tests/workflow-pins.test.mjs

echo "==> Shell script lint (shellcheck)"
shellcheck bin/release bin/release-preview scripts/verify.sh

echo "==> GitHub Actions lint (actionlint)"
actionlint .github/workflows/*.yml
if [ -d examples ]; then
  find examples -name '*.yml' -exec actionlint {} +
fi
if [ -d templates/onboarding ]; then
  find templates/onboarding -name '*.yml' -exec actionlint {} +
fi

echo "==> GoReleaser config checks"
goreleaser check -f configs/goreleaser/go.yaml
goreleaser check -f configs/goreleaser/prebuilt-publish.yaml
if [ -d examples ]; then
  find examples -name '.goreleaser.yaml' -exec goreleaser check -f {} \;
fi

echo "==> JSON config parse check"
python3 - <<'PYEOF'
import json
from pathlib import Path
for root in (Path("configs"), Path("templates"), Path("examples")):
    if not root.exists():
        continue
    for p in sorted(root.rglob("*.json")):
        json.loads(p.read_text(encoding="utf-8"))
        print(f"valid json: {p}")
PYEOF

echo "==> Advisory Vale check"
if command -v vale >/dev/null 2>&1; then
  vale --version
else
  echo "vale not installed; skipping advisory prose check"
fi

echo "verify.sh: PASS"
