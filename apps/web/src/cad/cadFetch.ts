import { PRIMARY_LOCAL_ENVIRONMENT_ID } from "@t3tools/contracts/ipc";

// The packaged viewport and Settings share a custom Electron origin. Only the
// top frame has a preload bridge, and the local server can move between ports.
export async function cadFetch(path: string, init?: RequestInit): Promise<Response> {
  const bridge =
    window.desktopBridge ??
    (window.location.protocol === "t3code:" ? window.parent.desktopBridge : undefined);
  if (!bridge) return fetch(path, init);

  const primary = bridge
    .getLocalEnvironmentBootstraps()
    .find((entry) => entry.id === PRIMARY_LOCAL_ENVIRONMENT_ID);
  if (!primary?.httpBaseUrl) throw new Error("The local p3cad server is unavailable.");
  const base = new URL(primary.httpBaseUrl);
  const url = new URL(path, base);
  if (url.origin !== base.origin || !/^\/api\/cad(?:-meta)?\//u.test(url.pathname)) {
    throw new Error("Invalid p3cad request.");
  }
  const headers = new Headers(init?.headers);
  const token = await bridge.getLocalEnvironmentBearerToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  return fetch(url, { ...init, headers, credentials: "omit", redirect: "error" });
}
