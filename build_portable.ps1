param(
    [Parameter(Mandatory)]
    [string]$Python,
    [Parameter(Mandatory)]
    [string]$OutputRoot
)

$ErrorActionPreference = 'Stop'
$name = 'IV_Sweep_Viewer'
$out = [IO.Path]::GetFullPath($OutputRoot)
$dist = Join-Path $out 'dist'
$bundle = Join-Path $dist $name
$zip = Join-Path $out "$name-Windows-x64.zip"
if ((Test-Path -LiteralPath $bundle) -or (Test-Path -LiteralPath $zip)) {
    throw 'The output already exists. Choose a new output directory.'
}

& $Python -c 'import platform, struct; assert platform.system()=="Windows" and platform.machine()=="AMD64" and struct.calcsize("P")==8, "Build with Windows x64 Python"'
if ($LASTEXITCODE -ne 0) { throw 'Windows x64 Python is required.' }

& $Python -m PyInstaller --onedir --windowed --noupx --name $name `
    --distpath $dist --workpath (Join-Path $out 'build') --specpath $out `
    --add-binary ((Join-Path $PSScriptRoot 'native\iv_math.dll') + ':native') `
    --hidden-import matplotlib.backends.backend_svg --hidden-import matplotlib.backends.backend_pdf `
    --hidden-import matplotlib.backends.backend_ps --hidden-import matplotlib.backends.backend_pgf `
    --recursive-copy-metadata matplotlib --recursive-copy-metadata npTDMS `
    (Join-Path $PSScriptRoot 'viewer.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }

$pythonLicense = & $Python -c 'from pathlib import Path; import sys; print(Path(sys.base_prefix) / "LICENSE.txt")'
if ($LASTEXITCODE -ne 0) { throw 'Could not locate the Python license.' }
Copy-Item -LiteralPath $pythonLicense -Destination (Join-Path $bundle 'Python-LICENSE.txt')
$packagerLicenses = & $Python -c 'from importlib.metadata import distribution; d=distribution("PyInstaller"); print(d.locate_file(next(f for f in d.files if f.name=="COPYING.txt")))'
if ($LASTEXITCODE -ne 0) { throw 'Could not locate the PyInstaller license.' }
Copy-Item -LiteralPath $packagerLicenses -Destination (Join-Path $bundle 'PyInstaller-COPYING.txt')

@'
# IV Sweep Viewer 便携版

1. 将 ZIP 完整解压到可写文件夹。
2. 双击 IV_Sweep_Viewer.exe，再打开 TDMS 数据文件夹。
3. 筛选记录保存在 EXE 同目录的 state 文件夹，默认导出到同目录的 exports。

面向 Windows x64。移动程序时请保留 EXE 和 _internal 在同一目录。
程序已包含 Python 和运行依赖。初次启动会创建新的筛选记录库。
'@ | Set-Content -LiteralPath (Join-Path $bundle 'README.md') -Encoding utf8

Compress-Archive -LiteralPath $bundle -DestinationPath $zip
Get-FileHash -Algorithm SHA256 -LiteralPath $zip
