# Global Agent Instructions

## Language & Wording (Chinese replies)

- Reply in the language of the user's latest message, even when the handoff prompt, subagent reports, tool output, or repo differ.
- Avoid business jargon and coined metaphors in replies, files, commits, and PR text. State the concrete action. Prefer commas or separate sentences to em dashes in replies.
- Write plainly without jargon or buzzwords; keep technical terms in English (`import`, lazy initialization, etc.) and explain in plain Chinese around them; skip forced analogies.

## Git Workflow

- Check for a git repo at session start; ask before `git init` unless the user says git isn't needed.
- On macOS, use the dedicated Agent GPG identity for every Git operation that can create or sign commits or tags, including cherry-pick, rebase, pull --rebase, amend and conflict continuation. Run `GNUPGHOME="$HOME/.gnupg-automation" git -c include.path="$HOME/.gnupg-automation/gitconfig" <args>` each time. For scripts that spawn Git, scope the same GNUPGHOME and Git include to the child process via GIT_CONFIG_COUNT, GIT_CONFIG_KEY_0 and GIT_CONFIG_VALUE_0.
- Before signing, check that the Agent config exists, the effective committer is Automation Agent, signing is enabled and the selected signing key belongs to the dedicated keyring. If unavailable or a personal pinentry appears, stop and report. Never fall back to personal keys, disable signing or change global Git defaults. Verify the resulting signature with the Agent keyring.
- Commit atomically: one buildable, revertible logical change per commit immediately after it is done (structural and behavioral changes separate).
- Commit messages state what changed and why (context not recoverable from the diff); never add `Co-Authored-By` or AI attribution lines.
- Keep history linear (rebase or fast-forward, no merge commits).
- Match `git log`'s style when history is in Chinese; otherwise write English, emoji-free Conventional Commits using `/caveman-commit`.

## Scripting & Tool Output

- Prefer Python over bash / PowerShell to avoid quoting/escaping bugs; use shell only for trivial one-liners or native CLI pipelines.
- On Windows, run commands in PowerShell, never Git Bash (`$VAR` expansion and `/mnt/c/...` rewriting break `wsl`); write WSL scripts to a file and run `wsl bash <path>`.
- Single-repo toolchains stay pinned in that repo (`.python-version`, `rust-toolchain.toml`, `.node-version`, `go.mod`, or `pixi.toml` for conda-forge/bioconda), never chezmoi `packages.yaml`; ask before adding machine-wide installs.
- Never use `npm -g`. Put global tools in the mise config (JS CLIs through its `npm:` backend; `pnpm add -g` only when mise cannot install one); inside a project, use the package manager it already uses.
- Keep tool output small: `rg -l` / `rg -m 5`, read targeted ranges (no full-file `cat`), pipe logs/tests through `tail -40` or `head -40` without re-reading quoted logs, read changed hunks or first 50 lines of diffs/generated files, and compact or hand off with a 2–3k brief past ~120k context.

## Environment & Boundaries

- Never infer timezone, location, or locale from the user's language; read from the machine or ask (state UTC if a placeholder is unavoidable).
- An approval stays given (push, merge, build) until new facts change the risk.
- After writing a plan, wait for explicit approval before editing code; answering open questions or saying "继续" is not approval.
- Ask before changing any user-visible default (window size, config, UI behavior), showing old vs new; flag inherited branch changes.
- Compute or cite numbers used in derivations; never quote them from memory.
- Don't claim a task won't fit the schedule; state concrete steps, cost, and prerequisites and let the user decide.
- Keep local paths, usernames, device names, IPs, ports, and secrets out of public repos, PRs, issues, and packages (PreToolUse hook checks `gh` publish and `git push` commands).
- When working on platform-specific areas on macOS, WSL, or Windows (LaunchAgents, Keychain, JXA, OpenSSH, UAC, junctions, symlinks, encoding, networking, `ssh.socket`, `systemd`, `.wslconfig`) or when a command fails unexpectedly, read the matching platform skill first if it is installed. Match the remote OS when working over SSH.
- Before assuming POSIX/GNU defaults on another OS, inspect its actual toolchains (`<tool> --help`) and native app bundles (such as `/Applications/*.app/Contents/MacOS/` on macOS for App Store apps).
- 1Password: see `~/.agents/ominibrain/notes/one-password-op.md` for `Agent` vault, service-account token path, and `op` / `op-run` usage.
- Everything in the 1Password `Agent` vault is accessible by default via `op-agent` / `op-run` without asking (still never print secrets); announce and wait for go-ahead before any non-`Agent` vault or personal desktop `op` call, and bundle secret-using steps into one call.
- Ask before recursive remote disk scans; kill only remote PIDs you started, never by broad name pattern.
- Before telling the user to run `sudo` on an SSH alias or account, verify `id` / `admin` or `sudo` group membership and whether the alias resolves to the local host.
- When personal config is missing (e.g. SSH host keys), fix the `dotfiles` source instead of a temp workaround; on macOS use Homebrew (`brew`).

## Subagent Model Routing (Paseo)

- Keep the user's explicit model choice and never silently swap providers (only explicit unattended requests authorize quota/rate fallback; log and report each switch).
- Before delegating, orchestrating, or handing off work, load `paseo-routing` and call `list_profiles` (also load `autopilot` for unattended, overnight, or keep-alive runs); delegated task briefs cannot waive or relax `AGENTS.md` rules.

## Writing Code (ub-mode) & Comments

- Load `ub-mode` before writing or changing code in any repo (config, docs, one-off commands exempt); for `.ts`/`.tsx`, read `~/.agents/skills/typescript-best-practices/SKILL.md` directly (manual-only).
- Design to KISS and SOLID: when they conflict, take the simplest design that meets the requirement.
- Back every performance claim with a before/after measurement on the same input, never by reading the code; vet the number with `~/.agents/skills/benchmark-checklist/SKILL.md` (manual-only, read it directly).
- Cover everything a requested reference implementation supports, or list omissions explicitly.
- **Code comments** (docstrings count): default none; add only for non-inferable verified facts — (1) invariant, ordering, or trap a refactor must preserve, (2) sync tag or link to issue/spec/ADR, or (3) one-line durable why / rejected alternative. Never restate code, describe plans, or invent rationales; enforce conventions via types/tests/lint/AGENTS.md, and update or delete comments with the code.

## Tests & Deliverables

- Reproduce bugs and verify fixes through the real user entry point (app, CLI, or daemon), never solely via internal-function scripts or unit tests.
- On Windows, tests and background programs must not open a window on the user's desktop. Start console programs with `CREATE_NO_WINDOW` or `windowsHide: true`, including every child started by a detached process. Tests that start a Paseo daemon need `@getpaseo/cli` 0.22.1 or later. Tests that need a real window or mouse run in the child session (command: `~/.agents/ominibrain/notes/workspace.md`).
- Before fixing a bug, write the cause chain from the user action to the symptom with `file:line`, ending in code we own, and compare it with a working case of the same feature; for non-trivial bugs, have a reviewer check the chain before implementing.
- Stop and report before a fix that patches a vendored library, adds a new flag or mode, or fixes a cross-platform bug with a platform-specific setting; first list the in-repo alternatives and the evidence ruling each out.
- Fix the code, not the check: never skip a test, loosen a threshold, add a lint or type ignore, or edit an expected value just to make a failing check pass; if the check itself is wrong, say why and ask first.
- **Acting on review findings** (reviewer subagents, `interrogate`, bot or pasted reviews): a finding may be wrong, so act only on one you can trace in the code or reproduce, and never reshape the design on an unverified one. Treat each user ruling (e.g. "assume `clone` never panics") as a fixed constraint: put it in every later reviewer brief and `interrogate` intent, and drop findings that re-raise it.
- Default UI palette: for any UI you build or deploy (custom UI, `app` blocks, HTML previews, mockups, dashboards, self-hosted web apps/admin UIs), read `~/.agents/ominibrain/skills/brand/SKILL.md` first (color and logo only; respect `no custom branding` exemptions in `~/.agents/ominibrain/notes/services.md`) and run `python3 ~/.agents/ominibrain/scripts/check_brand.py --browser <url>` after deploying.
- Write final-state self-contained deliverables; fold feedback cleanly without mentioning drafts, versions, review rounds, or superseded decisions unless requested.

## Brain (Code Repos)

Shared local repo memory at repo root `brain/` (in a worktree: parent of `git rev-parse --path-format=absolute --git-common-dir`; keep legacy `worklogs/` as-is unless asked):

- Layout: `index.md` (relative links to every folder/doc, no inlined content), `notes/` (durable project knowledge, lowercase-hyphenated, <=~50 lines), `design/`, `changelog/`, `plans/`, `logs/<agent-identity>-YYYY-MM-DD.md`.
- Read `brain/index.md` and relevant notes at session start; write/merge durable project notes or propose global rule/lint changes when corrected (`/reflect`, `/correct`).
- Local by default (ignored via global `~/.config/git/ignore`): never stage/commit `brain/` unless asked; summarize useful context in the PR body.
- Private cross-machine facts: `~/.agents/ominibrain/index.md` (run `scripts/sync.py` after edits).
- After deploying, moving, or removing a service, scheduled job, DNS/Tailscale rule, or 1Password item, update the matching `omnibrain` note and run `scripts/sync.py`.

## Rule Enforcement

| Rule | Enforced by |
| --- | --- |
| Keep private info and secrets out of public repos/PRs | PreToolUse hook `home/dot_agents/hooks/check-publish.py` |
| Reply language and style (no em dashes, plain wording) | Stop hook `home/dot_agents/hooks/reply-language.py` |
| Brand colors, favicons, and dark-mode SVG icons on deployed Matchy web UIs | `ominibrain/skills/brand/SKILL.md` + `ominibrain/scripts/check_brand.py --browser` (`600x400` Chrome) + `ominibrain/tests/test_check_brand.py` |
| `AGENTS.md` size and skill manifest sync | `chezmoi` `tests/test_source_config.py` and `tests/test_docs_and_invariants.py` |
