import { execFile } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const HOOK = join(homedir(), ".agents", "hooks", "check-publish.py");

type BlockResult = { block: true; reason: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isBlockResult(value: unknown): value is BlockResult {
  return isRecord(value) && value.block === true && typeof value.reason === "string";
}

function parseBlockResult(stdout: string): BlockResult | undefined {
  if (!stdout.trim()) return undefined;
  try {
    const value: unknown = JSON.parse(stdout);
    return isBlockResult(value) ? value : undefined;
  } catch {
    return undefined;
  }
}

function checkPublish(request: {
  tool_name: "bash" | "powershell";
  tool_input: { command: string };
  cwd: string;
}): Promise<BlockResult | undefined> {
  return new Promise((resolve) => {
    const child = execFile("python3", ["-I", HOOK, "pi"], { timeout: 30_000 }, (error, stdout) =>
      resolve(error ? undefined : parseBlockResult(stdout)),
    );
    child.stdin?.end(JSON.stringify(request));
  });
}

export default function (pi: ExtensionAPI) {
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== "bash" && event.toolName !== "powershell") return;
    if (!isRecord(event.input) || typeof event.input.command !== "string") return;
    return checkPublish({
      tool_name: event.toolName,
      tool_input: { command: event.input.command },
      cwd: ctx.cwd,
    });
  });
}
