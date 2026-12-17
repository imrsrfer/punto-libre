param(
    [switch]$Demo,
    [switch]$Open,
    [int]$Port = 8765,
    [string]$Db = ".runtime\puntolibre.db"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    throw "Python no está en PATH. Instala Python 3.11 o posterior y vuelve a intentar."
}

if ($Demo) {
    & $python.Source app.py demo --db $Db
}

$serveArgs = @("app.py", "serve", "--db", $Db, "--port", "$Port")
if ($Open) {
    $serveArgs += "--open"
}
& $python.Source @serveArgs
exit $LASTEXITCODE
