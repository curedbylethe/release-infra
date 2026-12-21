# PR metadata contract

`scripts/release_infra/pr_context.py` collects merged pull request metadata along first-parent history and feeds it to `git-cliff` via `configs/cliff.toml`. This keeps changelogs user-facing while leaving version selection strictly manual.

## Deterministic commit and merge handling

| History event | Handling | Category / outcome |
| :------------ | :------- | :----------------- |
| Squash merge commit | Resolved via GraphQL `associatedPullRequests(first: 10)` | One PR entry (`source_kind: "squash"`) |
| Merge commit | Branch commits excluded by `git log --first-parent` | One PR entry (`source_kind: "merge"`) |
| Rebase-and-merge commits | Deduplicated by `pr_number` across commits in range | One PR entry (`source_kind: "rebase"`) |
| Release commit matching `^chore(\(release\))?: (release | prepare release )?v[0-9]` | Skipped automatically | Not listed in changelog |
| Direct commit without PR | Retained with short SHA and author | `Other Changes` (`source_kind: "direct"`) plus preview warning |
| Unlabeled PR | Retained using title prefix fallback if recognized, else `Other Changes` | Never dropped; emits preview warning |
| Missing `GITHUB_TOKEN`, HTTP 401/403/404/429/5xx, GraphQL error, or invalid repo/SHA | Fails closed with non-zero exit | No partial changelog generated |
| Explicit `--offline-fallback` on preview | Allowed only when `--strict` is false | Renders warning banner inside preview output |
| `--offline-fallback` with `--strict` | Rejected | Non-zero exit |

## PR title and body parsing

`pr_context.py` reads the PR title and optional Markdown sections from the PR body. HTML comments and placeholder values (`N/A`, `none`, `_None_`, `- none`, `TBD`, `TODO`) are stripped.

| PR body heading (case-insensitive) | Extracted field | Fallback when absent or empty |
| :--------------------------------- | :-------------- | :---------------------------- |
| `## Release notes`, `## Changelog`, or `## Summary` | Bullet summary text (`extra.pr_summary`) | PR title with optional conventional prefix stripped |
| `## Breaking changes`, `## Breaking change`, `## Breaking`, or `BREAKING CHANGE:` line | Breaking detail (`extra.breaking_notes`) and breaking flag | No breaking bullet |
| `## Migration`, `## Migration notes`, `## Upgrade notes`, or `## How to migrate` | Indented `**Migration:**` sub-bullet (`extra.migration_notes`) | Omitted |

## Label taxonomy and precedence

Sections render in fixed Keep a Changelog order:

1. `Breaking Changes` — triggered by label (`breaking-change`, `breaking`, `kind:breaking`), populated `## Breaking changes` / `BREAKING CHANGE:`, or `!:` in PR title.
2. `Security` — `kind:security`, `security`.
3. `Added` — `kind:feature`, `feature`, `enhancement`, `feat`.
4. `Changed` — `kind:changed`, `changed`.
5. `Performance` — `kind:performance`, `performance`, `perf`.
6. `Deprecated` — `kind:deprecated`, `deprecated`.
7. `Removed` — `kind:removed`, `removed`.
8. `Fixed` — `kind:fix`, `fix`, `bug`.
9. `Documentation` — `kind:docs`, `docs`, `documentation`.
10. `Other Changes` — fallback for unlabeled PRs and direct commits.

The first matching group in this list wins when several labels match. Repositories may supply a custom `label_map` object in `.release-infra.json`. Map labels to the exact group names above. Unknown groups fail validation. A label mapped to `Breaking Changes` also triggers the breaking-change exclusion check.

## Contributor attribution

Entries display `by @<login>` for human PR authors. Bot accounts (`dependabot[bot]`, `renovate[bot]`, `github-actions[bot]`) are omitted from inline PR attribution by default (and `configs/cliff.toml` restricts the Git `author.name` fallback to direct commits without an associated PR).

## Exclusion rules

Exclude non-user-facing PRs using any of:

- Labels: `changelog:skip`, `skip-changelog`, `no-changelog`, `skip-release-notes`
- Body marker: `<!-- changelog:skip -->`
- Body line: `Changelog: none`

Body exclusion markers and `BREAKING CHANGE:` directives apply outside fenced code blocks.

If a PR combines an exclusion marker with any breaking-change signal, `pr_context.py` fails closed and refuses to skip it.

## Independence from version selection

PR categories, labels, and breaking-change declarations only group changelog entries. They never choose or bump the release version.

## Customizing `cliff.toml`

Set `"cliff_config": "path/to/cliff.toml"` in `.release-infra.json` to override [`configs/cliff.toml`](../configs/cliff.toml). Keep the `## [Unreleased]` conditional heading and `extra.offline_fallback` warning block when writing a custom template.
