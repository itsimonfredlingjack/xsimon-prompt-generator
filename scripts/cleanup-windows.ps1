# Städa Windows efter migrering till openSUSE/Linux.
# Kör: pwsh -File scripts/cleanup-windows.ps1
# Lägg till -WhatIf för torrkörning (visar bara vad som skulle tas bort).

param(
    [switch]$WhatIf,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$toRemove = @(
    "C:\Projects\AIplayground",
    "C:\Projects\rag",
    "C:\Projects\agentic-devops-pipeline-v2",
    "C:\Projects\xsimon-agent-app\mcps",
    "C:\Projects\xsimon-agent-app\terminals",
    "C:\Projects\xsimon-agent-app\XSIMON AGENT.zip"
)

Write-Host "=== xsimon Windows cleanup ===" -ForegroundColor Cyan
Write-Host ""
Write-Host "BEHALLS (tills Linux fungerar):" -ForegroundColor Yellow
Write-Host "  C:\Projects\xsimon-agent-app\xsimon-agent\     (lokal kopia + .env)"
Write-Host "  C:\Users\Simon\.lmstudio\gemma-toolbelt\       (tills klonad pa Linux)"
Write-Host ""
Write-Host "TAS BORT:" -ForegroundColor Red
foreach ($path in $toRemove) {
    Write-Host "  $path"
}
Write-Host ""

if (-not $Force -and -not $WhatIf) {
    $answer = Read-Host "Fortsatt? Skriv JA for att radera"
    if ($answer -ne "JA") {
        Write-Host "Avbrutet." -ForegroundColor Yellow
        exit 0
    }
}

foreach ($path in $toRemove) {
    if (-not (Test-Path -LiteralPath $path)) {
        Write-Host "[skip] Finns inte: $path" -ForegroundColor DarkGray
        continue
    }
    if ($WhatIf) {
        Write-Host "[whatif] Skulle ta bort: $path" -ForegroundColor Magenta
        continue
    }
    Write-Host "[remove] $path" -ForegroundColor Red
    Remove-Item -LiteralPath $path -Recurse -Force
}

Write-Host ""
Write-Host "Klart. Nasta steg pa openSUSE:" -ForegroundColor Green
Write-Host "  git clone https://github.com/itsimonfredlingjack/xsimon-agent.git"
Write-Host "  git clone https://github.com/itsimonfredlingjack/gemma-toolbelt.git"
Write-Host "  bash scripts/setup-opensuse.sh"