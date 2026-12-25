#!/usr/bin/env bash
# Verify the single native ARM64 Debian bundle and its updater signature.
set -euo pipefail

bundle_dir="${1:?ARM64 bundle directory required}"
shopt -s nullglob
packages=("$bundle_dir"/deb/*.deb)
signatures=("$bundle_dir"/deb/*.deb.sig)
[[ ${#packages[@]} == 1 && ${#signatures[@]} == 1 ]] || {
  echo "Expected exactly one ARM64 Debian package and updater signature" >&2
  exit 1
}
package="${packages[0]}"
[[ "$package" == *_arm64.deb && "${signatures[0]}" == "$package.sig" && -s "$package.sig" ]]
[[ "$(dpkg-deb -f "$package" Architecture)" == arm64 ]]

if [[ -n "$(find "$bundle_dir" -type f \( -name '*.AppImage*' -o -name '*.rpm*' \) -print -quit)" ]]; then
  echo "Unexpected ARM64 AppImage or RPM artifact" >&2
  exit 1
fi

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
dpkg-deb -x "$package" "$tmp"
readelf -h "$tmp/usr/bin/yt-dlp-gui" | grep -F 'AArch64'
sha256sum "$package" "$package.sig"
