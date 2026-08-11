#!/usr/bin/env bash
# Install Fedora build deps for Tauri v2 (deb/rpm/appimage) and verify toolchain floors.
set -euo pipefail

echo "=== xsimon Prompt Generator — Fedora setup ==="

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "[saknas] $1"
    return 1
  fi
  echo "[ok] $1 — $(command -v "$1")"
}

echo "--- Paket (dnf) ---"
sudo dnf install -y \
  webkit2gtk4.1-devel \
  gtk3-devel \
  libsoup3-devel \
  javascriptcoregtk4.1-devel \
  librsvg2-devel \
  rpm-build \
  gcc \
  gcc-c++ \
  openssl-devel \
  curl \
  wget \
  file \
  which

echo "--- Verktyg ---"
MISSING=0
need_cmd rustc || MISSING=1
need_cmd cargo || MISSING=1
need_cmd node || MISSING=1
need_cmd npm || MISSING=1

# Tauri v2 floors (matches src-tauri/Cargo.toml rust-version and Node LTS used in CI).
RUST_MIN="1.77.2"
NODE_MIN_MAJOR=18

if command -v rustc >/dev/null 2>&1; then
  RUST_VER=$(rustc --version | awk '{print $2}')
  if [[ "$(printf '%s\n' "$RUST_MIN" "$RUST_VER" | sort -V | head -1)" != "$RUST_MIN" ]]; then
    echo "[fel] Rust $RUST_VER < $RUST_MIN (Tauri v2 / Cargo.toml rust-version)"
    MISSING=1
  else
    echo "[ok] rustc $RUST_VER (>= $RUST_MIN)"
  fi
fi

if command -v node >/dev/null 2>&1; then
  NODE_VER=$(node -v | sed 's/^v//')
  NODE_MAJOR=${NODE_VER%%.*}
  if (( NODE_MAJOR < NODE_MIN_MAJOR )); then
    echo "[fel] Node $NODE_VER < ${NODE_MIN_MAJOR}.x"
    MISSING=1
  else
    echo "[ok] node v$NODE_VER (>= ${NODE_MIN_MAJOR}.x)"
  fi
fi

if [[ "$MISSING" -ne 0 ]]; then
  echo ""
  echo "Installera saknade verktyg:"
  echo "  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh"
  echo "  # Node ${NODE_MIN_MAJOR}+ via nvm eller Fedora nodejs"
  exit 1
fi

echo ""
echo "Klart. Dev: npm run tauri:dev   Build: npm run tauri:build"
echo "WEBKIT_DISABLE_DMABUF_RENDERER=1 sätts av tauri:dev-skriptet (Wayland/NVIDIA)."
