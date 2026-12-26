import * as NodeOS from "node:os";

import { McpServerConfig, McpServerName } from "@t3tools/contracts/agentTools";
import {
  AuthOrchestrationOperateScope,
  AuthOrchestrationReadScope,
  AuthSettingsWriteScope,
} from "@t3tools/contracts/auth";
import { ServerSettings, type ServerSettingsPatch } from "@t3tools/contracts/settings";
import * as Config from "effect/Config";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import * as HttpClient from "effect/http/HttpClient";
import * as HttpClientRequest from "effect/http/HttpClientRequest";
import * as HttpMethod from "effect/http/HttpMethod";
import * as HttpRouter from "effect/http/HttpRouter";
import * as HttpServerRequest from "effect/http/HttpServerRequest";
import * as HttpServerResponse from "effect/http/HttpServerResponse";

import { authenticateMediaRequest } from "../auth/http.ts";
import * as ServerConfig from "../config.ts";
import * as ProcessRunner from "../processRunner.ts";
import { requestUrl } from "../requestUrl.ts";
import * as ServerSettingsService from "../serverSettings.ts";
import {
  CAD_META_ROUTE_PREFIX,
  CAD_ROUTE_PREFIX,
  CadBridgeService,
  DEFAULT_PLASTICITY_MCP_URL,
} from "./CadBridgeService.ts";

const DROPPED_REQUEST_HEADERS = new Set([
  "host",
  "connection",
  "upgrade",
  "cookie",
  "authorization",
  "dpop",
  "content-length",
  "accept-encoding",
  "x-forwarded-proto",
]);

const DROPPED_RESPONSE_HEADERS = new Set([
  "connection",
  "keep-alive",
  "transfer-encoding",
  "content-length",
  "content-encoding",
]);

const decodeServerSettingsJson = Schema.decodeUnknownEffect(Schema.fromJsonString(ServerSettings));
const decodeMcpServerName = Schema.decodeUnknownSync(McpServerName);
const decodeMcpServerConfig = Schema.decodeUnknownSync(McpServerConfig);
const cegitsuKey = decodeMcpServerName("cegitsu");
// Pin the SDK that verifies the native v0.2.2 release on first use.
const cegitsuSource =
  "git+https://github.com/tokiryo/cegitsu@91313d9327a3c2b63f68d0b6289784b686965428";
const previousCegitsuSource =
  "git+https://github.com/tokiryo/cegitsu@e00182e777770461559aa9e46efa9c31a5a867ef";

function canUpdateCegitsu(server: McpServerConfig | undefined): boolean {
  if (!server?.enabled || server.transport.type !== "stdio") return false;
  const { command, args, env } = server.transport;
  return (
    command === "uvx" &&
    env.length === 0 &&
    args.length === 3 &&
    args[0] === "--from" &&
    args[1] === previousCegitsuSource &&
    args[2] === "cegitsu-mcp"
  );
}

const configuredPlasticityMcpUrl = Config.String("P3CAD_PLASTICITY_MCP_URL").pipe(
  Config.withDefault(DEFAULT_PLASTICITY_MCP_URL),
  Effect.map((raw) => raw.trim() || DEFAULT_PLASTICITY_MCP_URL),
  Effect.orElseSucceed(() => DEFAULT_PLASTICITY_MCP_URL),
);

const readT3SettingsSnapshot = Effect.fn("CadHttpRoutes.readT3SettingsSnapshot")(function* () {
  const config = yield* ServerConfig.ServerConfig;
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const sourcePath = path.join(NodeOS.homedir(), ".t3", "userdata", "settings.json");

  if (path.resolve(sourcePath) === path.resolve(config.settingsPath)) {
    return {
      available: false,
      sameAsCurrent: true,
      sourcePath,
      providerCount: 0,
      mcpServerNames: [] as string[],
      settings: null as ServerSettings | null,
    };
  }

  const rawText = yield* fs
    .readFileString(sourcePath)
    .pipe(Effect.orElseSucceed(() => null as string | null));

  if (rawText === null) {
    return {
      available: false,
      sameAsCurrent: false,
      sourcePath,
      providerCount: 0,
      mcpServerNames: [] as string[],
      settings: null as ServerSettings | null,
    };
  }

  const decoded = yield* decodeServerSettingsJson(rawText).pipe(
    Effect.orElseSucceed(() => null as ServerSettings | null),
  );
  if (!decoded) {
    return {
      available: false,
      sameAsCurrent: false,
      sourcePath,
      providerCount: 0,
      mcpServerNames: [] as string[],
      settings: null as ServerSettings | null,
    };
  }

  const providerCount = Object.keys(decoded.providerInstances).length;
  const mcpServerNames = Object.keys(decoded.mcpServers);
  return {
    available: true,
    sameAsCurrent: false,
    sourcePath,
    providerCount,
    mcpServerNames,
    settings: decoded,
  };
});

const proxyCadRequest = Effect.fn("CadHttpRoutes.proxyCadRequest")(function* () {
  const request = yield* HttpServerRequest.HttpServerRequest;
  const url = requestUrl(request);
  if (Option.isNone(url)) {
    return HttpServerResponse.text("Bad Request", { status: 400 });
  }

  const method = request.method;
  if (!HttpMethod.isHttpMethod(method)) {
    return HttpServerResponse.text("Method Not Allowed", { status: 405 });
  }

  const readOnly = method === "GET" || method === "HEAD";
  yield* authenticateMediaRequest(
    readOnly ? AuthOrchestrationReadScope : AuthOrchestrationOperateScope,
  );

  const cadBridge = yield* CadBridgeService;
  const bridgeResult = yield* Effect.result(cadBridge.ensureRunning);
  if (bridgeResult._tag === "Failure") {
    return HttpServerResponse.jsonUnsafe(
      { ok: false, error: bridgeResult.failure.message },
      { status: 503 },
    );
  }
  const bridgeInfo = bridgeResult.success;

  const suffix = url.value.pathname.slice(CAD_ROUTE_PREFIX.length) || "/";
  const upstreamPath = suffix === "/mcp" ? "/mcp" : `/api${suffix}`;
  const upstreamUrl = `${bridgeInfo.origin}${upstreamPath}${url.value.search}`;

  const headers: Record<string, string> = {};
  for (const [name, value] of Object.entries(request.headers)) {
    if (DROPPED_REQUEST_HEADERS.has(name.toLowerCase()) || value === undefined) continue;
    headers[name] = value;
  }

  let upstreamReq = HttpClientRequest.make(method)(upstreamUrl).pipe(
    HttpClientRequest.setHeaders(headers),
  );

  if (HttpMethod.hasBody(method)) {
    const bodyBytes = yield* request.arrayBuffer;
    upstreamReq = HttpClientRequest.bodyUint8Array(
      upstreamReq,
      new Uint8Array(bodyBytes),
      request.headers["content-type"],
    );
  }

  const httpClient = yield* HttpClient.HttpClient;
  const upstreamResult = yield* Effect.result(httpClient.execute(upstreamReq));
  if (upstreamResult._tag === "Failure") {
    return HttpServerResponse.jsonUnsafe(
      { ok: false, error: `CAD bridge request failed: ${String(upstreamResult.failure)}` },
      { status: 502 },
    );
  }
  const upstreamRes = upstreamResult.success;

  const responseBytes = yield* upstreamRes.arrayBuffer.pipe(
    Effect.map((buf) => new Uint8Array(buf)),
    Effect.orElseSucceed(() => new Uint8Array()),
  );

  const outHeaders: Record<string, string> = {
    "cache-control": "no-store",
  };
  for (const [name, value] of Object.entries(upstreamRes.headers)) {
    if (DROPPED_RESPONSE_HEADERS.has(name.toLowerCase()) || value === undefined) continue;
    outHeaders[name] = value;
  }

  return HttpServerResponse.uint8Array(responseBytes, {
    status: upstreamRes.status,
    headers: outHeaders,
    ...(outHeaders["content-type"] ? { contentType: outHeaders["content-type"] } : {}),
  });
});

const getT3ImportStatus = Effect.fn("CadHttpRoutes.getT3ImportStatus")(function* () {
  yield* authenticateMediaRequest(AuthOrchestrationReadScope);
  const snapshot = yield* readT3SettingsSnapshot();
  const settingsService = yield* ServerSettingsService.ServerSettingsService;
  const currentResult = yield* Effect.result(settingsService.getSettings);
  if (currentResult._tag === "Failure") {
    return HttpServerResponse.jsonUnsafe(
      { ok: false, error: currentResult.failure.message },
      { status: 500 },
    );
  }
  const current = currentResult.success;
  const cadBridge = yield* CadBridgeService;
  const bridgeInfo = yield* cadBridge.currentInfo;
  const plasticityMcpUrl = yield* configuredPlasticityMcpUrl;

  return HttpServerResponse.jsonUnsafe({
    ok: true,
    t3Code: {
      available: snapshot.available,
      sameAsCurrent: snapshot.sameAsCurrent,
      sourcePath: snapshot.sourcePath,
      providerCount: snapshot.providerCount,
      mcpServerNames: snapshot.mcpServerNames,
    },
    currentMcpServers: Object.keys(current.mcpServers),
    cegitsuEnabled: current.mcpServers[cegitsuKey]?.enabled ?? null,
    cegitsuUpdateAvailable: canUpdateCegitsu(current.mcpServers[cegitsuKey]),
    plasticityMcpUrl,
    viewerMcpUrl: bridgeInfo?.mcpUrl ?? null,
  });
});

const setupCegitsu = Effect.fn("CadHttpRoutes.setupCegitsu")(
  function* () {
    yield* authenticateMediaRequest(AuthSettingsWriteScope);
    const settings = yield* ServerSettingsService.ServerSettingsService;
    const current = yield* settings.getSettings;
    const existing = current.mcpServers[cegitsuKey];
    if (existing && !canUpdateCegitsu(existing)) {
      return HttpServerResponse.jsonUnsafe({ ok: true });
    }
    const runner = yield* ProcessRunner.ProcessRunner;
    const prepared = yield* Effect.result(
      runner.run({
        command: "uvx",
        args: ["--from", cegitsuSource, "cegitsu", "which"],
        timeout: "3 minutes",
        maxOutputBytes: 8192,
        outputMode: "truncate",
      }),
    );
    if (
      prepared._tag === "Failure" ||
      prepared.success.code !== 0 ||
      !prepared.success.stdout.trim()
    ) {
      return HttpServerResponse.jsonUnsafe(
        { ok: false, error: "cegitsu_setup_failed" },
        { status: 503 },
      );
    }
    yield* settings.updateSettings(
      {
        mcpServers: {
          [cegitsuKey]: decodeMcpServerConfig({
            enabled: true,
            transport: {
              type: "stdio",
              command: "uvx",
              args: ["--from", cegitsuSource, "cegitsu-mcp"],
            },
          }),
        },
      },
      (latest) =>
        existing ? canUpdateCegitsu(latest.mcpServers[cegitsuKey]) : !latest.mcpServers[cegitsuKey],
    );
    return HttpServerResponse.jsonUnsafe({ ok: true });
  },
  Effect.catchTags({
    ServerSettingsError: () =>
      Effect.succeed(
        HttpServerResponse.jsonUnsafe(
          { ok: false, error: "settings_unavailable" },
          { status: 500 },
        ),
      ),
  }),
);

const postT3Import = Effect.fn("CadHttpRoutes.postT3Import")(function* () {
  yield* authenticateMediaRequest(AuthOrchestrationOperateScope);
  const request = yield* HttpServerRequest.HttpServerRequest;
  const body = yield* request.json.pipe(Effect.orElseSucceed(() => ({}) as unknown));
  const options = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  const includeT3Providers = options.importProviders !== false;
  const includeT3Mcp = options.importMcpServers !== false;
  const registerPlasticityMcp = options.registerPlasticityMcp !== false;

  const snapshot = yield* readT3SettingsSnapshot();
  const settingsService = yield* ServerSettingsService.ServerSettingsService;
  const cadBridge = yield* CadBridgeService;
  const bridgeInfo = yield* cadBridge.ensureRunning.pipe(Effect.orElseSucceed(() => null));
  const plasticityUrl = yield* configuredPlasticityMcpUrl;

  const patchMcp: Record<string, McpServerConfig | null> = {};
  const importedMcpNames: string[] = [];

  if (includeT3Mcp && snapshot.settings) {
    for (const [name, cfg] of Object.entries(snapshot.settings.mcpServers)) {
      patchMcp[name] = cfg;
      importedMcpNames.push(name);
    }
  }

  if (registerPlasticityMcp) {
    const plasticityKey = decodeMcpServerName("plasticity-codemode");
    if (!(plasticityKey in patchMcp)) {
      patchMcp[plasticityKey] = decodeMcpServerConfig({
        enabled: true,
        transport: {
          type: "http",
          url: plasticityUrl,
          headers: [],
        },
      });
      importedMcpNames.push(plasticityKey);
    }
    if (bridgeInfo) {
      const viewerKey = decodeMcpServerName("p3cad-viewer");
      patchMcp[viewerKey] = decodeMcpServerConfig({
        enabled: true,
        transport: {
          type: "http",
          url: bridgeInfo.mcpUrl,
          headers: [],
        },
      });
      if (!importedMcpNames.includes(viewerKey)) {
        importedMcpNames.push(viewerKey);
      }
    }
  }

  const patch: ServerSettingsPatch = {
    ...(includeT3Providers && snapshot.settings
      ? { providerInstances: snapshot.settings.providerInstances }
      : {}),
    ...(Object.keys(patchMcp).length > 0 ? { mcpServers: patchMcp } : {}),
  };

  const updateResult = yield* Effect.result(settingsService.updateSettings(patch));
  if (updateResult._tag === "Failure") {
    return HttpServerResponse.jsonUnsafe(
      { ok: false, error: updateResult.failure.message },
      { status: 500 },
    );
  }

  return HttpServerResponse.jsonUnsafe({
    ok: true,
    importedProviders: includeT3Providers && snapshot.settings ? snapshot.providerCount : 0,
    importedMcpServers: importedMcpNames,
    sourcePath: snapshot.available ? snapshot.sourcePath : null,
  });
});

export const layer = Layer.mergeAll(
  HttpRouter.add("POST", `${CAD_META_ROUTE_PREFIX}/cegitsu`, setupCegitsu()).pipe(
    Layer.provide(ProcessRunner.layer),
  ),
  HttpRouter.add("*", `${CAD_ROUTE_PREFIX}/*`, proxyCadRequest()),
  HttpRouter.add("GET", `${CAD_META_ROUTE_PREFIX}/t3-import`, getT3ImportStatus()),
  HttpRouter.add("POST", `${CAD_META_ROUTE_PREFIX}/t3-import`, postT3Import()),
);
