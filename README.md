# release-infra

Centralized, reusable release infrastructure for Go, Rust, Swift/macOS, and Node.js repositories using `release-it`, `git-cliff`, GoReleaser OSS, and reusable GitHub Actions workflows.

## Separation of concerns

| Tool | Responsibility |
| :--- | :------------- |
| `release-it` (`21.3.0`) | Explicit version selection, version-file updates, release commits, Git tags, and pushes. Version selection never derives from commit types or PR categories. |
| `git-cliff` (`2.14.2`) | Renders Keep a Changelog entries from PR metadata collected along first-parent history by [`scripts/release_infra/pr_context.py`](scripts/release_infra/pr_context.py). |
| GoReleaser OSS (`v2.20.6`) | Sole publisher of GitHub Releases, `SHA256SUMS`, and GoReleaser-managed Homebrew casks. Never uses `gh release create` or `gh release edit`. |
| GitHub Actions | Orchestrates validation, native language builds, smoke tests, publishing, and downstream distribution via reusable `workflow_call` workflows. |

## Prerequisites

- Python 3.9+ (standard library only)
- Node.js 22+ and `npm` (for pinned `release-it@21.3.0` and `@release-it/bumper@8.0.1`)
- `git-cliff` `2.14.2`
- `goreleaser` `v2.20.6` (for publishing and config checks)
- `GITHUB_TOKEN` (for fetching GitHub PR metadata in strict mode)

## Quickstart

Install the pinned Node tooling once in this repository:

```sh
npm ci
```

Preview unreleased changes without modifying repository state:

```sh
./bin/release-preview --repo /path/to/repo
./bin/release-preview minor --repo /path/to/repo
```

Run an explicit release (add `--dry-run` to validate without changing Git refs or files):

```sh
./bin/release patch --repo /path/to/repo --dry-run
./bin/release patch --repo /path/to/repo
./bin/release minor --repo /path/to/repo
./bin/release major --repo /path/to/repo
./bin/release 1.4.0 --repo /path/to/repo
```

For shorter interactive Zsh commands (`release-preview` and `release <patch|minor|major|version>`), source [`shell/release.zsh`](shell/release.zsh):

```zsh
source /path/to/release-infra/shell/release.zsh
```

The underlying CLI in [`bin/release`](bin/release) and [`bin/release-preview`](bin/release-preview) is POSIX `sh` over Python 3 standard library code and stays shell- and platform-independent.

Dry runs check the remote branch and tags without fetching. Fetch first if the local branch or tags are stale.

After GoReleaser publishes, the finalization job downloads the published checksums for attestation and distribution. See [release recovery](docs/security-and-operations.md#partial-failure-recovery-runbooks).

For a [public Go library](docs/onboarding-guide.md#publish-a-go-library), publish module metadata and checksums, then verify the exact tag through the Go module proxy.

## Repository onboarding overview

1. Add `.release-infra.json` and `.release-it.json` from [`templates/onboarding/`](templates/onboarding/).
2. Add caller workflows modeled on [`templates/onboarding/release-caller.yml`](templates/onboarding/release-caller.yml) and [`templates/onboarding/release-prep-caller.yml`](templates/onboarding/release-prep-caller.yml), pinned to a commit SHA on this repository’s default branch.
3. Copy a matching `.goreleaser.yaml` from [`examples/`](examples/).
4. Append the two sections in [`templates/agents/workflow-release-sections.md`](templates/agents/workflow-release-sections.md) to the consumer repository's `.agents/workflow.md`.

Enable the [workflow pin check](docs/onboarding-guide.md#validate-workflow-pins-in-pull-requests) in consumer PR CI before the caller workflows are used.

See [the onboarding guide](docs/onboarding-guide.md) for the full procedure and how release preparation preserves fenced examples in `CHANGELOG.md`.

## Documentation

- [Architecture](docs/architecture.md) — system design, verified tool boundaries, GoReleaser OSS vs Pro matrix, and architectural decisions.
- [PR metadata contract](docs/pr-metadata-contract.md) — PR titles, body sections, labels, breaking changes, migration notes, exclusions, and edge-case rules.
- [Security and operations](docs/security-and-operations.md) — protected branches, concurrency, credentials, cross-repo tap permissions, safe retries, and recovery runbooks.
- [WinGet distribution](docs/winget-distribution.md) — portable-ZIP manifests to microsoft/winget-pkgs via a maintainer fork, one-time setup, adoption, and troubleshooting.
- [Onboarding guide](docs/onboarding-guide.md) — step-by-step onboarding, developer CLI setup, and `.agents/workflow.md` integration.
- [Consumer onboarding evaluation](docs/consumer-onboarding-evaluation.md) — read-only assessment of Engentic, Hypomnema, Poros, Televim, and Booxd.

## Verification

Run the full local gate:

```sh
./scripts/verify.sh
```
