# Launch the packaged exe with --smoke (backend only) and check the exit code.
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root 'dist\ResearchPanel\ResearchPanel.exe'
if (-not (Test-Path $exe)) { Write-Host "SMOKE FAIL: 找不到 $exe"; exit 1 }
$p = Start-Process -FilePath $exe -ArgumentList '--smoke' -Wait -PassThru
if ($p.ExitCode -eq 0) { Write-Host 'SMOKE OK'; exit 0 }
Write-Host "SMOKE FAIL: exit code $($p.ExitCode)"
exit 1
