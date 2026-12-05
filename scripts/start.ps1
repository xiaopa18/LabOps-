$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$StaticIndex = Join-Path $RepoRoot "backend\labops\static\index.html"

if (-not (Test-Path $StaticIndex)) {
    Write-Host "[LabOps] 首次运行，正在构建前端静态资源..." -ForegroundColor Cyan
    if (Test-Path "C:\Program Files\nodejs") {
        $env:Path = "C:\Program Files\nodejs;" + $env:Path
    }
    npm install --prefix (Join-Path $RepoRoot "frontend")
    npm run build --prefix (Join-Path $RepoRoot "frontend")
}

$VenvPython = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[LabOps] 正在同步 Python 虚拟环境依赖..." -ForegroundColor Cyan
    uv sync --directory (Join-Path $RepoRoot "backend")
}

Write-Host "[LabOps] 启动本地服务 http://127.0.0.1:4185/ ..." -ForegroundColor Green
& $VenvPython -m labops.cli @args
