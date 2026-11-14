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

# Local embedding model (bge-small-zh-v1.5 int8): cached, sha256-verified, downloaded only when missing/mismatched.
$modelDir = if ($env:PANEL_MODEL_CACHE_DIR) { $env:PANEL_MODEL_CACHE_DIR } else { Join-Path $root 'packaging/cache/models/bge-small-zh-v1.5' }
New-Item -ItemType Directory -Force $modelDir | Out-Null
$modelBase = 'https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781'
$modelFiles = @(
    @{ Name = 'model_quantized.onnx'; Url = "$modelBase/onnx/model_quantized.onnx"; Sha = '15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc' },
    @{ Name = 'tokenizer.json'; Url = "$modelBase/tokenizer.json"; Sha = '48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26' }
)
foreach ($f in $modelFiles) {
    $dest = Join-Path $modelDir $f.Name
    $ok = (Test-Path $dest) -and ((Get-FileHash $dest -Algorithm SHA256).Hash.ToLower() -eq $f.Sha)
    if (-not $ok) {
        Write-Host "==> 下载模型文件 $($f.Name)"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $part = "$dest.part"
        if (Test-Path $part) { Remove-Item $part -Force }
        try {
            Invoke-WebRequest -Uri $f.Url -OutFile $part -UseBasicParsing -TimeoutSec 300
            $got = (Get-FileHash $part -Algorithm SHA256).Hash.ToLower()
            if ($got -ne $f.Sha) { throw "模型文件 $($f.Name) 校验失败 (sha256 $got)" }
            Move-Item $part $dest -Force
        } catch {
            if (Test-Path $part) { Remove-Item $part -Force }
            throw
        }
    }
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
