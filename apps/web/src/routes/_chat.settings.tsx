import { workspaceAreaProps } from "../lib/workspaceFocus";
import {
  Outlet,
  createFileRoute,
  retainSearchParams,
  useLocation,
  useRouter,
} from "@tanstack/react-router";
import {
  CadSettingsNav,
  CadGeneralSettings,
  CadPhoneSettings,
  CadPhoneSettingsTitle,
  SettingsModeLink,
  type ImportStatus,
} from "../cad/CadSettings";
import { PHONE_DISPLAY_QUERY } from "../cad/cadFrameRate";
import { useMediaQuery } from "../hooks/useMediaQuery";
import type { SettingsScopeSearch } from "../components/settings/settingsScope";
import { CadSettingsContext } from "../cad/CadSettingsContext";
import { CadDocumentContext } from "../cad/CadDocumentContext";
import { use, useState, type ReactNode } from "react";
import { T, useGT, useMessages, Var } from "gt-react";
import { RotateCcwIcon } from "lucide-react";
import { Button } from "../components/ui/button";
import {
  CompactChatSettingsPanel,
  useSettingsRestore,
} from "../components/settings/SettingsPanels";

import { AppRouteModal, AppRouteModalClose } from "../components/AppRouteModal";
import { SettingsBreadcrumb } from "../components/settings/SettingsBreadcrumb";
import { SettingsSidebarNav } from "../components/settings/SettingsSidebarNav";
import {
  SettingsScopeProvider,
  useSettingsScope,
} from "../components/settings/SettingsScopeContext";
import { useEnvironments } from "../state/environments";
import { SettingsScopeNotice } from "../components/settings/SettingsScopeNotice";
import { SETTINGS_DEVICE_ONLY_PATHS } from "../components/settings/SettingsScopeSentence";
import {
  SettingsLoadingNotice,
  SettingsPageContainer,
} from "../components/settings/settingsLayout";
import { useRenderedSettingsPathname } from "../components/settings/useRenderedSettingsPathname";
import {
  redirectSettingsEntry,
  retainSettingsScope,
  validateSettingsRouteSearch,
} from "../components/settings/settingsScopeNavigation";
import {
  getSettingsSearchTargetScope,
  getThreadAutoSettlementSearchAvailability,
  isSettingsSearchScopeAvailable,
} from "../components/settings/settingsSearch";

function RestoreDeviceDefaultsButton({ onRestored }: { onRestored: () => void }) {
  const { changedSettingLabels, restoreDefaults } = useSettingsRestore(onRestored);
  return (
    <Button
      size="xs"
      variant="ghost"
      disabled={changedSettingLabels.length === 0}
      onClick={() => void restoreDefaults()}
    >
      <RotateCcwIcon className="size-3.5" />
      <span className="max-sm:sr-only">
        <T>Restore device defaults</T>
      </span>
    </Button>
  );
}

function SettingsScopeBoundary({ pathname, children }: { pathname: string; children: ReactNode }) {
  const { scope, connectedEnvironments, configPending } = useSettingsScope();
  const { environments } = useEnvironments();
  const gt = useGT();
  const m = useMessages();
  // A pending navigation's hash targets the page still loading, not the one on screen.
  const hash = useLocation({
    select: (location) => (location.pathname === pathname ? location.hash : ""),
  });
  const searchTarget = getSettingsSearchTargetScope(hash);
  const agentFeedbackAvailability = searchTarget?.agentFeedbackOnly
    ? {
        eligibleEnvironmentIds: environments
          .filter(
            (environment) =>
              environment.connection.phase === "connected" &&
              environment.serverConfig?.environment.capabilities.agentFeedback === true,
          )
          .map((environment) => environment.environmentId),
        isTargetAvailable:
          connectedEnvironments.length > 0 &&
          connectedEnvironments.every(
            (environment) =>
              environment.serverConfig?.environment.capabilities.agentFeedback === true,
          ),
      }
    : null;
  const targetAvailability =
    agentFeedbackAvailability ??
    (searchTarget?.requiresThreadAutoSettlement
      ? getThreadAutoSettlementSearchAvailability(environments, scope)
      : null);
  if (
    scope.kind !== "unavailable" &&
    !configPending &&
    searchTarget &&
    targetAvailability &&
    !targetAvailability.isTargetAvailable
  ) {
    return (
      <SettingsScopeNotice
        target="environment"
        targetId={hash}
        eligibleEnvironmentIds={targetAvailability.eligibleEnvironmentIds}
      >
        {targetAvailability.eligibleEnvironmentIds.length > 0
          ? gt`${{ title: m(searchTarget.title) }} requires a supporting environment. Choose one to continue.`
          : gt`${{ title: m(searchTarget.title) }} requires a supporting environment. Connect or update an environment to continue.`}
      </SettingsScopeNotice>
    );
  }
  if (
    scope.kind !== "unavailable" &&
    searchTarget &&
    !isSettingsSearchScopeAvailable(searchTarget.scope, scope.kind)
  ) {
    const target =
      searchTarget.scope === "environment" ||
      searchTarget.scope === "project" ||
      searchTarget.scope === "checkout"
        ? searchTarget.scope
        : "all";
    return (
      <SettingsScopeNotice target={target} targetId={hash}>
        {gt`${{ title: m(searchTarget.title) }} is not available for the selected target. Choose its owning scope to continue.`}
      </SettingsScopeNotice>
    );
  }
  // Scheduled tasks shows disconnected machines itself and must keep an open editor's draft.
  if (
    SETTINGS_DEVICE_ONLY_PATHS.has(pathname) ||
    pathname === "/settings/projects" ||
    pathname === "/settings/scheduled-tasks"
  ) {
    return children;
  }
  if (scope.kind === "unavailable")
    return (
      <SettingsPageContainer>
        <p className="text-sm text-muted-foreground">{scope.message}</p>
      </SettingsPageContainer>
    );
  if (scope.kind === "environment" && configPending) {
    return (
      <SettingsPageContainer>
        <SettingsLoadingNotice />
      </SettingsPageContainer>
    );
  }
  if (scope.kind === "environment" && connectedEnvironments.length === 0) {
    return (
      <SettingsPageContainer>
        <p className="text-sm text-muted-foreground">
          <T>
            Reconnect <Var>{scope.label}</Var> to change its settings.
          </T>
        </p>
      </SettingsPageContainer>
    );
  }
  return children;
}

function SettingsContentLayout({ t3 }: { t3: boolean }) {
  const gt = useGT();
  const contentArea = workspaceAreaProps("settings", 1, gt`Settings content`);
  const navPathname = useLocation({ select: (location) => location.pathname });
  const pathname = useRenderedSettingsPathname();
  const { search, environment } = useSettingsScope();
  const contentScopeKey =
    pathname === "/settings/diagnostics" ||
    pathname === "/settings/providers" ||
    pathname === "/settings/tools"
      ? environment?.environmentId
      : JSON.stringify(search);
  const cad = use(CadDocumentContext) !== null;
  const [importStatus, setImportStatus] = useState<ImportStatus | null>(null);
  const targeted = useLocation({ select: (location) => !!location.hash });
  const simple = cad && !t3 && !targeted;
  const phone = useMediaQuery(PHONE_DISPLAY_QUERY) && simple;
  const [restoreSignal, setRestoreSignal] = useState(0);

  return (
    <AppRouteModal label={gt`Settings`}>
      <CadSettingsContext value={simple}>
        <div
          data-cad-settings={simple || undefined}
          data-cad-phone-settings={phone || undefined}
          className="relative flex min-h-0 flex-1"
        >
          {phone ? null : simple ? (
            <CadSettingsNav pathname={pathname} />
          ) : (
            <SettingsSidebarNav
              pathname={navPathname}
              footer={cad && <SettingsModeLink toT3={false} />}
            />
          )}
          <div {...contentArea} className="flex min-h-0 min-w-0 flex-1 flex-col">
            <header
              className={
                phone
                  ? "grid h-12 shrink-0 grid-cols-[2.75rem_1fr_2.75rem] items-center border-b px-4 text-center"
                  : "flex h-12 shrink-0 items-center gap-3 border-b ps-5 pe-2"
              }
            >
              {phone ? (
                <CadPhoneSettingsTitle pathname={pathname} />
              ) : (
                <SettingsBreadcrumb pathname={pathname} />
              )}
              <div className="ms-auto flex shrink-0 items-center gap-1">
                {!simple && pathname === "/settings/general" ? (
                  <RestoreDeviceDefaultsButton
                    onRestored={() => setRestoreSignal((value) => value + 1)}
                  />
                ) : null}
                <AppRouteModalClose />
              </div>
            </header>
            <div
              key={`${contentScopeKey}:${restoreSignal}`}
              className="min-h-0 flex flex-1 flex-col"
            >
              {phone && pathname === "/settings/general" ? (
                <CadPhoneSettings />
              ) : (
                <SettingsScopeBoundary pathname={pathname}>
                  {simple && pathname === "/settings/general" ? (
                    <CadGeneralSettings status={importStatus} setStatus={setImportStatus} />
                  ) : phone && pathname === "/settings/chat" ? (
                    <CompactChatSettingsPanel />
                  ) : (
                    <Outlet />
                  )}
                </SettingsScopeBoundary>
              )}
            </div>
          </div>
        </div>
      </CadSettingsContext>
    </AppRouteModal>
  );
}

function SettingsRouteLayout() {
  const { t3, ...rawSearch } = Route.useSearch();
  const navigate = Route.useNavigate();
  const router = useRouter();
  const pathname = useRenderedSettingsPathname();
  return (
    <SettingsScopeProvider
      search={rawSearch}
      singleEnvironment={
        pathname === "/settings/providers" ||
        pathname === "/settings/secrets" ||
        pathname === "/settings/tools"
      }
      deviceOnly={SETTINGS_DEVICE_ONLY_PATHS.has(pathname)}
      onChange={(next) => {
        // Send every axis so retain middleware recognizes "all" as an explicit target.
        void navigate({
          // Read at call time: subscribing would hand every scope consumer a new context value on
          // each click. A pending navigation's target wins over the page still on screen.
          to: router.state.location.pathname,
          search: () => ({
            project: next.project,
            machine: next.machine,
            checkout: next.checkout,
          }),
          hash: "",
          resetScroll: false,
        });
      }}
    >
      <SettingsContentLayout t3={t3 === true} />
    </SettingsScopeProvider>
  );
}

type SettingsSearch = SettingsScopeSearch & { t3?: boolean | undefined };

export const Route = createFileRoute("/_chat/settings")({
  validateSearch: (raw: Record<string, unknown>): SettingsSearch => ({
    ...validateSettingsRouteSearch(raw),
    ...(raw.t3 === true ? { t3: true } : {}),
  }),
  search: { middlewares: [retainSettingsScope, retainSearchParams<SettingsSearch>(["t3"])] },
  beforeLoad: redirectSettingsEntry,
  component: SettingsRouteLayout,
});
