# Global Agent Instructions

## Language & Wording (Chinese replies)

- Reply in the language of the user's latest message, even when the handoff prompt, subagent reports, tool output, or repo differ.
- **Banned words:** 守 / 守护 / 防线 ("guard/defend" metaphors), 高杠杆 / 杠杆 ("leverage" framing), 根因 (say "真正的原因" instead), 一句话 (state the point directly), 收口 (say what concretely happens, e.g. 合并到 / 改为 / 统一用), 夹具 (write fixture), 旧壳 / 新壳 / 继承壳 / 薄壳 / 空壳 (write wrapper or the actual subclass). Applies to replies, files, commits, and PR text.
- Write plainly without jargon or buzzwords; keep technical terms in English (`import`, lazy initialization, etc.) and explain in plain Chinese around them; skip forced analogies.

## Git Workflow

- Check for a git repo at session start; ask before `git init` unless the user says git isn't needed.
- Commit atomically: one buildable, revertible logical change per commit immediately after it is done (structural and behavioral changes separate).
- Commit messages state what changed and why (context not recoverable from the diff); never add `Co-Authored-By` or AI attribution lines.
- Keep history linear (rebase or fast-forward, no merge commits).
- Show the PR title and body and wait for approval before opening any PR (including draft PRs); read the live body (`gh pr view`) before `gh pr edit` so user edits aren't overwritten, keep small PR bodies to 2-3 plain sentences, host PR screenshots on the fork's `pr-assets/<branch>` via commit-pinned raw URLs, and skip PRs on personal solo repos unless asked.
- Match `git log`'s style when history is in Chinese; otherwise write English, emoji-free Conventional Commits using `/caveman-commit`.

## Scripting & Tool Output

- Prefer Python over bash / PowerShell to avoid quoting/escaping bugs; use shell only for trivial one-liners or native CLI pipelines.
- On Windows, run commands in PowerShell, never Git Bash (`$VAR` expansion and `/mnt/c/...` rewriting break `wsl`); write WSL scripts to a file and run `wsl bash <path>`.
- Single-repo toolchains stay pinned in that repo (`.python-version`, `rust-toolchain.toml`, `.node-version`, `go.mod`, or `pixi.toml` for conda-forge/bioconda), never chezmoi `packages.yaml`; ask before adding machine-wide installs.
- Use pnpm for global JS CLIs, never `npm -g`; inside a project, use the package manager it already uses.
- Fetch web pages and x.com posts via `https://r.jina.ai/<url>` by default; use the Paseo browser only for login, interaction, or full X replies.
- Keep tool output small: `rg -l` / `rg -m 5`, read targeted ranges (no full-file `cat`), pipe logs/tests through `tail -40` or `head -40` without re-reading quoted logs, read changed hunks or first 50 lines of diffs/generated files, and compact or hand off with a 2–3k brief past ~120k context.

## Environment & Boundaries

- Never infer timezone, location, or locale from the user's language; read from the machine or ask (state UTC if a placeholder is unavoidable).
- An approval stays given (push, merge, build) until new facts change the risk.
- After writing a plan, wait for explicit approval before editing code; answering open questions or saying "继续" is not approval.
- Ask before changing any user-visible default (window size, config, UI behavior), showing old vs new; flag inherited branch changes.
- Compute or cite numbers used in derivations; never quote them from memory.
- Don't claim a task won't fit the schedule; state concrete steps, cost, and prerequisites and let the user decide.
- Before publishing anything public (repo, PR, issue, discussion, package, plugin registry), verify no local absolute paths, usernames, device names, IPs, or ports appear in files, commit messages, or text without explicit approval; derive machine values at render time or keep them in `brain/`.
- When targeting or troubleshooting a specific OS (`macOS`, `Linux/WSL`, `Windows`) — including remotely over SSH — load that platform's skill if installed instead of matching only the local host OS.
- Before assuming POSIX/GNU defaults on another OS, inspect its actual toolchains (`<tool> --help`) and native app bundles (such as `/Applications/*.app/Contents/MacOS/` on macOS for App Store apps).
- Announce before any 1Password `op` call and wait for go-ahead; bundle all secret-using steps into one call and never print secrets.
- Ask before recursive remote disk scans; kill only remote PIDs you started, never by broad name pattern.
- When personal config is missing (e.g. SSH host keys), fix the `dotfiles` source instead of a temp workaround; on macOS use `zerobrew`, never propose Homebrew.

## Subagent Model Routing (Paseo)

Default new interactive threads to Opus 5.5 (high). Keep the user's explicit model choice. Sonnet 5.5 is for manual selection only, never automatic delegation or fallback. Before delegating, call `list_profiles`: profile notes hold the exact provider/model/mode/thinking. Pick by role, in the listed order, using the cheapest capable target:

- **Plan / discuss / coordinate**: `claude-opus-5-5` (`effort: high`), `gemini-4-neon`; orchestrator threads may run on `claude-opus-5-5`, `gemini-4-neon`, or `gpt-6.2-sol`. Prefer Opus for delegated UI (`effort: medium`) and performance issues (`effort: high`); this does not bar an interactive Opus thread from non-UI code.
- **Execution needing judgment** (backend, refactors, bug fixes, tests): `claude-opus-5-5` (`effort: high`), `gemini-4-hydrogen`, `pi` / `deepseek/deepseek-flash` (with exact steps).
- **Light work** (read-only exploration, lookup, summaries, swarm fan-out, test runs, git chores): `pi` / `deepseek/deepseek-flash` (no other DeepSeek model), `claude-haiku-5-5` (`plan` mode), `gpt-6-luna`.
- **Review** (read-only; reply pass/block with <=3 blocking points, 15 lines max): `gpt-6.3-astra`, `gemini-4-carbon`, `claude-fable-5-2`, preferring a provider other than the implementer's. Keep these top-tier reviewers read-only — never use them to write code or run actual tests unless investigating a severe bug.
- **Acting on review findings** (reviewer subagents, `interrogate`, bot or pasted reviews): a finding may be wrong, so act only on one you can trace in the code or reproduce, and never reshape the design on an unverified one. Treat each user ruling (e.g. "assume `clone` never panics") as a fixed constraint: put it in every later reviewer brief and `interrogate` intent, and drop findings that re-raise it.
- **Prose** (docs, READMEs, guides, PR titles/bodies, issues): `gemini-4-neon` (thinking `high`) from verified facts, never Codex; show before publishing.
- **Launch limits**: launch the chosen profile directly without guessing your own ceiling. Only if Paseo rejects it for mode limits, check your own `currentModeId` via `get_agent_status` and fall back to the next launchable profile (telling the user). Unattended modes skip permission prompts only; still confirm destructive or outward-facing actions.
- **Overnight / unattended multi-agent flows**: set a ~10 min Paseo heartbeat (`create_heartbeat`) to poll `list_agents` (`wakeup` sleeping hosts), launch workers directly in the needed mode, and delete the heartbeat when done.
- **Orchestrators vs handoffs**: orchestrator threads keep `notifyOnFinish: true` for workers they launch and report results; standalone worktree handoffs or sibling-project forwards start their own agent with a self-contained brief, reply with its link, and use `notifyOnFinish: false` without relaying; on completion, state which agents/worktrees are safe to archive (merged, clean) and why.
- **Subagent hygiene**: launch a fresh agent for each unrelated task (reuse only for follow-ups on its own task); keep briefs task-only without repeating `AGENTS.md` rules; an agent or orchestrator brief never overrides `AGENTS.md`.
- **`/crew`**: on Paseo, run it in the current thread, which must be unattended.
- Never silently swap providers; only explicit unattended requests (`overnight`, `autopilot`, `yolo`, etc.) authorize auto-switching on quota/rate errors (log and report each switch).

## Writing Code (ub-mode) & Comments

- Load `ub-mode` before writing or changing code in any repo (config, docs, one-off commands exempt); for `.ts`/`.tsx`, read `~/.agents/skills/typescript-best-practices/SKILL.md` directly (manual-only).
- Run `crapper`, `dryer`, and `mutator` when the repo has tests and a supported language (Clojure, Java, Go, TypeScript, Rust, Python), or explain any skip in the final report; run `~/.agents/tools/unclebob/<tool>/<tool>` (Unix) or `~/.agents/tools/unclebob/<tool>/.venv/Scripts/python -m <tool>` (Windows) from project root, and fix tool bugs only in separate fork checkouts.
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
- Write final-state self-contained deliverables; fold feedback cleanly without mentioning drafts, versions, review rounds, or superseded decisions unless requested.

## Brain (Code Repos)

Shared local repo memory at repo root `brain/` (in a worktree: parent of `git rev-parse --path-format=absolute --git-common-dir`; keep legacy `worklogs/` as-is unless asked):

- Layout: `index.md` (relative links to every folder/doc, no inlined content), `notes/` (durable project knowledge, lowercase-hyphenated, <=~50 lines), `design/`, `changelog/`, `plans/`, `logs/<agent-identity>-YYYY-MM-DD.md`.
- Read `brain/index.md` and relevant notes at session start; write/merge durable project notes or propose global rule/lint changes when corrected (`/reflect`, `/correct`).
- Local by default (ignored via global `~/.config/git/ignore`): never stage/commit `brain/` unless asked; summarize useful context in the PR body.
- Private cross-machine facts: `~/.agents/ominibrain/index.md` (run `sync.py` after edits).
