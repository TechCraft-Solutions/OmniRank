#!/bin/sh
#
# omnirank-launcher.sh - the `omnirank` entry point of the Linux and macOS
# packages.
#
# The Forge runtime boots an app from `<app-data>/schemas_db/<slug>/` (the
# installed layout) or from a development checkout linked into that path. The
# packaged content therefore has to exist in the user's data directory before
# the binary starts: this launcher copies it there once per packaged version.
#
# Layouts this script is installed in:
#   Linux (deb):        <prefix>/bin/omnirank
#                       <prefix>/lib/omnirank/omnirank-bin
#                       <prefix>/share/omnirank/{schemas_db,content-version}
#   Linux (AppImage):   $APPDIR/usr/bin/omnirank ... same relative layout
#   macOS (.app):       OmniRank.app/Contents/MacOS/OmniRank
#                       OmniRank.app/Contents/MacOS/omnirank-bin
#                       OmniRank.app/Contents/Resources/{schemas_db,content-version}
#
# Collected user data is never overwritten: only definitions are refreshed,
# and shipped seed rows are copied where the user has no file yet.

set -eu

self_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

bin=$self_dir/omnirank-bin
if [ ! -x "$bin" ]; then
  bin=$self_dir/../lib/omnirank/omnirank-bin
fi
share=$self_dir/../share/omnirank
if [ ! -d "$share/schemas_db" ]; then
  share=$self_dir/../Resources
fi

if [ ! -f "$share/schemas_db/omnirank/manifest.json" ]; then
  echo "omnirank: packaged content is missing under $share" >&2
  exit 1
fi

data_home=${XDG_DATA_HOME:-$HOME/.local/share}
app_data=$data_home/com.tcs.omnirank
version=$(cat "$share/content-version" 2>/dev/null || printf 'unknown')
current=$(cat "$app_data/content-version" 2>/dev/null || true)

seed=0
if [ ! -f "$app_data/schemas_db/omnirank/manifest.json" ]; then
  seed=1
elif [ "$current" != "$version" ]; then
  seed=1
fi
if [ -L "$app_data" ]; then
  # A development checkout owns this path; never copy into it.
  seed=0
fi

if [ "$seed" = 1 ]; then
  mkdir -p "$app_data/schemas_db"
  # Refresh the app definitions, never the user's collected data/.
  (
    cd "$share/schemas_db" &&
      tar -cf - --exclude 'omnirank/data' .
  ) | tar -xf - -C "$app_data/schemas_db"
  # Seed the shipped rows only where the user has no file yet.
  if [ -d "$share/schemas_db/omnirank/data" ]; then
    mkdir -p "$app_data/schemas_db/omnirank/data"
    cp -Rn "$share/schemas_db/omnirank/data/." "$app_data/schemas_db/omnirank/data/" 2>/dev/null || true
  fi
  printf '%s\n' "$version" >"$app_data/content-version"
fi

exec "$bin" "$@"
