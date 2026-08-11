#!/usr/bin/env bash
# xsimon-prompt-generator — openSUSE setup helper (dual boot / Linux)
# Kör: bash scripts/setup-opensuse.sh
# GitHub remote for this product is not set yet — expects an existing checkout.

set -euo pipefail

PROJECTS="${HOME}/Projects"
XPG_DIR="${PROJECTS}/xsimon-prompt-generator"

echo "=== xsimon Prompt Generator openSUSE setup ==="
echo ""

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "[saknas] $1"
    return 1
  fi
  echo "[ok] $1 — $(command -v "$1")"
  return 0
}

echo "--- Kontrollerar verktyg ---"
MISSING=0
for cmd in git curl node npm python3 deno rustc; do
  need_cmd "$cmd" || MISSING=1
done

if [[ "$MISSING" -eq 1 ]]; then
  echo ""
  echo "Installera saknade paket först:"
  echo "  sudo zypper install -y git curl gcc gcc-c++ make pkg-config \\"
  echo "    webkit2gtk3-devel libopenssl-devel gtk3-devel python3 python3-pip"
  echo "  # Node: nvm (se docs/SETUP-GUIDE.md)"
  echo "  # Rust: curl https://sh.rustup.rs | sh"
  echo "  # Deno: curl -fsSL https://deno.land/install.sh | sh"
  echo ""
fi

if [[ ! -d "${XPG_DIR}" ]]; then
  echo "Saknar checkout: ${XPG_DIR}"
  echo "Kopiera eller klona xsimon-prompt-generator dit först (ingen GitHub-remote är konfigurerad ännu)."
  exit 1
fi

cd "${XPG_DIR}"

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "[skapad] .env från mall — REDIGERA med dina nycklar"
fi

if [[ ! -f backend/.env.local ]]; then
  cp backend/.env.example backend/.env.local
  echo "[skapad] backend/.env.local från mall — REDIGERA"
fi

echo "--- npm install (xsimon-prompt-generator) ---"
npm install

echo ""
echo "=== Klart ==="
echo "Nästa steg:"
echo "  1. På Ubuntu: llama-server redan på :8000 (starta inte om utan att fråga)"
echo "  2. node scripts/setup-device-credential.mjs  # kopiera filen till Ubuntu"
echo "  3. npm run backend:serve   # :54322"
echo "  4. npm run tauri:dev       # Vite :8081"
echo ""
echo "Full guide: ${XPG_DIR}/docs/SETUP-GUIDE.md"
