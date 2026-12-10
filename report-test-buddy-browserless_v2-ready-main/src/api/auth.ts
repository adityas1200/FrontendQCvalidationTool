import { apiFetch } from "./client";

export type MeResponse = {
  id: string;
  email: string;
  roles: string[];
  must_change_password: boolean;
};

export function login(email: string, password: string) {
  return apiFetch<{ status?: string }>("/api/v1/auth/login", {
    method: "POST",
    json: { email, password },
  });
}

export function logout() {
  return apiFetch<{ status?: string }>("/api/v1/auth/logout", { method: "POST" });
}

export function me() {
  return apiFetch<MeResponse>("/api/v1/auth/me");
}

export function changePassword(current_password: string, new_password: string) {
  return apiFetch<{ status?: string }>("/api/v1/auth/change-password", {
    method: "POST",
    json: { current_password, new_password },
  });
}
