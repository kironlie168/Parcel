$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
& $python -m PyInstaller --noconfirm --clean --onedir --windowed --noupx --name ParcelV7 --icon parcel.ico --add-data "arrow.svg;." --hidden-import scrapling.parser --collect-data tzdata --exclude-module patchright --exclude-module browserforge --exclude-module scrapling.fetchers --exclude-module PySide6.QtNetwork --log-level WARN app.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
$target = Join-Path $PSScriptRoot 'dist/ParcelV7/_internal/playwright'
New-Item -ItemType Directory -Force -Path $target | Out-Null
Copy-Item -Recurse -Force -LiteralPath '../.venv/Lib/site-packages/playwright/driver' -Destination $target
& $python release_zip.py
if ($LASTEXITCODE -ne 0) { throw 'ZIP build failed' }
