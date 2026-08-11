#!/usr/bin/env bash
# Release bundles for Fedora/Linux. APPIMAGE_EXTRACT_AND_RUN avoids FUSE/linuxdeploy failures
# in some environments (CI, restricted /dev/fuse).
set -euo pipefail
cd "$(dirname "$0")/.."
export APPIMAGE_EXTRACT_AND_RUN=1
exec npx tauri build "$@"
