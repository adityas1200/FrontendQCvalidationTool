import { apiFetch } from "./client";

export type UserRole = "user" | "admin";

export type UserRow = {
  id: string;
  email: string;
  roles: string[];
  is_active: boolean;
  must_change_password: boolean;
};

export type UserDeleteBlocking = {
  table: string;
  count: number;
};

export type UserDeletePreview = {
  user_id: string;
  email: string;
  sessions: number;
  roles: string[];
  blocking: UserDeleteBlocking[];
  can_delete: boolean;
};

export function listUsers() {
  return apiFetch<UserRow[]>("/api/v1/users");
}

export function createUser(body: {
  email: string;
  temporary_password: string;
  role: UserRole;
}) {
  return apiFetch<UserRow>("/api/v1/users", { method: "POST", json: body });
}

export function patchUser(
  id: string,
  body: {
    email?: string;
    role?: UserRole;
    is_active?: boolean;
    temporary_password?: string;
  },
) {
  return apiFetch<UserRow>(`/api/v1/users/${id}`, { method: "PATCH", json: body });
}

export function deletePreview(id: string) {
  return apiFetch<UserDeletePreview>(`/api/v1/users/${id}/delete-preview`);
}

export function deleteUser(id: string) {
  return apiFetch<void>(`/api/v1/users/${id}`, { method: "DELETE" });
}