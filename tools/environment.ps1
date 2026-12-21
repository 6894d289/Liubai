# Windows / PowerShell 5.1+. No window titles or full executable paths are collected.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
function Get-ResourceSnapshot {
    $os = Get-CimInstance Win32_OperatingSystem
    $proc = Get-CimInstance Win32_Processor | Select-Object -First 1
    $stats = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
    $peripherals = @(Get-CimInstance Win32_PnPEntity | Where-Object { $_.PNPClass -in 'Camera','AudioEndpoint' } |
        Select-Object PNPClass,Name,Status)
    $voices = @(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\*' -ErrorAction SilentlyContinue |
        Where-Object { $_.PSChildName -like '*zhCN*' } | Select-Object -ExpandProperty PSChildName)
    $top = @(Get-Process | Sort-Object -Property PrivateMemorySize64 -Descending | Select-Object -First 5 -Property @{Name='working_set_mib';Expression={[int]($_.WorkingSet64/1MB)}},@{Name='private_mib';Expression={[int]($_.PrivateMemorySize64/1MB)}})
    $keySet = $false
    foreach ($scope in 'User','Process','Machine') {
        if ([Environment]::GetEnvironmentVariable('MAP_API_KEY', $scope)) { $keySet=$true }
    }
    $pyProbe = @'
import ctypes, json, platform, sqlite3, struct
from importlib.metadata import distributions
from pathlib import Path
installed = {d.name.lower().replace('_', '-'): d.version for d in distributions()}
pins = [line.split()[0].split('==') for line in Path('requirements.txt').read_text(encoding='utf8').splitlines()
        if not line.startswith('#') and '==' in line]
mismatch = [name for name, version in pins if installed.get(name.lower().replace('_', '-')) != version]
metric = ctypes.windll.user32.GetSystemMetrics
print(json.dumps(dict(version=platform.python_version(),bits=struct.calcsize("P")*8,
    sqlite=sqlite3.sqlite_version, dependency_mismatch=mismatch, desktop=[metric(0),metric(1)])))
'@
    if (Test-Path -LiteralPath '.\.venv\Scripts\python.exe') {
        $python = $pyProbe | & .\.venv\Scripts\python.exe -X utf8 -
    } else {
        $python = $pyProbe | & py -3 -X utf8 -
    }
    if ($LASTEXITCODE -ne 0) {throw "Python unavailable"}
    [ordered]@{
        local_time = Get-Date -Format o
        windows = $os.Caption
        version = $os.Version
        architecture = $os.OSArchitecture
        cpu = $proc.Name.Trim()
        physical_cores = $proc.NumberOfCores
        logical_processors = $proc.NumberOfLogicalProcessors
        display = @(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name)
        physical_mib = [math]::Round($os.TotalVisibleMemorySize/1024,1)
        available_mib = $stats.AvailableMBytes
        commit_mib = [math]::Round($stats.CommittedBytes/1MB,1)
        limit_mib = [math]::Round($stats.CommitLimit/1MB,1)
        top_5_by_private_mib = $top
        devices = $peripherals
        chinese_voices = $voices
        map_key_in_expected_environment_variable = $keySet
        python = $python | ConvertFrom-Json
    }
}
Get-ResourceSnapshot | ConvertTo-Json -Depth 6
