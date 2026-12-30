### ENV VARS ###
$env:AGY_CLI_DISABLE_AUTO_UPDATE = "true"
$env:PYTHONUTF8 = "1"
$env:STARSHIP_CONFIG = "$HOME\.config\starship.toml"
$localAppData = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $HOME 'AppData\Local' }
if (-not $env:PNPM_HOME -or $env:PNPM_HOME -match '(?i)[\\/]scoop[\\/]apps[\\/]pnpm([\\/]|$)') {
    $env:PNPM_HOME = Join-Path $localAppData 'pnpm'
}
$pnpmBin = Join-Path $env:PNPM_HOME 'bin'
if (($env:Path -split ';') -notcontains $pnpmBin) {
    $env:Path += ";$pnpmBin"
}
$miseShims = Join-Path $localAppData 'mise\shims'
if (Test-Path -LiteralPath $miseShims) {
    $pathEntries = @($env:Path -split ';' | Where-Object { $_ -and ($_.TrimEnd('\', '/') -ine $miseShims) })
    $env:Path = (@($miseShims) + $pathEntries) -join ';'
    Remove-Variable pathEntries
}
Remove-Variable localAppData, pnpmBin, miseShims
if (($env:Path -split ';') -notcontains "$HOME\.local\bin") {
    $env:Path += ";$HOME\.local\bin"
}

### GLOBAL SETTINGS ###
# Non-interactive runs (`powershell -c ...`, `-File`, as used by `codex update`)
# must not load PSReadLine: Windows PowerShell's bundled PSReadLine 2.0 defines
# its own System.Runtime.InteropServices.RuntimeInformation without
# OSArchitecture, which shadows the real type and breaks installer scripts.
$commandLineArgs = [Environment]::GetCommandLineArgs()
# Not [Environment]::UserInteractive: it is False in every SSH session, because sshd is a service.
$isInteractiveShell = -not [Console]::IsInputRedirected -and (
    ($commandLineArgs -match '^-noexit$') -or
    -not ($commandLineArgs -match '^-(c|com|command|f|file|e|ec|enc|encodedcommand)$')
)
Remove-Variable commandLineArgs

if ($isInteractiveShell) {
    # Suppress multiline warning
    $ErrorView = 'CategoryView'
}


### CUSTOM FUNCTIONS ###

function Get-CommandPath {
    param (
        [Parameter(Mandatory = $true, Position = 0)]
        [string]$Name,
        [Alias('a')]
        [switch]$All
    )

    $commands = Get-Command -Name $Name -CommandType Application, ExternalScript
    if (-not $All) {
        $commands = $commands | Select-Object -First 1
    }
    $commands.Source
}

function ls_custom {
    # eza on Windows expands no wildcards, and with no path and a non-terminal stdin
    # it lists the names read from stdin instead of the current directory.
    $arguments = @(foreach ($argument in $args) {
        if ($argument -is [string] -and -not $argument.StartsWith('-') -and
            [WildcardPattern]::ContainsWildcardCharacters($argument)) {
            $found = @(Resolve-Path -Path $argument -Relative -ErrorAction SilentlyContinue)
            if ($found) { $found } else { $argument }
        }
        else { $argument }
    })
    if (-not ($arguments | Where-Object { -not "$_".StartsWith('-') })) {
        $arguments += '.'
    }
    eza --group-directories-first @arguments
}

function cd_custom {
    $target = @(if ($args) { $args } else { $HOME })
    try {
        Set-Location @target -ErrorAction Stop
    }
    catch {
        Write-Error $_ -ErrorAction Continue
        return
    }
    if (-not $isInteractiveShell) { return }
    $count = @(Get-ChildItem -Name | Where-Object { -not $_.StartsWith('.') }).Count
    if ($count -le 50) {
        ls
    }
    else {
        "There are $count entries in $((Get-Location).Path)"
    }
}

Function Remove-DupDownloads {
    param (
        [string]$SearchPath = ".",
        [switch]$Recurse = $false
    )

    $FilePattern = '.*\([1-9][0-9]*\).*'
    $GCIParams = @{
        'Path' = $SearchPath
        'File' = $true
    }

    if ($Recurse) {
        $GCIParams.Add('Recurse', $true)
    }

    $RecycleBin = (New-Object -ComObject Shell.Application).Namespace(0xA)

    Get-ChildItem @GCIParams |
    Where-Object { $_.Name -match $FilePattern } |
    ForEach-Object {
        write-output "Moving file to Recycle Bin: $($_.FullName)"
        $RecycleBin.MoveHere($_.FullName)
    }
}

function Save-TerminalScheme {
    param (
        [Parameter(Mandatory)][string]$Mode,
        [string]$ProfileName,
        [switch]$NoPush
    )

    $repo = Split-Path (chezmoi source-path)
    $arguments = @("$repo/scripts/save-terminal-scheme.py", $Mode)
    if ($ProfileName) { $arguments += @('--profile', $ProfileName) }
    if ($NoPush) { $arguments += '--no-push' }
    python @arguments
}

# Over SSH too: the task starts Paseo in the desktop session, where Credential Manager works.
function Restart-Paseo {
    schtasks /run /tn PaseoRestart
}

function touch_custom {
    foreach ($path in $args) {
        if (Test-Path -LiteralPath $path) {
            (Get-Item -LiteralPath $path).LastWriteTime = Get-Date
        }
        else {
            $null = New-Item -ItemType File -Path $path
        }
    }
}

function unzip_custom {
    param (
        [Parameter(Mandatory = $true, Position = 0)]
        [string]$Path,
        [Parameter(Mandatory = $false, Position = 1)]
        [Alias("o")]
        [string]$DestinationPath = "."
    )

    if (-not (Test-Path $Path)) {
        Write-Error "File not found: $Path"
        return
    }

    if (-not (Test-Path $DestinationPath)) {
        New-Item -ItemType Directory -Force -Path $DestinationPath | Out-Null
    }

    Expand-Archive -Path $Path -DestinationPath $DestinationPath -Force
}

function Invoke-Starship-PreCommand {
    $loc = $executionContext.SessionState.Path.CurrentLocation;
    if ($env:TERM_PROGRAM -eq 'WezTerm') {
        if ($loc.Provider.Name -eq 'FileSystem') {
            $uri = [Uri]::new($loc.ProviderPath).AbsoluteUri
            $host.UI.Write("$([char]27)]7;$uri$([char]27)\")
        }
        return
    }

    $prompt = "$([char]27)]9;12$([char]7)"
    if ($loc.Provider.Name -eq "FileSystem") {
        $prompt += "$([char]27)]9;9;`"$($loc.ProviderPath)`"$([char]27)\"
    }
    $host.ui.Write($prompt)
}

# Returns the path of a cached copy of a tool's init script, or nothing when the tool is
# missing or fails. The cache key is the real binary's size and write time, matched exactly:
# scoop shims never change, and scoop keeps the release mtime, which can be older than the cache.
function Get-CachedInit {
    param([string]$Name, [string[]]$Arguments)
    $exe = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $exe) { return }
    $binary = $exe.Source
    $shim = [IO.Path]::ChangeExtension($binary, '.shim')
    if (Test-Path -LiteralPath $shim) {
        $binary = (Get-Content -LiteralPath $shim -TotalCount 1) -replace '^path\s*=\s*"?([^"]*)"?\s*$', '$1'
    }
    $item = Get-Item -LiteralPath $binary -ErrorAction SilentlyContinue
    if (-not $item) { return }
    $key = "# $($item.FullName):$($item.Length):$($item.LastWriteTimeUtc.Ticks)"
    $cache = Join-Path $HOME ".cache\powershell\$Name-init.ps1"
    if ((Get-Content -LiteralPath $cache -TotalCount 1 -ErrorAction SilentlyContinue) -ne $key) {
        $body = & $exe.Source @Arguments | Out-String
        if ($LASTEXITCODE -ne 0) { return }
        $null = New-Item -ItemType Directory -Force (Split-Path $cache)
        Set-Content -LiteralPath $cache -Value "$key`n$body" -Encoding utf8
    }
    $cache
}

if ($isInteractiveShell) {
    $init = Get-CachedInit starship init, powershell, --print-full-init
    if ($init) { . $init }
    # After starship: zoxide wraps the prompt function to record directories.
    $init = Get-CachedInit zoxide init, powershell
    if ($init) { . $init }
    Remove-Variable init
    $themeProfile = Join-Path $HOME ".config\powershell\theme.ps1"
    if (Test-Path -LiteralPath $themeProfile) { . $themeProfile }
    Remove-Variable themeProfile
    $completionsDir = Join-Path $HOME ".local\share\powershell\Completions"
    if (Test-Path -LiteralPath $completionsDir) {
        foreach ($completion in Get-ChildItem -LiteralPath $completionsDir -Filter '*.ps1' -File) {
            . $completion.FullName
        }
        Remove-Variable completion -ErrorAction SilentlyContinue
    }
    Remove-Variable completionsDir
}

# Connectors (Finances, Gmail, Drive) are for Codex desktop, which shares config.toml; keep them out of CLI sessions.
function codex {
    $exe = Get-Command codex -CommandType Application, ExternalScript | Select-Object -First 1
    & $exe.Source -c features.apps=false @args
}

### Alias
set-alias -Name touch -Value touch_custom
set-alias -Name rmdup -Value Remove-DupDownloads -Option AllScope
set-alias -Name cd -Value cd_custom -Option AllScope
if (Get-Command eza -CommandType Application -ErrorAction SilentlyContinue) {
    set-alias -Name ls -Value ls_custom -Option AllScope
}
set-alias -Name which -Value Get-CommandPath
set-alias -Name unzip -Value unzip_custom -Option AllScope
