# Create a local virtual environment and install dependencies for Windows.
param([string]$Python = "")
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$venv = Join-Path $root '.venv'
$projectPython = Join-Path $venv 'Scripts\python.exe'

if (!(Test-Path -LiteralPath $projectPython)) {
    if ($Python) {
        & $Python -m venv $venv
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.10 -m venv $venv
        if ($LASTEXITCODE -ne 0) {
            & py -3 -m venv $venv
        }
    } else {
        & python -m venv $venv
    }
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

& $projectPython -m pip --disable-pip-version-check install --upgrade pip
& $projectPython -m pip --disable-pip-version-check install -r (Join-Path $root 'requirements-build.txt')
exit $LASTEXITCODE
