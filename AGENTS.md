# release-infra Repository Rules

## Verification Gate

Run `./scripts/verify.sh` before every commit once the gate script is present.

## Non-Negotiable Invariants

1. **Zero third-party Python dependencies:** All Python scripts under `scripts/` and `tests/` use Python 3 standard library modules only.
2. **Pinned third-party GitHub Actions and tools:** Pin every action in `.github/workflows/*.yml` and `examples/` to a full 40-hex commit SHA with a `# vX.Y.Z` comment. Pin `release-it` and `@release-it/bumper` to exact versions in `package.json` and `package-lock.json`.
3. **Strict separation of concerns:**
   - `release-it` owns explicit version selection, version file updates, release commits, Git tags, and pushes. Version selection never derives from commit types or PR categories.
   - `git-cliff` renders user-facing changelog entries from PR metadata.
   - GoReleaser is the sole publisher of GitHub Releases. Never call `gh release create` or `gh release edit` to publish releases.
   - GitHub Actions orchestrates, validates, and runs reusable pipelines.
4. **No external repository mutations:** Never modify downstream consumer repositories (`Engentic`, `hypomnema`, `poros`, `televim`, `booxd`, `homebrew-tap`) or global agent configurations from this repository.
5. **Upstream hygiene:** Never commit secrets, tokens, or local machine paths in tracked files, commits, issues, or pull requests.
6. **Docs stay aligned with code:** Update `README.md`, `docs/`, and tests in the same commit when behavior or contracts change.
