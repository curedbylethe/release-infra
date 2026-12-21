# Consumer onboarding evaluation

Read-only evaluation of five representative consumer repositories and `curedbylethe/homebrew-tap`. No files in those repositories were modified.

## Summary matrix

| Repository | Language / packaging | Current version source | Current `CHANGELOG.md` | Current publisher | Recommended `release-infra` path | Effort |
| :--------- | :------------------- | :--------------------- | :--------------------- | :---------------- | :--------------------------------- | :----- |
| `Engentic` | Go CLI | `VERSION` (`0.7.0`) | Keep a Changelog with `## [Unreleased]` | `gh release create` | `examples/go-cli/` + `reusable-distribute-homebrew.yml` (`tarball-formula`) | Low |
| `hypomnema` | Zero-dep Go CLI (`git-forge`) | None (tag-driven; `0.2.0`) | Unbracketed `## 0.2.0 - 2026-12-20` | `gh release create` | `examples/go-custom-reproducible/` + `reusable-distribute-homebrew.yml` (`tarball-formula`) | Low |
| `poros` | Swift/macOS `.app` + CLI symlink | `Info.plist` (`CFBundleShortVersionString`: `1.0.2`) | None (greenfield) | No release workflow (`macos.yml` only) | `examples/swift-macos/` + `reusable-distribute-homebrew.yml` (`git-formula`) | Medium |
| `televim` | Rust workspace | `Cargo.toml` (`0.17.0` with `x-release-please-version`) | Keep a Changelog without `[Unreleased]` | `release-please` + `gh release create` | `examples/rust-workspace/` + remove `release-please` | Medium–High |
| `booxd` | Go CLI (`CGO_ENABLED=0`, includes `android/arm64`) | None (tag-driven) | None (greenfield) | `gh release create` | `examples/go-custom-reproducible/` (or GoReleaser `goos: [android]` + `extra_files` for installers) | Low–Medium |

## Per-repository findings

### Engentic

- **Current state:** Uses `VERSION` (`0.7.0`), Keep a Changelog with `## [Unreleased]`, cross-builds darwin/linux/windows archives in `.github/workflows/release.yml`, runs `actions/attest`, smoke-tests Linux/macOS/Windows binaries, calls `gh release create`, and bumps `homebrew-tap/Formula/engentic.rb` via `TAP_TOKEN`.
- **Onboarding requirements:**
  - `.release-infra.json`: `version_files: [{"path": "VERSION", "type": "plain"}]`, `mode: "pr"`.
  - Existing `CHANGELOG.md` is preserved directly (`## [Unreleased]` layout).
  - Migrate archive building + `SHA256SUMS` + publishing to `reusable-publish-goreleaser.yml` with `examples/go-cli/.goreleaser.yaml` and `attest: true`.
  - Keep existing container/native smoke-test jobs wired before or after publishing (note: smoke tests before publishing require `reusable-build-go.yml` with `examples/go-custom-reproducible/.goreleaser.yaml`).
  - Switch tap bump step to `reusable-distribute-homebrew.yml` (`kind: tarball-formula`, `file_path: Formula/engentic.rb`). Keep `Formula/engentic.rb` because `homebrew-tap` builds bottles for macOS ARM64 and Linux x86-64.
  - Append `templates/agents/workflow-release-sections.md` to `.agents/workflow.md`.
- **Risks:** Preserving cross-OS container smoke tests before GoReleaser publishes requires keeping the custom build step rather than letting GoReleaser compile inside the publish job.

### Hypomnema

- **Current state:** Zero-dependency Go CLI (`cmd/git-forge`), unbracketed `CHANGELOG.md` (`## 0.2.0 - 2026-12-20`, `## 0.1.0`), deterministic `scripts/build-release.go` verified by double-build `diff -u dist/SHA256SUMS /tmp/dist-verify/SHA256SUMS`, `gh release create`, and `homebrew-tap/Formula/hypomnema.rb` (source tarball + `bottle do`).
- **Onboarding requirements:**
  - `.release-infra.json`: `version_files: []` (tag-driven), `mode: "pr"`.
  - `changelog_splice.py` preserves the unbracketed `0.2.0` and `0.1.0` history byte-for-byte; `extract_notes.py` reads both unbracketed and new bracketed sections.
  - Use `examples/go-custom-reproducible/` so `scripts/build-release.go` retains its double-build reproducibility check before `reusable-publish-goreleaser.yml` publishes. Remove `dist/SHA256SUMS` after the diff check so GoReleaser generates the canonical `SHA256SUMS`.
  - Use `reusable-distribute-homebrew.yml` (`kind: tarball-formula`, `file_path: Formula/hypomnema.rb`).
- **Risks:** Low. Preserves zero-third-party-Go invariant and reproducible build check.

### Poros

- **Current state:** Swift/macOS app (`Poros.app` + `poros-cli` symlink), version in `Info.plist` (`CFBundleShortVersionString` = `1.0.2`), no `CHANGELOG.md`, `build.sh` ad-hoc signs with `CODESIGN_IDENTITY=-`, `.github/workflows/macos.yml` runs on `macos-15-intel` (because `macos-latest` queued), and `homebrew-tap/Formula/poros.rb` uses `url ...git`, `tag:`, `revision:`, and `bottle do`.
- **Onboarding requirements:**
  - `.release-infra.json`: `version_files: [{"path": "Info.plist", "type": "plist", "key": "CFBundleShortVersionString"}]`, `mode: "pr"`.
  - First release creates and stages `CHANGELOG.md` automatically via greenfield splicing.
  - Use `examples/swift-macos/` with `runner: macos-15-intel` until ARM64 runner queuing is resolved; run `CODESIGN_IDENTITY=- ./build.sh` and `codesign --verify --strict --deep build/Poros.app`.
  - Add Developer ID / notarization secrets only when switching from ad-hoc signing to notarized distribution.
  - Use `reusable-distribute-homebrew.yml` (`kind: git-formula`, `file_path: Formula/poros.rb`). Because `reusable-distribute-homebrew.yml` dereferences `refs/tags/${TAG}` via `git ls-remote`, retries record the right commit SHA.
- **Risks:** Interactive AppKit drag-and-drop stays a manual pre-release check outside CI; switching `poros.rb` to a Cask requires signed/notarized `.app` archives or explicit quarantine guidance.

### Televim

- **Current state:** Rust workspace with `Cargo.toml` (`version = "0.17.0" # x-release-please-version`), `release-please` (`release-please-config.json` + `.release-please-manifest.json`), `git-cliff 2.14.2` (`cliff.toml` + `scripts/release/splice-changelog.py`), `CHANGELOG.md` without `[Unreleased]`, native Linux (`ubuntu:22.04` container with `libdbus-1-dev` and `libasound2-dev`), macOS ARM64/Intel, and Windows MSVC builds, build-time secrets (`TELEGRAM_API_ID`, `TELEGRAM_API_HASH`), `ldd`/`otool`/`vtool` verification, and draft-then-publish `gh release create`/`gh release edit`.
- **Onboarding requirements:**
  - Retire `release-please-config.json`, `.release-please-manifest.json`, and `# x-release-please-version` comment so version selection becomes strictly explicit.
  - `.release-infra.json`: `version_files: [{"path": "Cargo.toml", "type": "toml", "section": "workspace.package", "key": "version", "post_update_cmd": ["cargo", "update", "-p", "televim", "--precise", "{version}"]}]`.
  - `changelog_splice.py` preserves existing `CHANGELOG.md` entries directly (no `[Unreleased]` heading required).
  - Use `examples/rust-workspace/` with `reusable-build-rust.yml`, mapping `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` to `BUILD_SECRET_1` and `BUILD_SECRET_2` (or renaming inside `build_command`) and retaining `ldd`/`otool`/`vtool` checks in `smoke_command`.
  - Add a Windows runner entry (`windows-latest`, `x86_64-pc-windows-msvc`) to `matrix_json` with a PowerShell-compatible build/smoke command or keep a small Windows job feeding `artifact_pattern: release-assets-rust-*`.
- **Risks:** Highest migration effort because `televim` has a custom 548-line release workflow with cross-OS shell differences (`bash` vs `pwsh`) and `scripts/release/check-lock.py`.

### Booxd

- **Current state:** Go CLI (`CGO_ENABLED=0`), no `VERSION` file or `CHANGELOG.md`, 6 targets including `android/arm64`, QEMU `linux/arm64` and `readelf` Android smoke checks, `install.sh` and `install.ps1` uploaded alongside archives, `environment: release`, and `gh release create`/`gh release edit`.
- **Onboarding requirements:**
  - `.release-infra.json`: `version_files: []` (or add `VERSION`), `mode: "pr"`.
  - First release creates and stages `CHANGELOG.md` automatically.
  - Stage `install.sh`, `install.ps1`, and all 6 platform archives (including `android/arm64`) into `dist/` before calling `reusable-publish-goreleaser.yml` with `environment: release` and `examples/go-custom-reproducible/.goreleaser.yaml`.
  - Optionally add a Homebrew Formula or Cask if tap distribution is desired later.
- **Risks:** Preserving the `android/arm64` `readelf` check and `install.sh` local-directory smoke test requires keeping them inside the custom build adapter job before GoReleaser publishing.

## `homebrew-tap` compatibility

`curedbylethe/homebrew-tap` currently hosts three source-built formulas (`Formula/engentic.rb`, `Formula/hypomnema.rb`, `Formula/poros.rb`) with `bottle do ... end` blocks and has `.github/workflows/tests.yml` configured for both `brew test-bot --only-formulae` and `brew test-bot --only-casks`.

- Keep existing source-built tools on `reusable-distribute-homebrew.yml` (`tarball-formula` or `git-formula`), which strips stale `bottle do` blocks so tap CI rebuilds clean bottles.
- Use GoReleaser OSS `homebrew_casks` or `reusable-distribute-homebrew.yml` (`kind: cask`) when distributing prebuilt binary or `.app` casks under `Casks/`.
- No changes to `curedbylethe/homebrew-tap` are required before onboarding any consumer formula.
