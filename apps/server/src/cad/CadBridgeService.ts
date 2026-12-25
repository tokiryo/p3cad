import * as NodeURL from "node:url";

import * as Config from "effect/Config";
import * as Context from "effect/Context";
import * as Deferred from "effect/Deferred";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Path from "effect/Path";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as Scope from "effect/Scope";
import * as Semaphore from "effect/Semaphore";
import * as Stream from "effect/Stream";
import * as ChildProcess from "effect/process/ChildProcess";
import * as ChildProcessSpawner from "effect/process/ChildProcessSpawner";

import * as ServerConfig from "../config.ts";

export const CAD_ROUTE_PREFIX = "/api/cad";
export const CAD_META_ROUTE_PREFIX = "/api/cad-meta";
export const DEFAULT_PLASTICITY_MCP_URL = "http://127.0.0.1:8982/mcp";

export interface CadBridgeInfo {
  readonly host: string;
  readonly port: number;
  readonly origin: string;
  readonly mcpUrl: string;
}

export class CadBridgeError extends Schema.TaggedError<CadBridgeError>()("CadBridgeError", {
  message: Schema.String,
}) {}

const CadBridgeReadyLine = Schema.fromJsonString(
  Schema.Struct({
    ready: Schema.Literal(true),
    host: Schema.String,
    port: Schema.Number,
    origin: Schema.String,
    mcpUrl: Schema.String,
  }),
);

const decodeReadyLine = Schema.decodeUnknownEffect(CadBridgeReadyLine);

interface RunningBridge {
  readonly scope: Scope.Closeable;
  readonly info: CadBridgeInfo;
}

export class CadBridgeService extends Context.Service<
  CadBridgeService,
  {
    readonly ensureRunning: Effect.Effect<CadBridgeInfo, CadBridgeError>;
    readonly currentInfo: Effect.Effect<CadBridgeInfo | null>;
  }
>()("t3/cad/CadBridgeService") {
  static readonly layer = Layer.effect(
    CadBridgeService,
    Effect.gen(function* () {
      const config = yield* ServerConfig.ServerConfig;
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
      const serviceScope = yield* Effect.scope;
      const pythonBin = yield* Config.String("P3CAD_PYTHON").pipe(
        Config.withDefault("python3"),
        Effect.orElseSucceed(() => "python3"),
      );

      const dataDir = path.join(config.stateDir, "cad");
      const runningRef = yield* Ref.make<RunningBridge | null>(null);
      const startLock = yield* Semaphore.make(1);

      yield* Effect.addFinalizer(() =>
        Ref.getAndSet(runningRef, null).pipe(
          Effect.flatMap((running) =>
            running ? Scope.close(running.scope, Exit.void) : Effect.void,
          ),
          Effect.ignore,
        ),
      );

      const resolveScriptPath = Effect.gen(function* () {
        // Python must read the real file outside Electron's app.asar.
        const packagedScript = yield* Config.String("P3CAD_BRIDGE_PATH").pipe(
          Effect.orElseSucceed(() => ""),
        );
        if (packagedScript) return packagedScript;
        const thisDir = path.dirname(NodeURL.fileURLToPath(import.meta.url));
        const candidates = [
          path.resolve(thisDir, "../../cad-bridge/cad_server.py"),
          path.resolve(thisDir, "../cad-bridge/cad_server.py"),
          path.resolve(config.cwd, "apps/server/cad-bridge/cad_server.py"),
        ];
        for (const candidate of candidates) {
          const exists = yield* fs.exists(candidate).pipe(Effect.orElseSucceed(() => false));
          if (exists) return candidate;
        }
        return null;
      });

      const ensureRunning = startLock.withPermits(1)(
        Effect.gen(function* () {
          const existing = yield* Ref.get(runningRef);
          if (existing) {
            return existing.info;
          }

          const scriptPath = yield* resolveScriptPath;
          if (!scriptPath) {
            return yield* new CadBridgeError({
              message: "Could not locate apps/server/cad-bridge/cad_server.py",
            });
          }

          const bridgeScope = yield* Scope.make();
          const spawnResult = yield* Effect.result(
            spawner
              .spawn(
                ChildProcess.make(
                  pythonBin,
                  ["-B", scriptPath, "--host", "127.0.0.1", "--port", "0", "--data-dir", dataDir],
                  {
                    detached: false,
                    shell: false,
                    stdin: "ignore",
                    stdout: "pipe",
                    stderr: "pipe",
                    forceKillAfter: "2 seconds",
                  },
                ),
              )
              .pipe(Scope.provide(bridgeScope)),
          );
          if (spawnResult._tag === "Failure") {
            yield* Scope.close(bridgeScope, Exit.void).pipe(Effect.ignore);
            return yield* new CadBridgeError({
              message: `Failed to spawn p3cad bridge (${pythonBin}): ${String(spawnResult.failure)}`,
            });
          }
          const child = spawnResult.success;

          const readyDeferred = yield* Deferred.make<CadBridgeInfo, CadBridgeError>();
          const stderrRef = yield* Ref.make("");

          const stdoutFiber = yield* child.stdout.pipe(
            Stream.decodeText(),
            Stream.splitLines,
            Stream.runForEach((rawLine) =>
              Effect.gen(function* () {
                const trimmed = rawLine.trim();
                if (!trimmed.startsWith("{")) return;
                const parsed = yield* decodeReadyLine(trimmed).pipe(
                  Effect.orElseSucceed(() => null),
                );
                if (!parsed) return;
                yield* Deferred.succeed(readyDeferred, {
                  host: parsed.host,
                  port: parsed.port,
                  origin: parsed.origin,
                  mcpUrl: parsed.mcpUrl,
                });
              }),
            ),
            Effect.ignore,
            Effect.forkIn(bridgeScope),
          );

          yield* child.stderr.pipe(
            Stream.decodeText(),
            Stream.runForEach((chunk) =>
              Ref.update(stderrRef, (cur) => (cur.length < 4000 ? cur + chunk : cur)),
            ),
            Effect.ignore,
            Effect.forkIn(bridgeScope),
          );

          yield* child.exitCode.pipe(
            Effect.flatMap((code) =>
              Effect.gen(function* () {
                const errText = yield* Ref.get(stderrRef);
                yield* Deferred.fail(
                  readyDeferred,
                  new CadBridgeError({
                    message: `p3cad bridge exited (code=${String(code)})${
                      errText.trim() ? `: ${errText.trim()}` : ""
                    }`,
                  }),
                );
                yield* Ref.update(runningRef, (cur) => (cur?.scope === bridgeScope ? null : cur));
              }),
            ),
            Effect.ignore,
            Effect.forkIn(serviceScope),
          );

          const readyOption = yield* Deferred.await(readyDeferred).pipe(
            Effect.timeoutOption("15 seconds"),
          );

          if (Option.isNone(readyOption)) {
            const errText = yield* Ref.get(stderrRef);
            yield* Fiber.interrupt(stdoutFiber).pipe(Effect.ignore);
            yield* Scope.close(bridgeScope, Exit.void).pipe(Effect.ignore);
            return yield* new CadBridgeError({
              message: `Timed out waiting for p3cad bridge startup${
                errText.trim() ? `: ${errText.trim()}` : ""
              }`,
            });
          }

          const info = readyOption.value;
          yield* Ref.set(runningRef, { scope: bridgeScope, info });
          yield* Effect.logInfo("p3cad Plasticity CAD bridge ready", {
            origin: info.origin,
            mcpUrl: info.mcpUrl,
          });
          return info;
        }).pipe(Effect.withSpan("CadBridgeService.ensureRunning")),
      );

      const currentInfo = Ref.get(runningRef).pipe(Effect.map((running) => running?.info ?? null));

      return { ensureRunning, currentInfo };
    }),
  );
}
