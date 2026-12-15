import { afterEach, describe, expect, it, vi } from "vitest";
import { apiFetch, ApiError, RTB_AUTH_NAVIGATION_EVENT } from "./client";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

function errorResponse(status: number, error: string) {
  return new Response(JSON.stringify({ error }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("RTB API authentication navigation", () => {
  it("routes password_change_required to Profile from any apiFetch caller", async () => {
    vi.stubEnv("VITE_AUTH_MODE", "rtb");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(errorResponse(403, "password_change_required")));
    const listener = vi.fn();
    window.addEventListener(RTB_AUTH_NAVIGATION_EVENT, listener);
    await expect(apiFetch("/api/v1/dashboard/summary")).rejects.toMatchObject<ApiError>({
      status: 403,
      code: "password_change_required",
    });
    window.removeEventListener(RTB_AUTH_NAVIGATION_EVENT, listener);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(listener.mock.calls[0][0].detail).toEqual({ to: "/profile?reason=password_change_required" });
  });

  it("routes 401 to login", async () => {
    vi.stubEnv("VITE_AUTH_MODE", "rtb");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(errorResponse(401, "unauthorized")));
    const listener = vi.fn();
    window.addEventListener(RTB_AUTH_NAVIGATION_EVENT, listener);
    await expect(apiFetch("/api/v1/runs")).rejects.toMatchObject<ApiError>({ status: 401, code: "unauthorized" });
    window.removeEventListener(RTB_AUTH_NAVIGATION_EVENT, listener);
    expect(listener.mock.calls[0][0].detail).toEqual({ to: "/auth" });
  });

  it("does not redirect for other API errors or Supabase mode", async () => {
    const listener = vi.fn();
    window.addEventListener(RTB_AUTH_NAVIGATION_EVENT, listener);
    vi.stubEnv("VITE_AUTH_MODE", "rtb");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(errorResponse(403, "admin_required")));
    await expect(apiFetch("/api/v1/settings")).rejects.toBeInstanceOf(ApiError);
    vi.stubEnv("VITE_AUTH_MODE", "supabase");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(errorResponse(401, "unauthorized")));
    await expect(apiFetch("/api/v1/dashboard/summary")).rejects.toBeInstanceOf(ApiError);
    window.removeEventListener(RTB_AUTH_NAVIGATION_EVENT, listener);
    expect(listener).not.toHaveBeenCalled();
  });
});
