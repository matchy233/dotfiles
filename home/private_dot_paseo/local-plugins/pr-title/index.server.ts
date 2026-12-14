import type { PluginServerContext } from "@getpaseo/plugin/server";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { z } from "zod";

const run = promisify(execFile);
const lastPullRequest = "pr-title.url";
const openPullRequest = z.object({
  state: z.literal("OPEN"),
  number: z.number().int().positive(),
  title: z.string().trim().min(1),
  url: z.string().url(),
});

async function currentPullRequest(cwd: string, signal: AbortSignal) {
  try {
    const { stdout } = await run("gh", ["pr", "view", "--json", "state,number,title,url"], {
      cwd,
      signal,
      timeout: 10_000,
      windowsHide: true,
      env: { ...process.env, GH_PROMPT_DISABLED: "1" },
    });
    return openPullRequest.parse(JSON.parse(stdout));
  } catch {
    return;
  }
}

export default function contribute(server: PluginServerContext) {
  server.addHook("agent.turn.after", async ({ agent }, { paseo, signal }) => {
    if (!agent.workspaceId || agent.background) return;
    const workspace = paseo.workspaces.ref(agent.workspaceId);
    const current = await workspace.refresh();
    if (current?.projectKind !== "git" || !current.workspaceDirectory) return;
    const pr = await currentPullRequest(current.workspaceDirectory, signal);
    if (!pr || current.metadata?.[lastPullRequest] === pr.url) return;

    const title = `PR #${pr.number} · ${pr.title}`;
    if (current.name !== title) await workspace.setTitle(title);
    await workspace.setMetadata({ [lastPullRequest]: pr.url });
  });
  return () => {};
}
