import { readFile } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

type ModelIdentity = Pick<NonNullable<ExtensionContext["model"]>, "provider" | "id">;

interface ModelRule {
  readonly filename: string;
  readonly matches: (model: ModelIdentity) => boolean;
}

const MODEL_RULES: readonly ModelRule[] = [
  {
    filename: "deepseek.md",
    matches: (model) =>
      model.provider.toLowerCase().includes("deepseek") ||
      model.id.toLowerCase().includes("deepseek"),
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
  const unseen = additions.filter((block) => !systemPrompt.includes(block));
  if (unseen.length === 0) return undefined;
  return [systemPrompt, ...unseen].join("\n\n");
}

export default function (pi: ExtensionAPI) {
  pi.on("before_agent_start", async (event, ctx) => {
    if (!ctx.model) return;
    const filenames = matchingInstructionFiles(ctx.model);
    if (filenames.length === 0) return;

    const instructionsDir = join(homedir(), ".pi", "agent", "instructions");
    const blocks = await Promise.all(
      filenames.map((name) => readInstructionFile(join(instructionsDir, name))),
    );
    const updated = appendUniqueInstructions(event.systemPrompt, blocks);
    if (updated === undefined) return;
    return { systemPrompt: updated };
  });
}
