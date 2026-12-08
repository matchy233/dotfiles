# Packages, Themes, Appearance & Shell

Reference for multi-platform package installation, runtimes, unified color themes, fonts, OS appearance, Git signing, shell setups, and userscripts.

## Packages & Machine Roles

`home/.chezmoidata/packages.yaml` defines packages across three tiers selected by the machine's `role` (prompted on `chezmoi init`):

- `server`: `base` tier only.
- `dev`: `base` + `dev` tiers + coding agent CLIs + Paseo daemon (Linux/macOS).
- `desktop`: same CLI tiers as `dev`, plus desktop fonts, Paseo desktop plugins, alert sounds, and optional Windows GUI apps (`desktop` tier).

`home/.chezmoiscripts/run_onchange_after_20-install-packages.py.tmpl` installs missing packages whenever `packages.yaml` or `role` changes:

- **Windows**: runs `~/.local/bin/install-packages.py` using `scoop` (CLI tools) and `winget` (`Git.Git`, `Microsoft.PowerShell`, `Microsoft.VisualStudio.2022.BuildTools`).
  - GUI apps in the `desktop` tier are never installed during `chezmoi apply` because many open and prompt for login. Install them manually when ready:
    ```powershell
    python ~/.local/bin/install-packages.py --desktop          # add --dry-run to preview
    ```
- **Linux (Ubuntu)**: installs missing `apt` packages (prompts for `sudo` in a TTY, or prints the exact `sudo apt-get install -y ...` command when non-interactive), checks `build-essential` on `dev`/`desktop`, links `fd` -> `fdfind` and `bat` -> `batcat` in `~/.local/bin`, and runs official user-level installers for tools outside apt. Update apt packages with `sudo apt update && sudo apt upgrade`.
- **macOS**: installs formulas with `zerobrew` (`zb`), bootstrapping it in an interactive shell if it is missing, then runs standalone installers (such as `rustup`, and `quarto` through `pixi global`). If any formula is still missing the script exits non-zero, so the next apply retries it.

## Runtimes & Coding Agent CLIs

- **mise** (`home/dot_config/mise/config.toml.tmpl`, installed by `run_onchange_after_22-mise-install.py.tmpl`):
  - `node = "lts"` everywhere.
  - `op` (1Password CLI) on macOS and native Linux (Windows uses scoop; WSL aliases `op` to Windows's `op.exe`).
  - `codex` on macOS and Linux `dev`/`desktop` (Windows uses scoop).
  - `delta`, `gitleaks`, `lazygit`, `pnpm`, `starship` on Linux, plus `pixi` and `typst` on Linux `dev`/`desktop`.
  - Update mise-managed tools with `mise up`.
- **Default Python** (`home/.chezmoiscripts/run_onchange_after_96-install-default-python.py.tmpl`): runs `uv python install <version> --default` (version from `python.version` in `packages.yaml`, currently `3.14`) so `python`/`python3` in `~/.local/bin` resolve to a uv-managed CPython.
- **Coding Agent CLIs** (`home/.chezmoiscripts/run_onchange_after_24-install-agent-clis.py.tmpl`): on `dev`/`desktop`, installs missing `claude`, `pi`, and `agy` via their official installers (never runs login).

## Unified Color Theme

`home/.chezmoidata/appearance.yaml` sets `themeMode` (`light` or `dark`, overridable per machine in `~/.config/chezmoi/chezmoi.toml` under `[data]`). `home/.chezmoidata/themes.yaml` defines matching light and dark palettes aligned with `home/.chezmoidata/terminal.json`, rendered automatically into:

- Git `delta` (`dot_config/git/config.tmpl`)
- `lazygit` (`dot_config/lazygit/config.yml.tmpl` and `AppData/Local/lazygit/config.yml.tmpl`)
- `fzf`, `zsh` / `fast-syntax-highlighting` (`dot_config/zsh/theme.zsh.tmpl`, `dot_config/fsh/overlay.ini.tmpl`)
- PowerShell `PSReadLine` (`dot_config/powershell/theme.ps1.tmpl`)
- `tmux` (`dot_config/tmux/tmux.conf.tmpl`)
- Claude Code (`dot_agents/claude/themes/chezmoi.json.tmpl`), Codex (`dot_codex/themes/chezmoi.tmTheme.tmpl`), and pi (`private_dot_pi/private_agent/themes/chezmoi.json.tmpl`)

## Fonts, Bell Sound & Terminals

- **Fonts** (`home/.chezmoidata/fonts.yaml` + `run_onchange_after_30-install-fonts.py.tmpl` -> `~/.local/bin/install-fonts.py`):
  - Installs missing user fonts (pinned URL + SHA-256) on Windows and macOS `desktop` machines; never overwrites installed fonts.
  - Xiaolai Mono Nerd Font is hosted as an asset on this repository's `fonts-xiaolai-nerd-3.126` release.
  - On WSL, `home/dot_config/fontconfig/fonts.conf.tmpl` exposes Windows system/user font folders and `home/run_onchange_after_wsl-font-cache.sh.tmpl` refreshes `fc-cache -f`.
- **Bell / Alert sound**: `~/.local/share/sounds/Iota +4.5 dB.wav` is stored age-encrypted and deployed to Windows and macOS `desktop` machines (used by Windows Terminal, Ghostty, and Paseo alerts). Without `~/age-key.txt`, Windows Terminal and Ghostty keep their existing bell.
- **Ghostty (macOS `desktop`)** (`home/dot_config/ghostty/config.tmpl`, `home/.chezmoitemplates/ghostty-theme`):
  - Renders `~/.config/ghostty/themes/chezmoi-light` and `chezmoi-dark` from `home/.chezmoidata/terminal.json` (`defaults.light` / `defaults.dark`) and tracks macOS appearance automatically (`theme = light:chezmoi-light,dark:chezmoi-dark`).
  - Matches Windows Terminal's `Xiaolai Mono Nerd Font`, `0.70` opacity (`macos-glass-regular` blur on macOS 26+), `copy-on-select = clipboard`, bell audio, `Shift+Enter` newline binding, `Alt+Shift+Z` split zoom, and global `Ctrl+`` ` `` Quick Terminal toggle.
- **Windows Terminal** (`home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl`):
  - Enforces `"theme": "system"`, `{"light", "dark"}` scheme pairs from `home/.chezmoidata/terminal.json`, `Xiaolai Mono Nerd Font`, opacity/acrylic, bell sound, `copyOnSelect` (plain text), `Shift+Enter` newline binding for coding agents, `Alt+Shift+Z` pane zoom, and `Ctrl+`` ` `` global Quake summon; drops conflicting per-profile overrides.
  - Ubuntu WSL profiles default to the `Ubuntu` scheme unless overridden in `terminal.json`. Custom schemes (such as `Romania Day` and `Diwali`) carry their full color definitions in `terminal.json` so every machine gets them.
  - Preview changes:
    ```powershell
    Get-Content -Raw home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl |
        chezmoi execute-template | python - --diff
    ```
  - Capture a scheme picked in the Terminal UI with `Save-TerminalScheme <light|dark> [-ProfileName <name>] [-NoPush]` (runs `scripts/save-terminal-scheme.py`).

## OS Appearance, macOS Screenshots & Windows Cursors

- **Windows appearance** (`home/.chezmoiscripts/run_after_windows-appearance.py.tmpl`):
  - Applies `themeMode`, transparency, accent color `#A67DF2` (title bars/borders on, Start/taskbar off), and disables wallpaper auto-colorization. Wallpaper and system sounds stay per machine.
  - Preview or inspect derived registry values after picking a new accent color in Settings:
    ```powershell
    Get-Content -Raw home/.chezmoiscripts/run_after_windows-appearance.py.tmpl |
        chezmoi execute-template | python - --diff
    ```
- **Windows cursors** (`home/.chezmoiscripts/run_after_windows-cursors.py`):
  - Applies the encrypted `Seal Cursor Pack` (`~/.local/share/cursors/seal/`). On primary displays larger than 24 inches diagonal, automatically generates 2x upscaled `.ani` files (`Seal Cursor Pack 64`) and raises cursor size accordingly. Preview with `python home/.chezmoiscripts/run_after_windows-cursors.py --diff`.
- **macOS appearance** (`home/.chezmoiscripts/run_after_macos-appearance.py.tmpl`):
  - Applies `themeMode` and turns off automatic light/dark switching. Requires Automation permission for System Events on first switch; non-interactive/SSH runs warn and continue.
  - Preview:
    ```sh
    chezmoi execute-template -f home/.chezmoiscripts/run_after_macos-appearance.py.tmpl |
        python3 - --diff
    ```
- **macOS screenshots** (`home/.chezmoiscripts/run_after_macos-screenshots.py`):
  - Sets `com.apple.screencapture` (`target` and `target-screenshot`) to `clipboard` on every apply so screenshots go to the clipboard instead of Desktop; screen recordings still save as files.
  - Preview:
    ```sh
    python3 home/.chezmoiscripts/run_after_macos-screenshots.py --diff
    ```

## Git Identity, Signing & Defaults

- `home/dot_config/git/config.tmpl` writes `~/.config/git/config` with `core.autocrlf = input`, `pull.rebase = true`, `merge.conflictStyle = zdiff3`, `core.symlinks = true` on Windows, and `delta` as pager when installed.
- Identity (`name`, `email`, `signingkey`) is decrypted from `home/.encrypted/git-identity.json.age` when `~/age-key.txt` exists.
- `commit.gpgsign = true` is enabled only when the matching private key is already imported in `gpg`. Windows points Git at scoop's `gpg.exe`; macOS installs `pinentry-mac` and manages `~/.gnupg/gpg-agent.conf` (run `gpgconf --kill gpg-agent` if an older agent is running).
- Values in `~/.gitconfig` override `~/.config/git/config`.

## Shell, tmux & Userscripts

- **zsh (Linux / macOS / WSL)**: manages `~/.zshrc`, `~/.zshenv`, `~/.dircolors`, `~/.config/starship.toml`, `~/.zshrc.wsl` (WSL `op.exe` and Windows scoop shims), and `~/.zprofile` (macOS PATH ordering so `~/.local/bin` stays ahead of system paths). `~/.zshenv` exports `PNPM_HOME` (`~/Library/pnpm` on macOS, `${XDG_DATA_HOME:-~/.local/share}/pnpm` on Linux) and adds `$PNPM_HOME/bin` to `PATH` after `mise` shims and zerobrew. Uses `zinit`, `starship`, and `zoxide`.
- **Non-interactive PATH on native Linux**: `modify_dot_profile` and `modify_dot_bashrc` prepend a managed `mise` and `pnpm` block before Ubuntu Bash's non-interactive return so SSH commands find Node, npm, and pnpm global CLIs; `~/.config/environment.d/zz-mise.conf` exposes `PNPM_HOME` and both `bin` directories to systemd user services (`systemctl --user daemon-reload` to refresh).
- **PowerShell & Windows pnpm**: both PowerShell 5.1 (`Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1`) and PowerShell 7 (`Documents/PowerShell/Microsoft.PowerShell_profile.ps1`) load `~/.config/powershell/shared-profile.ps1` and then `~/.config/powershell/local-profile.ps1`. Shared profile provides cached `starship`/`zoxide` init, `eza`-backed `ls`, `Save-TerminalScheme`, `Restart-Paseo`, `codex` wrapper, and `PNPM_HOME` (`%LOCALAPPDATA%\pnpm`) + `%LOCALAPPDATA%\pnpm\bin` on `Path`. `home/.chezmoiscripts/run_after_windows-pnpm-env.py` persists the same user `PNPM_HOME`/`Path` in `HKCU\Environment` and clears scoop junction overrides from `%LOCALAPPDATA%\pnpm\config\config.yaml`.
- **SSH into Windows**: `home/.chezmoiscripts/run_after_windows-ssh-shell.py` sets the OpenSSH `DefaultShell` to PowerShell 7, so SSH sessions load `$PROFILE` (asks for admin once when the apply is not elevated). It does not install or configure `sshd`.
- **Dev Drive (Windows)**: `home/.chezmoiscripts/run_after_windows-dev-drive.py` creates a Dev Drive at `V:`: ReFS on a growing VHDX at `%SystemDrive%\DevDrive\DevDrive.vhdx`, sized to 256 GB or half the free space, whichever is smaller. It registers a `Mount Dev Drive` startup task, because Windows does not reattach a VHDX after a reboot. The same step turns Defender performance mode on, and every apply sets the user `npm_config_cache` to `V:\caches\npm`. It asks for admin only while the drive is missing, and skips machines where `V:` is another volume or the system drive has under 100 GB free. The admin step logs to `%TEMP%\dev-drive-setup.log`. On the apply after the drive exists, the [Paseo config merge](paseo-and-sync.md) points worktrees at `V:\paseo-worktrees`. Restart the daemon so it picks up the new root and npm cache.
- **tmux (Linux / macOS / WSL)**: `~/.config/tmux/tmux.conf` (prefix stays `C-b`, OSC 52 clipboard, `|`/`-` splits, `g` lazygit popup) with `tmux-resurrect` and `tmux-continuum` managed via `.chezmoiexternal.toml.tmpl`.
- **Userscripts**: Tampermonkey scripts live under `userscripts/` (outside `home/`). Install by opening the raw URL in a browser with Tampermonkey, and bump `@version` on every change so `@updateURL` triggers updates:
  - [Accent color for Chrome web apps](https://raw.githubusercontent.com/matchy233/dotfiles/main/userscripts/accent-color-web-apps.user.js)
