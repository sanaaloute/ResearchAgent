import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  authApi,
  billingApi,
  refreshTokens,
  request,
  setOnAuthFailure,
  tokenStore,
  type AuthTokens,
} from "./api";

const tokens = (suffix: string): AuthTokens => ({
  access_token: `access-${suffix}`,
  refresh_token: `refresh-${suffix}`,
  token_type: "bearer",
  expires_in: 3600,
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("API client token refresh", () => {
  const onAuthFailure = vi.fn();

  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
    onAuthFailure.mockClear();
    setOnAuthFailure(onAuthFailure);
  });

  it("stores and clears tokens in localStorage", () => {
    tokenStore.setTokens(tokens("a"));
    expect(tokenStore.getAccessToken()).toBe("access-a");
    expect(tokenStore.getRefreshToken()).toBe("refresh-a");
    tokenStore.clear();
    expect(tokenStore.getAccessToken()).toBeNull();
    expect(tokenStore.getRefreshToken()).toBeNull();
  });

  it("refreshes once on 401 and retries the original request with the new token", async () => {
    tokenStore.setTokens(tokens("old"));

    const fetchMock = vi
      .fn<typeof fetch>()
      // Original request → expired token
      .mockResolvedValueOnce(jsonResponse({ detail: "token expired" }, 401))
      // Refresh call → rotating tokens
      .mockResolvedValueOnce(jsonResponse({ tokens: tokens("new") }))
      // Retried original request → success
      .mockResolvedValueOnce(jsonResponse({ id: "u1", email: "a@b.c" }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await request<{ id: string }>("/auth/me");

    expect(result.id).toBe("u1");
    expect(fetchMock).toHaveBeenCalledTimes(3);

    // Refresh endpoint called with the old refresh token
    const [refreshUrl, refreshInit] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(refreshUrl).toBe("/api/v1/auth/refresh");
    expect(JSON.parse(refreshInit.body as string)).toEqual({ refresh_token: "refresh-old" });

    // Retry carries the new access token
    const [, retryInit] = fetchMock.mock.calls[2] as [string, RequestInit];
    expect((retryInit.headers as Record<string, string>).Authorization).toBe("Bearer access-new");

    // New tokens are persisted (rotation)
    expect(tokenStore.getAccessToken()).toBe("access-new");
    expect(tokenStore.getRefreshToken()).toBe("refresh-new");
  });

  it("shares a single in-flight refresh across concurrent 401s (single-flight)", async () => {
    tokenStore.setTokens(tokens("old"));

    let refreshCalls = 0;
    const fetchMock = vi.fn<typeof fetch>().mockImplementation((input, init) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return Promise.resolve(jsonResponse({ tokens: tokens("new") }));
      }
      if (headers.Authorization === "Bearer access-new") {
        return Promise.resolve(jsonResponse({ ok: true }));
      }
      return Promise.resolve(jsonResponse({ detail: "expired" }, 401));
    });
    vi.stubGlobal("fetch", fetchMock);

    const [a, b] = await Promise.all([
      request<{ ok: boolean }>("/orgs"),
      request<{ ok: boolean }>("/workspaces"),
    ]);

    expect(a.ok).toBe(true);
    expect(b.ok).toBe(true);
    expect(refreshCalls).toBe(1);
  });

  it("clears tokens and notifies when the refresh token is rejected", async () => {
    tokenStore.setTokens(tokens("old"));

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "invalid refresh token" }, 401));
    vi.stubGlobal("fetch", fetchMock);

    await expect(request("/auth/me")).rejects.toBeInstanceOf(ApiError);
    expect(tokenStore.getAccessToken()).toBeNull();
    expect(tokenStore.getRefreshToken()).toBeNull();
    expect(onAuthFailure).toHaveBeenCalledTimes(1);
  });

  it("fails fast when no refresh token is available", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    vi.stubGlobal("fetch", fetchMock);

    await expect(refreshTokens()).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(onAuthFailure).toHaveBeenCalledTimes(1);
  });

  it("surfaces the server error detail for non-auth failures", async () => {
    tokenStore.setTokens(tokens("a"));
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ detail: "Plan limit reached" }, 403)),
    );

    const err = await request("/orgs").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(403);
    expect((err as ApiError).detail).toBe("Plan limit reached");
  });
});

describe("billing checkout client", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("posts the plan id to /billing/checkout and returns the checkout url", async () => {
    tokenStore.setTokens(tokens("a"));
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse({ checkout_url: "https://checkout.paddle.com/txn_1" }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await billingApi.checkout({ plan_id: "plan-1" });

    expect(result.checkout_url).toBe("https://checkout.paddle.com/txn_1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/billing/checkout");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ plan_id: "plan-1" });
  });

  it("surfaces 503 (Paddle unconfigured) so the page can fall back", async () => {
    tokenStore.setTokens(tokens("a"));
    vi.stubGlobal(
      "fetch",
      vi
        .fn<typeof fetch>()
        .mockResolvedValue(jsonResponse({ detail: "Paddle is not configured" }, 503)),
    );

    const err = await billingApi.checkout({ plan_id: "plan-1" }).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(503);
  });

  it("posts to /billing/portal and returns the portal url", async () => {
    tokenStore.setTokens(tokens("a"));
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(jsonResponse({ portal_url: "https://customer-portal.paddle.com/cpl_1" }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await billingApi.portal();

    expect(result.portal_url).toBe("https://customer-portal.paddle.com/cpl_1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/billing/portal");
    expect(init.method).toBe("POST");
  });
});

describe("enterprise SSO client", () => {
  it("builds the SAML login redirect URL for an org slug", () => {
    expect(authApi.samlLoginUrl("acme-corp")).toBe("/api/v1/auth/saml/acme-corp/login");
    expect(authApi.samlLoginUrl("acme corp")).toBe("/api/v1/auth/saml/acme%20corp/login");
  });
});
