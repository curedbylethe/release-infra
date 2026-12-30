# WinGet distribution

`reusable-distribute-winget.yml` submits portable-ZIP manifests to
[microsoft/winget-pkgs](https://github.com/microsoft/winget-pkgs) through a
maintainer fork. It runs as a separate job **after** GoReleaser publishes the
GitHub Release, so a WinGet failure never invalidates a published release;
re-run only that job to retry. Winget-pkgs approval stays independent of
release completion.

## Scope and boundary

- Portable distribution only: `InstallerType: zip` with
  `NestedInstallerType: portable` and a `PortableCommandAlias`. No MSI, no
  GUI installer, no custom PowerShell installer. Scoop and Chocolatey are out
  of scope.
- GoReleaser OSS can generate WinGet manifests natively (its `winget` pipe
  supports portable zip/binary in OSS; MSI/NSIS modes are Pro-only), but
  coupling submission to the GoReleaser release would break retry-after-publish
  and the separation above. release-infra therefore uses the canonical
  separate workflow plus `scripts/release_infra/winget_manifest.py`
  (stdlib only), mirroring `homebrew_tap.py`.
- Assets come from the already-published GitHub Release. Each declared asset
  must be a `.zip` whose SHA-256 appears in the release `SHA256SUMS`.
- Package identifiers follow `curedbylethe.<ProjectName>` (for example
  `curedbylethe.Engentic`), subject to winget-pkgs reviewer naming approval.

## One-time maintainer setup

1. Fork `microsoft/winget-pkgs` to the maintainer account (for example
   `curedbylethe/winget-pkgs`). Keep the fork synced with upstream `master`.
2. Sign the Microsoft CLA once per contributor at
   <https://cla.opensource.microsoft.com> (the CLA bot checks every
   winget-pkgs PR).
3. Create a fine-grained PAT scoped to the fork only, with
   **Contents: write** and **Pull requests: write**. Store it in each
   distributing repository as secret `WINGET_FORK_TOKEN`. A GitHub App
   (`WINGET_APP_ID` + `WINGET_APP_PRIVATE_KEY`, installed on the fork) is also
   accepted, but the PAT is the recommended credential for cross-repo PRs.
4. If no credential is configured, the job skips with a diagnostic instead of
   failing the published release (same behavior as Homebrew tap updates).

## Downstream adoption

Add a job chained after publishing. Asset names are the exact zip filenames
in `SHA256SUMS`; projects with custom adapters (such as Engentic, which ships
both a bare `.exe` and a `.zip` with the executable at the zip root) must name
the `.zip` assets only — the generator rejects non-zip assets.

```yaml
  winget:
    needs: publish
    uses: curedbylethe/release-infra/.github/workflows/reusable-distribute-winget.yml@<merged-release-infra-SHA> # pin to merged release-infra SHA
    with:
      tag: ${{ needs.publish.outputs.tag }}
      package_identifier: curedbylethe.Engentic
      publisher: curedbylethe
      package_name: Engentic
      command: engentic
      license: MIT
      short_description: "..."
      fork_repository: curedbylethe/winget-pkgs
      release_infra_ref: <merged-release-infra-SHA>
      amd64_asset: engentic_<version>_windows_amd64.zip
      arm64_asset: engentic_<version>_windows_arm64.zip
      checksums_artifact: checksums-${{ needs.publish.outputs.tag }} # optional; falls back to downloading SHA256SUMS from the release
    secrets:
      WINGET_FORK_TOKEN: ${{ secrets.WINGET_FORK_TOKEN }}
```

Minimal config is the required inputs above (`tag`, `package_identifier`,
`publisher`, `package_name`, `command`, `license`, `short_description`,
`fork_repository`, `release_infra_ref`) plus at least one of `amd64_asset`,
`arm64_asset`, or `single_asset` (+ `single_arch`). Optional locale fields:
`description`, `homepage`, `author`, `publisher_url`,
`publisher_support_url`, `license_url`, `moniker`, `tags`,
`release_notes_url`, `installation_notes`, `default_locale`, plus `exe_name`
and `nested_prefix` when the executable is not `<command>.exe` at the zip root.

First-time packages and version updates both open a PR (branch
`winget-<package>-v<version>`, title `New package: ...` for a first version,
otherwise `<identifier> <version>`), because winget-pkgs applies extra
validation to new packages. Submission is idempotent: an unchanged manifest
set is a no-op, an existing branch/PR is reused, and the job serializes per
fork + package (`cancel-in-progress: false`).

The base Go configs (`configs/goreleaser/go.yaml`,
`examples/go-cli/.goreleaser.yaml`) build `windows/arm64` zips by default;
projects that must opt out can re-add a `builds[].ignore` entry for
`windows/arm64`.

## Generated manifests

Three files per version under
`manifests/<first-letter>/<Publisher>/<Package>/<version>/` in the fork:
`<identifier>.yaml` (version), `<identifier>.installer.yaml` (zip/portable
installers, `UpgradeBehavior: uninstallPrevious`, schema `1.28.0`), and
`<identifier>.locale.<locale>.yaml`. Windows `amd64` maps to `x64`; `arm64`
maps to `arm64`. The generator validates its own output (checksums match
`SHA256SUMS`, HTTPS URLs) before pushing, and `winget validate` runs in
`.github/workflows/winget-windows-validation.yml`.

## Windows validation workflow

`.github/workflows/winget-windows-validation.yml` runs on `windows-latest`:

- Pull requests touching the generator/tests/workflows: generate manifests
  from the latest `curedbylethe/Engentic` release (override via
  `workflow_dispatch` inputs) and run `winget validate` plus an
  architecture-selection assertion for the runner.
- `workflow_dispatch` with `run_install: true`: additionally installs from
  the local manifest, smokes the command in a fresh shell (PATH refreshed
  from the registry), installs a version-bumped manifest to exercise
  upgrade, then uninstalls and asserts the command no longer resolves.

## Engentic note

`engentic install` installs rules/skills into harnesses; it does not
self-install the binary (`--link-bin` is refused in the standalone binary).
WinGet owns the binary lifecycle (install, upgrade via
`uninstallPrevious`, uninstall). Downstream code must not copy a second
binary onto PATH or self-update the executable.

## User instructions (recommended Windows README text)

```powershell
winget install --id curedbylethe.Engentic
engentic --version   # open a fresh terminal first
winget upgrade --id curedbylethe.Engentic
winget uninstall --id curedbylethe.Engentic
```

## Troubleshooting

| Symptom | Fix |
| :------ | :-- |
| Job skipped with "WinGet manifest submission skipped" | Configure `WINGET_FORK_TOKEN` (or the App secrets) in the distributing repo. The GitHub Release is unaffected. |
| `gh pr create failed: ...` | Check the PAT scopes (Contents + Pull requests write on the fork), fork sync state, and that the CLA is signed for the token's account. Re-run only the `winget` job. |
| `asset ... not in SHA256SUMS` | Name the exact `.zip` filename from the release `SHA256SUMS`; bare `.exe` assets are rejected. |
| `winget-pkgs` validation bot rejects the PR | Read the bot comment on the PR (usually locale fields such as `ShortDescription`, `License`, or installer SHA mismatch). Fix the workflow inputs, re-run the job; the branch/PR is reused. |
| Command not found after install | Open a fresh terminal (WinGet updates the user PATH). Portable aliases live in the WinGet links directory. |
| Duplicate or old version installed | `winget list --id <identifier>`; upgrade/uninstall by id, not by deleting files. |
