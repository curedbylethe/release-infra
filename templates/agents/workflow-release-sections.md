# Reusable `.agents/workflow.md` Release Sections

Copy the two sections below into a downstream repository's `.agents/workflow.md` file. Do not create additional Engentic skills for releasing.

---

## Release methodology

This repository uses the centralized `curedbylethe/release-infra` pipeline with strict separation of responsibilities:

- **`release-it`:** Explicit version selection, version-file updates, release commits, Git tags, and pushes. Version selection never derives from commit types or PR categories.
- **`git-cliff`:** Renders user-facing `CHANGELOG.md` entries from merged PR metadata collected along first-parent history (`scripts/release_infra/pr_context.py`).
- **GoReleaser:** Sole publisher of GitHub Releases, checksums (`SHA256SUMS`), and GoReleaser-managed cask artifacts. Do not call `gh release create` or `gh release edit` to publish releases.
- **GitHub Actions:** Orchestrates validation, native language builds, smoke tests, GoReleaser publishing, and downstream distribution (Homebrew Formula/Cask tap PRs, npm OIDC publishing).

Use full commit SHAs from the release-infra default branch for reusable workflows. Keep each `release_infra_ref` input aligned with its workflow SHA and require the workflow pin check in pull requests that update caller files.

### Maintainer release commands

- Preview unreleased changes without modifying repository state: `release-preview` (or `release-preview patch|minor|major|<version>`).
- Execute an explicit release: `release patch`, `release minor`, `release major`, or `release <version>`.
- On protected branches (`mode: "pr"`), `release` opens a `release/vX.Y.Z` pull request; merging it triggers tag creation and the GoReleaser publish pipeline.

### Single source of truth

`CHANGELOG.md` is the single source of truth for release notes. GitHub Releases publish the exact section matching the release tag. Existing manual history in `CHANGELOG.md` is preserved byte-for-byte on every release.

### Agent restrictions

Agents must not:

- Initiate releases, run `release` (except non-mutating `release-preview` or `--dry-run` when requested), run `release-it`, or run `goreleaser release`.
- Bump versions in manifests (`VERSION`, `package.json`, `Cargo.toml`, `Info.plist`, or equivalent).
- Create or push release tags (`v*`).
- Manually edit generated version sections in `CHANGELOG.md` unless explicitly instructed by the maintainer.
- Publish packages to Homebrew, npm, or GitHub Releases.

For release-readiness checks, use the existing read-only `/engentic-release` skill.

---

## Pull request writing

Pull requests feed automated changelog generation. Write PR titles and descriptions for users, not as implementation chronology. Keep PR bodies compatible with Engentic upstream hygiene rules (no local paths, plan IDs, Linear keys, or tool/skill names).

### PR title

- Use a concise, user-facing imperative summary describing the observable change.
- Avoid commit-by-commit lists or internal task IDs.

### PR body sections (lightweight and optional where noted)

```markdown
## Summary
What changed for users and why.

## Release notes
One concise user-facing sentence (or bullet) for CHANGELOG.md. Omit if the PR title is already clear and user-facing.

## Breaking changes
Describe incompatible behavior changes. Omit if none.

## Migration
State exact upgrade steps users must follow. Omit if none.
```

### Labels

Category labels map to Keep a Changelog sections for display grouping only:

| Label (or alias) | Changelog section |
| :--------------- | :---------------- |
| `breaking-change` (`breaking`, `kind:breaking`) | `Breaking Changes` |
| `kind:security` (`security`) | `Security` |
| `kind:feature` (`feature`, `enhancement`, `feat`) | `Added` |
| `kind:changed` (`changed`) | `Changed` |
| `kind:performance` (`performance`, `perf`) | `Performance` |
| `kind:deprecated` (`deprecated`) | `Deprecated` |
| `kind:removed` (`removed`) | `Removed` |
| `kind:fix` (`fix`, `bug`) | `Fixed` |
| `kind:docs` (`docs`, `documentation`) | `Documentation` |

Unlabeled PRs are never dropped; they appear in `Other Changes` with a preview warning.

### Breaking changes and migration notes

Declare a breaking change using any of:

- The `breaking-change` label,
- A populated `## Breaking changes` section or `BREAKING CHANGE:` line in the PR body, or
- A `!:` indicator in the PR title (for example, `feat!: drop legacy flag`).

Include exact upgrade steps under `## Migration` whenever a breaking change exists.

### Changelog exclusion rules

Exclude internal-only PRs (CI tweaks, refactors with zero user-visible effect, formatting) with any of:

- Label: `changelog:skip` (aliases: `skip-changelog`, `no-changelog`, `skip-release-notes`)
- Body marker: `<!-- changelog:skip -->`
- Body line: `Changelog: none`

Do not combine exclusion markers with a breaking-change signal. The changelog generator fails closed on that conflict.

### Version-selection independence

PR categorization and labels never determine the release version bump. A PR labeled `enhancement` or `kind:feature` does not imply a `minor` release, and a `breaking-change` label does not trigger a `major` release automatically. The maintainer always chooses `patch`, `minor`, `major`, or an exact version explicitly.
