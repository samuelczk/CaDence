#!/bin/bash
# Builds the Mac app:  dist/CaDence.app  and  dist/CaDence-<version>-mac.dmg
#
#   bash app/mac/build_mac.sh            # the real app (sets itself up in ~/CaDence)
#   bash app/mac/build_mac.sh --base DIR # a test build that uses DIR instead (no download
#                                        # if DIR already holds a finished install)
#   bash app/mac/build_mac.sh --no-dmg   # skip the disk image
#
# Needs only what a Mac with Apple's command-line tools has: swiftc, iconutil, codesign,
# hdiutil. Nothing is downloaded. The app is signed "ad hoc" (no Apple Developer ID), so a
# Mac that DOWNLOADED it will ask the person to allow it once in System Settings.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$REPO/app/mac"
OUT="$REPO/dist"
BASE_OVERRIDE=""; DMG=1
while [ $# -gt 0 ]; do
  case "$1" in
    --base) BASE_OVERRIDE="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --no-dmg) DMG=0; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done
VERSION="$(tr -d '[:space:]' < "$REPO/app/VERSION")"
BUILD="$VERSION.$(date +%Y%m%d%H%M%S)"
APP="$OUT/CaDence.app"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

echo "==> building CaDence $VERSION (build $BUILD)"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/code"

# 1. the program itself: every file git would ship (tracked or new, not ignored), no caches
( cd "$REPO" && git ls-files -z --cached --others --exclude-standard ) \
  | ( cd "$REPO" && rsync -a --from0 --files-from=- --exclude 'dist/' --exclude '.github/' \
        --exclude 'docs/img/' --exclude '.claude/' ./ "$APP/Contents/Resources/code/" )
echo "$BUILD" > "$APP/Contents/Resources/code/app/VERSION"
cp "$HERE/setup.html" "$APP/Contents/Resources/setup.html"

# 2. the icon (drawn by make_icon.swift, so no picture file has to be kept in the repo)
swiftc -O -o "$WORK/make_icon" "$HERE/make_icon.swift" 2>/dev/null
mkdir "$WORK/icon.iconset"
for s in 16 32 128 256 512; do
  "$WORK/make_icon" "$s" "$WORK/icon.iconset/icon_${s}x${s}.png"
  "$WORK/make_icon" "$((s * 2))" "$WORK/icon.iconset/icon_${s}x${s}@2x.png"
done
iconutil -c icns -o "$APP/Contents/Resources/icon.icns" "$WORK/icon.iconset"

# 3. the window program
# -target: without it the program only opens on the macOS version of the Mac that built it
# (found before the first release, 2026-12-27: built on macOS 26, it refused anything older).
# Keep the number equal to LSMinimumSystemVersion below.
swiftc -O -target arm64-apple-macos12.0 -o "$APP/Contents/MacOS/CaDence" "$HERE/main.swift"
MINOS="$(otool -l "$APP/Contents/MacOS/CaDence" | awk '/LC_BUILD_VERSION/{f=1} f && /minos/{print $2; exit}')"
[ "$MINOS" = "12.0" ] || { echo "STOPPED: the app was built for macOS $MINOS, not 12.0" >&2; exit 1; }

# 4. Info.plist
EXTRA=""
[ -n "$BASE_OVERRIDE" ] && EXTRA="<key>CNPBase</key><string>$BASE_OVERRIDE</string>"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>CaDence</string>
<key>CFBundleDisplayName</key><string>CaDence</string>
<key>CFBundleIdentifier</key><string>org.cadence-calcium.app</string>
<key>CFBundleExecutable</key><string>CaDence</string>
<key>CFBundleIconFile</key><string>icon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>$VERSION</string>
<key>CFBundleVersion</key><string>$BUILD</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
<key>LSArchitecturePriority</key><array><string>arm64</string></array>
<key>NSHighResolutionCapable</key><true/>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
$EXTRA
</dict></plist>
PLIST

# 5. sign (ad hoc) so macOS will run it at all on Apple chips
codesign --force --deep --sign - "$APP" 2>/dev/null
codesign --verify --deep "$APP"
echo "    app:  $APP  ($(du -sh "$APP" | cut -f1))"

# 6. the disk image people download: the app next to a shortcut to Applications
if [ "$DMG" = 1 ]; then
  STAGE="$WORK/dmg"; mkdir "$STAGE"
  cp -R "$APP" "$STAGE/"; ln -s /Applications "$STAGE/Applications"
  IMG="$OUT/CaDence-$VERSION-mac.dmg"; rm -f "$IMG"
  hdiutil create -quiet -volname "CaDence" -srcfolder "$STAGE" -ov -format UDZO "$IMG"
  echo "    disk image:  $IMG  ($(du -sh "$IMG" | cut -f1))"
fi
