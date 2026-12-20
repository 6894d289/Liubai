# Invoke only after inspecting the offline preview and confirming the current public offer.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$VerifiedFree,
    [Parameter(Mandatory,ParameterSetName='Replay')][string]$OutFile,
    [Parameter(Mandatory,ParameterSetName='Replay')][switch]$SendSynthetic,
    [Parameter(Mandatory,ParameterSetName='Live')][switch]$Web
)
$ErrorActionPreference = 'Stop'
if ((-not $SendSynthetic -and -not $Web) -or $VerifiedFree -cne [DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(8)).ToString('yyyy-MM-dd')) {
    throw 'Current free offer and explicit mode required.'
}
$previous = $env:MAP_API_KEY
$key = $null
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    try {
        $file = Join-Path $env:LOCALAPPDATA 'Liubai\map-d5.json'
        $config = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($config.model -cne 'MiniCPM-V-4.7-1B') { throw 'Unexpected model' }
        $key = ConvertTo-SecureString -String $config.key
        $env:MAP_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
    } catch {
        throw 'Unable to read the local D5 credential for this Windows account.'
    }
    if ($Web) {
        & .\.venv\Scripts\python.exe -X utf8 -m tools.d5 --web --verified-free $VerifiedFree
    } else {
        & .\.venv\Scripts\python.exe -X utf8 -m tools.d5 --send-synthetic --verified-free $VerifiedFree --out $OutFile
    }
    if ($LASTEXITCODE -ne 0) { throw 'D5 stopped. Inspect the sanitized report before proceeding.' }
} finally {
    $env:MAP_API_KEY = $previous
    if ($null -ne $key) { $key.Dispose() }
    Pop-Location
}
