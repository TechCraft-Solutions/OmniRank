#!/usr/bin/env bash
#
# package-windows.sh - build the Windows release zip for OmniRank.
#
# Produces, under --out (default dist/):
#   omnirank-windows-x86_64.zip
#
# The zip unpacks to a folder holding:
#   omnirank.exe                     the compiled thin shell
#   omnirank.cmd                     launcher (seeds content, runs the app)
#   share/omnirank/schemas_db/        app content
#   share/omnirank/content-version
#
# Runs under Git Bash (the shell GitHub's windows-latest runner provides);
# the zip itself is written by Python, which the runner ships.
#
# Usage: scripts/package-windows.sh [--binary PATH] [--content DIR] [--out DIR]
#                                  [--version VERSION] [--dry-run]

set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=package-common.sh
source "$script_dir/package-common.sh"
parse_package_args "$@"
# The crate's binary is omnirank.exe on Windows; accept the plain name too.
if [[ $binary == */omnirank && -f $binary.exe ]]; then
  binary=$binary.exe
fi
require_inputs

stage=$out/omnirank-windows-x86_64
zip=$out/omnirank-windows-x86_64.zip
python_bin=${PYTHON:-}
if [[ -z $python_bin ]]; then
  python_bin=$(command -v python3 || command -v python || true)
fi

run rm -rf "$stage" "$zip"
run mkdir -p "$stage"
run cp "$binary" "$stage/omnirank.exe"
run cp "$repo_root/packaging/launcher/omnirank.cmd" "$stage/omnirank.cmd"
stage_content "$stage/share/omnirank"

if ((dry_run)); then
  printf '  + %s - <stage> <zip> (zipfile, relative paths)\n' "${python_bin:-python}"
else
  [[ -n $python_bin ]] || {
    echo "package-windows: python is required to write the zip" >&2
    exit 2
  }
  "$python_bin" - "$stage" "$zip" <<'PY'
import os
import sys
import zipfile

root, out = sys.argv[1], sys.argv[2]
base = os.path.dirname(root)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    for dirpath, _, files in os.walk(root):
        for name in sorted(files):
            full = os.path.join(dirpath, name)
            archive.write(full, os.path.relpath(full, base))
PY
fi

printf 'package-windows: %s\n' "$version"
