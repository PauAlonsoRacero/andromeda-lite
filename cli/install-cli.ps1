# ============================================================
#  ANDROMEDA CLI — Instalador para Windows
#  Crea el comando 'andromeda' para CMD y PowerShell.
#  Solo usa un .cmd: no depende de la política de ejecución de scripts
#  de PowerShell ni toca el perfil de PowerShell.
#  El CLI NO se actualiza con la app: vuelve a ejecutar este script tras actualizar.
# ============================================================

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinDir = Join-Path $env:USERPROFILE ".andromeda\bin"

Write-Host ""
Write-Host "  ✦ Instalando Andromeda CLI..." -ForegroundColor Cyan
Write-Host ""

# 1. Elegir un Python real. El alias de la Tienda de Windows (WindowsApps) no
#    sirve: abre la Tienda en vez de ejecutar el CLI.
function Test-RealPython($cmd) {
    if (-not $cmd) { return $false }
    if ($cmd.Source -like "*\WindowsApps\*") { return $false }
    return $true
}
$pythonExe = $null
$cand = Get-Command python -ErrorAction SilentlyContinue
if (Test-RealPython $cand) { $pythonExe = $cand.Source }
if (-not $pythonExe) {
    # lanzador oficial: py -3
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        $resolved = & $py.Source -3 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved) { $pythonExe = $resolved.Trim() }
    }
}
if (-not $pythonExe) {
    Write-Host "  [ERROR] No se encontró un Python 3 utilizable." -ForegroundColor Red
    Write-Host "  El alias de la Tienda de Windows no cuenta. Instala Python desde https://python.org" -ForegroundColor Yellow
    exit 1
}
& $pythonExe -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "  [ERROR] Hace falta Python 3.9 o superior: $pythonExe" -ForegroundColor Red
    exit 1
}
Write-Host "  [OK] Python: $pythonExe" -ForegroundColor Green
Write-Host "       El comando usará ese Python. Si lo desinstalas, vuelve a ejecutar este script."

# 2. Copiar el CLI
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
Copy-Item (Join-Path $ScriptDir "andromeda_cli.py") (Join-Path $BinDir "andromeda_cli.py") -Force

# 3. Wrapper andromeda.cmd (funciona en CMD y en PowerShell)
$wrapperCmd = "@echo off`r`n`"$pythonExe`" `"$BinDir\andromeda_cli.py`" %*`r`n"
[System.IO.File]::WriteAllText((Join-Path $BinDir "andromeda.cmd"), $wrapperCmd, [System.Text.Encoding]::ASCII)

# 4. PATH de usuario
$currentPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if (($currentPath -split ";") -notcontains $BinDir) {
    [Environment]::SetEnvironmentVariable("PATH", "$currentPath;$BinDir", "User")
    Write-Host "  [OK] $BinDir añadido al PATH" -ForegroundColor Green
    Write-Host "  [!] Abre una terminal nueva para que el PATH se actualice" -ForegroundColor Yellow
} else {
    Write-Host "  [OK] PATH ya configurado" -ForegroundColor Green
}

Write-Host ""
Write-Host "  ✦ Andromeda CLI instalado" -ForegroundColor Green
Write-Host "    Uso:  andromeda ""explica este error""   |   andromeda --shell   |   andromeda --help"
Write-Host "    El CLI encuentra la app y su token en %USERPROFILE%\.andromeda\session.json (la app debe estar abierta)."
Write-Host ""
