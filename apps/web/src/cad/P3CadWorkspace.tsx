import { scopeProjectRef, scopedThreadKey } from "@t3tools/client-runtime/environment";
import { useNavigate } from "@tanstack/react-router";
import { useGT } from "gt-react";
import { SettingsIcon } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { SharedTooltipTrigger } from "../components/ui/shared-tooltip";
import {
  useComposerDraftStore,
  type ComposerImageAttachment,
  type ComposerThreadTarget,
  type DraftId,
} from "../composerDraftStore";
import { pickHomeProject } from "../homeDraft";
import { useStableCallback } from "../hooks/useStableCallback";
import { newDraftId, newThreadId } from "../lib/utils";
import {
  readProjects,
  readThreadShell,
  useProjects,
  useQuietThreadShell,
  useVisibleThreadShells,
} from "../state/entities";
import { useConnectedEnvironmentIds, usePrimaryEnvironment } from "../state/environments";
import { buildThreadRouteParams, type ThreadRouteTarget } from "../threadRoutes";
import { CadDocumentContext } from "./CadDocumentContext";
import { CadViewportFrame, type CadSendShotsPayload, type CadPage } from "./CadViewportFrame";
import { useP3CadStore } from "./p3cadStore";

function dataUrlToPngFile(dataUrl: string, fileName: string): File | null {
  const commaIdx = dataUrl.indexOf(",");
  if (commaIdx < 0) return null;
  const header = dataUrl.slice(0, commaIdx);
  const b64 = dataUrl.slice(commaIdx + 1);
  const mimeMatch = /^data:([^;]+);base64$/i.exec(header);
  const mimeType = mimeMatch?.[1] ?? "image/png";
  const binStr = atob(b64);
  const bytes = new Uint8Array(binStr.length);
  for (let i = 0; i < binStr.length; i += 1) {
    bytes[i] = binStr.charCodeAt(i);
  }
  return new File([bytes], fileName, { type: mimeType });
}

export function P3CadWorkspace({
  chatContent,
  shownTarget: route,
  modalOpen,
}: {
  chatContent: ReactNode;
  shownTarget: ThreadRouteTarget | null;
  modalOpen: boolean;
}) {
  const gt = useGT();
  const navigate = useNavigate();
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [page, setPage] = useState<CadPage>({
    title: "",
    spaceKey: "",
    open: false,
    docked: false,
    top: 0,
  });
  const activeBinding = useP3CadStore((s) => s.spaceBindings[page.spaceKey]);
  const bind = useP3CadStore((s) => s.bind);
  const projects = useProjects();
  const threads = useVisibleThreadShells();
  const primary = usePrimaryEnvironment();
  const connectedIds = useConnectedEnvironmentIds();

  const draftId = activeBinding?.draftId;
  const draft = useComposerDraftStore((s) => (draftId ? s.getDraftSession(draftId) : null));
  const promoted = useComposerDraftStore((s) =>
    draftId ? s.getPromotedDraftRedirect(draftId) : null,
  );
  const ref = promoted ?? draft?.promotedTo ?? activeBinding?.threadRef ?? null;
  const boundThreadShell = useQuietThreadShell(ref);
  const chatRunning = boundThreadShell?.latestRun?.status === "running";
  const routeMatches =
    route?.kind === "draft"
      ? route.draftId === draftId
      : route?.kind === "server" &&
        ref &&
        scopedThreadKey(route.threadRef) === scopedThreadKey(ref);

  const showComposer = page.open || page.docked;
  const dockReady = Boolean(page.docked && routeMatches);
  const floating = page.open && (routeMatches || !projects.length);
  const pane = useRef<HTMLDivElement>(null);
  const fromRect = useRef<DOMRect | null>(null);
  const handlePageChange = useStableCallback((next: CadPage) => {
    if (
      next.spaceKey === page.spaceKey &&
      ((dockReady && next.open) || (floating && next.docked)) &&
      !window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      fromRect.current =
        pane.current?.querySelector("[data-chat-composer-stack]")?.getBoundingClientRect() ?? null;
    }
    setPage(next);
  });

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- measure the new T3 layout before paint and move its live composer from the last visible position
  useLayoutEffect(() => {
    const before = fromRect.current;
    fromRect.current = null;
    if (!before || !(floating || dockReady)) return;
    const stack = pane.current?.querySelector<HTMLElement>("[data-chat-composer-stack]");
    if (!stack) return;
    const after = stack.getBoundingClientRect();
    if (!before.width || !after.width || !before.height || !after.height) return;
    const dx = before.left - after.left;
    const dy = before.top - after.top;
    const scale = `scale(${before.width / after.width}, ${before.height / after.height})`;
    const duration = floating ? 380 : 310;
    const motion = stack.animate(
      [
        { transform: `translate(${dx}px, ${dy}px) ${scale}`, transformOrigin: "0 0" },
        { transform: "none", transformOrigin: "0 0" },
      ],
      { duration, easing: "cubic-bezier(.22, .78, .22, 1)" },
    );
    const headline = stack.querySelector("h1")?.animate([{ opacity: 0 }, { opacity: 1 }], {
      delay: 90,
      duration: 220,
      fill: "backwards",
      easing: "ease-out",
    });
    return () => {
      motion.cancel();
      headline?.cancel();
    };
  }, [floating, dockReady]);

  const capture = useStableCallback(() => {
    iframeRef.current?.contentWindow?.focus();
    iframeRef.current?.contentWindow?.postMessage(
      { type: "p3cad:capture", spaceKey: page.spaceKey },
      window.location.origin,
    );
  });
  const openChat = useStableCallback(() => {
    iframeRef.current?.contentWindow?.postMessage(
      { type: "p3cad:open-chat", spaceKey: page.spaceKey },
      window.location.origin,
    );
  });

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- promotion can finish after the viewer has switched to another document
  useEffect(
    () =>
      useComposerDraftStore.subscribe((next, previous) => {
        if (next.promotedDraftRedirects === previous.promotedDraftRedirects) return;
        const { spaceBindings, bind } = useP3CadStore.getState();
        for (const [key, binding] of Object.entries(spaceBindings)) {
          const threadRef = binding.draftId && next.promotedDraftRedirects[binding.draftId];
          if (threadRef) bind(key, { draftId: null, threadRef });
        }
      }),
    [],
  );

  const resolveSpace = useStableCallback((spaceKey: string): ComposerThreadTarget | null => {
    const existing = useP3CadStore.getState().spaceBindings[spaceKey];
    const draftStore = useComposerDraftStore.getState();
    if (existing?.draftId) {
      const redirect = draftStore.getPromotedDraftRedirect(existing.draftId);
      if (redirect) {
        bind(spaceKey, { draftId: null, threadRef: redirect });
        return redirect;
      }
      if (draftStore.getDraftSession(existing.draftId)) return existing.draftId;
    }
    if (existing?.threadRef && !readThreadShell(existing.threadRef)?.deletedAt) {
      return existing.threadRef;
    }

    const homeProject = pickHomeProject({
      projects: readProjects(),
      threads,
      connectedEnvironmentIds: connectedIds,
      primary,
    });
    if (!homeProject) {
      return null;
    }

    const projectRef = scopeProjectRef(homeProject.environmentId, homeProject.id);
    const draftId: DraftId = newDraftId();
    const threadId = newThreadId();
    draftStore.setLogicalProjectDraftThreadId(`p3cad:${spaceKey}`, projectRef, draftId, {
      threadId,
      createdAt: new Date().toISOString(),
      branch: null,
      worktreePath: null,
      envMode: "local",
    });
    draftStore.applyStickyState(draftId);
    bind(spaceKey, { draftId, threadRef: null });
    return draftId;
  });

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- route the real T3 composer to the document selected in the viewer
  useEffect(() => {
    if (!showComposer || modalOpen || !page.spaceKey || routeMatches || !projects.length) return;
    const target = resolveSpace(page.spaceKey);
    if (!target) return;
    if (typeof target === "string") {
      void navigate({ to: "/draft/$draftId", params: { draftId: target }, replace: true });
    } else {
      void navigate({
        to: "/$environmentId/$threadId",
        params: buildThreadRouteParams(target),
        replace: true,
      });
    }
  }, [
    page.spaceKey,
    showComposer,
    modalOpen,
    projects.length,
    routeMatches,
    resolveSpace,
    navigate,
  ]);

  const handleOpenSettings = useStableCallback(() => {
    void navigate({ to: "/settings/general" });
  });

  const handleSendShots = useStableCallback((payload: CadSendShotsPayload) => {
    const target = resolveSpace(payload.spaceKey);
    if (!target) return;
    const draftStore = useComposerDraftStore.getState();
    const images: ComposerImageAttachment[] = [];
    for (let i = 0; i < payload.shots.length; i += 1) {
      const shot = payload.shots[i];
      if (!shot) continue;
      const fileName = `${shot.screenshotId || `p3cad_shot_${i + 1}`}.png`;
      const file = dataUrlToPngFile(shot.annotatedDataUrl, fileName);
      if (!file) continue;
      images.push({
        type: "image",
        id: `p3cad-${shot.screenshotId}-${Date.now()}-${i}`,
        name: fileName,
        mimeType: file.type,
        sizeBytes: file.size,
        previewUrl: URL.createObjectURL(file),
        file,
      });
    }

    if (images.length > 0) {
      draftStore.addImages(target, images, { allowDuplicates: true });
    }

    const cadBlock = payload.note.trim();
    if (cadBlock) {
      const existingPrompt = draftStore.getComposerDraft(target)?.prompt.trim() ?? "";
      const nextPrompt = existingPrompt ? `${existingPrompt}\n\n${cadBlock}` : `${cadBlock}\n`;
      draftStore.setPrompt(target, nextPrompt);
    }
  });

  return (
    <div
      data-p3cad-workspace=""
      className="relative h-dvh min-w-0 flex-1 overflow-hidden bg-cad-bar text-cad-foreground"
    >
      <CadViewportFrame
        iframeRef={iframeRef}
        page={page}
        chatRunning={chatRunning}
        modalOpen={modalOpen}
        onPageChange={handlePageChange}
        onOpenSettings={handleOpenSettings}
        onSendShots={handleSendShots}
      />
      {showComposer ? (
        <div className="absolute left-[26.5px] z-40" style={{ top: page.top - 37.5 }}>
          <SharedTooltipTrigger
            label={gt`Settings`}
            side="bottom"
            render={
              <button
                type="button"
                onClick={handleOpenSettings}
                aria-label={gt`Settings`}
                className="flex size-[31px] items-center justify-center rounded-lg text-muted-foreground hover:bg-cad-elevated hover:text-foreground"
              >
                <SettingsIcon className="size-[18px]" />
              </button>
            }
          />
        </div>
      ) : null}
      {dockReady || floating ? (
        <div
          aria-hidden="true"
          data-p3cad-glass=""
          className="pointer-events-none absolute motion-safe:transition-opacity motion-safe:duration-300"
          style={{ top: `calc(${page.top}px + var(--cad-bar-gap))`, opacity: floating ? 1 : 0 }}
        />
      ) : null}
      {modalOpen || dockReady || floating ? (
        <div
          ref={pane}
          data-p3cad-chat-pane={floating ? "floating" : dockReady ? "dock" : "settings"}
          className="absolute flex min-h-0 flex-col overflow-hidden"
          style={
            floating || dockReady ? { top: `calc(${page.top}px + var(--cad-bar-gap))` } : undefined
          }
        >
          <CadDocumentContext value={{ title: page.title, docked: dockReady, capture, openChat }}>
            {chatContent}
          </CadDocumentContext>
        </div>
      ) : null}
    </div>
  );
}
