<#
.SYNOPSIS
  Primera puesta en marcha de VEXA en Docker (y también sirve para volver a levantarlo).
  Revisa Docker Desktop, conecta Tailscale, construye y levanta VEXA, descarga los modelos de Ollama
  y muestra la contraseña inicial del administrador y la dirección de acceso. Detalle: docs/docker.md

.EXAMPLE
  .\iniciar.ps1                         # modelo de chat llama3.2:1b
  .\iniciar.ps1 -Modelo llama3.2        # otro modelo de chat (más RAM)
  .\iniciar.ps1 -SinModelos             # no descargar modelos (ya están o se hará después)
#>
param([string]$Modelo = 'llama3.2:1b', [switch]$SinModelos)

# Los errores de docker se revisan con $LASTEXITCODE: con 'Stop', Windows PowerShell 5.1 convierte en
# error cualquier texto que docker escriba en stderr aunque el comando haya funcionado.
$ErrorActionPreference = 'Continue'
$ModeloEmbeddings = 'bge-m3'
$DockerDesktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'

function Write-Paso([string]$texto) { Write-Host ''; Write-Host "==> $texto" -ForegroundColor Cyan }
function Write-Aviso([string]$texto) { Write-Host $texto -ForegroundColor Yellow }
function Stop-Script([string]$texto) { Write-Host ''; Write-Host $texto -ForegroundColor Red; exit 1 }
function Confirm-Paso([string]$pregunta) {
    $r = Read-Host "$pregunta [s/N]"
    return @('s', 'si', 'sí', 'y', 'yes') -contains $r.Trim().ToLower()
}
function Test-DockerListo { docker info *> $null; return $LASTEXITCODE -eq 0 }
function Get-TailscaleIp {
    $salida = docker compose exec -T tailscale tailscale ip -4 2>$null
    foreach ($linea in @($salida)) { if ("$linea".Trim() -match '^100\.\d+\.\d+\.\d+$') { return "$linea".Trim() } }
    return $null
}

Set-Location $PSScriptRoot

# --- 1. Docker Desktop ---------------------------------------------------------------------------
Write-Paso 'Revisando Docker Desktop'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Aviso 'Docker Desktop no está instalado.'
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Stop-Script 'Instálalo desde https://www.docker.com/products/docker-desktop/ y vuelve a ejecutar este script.'
    }
    if (-not (Confirm-Paso '¿Instalarlo ahora con winget? (Windows pedirá permiso de administrador)')) {
        Stop-Script 'Instala Docker Desktop (https://www.docker.com/products/docker-desktop/) y vuelve a ejecutar este script.'
    }
    winget install --id Docker.DockerDesktop --exact --source winget --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { Stop-Script 'La instalación de Docker Desktop no terminó bien.' }
    Stop-Script ('Docker Desktop quedó instalado. Reinicia el equipo si lo pide, ábrelo una vez para aceptar ' +
                 'sus condiciones (usa el backend WSL 2) y vuelve a ejecutar este script.')
}
if (-not (Test-DockerListo)) {
    if (Test-Path $DockerDesktop) {
        Write-Host 'Docker Desktop no está abierto; abriéndolo (puede tardar hasta 3 minutos)...'
        Start-Process $DockerDesktop
        for ($i = 0; $i -lt 60 -and -not (Test-DockerListo); $i++) { Start-Sleep -Seconds 3 }
    }
    if (-not (Test-DockerListo)) { Stop-Script 'Docker no responde. Abre Docker Desktop, espera a que diga "Engine running" y vuelve a intentar.' }
}
$version = "$(docker compose version --short 2>$null)".Trim().TrimStart('v')
if ($LASTEXITCODE -ne 0 -or -not $version) { Stop-Script 'No se encontró "docker compose" (v2). Actualiza Docker Desktop.' }
try { $compose = [version]($version -replace '[^0-9.].*$', '') } catch { $compose = [version]'0.0' }
if ($compose -lt [version]'2.24') { Stop-Script "Docker Compose $version es muy antiguo; se necesita 2.24 o superior. Actualiza Docker Desktop." }
Write-Host "Docker listo (Compose $version)."

# --- 2. Ajustes opcionales -----------------------------------------------------------------------
if (-not (Test-Path '.env.docker')) {
    Copy-Item '.env.docker.example' '.env.docker'
    Write-Host 'Creado docker\.env.docker con los valores por defecto (opcional: edítalo para cambiar el modelo o MagicDNS).'
}

# --- 3. Tailscale --------------------------------------------------------------------------------
Write-Paso 'Conectando Tailscale (nodo vexa-servidor)'
docker compose up -d tailscale
if ($LASTEXITCODE -ne 0) { Stop-Script 'No se pudo iniciar el contenedor de Tailscale. Revisa: docker compose logs tailscale' }
$ip = $null
$enlaceMostrado = $false
for ($i = 0; $i -lt 200; $i++) {                       # hasta unos 10 minutos para iniciar sesión
    $ip = Get-TailscaleIp
    if ($ip) { break }
    if (-not $enlaceMostrado) {
        $enlace = (docker compose logs tailscale 2>$null | Select-String -Pattern 'https://login\.tailscale\.com/\S+' |
                   Select-Object -Last 1).Matches.Value
        if ($enlace) {
            Write-Host 'Inicia sesión en Tailscale con la cuenta de la organización. Se abrirá el navegador en:'
            Write-Host "  $enlace" -ForegroundColor Green
            Start-Process $enlace
            Write-Host 'Esperando a que termines (máximo 10 minutos)...'
            $enlaceMostrado = $true
        }
    }
    Start-Sleep -Seconds 3
}
if (-not $ip) {
    Stop-Script ('Tailscale no obtuvo IP. Revisa "docker compose logs tailscale" (enlace de inicio de sesión ' +
                 'o equipo pendiente de aprobación en la consola de Tailscale) y vuelve a ejecutar este script.')
}
Write-Host "Tailscale conectado: $ip"

# --- 4. VEXA y Ollama ----------------------------------------------------------------------------
Write-Paso 'Construyendo y levantando VEXA y Ollama (la primera vez tarda varios minutos)'
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Stop-Script 'Falló "docker compose up". Revisa los mensajes de arriba y "docker compose logs vexa".' }

# --- 5. Modelos ----------------------------------------------------------------------------------
if ($SinModelos) {
    Write-Aviso "Modelos omitidos. Para descargarlos: docker compose exec ollama ollama pull $Modelo ; docker compose exec ollama ollama pull $ModeloEmbeddings"
} else {
    Write-Paso 'Descargando modelos de Ollama (solo los que falten; pueden ser varios GB)'
    $instalados = "$(docker compose exec -T ollama ollama list 2>$null)"
    foreach ($m in @($Modelo, $ModeloEmbeddings)) {
        $nombre = if ($m -like '*:*') { $m } else { "${m}:latest" }
        if ($instalados -match [regex]::Escape($nombre)) { Write-Host "$m ya está descargado."; continue }
        docker compose exec ollama ollama pull $m
        if ($LASTEXITCODE -ne 0) { Write-Aviso "No se pudo descargar $m. Reintenta después con: docker compose exec ollama ollama pull $m" }
    }
}

# --- 6. Esperar a VEXA ---------------------------------------------------------------------------
Write-Paso 'Esperando a que VEXA responda'
$estado = ''
for ($i = 0; $i -lt 60; $i++) {                        # hasta 3 minutos
    $id = "$(docker compose ps -q vexa 2>$null)".Trim()
    if ($id) { $estado = "$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' $id 2>$null)".Trim() }
    if ($estado -eq 'healthy') { break }
    Start-Sleep -Seconds 3
}
if ($estado -ne 'healthy') { Stop-Script "VEXA no quedó listo (estado: '$estado'). Revisa: docker compose logs vexa" }
Write-Host 'VEXA está funcionando.'

# --- 7. Contraseña inicial -----------------------------------------------------------------------
$credenciales = docker compose exec -T vexa cat /data/vexa/credenciales_admin_inicial.txt 2>$null
if ($LASTEXITCODE -eq 0 -and $credenciales) {
    Write-Paso 'Contraseña inicial del administrador (anótala en un lugar seguro)'
    $credenciales | ForEach-Object { Write-Host "  $_" -ForegroundColor Green }
    if (Confirm-Paso '¿Ya la anotaste? Se borrará el archivo del contenedor') {
        docker compose exec -T vexa rm /data/vexa/credenciales_admin_inicial.txt
        Write-Host 'Archivo de credenciales borrado.'
    } else {
        Write-Aviso 'El archivo se conserva. Bórralo cuando la anotes: docker compose exec vexa rm /data/vexa/credenciales_admin_inicial.txt'
    }
} else {
    Write-Host 'La contraseña inicial ya se entregó antes (el archivo de credenciales no existe).'
}

# --- 8. Resumen ----------------------------------------------------------------------------------
Write-Paso 'Listo'
Write-Host "Abre VEXA desde cualquier equipo de tu red Tailscale:  http://${ip}:5000" -ForegroundColor Green
Write-Host "En los PCs de abogados: desktop\electron\configurar-cliente.ps1 -Url http://${ip}:5000"
Write-Host 'Antes de usarlo en serio, crea la clave de recuperación (docs/docker.md, sección Respaldos).'
