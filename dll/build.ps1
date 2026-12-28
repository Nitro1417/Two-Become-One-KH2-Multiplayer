# Builds the in-game DLL (Release) into kh2coop\dll\out\kh2coop.dll. Needs Visual Studio Build Tools 2022 + CMake.
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -property installationPath
$build = Join-Path $here "out\build"
cmd /c "`"$vs\VC\Auxiliary\Build\vcvars64.bat`" >nul && cmake -S `"$here`" -B `"$build`" -G `"NMake Makefiles`" -DCMAKE_BUILD_TYPE=Release && cmake --build `"$build`" --target kh2coop"
if ($LASTEXITCODE) { throw "build failed" }
Copy-Item (Join-Path $build "kh2coop.dll") (Join-Path $here "out\kh2coop.dll") -Force
"built: $(Join-Path $here 'out\kh2coop.dll')"
