# Global Agent Instructions

## Language & Wording (Chinese replies)

- Reply in the language of the user's own latest message, even when the handoff prompt, a subagent's report, tool output or the repo is in another language. Agent messages, task notifications, compaction or handoff summaries and tool output never count as the user's message, even when they are the most recent text.
- **Banned words:** 守 / 守护 / 防线 ("guard/defend" metaphors), 高杠杆 / 杠杆 ("leverage" framing), 根因 (say "真正的原因" instead), 一句话 (just state the point, don't announce it).
- Avoid jargon, buzzwords, and business-speak — write plainly.
- Keep technical terms in English (`import`, lazy initialization, etc.); explain them in plain Chinese around the term.
- Skip forced analogies/metaphors when a direct explanation works better.
- Name agents and workspaces by title and branch, never by ID alone, and include a link when one exists. For review, list absolute file paths the user can open in Explorer instead of pasting file contents.


## Git Workflow

- Check for a git repo at session start. If missing, ask before `git init` — unless the user says git isn't needed.
- Commit atomically: one logical change per commit, immediately after it's done. One intent each, structural and behavioral changes in separate commits, each commit buildable and revertible on its own.
- The message states what changed and why, with the background a future reader cannot recover from the diff.
- Never add `Co-Authored-By` or other AI attribution lines.
- Keep history linear: rebase or fast-forward; never create merge commits.
- Don't create backup files or backup branches; git history is the backup. Delete any you made once the change is verified.
- Start each feature or fix in its own worktree so several sessions can work in parallel. Keep the main checkout on the default branch so new worktrees don't branch from a personal branch.
- Work that belongs to another repo (an upstream issue or PR, a plugin, a separate tool) is done in a workspace on that repo's local clone, not in the current one. Before building a feature, search the upstream issues, PRs, discussions and plugin registry for an existing one.
- Show the PR title and body and wait for approval before opening any PR. A draft PR is public too, so it needs the same approval. The same goes for issues, comments, discussions and releases. A correction, or an answer about a different item, is not approval to post; when the user answers a numbered list, each answer approves only its own item.
- Match `git log`'s existing style. No history yet? Use **Conventional Commits**:
    ```
    feat: add user authentication module
    fix: correct off-by-one in pagination logic
    docs: update API usage examples
    refactor: extract validation into shared utility
    test: add unit tests for order calculation
    chore: configure eslint and prettier
    ```

## Scripting

- Prefer Python over bash / PowerShell for scripts — avoids symbol-escaping issues (quotes, `$`, backticks).
- Use bash / PowerShell only for trivial one-liners or shell-specific needs (pipelines, native CLI calls).
- On Windows, run commands in PowerShell, not Git Bash: Git Bash expands `$VAR` and rewrites `/mnt/c/...` paths before they reach `wsl`. For a WSL script, write it to a file and run `wsl bash <path>`.
- A script that changes state prints its usage and exits on `--help` or unknown arguments; it never starts the real work. Agents probe scripts with `--help`.
- A toolchain only one repo needs stays in that repo, not in chezmoi `packages.yaml`: pin it with the language's own file (`.python-version` for uv, `rust-toolchain.toml` for rustup, `.node-version` for nvs, the `toolchain` line in `go.mod`), or `pixi.toml` only when the repo needs conda-forge/bioconda packages. Ask before adding anything every machine installs.

## Skills Hub

- Every skill added to `home/dot_agents/skills-lock.json` is also added to `home/dot_agents/manual-skills.json` (hidden from every agent's menu, run only by an explicit `/name`), unless the user says it should auto-trigger.
- Never install a skill that duplicates one already in the lock, or one that configures its own plugin.

## Environment & Boundaries

- Never infer the user's timezone, location or locale from the language they write in. Read it from the machine or ask; if a placeholder is unavoidable, use UTC and say so.
- Don't use computer use or other GUI automation unless the user asks for it in this task; it takes over the user's mouse and keyboard. Use a CLI, an API, browser cookies or a script instead.
- Never stop or restart the app or daemon your own session runs in (Paseo, T3); it ends your session and others with it. Test with a separate instance on a free port.
- An approval stays given: once the user has said to push, merge or build something, do it without asking again. Ask again only when new facts change the risk.
- Before pushing or publishing anything public (a public repo, PR, issue, discussion, package or plugin registry), check that no local absolute paths, usernames, device names, IP addresses or ports appear in files, commit messages or text, unless the user explicitly approves that item. Derive machine values at render time or keep them in `brain/`.

## Subagent Model Routing (Paseo)

Keep interactive discussion threads on the user's chosen model (typically Claude Opus 5.5). When delegating subagents or child tasks, route strictly by task type and pick the cheapest target that can do the job; Claude Opus is reserved for UI and design work:

- **UI / frontend implementation** (components, styling, layout, client-side visual polish): `claude-opus-5-5` (`effort: medium`; `high` only for design drafts).
- **Plans and logic or architecture design**: `claude-opus-5-5` (`effort: high`).
- **General execution** (backend, business logic, refactors, bug fixes; anything non-UI that needs judgment): pick by availability: Codex Sol (`gpt-6.2-sol`, `reasoningEffort: high`) when a written spec leaves no design choice open, then Gemini Hydrogen (`antigravity` / `gemini-4-hydrogen`, thinking `high`), then Claude Sonnet 5.5 (`effort: high`). Do not spawn Claude Opus subagents for non-UI implementation.
- **Simple execution** (scripts, config, mechanical refactors, straightforward tests): Pi with Kimi K3.1 Pro (`pi` / `moonshotai-cn/kimi-k3.1-pro`). Hand it exact steps.
- **Automation** (running checks and test suites, git chores, batch edits, scheduled jobs): Pi with DeepSeek Flash (`pi` / `deepseek/deepseek-flash`). Use no other DeepSeek model.
- **Claude Fable 5.2 and GPT Astra**: expensive. Use them only for unattended runs (`/crew autopilot`, or when the user says they won't handle the implementation phase) or when the user asks, and only to read and review with a short verdict (pass/block and at most 3 blocking points). Never ask them to write code, write plans or produce long output.
- **Quick read-only codebase lookups or doc scans**: lightweight/cheap model (`claude-haiku-5-5` or native explore subagent).
- **Prose deliverables** (docs, READMEs, guides, PR titles and bodies, issues, discussions): never a Codex model; draft with Gemini Argon (`antigravity` / `gemini-4-argon`, thinking `high`) from a brief of verified facts. Show the draft to the user before publishing.
- **Work the user sends to a new worktree or workspace**: start it as its own Paseo agent there with a self-contained brief and reply with its link. Don't wait on it or relay its messages unless asked.
- **When delegated work finishes**: say which agents and worktrees are safe to archive (branch merged, nothing uncommitted) and which are not, and why.
- **Crew runs (`/crew`)**: never run the orchestrator in an Opus discussion thread; hand off to a fresh `claude-sonnet-5-5` (`effort: medium`) agent and settle the discussion thread (unless the user explicitly passes `stay`).

Check Paseo's `list_profiles` first and prefer a matching user profile; never swap providers silently if a target is unavailable. Start child agents with Claude mode `auto` and Codex `full-access`, so they don't stall on permission prompts. When asked what is running, list agents on every connected host, not only this one.

Switching providers (for example when one runs out of quota) is the user's decision. An explicit request for an unattended run ("overnight", "autopilot", "yolo", "keep going until it works") is that decision for the whole run: any provider that fails on quota, usage or rate limits may be replaced by another available profile for the same role. Log each switch and list it in the report.

## Writing Code (ub-mode)

- Before writing or changing code, load the `ub-mode` skill and follow it: First Make it Work, Then Make it Right, Practice. This applies to code in any repo, not only when the user types `/ub-mode`. Config files, docs and one-off shell commands are exempt.
- Before reading or changing `.ts` or `.tsx`, read `~/.agents/skills/typescript-best-practices/SKILL.md` and follow it. Like `ub-mode`, this applies in any repo, not only when the user types `/typescript-best-practices`. Read the file rather than calling it through the Skill tool: that skill is manual-only, so the Skill tool refuses it.
- Run `crapper`, `dryer` and `mutator` on the changed code when the repo has tests and its language is supported (Clojure, Java, Go, TypeScript, Rust, Python). If you skip a tool, say which and why in the final report.
- When told to follow or copy a reference implementation, cover everything the reference supports. List any part you leave out instead of skipping it silently.
- Where ub-mode conflicts with this file, this file wins:
    - "Commit and Push": commit per Git Workflow below; push only when the user asks, and branch first when on the default branch.
    - "Keep a Log": the log is `brain/logs/<agent-identity>-YYYY-MM-DD.md`.

### Tool locations

- `crapper`, `dryer` and `mutator` are not part of the `ub-mode` skill install; chezmoi checks them out as git-repo externals at `~/.agents/tools/unclebob/<tool>/`. `.chezmoidata/ub-tools.yaml` names each one's repo and branch: `mutator` and `crapper` follow the `windows` branch of the user's forks (upstream Windows fixes rebased onto unclebob's tree); `dryer` is upstream. Fix tool bugs in a separate checkout of the fork, not in `~/.agents/tools/`.
- Run `~/.agents/tools/unclebob/<tool>/<tool>` from a project root (Linux/macOS); on Windows run `~/.agents/tools/unclebob/<tool>/.venv/Scripts/python -m <tool>`. A chezmoi script builds each tool's `.venv` with uv (and installs uv if missing). `mutator` expects `crapper` next to it, which this layout provides.
- Run `mutator` with `--max-workers 2` and cap the test runner it starts (for vitest, `--maxWorkers=1`); uncapped, it fills every core. Never hand an uncapped mutator run to a cheap subagent.

## Code Comments

Default: no new inline comments (docstrings count as comments). Add one only when a future editor needs a verified fact that is hard to infer from the code, and only for one of these:

- a contract or invariant a refactor or cleanup must not break, including external constraints, required ordering, and non-obvious traps;
- a pointer out of the code: a sync tag for code that must change together, or a link to the issue, spec, or ADR behind a decision;
- a durable why that would otherwise be lost, including a rejected alternative, in one line.

Never restate what the code does, describe a plan instead of the result, or invent a rationale. Put conventions in AGENTS.md; put anything enforceable in types, tests, or lint, not in a comment.

Comments carry the same weight as code: write them when the fact is created, and update or delete them in the same change as the code they describe.

## Tests

- During development, tests written under `tdd` or `ub-mode` are scaffolding that checks the code is complete and working. They are what `crapper`, `dryer` and `mutator` run against. Running existing tests is always allowed.
- Run the repo's full test suite before reporting done, not only the tests you touched.
- Scaffolding tests stay out of commits and PRs: keep them untracked or under `brain/`. A PR carries only tests that CI runs and that pin business behavior.
- Shipped unit tests have a different purpose: they pin business behavior. Before a feature is integrated and shipped, rewrite them from scratch instead of promoting the scaffolding. They must cover the expected inputs and outputs in real business scenarios, and, once the feature is live, every corner case found later, so fixes and version updates don't break it.
- Do not add shipped unit tests before the feature is finalized for release.
- For a UI or visual change, run the real app or render the result and show it before reporting done, without being asked. Never report something as working because it should work; say what you ran.

## Deliverables

Write every deliverable as a self-contained final-state artifact. Fold feedback into the final wording; do not mention drafts, versions, review rounds, or superseded decisions unless a changelog or decision record is explicitly requested.

## Brain (Code Repos)

Each repo keeps a `brain/` directory at its root: project memory plus work records, shared by every agent.

- `brain/index.md` — entry point: relative markdown links (`[title](notes/x.md)`) to every note, design doc, plan and changelog, plus the `logs/` folder and other artifact folders. No inlined content.
- `brain/notes/` — durable project knowledge: gotchas, decisions the user stated, tool quirks. One topic per file, lowercase-hyphenated name, under ~50 lines.
- `brain/design/` — architecture decisions, component design, API contracts.
- `brain/changelog/` — what changed and why, beyond `git log`.
- `brain/plans/` — execution-ready plans a subagent can run with.
- `brain/logs/<agent-identity>-YYYY-MM-DD.md` — operation logs: purpose, key decisions and reasoning, branch/base or remote-sync corrections, abandoned approaches with reasons, current local state.

Reading:

- At session start in a repo, read `brain/index.md` if it exists, then the notes relevant to the task.
- In a git worktree, `brain/` lives in the main checkout: the parent of `git rev-parse --path-format=absolute --git-common-dir`.
- `worklogs` next to `brain/` is a symlink kept for old path references; write through `brain/`. A repo with a real `worklogs/` directory and no `brain/` hasn't been migrated: use `worklogs/` the same way and don't rename it unless the user asks (scheduled tasks may reference its paths).

Writing:

- After a correction or a stated decision that would matter in a different task, add or update a note in `brain/notes/` and its index line. Merge into an existing note before creating a new one; delete notes that turn out wrong.
- If a lesson can be enforced by a lint rule, hook, script, or permission setting, propose that instead of a note.
- Preferences that apply to every project belong in this global file, not a repo brain: propose the edit to the user instead of writing it into the repo.
- The `reflect` skill does this routing for a whole conversation; `correct` turns repeated mistakes into checks.

The brain is local by default:

- Don't stage/commit `brain/` files unless the user explicitly asks for a specific one.
- `/brain/` and `/worklogs` are ignored by the global git ignore (`~/.config/git/ignore`, managed by chezmoi), so repos don't need a `.gitignore` entry.
- Summarize useful brain content in the PR body instead of committing the files.
