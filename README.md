# dotfiles

Chezmoi repository (`home/` is the source root via `.chezmoiroot`).

## Directory Index

- `home/.chezmoi.toml.tmpl` — init prompts and age config
- `home/.chezmoiignore` — OS/role target exclusions
- `home/.chezmoidata/` — structured YAML/JSON data (`agents.yaml`, `packages.yaml`, `appearance.yaml`, `themes.yaml`, `fonts.yaml`, `terminal.json`, `ub-tools.yaml`)
- `home/.chezmoiscripts/` — ordered apply scripts (`run_before_*`, `run_after_*`, `run_onchange_after_*`)
- `home/.chezmoitemplates/` — shared templates for `modify_` targets
- `home/.encrypted/` — age-encrypted data files
- `home/dot_agents/` — shared agent instructions, hooks, skills, lockfiles, and shared Claude/Codex config
- `home/dot_claude/`, `home/dot_claude.tesla/`, `home/dot_codex/`, `home/dot_gemini/`, `home/private_dot_pi/` — per-CLI configs and `modify_` templates
- `home/private_dot_paseo/` — Paseo config merge, keep-awake, and plugin settings
- `home/dot_config/`, `home/private_dot_ssh/` — shell, git, terminal, and SSH config
- `.githooks/` — pre-push check (`check_publish.py`)
- `scripts/` — multi-host sync and helper scripts
- `tests/` — repository test suite

## New Machine

1. Install `git`, `chezmoi`, and `python3` (plus `scoop` on Windows or [zerobrew](https://zerobrew.rs) on macOS for CLI packages).
   - `mise` installs `uv`, not `python`; after apply, `home/.chezmoiscripts/run_onchange_after_96-install-default-python.py.tmpl` runs `uv python install <version> --default` into `~/.local/bin`. System `python3` is needed up front because the `run_*` scripts use it.
2. Place your age private key at `~/age-key.txt`. The key is post-quantum (`AGE-SECRET-KEY-PQ-1...`), which chezmoi's built-in age cannot read; `home/.chezmoiscripts/run_before_00-install-age.py` installs `age` 1.3 or newer (scoop on Windows, zerobrew on macOS, or the official release into `~/.local/bin` on Linux, which must be on `PATH`). Without the key, apply still runs, while encrypted targets (Git identity/signing, SSH config and fleet host keys, Paseo host registration, initial ominibrain clone via `home/.chezmoiscripts/run_after_98-sync-ominibrain.py`, bell sound, Windows cursors) are skipped or unavailable.
3. Initialize without applying:

   ```sh
   chezmoi init git@github.com:matchy233/dotfiles.git
   ```

   `chezmoi init` prompts for:
   - `role`: `server` (base CLI), `dev` (base + dev tools, agent CLIs, Paseo daemon), or `desktop` (dev + desktop fonts, Paseo desktop plugins, alert sounds, and optional Windows GUI apps).
   - `keepAwakeLinger`: stay awake 30 minutes after the last Paseo agent turn (default `false`; `home/.chezmoitemplates/keeps-windows-awake` gates it to Windows and WSL).

4. Preview, then apply:

   On **Linux / macOS** (the first line installs `age`, which `diff` needs to decrypt):

   ```sh
   python3 "$(chezmoi source-path)/.chezmoiscripts/run_before_00-install-age.py"
   chezmoi diff
   chezmoi apply --dry-run --verbose
   chezmoi apply --keep-going
   ```

   On **Windows** (from PowerShell; checks Developer Mode symlinks and backs up any legacy `~/.agents` Git checkout):

   ```powershell
   $sourceDir = chezmoi source-path
   & (Join-Path (Split-Path -Parent $sourceDir) "setup.ps1")
   ```

   `--keep-going` lets later steps run when one fails; rerun `chezmoi apply` to retry. Use `chezmoi apply --exclude=scripts` to apply files without running scripts.

5. Post-setup steps:
   - **Windows GUI apps** (`desktop` role only; never run during `chezmoi apply` because apps prompt for login):

     ```powershell
     python ~/.local/bin/install-packages.py --desktop
     ```

   - **GPG commit signing**: import your private key from 1Password into `gpg`, then run `chezmoi apply` again so `commit.gpgsign = true` turns on.
   - **Agent CLIs & ZeroSub**: sign in once per machine to `claude`, `codex`, `agy`, `pi`, and `~/.claude.tesla` (if using ZeroSub).
   - **Codex hooks trust**: open Codex on each machine and run `/hooks` once to trust the command hooks (`Stop` and both `PreToolUse` entries: `check-publish.py codex` and `reply-language.py write-codex`). Otherwise Codex skips untrusted hooks.

## Verification

```sh
python3 -m unittest discover -s tests
```
