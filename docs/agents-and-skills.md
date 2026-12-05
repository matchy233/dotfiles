# AI Agents, Hooks, Skills & ub-mode Tools

Reference for shared AI agent configuration under `~/.agents`, per-tool merge behavior, auto-compaction, hooks, skills management, and `ub-mode` companion tools.

## Shared Hub (`~/.agents`)

`home/dot_agents/` becomes `~/.agents` directly (not a separate Git checkout). Individual CLIs symlink into it:

- `AGENTS.md`: shared global instructions linked by Claude Code (`~/.claude/CLAUDE.md`), Codex (`~/.codex/AGENTS.md`), Antigravity CLI (`~/.gemini/AGENTS.md`), and pi (`~/.pi/agent/AGENTS.md`).
- `skills/` & `docs/`: shared skills and linked package docs (`~/.claude/skills`, `~/.claude/docs`, `~/.claude.tesla/docs`, `~/.gemini/config/skills`, `~/.gemini/config/docs`). The `skills/` directory is intentionally not `exact_` so installers and local tools can add entries without chezmoi removing them.
- `hooks/reply-language.py`: shared stop hook enforcing reply language and banned-word rules across agents.

## Per-Agent Configuration & `modify_` Templates

Several tools store per-device state (default model, trusted workspaces, runtime preferences) in their config files, so chezmoi uses `modify_` templates instead of replacing whole files. `chezmoi re-add` cannot capture a `modify_` template — edit the shared source file listed below instead.

| Agent | Live target | Shared source | Preserved per device |
| --- | --- | --- | --- |
| **Claude Code** | `~/.agents/claude/settings.json` (linked from `~/.claude/settings.json`) | `home/.chezmoitemplates/claude-settings.json` | `model` only (every other key resets to shared) |
| **Codex** | `~/.codex/config.toml` | `home/dot_agents/codex/config.shared.toml` | `[projects]` trust entries and unmanaged keys (tests reject `[projects]` in shared source) |
| **Antigravity CLI** | `~/.gemini/antigravity-cli/settings.json` | `home/.chezmoitemplates/agy-settings.json` | `model`, `trustedWorkspaces`, and all other keys |
| **Antigravity hooks** | `~/.gemini/config/hooks.json` | `home/dot_gemini/config/modify_hooks.json` | User hooks added via `/hooks` (only `reply-language` is managed) |
| **pi** | `~/.pi/agent/settings.json` | `home/private_dot_pi/private_agent/modify_private_settings.json` | Default provider/model and other keys (sets `theme: "chezmoi"` and compaction overrides) |

Additional per-agent details:

- **Claude Code & ZeroSub (`~/.claude.tesla`)**:
  - `~/.claude/` links `CLAUDE.md`, `settings.json`, `keybindings.json`, `skills`, `themes`, and `docs` into `~/.agents` and adds `~/.claude/statusline-command.py` and `~/.claude/hooks/fxtwitter-webfetch.py`.
  - `~/.claude.tesla/` is the second Claude account folder used by [ZeroSub](https://github.com/kapybara-org/zerosub) (which generates its `settings.json` from `~/.claude/`). Sign in once per machine.
- **Codex**:
  - Custom agent profiles live in `home/dot_agents/codex/agents/` (linked at `~/.codex/agents`); execution rules live in `home/dot_codex/rules/`.
  - Both `dot_zshrc` and `shared-profile.ps1` wrap `codex` with `-c features.apps=false` so Codex desktop connectors stay disabled in CLI sessions.
- **Antigravity CLI / Gemini**:
  - `home/dot_gemini/GEMINI.md` supplies Gemini-specific instructions alongside the linked `AGENTS.md`.
- **pi**:
  - Extensions in `home/private_dot_pi/private_agent/extensions/`: `reply-language.ts` (same reply-language/banned-word check as `reply-language.py`) and `model-instructions.ts` (loads model-specific instruction files such as `instructions/deepseek.md` when using DeepSeek models).

## Auto-Compaction

`autoCompact.tokens` in `home/.chezmoidata/agents.yaml` (currently `200000`) sets the shared compaction threshold across all four CLIs:

- **Claude Code**: `autoCompactWindow` set to `autoCompact.tokens + 33000` in `modify_settings.json`.
- **Codex**: `model_auto_compact_token_limit` set in `modify_private_config.toml`.
- **Antigravity CLI**: `AGY_CLI_AUTO_COMPACT_OVERRIDE` exported in `~/.zshenv`, written as a Windows user env var (`run_onchange_after_32-agy-auto-compact.py.tmpl`), and injected in Paseo's `antigravity` provider env.
- **pi**: per-model `compaction.modelOverrides.<provider>/<id>.reserveTokens` computed from `~/.pi/agent/models-store.json`. Run `chezmoi apply` again after pi downloads new models.

Running agents and the Paseo daemon pick up threshold changes after restart.

## Hooks

- **Reply language & banned words**:
  - `home/dot_agents/hooks/reply-language.py` runs as a `Stop` hook for Claude Code, Codex, and Antigravity CLI (with an equivalent TypeScript extension for pi). It checks replies against the user's latest substantial message language and blocks configured banned words.
- **X/Twitter WebFetch mirror (Claude Code)**:
  - `home/dot_claude/hooks/fxtwitter-webfetch.py` runs on `PreToolUse` (`WebFetch`) and routes `x.com` / `twitter.com` URLs through `https://api.fxtwitter.com`.

## Skills Management

- **Custom skills** live directly under `home/dot_agents/skills/<name>/` (e.g., `python`).
- **Third-party skills** are declared in `home/dot_agents/skills-lock.json`.
- **Manual-only skills** are listed in `home/dot_agents/manual-skills.json`. During install, `home/dot_agents/install-skills.py` injects `disable-model-invocation: true` into each listed skill's `SKILL.md` frontmatter (for Claude Code and pi) and writes `agents/openai.yaml` with `allow_implicit_invocation: false` (for Codex), so they only run when explicitly invoked via `/name`.
- **Installer behavior** (`run_onchange_after_90-install-agent-skills.py.tmpl` -> `install-skills.py`):
  - Re-runs whenever `skills-lock.json` or `manual-skills.json` changes.
  - Stages `npx --yes skills experimental_install` in a temp directory (with retry on transient failures like GitHub 429), validates every locked skill exists, applies manual-only markers, and replaces only declared skill directories under `~/.agents/skills` (leaving local/undeclared skills untouched).
  - Scans installed markdown files for relative links into `docs/` (e.g., `../../docs/...`) and fetches those files at the lock's pinned commit into `~/.agents/docs`.
- **Custom Claude profile skill linking** (`run_after_91-link-claude-profile-skills.py.tmpl` -> `home/dot_agents/link-profile-skills.py`):
  - Custom `CLAUDE_CONFIG_DIR` profiles such as `~/.claude.tesla` cannot symlink the entire `skills/` directory because claude.ai sync writes `skills/synced/` there.
  - On every apply, each shared skill directory is linked individually (falling back to junctions on Windows without Developer Mode) and stale links are removed, leaving `synced/` and real directories intact. Add new profile folders to `PROFILE_DIRS` in `link-profile-skills.py`.

## ub-mode Companion Tools

- `home/.chezmoidata/ub-tools.yaml` and `home/.chezmoiexternal.toml.tmpl` clone `crapper`, `dryer`, and `mutator` into `~/.agents/tools/unclebob/` (with `pull.args = ["--rebase"]` and 7-day refresh). `crapper` and `mutator` track `matchy233`'s `windows` branches until upstream merges them.
- `home/.chezmoiscripts/run_onchange_after_91-bootstrap-ub-tools.py.tmpl` aligns existing checkouts with `ub-tools.yaml` (skipping repos with local work), installs `uv` into `~/.local/bin` if missing, and builds a Python 3.12 editable `.venv` for each tool.
