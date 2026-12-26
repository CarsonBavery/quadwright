# Rebuild every downloaded campus and compare with last time.
# Usage: .\scripts\regress.ps1 [--accept]
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
& (Join-Path (Join-Path ".venv" "Scripts") "python.exe") -m quadwright.check.regress @args
exit $LASTEXITCODE
