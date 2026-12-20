# Paseo, SSH & Multi-Host Sync

Detailed reference for how this repository installs and runs [Paseo](https://github.com/getpaseo/paseo), manages shared SSH host keys and WSL SSH, registers remote hosts, syncs managed devices, and blocks private leaks on push.

## Paseo Installation & Daemons

All platforms track official `getpaseo/paseo` on the `nightly` channel.

### Windows

- **App updates** (`home/.chezmoiscripts/run_after_89-install-paseo.py`): installs the latest official Paseo release when Paseo is missing, points at a fork, or is older than the latest release on the channel in `%APPDATA%\Paseo\desktop-settings.json` (`nightly` picks the highest-version `v*-nightly.*` prerelease from `releases`; `stable` reads `releases/latest`). Newer official builds (including a newer stable while configured for `nightly`) are left alone.
  - A running Paseo is only stopped automatically during a remote sync (`CHEZMOI_SYNC_REMOTE=1`, set by `scripts/sync-hosts.py`), which stops running agents, updates the app, and starts it again. On the local machine, apply asks you to quit Paseo first.
  - `~/.local/bin/paseo.cmd` exposes the app's bundled CLI on `PATH`.
- **Logon & Restart** (`home/.chezmoiscripts/run_after_90-keep-paseo-daemon.py`):
  - Adds Paseo to `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` so the daemon is reachable after logon.
  - Reminds you to enable **Settings > Daemon > Keep daemon running after quit** in the app. Desktop stays the daemon manager so app updates also replace the daemon (a daemon started via `paseo daemon start` stays on the old version).
  - Registers the `PaseoRestart` interactive scheduled task, which runs `~/.config/powershell/restart-paseo.ps1` (stops the daemon and Paseo processes in the desktop session, then starts `Paseo.exe`).
  - Use the PowerShell helper `Restart-Paseo` (from `home/dot_config/powershell/shared-profile.ps1`) locally or over SSH so the restarted daemon runs in the desktop session and can access Windows Credential Manager.

### Linux (`dev` and `desktop` roles)

- **Daemon & CLI** (`home/.chezmoiscripts/run_onchange_after_25-paseo-daemon.py.tmpl`):
  - Installs `@getpaseo/cli@nightly` into `~/.local/share/paseo/npm` when missing or not an official `-nightly.` build (including replacing old `-matchy.` fork builds), using `--allow-scripts=esbuild,node-pty,msgpackr-extract`.
  - Subsequent upgrades in the same prefix are manual (the retired fork's "Update all hosts" is no longer used).
  - Manages `~/.config/systemd/user/paseo.service` (with explicit `PNPM_HOME` and `PATH` including `~/.local/share/mise/shims`, `~/.local/share/pnpm/bin`, and `~/.local/bin`) and restarts it after an install or unit change (stopping active agents). After confirming the running version, it removes legacy `cli-*` and `node-*` directories.
  - Checks systemd lingering and enables it without prompting if possible; otherwise prints `sudo loginctl enable-linger "$USER"`.
  - WSL daemons listen on a separate loopback port from Windows (configured in `home/.chezmoitemplates/paseo-config.json`) because WSL mirrored networking shares Windows loopback.

### macOS (`dev` and `desktop` roles)

- **`desktop` role**: `~/Applications/Paseo.app` is the single daemon manager (so there is no separate npm CLI or LaunchAgent competing for port 6767). `~/.local/bin/paseo` forwards to the app's bundled CLI (`Paseo.app/Contents/Resources/bin/paseo`), and `~/Library/Application Support/Paseo/desktop-settings.json` sets `releaseChannel: "nightly"` and `keepRunningAfterQuit: true`.
- **`dev` role** (headless): uses the same `run_onchange_after_25-paseo-daemon.py.tmpl` script and npm prefix, running `~/Library/LaunchAgents/sh.paseo.daemon.plist` via `launchctl` (reloaded on install or plist change; logs go to `~/.paseo/service.log`). A LaunchAgent only runs inside a logged-in GUI session, so a Mac reachable after reboot needs automatic or manual GUI login.

## Paseo Config, Plugins & Keep-Awake

- **Config merge** (`home/private_dot_paseo/modify_private_config.json`): merges `home/.chezmoitemplates/paseo-config.json` over `~/.paseo/config.json` while preserving existing providers and runtime state such as installed plugins (device-specific or retired providers are kept until removed manually). On Windows with the [Dev Drive](platform-and-appearance.md#shell-tmux--userscripts), it sets `worktrees.root` to `V:\paseo-worktrees`.
  - Per-machine `data.paseo.tailscaleIp` in `~/.config/chezmoi/chezmoi.toml` is preserved across `chezmoi init` and added to `daemon.listen`.
- **Plugins** (`home/.chezmoiscripts/run_after_95-install-paseo-plugins.py.tmpl`): installs missing plugins from the Paseo registry and leaves installed ones to `paseo plugin update`:
  - **Every machine**: `zerosub` (`git:matchy233/zerosub`), `token-tally` (`matchy233/token-tally`), `pr-title` (`~/.paseo/local-plugins/pr-title`), `turn-speed` (`drenalol/turn-speed`).
  - **`desktop` role**: `paseo-better-alerts` (`matchy233/better-alerts`).
  - **By hand on one always-on host**: `t3-themes` (`matchy233/t3-themes`). It has only a client part, and every connected window loads that part from each host that has it, so one host serves all windows and more hosts only add copies.
  - **When `keepAwakeLinger` is enabled (Windows/WSL)**: `keep-awake` (`hichamboushaba/keep-awake`).
  - Any enabled plugin not in this list is reported on every apply until added or disabled.
- **Desktop plugin settings** (`desktop` role): plain files under `~/.paseo/plugin-settings/<plugin-id>/`. After changing settings in the app, capture them with `chezmoi re-add <file>`, commit, push, and sync. Run `paseo plugin reload <id>` if a running plugin should pick up updated files immediately. Always check new settings files for local paths or project names before committing.
- **Keep-awake linger (Windows & WSL, off by default)**: Windows does not count remote chat as interactive use. Enabling `keepAwakeLinger` during `chezmoi init` (on both Windows and its WSL side) sets the `keep-awake` plugin's `customCommand` (`home/private_dot_paseo/plugin-settings/keep-awake/modify_keep-awake.json`) to hold Windows awake for 30 minutes after the last agent turn (`keep-awake-linger.ps1` on Windows, called through `keep-awake-windows.py` on WSL). Only `customCommand` is managed so the mode picked in the app survives apply. Turning the plugin off can still leave the machine held for up to 30 minutes.

## Encrypted Host List & Host Registration

On every apply, `home/.chezmoiscripts/run_after_93-register-paseo-hosts.py` registers or renames remote Paseo hosts from `home/.encrypted/paseo-hosts.json.age`:

```sh
chezmoi edit-encrypted "$(chezmoi source-path)/.encrypted/paseo-hosts.json.age"
```

Fields per `paseoHosts` entry:

- `label`: registration name. `formerLabels` lists old names to rename in place instead of duplicating.
- `connection`: Paseo SSH connection string using aliases from `~/.ssh/config` (WSL aliases use `<hostname>-wsl-<distro>`).
- `tailnet`, `machine`, `os`: for tailnet devices. A tailnet device registers the other tailnet entries and never itself; `machine` is lowercase hostname, and `os` distinguishes Windows from WSL. Non-tailnet entries are registered everywhere.
- `chezmoi`: marks hosts that `scripts/sync-hosts.py` syncs (requires `machine` and `os`).
- Top-level `privateNames`: extra names `.githooks/pre-push` must keep out of commits.

## SSH Host Keys (`~/.ssh/known_hosts.fleet`)

- `~/.ssh/known_hosts.fleet` stores the `ed25519` host keys of managed devices so a new machine trusts the others without a host-key prompt. It is stored age-encrypted (`home/private_dot_ssh/encrypted_private_known_hosts.fleet.age`) because it names the devices.
- The encrypted `~/.ssh/config` reads `~/.ssh/known_hosts.fleet` alongside `~/.ssh/known_hosts`, which stays unmanaged so `ssh` can write to it freely.
- After adding or reinstalling a device, copy its key directly from the host's own `ssh_host_ed25519_key.pub` (under `/etc/ssh` on Unix or `%ProgramData%\ssh` on Windows) rather than `ssh-keyscan`, and edit the encrypted file:

  ```sh
  chezmoi edit-encrypted "$(chezmoi source-path ~/.ssh/known_hosts.fleet)"
  ```

  Each entry uses the `HostName` from SSH config, formatted as `[host]:<port>` when using a non-default SSH port.

## WSL SSH Setup (Windows)

`home/.chezmoiscripts/run_after_92-sshable-wsl-setup.py` makes each installed WSL distro (excluding `docker-desktop*`) reachable over SSH:

- Enables `[boot] systemd=true` in `/etc/wsl.conf` (prints `wsl --terminate <distro>` if newly enabled).
- Assigns each distro a persistent port (saved in `~/.local/state/chezmoi/wsl-ssh-ports.json`), configures `sshd` (via `ssh.socket` drop-in or `sshd_config.d`) to listen on loopback and the Tailscale IPv4 address if present, and installs `~/.ssh/id_ed25519.pub`.
- Writes local loopback aliases (`<hostname>-wsl-<distro>`) to `~/.ssh/config.wsl`, which the encrypted `~/.ssh/config` includes first so local Windows connections use loopback while remote machines use Tailscale.

## Multi-Host Sync (`scripts/sync-hosts.py`)

`python scripts/sync-hosts.py` pulls and runs `chezmoi apply --no-tty --keep-going` in parallel across every host with `chezmoi: true` in the encrypted host list:

- **Input closed**: locally edited files cannot hang waiting for prompts; chezmoi skips them, keeps local edits, applies everything else, and `sync-hosts.py` prints `local edits kept, not applied: ...`.
- **Linux / macOS**: runs inside `zsh -ilc` so `mise`, Node, and npm are on `PATH`.
- **Remote Windows**: runs via a temporary interactive scheduled task (`chezmoi-sync-hosts`) in the logged-in desktop session because scoop/uv junctions and symlinks do not resolve cleanly over SSH.
- **Remote Paseo updates**: remote hosts receive `CHEZMOI_SYNC_REMOTE=1` so outdated running Paseo instances can be stopped and updated; the machine invoking `sync-hosts.py` never receives it.

## GitHub Fork Sync (`scripts/sync-forks.py` & `.github/workflows/sync-forks.yml`)

`.github/workflows/sync-forks.yml` runs `python3 scripts/sync-forks.py` every 6 hours (and on manual `workflow_dispatch`, with optional `dry_run` and `exclude` inputs):

- **Dynamic discovery**: queries all non-archived, non-disabled forks owned by the repository owner via GraphQL so newly forked repositories are included automatically without adding workflow files to individual forks.
- **Strict fast-forward only**: checks each fork against its upstream default branch name (`compare` API) and calls GitHub's `POST /repos/{owner}/{repo}/merge-upstream` only when the fork branch is strictly behind upstream (`behind_by == 0`). Forks that are ahead, diverged, missing the upstream default branch, or hit a conflict are skipped and listed in the GitHub Actions job summary without failing the run.
- **Required secret**: add a repository Actions secret named `FORK_SYNC_CLASSIC_TOKEN` (a Classic PAT with `repo` and `workflow` scopes; preferred because Fine-grained PATs can be blocked by upstream organizations' token lifetime or access policies even on public repos). `FORK_SYNC_TOKEN` is also accepted as a fallback.
- **Optional exclusions**: set a repository Actions variable `FORK_SYNC_EXCLUDE` (comma-separated repo names, e.g. `repo-a,owner/repo-b`) or pass `--exclude` locally.
- **Local use**: `python scripts/sync-forks.py --dry-run` falls back to `gh auth token` when `FORK_SYNC_TOKEN` / `GH_TOKEN` are unset.

## Publish Check (`.githooks/pre-push`)

Enabled automatically on first apply (and on script changes) by `home/.chezmoiscripts/run_onchange_after_94-enable-git-hooks.py`. Before any push, `.githooks/check_publish.py` scans all unpublished commits (commit messages, file paths, and added lines):

- Blocks any match for device names, hostnames, SSH logins, `privateNames`, or tailnet IPv4 addresses (sources: `home/.encrypted/paseo-hosts.json.age`, `~/.ssh/config*`, and local hostname). Refuses the push if it cannot read those sources.
- Runs `gitleaks detect` over the same commits and refuses the push if a secret is found or `gitleaks` fails/is missing.
- Refuses an encrypted text file that has CRLF line endings in the version being pushed: git cannot normalize text inside age ciphertext.
- In unit tests, use invented names, addresses from the reserved test subnet defined in `.githooks/check_publish.py`, and construct secret-shaped strings at runtime.
