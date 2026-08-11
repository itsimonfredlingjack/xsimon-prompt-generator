#!/usr/bin/env bash
# Tauri dev with Wayland/NVIDIA WebKit workaround (empty window otherwise).
set -euo pipefail
cd "$(dirname "$0")/.."
export WEBKIT_DISABLE_DMABUF_RENDERER=1
exec npx tauri dev "$@"
