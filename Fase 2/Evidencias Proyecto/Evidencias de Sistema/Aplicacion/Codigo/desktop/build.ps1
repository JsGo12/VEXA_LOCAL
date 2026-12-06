$ErrorActionPreference = 'Stop'
# Empaqueta backend/run.py (Waitress + paquete vexa) con PyInstaller y genera el instalador NSIS de Electron.
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$nodeCommand = Get-Command node -ErrorAction SilentlyContinue
$corepackCommand = Get-Command corepack -ErrorAction SilentlyContinue
if (-not $nodeCommand -or -not $corepackCommand) {
    throw 'Instala Node.js 24 LTS, cierra y vuelve a abrir PowerShell, y repite la compilación. Node incluye Corepack; no hace falta ejecutar corepack enable.'
}
$nodeVersion = [version]((& node --version).TrimStart('v'))
if ($nodeVersion -lt [version]'22.12.0') {
    throw "VEXA requiere Node.js 22.12.0 o posterior; se encontró $nodeVersion. Instala Node.js 24 LTS."
}
$pythonCommand = if ($env:VEXA_PYTHON) { $env:VEXA_PYTHON } else { (Get-Command python -ErrorAction Stop).Source }
$venvPython = Join-Path $PSScriptRoot 'backend/.venv/Scripts/python.exe'
Push-Location $projectRoot
try {
    if (-not (Test-Path -LiteralPath $venvPython)) {
        & $pythonCommand -m venv (Join-Path $PSScriptRoot 'backend/.venv')
    }
    & $venvPython -m pip install -r 'desktop/backend/requirements-build.txt'
    if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias de compilación.' }
    & $venvPython -m PyInstaller `
        --noconfirm `
        --clean `
        --onedir `
        --name VexaBackend `
        --distpath 'desktop/backend/dist' `
        --workpath 'desktop/backend/build' `
        --specpath 'desktop/backend' `
        --paths "$projectRoot\backend" `
        --add-data "$projectRoot\frontend\templates;templates" `
        --add-data "$projectRoot\frontend\static;static" `
        --collect-submodules vexa `
        --collect-all pdfplumber `
        --collect-all ollama `
        --collect-all docx `
        --collect-all pptx `
        --collect-all openpyxl `
        --collect-all pypdfium2 `
        --collect-all numpy `
        --hidden-import waitress --hidden-import dotenv `
        'backend/run.py'
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller no pudo empaquetar el backend.' }

    # El instalador se arma en una carpeta temporal de ruta corta: con la ruta del repositorio
    # (OneDrive\...\Fase 2\Evidencias Proyecto\...) la carpeta desde la que electron-builder lanza
    # makensis supera los 260 caracteres y Windows no puede iniciarlo (error ENOENT).
    $stage = Join-Path ([IO.Path]::GetTempPath()) 'vexa-build'
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    $stageElectron = Join-Path $stage 'desktop/electron'
    New-Item -ItemType Directory -Path $stageElectron, (Join-Path $stage 'desktop/backend/dist'), (Join-Path $stage 'frontend/static/img') | Out-Null
    foreach ($file in 'main.js', 'package.json', 'pnpm-lock.yaml', 'pnpm-workspace.yaml') {
        Copy-Item -LiteralPath (Join-Path $projectRoot "desktop/electron/$file") -Destination $stageElectron
    }
    Copy-Item -LiteralPath (Join-Path $projectRoot 'frontend/static/img/icon.ico') -Destination (Join-Path $stage 'frontend/static/img')
    Copy-Item -LiteralPath (Join-Path $projectRoot 'desktop/backend/dist/VexaBackend') -Destination (Join-Path $stage 'desktop/backend/dist') -Recurse

    # electron-builder ejecuta `pnpm` directamente para listar dependencias. Sin `corepack enable`
    # ese comando no existe, así que se crea un pnpm.cmd temporal que delega en Corepack, solo
    # para esta compilación (no cambia nada en el sistema).
    $pnpmShimDir = Join-Path $stage 'pnpm-shim'
    New-Item -ItemType Directory -Path $pnpmShimDir | Out-Null
    Set-Content -LiteralPath (Join-Path $pnpmShimDir 'pnpm.cmd') -Value "@corepack pnpm %*" -Encoding Ascii
    $previousPath = $env:Path
    $env:Path = "$pnpmShimDir;$env:Path"
    Push-Location $stageElectron
    try {
        corepack pnpm install --frozen-lockfile
        if ($LASTEXITCODE -ne 0) { throw 'Corepack no pudo instalar las dependencias de Electron.' }
        corepack pnpm run dist:win
        if ($LASTEXITCODE -ne 0) { throw 'Falló la creación del instalador NSIS.' }
        $release = Join-Path $projectRoot 'desktop/electron/release'
        New-Item -ItemType Directory -Force -Path $release | Out-Null
        Get-ChildItem -LiteralPath (Join-Path $stageElectron 'release') -File -Filter '*.exe' | Copy-Item -Destination $release -Force
        Write-Host "Instalador listo en: $release"
    }
    finally {
        Pop-Location
        $env:Path = $previousPath
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}
finally {
    Pop-Location
}
