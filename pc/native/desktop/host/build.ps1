# Build only into a new, side-by-side PC candidate folder. No service process,
# install, registry update, profile access or code signing occurs in this script.
[CmdletBinding()]
param([switch]$CheckNotices)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Desktop = Split-Path -Parent $PSScriptRoot
$Native = Split-Path -Parent $Desktop
$Pc = Split-Path -Parent $Native
$Target = 'x86_64-pc-windows-msvc'
$Scratch = Join-Path $Pc 'build-rust-all-20261226/net/ship'
$Version = '2.1.46-rc.1'
$Manifests = @(
    @{Bin='starly_channel';Manifest=(Join-Path $Native 'data_channel/Cargo.toml'); Features=@()}
    @{Bin='StarlyQuestion';Manifest=(Join-Path $Native 'bridge_lab/Cargo.toml'); Features=@()}
    @{Bin='StarlyBridge';Manifest=(Join-Path $PSScriptRoot 'Cargo.toml'); Features=@('--features','desktop')}
)
$Cargo = Join-Path $env:USERPROFILE '.cargo/bin/cargo.exe'
if (-not (Test-Path -LiteralPath $Cargo -PathType Leaf)) {
    $Cargo = (Get-Command cargo.exe -CommandType Application).Path
}
# Package only a stable source tree. A module may be edited during the long
# single-job release link; never label an earlier binary as that newer source.
$SourceRoots=@('bridge_lab','data_channel','offline_core','desktop/host','desktop/network',
    'desktop/shell','desktop/engine','desktop/backend','desktop/sync','desktop/media','desktop/harness')
function Get-InputStamp {
    $inputs=New-Object 'System.Collections.Generic.List[string]'
    foreach ($relative in $SourceRoots) {
        $root=Join-Path $Native $relative
        foreach ($name in @('Cargo.toml','Cargo.lock','build.rs','windows.manifest')) {
            $file=Join-Path $root $name
            if (Test-Path -LiteralPath $file -PathType Leaf) { $inputs.Add($file) }
        }
        # Treat include_str!/include_bytes! assets as source: the CDP snippets,
        # tray image, media fixtures and future resources need not be Rust.
        Get-ChildItem -LiteralPath (Join-Path $root 'src') -File -Force -Recurse -ErrorAction Stop |
            ForEach-Object {
                if ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected source link.' }
                $inputs.Add($_.FullName)
            }
    }
    $inputs.Add((Join-Path $PSScriptRoot 'README.md'))
    $inputs.Add((Join-Path $PSScriptRoot 'build.ps1'))
    $stamps=foreach ($file in ($inputs | Sort-Object -Unique)) {
        $file+' '+(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    }
    return ($stamps -join '|')
}
function Build-Native([hashtable]$item) {
    $more=$item.Features
    & $Cargo build --release --offline --locked -j 1 --target $Target --manifest-path $item.Manifest --bin $item.Bin @more
    if ($LASTEXITCODE -ne 0) { throw "Build failed: $($item.Bin)" }
    $binary=Join-Path $Scratch "$Target/release/$($item.Bin).exe"
    if (-not (Test-Path -LiteralPath $binary -PathType Leaf)) { throw "Missing $binary" }
}
function New-Notices {
    $packages=@{}
    $tracked=foreach ($relative in $SourceRoots) {
        (Get-Item -LiteralPath (Join-Path $Native "$relative/Cargo.toml")).FullName
    }
    foreach ($item in $Manifests) {
        $more=$item.Features
        $metadata=& $Cargo metadata --format-version 1 --filter-platform $Target --offline --locked --manifest-path $item.Manifest @more
        if ($LASTEXITCODE -ne 0) { throw "Dependency metadata failed: $($item.Bin)" }
        $document=$metadata | ConvertFrom-Json
        foreach ($package in $document.packages) {
            if ($package.source) { $packages["$($package.name) $($package.version)"]=$package }
            elseif ($package.manifest_path -notin $tracked) { throw "Untracked local build dependency: $($package.name)" }
        }
    }
    if ($packages.Count -lt 50) { throw 'Incomplete dependency metadata' }
    $index=New-Object System.Text.StringBuilder
    $licenses=@{}
    $hash=[System.Security.Cryptography.SHA256]::Create()
    [void]$index.AppendLine('Starly Bridge - Third-party notices')
    [void]$index.AppendLine('Includes target dependencies, build tooling and shared helper dependencies.')
    [void]$index.AppendLine('Unmodified upstream sources: https://crates.io/crates/<crate>/<version>')
    $apache=$null
    $missing=New-Object 'System.Collections.Generic.List[string]'
    try {
        foreach ($name in ($packages.Keys | Sort-Object)) {
            $pkg=$packages[$name]
            $folder=Split-Path -Parent $pkg.manifest_path
            $notes=@(Get-ChildItem -LiteralPath $folder -File | Where-Object {
                $_.Name -match '^(LICEN[SC]E|COPYING|UNLICENSE|NOTICE)([-._]|$)'
            } | Sort-Object Name)
            $blocks=New-Object 'System.Collections.Generic.List[string]'
            foreach ($note in $notes) {
                if (($note.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $note.Length -gt 2MB) { throw "Unexpected license file for $name" }
                $body=[IO.File]::ReadAllText($note.FullName).Trim()
                if (-not $body) {continue}
                $id=[BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($body))).Replace('-','').Substring(0,20)
                if ($licenses.ContainsKey($id) -and $licenses[$id] -cne $body) { throw "Different notice with same identifier for $name" }
                $licenses[$id]=$body
                if ($note.Name -match '^LICENSE-APACHE' -and $body -match 'Apache License' -and $body.Length -gt 9500 -and $body.Length -lt 12500) { $apache=$id }
                $blocks.Add("$($note.Name):$id")
            }
            if (-not $blocks.Count) {
                if ($pkg.license -notmatch '^(MIT/Apache-2.0|MIT OR Apache-2.0|Apache-2.0 OR MIT|Apache-2.0)$') {
                    throw "Missing third-party notice: $name $($pkg.license)"
                }
                $missing.Add($name)
                $blocks.Add('Apache-2.0 (see below)')
            }
            [void]$index.AppendLine("$name | $($pkg.license) | $($blocks -join ', ')")
        }
        if ($missing.Count) {
            if (-not $apache) { throw 'No Apache-2.0 license text' }
            [void]$index.AppendLine("Apache-2.0: $apache for $($missing -join ', ')")
        }
        foreach ($id in ($licenses.Keys | Sort-Object)) {
            [void]$index.AppendLine()
            [void]$index.AppendLine("----- $id -----")
            [void]$index.AppendLine($licenses[$id])
        }
    } finally { $hash.Dispose() }
    Write-Host "Dependency notices: $($packages.Count) entries; $($licenses.Count) distinct texts"
    return $index.ToString()
}

function Test-Package([string]$folder,[string]$archive) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip=[IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $files=Get-ChildItem -LiteralPath $folder -File
        if ($zip.Entries.Count -ne $files.Count -or $zip.Entries.Count -ne 6) { throw 'Invalid archive contents' }
        foreach ($entry in $zip.Entries) {
            if ($entry.FullName -notmatch '^(StarlyBridge\.exe|StarlyQuestion\.exe|starly_channel\.exe|README\.md|THIRD-PARTY-NOTICES\.txt|SHA256SUMS\.txt)$') { throw 'Unexpected archive entry' }
            $origin=Join-Path $folder $entry.FullName
            $stream=$entry.Open()
            try {
                $actual=(Get-FileHash -Algorithm SHA256 -InputStream $stream).Hash
                if ($actual -ne (Get-FileHash -LiteralPath $origin -Algorithm SHA256).Hash) { throw "Archive mismatch for $($entry.FullName)" }
            } finally { $stream.Dispose() }
        }
    } finally { $zip.Dispose() }
}

$vars=@('PATH','CARGO_TARGET_DIR','CARGO_BUILD_JOBS','CARGO_NET_OFFLINE','CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS','RUSTFLAGS','CARGO_ENCODED_RUSTFLAGS')
$prior=@{}
foreach($v in $vars){ $prior[$v]=[Environment]::GetEnvironmentVariable($v,'Process') }
try {
    $env:PATH=(Split-Path -Parent $Cargo)+';'+$env:PATH
    $env:CARGO_TARGET_DIR=$Scratch
    $env:CARGO_BUILD_JOBS='1'
    $env:CARGO_NET_OFFLINE='true'
    $env:RUSTFLAGS=$null
    $env:CARGO_ENCODED_RUSTFLAGS=$null
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS='-C target-feature=+crt-static'
    $stamp=Get-InputStamp
    $notices=New-Notices
    if ($CheckNotices) { return }
    foreach ($item in $Manifests) { Build-Native $item }
    if ($stamp -cne (Get-InputStamp)) { throw 'Source files changed during compilation; rebuild before packaging.' }
    $folder=Join-Path $Pc ("dist-rust-$Version-"+(Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    $archive=$folder+'.zip'
    if ((Test-Path -LiteralPath $folder) -or (Test-Path -LiteralPath $archive)) { throw 'Refusing to overwrite an existing package.' }
    $source=Join-Path $Scratch "$Target/release"
    $main=Get-Item -LiteralPath (Join-Path $source 'StarlyBridge.exe')
    if ($main.VersionInfo.FileVersion -ne '2.1.46.1') { throw 'Unexpected Windows application file version.' }
    $null=New-Item -ItemType Directory -Path $folder
    foreach ($item in $Manifests) {
        Copy-Item -LiteralPath (Join-Path $source ($item.Bin+'.exe')) -Destination $folder
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination $folder
    $utf8=New-Object Text.UTF8Encoding($false)
    [IO.File]::WriteAllText((Join-Path $folder 'THIRD-PARTY-NOTICES.txt'),$notices,$utf8)
    $sums=Get-ChildItem -LiteralPath $folder -File | Sort-Object Name | ForEach-Object {
        (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant()+'  '+$_.Name
    }
    [IO.File]::WriteAllLines((Join-Path $folder 'SHA256SUMS.txt'),[string[]]$sums,$utf8)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory($folder,$archive,[IO.Compression.CompressionLevel]::Optimal,$false)
    Test-Package $folder $archive
    Get-ChildItem -LiteralPath $folder -File | Select-Object Name,Length
    Get-FileHash -LiteralPath $archive -Algorithm SHA256 | Format-List
} finally {
    foreach($v in $vars){ [Environment]::SetEnvironmentVariable($v,$prior[$v],'Process') }
}
