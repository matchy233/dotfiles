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

## Verification

```sh
python3 -m unittest discover -s tests
```
