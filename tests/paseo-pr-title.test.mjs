import assert from "node:assert/strict";
import { mock, test } from "node:test";

const gh = mock.fn();
mock.module("node:child_process", { exports: { execFile: gh } });
const { default: contribute } = await import("../home/private_dot_paseo/local-plugins/pr-title/index.server.ts");

function workspace({ archived = false } = {}) {
  let after;
  contribute({
    addHook(event, handler) {
      assert.equal(event, "agent.turn.after");
      after = handler;
    },
  });
  const state = { projectKind: "git", workspaceDirectory: "checkout", name: "feature", metadata: {} };
  const handle = {
    refresh: async () => archived ? null : state,
    setTitle: mock.fn(async title => { state.name = title; }),
    setMetadata: async patch => Object.assign(state.metadata ??= {}, patch),
  };
  const paseo = { workspaces: { ref(id) {
    assert.equal(id, "workspace");
    return handle;
  } } };
  async function finish(pr, agent = {}) {
    gh.mock.mockImplementation((file, args, options, callback) => {
      callback(pr instanceof Error ? pr : null, { stdout: JSON.stringify(pr) });
    });
    await after({ agent: { workspaceId: "workspace", ...agent } }, { paseo });
  }
  return { state, finish, setTitle: handle.setTitle };
}

const open = { state: "OPEN", number: 42, title: "修复登录", url: "https://github.com/example/app/pull/42" };

test("a new PR names the workspace once, leaving a later manual name intact", async () => {
  const { state, finish, setTitle } = workspace();
  delete state.metadata;
  await finish(open);
  assert.equal(state.name, "PR #42 · 修复登录");
  const [file, args, options] = gh.mock.calls.at(-1).arguments;
  assert.equal(file, "gh");
  assert.deepEqual(args, ["pr", "view", "--json", "state,number,title,url"]);
  assert.equal(options.cwd, state.workspaceDirectory);
  assert.equal(options.windowsHide, true);
  state.name = "Release";
  await finish(open);
  assert.equal(state.name, "Release");
  assert.equal(setTitle.mock.callCount(), 1);
  await finish({ ...open, number: 43, url: "https://github.com/example/app/pull/43" });
  assert.equal(state.name, "PR #43 · 修复登录");
});

test("closed, missing and invalid PRs leave the workspace unchanged", async () => {
  const { finish, state, setTitle } = workspace();
  for (const result of [new Error("no PR"), { ...open, state: "MERGED" }, { ...open, title: "" }, null]) {
    await finish(result);
  }
  assert.equal(setTitle.mock.callCount(), 0);
  assert.deepEqual(state.metadata, {});
});

test("background agents and non-Git workspaces do not contact GitHub", async () => {
  const { finish, state } = workspace();
  gh.mock.resetCalls();
  await workspace({ archived: true }).finish(open);
  await finish(open, { background: true });
  await finish(open, { workspaceId: null });
  state.projectKind = "directory";
  await finish(open);
  assert.equal(gh.mock.callCount(), 0);
});
