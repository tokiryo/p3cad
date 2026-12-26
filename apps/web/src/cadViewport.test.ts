import * as NodeVM from "node:vm";
import { expect, it } from "vite-plus/test";
import viewport from "../cad-viewport.html?raw";

// Exercise the inline viewport code without initializing WebGL.
function viewportFunction(name: string) {
  const match = viewport.match(
    new RegExp(`^      (?:async )?function ${name}\\([\\s\\S]*?^      }`, "m"),
  );
  if (!match) throw new Error(`Missing viewport function ${name}`);
  return match[0];
}

it.each([false, true])(
  "resyncs the originating tab after a lost visibility POST (switch=%s)",
  async (switchTab) => {
    const tab = { id: "A", isLive: true, revision: "r1", chatKey: "A", documentId: "A" };
    const other = { id: "B", isLive: true, revision: "r2" };
    const request = Promise.withResolvers<Response>();
    const polls: URLSearchParams[] = [];
    const state = {
      tabs: [tab, other],
      activeTabId: tab.id,
      currentRevision: tab.revision,
      currentProjectId: "live",
      currentGeometryFingerprint: "g",
      treeNodeById: new Map([["body", { bodyId: 1, selfVisible: false }]]),
      liveVisMutationCount: 0,
      livePollInFlight: false,
      isFrozen: false,
      tabOverviewOpen: false,
      document: { visibilityState: "visible" },
      URLSearchParams,
      cadFetch(url: string) {
        if (url.endsWith("/visibility")) return request.promise;
        polls.push(new URL(url, "http://localhost").searchParams);
        return Promise.resolve(Response.json({ ok: true, changed: false }));
      },
    };
    const context = NodeVM.createContext(state);
    NodeVM.runInContext(viewportFunction("syncLiveVisibilityToPlasticity"), context);
    NodeVM.runInContext(viewportFunction("pollActiveLiveSync"), context);
    const mutation = NodeVM.runInContext(
      'syncLiveVisibilityToPlasticity(new Map([["body", true]]))',
      context,
    );
    if (switchTab) {
      state.activeTabId = other.id;
      state.currentRevision = other.revision;
    }
    request.reject(new TypeError("Failed to fetch"));
    await mutation;
    expect(state.currentRevision).toBe(switchTab ? "r2" : "");
    expect(other.revision).toBe("r2");
    expect(tab.revision).toBe("");
    state.activeTabId = tab.id;
    state.currentRevision = tab.revision;
    await NodeVM.runInContext("pollActiveLiveSync()", context);
    expect(polls[0]?.get("known_revision")).toBe("");
  },
);

it("sends each queued screenshot with its captured document and version", async () => {
  const posted: unknown[] = [];
  const state = {
    tabs: [{ id: "B", chatKey: "file:B", projectId: "live", version: "cB", closed: true }],
    activeTabId: "B",
    currentVersion: "cB",
    LEGACY_PROJECT_ID: "legacy",
    isSending: false,
    isFrozen: false,
    partContexts: [],
    queuedShots: [
      {
        projectId: "live",
        version: "cA",
        revision: "rA",
        contentRevision: "cA",
        documentId: "A",
        filePath: "/A.plasticity",
        annotatedDataUrl: "data:image/png;base64,iVBORw0KGgo=",
      },
    ],
    inlineTextEditor: { classList: { contains: () => false } },
    sendBtn: { classList: { add() {}, remove() {} } },
    emitTabsToParent() {},
    cadFetch(_url: string, init: { body: string }) {
      posted.push(JSON.parse(init.body));
      return Promise.resolve(Response.json({ screenshot_id: "saved" }));
    },
  };
  const context = NodeVM.createContext(state);
  NodeVM.runInContext(viewportFunction("handleSend"), context);
  await NodeVM.runInContext("handleSend()", context);
  expect(posted[0]).toMatchObject({
    document_id: "A",
    file_path: "/A.plasticity",
    version: "cA",
    revision: "rA",
    content_revision: "cA",
  });
});
