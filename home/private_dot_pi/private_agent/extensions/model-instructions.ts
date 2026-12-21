import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

type ModelIdentity = Pick<NonNullable<ExtensionContext["model"]>, "provider" | "id">;

interface ModelRule {
  readonly filename: string;
  readonly matches: (model: ModelIdentity) => boolean;
}

function matchesProviderOrId(model: ModelIdentity, tokens: readonly string[]): boolean {
  const target = `${model.provider}\n${model.id}`.toLowerCase();
  return tokens.some((token) => target.includes(token));
}

const MODEL_RULES: readonly ModelRule[] = [
  {
    filename: "claude.md",
    matches: (model) => matchesProviderOrId(model, ["anthropic", "claude"]),
  },
  {
    filename: "openai.md",
    matches: (model) => matchesProviderOrId(model, ["openai", "codex", "gpt"]),
  },
  {
    filename: "gemini.md",
    matches: (model) => matchesProviderOrId(model, ["google", "gemini"]),
  },
  {
    filename: "deepseek.md",
    matches: (model) => matchesProviderOrId(model, ["deepseek"]),
  },
];

async function readInstructionFile(path: string): Promise<string> {
  try {
    return (await readFile(path, "utf-8")).replace(/\r\n/g, "\n").trim();
  } catch {
    return "";
  }
}

export function matchingInstructionFiles(
  model: ModelIdentity,
  rules: readonly ModelRule[] = MODEL_RULES,
): string[] {
  return rules.filter((rule) => rule.matches(model)).map((rule) => rule.filename);
}

export function appendUniqueInstructions(
  systemPrompt: string,
  additions: readonly string[],
): string | undefined {
  const unseen = additions.filter((block) => block.length > 0 && !systemPrompt.includes(block));
  if (unseen.length === 0) return undefined;
  return [systemPrompt, ...unseen].join("\n\n");
}

export default function (pi: ExtensionAPI) {
  pi.on("before_agent_start", async (event, ctx) => {
    if (!ctx.model) return;
    const filenames = matchingInstructionFiles(ctx.model);
    if (filenames.length === 0) return;

    const instructionsDir = join(homedir(), ".agents", "providers");
    const blocks = await Promise.all(
      filenames.map((name) => readInstructionFile(join(instructionsDir, name))),
    );
    const updated = appendUniqueInstructions(event.systemPrompt, blocks);
    if (updated === undefined) return;
    return { systemPrompt: updated };
  });
}
