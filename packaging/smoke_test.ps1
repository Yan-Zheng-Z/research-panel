# Launch the packaged exe with --smoke (backend only) and check the exit code.
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root 'dist\ResearchPanel\ResearchPanel.exe'
if (-not (Test-Path $exe)) { Write-Host "SMOKE FAIL: 找不到 $exe"; exit 1 }
$result = Join-Path $root 'dist\ResearchPanel\smoke-result.txt'
if (Test-Path $result) { Remove-Item $result -Force }
$p = Start-Process -FilePath $exe -ArgumentList '--smoke' -Wait -PassThru
if ($p.ExitCode -eq 0) { Write-Host 'SMOKE OK'; exit 0 }
if (Test-Path $result) { Get-Content $result -Encoding UTF8 | Write-Host }
Write-Host "SMOKE FAIL: exit code $($p.ExitCode)"
exit 1
