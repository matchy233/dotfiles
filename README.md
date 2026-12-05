# dotfiles

One [chezmoi](https://www.chezmoi.io/) source for ordinary dotfiles and shared
AI agent configuration. The repository manages `~/.agents` directly and links
Claude Code and Codex to the shared files they need.

## What Is Managed

- Shell files: `~/.zshrc` and `~/.dircolors`.
- Optional device-local shell overrides that remain outside Git.
- Shared agent instructions: `~/.agents/AGENTS.md`.
- Shared and custom skills: `~/.agents/skills/`.
- Claude Code settings and links below `~/.claude/`.
- Shared links for the second Claude account folder, `~/.claude.tesla/`, which
  [ZeroSub](https://github.com/kapybara-org/zerosub) uses. Sign in once per
  machine; ZeroSub generates that folder's `settings.json` from `~/.claude/`.
- Codex shared defaults, custom agent profiles, and links below `~/.codex/`.
- Windows PowerShell 5.1 and PowerShell 7 profiles that load shared settings.

Repository files such as this README and the setup scripts live outside the
`home/` source root, so chezmoi does not copy them into `$HOME`.

## New Machine

Install chezmoi, Git, Node.js, and `npx`, then initialize without applying:

```sh
chezmoi init git@github.com:matchy233/dotfiles.git
chezmoi diff
chezmoi apply --dry-run --verbose
```

On Windows, run the repository bootstrap from PowerShell after `chezmoi init`:

```powershell
$sourceDir = chezmoi source-path
& (Join-Path (Split-Path -Parent $sourceDir) "setup.ps1")
```

The script creates and removes a real symbolic link before previewing changes.
If that fails, enable Windows Developer Mode and rerun it. When a legacy
`~/.agents` Git checkout exists, the script shows `git status`, runs `git fsck`,
and asks before renaming it within `$HOME`. It never recursively moves the
checkout. If apply fails after the rename, rerunning the script validates and
reuses the existing backup.

Review the diff before applying. A normal apply also runs the skill installer,
which downloads the versions declared in `~/.agents/skills-lock.json`:

```sh
chezmoi apply
```

To apply files without running the installer:

```sh
chezmoi apply --exclude=scripts
```

## Linux Packages

`home/.chezmoidata/packages.yaml` lists the Ubuntu packages and official
user-level installers for each tier. The server role gets base packages.
The dev and desktop roles also get dev packages and `build-essential`.

During `chezmoi apply`, an interactive terminal can prompt for sudo to install
missing apt packages. With no terminal, apply prints the exact
`sudo apt-get install -y …` command. The user-level installers run only for
missing tools. `fd` and `bat` use links in `~/.local/bin` to Ubuntu's
`fdfind` and `batcat`.

Use `sudo apt update` and `sudo apt upgrade` for Ubuntu packages. Update
user-installed tools through their upstream releases. mise installs the tools
listed in `dot_config/mise/config.toml.tmpl`; update them with `mise up`:
`op` (1Password CLI) on macOS and native Linux, `codex` on macOS and Linux dev
and desktop machines, and `delta`, `gitleaks`, `lazygit`, `pnpm`, `starship`,
`pixi` and `typst` on Linux. Windows takes all of them from scoop. On WSL, the
shell uses Windows's `op.exe` for 1Password.

## Git Identity and Signing

`~/.config/git/config` sets the user name, email and signing key on every
machine that has the age key. They are stored in
`home/.encrypted/git-identity.json.age` (fields `name`, `email`, `signingkey`);
edit it with:

```sh
chezmoi edit-encrypted "$(chezmoi source-path)/.encrypted/git-identity.json.age"
```

`commit.gpgsign` is turned on only where the secret key is already imported. On
a new machine, import the private key from 1Password into `gpg`, then run
`chezmoi apply` again. On Windows the config also points Git at scoop's `gpg`.
macOS gets `pinentry-mac` and a managed `~/.gnupg/gpg-agent.conf`, so commits
made without a terminal can still ask for the passphrase; run
`gpgconf --kill gpg-agent` if an agent was already running.
Values in `~/.gitconfig` override these.

## Local Shell Overrides

Chezmoi replaces the synchronized shell entrypoints on apply. Put settings
that belong only to one device in files that are not managed by chezmoi:

```text
~/.zshrc.local
~/.config/powershell/local-profile.ps1
```

The managed entrypoints load these files last, so local aliases, environment
variables, and functions can override shared defaults. Before the first apply
on an existing device, move device-only settings out of `.zshrc` or a
PowerShell profile and into the corresponding local file.

Google Cloud settings are device-local. Configure them in
`~/.config/powershell/local-profile.ps1`, for example:

```powershell
$env:GOOGLE_APPLICATION_CREDENTIALS = `
    "$HOME\.config\google-cloud\vertexai-service-account.json"
$env:GOOGLE_CLOUD_PROJECT = "<your-google-cloud-project-id>"
```

On Windows, both profile entrypoints load the same managed fragment:

```text
~/.config/powershell/shared-profile.ps1
```

`Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1` targets Windows
PowerShell 5.1. `Documents/PowerShell/Microsoft.PowerShell_profile.ps1` targets
PowerShell 7.

## Fonts, Bell Sound, and Windows Terminal

Fonts install on Windows and macOS desktops (role `desktop`); WSL reads them
from Windows. The bell sound and Terminal settings are Windows only.

- `home/.chezmoidata/fonts.yaml` lists the fonts these machines have, with a
  pinned URL and SHA-256 for each download. When the list changes,
  `run_onchange_after_30-install-fonts.py` installs the missing files for the
  current user. It never replaces an installed font.
- The Xiaolai Mono Nerd Font is not published upstream, so it is an asset of
  this repository's `fonts-xiaolai-nerd-3.126` release.
- The bell sound is `~/.local/share/sounds/Iota +4.5 dB.wav`, stored
  age-encrypted because the repository is public. Without the age key, Windows
  Terminal keeps the machine's own bell.
  macOS desktops get the file too, for the Paseo alert sounds.
- `run_after_windows-terminal-settings.py.tmpl` sets the color scheme, font,
  opacity, bell, and Shift+Enter on every apply, and removes per-profile
  overrides of those values. Ubuntu WSL profiles keep the `Ubuntu` scheme
  unless they name another one. Change shared values in the script; changes made
  in the Terminal UI are overwritten. To preview from the repository root:

  ```powershell
  Get-Content -Raw home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl |
      chezmoi execute-template | python - --diff
  ```

- Terminal follows the Windows mode on its own: the script sets `"theme":
  "system"` (tab bar and frame) and writes each `colorScheme` as a
  `{"light", "dark"}` pair, so switching Windows between light and dark
  switches the colors at once, without an apply. The pairs come from
  `home/.chezmoidata/terminal.json`: `terminalSchemes.defaults` for every
  profile, and `terminalSchemes.profiles.<profile name>` for one profile (a mode
  it leaves out uses the default, or `Ubuntu` for an Ubuntu WSL profile). An
  entry with only a `name` is a scheme built into Windows Terminal. A custom
  scheme, including one another app installs as a Terminal fragment (Termius),
  is stored with its colors in every entry and written into `settings.json`, so
  machines without that app have it too.

  Terminal's Settings UI shows one scheme per profile and saves it as a plain
  name, replacing the pair until the next apply; `Save-TerminalScheme` stores
  that pick for the mode you name.

  To change a scheme, pick it in Windows Terminal (Settings > Defaults >
  Appearance, or a profile's Appearance), then run:

  ```powershell
  Save-TerminalScheme light                          # or dark
  Save-TerminalScheme dark -ProfileName PowerShell   # one profile only
  ```

  It saves the pick to `terminal.json`, commits only that file on `main`,
  pushes, and runs `scripts/sync-hosts.py`. `-NoPush` stops after the commit.

## Windows Appearance

On every apply, `run_after_windows-appearance.py.tmpl` sets light or dark mode
(`themeMode` in `.chezmoidata/appearance.yaml`), transparency, the accent color `#A67DF2`, and shows the accent on title bars but not on Start
or the taskbar. Wallpaper, cursors, and sounds stay per machine. Changes to the
managed values made in Settings are overwritten.

To switch the mode on every machine, change `themeMode` to `dark` or `light`
and apply. To try it on one machine without editing anything:

```powershell
chezmoi apply --override-data '{"themeMode":"dark"}'
```

Windows derives several shades from an accent color. To change it, choose the new
color in Settings, then copy the values listed by `--diff` into the script:

```powershell
python home/.chezmoiscripts/run_after_windows-appearance.py --diff
```

## macOS Appearance

On every apply, `run_after_macos-appearance.py.tmpl` sets light or dark mode from
the same `themeMode` and turns off automatic switching. The first switch asks to
let your terminal control System Events (System Settings > Privacy & Security >
Automation). An apply that cannot get that permission, such as over SSH, says so
and carries on. To preview the changes:

```sh
chezmoi execute-template -f home/.chezmoiscripts/run_after_macos-appearance.py.tmpl |
    python3 - --diff
```

## macOS Screenshots

On every apply, `run_after_macos-screenshots.py` sends screenshots to the
clipboard instead of the Desktop. Screen recordings are still saved as files. To
preview the changes:

```sh
python3 home/.chezmoiscripts/run_after_macos-screenshots.py --diff
```

## Paseo Hosts

The Windows desktop app and the Linux and macOS daemons all use the `matchy233/paseo` fork.

- Windows: `run_after_89-install-paseo.py` installs the fork's latest release
  when Paseo is missing, is the official build, or is an older version. It
  follows the release channel in the app's `desktop-settings.json` (`beta`
  includes pre-releases) and never replaces a newer fork version. A
  running Paseo is only killed for that on hosts that `scripts/sync-hosts.py`
  syncs remotely (their daemon's agents stop, and Paseo starts again); on the
  machine you run apply or the sync from, it asks you to quit Paseo instead.
  `~/.local/bin/paseo.cmd` puts the app's bundled CLI on PATH.
  `run_after_90-keep-paseo-daemon.py` starts Paseo at logon (the `Paseo` value
  under `HKCU\...\CurrentVersion\Run`) so other hosts can reach its daemon, and
  reminds you to turn on Settings > Daemon > Keep daemon running after quit,
  which keeps the daemon up after you close the window. Desktop stays the
  daemon's manager, so an app update also replaces the daemon; a daemon from
  `paseo daemon start` would stay on the old version.
- Linux (`dev` and `desktop` roles): `run_onchange_after_25-paseo-daemon.py`
  installs the stable fork's `paseo-cli.tgz` into `~/.local/share/paseo/npm`
  when the CLI is missing or reports a version without `-matchy.`. The npm
  flags `--allow-remote=all` and `--allow-scripts=esbuild,node-pty,msgpackr-extract`
  allow the release tarball dependencies and required native build scripts.
  "Update all hosts" upgrades an existing fork installation in the same prefix.
  `~/.config/systemd/user/paseo.service`
  starts the CLI directly and includes `~/.local/share/mise/shims` and `~/.local/bin` on
  PATH so the updater can find npm and agents can find their CLIs. The script
  restarts the daemon after an install or a unit change (agents running in it
  stop). Once the daemon reports the installed fork version, the script removes
  old hand-installed `cli-*` and `node-*` directories. WSL daemons
  listen on 6768 because the Windows daemon uses 6767.
  Before starting the service, the script checks systemd lingering and tries
  to enable it without prompting so the daemon keeps running after logout.
  If authorization is required, the script still starts the service and
  prints the one-time `sudo loginctl enable-linger "$USER"` command.
- macOS (`dev` and `desktop` roles): the same script installs the same CLI and
  loads `~/Library/LaunchAgents/sh.paseo.daemon.plist`, reloading it after an
  install or a plist change (agents running in the daemon stop). A LaunchAgent
  runs only while the user is logged in to the GUI, so a Mac that should be
  reachable after a reboot needs automatic login or a manual login. Logs go to
  `~/.paseo/service.log`.
- Plugins: `run_after_95-install-paseo-plugins.py.tmpl` installs missing plugins from
  the Paseo registry and leaves installed ones to `paseo plugin update`: the
  `matchy233/t3-themes` themes and ZeroSub (account switching) everywhere, plus Chat Polish and Better alerts on
  desktops, and keep-awake where the keep-awake switch below is on. It names every
  enabled plugin that is not in its list, so a plugin
  installed by hand shows up on each apply until it is listed. Paseo records
  installs in `~/.paseo/config.json`, which is a modify template: apply merges
  the keys in `.chezmoitemplates/paseo-config.json` over the live file and keeps
  the rest.
- Keep awake (Windows and WSL, off by default): Windows does not count remote
  chat as use, so it can sleep as soon as the plugin releases. Answer yes to the
  `keepAwakeLinger` prompt of `chezmoi init` on a machine to keep it awake for 30
  minutes after the last agent turn. Turn it on for both Windows and its WSL; the
  WSL wrapper runs the script the Windows side writes to `~/.paseo`. Only the
  plugin's `customCommand` is managed, so the mode chosen in the app survives
  apply. Switching the plugin to Off can leave the machine held for up to 30
  minutes.
- Plugin settings (role `desktop`): the files under
  `~/.paseo/plugin-settings/` that chezmoi manages (today Chat Polish's
  `timeline.json`). After changing a setting in the app, capture it with
  `chezmoi re-add <file>`, then commit, push and sync. Until then apply keeps the
  device's edit and reports the file. The first apply on a device replaces the
  settings it already had. A running plugin is not told about a file written by
  apply; `paseo plugin reload <id>` makes it read the file again. Check a new
  settings file for local paths and project names before adding it: this
  repository is public.

On Linux outside WSL, chezmoi prepends a managed mise shims block to `~/.profile` and
`~/.bashrc` and preserves the rest of each file. The block runs before Ubuntu's
non-interactive Bash return, so SSH commands also find Node and npm.
`~/.zshenv` sets the same PATH entries for zsh (and zerobrew/Homebrew + mise shims
on macOS), and `~/.config/environment.d/zz-mise.conf` makes them available to user
services.
Use a new SSH session for the shell changes and run `systemctl --user daemon-reload`
to refresh a running user manager. Paseo keeps its own explicit PATH so the
unit can start even before the manager has loaded the environment drop-in.

On every apply, `run_after_93-register-paseo-hosts.py` registers the remote hosts
listed in `home/.encrypted/paseo-hosts.json.age`. The list is encrypted because
this repository is public. Edit it with:

```sh
chezmoi edit-encrypted "$(chezmoi source-path)/.encrypted/paseo-hosts.json.age"
```

Each `paseoHosts` entry has:

- `label`: the registration name. `formerLabels` lists old names whose
  registration is renamed instead of duplicated.
- `connection`: the Paseo SSH connection string, using aliases from
  `~/.ssh/config`. A WSL alias is `<hostname>-wsl-<distro>`.
- `tailnet`, `machine`, `os`: only for devices inside the tailnet. Such a device
  registers the other tailnet entries and never itself; `machine` is its lowercase
  hostname, and `os` tells Windows from WSL. Entries without `tailnet` are
  registered everywhere.
- `chezmoi`: marks a device that `scripts/sync-hosts.py` pulls and applies. It
  needs `machine` and `os`, and the sync connects with `connection` unless the
  entry is the device running it.

`privateNames` lists further names the pre-push check must keep out of commits.

## SSH Host Keys

`~/.ssh/known_hosts.fleet` holds the ed25519 host keys of your own devices, so a
new device trusts the others without a prompt. The SSH config reads it next to
`~/.ssh/known_hosts`, which stays unmanaged because `ssh` writes to it. The
source is encrypted because it names the devices. After adding or reinstalling a
device, take its key from its own `ssh_host_ed25519_key.pub` (in `/etc/ssh`, or
`C:\ProgramData\ssh` on Windows), not from `ssh-keyscan`, and edit the list with:

```sh
chezmoi edit-encrypted "$(chezmoi source-path ~/.ssh/known_hosts.fleet)"
```

An entry names the `HostName` from the SSH config, as `[host]:port` when the port
is not 22.

## Sync All Devices

`python scripts/sync-hosts.py` pulls and runs a full `chezmoi apply --no-tty
--keep-going` (files, scripts and externals) on every host marked `chezmoi`, in
parallel. chezmoi's input is closed, so a file edited on a device is skipped,
keeps its edits, and is listed in the result (`local edits kept, not applied:
...`) instead of waiting for an answer; resolve it on that device with `chezmoi
diff <file>` and `chezmoi apply --force <file>` or `chezmoi re-add <file>`.
Everything else is still applied. Linux runs through a login `zsh` so
scripts find Node and npm; a remote Windows device runs it as a one-off scheduled
task in its logged-in session, because scripts cannot run over ssh there. Remote
hosts get `CHEZMOI_SYNC_REMOTE=1`, which lets the Paseo script kill and update an
outdated running Paseo there; the device you run the sync from never gets it.

## Publish Check

This repository is public. `.githooks/pre-push` refuses a push whose unpublished
commits add a device name, an ssh login or a tailnet address to a file, a file
name or a commit message. It takes the names from the encrypted Paseo host list
(including `privateNames`), `~/.ssh` and the local hostname, and refuses the push
when it cannot read them. It also runs `gitleaks` over the same commits and
refuses the push when gitleaks finds a secret, is missing, or fails. Every apply
turns it on for the chezmoi clone. In tests, use made-up names and addresses from
`100.64.0.0/24`, and build any secret-shaped string at run time.

## Daily Workflow

Edit source state, inspect the computed destination, then commit:

```sh
chezmoi cd
# edit files below home/
chezmoi diff
chezmoi apply --dry-run --verbose
git status
git add <paths>
git commit
git push
```

If a program changed a managed destination and that live version should win,
inspect it and capture only that target:

```sh
chezmoi diff ~/.zshrc
chezmoi re-add ~/.zshrc
```

On another device, pull without applying first:

```sh
chezmoi update --apply=false
chezmoi diff
chezmoi apply --dry-run --verbose
chezmoi apply
```

## Auto-compaction

`autoCompact.tokens` in `home/.chezmoidata/agents.yaml` is the context size at
which every agent compacts:

- Claude Code: `autoCompactWindow`, set 33000 above the threshold.
- Codex: `model_auto_compact_token_limit` in `~/.codex/config.toml`.
- Antigravity CLI: `AGY_CLI_AUTO_COMPACT_OVERRIDE`, set in zsh, as a Windows user
  variable and in Paseo's provider environment.
- pi: a per-model `reserveTokens` override in `~/.pi/agent/settings.json`, built
  from the model list pi downloads. Run `chezmoi apply` again after pi adds
  models.

Running agents and the Paseo daemon pick up a change when they restart.

## Claude Code Settings

`~/.agents/claude/settings.json` (linked from `~/.claude/`)
is a modify template: apply writes `home/.chezmoitemplates/claude-settings.json`
and keeps only the device's own `model`, so each machine picks its default model
with `/model` and no sync overwrites it. Every other key is reset to the shared
file. `chezmoi re-add` cannot capture a modify template: to change a shared
setting, edit `home/.chezmoitemplates/claude-settings.json`.

## Antigravity CLI Settings

`~/.gemini/antigravity-cli/settings.json` is a modify template: apply merges the
shared keys in `home/.chezmoitemplates/agy-settings.json` (such as `colorScheme`)
over the live file and preserves per-device keys like `model` and
`trustedWorkspaces`. `chezmoi re-add` cannot capture a modify template: to
change a shared setting, edit `home/.chezmoitemplates/agy-settings.json`.

## Codex Configuration

Codex writes project trust into `~/.codex/config.toml`. Chezmoi therefore uses
a `modify_` template instead of replacing the whole file:

- Shared defaults live in `home/dot_agents/codex/config.shared.toml`.
- Device-local `[projects]` entries remain in `~/.codex/config.toml`.
- Shared config is merged over existing shared keys during apply.
- A test rejects any `[projects]` table added to the shared source.

Edit the shared file for settings that should follow every device. Let Codex
manage project trust locally; never copy those absolute paths into Git.

## Skills

Custom skills are ordinary source files under
`home/dot_agents/skills/<name>/`. Third-party skills are declared in
`home/dot_agents/skills-lock.json`.

When the lock changes, `run_onchange_after_90-install-agent-skills.py` runs:

```sh
npx --yes skills experimental_install
```

The script stages the install in a temporary directory, validates that every
declared skill exists, and then replaces only declared skill directories under
`~/.agents/skills`. Undeclared local skills are left in place.

Skills that link into their package's `docs/` tree, such as the pstack skills
from `harness/pstack/claude-code/`, get that tree installed to `~/.agents/docs`
at the commit pinned in the lock. `~/.claude`, `~/.claude.tesla`, and
`~/.gemini/config` link `docs` to it, so a relative link such as
`../../docs/harness/claude-code.md` resolves from every config directory.

To add a third-party skill, update a temporary copy with the CLI and move the
generated project lock back into the source. This keeps the CLI-generated
`computedHash` instead of writing it manually. For example:

```sh
tmpdir="$(mktemp -d)"
cp home/dot_agents/skills-lock.json "$tmpdir/skills-lock.json"
(cd "$tmpdir" && npx --yes skills add matchy233/skills \
  --skill chezmoi --agent codex claude-code --copy -y)
cp "$tmpdir/skills-lock.json" home/dot_agents/skills-lock.json
```

Review the lock diff and run the tests before committing it.

Claude Code only reads skills from `<config dir>/skills`. `~/.claude/skills`
links to `~/.agents/skills` as a whole. Profiles with a custom
`CLAUDE_CONFIG_DIR`, such as the account folder `~/.claude.tesla`, cannot do
that: their own claude.ai sync writes `skills/synced/` there. On every apply,
`run_after_91-link-claude-profile-skills.py` links each shared skill into
those profiles one by one, and removes links to skills that no longer exist.
It never touches `synced/` or real directories. On Windows without Developer
Mode it falls back to directory junctions. Add new profile directories to
`PROFILE_DIRS` in `home/dot_agents/link-profile-skills.py`.

## Userscripts

Tampermonkey scripts live in `userscripts/`, outside the chezmoi source state.
Install one by opening its raw URL in a browser that has Tampermonkey:

- [Accent color for Chrome web apps](https://raw.githubusercontent.com/matchy233/dotfiles/main/userscripts/accent-color-web-apps.user.js)

Tampermonkey updates an installed script through its `@updateURL` only when
`@version` goes up, so raise it with every change.

## Layout

```text
.
|-- .chezmoiroot                  # selects home/ as source state
|-- README.md                     # repository documentation, not a target
|-- setup.sh
|-- setup.ps1
|-- userscripts/                  # Tampermonkey scripts, installed by URL
`-- home/
    |-- dot_agents/               # becomes ~/.agents
    |-- dot_claude/               # shared Claude Code links
    |-- dot_claude.tesla/         # links for the second account
    |-- dot_codex/                # shared Codex links and modify template
    |-- dot_zshrc
    `-- dot_dircolors
```

The `skills` directory is deliberately not `exact_`; installers and local
tools may add entries without chezmoi scheduling their removal.

## Verification

Run the repository checks from the source directory:

```sh
python3 -m unittest discover -s tests -v
git diff --check
chezmoi managed
```

For a real-home change, also review `chezmoi diff` and
`chezmoi apply --dry-run --verbose` before applying.

## Rollback

Revert the relevant source commit, preview the resulting destination diff, and
apply it only after review:

```sh
chezmoi cd
git log --oneline
git revert <commit>
chezmoi diff
chezmoi apply --dry-run --verbose
```

During the initial migration from the archived `matchy233/agents` checkout,
keep a timestamped backup of the old `~/.agents` directory until Codex, Claude
Code, OpenCode, and Pi have all been checked.
