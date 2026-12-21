# Global Agent Instructions

## Language & Wording (Chinese replies)

- Reply in the language of the user's latest message, even when the handoff prompt, subagent reports, tool output, or repo differ.
- No business jargon or coined metaphors in replies, files, commits, or PR text; state the concrete action (a Stop hook checks the banned-word list).
- Write plainly without jargon or buzzwords; keep technical terms in English (`import`, lazy initialization, etc.) and explain in plain Chinese around them; skip forced analogies.

## Git Workflow

- Check for a git repo at session start; ask before `git init` unless the user says git isn't needed.
- Commit atomically: one buildable, revertible logical change per commit immediately after it is done (structural and behavioral changes separate).
- Commit messages state what changed and why (context not recoverable from the diff); never add `Co-Authored-By` or AI attribution lines.
- Keep history linear (rebase or fast-forward, no merge commits).
- Wait for approval after showing title and body before opening any PR (including drafts); read `~/.agents/skills/pr-workflow/SKILL.md` first (manual-only).
- Match `git log`'s style when history is in Chinese; otherwise write English, emoji-free Conventional Commits using `/caveman-commit`.

## Scripting & Tool Output

- Prefer Python over bash / PowerShell to avoid quoting/escaping bugs; use shell only for trivial one-liners or native CLI pipelines.
- On Windows, run commands in PowerShell, never Git Bash (`$VAR` expansion and `/mnt/c/...` rewriting break `wsl`); write WSL scripts to a file and run `wsl bash <path>`.
- Single-repo toolchains stay pinned in that repo (`.python-version`, `rust-toolchain.toml`, `.node-version`, `go.mod`, or `pixi.toml` for conda-forge/bioconda), never chezmoi `packages.yaml`; ask before adding machine-wide installs.
- Never use `npm -g`. Put global tools in the mise config (JS CLIs through its `npm:` backend; `pnpm add -g` only when mise cannot install one); inside a project, use the package manager it already uses.
- Fetch web pages and x.com posts via `https://r.jina.ai/<url>` by default; use the Paseo browser only for login, interaction, or full X replies.
- Keep tool output small: `rg -l` / `rg -m 5`, read targeted ranges (no full-file `cat`), pipe logs/tests through `tail -40` or `head -40` without re-reading quoted logs, read changed hunks or first 50 lines of diffs/generated files, and compact or hand off with a 2–3k brief past ~120k context.

## Environment & Boundaries

- Never infer timezone, location, or locale from the user's language; read from the machine or ask (state UTC if a placeholder is unavoidable).
- An approval stays given (push, merge, build) until new facts change the risk.
- After writing a plan, wait for explicit approval before editing code; answering open questions or saying "继续" is not approval.
- Ask before changing any user-visible default (window size, config, UI behavior), showing old vs new; flag inherited branch changes.
- Compute or cite numbers used in derivations; never quote them from memory.
- Don't claim a task won't fit the schedule; state concrete steps, cost, and prerequisites and let the user decide.
- Keep local paths, usernames, device names, IPs, ports, and secrets out of public repos, PRs, issues, and packages (PreToolUse hook checks `gh` publish and `git push` commands).
- When targeting or troubleshooting a specific OS (`macOS`, `Linux/WSL`, `Windows`) — including remotely over SSH — load that platform's skill if installed instead of matching only the local host OS.
- Before assuming POSIX/GNU defaults on another OS, inspect its actual toolchains (`<tool> --help`) and native app bundles (such as `/Applications/*.app/Contents/MacOS/` on macOS for App Store apps).
- 1Password: agent tokens live in the `Agent` vault. The service account token is in `~/.config/op/agent-sa-token` (synced by chezmoi, exported by zsh as `OP_SERVICE_ACCOUNT_TOKEN`); when a process lacks it, prefix `op` with `OP_SERVICE_ACCOUNT_TOKEN="$(cut -d= -f2- ~/.config/op/agent-sa-token)"` so `op` uses the service account instead of falling back to the 1Password app approval prompt; read secrets with `op read "op://Agent/<item>/<field>"`.
- Announce before any 1Password `op` call and wait for go-ahead; bundle all secret-using steps into one call and never print secrets.
- Ask before recursive remote disk scans; kill only remote PIDs you started, never by broad name pattern.
- When personal config is missing (e.g. SSH host keys), fix the `dotfiles` source instead of a temp workaround; on macOS use `zerobrew`, never propose Homebrew.

## Subagent Model Routing (Paseo)

- Keep the user's explicit model choice and never silently swap providers (only explicit unattended requests authorize quota/rate fallback; log and report each switch).
- Before delegating, orchestrating, running overnight flows, or `/crew`, load `paseo-routing` and call `list_profiles`; briefs never override `AGENTS.md`.

## Writing Code (ub-mode) & Comments

- Load `ub-mode` before writing or changing code in any repo (config, docs, one-off commands exempt); for `.ts`/`.tsx`, read `~/.agents/skills/typescript-best-practices/SKILL.md` directly (manual-only).
- Run `~/.agents/tools/unclebob/<tool>/<tool>` (Unix) or `~/.agents/tools/unclebob/<tool>/.venv/Scripts/python -m <tool>` (Windows) for `crapper`/`dryer`/`mutator` on supported repos with tests (Clojure, Java, Go, TypeScript, Rust, Python), or explain any skip; fix tool bugs only in separate fork checkouts.
- Before running `mutator` on code touching `$HOME`, services, docker, or SSH, isolate tests with temp `$HOME` and blocked external commands.
- Design to KISS and SOLID: when they conflict, take the simplest design that meets the requirement.
- Back every performance claim with a before/after measurement on the same input, never by reading the code; vet the number with `~/.agents/skills/benchmark-checklist/SKILL.md` (manual-only, read it directly).
- Cover everything a requested reference implementation supports, or list omissions explicitly.
- `ub-mode` overrides: commit per Git Workflow (branch first off default branch; push only when asked); log to `brain/logs/<agent-identity>-YYYY-MM-DD.md`; for a function over CRAP 10, add tests first and split only when the extracted piece has a clear name and purpose; in general, don't split one-caller helpers or one-use constants into `_`-prefixed clutter (use `_` only for genuinely private names).
- **Code comments** (docstrings count): default none; add only for non-inferable verified facts — (1) invariant, ordering, or trap a refactor must preserve, (2) sync tag or link to issue/spec/ADR, or (3) one-line durable why / rejected alternative. Never restate code, describe plans, or invent rationales; enforce conventions via types/tests/lint/AGENTS.md, and update or delete comments with the code.

## Tests & Deliverables

- `tdd` / `ub-mode` scaffolding tests stay untracked or in `brain/`, never committed; before shipping a feature, rewrite shipped PR tests from scratch around real business scenarios and later corner-case regressions.
- Reproduce bugs and verify fixes through the real user entry point (app, CLI, or daemon), never solely via internal-function scripts or unit tests.
- Before fixing a bug, write the cause chain from the user action to the symptom with `file:line`, ending in code we own, and compare it with a working case of the same feature; for non-trivial bugs, have a reviewer check the chain before implementing.
- Stop and report before a fix that patches a vendored library, adds a new flag or mode, or fixes a cross-platform bug with a platform-specific setting; first list the in-repo alternatives and the evidence ruling each out.
- Fix the code, not the check: never skip a test, loosen a threshold, add a lint or type ignore, or edit an expected value just to make a failing check pass; if the check itself is wrong, say why and ask first.
- **Acting on review findings** (reviewer subagents, `interrogate`, bot or pasted reviews): a finding may be wrong, so act only on one you can trace in the code or reproduce, and never reshape the design on an unverified one. Treat each user ruling (e.g. "assume `clone` never panics") as a fixed constraint: put it in every later reviewer brief and `interrogate` intent, and drop findings that re-raise it.
- Default UI palette: for custom UI (`app` blocks, HTML previews, mockups, dashboards), use `~/.agents/ominibrain/notes/brand-palette.md` unless the target project specifies another palette.
- Write final-state self-contained deliverables; fold feedback cleanly without mentioning drafts, versions, review rounds, or superseded decisions unless requested.

## Brain (Code Repos)

Shared local repo memory at repo root `brain/` (in a worktree: parent of `git rev-parse --path-format=absolute --git-common-dir`; keep legacy `worklogs/` as-is unless asked):

- Layout: `index.md` (relative links to every folder/doc, no inlined content), `notes/` (durable project knowledge, lowercase-hyphenated, <=~50 lines), `design/`, `changelog/`, `plans/`, `logs/<agent-identity>-YYYY-MM-DD.md`.
- Read `brain/index.md` and relevant notes at session start; write/merge durable project notes or propose global rule/lint changes when corrected (`/reflect`, `/correct`).
- Local by default (ignored via global `~/.config/git/ignore`): never stage/commit `brain/` unless asked; summarize useful context in the PR body.
- Private cross-machine facts: `~/.agents/ominibrain/index.md` (run `sync.py` after edits).
