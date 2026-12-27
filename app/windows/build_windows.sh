#!/bin/bash
# Build the Windows app (dist/iNeuron-NetSync.exe) on a Mac or Linux machine that has Mono.
#
#     bash app/windows/build_windows.sh
#
# The .exe is ordinary .NET Framework 4.5 code, which every Windows 10 and 11 can run, so it
# does not have to be built on Windows. It DOES have to be tried on Windows: nothing here can
# open its windows. On Windows itself, build_windows.bat makes the same program.
#
# The result is not signed. Windows will say "Windows protected your PC" the first time;
# "More info" and then "Run anyway" opens it. Signing needs a paid certificate.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OUT="$REPO/dist"
command -v mcs >/dev/null || { echo "Mono's C# compiler (mcs) was not found."; exit 1; }

VERSION="$(tr -d '[:space:]' < "$REPO/app/VERSION")"
BUILD="$VERSION.$(date +%Y%m%d%H%M%S)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT" "$WORK/code"
echo "==> building iNeuron-NetSync for Windows $VERSION (build $BUILD)"

# 1. the pipeline's code: every file git would ship (tracked or new, not ignored), no caches
( cd "$REPO" && git ls-files -z --cached --others --exclude-standard ) \
  | LC_ALL=C grep -zv -e '^dist/' -e '^\.github/' -e '^\.claude/' \
  | ( cd "$REPO" && rsync -a --from0 --files-from=- ./ "$WORK/code/" )
echo "$BUILD" > "$WORK/code/app/VERSION"
printf '%s' "$BUILD" > "$WORK/build.txt"
# Windows needs these two exactly so: the installer plain ASCII, batch files with CRLF ends.
if LC_ALL=C grep -q '[^ -~]' <(tr -d '\n\r\t' < "$WORK/code/install/install_windows.ps1"); then
  echo "install_windows.ps1 is not plain ASCII"; exit 1
fi
grep -q $'\r$' "$WORK/code/INSTALL_WINDOWS.bat" || { echo "INSTALL_WINDOWS.bat lost its CRLF line ends"; exit 1; }
( cd "$WORK/code" && zip -qr -X "$WORK/code.zip" . )

# 2. the program
if LC_ALL=C grep -q '[^ -~]' <(tr -d '\n\r\t' < "$HERE/Launcher.cs"); then
  echo "Launcher.cs is not plain ASCII"; exit 1
fi
mcs -langversion:5 -optimize+ -target:winexe -platform:anycpu \
    -out:"$OUT/iNeuron-NetSync.exe" -win32icon:"$HERE/icon.ico" \
    -r:System.Windows.Forms.dll -r:System.Drawing.dll -r:System.IO.Compression.dll \
    -r:System.Web.Extensions.dll -r:System.Management.dll \
    -resource:"$WORK/code.zip",code.zip -resource:"$WORK/build.txt",build.txt \
    "$HERE/Launcher.cs"
chmod 644 "$OUT/iNeuron-NetSync.exe"

# 3. a ZIP to hand to someone: the program and a note on the Windows warning
cp "$HERE/READ_ME_FIRST.txt" "$WORK/READ ME FIRST.txt"
cp "$OUT/iNeuron-NetSync.exe" "$WORK/iNeuron-NetSync.exe"
rm -f "$OUT/iNeuron-NetSync-$VERSION-windows.zip"
( cd "$WORK" && zip -q -X "$OUT/iNeuron-NetSync-$VERSION-windows.zip" "iNeuron-NetSync.exe" "READ ME FIRST.txt" )
ls -lh "$OUT/iNeuron-NetSync.exe" "$OUT/iNeuron-NetSync-$VERSION-windows.zip" | awk '{print "    " $5 "  " $9 " " $10 " " $11}'
echo "==> done (not signed, and not yet tried on Windows from this machine)"
