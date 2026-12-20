# dotfiles

Personal [chezmoi](https://www.chezmoi.io/) repository managing shell setups, packages, unified themes, AI coding agents (`~/.agents`, Claude Code, Codex, Antigravity CLI, pi), and [Paseo](https://github.com/getpaseo/paseo) across Windows, Linux/WSL, and macOS.

The chezmoi source root is `home/` (set in `.chezmoiroot`), so repository-level files (`.github/`, `README.md`, `docs/`, `scripts/`, `tests/`, `setup.ps1`, `userscripts/`) are not copied into `$HOME`.

## Repo Layout

```text
.
|-- .chezmoiroot              # points chezmoi at home/
|-- .github/workflows/        # scheduled GitHub fork upstream sync
|-- .githooks/                # pre-push privacy and gitleaks check
|-- docs/                     # detailed reference docs
|-- scripts/                  # multi-host sync, fork sync, and Windows Terminal scheme helper
|-- setup.ps1                 # Windows bootstrap (symlink check + legacy backup + apply)
|-- tests/                    # unittest suite
|-- userscripts/              # Tampermonkey scripts (installed by raw URL)
`-- home/                     # chezmoi source state -> $HOME
    |-- .chezmoi.toml.tmpl    # init prompts (role, keepAwakeLinger) and age config
    |-- .chezmoidata/         # packages, fonts, themes, appearance, terminal, agents, ub-tools
    |-- .chezmoiexternal.toml.tmpl  # ub-mode tools and tmux plugins
    |-- .chezmoiscripts/      # package, mise, agent CLI, Paseo, theme, font, skill, ominibrain sync scripts
    |-- .chezmoitemplates/    # shared JSON/shell templates for modify_ targets
    |-- .encrypted/           # age-encrypted git identity, Paseo host list, and ominibrain remote config
    |-- dot_agents/           # shared AGENTS.md, skills, hooks, Claude/Codex shared config
    |-- dot_claude/           # Claude Code links, hooks, statusline
    |-- dot_claude.tesla/     # second Claude account links (ZeroSub)
    |-- dot_codex/            # Codex modify template, rules, themes, links
    |-- dot_gemini/           # Antigravity CLI settings/hooks and links
    |-- private_dot_pi/       # pi settings, extensions, themes, links
    |-- private_dot_paseo/    # Paseo config, keep-awake, desktop plugin settings
    |-- private_dot_ssh/      # age-encrypted SSH config and fleet host keys
    `-- dot_config/           # git, ghostty, mise, starship, lazygit, tmux, zsh, powershell, fontconfig
```

## New Machine

1. Install `git`, `chezmoi`, and `python3` (plus `scoop` on Windows or [zerobrew](https://zerobrew.rs) on macOS for CLI packages).
2. Place your age private key at `~/age-key.txt`. The key is post-quantum (`AGE-SECRET-KEY-PQ-1…`), which chezmoi's built-in age cannot read; `age` 1.3 or newer is installed for you (`home/.chezmoiscripts/run_before_00-install-age.py`: scoop on Windows, zerobrew on macOS, the official release into `~/.local/bin` on Linux, which must be on `PATH`). Without the key, apply still works, but encrypted targets (Git identity/signing, SSH config and fleet host keys, Paseo host registration, initial ominibrain clone via `home/.chezmoiscripts/run_after_98-sync-ominibrain.py`, bell sound, Windows cursors) are skipped or unavailable (an existing `~/.agents/ominibrain` clone still schedules daily sync without decrypting).
3. Initialize without applying:

   ```sh
   chezmoi init git@github.com:matchy233/dotfiles.git
   ```

   `chezmoi init` prompts for:
   - `role`: `server` (base CLI), `dev` (base + dev tools, agent CLIs, Paseo daemon), or `desktop` (dev + desktop fonts, Paseo desktop plugins, alert sounds, and optional Windows GUI apps).
   - `keepAwakeLinger`: stay awake 30 minutes after the last Paseo agent turn (default `false`; prompted unconditionally during `chezmoi init`, while `home/.chezmoitemplates/keeps-windows-awake` gates it to Windows and WSL).

4. Preview, then apply:

   On **Linux / macOS** (the first line installs `age`, which `diff` needs to decrypt):

   ```sh
   python3 "$(chezmoi source-path)/.chezmoiscripts/run_before_00-install-age.py"
   chezmoi diff
   chezmoi apply --dry-run --verbose
   chezmoi apply --keep-going
   ```

   On **Windows** (from PowerShell; checks Developer Mode symlinks and safely backs up any legacy `~/.agents` Git checkout):

   ```powershell
   $sourceDir = chezmoi source-path
   & (Join-Path (Split-Path -Parent $sourceDir) "setup.ps1")
   ```

   `--keep-going` lets the later steps run when one fails (a package that did not install, say); run the apply again to retry it.

   To apply files without running scripts: `chezmoi apply --exclude=scripts`.

5. Optional post-setup steps:
   - **Windows GUI apps** (`desktop` role only — never run during `chezmoi apply` because apps prompt for login):

     ```powershell
     python ~/.local/bin/install-packages.py --desktop
     ```

   - **GPG commit signing**: import your private key from 1Password into `gpg`, then run `chezmoi apply` again so `commit.gpgsign = true` turns on.
   - **Agent CLIs & ZeroSub**: sign in once per machine to `claude`, `codex`, `agy`, `pi`, and `~/.claude.tesla` (if using ZeroSub).

## Daily Workflow & Multi-Host Sync

Edit source files under `home/`, preview, commit, push, and sync every managed machine:

```sh
chezmoi cd
# edit files under home/
chezmoi diff
chezmoi apply --dry-run --verbose
git add <paths>
git commit
git push
python scripts/sync-hosts.py
```

- `git push` runs `.githooks/pre-push` (enabled on every apply), which blocks any unpublished commit containing private hostnames, SSH logins, tailnet IPs, or secrets found by `gitleaks`, and any pushed encrypted text file with CRLF line endings.
- `python scripts/sync-hosts.py` pulls and runs `chezmoi apply --no-tty --keep-going` in parallel across every host marked `chezmoi` in the encrypted host list.

To pull and inspect on a single device instead:

```sh
chezmoi update --apply=false
chezmoi diff
chezmoi apply --keep-going
```

To capture a live change made outside chezmoi back into source:

```sh
chezmoi diff <file>
chezmoi re-add <file>
```

> `chezmoi re-add` does **not** work on `modify_` templates (Claude, Codex, Antigravity CLI, pi, Paseo config). Edit their shared source templates under `home/.chezmoitemplates/` or `home/dot_agents/codex/config.shared.toml` instead.

## Common Tasks

- **Restart Windows Paseo** (local or over SSH, running inside the desktop session so Credential Manager works):

  ```powershell
  Restart-Paseo
  ```

- **Switch light/dark theme** across OS appearance and all themed CLIs: edit `themeMode` in `home/.chezmoidata/appearance.yaml` (`light` or `dark`) and apply. To test on one machine without editing:

  ```sh
  chezmoi apply --override-data '{"themeMode":"dark"}'
  ```

- **Save a Windows Terminal color scheme**: pick it in Windows Terminal Settings, then run:

  ```powershell
  Save-TerminalScheme light                          # or dark
  Save-TerminalScheme dark -ProfileName PowerShell   # single profile
  ```

  Add `-NoPush` to stop after committing `home/.chezmoidata/terminal.json`.

- **Edit encrypted data** (Git identity, Paseo host list, ominibrain remote URL for daily `home/.chezmoiscripts/run_after_98-sync-ominibrain.py` scheduling, or fleet SSH host keys):

  ```sh
  chezmoi edit-encrypted "$(chezmoi source-path)/.encrypted/git-identity.json.age"
  chezmoi edit-encrypted "$(chezmoi source-path)/.encrypted/paseo-hosts.json.age"
  chezmoi edit-encrypted "$(chezmoi source-path)/.encrypted/ominibrain.json.age"
  chezmoi edit-encrypted "$(chezmoi source-path ~/.ssh/known_hosts.fleet)"
  ```

- **Add or update a third-party agent skill**: update `skills-lock.json` via a temp directory so `computedHash` stays CLI-generated, then copy it back:

  ```sh
  tmpdir="$(mktemp -d)"
  cp home/dot_agents/skills-lock.json "$tmpdir/skills-lock.json"
  (cd "$tmpdir" && npx --yes skills add matchy233/skills --skill chezmoi --agent codex claude-code --copy -y)
  cp "$tmpdir/skills-lock.json" home/dot_agents/skills-lock.json
  ```

  Add a skill name to `home/dot_agents/manual-skills.json` if agents must not auto-invoke it (explicit `/name` only).

- **Machine-only overrides** (never managed by chezmoi, loaded last):
  - `~/.zshrc.local`
  - `~/.config/powershell/local-profile.ps1` (e.g., Google Cloud credentials/project env vars)
  - `~/.gitconfig` (overrides `~/.config/git/config`)
  - `~/.config/chezmoi/chezmoi.toml` under `[data]` (e.g., per-machine `themeMode` or `[data.paseo] tailscaleIp`)

## Troubleshooting

- **`sync-hosts.py` reports `local edits kept, not applied: <file>`**: the script closes stdin so locally edited files are skipped instead of hanging. On that device, inspect with `chezmoi diff <file>`, then run `chezmoi apply --force <file>` (keep repo) or `chezmoi re-add <file>` (keep local).
- **Windows Paseo did not update during local apply**: a running Paseo is only stopped automatically on remote hosts (`CHEZMOI_SYNC_REMOTE=1`). Locally, quit Paseo and run `chezmoi apply` again.
- **Windows Paseo daemon cannot read credentials after SSH restart**: do not start it directly from SSH; run `Restart-Paseo` so Task Scheduler starts it in the desktop session.
- **macOS appearance script prints a System Events permission hint**: run `chezmoi apply` once in a local terminal on that Mac and allow Automation access to System Events (System Settings > Privacy & Security > Automation).
- **Linux Paseo daemon stops after logout**: run the one-time `sudo loginctl enable-linger "$USER"` command printed during apply.
- **WSL SSH enabled systemd for the first time**: run `wsl --terminate <distro>` when nothing is running in it, then rerun `chezmoi apply`.
- **`git push` rejected by `pre-push`**: remove the flagged private hostname, SSH login, tailnet address, or secret from the outgoing commit(s), or re-encrypt a file reported for CRLF line endings with LF and commit it, then push again. In tests, use made-up names and addresses from the reserved test subnet allowed in `.githooks/check_publish.py`.

## Verification & Rollback

Run repository tests and checks from the repo root:

```sh
python3 -m unittest discover -s tests -v
node --experimental-test-module-mocks --test tests/paseo-pr-title.test.mjs   # requires `zod` resolvable by Node
git diff --check
chezmoi managed
```

To roll back a change, revert the source commit, preview, and apply:

```sh
chezmoi cd
git log --oneline
git revert <commit>
chezmoi diff
chezmoi apply --dry-run --verbose
chezmoi apply
```

## Reference Docs

- [Paseo, SSH & Multi-Host Sync](docs/paseo-and-sync.md)
- [AI Agents, Hooks, Skills & ub-mode Tools](docs/agents-and-skills.md)
- [Packages, Themes, Appearance & Shell](docs/platform-and-appearance.md)
