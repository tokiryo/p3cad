import { useGT } from "gt-react";
import { useEffect, type RefObject } from "react";
import { closeOpenPopups } from "../components/ui/open-popups";
import { useStableCallback } from "../hooks/useStableCallback";
import { useTheme } from "../hooks/useTheme";
import { useP3CadStore } from "./p3cadStore";

export interface CadPage {
  title: string;
  startPageVisible: boolean;
  spaceKey: string;
  open: boolean;
  docked: boolean;
  top: number;
}

export interface CadSendShotsPayload {
  spaceKey: string;
  note: string;
  shots: ReadonlyArray<{ screenshotId: string; annotatedDataUrl: string }>;
}

interface CadViewportFrameProps {
  iframeRef: RefObject<HTMLIFrameElement | null>;
  page: CadPage;
  chatRunning: boolean;
  modalOpen: boolean;
  onPageChange: (page: CadPage) => void;
  onOpenSettings: () => void;
  onSendShots: (payload: CadSendShotsPayload) => void;
}

export function CadViewportFrame({
  iframeRef,
  page,
  chatRunning,
  modalOpen,
  onPageChange,
  onOpenSettings,
  onSendShots,
}: CadViewportFrameProps) {
  const gt = useGT();
  const { resolvedTheme } = useTheme();
  const phoneFrameLimit = useP3CadStore((s) => s.phoneFrameLimit);
  const post = useStableCallback((msg: Record<string, unknown>) => {
    iframeRef.current?.contentWindow?.postMessage(msg, window.location.origin);
  });

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- the WebGL loop runs in the viewer iframe.
  useEffect(() => {
    post({ type: "p3cad:phone-frame-limit", fps: phoneFrameLimit });
  }, [phoneFrameLimit, post]);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- the viewer has its own document and toolbar
  useEffect(() => {
    post({ type: "p3cad:theme", theme: resolvedTheme });
  }, [resolvedTheme, post]);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- reflect the bound thread's activity on the viewer's Chat button
  useEffect(() => {
    post({ type: "p3cad:chat-state", spaceKey: page.spaceKey, running: chatRunning });
  }, [page.spaceKey, chatRunning, post]);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- forward viewer shortcuts while focus is in T3
  useEffect(() => {
    if (modalOpen) return;
    const handleKey = (event: KeyboardEvent) => {
      const { key, code, metaKey, ctrlKey, shiftKey, altKey } = event;
      if (altKey || !(ctrlKey || metaKey)) return;
      if (
        !(ctrlKey && key === "Tab") &&
        !(shiftKey ? code === "Backslash" || key === "[" || key === "]" : /^[jtow1-9]$/i.test(key))
      )
        return;
      event.preventDefault();
      event.stopImmediatePropagation();
      post({ type: "p3cad:shortcut", key: { key, code, metaKey, ctrlKey, shiftKey } });
    };
    window.addEventListener("keydown", handleKey, true);
    return () => window.removeEventListener("keydown", handleKey, true);
  }, [modalOpen, post]);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- listen only to this mounted viewer frame
  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      if (
        event.origin !== window.location.origin ||
        !iframeRef.current ||
        event.source !== iframeRef.current.contentWindow
      )
        return;
      const data = event.data;
      if (
        data?.type === "p3cad:active" &&
        typeof data.spaceKey === "string" &&
        Number.isFinite(data.top)
      ) {
        onPageChange({
          title: typeof data.title === "string" ? data.title : "",
          startPageVisible: data.startPageVisible === true,
          spaceKey: data.spaceKey,
          open: Boolean(data.open),
          docked: Boolean(data.docked),
          top: data.top,
        });
      } else if (data?.type === "p3cad:outside-press") {
        closeOpenPopups();
      } else if (data?.type === "p3cad:open-settings") {
        onOpenSettings();
      } else if (
        data?.type === "p3cad:send-shots" &&
        typeof data.spaceKey === "string" &&
        data.spaceKey &&
        Array.isArray(data.shots)
      ) {
        onSendShots(data);
      }
    };
    window.addEventListener("message", handleMessage);
    return () => window.removeEventListener("message", handleMessage);
  }, [iframeRef, onPageChange, onOpenSettings, onSendShots]);

  return (
    // oxlint-disable-next-line react/iframe-missing-sandbox -- same-origin viewer uses authenticated CAD endpoints
    <iframe
      ref={iframeRef}
      src="/cad-viewport.html"
      title={gt`p3cad 3D viewport`}
      className="block h-full w-full border-0 bg-cad-surface"
      onLoad={() => {
        post({ type: "p3cad:phone-frame-limit", fps: phoneFrameLimit });
        post({ type: "p3cad:theme", theme: resolvedTheme });
        post({ type: "p3cad:request-tabs" });
      }}
    />
  );
}
