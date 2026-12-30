# Architecture

This document describes how `release-infra` separates release responsibilities across `release-it`, `git-cliff`, GoReleaser OSS, and reusable GitHub Actions workflows, and summarizes the verified tool constraints behind each design choice.

## Pipeline flow

```mermaid
sequenceDiagram
    participant Dev as Maintainer
    participant CLI as bin/release (release-it + pr_context)
    participant GH as GitHub PR / Protected Branch
    participant CI as Reusable Workflows
    participant GR as GoReleaser OSS
    participant Dist as Homebrew / npm

    Dev->>CLI: release-preview (read-only)
    CLI->>GH: Fetch PR metadata (GraphQL, fail-closed)
    CLI-->>Dev: Rendered Keep a Changelog preview + diagnostics

    Dev->>CLI: release patch|minor|major|<version>
    CLI->>GH: Validate clean tree, sync, tag absent, fetch PRs
    CLI->>CLI: release-it updates version files + splices CHANGELOG.md
    CLI->>GH: Push release/vX.Y.Z PR (pr mode) or commit + tag (direct mode)

    GH->>CI: Release PR merged -> reusable-tag-release.yml
    CI->>GH: Verify version files + CHANGELOG.md, push annotated tag
    CI->>CI: Native language build adapters + smoke tests (optional)
    CI->>GR: reusable-publish-goreleaser.yml (--release-notes from CHANGELOG.md)
    GR->>GH: Publish GitHub Release + assets + SHA256SUMS
    CI->>Dist: Open Homebrew tap PR / npm publish --provenance
```

## Verified tool boundaries

| Tool and pinned version | Verified capability or constraint | Design impact |
| :---------------------- | :-------------------------------- | :------------ |
| `git-cliff` `2.14.2` | `commit.github` omits `pr_body`. `--from-context` requires all five remote objects (`github`, `gitlab`, `gitea`, `bitbucket`, `azure_devops`) on commits and releases, omits `statistics` (null fails deserialization), and requires `RemoteContributor` objects in `contributors`. | `scripts/release_infra/pr_context.py` collects PR metadata along `git log --first-parent`, places body-extracted fields in `commit.extra`, and invokes `git-cliff --from-context`. |
| `release-it` `21.3.0` + `@release-it/bumper` `8.0.1` | Requires Node.js 22+. Enforces strict CLI flags. Supports disabling `github.release`, `gitlab.release`, and `npm.publish` while running `after:bump` hooks. | `scripts/release_infra/cli.py` passes the explicitly resolved semver version string to `release-it` and forces release publishing off. Version files are updated via `scripts/release_infra/version_files.py`. |
| GoReleaser OSS `v2.20.6` | `brews` is deprecated since v2.10 in favor of `homebrew_casks`. `changelog.disable: true` ignores `--release-notes`. `builds: [{ skip: true }]` with `checksum.extra_files` and `release.extra_files` works in OSS. | Keep `changelog.disable: false` and always pass `--release-notes`. Use GoReleaser OSS natively for standard Go CLIs and prebuilt publishing for Rust, Swift/macOS, Node.js, and custom Go build adapters. |
| GitHub Actions `workflow_call` | Reusable workflows run in the caller context and inherit the caller's `GITHUB_TOKEN` ceiling. Tag pushes made with `GITHUB_TOKEN` do not trigger `on: push: tags`. | `reusable-tag-release.yml` accepts optional `RELEASE_TOKEN` and emits `tag` and `version` outputs so callers chain `reusable-publish-goreleaser.yml` directly. |

## GoReleaser OSS vs Pro matrix

| Feature | GoReleaser OSS (`v2.20.6`) | Handling in `release-infra` |
| :------ | :------------------------- | :-------------------------- |
| Native Go cross-builds and archives | Supported | `configs/goreleaser/go.yaml` and `examples/go-cli/` |
| `homebrew_casks` (standard PR mode) | Supported | `examples/go-cli/.goreleaser.yaml` (`repository.pull_request`) |
| `homebrew_casks.alternative_names` / `.app` | Pro-only | Not used |
| `brews` (Formula generator) | Deprecated | Replaced by `scripts/release_infra/homebrew_tap.py` |
| `winget` pipe (portable zip/binary) | Supported (MSI/NSIS modes are Pro-only) | Not used in the release path; `scripts/release_infra/winget_manifest.py` + `reusable-distribute-winget.yml` submit independently after publish so WinGet failures never invalidate a published release |
| `builder: prebuilt` | Pro-only | Replaced by `builds: [{ skip: true }]` plus `checksum.extra_files` and `release.extra_files` |
| Native macOS `notarize` and `app_bundles` | Pro-only | Handled on macOS runners in `.github/workflows/reusable-build-swift.yml` |
| Rust native matrix with system deps/secrets | Partial (`zigbuild`/`cross`) | Handled on native runners in `.github/workflows/reusable-build-rust.yml` |

## Workspace isolation

Reusable workflows check out the caller repository into `repo/` and `curedbylethe/release-infra` into sibling `tooling/`. Staged build artifacts download into sibling `dist-stage/`, referenced by GoReleaser through `RELEASE_STAGE_DIR`. This keeps the caller repository's working tree clean even when consumer `.gitignore` files omit `dist-stage/`.

## Key architectural decisions

| ID | Summary |
| :- | :------ |
| `D-1` | Collect PR metadata in Python 3 stdlib (`pr_context.py`) and render via `git-cliff --from-context` rather than native `--github-repo`. |
| `D-2` | Use GoReleaser OSS `v2.20.6` as sole GitHub Release publisher (`go` native builds and `builds: [{ skip: true }]` with `extra_files` and `--release-notes`). Never use `gh release create` or `gh release edit`. |
| `D-3` | Support both GoReleaser OSS `homebrew_casks` and `scripts/release_infra/homebrew_tap.py` for source-tarball formulas, git-tag formulas, and multi-arch casks compatible with `homebrew-tap`. |
| `D-4` | Support `--mode pr` (protected branches) and `--mode direct`, chaining `reusable-tag-release.yml` outputs directly into publishing to avoid `GITHUB_TOKEN` anti-recursion limits. |
| `D-5` | Implement a shell-independent Python 3 stdlib CLI (`bin/release`, `bin/release-preview`) wrapping exact-pinned `release-it@21.3.0`, with optional `shell/release.zsh` helpers. |
| `D-6` | Distribute to WinGet as portable zips only, via a separate post-publish reusable workflow and stdlib manifest generator submitting PRs to microsoft/winget-pkgs through a maintainer fork (not GoReleaser's in-release `winget` pipe), keeping winget-pkgs approval independent of release completion. |

## Core modules

- `scripts/release_infra/pr_context.py` — first-parent Git walk, GraphQL PR lookup, metadata parsing, `git-cliff` rendering.
- `scripts/release_infra/changelog_splice.py` — history-preserving `CHANGELOG.md` splicing with `[Unreleased]` guards.
- `scripts/release_infra/extract_notes.py` — extracts one version section plus referenced link definitions for GoReleaser `--release-notes`.
- `scripts/release_infra/version_files.py` — updates and verifies `plain`, `json`, `toml`, `plist`, and `regex` version files.
- `scripts/release_infra/cli.py` — implements `preview` and `release` subcommands and enforces separation-of-concerns overrides on `release-it`.
- `scripts/release_infra/release_guard.py` — validates tag syntax, ancestry, version files, changelog presence, and remote release state.
- `scripts/release_infra/homebrew_tap.py` — updates tarball formulas, git-tag formulas, and casks idempotently while stripping stale `bottle do` blocks.
- `scripts/release_infra/winget_manifest.py` — generates, validates, and submits portable-ZIP WinGet manifests to a winget-pkgs fork idempotently. See [WinGet distribution](winget-distribution.md).
