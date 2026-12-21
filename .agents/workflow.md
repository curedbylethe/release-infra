# Repository Workflow Overlay

## Tracker

- Forge: GitHub (`curedbylethe/release-infra`), CLI `gh`.
- Labels: use existing repository labels (`enhancement`, `bug`, `documentation`); record kind and priority (`P0`–`P3`) in the issue body when no matching label exists.

## Verification

- Gate: `./scripts/verify.sh`
- Fast loop: `python3 -m unittest discover -s tests -v`
- Outside gate: live GitHub release publishing and cross-repo tap pull request creation against production repositories.

## Review rules

- Python scripts under `scripts/` and `tests/` import Python 3 standard library modules only.
- Every GitHub Action reference is pinned to a full 40-hex commit SHA with a version comment.
- GoReleaser is the sole publisher of GitHub Releases; never use `gh release create` or `gh release edit` in workflows or scripts.
- No secrets, tokens, or local absolute home paths in tracked files or tests.

## Docs

- `README.md`
- `docs/`
- `templates/agents/workflow-release-sections.md`
- Prose feedback: Vale, Engentic baseline

## Design

- Design: none

## Conventions

- Branch prefixes: `feat/`, `fix/`, `chore/`, `refactor/`, `docs/`, `test/`.
- Commit style: Conventional Commits (`feat:`, `fix:`, `chore:`, `refactor:`, `docs:`, `test:`), imperative mood, no issue numbers or keys in commit messages.

## Outward actions

- Do not merge PRs, publish releases, push to `main` after bootstrap without authorization, or modify consumer repositories.
