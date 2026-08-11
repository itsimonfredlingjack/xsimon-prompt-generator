# Legacy Windows cleanup after migrating to Linux.
# Kör: pwsh -File scripts/cleanup-windows.ps1
# Lägg till -WhatIf för torrkörning (visar bara vad som skulle tas bort).
# Does not touch the living xsimon-agent install or its config/data dirs.

param(
    [switch]$WhatIf,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$toRemove = @(
    "C:\Projects\AIplayground",
    "C:\Projects\rag",
    "C:\Projects\agentic-devops-pipeline-v2"
)

Write-Host "=== xsimon Prompt Generator — Windows cleanup ===" -ForegroundColor Cyan
Write-Host ""
Write-Host "BEHALLS:" -ForegroundColor Yellow
Write-Host "  Living xsimon-agent install and its ~/.config / data equivalents"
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
Write-Host "Klart. On Linux use ~/Projects/xsimon-prompt-generator (see docs/SETUP-GUIDE.md)." -ForegroundColor Green
