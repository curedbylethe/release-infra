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
4. To upgrade a `curedbylethe/release-infra` pin, choose a full commit SHA on the upstream default branch that contains the desired workflow. Update the workflow reference and its `release_infra_ref` input, where used, to the same SHA.

### Validate workflow pins in pull requests

Run a regular PR job that checks out the consumer and a trusted, merged release-infra revision containing the checker. Replace `CHECKER_COMMIT_SHA` with the full SHA of that revision, independently of the pins being validated. Require this job before merging caller changes. It reads the workflow files without invoking them.

```yaml
name: Release workflow pins
on: pull_request
permissions:
  contents: read
jobs:
  workflow-pins:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          repository: curedbylethe/release-infra
          ref: CHECKER_COMMIT_SHA
          path: release-infra-checker
          persist-credentials: false
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0
        with:
          node-version: "22"
      - run: npm ci --ignore-scripts --prefix release-infra-checker
      - run: |
          find .github/workflows -type f \( -name '*.yml' -o -name '*.yaml' \) \
            -exec node release-infra-checker/scripts/check-workflow-pins.mjs {} +
```

The job needs read access to check out the consumer and network access to the public GitHub repository and npm registry. It requires neither an upstream token nor write permissions. The checker fetches the complete history of release-infra's remote default branch into a temporary directory. The consumer checkout may be shallow. The checker accepts the default branch tip and its ancestors, verifies that each pinned workflow declares `workflow_call`, and checks that tooling inputs match. A failed fetch or incomplete history fails the job with a verification error. Retry such a failure once read access or upstream availability is restored.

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

## Publish a Go library

For a public module with a root `go.mod`, use the usual release preparation and
tagging workflows. Leave `version_files` empty if the tag alone sets the version.
Copy [the library configuration](../examples/go-library/.goreleaser.yaml) and
adjust both file lists to match the repository. GoReleaser publishes metadata
and checksums. Skip build and distribution jobs and omit `artifact_pattern`
from the publish job.

Add this job alongside `publish`. Replace both placeholders with the same
merged release-infra commit SHA used by the publisher.

```yaml
  verify-module:
    needs: publish
    permissions:
      contents: read
    uses: curedbylethe/release-infra/.github/workflows/reusable-verify-go-module.yml@<SHA>
    with:
      tag: ${{ needs.publish.outputs.tag }}
      release_infra_ref: <SHA>
```

The job reads the module path from the tagged `go.mod` and requests that
version from `https://proxy.golang.org` in an empty module cache with the
public checksum database enabled. This request prompts indexing. The verifier
allows eight download attempts of up to 40 seconds each, 30 seconds apart.
It checks the returned path, version and both checksums. If propagation takes
longer, [retry verification](security-and-operations.md#github-release-published-go-proxy-verification-failed).
