# Custom command for the Paseo keep-awake plugin: keeps Windows awake for a while after the plugin releases.
param(
    [int]$WatchPid = 0,
    [switch]$Stdin,   # WSL callers: run until stdin closes, because a Linux pid cannot be watched from here.
    [switch]$Hold,
    [int]$LingerSeconds = 1740   # plus the plugin's own 60 s release delay = 30 minutes
)

$ErrorActionPreference = 'Stop'
$beat = Join-Path $PSScriptRoot 'keep-awake-linger.heartbeat'
$name = 'Local\PaseoKeepAwakeLinger'
$sig = '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint esFlags);'
$power = Add-Type -MemberDefinition $sig -Name Linger -Namespace Paseo -PassThru
# ES_CONTINUOUS | ES_SYSTEM_REQUIRED; Windows drops the request when this process exits.
$null = $power::SetThreadExecutionState([uint32]2147483649)

if ($Hold) {
    $created = $false
    $mutex = New-Object Threading.Mutex($true, $name, [ref]$created)
    if (-not $created) { exit 0 }
    while ((Test-Path $beat) -and ([DateTime]::UtcNow - (Get-Item $beat).LastWriteTimeUtc).TotalSeconds -lt $LingerSeconds) {
        Start-Sleep -Seconds 5
    }
    exit 0
}

# The holder must be a separate process: the plugin kills this one on release.
function Update-Hold {
    try { [IO.File]::WriteAllText($beat, [DateTime]::UtcNow.ToString('o')) } catch {}
    $existing = $null
    if ([Threading.Mutex]::TryOpenExisting($name, [ref]$existing)) { $existing.Dispose(); return }
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Hold -LingerSeconds $LingerSeconds"
}

if ($Stdin) {
    $read = [Console]::OpenStandardInput().ReadAsync((New-Object byte[] 1), 0, 1)
    do { Update-Hold } while (-not $read.Wait(5000))
} else {
    while (Get-Process -Id $WatchPid -ErrorAction SilentlyContinue) {
        Update-Hold
        Start-Sleep -Seconds 5
    }
}
