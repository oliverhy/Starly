# Windows host tests compile the same Rust library and Node-API binding as the HAP.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../main").Path
$env:Path = "$HOME/.cargo/bin;$env:Path"
cargo build --release --locked --offline --manifest-path "$root/rust/Cargo.toml"
if ($LASTEXITCODE) { throw 'Rust host build failed' }
$ver = node -p "process.versions.node"
$headers = Join-Path $env:LOCALAPPDATA "node-gyp/Cache/$ver"
if (!(Test-Path "$headers/x64/node.lib")) { throw "Install the node-gyp headers for Node $ver first" }
if (!(Get-Command cl.exe -ErrorAction SilentlyContinue)) {
  $vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
  & "$vs/Common7/Tools/Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
}
Push-Location "$root/rust/target/release"
try {
  cl.exe /nologo /LD /EHsc /std:c++17 /DSTARLY_HOST_TEST /I"$headers/include/node" "$root/cpp/binding.cpp" /link /OUT:starly_core.node starly_mobile_core.lib "$headers/x64/node.lib" userenv.lib ws2_32.lib advapi32.lib ntdll.lib bcrypt.lib runtimeobject.lib
  if ($LASTEXITCODE) { throw 'Node-API test binding failed' }
} finally {
  Pop-Location
}
