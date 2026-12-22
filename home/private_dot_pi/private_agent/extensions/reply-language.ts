import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// Same rule as the Claude, Codex and Antigravity Stop hooks: reply-language.py owns it.
const HOOK = join(homedir(), ".agents", "hooks", "reply-language.py");

type Verdict = { rewrite: boolean; reason: string };
type Conversation = { user: string[]; reply: string };
type WriteCheck = { path: string; texts: string[] };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function textOf(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .flatMap((part) => (isRecord(part) && part.type === "text" && typeof part.text === "string" ? [part.text] : []))
    .join("\n");
}

function conversation(messages: readonly unknown[]): Conversation {
  const spoken = messages.filter(isRecord);
  const user = spoken.filter((m) => m.role === "user").map((m) => textOf(m.content));
  const last = spoken.findLast((m) => m.role === "assistant");
  return { user, reply: last === undefined ? "" : textOf(last.content) };
}

function writeCheckOf(toolName: string, input: Record<string, unknown>): WriteCheck | undefined {
  if (typeof input.path !== "string") return undefined;
  if (toolName === "write" && typeof input.content === "string") {
    return { path: input.path, texts: [input.content] };
  }
  if (toolName === "edit" && Array.isArray(input.edits)) {
    const texts = input.edits.flatMap((item) =>
      isRecord(item) && typeof item.newText === "string" ? [item.newText] : [],
    );
    return { path: input.path, texts };
  }
  return undefined;
}

function isVerdict(value: unknown): value is Verdict {
  return isRecord(value) && typeof value.rewrite === "boolean" && typeof value.reason === "string";
}

function parseVerdict(stdout: string): Verdict | undefined {
  try {
    const value: unknown = JSON.parse(stdout);
    return isVerdict(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

function runHook(mode: "check" | "write-check", request: unknown): Promise<Verdict | undefined> {
  return new Promise((resolve) => {
    const child = execFile("python3", ["-I", HOOK, mode], { timeout: 30_000 }, (error, stdout) =>
      resolve(error ? undefined : parseVerdict(stdout)),
    );
    child.stdin?.end(JSON.stringify(request));
  });
}

export default function (pi: ExtensionAPI) {
  let askedThisTurn = false;

  pi.on("input", async () => {
    askedThisTurn = false;
  });

  pi.on("tool_call", async (event) => {
    if (!isRecord(event.input)) return;
    const request = writeCheckOf(event.toolName, event.input);
    if (!request) return;
    const verdict = await runHook("write-check", request);
    if (verdict?.rewrite) return { block: true, reason: verdict.reason };
  });

  pi.on("agent_before_settle", async (event) => {
    if (askedThisTurn || event.continue || event.outcome !== "completed") return;
    const verdict = await runHook("check", conversation(event.context.contextMessages));
    if (!verdict?.rewrite) return;
    askedThisTurn = true;
    return {
      entries: [
        ...event.entries,
        { type: "custom_message", customType: "reply-language", content: verdict.reason, display: false },
      ],
      continue: true,
    };
  });
}
