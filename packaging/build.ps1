# Build: frontend -> PyInstaller (onedir) -> portable zip -> Inno Setup installer (if available).
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$py = Join-Path $root '.venv\Scripts\python.exe'

function Invoke-Step([string]$what, [scriptblock]$cmd) {
    Write-Host "==> $what"
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "$what 失败 (exit $LASTEXITCODE)" }
}

Invoke-Step 'npm run build' { npm --prefix frontend run build }
Invoke-Step 'pyinstaller' { & $py -m PyInstaller packaging/research_panel.spec --noconfirm --clean }

$zip = Join-Path $root 'dist\ResearchPanel-portable.zip'
if (Test-Path $zip) { Remove-Item $zip -Force }
Write-Host '==> portable zip'
Compress-Archive -Path (Join-Path $root 'dist\ResearchPanel') -DestinationPath $zip -CompressionLevel Optimal

$iscc = $null
$cmd = Get-Command iscc -ErrorAction SilentlyContinue
if ($cmd) { $iscc = $cmd.Source }
foreach ($c in @(
    (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'))) {
    if (-not $iscc -and $c -and (Test-Path $c)) { $iscc = $c }
}
if ($iscc) {
    Invoke-Step 'inno setup' { & $iscc (Join-Path $root 'packaging\installer.iss') }
} else {
    Write-Host '未找到 Inno Setup 6，跳过安装程序生成（免安装版已生成）'
}
exit 0
