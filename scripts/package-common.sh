#!/usr/bin/env bash
#
# package-common.sh - shared argument parsing and staging helpers for the
# package-*.sh scripts. Sourced, never executed.
#
# Every package script accepts:
#   --binary PATH    compiled OmniRank binary
#                    (default: target/release/omnirank[.exe])
#   --content DIR    schemas_db root holding omnirank/ (and the module
#                    catalogue it declares)   (default: schemas_db)
#   --out DIR        artifact directory        (default: dist)
#   --version V      version string embedded in the package and compared by
#                    the launchers (default: <crate version>-<git sha>)
#   --dry-run        validate the inputs and print the plan; write nothing

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
binary=""
content=""
out=""
version=""
dry_run=0

package_usage() {
  cat <<'EOF'
Usage: package-<platform>.sh [options]

  --binary PATH    compiled OmniRank binary
  --content DIR    schemas_db root holding omnirank/
  --out DIR        artifact directory (default: dist)
  --version V      version string (default: <crate version>-<git sha>)
  --dry-run        print the plan; write nothing
  -h, --help       show this help
EOF
}

parse_package_args() {
  while (($#)); do
    case $1 in
      --binary)
        binary=${2:?--binary needs a path}
        shift
        ;;
      --content)
        content=${2:?--content needs a path}
        shift
        ;;
      --out)
        out=${2:?--out needs a path}
        shift
        ;;
      --version)
        version=${2:?--version needs a value}
        shift
        ;;
      --dry-run) dry_run=1 ;;
      -h | --help)
        package_usage
        exit 0
        ;;
      *)
        printf 'package: unknown option %s (try --help)\n' "$1" >&2
        exit 2
        ;;
    esac
    shift
  done
  : "${binary:=$repo_root/target/release/omnirank}"
  : "${content:=$repo_root/schemas_db}"
  : "${out:=$repo_root/dist}"
  if [[ -z $version ]]; then
    local crate_version sha
    crate_version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$repo_root/Cargo.toml" | head -n 1)
    sha=$(git -C "$repo_root" rev-parse --short HEAD 2>/dev/null || printf 'local')
    version="${crate_version:-0.0.0}-$sha"
  fi
  # One version string is embedded in file names and compared by the
  # launchers: keep it to a portable alphabet.
  version=$(printf '%s' "$version" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-')
}

# The inputs every platform needs. A dry run validates them too, so a broken
# workflow step fails before the real packaging starts.
require_inputs() {
  [[ -f $binary ]] ||
    {
      printf 'package: binary not found: %s (build it first: cargo build --release -p omnirank)\n' "$binary" >&2
      exit 2
    }
  [[ -f $content/omnirank/manifest.json ]] ||
    {
      printf 'package: no app content at %s/omnirank/manifest.json\n' "$content" >&2
      exit 2
    }
}

# Run a command, or print it during a dry run.
run() {
  if ((dry_run)); then
    printf '  + %s\n' "$*"
  else
    "$@"
  fi
}

# Write a small text file (the content-version stamp), or print the plan.
write_stamp() { # <path> <value>
  if ((dry_run)); then
    printf '  + write %s = %s\n' "$1" "$2"
  else
    printf '%s\n' "$2" >"$1"
  fi
}

# Copy the app content and the version stamp into an omnirank share dir.
stage_content() { # <share-dir>
  run mkdir -p "$1"
  run cp -R "$content" "$1/schemas_db"
  write_stamp "$1/content-version" "$version"
}
