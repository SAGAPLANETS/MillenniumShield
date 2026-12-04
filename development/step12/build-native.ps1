param([Parameter(Mandatory=$true)][string]$OutDir)

$ErrorActionPreference = 'Stop'
$output = [IO.Path]::GetFullPath($OutDir)
$gui = Join-Path $PSScriptRoot 'native.cpp'
$snapshot = Join-Path $PSScriptRoot 'snapshot.cpp'
$vswhere = Join-Path ([Environment]::GetEnvironmentVariable('ProgramFiles(x86)')) 'Microsoft Visual Studio\Installer\vswhere.exe'
if (!(Test-Path -LiteralPath $vswhere)) {
    throw 'Microsoft Visual Studio C++ Build Tools are required.'
}
$installation = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$installation) { throw 'No installed x64 C++ Build Tools were found.' }
$vcvars = Join-Path $installation 'VC\Auxiliary\Build\vcvars64.bat'
foreach ($path in @($output, $gui, $snapshot, $vcvars)) {
    if ($path -match '[\r\n"&|<>^%!]') { throw "Unsupported MSVC build path: $path" }
}
New-Item -ItemType Directory -Path $output -Force | Out-Null
Push-Location -LiteralPath $output
try {
    $flags = '/nologo /std:c++20 /EHsc /W4 /WX /utf-8 /O2 /MT /DUNICODE /D_UNICODE /D_WIN32_WINNT=0x0A00'
    $build = 'call "' + $vcvars + '" && cl.exe ' + $flags + ' "' + $gui + '" "' + $snapshot +
        '" /Fe:MillenniumShieldCommandCenter.exe /link /SUBSYSTEM:WINDOWS user32.lib gdi32.lib shell32.lib ole32.lib windowsapp.lib'
    & $env:ComSpec /d /s /c $build
    if ($LASTEXITCODE -ne 0) { throw "MSVC build failed with exit code $LASTEXITCODE." }
} finally {
    Pop-Location
}
