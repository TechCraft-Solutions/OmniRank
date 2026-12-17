#!/usr/bin/env bash
#
# package-macos.sh - build the macOS release packages for OmniRank.
#
# Produces, under --out (default dist/):
#   OmniRank.app                                  the application bundle
#   OmniRank-<version>-macos-universal.dmg         drag-to-Applications disk image
#   OmniRank-<version>-macos-universal.zip         zipped bundle
#
# The bundle layout:
#   OmniRank.app/Contents/MacOS/OmniRank           launcher (seeds content)
#   OmniRank.app/Contents/MacOS/omnirank-bin       the compiled thin shell
#   OmniRank.app/Contents/Resources/schemas_db/    app content
#   OmniRank.app/Contents/Resources/content-version
#   OmniRank.app/Contents/Info.plist
#
# --binary may be a universal binary (lipo of the arm64 and x86_64 builds);
# see .github/workflows/desktop.yml.
#
# Usage: scripts/package-macos.sh [--binary PATH] [--content DIR] [--out DIR]
#                                [--version VERSION] [--dry-run]

set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=package-common.sh
source "$script_dir/package-common.sh"
parse_package_args "$@"
require_inputs

app=$out/OmniRank.app
dmg_root=$out/macos-dmg
dmg=$out/OmniRank-${version}-macos-universal.dmg
zip=$out/OmniRank-${version}-macos-universal.zip
short_version=${version%%-*}

run rm -rf "$app" "$dmg_root" "$dmg" "$zip"
run mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
run install -m 755 "$binary" "$app/Contents/MacOS/omnirank-bin"
run install -m 755 "$repo_root/packaging/launcher/omnirank-launcher.sh" "$app/Contents/MacOS/OmniRank"
stage_content "$app/Contents/Resources"

if ((dry_run)); then
  printf '  + write %s/Contents/Info.plist (CFBundleIdentifier com.tcs.omnirank)\n' "$app"
  printf '  + codesign --force --sign - %s\n' "$app"
  printf '  + mkdir -p %s && cp -R %s %s/ && ln -s /Applications %s/Applications\n' \
    "$dmg_root" "$app" "$dmg_root" "$dmg_root"
  printf '  + hdiutil create -volname OmniRank -srcfolder %s -ov -format UDZO %s\n' "$dmg_root" "$dmg"
  printf '  + ditto -c -k --keepParent %s %s\n' "$app" "$zip"
else
  cat >"$app/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>OmniRank</string>
  <key>CFBundleDisplayName</key><string>OmniRank</string>
  <key>CFBundleIdentifier</key><string>com.tcs.omnirank</string>
  <key>CFBundleExecutable</key><string>OmniRank</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${short_version}</string>
  <key>CFBundleVersion</key><string>${version}</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOF
  # Ad-hoc signature: the bundle is consistent for local use; notarization
  # needs the owner's Apple Developer certificate and is a release-time step.
  codesign --force --sign - "$app" >/dev/null 2>&1 ||
    echo "package-macos: codesign unavailable; leaving the bundle unsigned" >&2

  mkdir -p "$dmg_root"
  cp -R "$app" "$dmg_root/"
  ln -sfn /Applications "$dmg_root/Applications"
  hdiutil create -volname OmniRank -srcfolder "$dmg_root" -ov -format UDZO "$dmg" >/dev/null
  ditto -c -k --keepParent "$app" "$zip"
fi

printf 'package-macos: %s\n' "$version"
