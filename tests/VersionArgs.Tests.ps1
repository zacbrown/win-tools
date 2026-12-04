#Requires -Version 7.2
# Offline checks: no DSC apply, downloads, or production tool changes.
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$scratch = Join-Path ([System.IO.Path]::GetTempPath()) ('wintools-version-test-' + [Guid]::NewGuid().ToString('N'))
$previousProfile = $env:USERPROFILE
$previousPreference = $PSNativeCommandUseErrorActionPreference
try {
    $bin = Join-Path $scratch '.local/bin'
    New-Item -ItemType Directory -Path $bin -Force | Out-Null
    @'
@echo off
if "%1"=="-h" (
    echo npiperelay v1.12.1 1>&2
    exit /b 0
)
if "%1"=="--version" (
    echo default-tool 2.3.4
    exit /b 0
)
exit /b 7
'@ | Set-Content -LiteralPath (Join-Path $bin 'version-fixture.cmd')
    $env:USERPROFILE = $scratch
    $PSNativeCommandUseErrorActionPreference = $true
    $module = Import-Module (Join-Path $repoRoot 'modules/WinTools/WinTools.psd1') -Force -PassThru
    & $module {
        $resource = [DirectArchive]::new()
        $resource.Name = 'fixture'
        $resource.Url = 'https://example.invalid/never-downloaded.zip'
        $resource.Binaries = @('version-fixture.cmd')
        $resource.Version = '2.3.4'
        if (-not $resource.Test()) { throw 'Default --version behavior regressed' }
        $resource.Version = '1.12.1'
        $resource.VersionArgs = @('-h')
        $resource.VersionRegex = '(?m)^npiperelay v(\d+\.\d+\.\d+)'
        if (-not $resource.Test()) { throw 'Custom help arguments/stderr version failed' }
        $state = $resource.Get()
        if ($state.InstalledVersion -ne '1.12.1' -or $state.VersionArgs[0] -ne '-h') {
            throw 'Get did not preserve the custom version arguments or installed version'
        }
        $resource.Version = '1.12.2'
        if ($resource.Test()) { throw 'A version mismatch was accepted' }
        $resource.VersionArgs = @('--invalid')
        if ($resource.Test()) { throw 'A failed version probe was accepted' }
    }
    Write-Host 'PASS: default/custom version arguments, stderr, Get state, mismatches, and failures'
} finally {
    $env:USERPROFILE = $previousProfile
    $PSNativeCommandUseErrorActionPreference = $previousPreference
    if (Test-Path -LiteralPath $scratch) { Remove-Item -LiteralPath $scratch -Recurse -Force }
}
