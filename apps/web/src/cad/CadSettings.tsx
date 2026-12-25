import { AuthOrchestrationOperateScope } from "@t3tools/contracts/auth";
import { Link, useNavigate } from "@tanstack/react-router";
import { T, useGT, useMessages, Var } from "gt-react";
import {
  ArrowLeftIcon,
  BotIcon,
  CheckIcon,
  ChevronRightIcon,
  ChevronsRightIcon,
  DownloadIcon,
  MessageSquareIcon,
  MicIcon,
  MonitorIcon,
  MoonIcon,
  PlugIcon,
  ServerIcon,
  SettingsIcon,
  SlidersHorizontalIcon,
  SunIcon,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { SETTINGS_NAV_LABELS } from "../components/settings/settingsSearch";
import {
  SettingsPageContainer,
  SettingsRow,
  SettingsSection,
} from "../components/settings/settingsLayout";
import {
  AlertDialog,
  AlertDialogClose,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogPopup,
  AlertDialogTitle,
} from "../components/ui/alert-dialog";
import { Button, InlineButton } from "../components/ui/button";
import { useTheme } from "../hooks/useTheme";
import { workspaceAreaProps } from "../lib/workspaceFocus";
import { usePrimaryEnvironmentId } from "../state/environments";
import { useEnvironmentScope } from "../state/session";

const sections = [
  ["/settings/general", SlidersHorizontalIcon],
  ["/settings/chat", MessageSquareIcon],
  ["/settings/voice", MicIcon],
  ["/settings/providers", BotIcon],
  ["/settings/tools", PlugIcon],
  ["/settings/connections", ServerIcon],
] as const;

export function SettingsModeLink({ toT3 }: { toT3: boolean }) {
  const gt = useGT();
  const navigate = useNavigate();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const label = `${toT3 ? "T3" : "p3cad"} ${gt`Settings`}`;
  const Icon = toT3 ? SettingsIcon : ArrowLeftIcon;
  const className =
    "flex h-9 w-full items-center justify-center gap-2.5 rounded-lg text-sm text-muted-foreground hover:bg-foreground/5 hover:text-foreground md:justify-start md:px-3";
  const content = (
    <>
      <Icon className="size-4 shrink-0" />
      <span className="truncate max-md:sr-only">{label}</span>
      {toT3 && <ChevronRightIcon className="ms-auto size-3.5 opacity-60 max-md:hidden" />}
    </>
  );
  return (
    <div className="mt-auto shrink-0 border-t pt-2">
      {toT3 ? (
        <>
          <button
            type="button"
            aria-label={label}
            className={className}
            aria-haspopup="dialog"
            onClick={() => setConfirmOpen(true)}
          >
            {content}
          </button>
          <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
            <AlertDialogPopup initialFocus={cancelRef}>
              <AlertDialogHeader>
                <AlertDialogTitle>{gt`Open T3 Settings?`}</AlertDialogTitle>
                <AlertDialogDescription>
                  {gt`p3cad is in beta. Some T3 settings haven’t been fully tested in p3cad.`}
                  <span className="mt-3 block">
                    {gt`Change settings at your own risk. If you encounter an error, please reset your settings to their defaults and report the problem in a GitHub issue.`}
                  </span>
                  <span className="mt-3 block">
                    <InlineButton
                      render={
                        <a
                          href="https://github.com/tokiryo/p3cad/issues/new"
                          target="_blank"
                          rel="noopener noreferrer"
                        />
                      }
                    >
                      <ChevronsRightIcon className="size-4 text-info-foreground" />
                      GitHub
                    </InlineButton>
                  </span>
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter variant="bare">
                <AlertDialogClose
                  ref={cancelRef}
                  render={<Button variant="outline" />}
                >{gt`No`}</AlertDialogClose>
                <AlertDialogClose
                  render={<Button />}
                  onClick={() =>
                    void navigate({ to: "/settings/general", search: { t3: true }, replace: true })
                  }
                >
                  {gt`Yes`}
                </AlertDialogClose>
              </AlertDialogFooter>
            </AlertDialogPopup>
          </AlertDialog>
        </>
      ) : (
        <Link
          to="/settings/general"
          search={{ t3: undefined }}
          replace
          aria-label={label}
          className={className}
        >
          {content}
        </Link>
      )}
    </div>
  );
}

export function CadSettingsNav({ pathname }: { pathname: string }) {
  const gt = useGT();
  const m = useMessages();
  return (
    <nav
      {...workspaceAreaProps("settings-nav", 0, gt`Settings sections`)}
      className="flex w-14 shrink-0 flex-col gap-1 overflow-y-auto border-e bg-sidebar p-2 md:w-48 md:p-3"
    >
      <div className="flex h-10 shrink-0 items-center justify-center gap-2.5 font-semibold tracking-tight md:mb-4 md:justify-start md:px-2">
        <img src="/apple-touch-icon.png" alt="" className="size-7 shrink-0" />
        <span className="max-md:sr-only">p3cad</span>
      </div>
      {sections.map(([to, Icon]) => (
        <Link
          key={to}
          to={to}
          replace
          preload="intent"
          preloadDelay={0}
          data-selected={pathname === to || undefined}
          className="cad-settings-link flex h-9 shrink-0 items-center justify-center gap-2.5 rounded-lg text-sm text-muted-foreground hover:bg-foreground/5 hover:text-foreground md:justify-start md:px-3"
        >
          <Icon className="size-4 shrink-0" />
          <span className="truncate max-md:sr-only">{m(SETTINGS_NAV_LABELS[to])}</span>
        </Link>
      ))}
      <SettingsModeLink toT3 />
    </nav>
  );
}

export interface ImportStatus {
  t3Code: {
    available: boolean;
    sameAsCurrent: boolean;
    providerCount: number;
    mcpServerNames: string[];
  };
  currentMcpServers: string[];
}

async function readImportStatus(signal?: AbortSignal) {
  const response = await fetch("/api/cad-meta/t3-import", { signal: signal ?? null });
  if (!response.ok) throw new Error(response.statusText);
  return (await response.json()) as ImportStatus;
}

export function CadGeneralSettings({
  status,
  setStatus,
}: {
  status: ImportStatus | null;
  setStatus: (status: ImportStatus) => void;
}) {
  const gt = useGT();
  const { appearanceMode, setAppearanceMode } = useTheme();
  const canImport = useEnvironmentScope(usePrimaryEnvironmentId(), AuthOrchestrationOperateScope);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [imported, setImported] = useState(false);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- read the local bridge configuration when the settings page opens
  useEffect(() => {
    const controller = new AbortController();
    void readImportStatus(controller.signal)
      .then(setStatus)
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [setStatus]);

  const update = async (fromT3: boolean) => {
    setPending(true);
    setFailed(false);
    try {
      const result = await fetch("/api/cad-meta/t3-import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          importProviders: fromT3,
          importMcpServers: fromT3,
          registerPlasticityMcp: true,
        }),
      });
      if (!result.ok) throw new Error(result.statusText);
      setStatus(await readImportStatus());
      if (fromT3) setImported(true);
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  };
  const ready =
    status?.currentMcpServers.includes("plasticity-codemode") &&
    status.currentMcpServers.includes("p3cad-viewer");
  const source = status?.t3Code;
  const themes = [
    ["system", MonitorIcon, gt`System`],
    ["light", SunIcon, gt`Light`],
    ["dark", MoonIcon, gt`Dark`],
  ] as const;

  return (
    <SettingsPageContainer>
      <SettingsSection title={gt`Appearance`} variant="plain">
        <div className="grid grid-cols-3 gap-2 sm:gap-4">
          {themes.map(([mode, Icon, label]) => (
            <button
              type="button"
              key={mode}
              className="cad-theme-choice"
              aria-pressed={appearanceMode === mode}
              onClick={() => setAppearanceMode(mode)}
            >
              <span aria-hidden="true" className="cad-theme-preview" data-mode={mode}>
                <span />
              </span>
              <span className="flex items-center justify-center gap-1.5 py-2 text-xs sm:text-sm">
                <Icon className="size-4 max-sm:hidden" />
                {label}
              </span>
            </button>
          ))}
        </div>
      </SettingsSection>
      <SettingsSection title={gt`Connections`}>
        <SettingsRow
          title={gt`Plasticity MCP`}
          control={
            !status && !failed ? null : ready ? (
              <span className="flex items-center gap-1.5 text-sm text-info-foreground">
                <CheckIcon className="size-4" />
                {gt`Registered`}
              </span>
            ) : (
              <Button
                size="sm"
                disabled={!status || pending || !canImport}
                onClick={() => void update(false)}
              >{gt`Set up`}</Button>
            )
          }
        />
        <SettingsRow
          title="T3 Code"
          description={
            source?.available ? (
              <T>
                <Var>{source.providerCount}</Var> providers,{" "}
                <Var>{source.mcpServerNames.length}</Var> MCP servers
              </T>
            ) : status ? (
              gt`Not detected`
            ) : (
              <span aria-hidden className="block h-[1.5em]" />
            )
          }
          control={
            <Button
              size="sm"
              variant="outline"
              disabled={pending || !source?.available || source.sameAsCurrent || !canImport}
              onClick={() => void update(true)}
            >
              {imported ? <CheckIcon /> : <DownloadIcon />}
              {imported ? gt`Imported` : gt`Import`}
            </Button>
          }
        />
      </SettingsSection>
      {failed && (
        <div role="alert" className="flex items-center gap-2 text-sm text-destructive">
          {gt`Could not load settings.`}
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              void readImportStatus()
                .then((next) => {
                  setStatus(next);
                  setFailed(false);
                })
                .catch(() => setFailed(true))
            }
          >{gt`Refresh`}</Button>
        </div>
      )}
    </SettingsPageContainer>
  );
}
