# Security and operations

This guide covers protected branches, permissions, credentials, concurrency, duplicate-release prevention, and recovery runbooks.

## Protected branch modes

| Mode | Behavior | Recommended for |
| :--- | :------- | :-------------- |
| `pr` (default) | Creates `release/vX.Y.Z`, bumps version files, splices `CHANGELOG.md`, commits without tagging, pushes branch, and opens a release PR. Merging triggers `reusable-tag-release.yml`, which tags the merge commit after verifying its ancestry. | Protected `main` branches |
| `direct` | Bumps version files, splices `CHANGELOG.md`, commits, creates annotated tag `vX.Y.Z`, and pushes both atomically. | Unprotected repositories |

Both modes fail if the working tree is dirty, if the requested tag already exists locally or on `origin`, or if local `HEAD` does not match `origin/<default_branch>` (unless `--no-fetch` is explicitly passed for offline testing).

### Avoiding the `GITHUB_TOKEN` anti-recursion trap

GitHub Actions does not trigger `on: push: tags` workflows for tags pushed using the default `GITHUB_TOKEN`. `release-infra` supports two safe patterns:

1. **Scoped `RELEASE_TOKEN`:** The [onboarding template](../templates/onboarding/release-prep-caller.yml) requires a fine-grained PAT or a GitHub App installation token scoped to the consumer repository with `Contents: write` and `Pull requests: write`. The tag push triggers the matching release workflow, including its build and distribution jobs.
2. **Direct workflow chaining:** Custom callers can use `GITHUB_TOKEN` for tagging and pass `needs.tag.outputs.tag` to the appropriate build, publish, and distribution jobs. Keep one publish path per tag.

## Permissions and credential matrix

Every workflow sets top-level `permissions: contents: read`, uses `persist-credentials: false` on read-only checkouts, and elevates permissions only on the specific job that requires them.

| Workflow | Job permissions | Optional or required secrets |
| :------- | :-------------- | :--------------------------- |
| `reusable-prepare-release.yml` | `contents: write`, `pull-requests: write` | `RELEASE_TOKEN` (optional, falls back to `github.token`) |
| `reusable-tag-release.yml` | `contents: write` | `RELEASE_TOKEN` (optional, falls back to `github.token`) |
| `reusable-verify-go-module.yml` | `contents: read` | None |
| `reusable-build-go.yml` | `contents: read` | None |
| `reusable-build-rust.yml` | `contents: read` | `BUILD_SECRET_1`, `BUILD_SECRET_2` (optional) |
| `reusable-build-swift.yml` | `contents: read` | `MACOS_CERT_P12_BASE64`, `MACOS_CERT_PASSWORD`, `APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD` (optional; keychain deleted in `always()` step) |
| `reusable-build-node.yml` | `contents: read` | None |
| `reusable-publish-goreleaser.yml` | `contents: write`, `id-token: write`, `attestations: write` | `HOMEBREW_TAP_TOKEN` (only when GoReleaser `homebrew_casks` pushes directly) |
| `reusable-distribute-homebrew.yml` | `contents: read` | `TAP_APP_ID` + `TAP_APP_PRIVATE_KEY` (preferred short-lived token) or `HOMEBREW_TAP_TOKEN` (fine-grained PAT scoped to tap repo: `Contents: write`, `Pull requests: write`) |
| `reusable-distribute-npm.yml` | `contents: read`, `id-token: write` | None with OIDC trusted publishing (`use_oidc: true`, default `node_version: "24"` / npm >= 11.5.1; first-time packages need one initial publish before enabling Trusted Publishers), or `NPM_TOKEN` when `use_oidc: false` |
| `reusable-distribute-winget.yml` | `contents: read` | `WINGET_FORK_TOKEN` (fine-grained PAT scoped to the winget-pkgs fork: `Contents: write`, `Pull requests: write`) or `WINGET_APP_ID` + `WINGET_APP_PRIVATE_KEY` (App installed on the fork) |

If neither tap App secrets nor `HOMEBREW_TAP_TOKEN` is configured, `reusable-distribute-homebrew.yml` skips tap PR creation with a diagnostic message instead of failing the published release. Likewise, if neither fork credential is configured, `reusable-distribute-winget.yml` skips WinGet manifest submission with a diagnostic instead of failing the published release.

## Concurrency and duplicate-release prevention

- Prepare and tag workflows serialize per repository (`cancel-in-progress: false`).
- Publish workflows serialize per repository and tag (`cancel-in-progress: false`).
- Homebrew updates serialize per tap repository and package (`cancel-in-progress: false`).
- WinGet submissions serialize per fork repository and package identifier (`cancel-in-progress: false`).
- `scripts/release_infra/release_guard.py` queries the GitHub Releases API (`GET /repos/{owner}/{repo}/releases/tags/{tag}`) before GoReleaser runs:
  - HTTP `404` (`absent_or_draft`): GitHub returns `404` for both absent and draft releases; safe to proceed because GoReleaser sets `replace_existing_draft: true` and `replace_existing_artifacts: true`.
  - Existing published release (`draft: false`): fails closed to prevent overwriting immutable release assets.
  - Any HTTP error or unreachable API: fails closed.

## Partial failure recovery runbooks

### Release PR merged, tag missing or publish failed

1. Inspect the failed workflow run logs.
2. If the tag exists on `origin` and no published GitHub Release exists yet, re-run the release workflow via `workflow_dispatch` with `tag: vX.Y.Z` (or re-run failed jobs in GitHub Actions).
3. If the tag was created on a draft release, retrying `reusable-publish-goreleaser.yml` safely replaces the draft assets and checksums.
4. For `git-formula` Homebrew retries, `reusable-distribute-homebrew.yml` resolves the dereferenced commit SHA of `refs/tags/${TAG}` via `git ls-remote`, never `github.sha`, so retrying an older tag records the correct revision.

### GitHub Release published, finalization failed

1. Confirm that the published release includes `SHA256SUMS`.
2. Fix the cause of the checksum download, attestation, or artifact upload failure.
3. Select **Re-run failed jobs** in the original workflow run. The `finalize` job downloads the published checksums and uploads the checksums artifact after any required attestation. Distribution jobs can then run. GitHub Actions reuses the successful publish job.

### GitHub Release published, Go proxy verification failed

Confirm that the tag and release exist. Check the module path and major version
in the tagged `go.mod` and inspect the download error. If the proxy is still
indexing, wait and select **Re-run failed jobs** on the original release run.
Only the read-only verifier needs to run again. A verification failure leaves
the GitHub Release intact. Never republish, move or delete the tag. Investigate
checksum mismatches before proceeding. A correction to published module
contents requires a new version.

### GitHub Release published, Homebrew tap PR failed

1. Do not delete or recreate the published GitHub Release.
2. Fix the tap credential or formula error. A cask with architecture-specific checksums needs a digest for each declared architecture. The checksum declaration accepts either key order and allows Ruby comments between entries.
3. Re-run only the `homebrew` job in GitHub Actions. `homebrew_tap.py` fetches and checks out any existing `bump-<name>-v<version>` branch before writing the updated file and reuses any existing open PR.

### GitHub Release published, WinGet manifest PR failed

1. Do not delete or recreate the published GitHub Release; winget-pkgs approval is independent of release completion.
2. Fix the fork credential, asset name, or locale-field error (see [WinGet distribution](winget-distribution.md#troubleshooting)). A declared asset must be a `.zip` present in `SHA256SUMS`.
3. Re-run only the `winget` job. `winget_manifest.py` reuses any existing `winget-<package>-v<version>` branch and open PR, and is a no-op when the manifests are unchanged.

### GitHub Release published, npm publish failed

1. Verify the packed tarball version matches the release tag.
2. Re-run only the `npm` job. If the version already exists on npm, bump a new explicit patch version rather than overwriting a published release.

## Pinning policy

- Pin every third-party GitHub Action in `.github/workflows/*.yml`, `templates/`, and `examples/` to a full 40-hex commit SHA with a `# vX.Y.Z` comment.
- Pin downstream caller references (`uses: curedbylethe/release-infra/...` and `release_infra_ref`) to the same full 40-hex commit SHA on the release-infra default branch. Run the [PR pin check](onboarding-guide.md#validate-workflow-pins-in-pull-requests) to verify ancestry, reusable workflow declarations, and input alignment.
- Pin `release-it` (`21.3.0`) and `@release-it/bumper` (`8.0.1`) to exact versions in `package.json` and `package-lock.json`.
- Pin `git-cliff` (`2.14.2`) and `goreleaser` (`v2.20.6`) in CI workflows.
- `tests/test_examples_and_templates.py` enforces full 40-hex SHA pinning and blocks `gh release create` / `gh release edit` across all workflows.
