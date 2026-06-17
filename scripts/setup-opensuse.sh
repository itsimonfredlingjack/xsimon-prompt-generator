#!/usr/bin/env bash
# xsimon-agent — openSUSE setup helper (dual boot)
# Kör: bash scripts/setup-opensuse.sh

set -euo pipefail

PROJECTS="${HOME}/projects"
XSIMON_DIR="${PROJECTS}/xsimon-agent"
TOOLBELT_DIR="${PROJECTS}/gemma-toolbelt"
XSIMON_REPO="https://github.com/itsimonfredlingjack/xsimon-agent.git"
TOOLBELT_REPO="https://github.com/itsimonfredlingjack/gemma-toolbelt.git"

echo "=== xsimon openSUSE setup ==="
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

mkdir -p "${PROJECTS}"

if [[ ! -d "${XSIMON_DIR}/.git" ]]; then
  echo "--- Klonar xsimon-agent ---"
  git clone "${XSIMON_REPO}" "${XSIMON_DIR}"
else
  echo "--- xsimon-agent finns redan, hoppar över clone ---"
fi

if [[ ! -d "${TOOLBELT_DIR}/.git" ]]; then
  echo "--- Klonar gemma-toolbelt ---"
  git clone "${TOOLBELT_REPO}" "${TOOLBELT_DIR}"
else
  echo "--- gemma-toolbelt finns redan, hoppar över clone ---"
fi

cd "${XSIMON_DIR}"

if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "[skapad] .env från mall — REDIGERA med dina nycklar"
fi

if [[ ! -f supabase/functions/.env.local ]]; then
  cp supabase/functions/.env.example supabase/functions/.env.local
  echo "[skapad] supabase/functions/.env.local från mall — REDIGERA"
fi

# Försök kopiera från monterad Windows-partition
WIN_MOUNTS=(/run/media/"${USER}"/* /mnt/*)
COPIED=0
for pattern in "${WIN_MOUNTS[@]}"; do
  for mount in $pattern; do
    WIN_ENV="${mount}/Users/Simon/Projects/xsimon-agent-app/xsimon-agent/.env"
    WIN_LOCAL="${mount}/Users/Simon/Projects/xsimon-agent-app/xsimon-agent/supabase/functions/.env.local"
    if [[ -f "${WIN_ENV}" ]]; then
      cp "${WIN_ENV}" .env
      echo "[kopierad] .env från ${WIN_ENV}"
      COPIED=1
    fi
    if [[ -f "${WIN_LOCAL}" ]]; then
      cp "${WIN_LOCAL}" supabase/functions/.env.local
      echo "[kopierad] .env.local från ${WIN_LOCAL}"
      COPIED=1
    fi
  done
done

if [[ "$COPIED" -eq 0 ]]; then
  echo "[info] Hittade inte Windows .env — fyll i manuellt (se docs/SETUP-GUIDE.md)"
fi

echo "--- npm install (xsimon-agent) ---"
npm install

echo "--- Python venv (gemma-toolbelt) ---"
cd "${TOOLBELT_DIR}"
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -r requirements.txt

echo ""
echo "=== Klart ==="
echo "Nästa steg:"
echo "  1. Starta LM Studio, ladda Gemma 12B, server :1234"
echo "  2. cd ${TOOLBELT_DIR} && source .venv/bin/activate && python server.py --http 8000"
echo "  3. cd ${XSIMON_DIR} && npm run dev:stack"
echo ""
echo "Full guide: ${XSIMON_DIR}/docs/SETUP-GUIDE.md"