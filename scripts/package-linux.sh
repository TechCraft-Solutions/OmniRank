#!/usr/bin/env bash
#
# package-linux.sh - build the Linux release packages for OmniRank.
#
# Produces, under --out (default dist/):
#   omnirank_<version>_amd64.deb          Debian/Ubuntu package
#   OmniRank-<version>-x86_64.AppImage    portable single-file app
#
# The packages install one layout:
#   usr/bin/omnirank                    launcher (seeds content, runs the app)
#   usr/lib/omnirank/omnirank-bin        the compiled thin shell
#   usr/share/omnirank/schemas_db/       app content (omnirank + its modules)
#   usr/share/omnirank/content-version   reseeds only when this changes
#   usr/share/applications/omnirank.desktop
#   usr/share/icons/hicolor/scalable/apps/omnirank.svg
#
# Usage: scripts/package-linux.sh [--binary PATH] [--content DIR] [--out DIR]
#                                [--version VERSION] [--dry-run]

set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=package-common.sh
source "$script_dir/package-common.sh"
parse_package_args "$@"
require_inputs

deb_arch=${DEB_ARCH:-amd64}
appimage_arch=${APPIMAGE_ARCH:-x86_64}
appimagetool_url=${APPIMAGETOOL_URL:-https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage}

stage=$out/linux-stage
usr=$stage/usr
deb_dir=$out/linux-deb
appdir=$out/OmniRank.AppDir
appimagetool=${APPIMAGETOOL:-}
if [[ -z $appimagetool ]] && command -v appimagetool >/dev/null 2>&1; then
  appimagetool=$(command -v appimagetool)
fi
appimagetool=${appimagetool:-$out/.tools/appimagetool-x86_64.AppImage}

run rm -rf "$stage" "$deb_dir" "$appdir"
run mkdir -p "$usr/bin" "$usr/lib/omnirank" "$usr/share/applications" \
  "$usr/share/icons/hicolor/scalable/apps"
run install -m 755 "$binary" "$usr/lib/omnirank/omnirank-bin"
run install -m 755 "$repo_root/packaging/launcher/omnirank-launcher.sh" "$usr/bin/omnirank"
stage_content "$usr/share/omnirank"
run install -m 644 "$repo_root/packaging/omnirank.desktop" "$usr/share/applications/omnirank.desktop"
run install -m 644 "$repo_root/packaging/omnirank.svg" \
  "$usr/share/icons/hicolor/scalable/apps/omnirank.svg"

# --- deb --------------------------------------------------------------------

deb_version=$version
deb_file=$out/omnirank_${deb_version}_${deb_arch}.deb
run mkdir -p "$deb_dir/DEBIAN"
run cp -R "$usr" "$deb_dir/usr"
if ((dry_run)); then
  printf '  + write %s/DEBIAN/control (Package: omnirank, Version: %s, Architecture: %s)\n' \
    "$deb_dir" "$deb_version" "$deb_arch"
  printf '  + dpkg-deb --root-owner-group --build %s %s\n' "$deb_dir" "$deb_file"
else
  cat >"$deb_dir/DEBIAN/control" <<EOF
Package: omnirank
Version: $deb_version
Section: utils
Priority: optional
Architecture: $deb_arch
Maintainer: OmniRank contributors <omnirank@users.noreply.github.com>
Depends: libwebkit2gtk-4.1-0, libgtk-3-0 | libgtk-3-0t64
Description: Rank OpenRouter LLM candidates by real benchmark value
 OmniRank is a Forge thin-shell app: a small Rust binary plus JSON
 content rendered by the Forge engine over the system webview.
EOF
  dpkg-deb --root-owner-group --build "$deb_dir" "$deb_file"
fi

# --- AppImage ---------------------------------------------------------------

appimage=$out/OmniRank-${version}-${appimage_arch}.AppImage
run mkdir -p "$appdir"
run cp -R "$usr" "$appdir/usr"
run cp "$repo_root/packaging/omnirank.desktop" "$appdir/omnirank.desktop"
run cp "$repo_root/packaging/omnirank.svg" "$appdir/omnirank.svg"
if ((dry_run)); then
  printf '  + write %s/AppRun (exec $APPDIR/usr/bin/omnirank "$@")\n' "$appdir"
  printf '  + ARCH=%s appimagetool %s %s\n' "$appimage_arch" "$appdir" "$appimage"
else
  cat >"$appdir/AppRun" <<'EOF'
#!/bin/sh
exec "$APPDIR/usr/bin/omnirank" "$@"
EOF
  chmod +x "$appdir/AppRun"
  if [[ ! -x $appimagetool ]]; then
    mkdir -p "$(dirname -- "$appimagetool")"
    curl -fsSL -o "$appimagetool" "$appimagetool_url"
    chmod +x "$appimagetool"
  fi
  # FUSE is not available on every build host; extracting first is portable.
  ARCH=$appimage_arch APPIMAGE_EXTRACT_AND_RUN=1 "$appimagetool" "$appdir" "$appimage"
fi

printf 'package-linux: %s\n' "$version"
