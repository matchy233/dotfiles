[CmdletBinding()]
param()

function Test-CommandAvailable {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name
    )

    return $null -ne (Get-Command $Name -ErrorAction SilentlyContinue)
}

function Test-SymbolicLinkCapability {
    $probeRoot = Join-Path `
        ([System.IO.Path]::GetTempPath()) `
        ("dotfiles-symlink-" + [guid]::NewGuid().ToString("N"))

    try {
        New-Item `
            -ItemType Directory `
            -Path $probeRoot `
            -ErrorAction Stop |
            Out-Null
        $targetPath = Join-Path $probeRoot "target.txt"
        $linkPath = Join-Path $probeRoot "link.txt"
        Set-Content `
            -LiteralPath $targetPath `
            -Value "probe" `
            -NoNewline `
            -ErrorAction Stop
        New-Item `
            -ItemType SymbolicLink `
            -Path $linkPath `
            -Target $targetPath `
            -ErrorAction Stop |
            Out-Null
        return (Test-Path -LiteralPath $linkPath)
    }
    catch {
        return $false
    }
    finally {
        if (Test-Path -LiteralPath $probeRoot) {
            Remove-Item `
                -LiteralPath $probeRoot `
                -Recurse `
                -Force `
                -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-CheckedCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments
    )

    & $Name @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

function Invoke-DotfilesSetup {
    $ErrorActionPreference = "Stop"

    foreach ($command in @("git", "chezmoi", "python")) {
        if (-not (Test-CommandAvailable -Name $command)) {
            throw "Required command is unavailable: $command"
        }
    }

    if (-not (Test-SymbolicLinkCapability)) {
        throw (
            "Windows symbolic-link creation is unavailable. Enable Developer " +
            "Mode in Settings > System > Advanced > For developers, then " +
            "rerun setup.ps1."
        )
    }

    # Before the review: diff has to decrypt, and a dry run does not run scripts.
    Invoke-CheckedCommand -Name "python" -Arguments @(
        (Join-Path $PSScriptRoot "home/.chezmoiscripts/run_before_00-install-age.py")
    )

    Write-Host "Reviewing the current chezmoi changes."
    Invoke-CheckedCommand -Name "chezmoi" -Arguments @("diff")
    Write-Host "Running: chezmoi apply --dry-run --verbose"
    Invoke-CheckedCommand `
        -Name "chezmoi" `
        -Arguments @("apply", "--dry-run", "--verbose")

    Write-Warning (
        "Chezmoi manages both PowerShell profiles and .zshrc. Move any " +
        "device-only settings to ~/.config/powershell/local-profile.ps1 or " +
        "~/.zshrc.local before continuing."
    )
    $answer = Read-Host "Apply these changes? Type APPLY to continue"
    if ($answer -cne "APPLY") {
        Write-Host "Setup cancelled without applying changes."
        return
    }

    Invoke-CheckedCommand -Name "chezmoi" -Arguments @("apply", "--keep-going")

    Write-Host "Chezmoi setup finished. Run 'chezmoi status' to verify it."
}

if ($MyInvocation.InvocationName -ne ".") {
    Invoke-DotfilesSetup
}
