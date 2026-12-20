# Shared agent configuration

This directory is generated from
[`matchy233/dotfiles`](https://github.com/matchy233/dotfiles) by chezmoi. It is
not a separate Git checkout.

- `AGENTS.md` contains instructions shared by compatible agent CLIs.
- `codex/config.shared.toml` contains only cross-device Codex defaults.
- `codex/agents/` contains custom Codex agent profiles.
- `claude/` contains shared Claude Code settings, keybindings, and theme.
- `skills/` contains custom and installed skills shared by multiple CLIs.
- `skills-lock.json` declares reproducible third-party skill versions.
- `manual-skills.json` lists locked skills that should not be auto-invoked; the installer marks them manual-only in `SKILL.md` frontmatter (Claude Code, pi) and `agents/openai.yaml` (Codex), so those CLIs only run them on an explicit `/name`.

Edit the chezmoi source rather than files in this generated directory:

```sh
chezmoi cd
chezmoi diff
```

Codex project trust remains device-local in `~/.codex/config.toml`.
