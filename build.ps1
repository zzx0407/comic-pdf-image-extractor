#requires -Version 5.1
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = 'python'
}

$icon = Join-Path $PSScriptRoot 'assets\icon.ico'
if (-not (Test-Path -LiteralPath $icon)) {
    & $python (Join-Path $PSScriptRoot 'tools\make_icon.py')
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name 'ComicPDFImageExtractor' `
    --icon 'assets\icon.ico' `
    --add-data 'assets\icon.ico;assets' `
    'app.py'

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Host "Built: $(Join-Path $PSScriptRoot 'dist\ComicPDFImageExtractor.exe')"
