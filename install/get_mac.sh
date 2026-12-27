#!/usr/bin/env bash
# Install (or update) iNeuron-NetSync on a Mac with ONE pasted line, no dragging of files:
#
#   curl -fsSL https://raw.githubusercontent.com/samuelczk/iNeuron-NetSync/main/install/get_mac.sh | bash
#
# It downloads the pipeline's ZIP (under 1 MB) into a temporary folder, runs the normal
# installer from it (install_mac.sh: no password, everything in your home folder), and
# removes the temporary folder again. install_mac.sh downloads the rest.
#
# Everything is inside main(), called on the last line: if the download of this script
# is cut off halfway, nothing runs.
set -euo pipefail

main() {
  local zip="${CNP_ZIP_URL:-https://github.com/samuelczk/iNeuron-NetSync/archive/refs/heads/main.zip}"
  if [ "$(uname -s)" != "Darwin" ]; then
    echo "This line is for Macs. On Windows, download the ZIP and double-click INSTALL_WINDOWS.bat." >&2
    exit 1
  fi
  TMP_GET="$(mktemp -d "${TMPDIR:-/tmp}/ineuron-netsync.XXXXXX")"
  trap 'rm -rf "$TMP_GET"' EXIT

  echo "Downloading iNeuron-NetSync..."
  if ! curl -fsSL --retry 3 -o "$TMP_GET/code.zip" "$zip"; then
    echo "STOPPED: could not download iNeuron-NetSync. Check the internet connection, then paste the line again." >&2
    exit 1
  fi
  if ! unzip -q "$TMP_GET/code.zip" -d "$TMP_GET/code"; then
    echo "STOPPED: the download is damaged. Paste the line again." >&2
    exit 1
  fi
  local installer
  installer="$(find "$TMP_GET/code" -maxdepth 2 -name INSTALL_MAC.sh | head -1)"
  if [ -z "$installer" ]; then
    echo "STOPPED: the download does not contain the installer. Please tell us." >&2
    exit 1
  fi
  # </dev/null: this script arrives through a pipe, and nothing in the installer may read
  # the rest of that pipe as if someone had typed it.
  bash "$installer" </dev/null
}

main
