# Without -SendPair, only preview the two pinned public images. No credentials.
[CmdletBinding()]
param(
    [switch]$SendPair,
    [switch]$IncludeText,
    [string]$VerifiedFree,
    [switch]$VerifiedBilling
)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    $python = '.\.venv\Scripts\python.exe'
    if (-not $SendPair) {
        if ($IncludeText -or $VerifiedFree -or $VerifiedBilling) { throw 'Use -SendPair to authorize images.' }
        & $python -X utf8 -m tools.d5_vision
        if ($LASTEXITCODE -ne 0) { throw 'Offline preview failed.' }
        return
    }
    if (Test-Path -LiteralPath 'reports\D5-vision.json') { throw 'Existing report protected.' }
    $flags = @('--send-pair')
    if ($IncludeText) { $flags += '--include-text' }
    if ($VerifiedBilling -and -not $VerifiedFree) {
        $flags += '--verified-billing'
    } elseif (-not $VerifiedBilling -and $VerifiedFree -ceq [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd')) {
        $flags += @('--verified-free', $VerifiedFree)
    } else {
        throw 'Confirm the current free offer OR explicit rates and budget.'
    }

    # Same per-user DPAPI file as tools/d5.ps1. Never put a key in arguments or output.
    $previous = $env:MAP_API_KEY
    $previousModel = $env:FOCUS_MAP_MODEL
    $key = $null
    try {
        try {
            $file = Join-Path $env:LOCALAPPDATA 'Liubai\map-d5.json'
            $config = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($config.model -cne 'MiniCPM-V-4.7-1B') { throw 'Unexpected model' }
            $key = ConvertTo-SecureString -String $config.key
            $env:MAP_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
            $env:FOCUS_MAP_MODEL = $config.model
        } catch {
            throw 'Unable to read the local D5 credential for this Windows account.'
        }
        & $python -X utf8 -m tools.d5_vision @flags
        if ($LASTEXITCODE -ne 0) { throw 'Stopped. Check billing and any sanitized report. Do not retry automatically.' }
    } finally {
        $env:MAP_API_KEY = $previous
        $env:FOCUS_MAP_MODEL = $previousModel
        if ($null -ne $key) { $key.Dispose() }
    }
} finally {
    Pop-Location
}
