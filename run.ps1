# If Windows says "running scripts is disabled", use run.bat instead (double-click it),
# or run:  powershell -ExecutionPolicy Bypass -File .\run.ps1
Set-Location $PSScriptRoot
& cmd /c "`"$PSScriptRoot\run.bat`""
