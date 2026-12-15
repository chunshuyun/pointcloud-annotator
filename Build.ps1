# Package the native desktop app into a standalone Windows directory bundle.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Run Setup.ps1 before packaging.' }

$runtime = Join-Path $root '.build-tmp'
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$env:TMP = $runtime
$env:TEMP = $runtime
$env:PYINSTALLER_CONFIG_DIR = Join-Path $runtime 'pyinstaller'
$env:PYTHONUTF8 = '1'

$build = Join-Path $root 'build'
$examples = Join-Path $root 'examples'
New-Item -ItemType Directory -Force -Path $build | Out-Null

$binding = & $python -c "from importlib.util import find_spec; from pathlib import Path; root=Path(find_spec('open3d').origin).parent; print('open3d.pybind' if any(root.glob('pybind*.pyd')) else 'open3d.cpu.pybind')"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $python -m PyInstaller --noconfirm --onedir --windowed --name PointCloudAnnotator --noconsole --noupx `
  --distpath (Join-Path $root 'dist') --workpath $build --specpath $build `
  --add-data "$examples;examples" --collect-binaries open3d --collect-data open3d `
  --hidden-import $binding --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide2 `
  (Join-Path $root 'main.py')
exit $LASTEXITCODE
