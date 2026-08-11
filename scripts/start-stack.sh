#!/usr/bin/env bash
# Local Fedora helper: backend (via tunnel or local) + Vite for Prompt Generator.
# llama-server stays on Ubuntu — this script does not start or restart it.
set -euo pipefail
ROOT="${HOME}/Projects/xsimon-prompt-generator"
LOG_DIR="${HOME}/.local/share/xsimon-prompt-generator/logs"
mkdir -p "${LOG_DIR}"
log() { echo "[xsimon-prompt-generator] $*"; }

start_functions() {
  cd "${ROOT}"
  if ss -tln | grep -q ':54322 '; then log "backend :54322 ok"; return; fi
  log "Starting backend :54322"
  nohup npm run backend:serve >>"${LOG_DIR}/backend.log" 2>&1 &
  sleep 3
}
start_vite() {
  if curl -sf -o /dev/null http://127.0.0.1:8081/ 2>/dev/null; then log "vite :8081 ok"; return; fi
  log "Starting vite :8081"
  cd "${ROOT}"; nohup npm run dev >>"${LOG_DIR}/vite.log" 2>&1 &
  sleep 2
}
start_functions; start_vite
log "Open http://localhost:8081 (or npm run tauri:dev)"
log "Tunnel (Fedora): ssh -N -L 127.0.0.1:54322:127.0.0.1:54322 agenntserver"
log "Logs: ${LOG_DIR}"
