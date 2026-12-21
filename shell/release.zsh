# Optional Zsh helpers for release-infra.
# Source from ~/.zshrc after setting RELEASE_INFRA_HOME (defaults to the parent of this file).
#
#   source /path/to/release-infra/shell/release.zsh

typeset -g RELEASE_INFRA_HOME="${RELEASE_INFRA_HOME:-${0:A:h:h}}"

release-preview() {
  "${RELEASE_INFRA_HOME}/bin/release-preview" "$@"
}

release() {
  if (( $# == 0 )); then
    print -u2 "usage: release <patch|minor|major|version> [options]"
    return 2
  fi
  "${RELEASE_INFRA_HOME}/bin/release" "$@"
}

if (( $+functions[compdef] )); then
  _release_infra() {
    local -a args
    args=(
      '1:bump or version:(patch minor major)'
      '--mode[Release branch strategy]:mode:(pr direct)'
      '--dry-run[Run preflight and preview without modifying repository]'
      '--no-push[Commit locally without pushing]'
      '--no-pr[Push release branch without opening a pull request]'
      '--offline-fallback[Allow non-strict preview without GitHub API]'
    )
    _arguments -s $args
  }
  compdef _release_infra release
fi
