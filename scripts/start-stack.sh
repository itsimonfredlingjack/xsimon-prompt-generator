#!/usr/bin/env bash
set -euo pipefail
XSIMON="${HOME}/Projects/xsimon-agent"
TOOLBELT="${HOME}/projects/gemma-toolbelt"
LMS="${HOME}/.lmstudio/bin/lms"
LOG_DIR="${HOME}/.local/share/xsimon/logs"
mkdir -p "${LOG_DIR}"
log() { echo "[xsimon] $*"; }
start_lm() {
  if curl -sf http://127.0.0.1:1234/v1/models >/dev/null 2>&1; then log "LM Studio :1234 ok"; return; fi
  log "Starting LM Studio :1234"; "${LMS}" server start -p 1234 --cors
}
start_toolbelt() {
  if ss -tln | grep -q ':8010 '; then log "toolbelt :8010 ok"; return; fi
  log "Starting toolbelt :8010"
  cd "${TOOLBELT}" && source .venv/bin/activate
  export GEMMA_API_BASE=http://localhost:1234/v1 GEMMA_MODEL=google/gemma-4-12b-qat
  export GEMMA_PROJECT_ROOT="${HOME}/Projects" GEMMA_ALLOWED_ROOTS="${HOME}"
  nohup python server.py --http 8010 >>"${LOG_DIR}/toolbelt.log" 2>&1 &
  sleep 1
}
start_functions() {
  cd "${XSIMON}"
  if ss -tln | grep -q ':54321 '; then log "functions :54321 ok"; return; fi
  log "Starting functions :54321"
  nohup npm run functions:serve >>"${LOG_DIR}/functions.log" 2>&1 &
  sleep 3
}
start_vite() {
  if curl -sf -o /dev/null http://127.0.0.1:8080/ 2>/dev/null; then log "vite :8080 ok"; return; fi
  log "Starting vite :8080"
  cd "${XSIMON}"; nohup npm run dev >>"${LOG_DIR}/vite.log" 2>&1 &
  sleep 2
}
start_lm; start_toolbelt; start_functions; start_vite
log "Open http://localhost:8080"
log "Logs: ${LOG_DIR}"
