#!/usr/bin/env bash
#
# prepare-workspace.sh - reconstruct the Forge workspace around this checkout.
#
# OmniRank is a Forge thin shell: Cargo.toml depends on `../forge`, and forge
# depends on `../../nosql_orm`. A checkout of this repository alone therefore
# cannot build. This script lays the two engine repositories out beside it:
#
#   <workspace>/
#   |-- OmniRank/    this repository (the checkout that runs the script)
#   |-- forge/       cloned at FORGE_REF
#   `-- nosql_orm/   cloned at NOSQL_REF
#
# Environment (all optional):
#   WS_DIR                          workspace root
#                                   (default: the parent of this checkout)
#   FORGE_REF, NOSQL_REF            commits to check out
#                                   (default: ci/pinned-refs.env)
#   FORGE_REPO_URL, NOSQL_REPO_URL  remotes (default: ci/pinned-refs.env)
#   FORGE_CHECKOUT_TOKEN            token for private engine repositories.
#                                   Handed to git as a per-command header;
#                                   never written to a file or printed.
#
# The script is idempotent and never destructive: a directory already at the
# requested commit is reused, and an existing checkout at another commit is a
# loud error instead of being reset.

set -euo pipefail

repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
ws_dir=${WS_DIR:-$(dirname -- "$repo_dir")}
ws_dir=$(cd -- "$ws_dir" && pwd -P)
pinned=$repo_dir/ci/pinned-refs.env

note() { printf 'prepare-workspace: %s\n' "$*" >&2; }
die() {
  note "$*"
  exit 2
}

# Defaults from the pinned file fill only unset variables: the environment
# always wins, and an empty value counts as unset.
if [[ -f $pinned ]]; then
  while IFS='=' read -r key value; do
    [[ $key =~ ^[A-Z_][A-Z0-9_]*$ ]] || continue
    [[ -n ${!key:-} ]] && continue
    export "$key=$value"
  done <"$pinned"
fi

: "${FORGE_REF:?FORGE_REF is not set and ci/pinned-refs.env does not define it}"
: "${NOSQL_REF:?NOSQL_REF is not set and ci/pinned-refs.env does not define it}"
FORGE_REPO_URL=${FORGE_REPO_URL:-https://github.com/rusnakdima/forge.git}
NOSQL_REPO_URL=${NOSQL_REPO_URL:-https://github.com/rusnakdima/nosql_orm.git}

[[ -f $repo_dir/schemas_db/omnirank/manifest.json ]] ||
  die "no app content at $repo_dir/schemas_db/omnirank/manifest.json"

# git with the optional checkout token. `http.extraheader` is scoped to the
# one command, so the credential never lands in a git config file on disk.
git_net() {
  if [[ -n ${FORGE_CHECKOUT_TOKEN:-} ]]; then
    local auth
    auth=$(printf 'x-access-token:%s' "$FORGE_CHECKOUT_TOKEN" | base64 | tr -d '\n')
    git -c "http.extraheader=AUTHORIZATION: basic $auth" "$@"
  else
    git "$@"
  fi
}

checkout_ref() { # <label> <url> <ref> <dir>
  local label=$1 url=$2 ref=$3 dir=$4 head
  if [[ -e $dir ]]; then
    git -C "$dir" rev-parse --is-inside-work-tree >/dev/null 2>&1 ||
      die "$dir exists and is not a git checkout; refusing to touch it"
    head=$(git -C "$dir" rev-parse HEAD)
    if [[ $head == "$ref" ]]; then
      note "$label already checked out at $ref ($dir)"
      return
    fi
    die "$dir is at $head, not $ref; move it away or set $label to a matching ref"
  fi
  note "cloning $url -> $dir"
  git_net clone --quiet --filter=blob:none --no-checkout "$url" "$dir"
  if ! git -C "$dir" cat-file -e "$ref^{commit}" 2>/dev/null; then
    note "fetching $ref from $url"
    git_net -C "$dir" fetch --quiet origin "$ref" ||
      die "$label=$ref is not available from $url"
    git -C "$dir" cat-file -e "$ref^{commit}" 2>/dev/null ||
      die "$label=$ref is not available from $url"
  fi
  git -C "$dir" -c advice.detachedHead=false checkout --quiet "$ref"
  note "$label ready at $ref ($dir)"
}

checkout_ref FORGE_REF "$FORGE_REPO_URL" "$FORGE_REF" "$ws_dir/forge"
checkout_ref NOSQL_REF "$NOSQL_REPO_URL" "$NOSQL_REF" "$ws_dir/nosql_orm"

note "workspace ready: $ws_dir"
