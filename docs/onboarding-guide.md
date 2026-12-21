# Onboarding guide

Follow these steps to adopt `release-infra` in a Go, Rust, Swift/macOS, or Node.js repository without losing existing changelog history.

## 1. Choose a release mode and version files

Create `.release-infra.json` at the consumer repository root starting from [`templates/onboarding/.release-infra.json`](../templates/onboarding/.release-infra.json):

- Set `mode` to `"pr"` for protected default branches or `"direct"` for unprotected branches.
- List every version file under `version_files`:
  - `{"path": "VERSION", "type": "plain"}`
  - `{"path": "package.json", "type": "json", "key": "version"}`
  - `{"path": "Cargo.toml", "type": "toml", "section": "workspace.package", "key": "version", "post_update_cmd": ["cargo", "update", "-p", "<crate>", "--precise", "{version}"], "stage_files": ["Cargo.lock"]}`
  - `{"path": "Info.plist", "type": "plist", "key": "CFBundleShortVersionString"}`
  - `{"path": "path/to/file", "type": "regex", "pattern": "..."}` (must match once with one capture group)

Optionally copy [`templates/onboarding/.release-it.json`](../templates/onboarding/.release-it.json). `cli.py` always forces `github.release: false`, `gitlab.release: false`, and `npm.publish: false`, and removes `@release-it/conventional-changelog` even if present in overrides.

## 2. Preserve existing `CHANGELOG.md` history

`scripts/release_infra/changelog_splice.py` inserts each generated release section without altering earlier entries:

| Existing `CHANGELOG.md` shape | Behavior |
| :---------------------------- | :------- |
| Keep a Changelog with `## [Unreleased]` (empty) | Inserts new `## [X.Y.Z] - YYYY-MM-DD` immediately below `## [Unreleased]`. |
| Keep a Changelog with manual notes under `## [Unreleased]` | Fails closed by default. Set `"unreleased_policy": "keep"` or `"absorb"` in `.release-infra.json` to preserve or fold manual bullets explicitly. |
| Keep a Changelog without `## [Unreleased]` | Inserts new version section immediately before the first version heading. |
| Unbracketed `## X.Y.Z - YYYY-MM-DD` headings | Preserves all older headings verbatim and inserts new section above them. |
| Missing or empty file | Initializes Keep a Changelog header + `## [Unreleased]` + first release section and stages `CHANGELOG.md` automatically. |

Release preparation ignores headings inside fenced code blocks when it locates release sections and checks for duplicate versions.

Duplicate version headings fail closed. `scripts/release_infra/extract_notes.py` accepts both bracketed (`## [1.2.3]`) and unbracketed (`## 1.2.3`) headings and appends any referenced link definitions when passing notes to GoReleaser `--release-notes`.

## 3. Add `.goreleaser.yaml` and caller workflows

1. Copy the matching `.goreleaser.yaml` from [`examples/`](../examples/):
   - `examples/go-cli/` — GoReleaser native Go build and optional `homebrew_casks`.
   - `examples/go-custom-reproducible/` — custom Go build script + GoReleaser prebuilt publishing.
   - `examples/rust-workspace/` — native multi-OS Rust matrix + GoReleaser prebuilt publishing.
   - `examples/swift-macos/` — Swift/macOS `.app` bundle + signing/notarization + GoReleaser prebuilt publishing.
   - `examples/node-package/` — Node.js build/`npm pack` + GoReleaser prebuilt publishing + OIDC npm publish.
2. Add `.github/workflows/release.yml` modeled on the matching example `release.yml` or [`templates/onboarding/release-caller.yml`](../templates/onboarding/release-caller.yml).
3. For protected branches, add `.github/workflows/release-prep.yml` modeled on [`templates/onboarding/release-prep-caller.yml`](../templates/onboarding/release-prep-caller.yml). Set the scoped `RELEASE_TOKEN` described in [Security and operations](security-and-operations.md#avoiding-the-github_token-anti-recursion-trap) so the tag push runs the selected `release.yml`.
4. To upgrade the supplied `curedbylethe/release-infra` pin, update both the reusable workflow reference and its `release_infra_ref` input to the same commit SHA.

## 4. Configure repository secrets and tap settings

See [Security and operations](security-and-operations.md#permissions-and-credential-matrix) for the minimal secret set required per workflow. For Homebrew tap PRs, ensure the tap repository supports `Formula/` or `Casks/` syntax checks (for example, `brew test-bot`).

## 5. Integrate `.agents/workflow.md` sections

Copy both sections from [`templates/agents/workflow-release-sections.md`](../templates/agents/workflow-release-sections.md) into the consumer repository's `.agents/workflow.md`:

- `## Release methodology`
- `## Pull request writing`

No new Engentic skills are required.

## 6. Developer CLI setup (optional Zsh helpers)

Any shell can run the portable POSIX wrappers:

```sh
/path/to/release-infra/bin/release-preview --repo .
/path/to/release-infra/bin/release patch --repo . --dry-run
```

Zsh users may add the optional helper functions and tab completions:

```zsh
export RELEASE_INFRA_HOME=/path/to/release-infra
source "$RELEASE_INFRA_HOME/shell/release.zsh"
release-preview minor
release patch --dry-run
```

## 7. Verify onboarding

1. Run `goreleaser check -f .goreleaser.yaml` in the consumer repository.
2. Run `actionlint .github/workflows/*.yml`.
3. Run `release-preview --repo .` and inspect warnings for direct commits or unlabeled PRs.
4. Run `release patch --dry-run --repo .` to confirm version resolution and preflight checks without mutating Git state.
