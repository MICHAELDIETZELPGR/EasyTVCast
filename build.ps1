# Builds dist\Easy TV Cast Setup.exe. Needs Windows and Python 3.13; everything else is part of Windows.
#   -Env  a virtual environment that already has requirements.txt installed (otherwise one is made in build\env)
param([string]$Env)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$out = "$PSScriptRoot\build"; $pack = "$out\pack"
if (-not $Env) {
    $Env = "$out\env"
    if (-not (Test-Path "$Env\Scripts\python.exe")) { python -m venv $Env }
    & "$Env\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if ($LASTEXITCODE) { throw 'Installing the components failed.' }
}
$base = & "$Env\Scripts\python.exe" -c "import sys; print(sys.base_prefix)"
$ver = & "$Env\Scripts\python.exe" -c "import sys; print('%d%d' % sys.version_info[:2])"
if (Test-Path $pack) { Remove-Item $pack -Recurse -Force }
New-Item -ItemType Directory -Force "$pack\runtime", "$pack\app", "$PSScriptRoot\dist" | Out-Null

function Copy-Tree($from, $to, $skipDirs, $skipFiles) {
    robocopy $from $to /E /NFL /NDL /NJH /NJS /NP /XD $skipDirs /XF $skipFiles | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying $from failed." }
}
# A private copy of Python, without the parts this app never uses.
foreach ($f in 'python.exe', 'pythonw.exe', 'python3.dll', "python$ver.dll", 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt') {
    [IO.File]::WriteAllBytes("$pack\runtime\$f", [IO.File]::ReadAllBytes("$base\$f"))
}
Copy-Tree "$base\DLLs" "$pack\runtime\DLLs" @('__pycache__') @('_tkinter.pyd', 'tcl86t.dll', 'tk86t.dll', '_test*', 'sqlite3.dll', '_sqlite3.pyd')
Copy-Tree "$base\Lib" "$pack\runtime\Lib" @('__pycache__', 'site-packages', 'test', 'idlelib', 'ensurepip', 'turtledemo', 'tkinter', 'venv', 'sqlite3', 'pydoc_data', '_pyrepl') @('turtle.py')
Copy-Tree "$Env\Lib\site-packages" "$pack\runtime\Lib\site-packages" @('__pycache__', 'pip', 'pip-*') @()
Get-ChildItem "$pack\runtime" -Recurse -File | Where-Object { $_.IsReadOnly } | ForEach-Object { $_.IsReadOnly = $false }
[IO.File]::WriteAllText("$pack\runtime\python$ver._pth", "Lib`r`nDLLs`r`nLib\site-packages`r`n..\app`r`n")

Copy-Item app\*.py, app\panel.html, app\icon.ico "$pack\app"
Copy-Item README.md "$pack\README.txt"
Copy-Item THIRD-PARTY-NOTICES.txt $pack
& "$pack\runtime\python.exe" -m compileall -q "$pack\runtime\Lib" "$pack\app"
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$opts = '/nologo', '/target:winexe', '/optimize', "/win32icon:app\icon.ico", '/win32manifest:installer\app.manifest', '/r:System.IO.Compression.dll', '/r:System.IO.Compression.FileSystem.dll', '/r:Microsoft.CSharp.dll'
& $csc $opts "/out:$pack\Uninstall.exe" installer\Setup.cs; if ($LASTEXITCODE) { throw 'Building Uninstall.exe failed.' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path "$out\payload.zip") { Remove-Item "$out\payload.zip" }
[IO.Compression.ZipFile]::CreateFromDirectory($pack, "$out\payload.zip", 'Optimal', $false)
$exe = "$PSScriptRoot\dist\Easy TV Cast Setup.exe"
& $csc $opts "/out:$exe" "/resource:$out\payload.zip,payload.zip" installer\Setup.cs; if ($LASTEXITCODE) { throw 'Building the setup file failed.' }
"{0}  {1:N0} MB" -f $exe, ((Get-Item $exe).Length / 1MB)
