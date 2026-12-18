#!/usr/bin/env bash
#
# setup-github.sh - publish this repository to GitHub and configure the
# Actions secrets its release workflows consume.
#
# What it does, in order (every step is idempotent):
#   1. makes sure the checkout is a git repository with at least one commit;
#   2. creates the public repository (default: rusnakdima/OmniRank) if it
#      does not exist, adds `origin` and pushes the current branch;
#   3. optionally forks the repository into an organization (--org);
#   4. sets Actions secrets from your keys file (KEY=VALUE lines, multi-line
#      values allowed). Values are piped to `gh secret set` on stdin; they are
#      never printed, logged or written anywhere.
#
# Requirements: git, and gh (https://cli.github.com/) authenticated with
# `gh auth login` (repo scope) for everything except --dry-run.
#
# Usage:
#   scripts/setup-github.sh --keys-file ~/GithubActionKeys.txt
#   scripts/setup-github.sh --keys-file ~/GithubActionKeys.txt --org my-org
#   scripts/setup-github.sh --dry-run --keys-file ~/GithubActionKeys.txt
#
# The keys file is yours: keep it outside the repository. This script never
# copies it. Secrets consumed by the workflows: ANDROID_KEY_BASE64,
# ANDROID_KEY_ALIAS and ANDROID_KEY_PASSWORD (the Android release signing
# key; the keystore password is taken to be ANDROID_KEY_PASSWORD), and the
# optional FORGE_CHECKOUT_TOKEN when forge/nosql_orm are private.

set -euo pipefail

owner=${GITHUB_OWNER:-rusnakdima}
repo_name=${GITHUB_REPO:-OmniRank}
org=""
keys_file=${GITHUB_ACTION_KEYS_FILE:-}
keys_filter=""
secrets_repo=""
branch=""
dry_run=0
do_push=1
allow_init=0
commit_message="Initial public release of OmniRank"

usage() {
  cat <<'EOF'
Usage: scripts/setup-github.sh [options]

  --owner OWNER      Repository owner (default: rusnakdima)
  --repo NAME        Repository name (default: OmniRank)
  --org ORG          Also fork the repository into this organization
  --keys-file PATH   KEY=VALUE file with the Actions secrets to set
                     (multi-line values continue on following lines)
  --keys LIST        Comma-separated subset of the keys file to set
                     (default: every key the file defines)
  --secrets-repo R   Repository that receives the secrets, OWNER/NAME
                     (default: the --owner/--repo above; point it at the
                     --org fork when that copy runs CI)
  --branch NAME      Branch to push (default: the current one)
  --no-push          Skip the git push
  --init             Create a repository here even when this directory sits
                     inside another git checkout (a standalone copy is
                     cleaner)
  --dry-run          Print the plan; run no git or gh command
  -h, --help         Show this help

Secrets are read from --keys-file and piped to `gh secret set` on stdin.
Their values are never echoed, logged or written to disk.
EOF
}

note() { printf 'setup-github: %s\n' "$*" >&2; }
die() {
  note "$*"
  exit 2
}

while (($#)); do
  case $1 in
    --owner)
      owner=${2:?--owner needs a value}
      shift
      ;;
    --repo)
      repo_name=${2:?--repo needs a value}
      shift
      ;;
    --org)
      org=${2:?--org needs a value}
      shift
      ;;
    --keys-file)
      keys_file=${2:?--keys-file needs a path}
      shift
      ;;
    --keys)
      keys_filter=${2:?--keys needs a list}
      shift
      ;;
    --secrets-repo)
      secrets_repo=${2:?--secrets-repo needs OWNER/NAME}
      shift
      ;;
    --branch)
      branch=${2:?--branch needs a value}
      shift
      ;;
    --no-push) do_push=0 ;;
    --init) allow_init=1 ;;
    --dry-run) dry_run=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      die "unknown option: $1 (try --help)"
      ;;
  esac
  shift
done

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
slug=$owner/$repo_name

# Run a command, or print it during a dry run.
run() {
  if ((dry_run)); then
    printf '  + %s\n' "$*"
  else
    "$@"
  fi
}

# --- keys file --------------------------------------------------------------

# keys_scan <file> <names|value> [key]
#
# Reads a keys file and prints either every key name, or the value of one
# key. Two layouts are supported, both without relying on bracket ranges
# (their meaning varies between regex implementations and locales):
#   * blank-line separated entries (the Actions keys file): an entry starts
#     at the first KEY= line after a blank line and every following non-blank
#     line continues its value - so a multi-line base64 blob is never split;
#   * one KEY=VALUE per line (a plain env file, no blank lines at all).
# Values are only ever written to stdout by mode=value; callers must not
# print them.
keys_scan() {
  awk -v mode="$2" -v want="${3:-}" '
    { lines[NR] = $0 }
    function trim(s) {
      sub(/^[ \t]+/, "", s)
      sub(/[ \t]+$/, "", s)
      return s
    }
    function flush() {
      if (key == "") return
      if (mode == "names") print key
      else if (mode == "value" && key == want) {
        printf "%s", value
        exit
      }
      key = ""
      value = ""
    }
    END {
      for (i = 1; i <= NR; i++) {
        if (trim(lines[i]) == "") {
          has_blank = 1
          break
        }
      }
      for (i = 1; i <= NR; i++) {
        line = lines[i]
        text = trim(line)
        if (text == "") {
          flush()
          continue
        }
        if (substr(text, 1, 1) == "#") continue
        eq = index(line, "=")
        if (key == "" || !has_blank) {
          if (eq > 1) {
            flush()
            key = trim(substr(line, 1, eq - 1))
            value = substr(line, eq + 1)
          } else if (key != "") {
            value = value "\n" line
          }
          continue
        }
        value = value "\n" line
      }
      flush()
    }
  ' "$1"
}

# --- local repository -------------------------------------------------------

refuse_secret_looking_files() {
  local hit
  hit=$(git -C "$repo_root" status --porcelain | cut -c4- |
    grep -Ei '(^|/)(\.env(\..*)?|id_(rsa|ed25519|ecdsa)|[^/]*\.(jks|keystore|p12|pfx)|[^/]*keys?\.txt)$' || true)
  if [[ -n $hit ]]; then
    die "refusing to commit files that look like credentials:
$hit
Move them out of $repo_root and retry."
  fi
}

ensure_local_repo() {
  if [[ ! -d $repo_root/.git ]]; then
    local enclosing
    enclosing=$(git -C "$repo_root" rev-parse --show-toplevel 2>/dev/null || true)
    if [[ -n $enclosing && $enclosing != "$repo_root" ]]; then
      if ((allow_init == 0)); then
        die "$repo_root is inside the git repository at $enclosing.
       Publish from a standalone copy instead:
         cp -a \"$repo_root\" /tmp/OmniRank-release && cd /tmp/OmniRank-release
       or re-run with --init to create a nested repository here."
      fi
      note "creating a nested repository at $repo_root (inside $enclosing)"
    fi
    run git -C "$repo_root" init -b main
  fi
  if ((dry_run)) && [[ ! -d $repo_root/.git ]]; then
    printf '  + git -C %s add -A\n' "$repo_root"
    printf '  + git -C %s commit -m %q\n' "$repo_root" "$commit_message"
    return
  fi
  if ! git -C "$repo_root" rev-parse --verify -q HEAD >/dev/null; then
    note "the repository has no commit yet; staging the tree once"
    refuse_secret_looking_files
    run git -C "$repo_root" add -A
    run git -C "$repo_root" commit -m "$commit_message"
  fi
}

ensure_local_repo

# --- gh availability --------------------------------------------------------

if ((dry_run == 0)); then
  command -v gh >/dev/null 2>&1 ||
    die "gh (GitHub CLI) is not installed: https://cli.github.com/"
  gh auth status >/dev/null 2>&1 ||
    die "gh is not authenticated; run: gh auth login"
fi

# --- the public repository --------------------------------------------------

if ((dry_run)); then
  printf '  + gh repo view %s || gh repo create %s --public --source %s --remote origin\n' \
    "$slug" "$slug" "$repo_root"
elif gh repo view "$slug" >/dev/null 2>&1; then
  note "repository $slug already exists"
else
  gh repo create "$slug" --public \
    --description "Rank OpenRouter LLM candidates by real benchmark value" \
    --source "$repo_root" --remote origin
fi

if ! git -C "$repo_root" remote get-url origin >/dev/null 2>&1; then
  run git -C "$repo_root" remote add origin "https://github.com/$slug.git"
elif [[ -d $repo_root/.git ]]; then
  origin_url=$(git -C "$repo_root" remote get-url origin)
  case $origin_url in
    *"$slug"*) ;;
    *) die "origin points at $origin_url, not $slug; fix the remote or pass --owner/--repo" ;;
  esac
fi

if ((do_push)); then
  if [[ -z $branch ]]; then
    if [[ -d $repo_root/.git ]]; then
      branch=$(git -C "$repo_root" symbolic-ref --quiet --short HEAD)
    else
      branch=main
    fi
  fi
  if [[ -d $repo_root/.git ]]; then
    git -C "$repo_root" rev-parse --verify -q "$branch" >/dev/null ||
      die "branch $branch has no commits to push"
  fi
  run git -C "$repo_root" push -u origin "$branch"
fi

# --- the organization fork --------------------------------------------------

if [[ -n $org ]]; then
  if ((dry_run)); then
    printf '  + gh repo view %s/%s || gh repo fork %s --org %s --remote=false\n' \
      "$org" "$repo_name" "$slug" "$org"
  elif gh repo view "$org/$repo_name" >/dev/null 2>&1; then
    note "fork $org/$repo_name already exists"
  else
    gh repo fork "$slug" --org "$org" --remote=false
  fi
fi

# --- Actions secrets --------------------------------------------------------

set_secret() { # <name> <value>
  note "setting Actions secret $1 on ${secrets_repo:-$slug}"
  if ((dry_run)); then
    printf '  + gh secret set %s --repo %s   (value piped from %s, never printed)\n' \
      "$1" "${secrets_repo:-$slug}" "$keys_file"
  else
    printf '%s' "$2" | gh secret set "$1" --repo "${secrets_repo:-$slug}"
  fi
}

if [[ -n $keys_file ]]; then
  [[ -f $keys_file ]] || die "keys file not found: $keys_file"
  names=$(keys_scan "$keys_file" names)
  [[ -n $names ]] || die "no KEY=VALUE entries in $keys_file"
  set_count=0
  while IFS= read -r key; do
    [[ -n $key ]] || continue
    if [[ -n $keys_filter ]]; then
      case ",$keys_filter," in
        *",$key,"*) ;;
        *) continue ;;
      esac
    fi
    value=$(keys_scan "$keys_file" value "$key")
    [[ -n ${value//[[:space:]]/} ]] ||
      die "secret $key is empty in $keys_file; refusing to set it"
    set_secret "$key" "$value"
    set_count=$((set_count + 1))
  done <<<"$names"
  ((set_count > 0)) || die "no matching keys in $keys_file (filter: $keys_filter)"
else
  note "no --keys-file given; skipping the Actions secrets"
fi

note "done: https://github.com/$slug"
if [[ -n $org ]]; then
  note "fork: https://github.com/$org/$repo_name"
fi
