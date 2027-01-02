import axios, { AxiosError, AxiosHeaders, type AxiosInstance, type InternalAxiosRequestConfig } from "axios";
import { describe, expect, it, vi } from "vitest";
import apiClient, { DRAFT_KEY, clearDraft, isRetryable, licenceLockFrom, onSessionExpired, onStepUpRequired, readDraft, refreshForActivity, resetRefreshClock, stepUpRequired, watchActivity } from "../client";

// axios doesn't publicly type the interceptor manager's internal handler
// list, but it's the only way to invoke the request interceptor directly
// without making a real network call.
interface InterceptorManagerWithHandlers {
  handlers: Array<{ fulfilled?: (config: InternalAxiosRequestConfig) => InternalAxiosRequestConfig } | null>;
}

function runRequestInterceptors(client: AxiosInstance, config: InternalAxiosRequestConfig): InternalAxiosRequestConfig {
  const manager = client.interceptors.request as unknown as InterceptorManagerWithHandlers;
  let result = config;
  for (const handler of manager.handlers) {
    if (handler?.fulfilled) result = handler.fulfilled(result);
  }
  return result;
}

describe("apiClient per_page clamp", () => {
  it("clamps a per_page above the backend cap down to 100", () => {
    const config = runRequestInterceptors(apiClient, {
      params: { per_page: 500 },
      headers: {},
    } as InternalAxiosRequestConfig);
    expect(config.params.per_page).toBe(100);
  });

  it("leaves a per_page at or below the cap untouched", () => {
    const config = runRequestInterceptors(apiClient, {
      params: { per_page: 50 },
      headers: {},
    } as InternalAxiosRequestConfig);
    expect(config.params.per_page).toBe(50);
  });

  it("leaves requests with no per_page param untouched", () => {
    const config = runRequestInterceptors(apiClient, {
      params: undefined,
      headers: {},
    } as InternalAxiosRequestConfig);
    expect(config.params).toBeUndefined();
  });
});

interface ResponseManagerWithHandlers {
  handlers: Array<{ rejected?: (error: unknown) => Promise<unknown> } | null>;
}

async function runResponseErrorInterceptors(client: AxiosInstance, error: unknown): Promise<void> {
  const manager = client.interceptors.response as unknown as ResponseManagerWithHandlers;
  for (const handler of manager.handlers) {
    if (handler?.rejected) await handler.rejected(error).catch(() => undefined);
  }
}

describe("apiClient 401 handling", () => {
  const error = (status: number) => ({
    config: { url: "/api/v1/auth/change-password", method: "post" },
    response: { status, data: { detail: "Current password is incorrect" } },
  });

  it("keeps the session when change-password rejects the current password (422)", async () => {
    localStorage.setItem("mn_auth_token", "t");
    await runResponseErrorInterceptors(apiClient, error(422));
    expect(localStorage.getItem("mn_auth_token")).toBe("t");
  });

  it("clears the session on a 401 from any non-login call", async () => {
    localStorage.setItem("mn_auth_token", "t");
    document.cookie = "mn_session=1; Path=/";
    await runResponseErrorInterceptors(apiClient, error(401));
    expect(localStorage.getItem("mn_auth_token")).toBeNull();
    expect(document.cookie).not.toContain("mn_session=1");
  });

  it("keeps the session and the page when a listener holds unsaved edits", async () => {
    localStorage.setItem("mn_auth_token", "t");
    const stop = onSessionExpired(() => true);
    await runResponseErrorInterceptors(apiClient, error(401));
    stop();
    expect(localStorage.getItem("mn_auth_token")).toBe("t");
    localStorage.removeItem("mn_auth_token");
  });

  it("sends the CSRF cookie as a header on a mutating request only, and never a bearer header", async () => {
    document.cookie = "mn_csrf=abc123; Path=/";
    localStorage.setItem("mn_auth_token", "t");
    const manager = apiClient.interceptors.request as unknown as {
      handlers: ({ fulfilled: (c: InternalAxiosRequestConfig) => InternalAxiosRequestConfig } | null)[];
    };
    const run = (method: string) => {
      let cfg = { method, headers: new AxiosHeaders() } as InternalAxiosRequestConfig;
      for (const h of manager.handlers) if (h) cfg = h.fulfilled(cfg);
      return cfg.headers;
    };
    expect(run("post").get("X-CSRF-Token")).toBe("abc123");
    expect(run("delete").get("X-CSRF-Token")).toBe("abc123");
    expect(run("get").get("X-CSRF-Token")).toBeUndefined();
    expect(run("post").get("Authorization")).toBeUndefined();
    document.cookie = "mn_csrf=; Path=/; Max-Age=0";
  });
});

describe("apiClient retry of an idempotent GET", () => {
  const fail = (config: InternalAxiosRequestConfig, status?: number, data: unknown = "Internal Server Error", code = "ERR_BAD_RESPONSE") =>
    new AxiosError("failed", status ? code : "ECONNRESET", config, null, status ? { status, data, statusText: "", headers: {}, config } : undefined);

  /** An adapter that fails `failures` times with `make`, then answers 200. */
  function flaky(failures: number, make: (config: InternalAxiosRequestConfig) => AxiosError) {
    const calls = vi.fn();
    const adapter = async (config: InternalAxiosRequestConfig) => {
      calls();
      if (calls.mock.calls.length <= failures) throw make(config);
      return { data: { ok: true }, status: 200, statusText: "OK", headers: {}, config };
    };
    return { adapter, calls };
  }

  it("retries a GET once on a proxy 502, 503 or 504, and on a connection reset", async () => {
    for (const make of [(c: InternalAxiosRequestConfig) => fail(c, 502), (c: InternalAxiosRequestConfig) => fail(c, 503), (c: InternalAxiosRequestConfig) => fail(c, 504), (c: InternalAxiosRequestConfig) => fail(c)]) {
      const { adapter, calls } = flaky(1, make);
      const res = await apiClient.get("/api/v1/settings/cost-model", { adapter });
      expect(res.data).toEqual({ ok: true });
      expect(calls).toHaveBeenCalledTimes(2);
    }
  });

  it("retries the proxy's own plain-text 500, never the API's JSON 500", async () => {
    const proxy = flaky(1, (c) => fail(c, 500, "Internal Server Error"));
    await expect(apiClient.get("/api/v1/jobs", { adapter: proxy.adapter })).resolves.toMatchObject({ status: 200 });
    expect(proxy.calls).toHaveBeenCalledTimes(2);
    const api = flaky(1, (c) => fail(c, 500, { detail: "boom" }));
    await expect(apiClient.get("/api/v1/jobs", { adapter: api.adapter })).rejects.toMatchObject({ response: { status: 500 } });
    expect(api.calls).toHaveBeenCalledTimes(1);
  });

  it("retries only once, and never a POST, PUT or DELETE", async () => {
    const twice = flaky(2, (c) => fail(c, 503));
    await expect(apiClient.get("/api/v1/jobs", { adapter: twice.adapter })).rejects.toMatchObject({ response: { status: 503 } });
    expect(twice.calls).toHaveBeenCalledTimes(2);
    for (const method of ["post", "put", "delete"] as const) {
      const once = flaky(1, (c) => fail(c, 503));
      await expect(apiClient.request({ url: "/api/v1/jobs", method, adapter: once.adapter })).rejects.toMatchObject({ response: { status: 503 } });
      expect(once.calls).toHaveBeenCalledTimes(1);
    }
  });

  it("never retries a timeout or a client error", () => {
    expect(isRetryable({ code: "ECONNABORTED", config: { method: "get" } })).toBe(false);
    expect(isRetryable({ config: { method: "get" }, response: { status: 404, data: { detail: "nf" } } })).toBe(false);
    expect(isRetryable({ config: { method: "get", retried: true }, response: { status: 503 } })).toBe(false);
  });
});

describe("apiClient licence lock", () => {
  const locked = (status: number, data: unknown) => ({ config: { url: "/api/v1/me/permissions", method: "get" }, response: { status, data } });

  function stubLocation(pathname: string): { href: string } {
    const loc = { href: `http://localhost${pathname}`, pathname, origin: "http://localhost" };
    Object.defineProperty(window, "location", { value: loc, configurable: true, writable: true });
    return loc;
  }

  it("reads only the whole-app locks, never a single feature's 402 or an RBAC 403", () => {
    expect(licenceLockFrom(403, { error: "licence_unverified", reason: "licence_server_unreachable" })).toBe("licence_unverified");
    expect(licenceLockFrom(402, { error: "licence_invalid", reason: "expired" })).toBe("licence_invalid");
    expect(licenceLockFrom(403, { error: "licence_server_cutoff" })).toBe("licence_server_cutoff");
    expect(licenceLockFrom(402, { error: "feature_not_licenced", feature: "export_reports" })).toBeNull();
    expect(licenceLockFrom(403, { detail: { detail: "forbidden", action: "view" } })).toBeNull();
    expect(licenceLockFrom(500, { error: "licence_invalid" })).toBeNull();
  });

  it("sends the app to /licence-error with the reason instead of failing each page on its own", async () => {
    const original = window.location;
    try {
      const loc = stubLocation("/home/lead");
      await runResponseErrorInterceptors(apiClient, locked(403, { error: "licence_unverified", reason: "licence_server_unreachable", detail: "x" }));
      expect(loc.href).toBe("http://localhost/licence-error?reason=licence_unverified");

      const onPage = stubLocation("/licence-error");
      await runResponseErrorInterceptors(apiClient, locked(402, { error: "licence_invalid", reason: "expired" }));
      expect(onPage.href).toBe("http://localhost/licence-error"); // no redirect loop
    } finally {
      Object.defineProperty(window, "location", { value: original, configurable: true, writable: true });
    }
  });
});

describe("apiClient session continuity", () => {
  function stubLocation(pathname: string, search = ""): { href: string } {
    const loc = { href: `http://localhost${pathname}${search}`, pathname, search, origin: "http://localhost" };
    Object.defineProperty(window, "location", { value: loc, configurable: true, writable: true });
    return loc;
  }
  const expired = (method: string, url: string, data?: unknown) => ({ config: { method, url, data }, response: { status: 401, data: {} } });

  it("sends the user to sign-in with the page to come back to", async () => {
    const original = window.location;
    try {
      const loc = stubLocation("/o/ecc/material_master", "?open=rule:MM-1");
      await runResponseErrorInterceptors(apiClient, expired("get", "/api/v1/rules"));
      expect(loc.href).toBe(`http://localhost/sign-in?next=${encodeURIComponent("/o/ecc/material_master?open=rule:MM-1")}`);
      const home = stubLocation("/");
      await runResponseErrorInterceptors(apiClient, expired("get", "/api/v1/rules"));
      expect(home.href).toBe("http://localhost/sign-in");
    } finally {
      Object.defineProperty(window, "location", { value: original, configurable: true, writable: true });
    }
  });

  it("stays on a signed-out page such as accept an invitation when a call there meets a 401", async () => {
    const original = window.location;
    try {
      for (const path of ["/accept-invite", "/reset-password", "/sign-in"]) {
        const loc = stubLocation(path, "?token=abc");
        await runResponseErrorInterceptors(apiClient, expired("get", "/api/v1/auth/me"));
        expect(loc.href).toBe(`http://localhost${path}?token=abc`);
      }
    } finally {
      Object.defineProperty(window, "location", { value: original, configurable: true, writable: true });
    }
  });

  it("keeps an edit lost to the expiry for this tab, never a read, an auth call or a secret", async () => {
    const original = window.location;
    try {
      stubLocation("/work");
      clearDraft();
      await runResponseErrorInterceptors(apiClient, expired("get", "/api/v1/rules"));
      await runResponseErrorInterceptors(apiClient, expired("post", "/api/v1/auth/logout"));
      await runResponseErrorInterceptors(apiClient, expired("post", "/api/v1/connections", { client_secret: "x" }));
      expect(sessionStorage.getItem(DRAFT_KEY)).toBeNull();
      await runResponseErrorInterceptors(apiClient, expired("put", "/api/v1/rules/MM-1", { severity: "high" }));
      expect(readDraft()).toMatchObject({ method: "put", url: "/api/v1/rules/MM-1", data: '{"severity":"high"}', path: "/work" });
      clearDraft();
      expect(readDraft()).toBeNull();
    } finally {
      Object.defineProperty(window, "location", { value: original, configurable: true, writable: true });
    }
  });

  it("renews the session for the person's activity at most once a minute, never when signed out or for polling", () => {
    const post = vi.spyOn(axios, "post").mockResolvedValue({});
    try {
      resetRefreshClock();
      document.cookie = "mn_csrf=abc123; Path=/";
      refreshForActivity();
      expect(post).not.toHaveBeenCalled(); // signed out
      document.cookie = "mn_session=1; Path=/";
      runRequestInterceptors(apiClient, { url: "/api/v1/rules", headers: new AxiosHeaders() } as InternalAxiosRequestConfig);
      expect(post).not.toHaveBeenCalled(); // a request (polling) is not activity
      const stop = watchActivity();
      window.dispatchEvent(new Event("keydown"));
      window.dispatchEvent(new Event("pointerdown"));
      stop();
      expect(post).toHaveBeenCalledTimes(1);
      expect(post).toHaveBeenCalledWith("/api/v1/auth/refresh", null, { headers: { "X-CSRF-Token": "abc123" } });
      window.dispatchEvent(new Event("keydown"));
      expect(post).toHaveBeenCalledTimes(1); // unsubscribed
    } finally {
      post.mockRestore();
      document.cookie = "mn_session=; Path=/; Max-Age=0";
      document.cookie = "mn_csrf=; Path=/; Max-Age=0";
    }
  });
});

describe("apiClient step-up", () => {
  const stepUp = (steppedUp = false) => ({
    config: { method: "post", url: "/api/v1/writeback/approve/1", steppedUp },
    response: { status: 401, headers: { "x-meridian-step-up": "required" }, data: { detail: "Confirm it is you" } },
  });

  it("reads the step-up header, never an ordinary 401", () => {
    expect(stepUpRequired(401, { "x-meridian-step-up": "required" })).toBe(true);
    expect(stepUpRequired(401, new AxiosHeaders({ "X-Meridian-Step-Up": "required" }))).toBe(true);
    expect(stepUpRequired(401, {})).toBe(false);
    expect(stepUpRequired(403, { "x-meridian-step-up": "required" })).toBe(false);
  });

  it("asks once, repeats the request after a confirm, and keeps the session either way", async () => {
    document.cookie = "mn_session=1; Path=/";
    const request = vi.spyOn(apiClient, "request").mockResolvedValue({ data: { ok: true } });
    const asker = vi.fn().mockResolvedValue(true);
    const stop = onStepUpRequired(asker);
    try {
      await runResponseErrorInterceptors(apiClient, stepUp());
      expect(asker).toHaveBeenCalledTimes(1);
      expect(request).toHaveBeenCalledWith(expect.objectContaining({ url: "/api/v1/writeback/approve/1", steppedUp: true }));
      await runResponseErrorInterceptors(apiClient, stepUp(true)); // the repeat asked again: never a loop
      expect(asker).toHaveBeenCalledTimes(1);
      asker.mockResolvedValue(false);
      request.mockClear();
      await runResponseErrorInterceptors(apiClient, stepUp());
      expect(request).not.toHaveBeenCalled(); // cancelled: the action fails in place
      expect(document.cookie).toContain("mn_session=1");
    } finally {
      stop();
      request.mockRestore();
      document.cookie = "mn_session=; Path=/; Max-Age=0";
    }
  });
});
