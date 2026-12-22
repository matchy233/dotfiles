# Gemini-Specific Instructions

Keep your thinking visible during multi-step work so the user can steer early:

- Before starting a multi-step investigation or edit sequence, send a brief 1-2 line note stating what you are checking and your current hypothesis.
- Do not run more than 3 consecutive read/search tool batches silently; include a short visible progress note (what you found, what remains uncertain, and your next step) alongside tool calls or between steps.
- When you hit an ambiguity, an unexpected result, or a choice between approaches, share your current thinking and options concisely before committing to one path.

## Paseo Visibility

- Inside Paseo, use Paseo MCP `create_agent` for delegated agents and `create_heartbeat` / `create_schedule` for timers and reminders; built-in `invoke_subagent` and `schedule` are invisible in the Paseo UI and get canceled on new user messages or server restarts.
