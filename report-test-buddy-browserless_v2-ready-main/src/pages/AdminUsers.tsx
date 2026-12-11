import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { isRtbAuth } from "@/lib/authMode";
import { useAuth } from "@/contexts/AuthContext";
import * as usersApi from "@/api/users";
import { ApiError } from "@/api/client";

async function invokeAdminUsers(actionPath: string, body: Record<string, unknown>) {
  if (isRtbAuth()) throw new Error("invokeAdminUsers is not available in rtb");
  const { invokeFunction } = await import("@/lib/functions");
  return invokeFunction(actionPath, body);
}
import { AppLayout } from "@/components/AppLayout";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DialogFooter,
  DialogDescription,
} from "@/components/ui/dialog";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import { Plus, Trash2, KeyRound } from "lucide-react";

type AdminUserRow = {
  id: string;
  email: string;
  roles?: string[];
  is_active?: boolean;
  must_change_password?: boolean;
  last_sign_in_at?: string | null;
};

function passwordPolicyError(pw: string): string | null {
  if (pw.length < 12) return "Password must be at least 12 characters";
  if (pw.length > 64) return "Password must be at most 64 characters";
  return null;
}

function apiErrorMessage(e: unknown): string {
  return e instanceof ApiError ? e.code : (e as Error)?.message || "Request failed";
}

export default function AdminUsers() {
  const rtb = isRtbAuth();
  const { user: currentUser } = useAuth();
  const qc = useQueryClient();
  const queryKey = ["admin-users", rtb ? "rtb" : "supabase"];

  const { data, isLoading, error: loadError, refetch } = useQuery({
    queryKey,
    queryFn: async (): Promise<AdminUserRow[]> => {
      if (rtb) {
        return usersApi.listUsers();
      }
      const { data, error } = await invokeAdminUsers("admin-users", {});
      if (error) throw error;
      return data?.users ?? [];
    },
  });

  const refresh = () => qc.invalidateQueries({ queryKey });

  const setRole = async (user_id: string, enable: boolean) => {
    try {
      if (rtb) {
        await usersApi.patchUser(user_id, { role: enable ? "admin" : "user" });
      } else {
        const { error } = await invokeAdminUsers(`admin-users?action=set-role`, {
          user_id,
          role: "admin",
          enable,
        });
        if (error) throw error;
      }
      toast.success("Role updated");
      refresh();
    } catch (e) {
      toast.error(apiErrorMessage(e));
    }
  };

  const disableUser = async (user_id: string) => {
    try {
      if (rtb) {
        await usersApi.patchUser(user_id, { is_active: false });
      } else {
        toast.error("Disable is only supported in RTB mode");
        return;
      }
      toast.success("User disabled");
      refresh();
    } catch (e) {
      toast.error(apiErrorMessage(e));
    }
  };

  return (
    <AppLayout>
      <div className="p-8 space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-semibold">Users</h1>
            <p className="text-sm text-muted-foreground">Create accounts, reset passwords, manage admin role.</p>
          </div>
          <CreateUserDialog rtb={rtb} onCreated={refresh} />
        </div>

        <Card>
          <CardHeader><CardTitle>{(data || []).length} users</CardTitle></CardHeader>
          <CardContent className="space-y-1">
            {isLoading && <div className="text-sm text-muted-foreground">Loading…</div>}
            {(data || []).map((u) => {
              const isSelf = currentUser?.id === u.id;
              const roles = u.roles || [];
              const active = u.is_active !== false;
              return (
                <div key={u.id} className="flex items-center gap-3 p-3 border border-border rounded-md flex-wrap">
                  <div className="flex-1 min-w-0">
                    <div className="text-sm font-medium truncate">{u.email}</div>
                    {!rtb && (
                      <div className="text-xs text-muted-foreground mono">
                        {`last seen ${
                          u.last_sign_in_at ? new Date(u.last_sign_in_at).toLocaleString() : "never"
                        }`}
                      </div>
                    )}
                  </div>
                  {!active && (
                    <Badge variant="secondary" className="text-[10px] uppercase">
                      Inactive
                    </Badge>
                  )}
                  <div className="flex flex-wrap gap-1">
                    {roles.map((r) => (
                      <Badge key={r} variant="outline" className="mono text-[10px] uppercase">
                        {r}
                      </Badge>
                    ))}
                  </div>
                  <div className="flex items-center gap-2">
                    <Label htmlFor={`adm-${u.id}`} className="text-xs">
                      Admin
                    </Label>
                    <Switch
                      id={`adm-${u.id}`}
                      checked={roles.includes("admin")}
                      disabled={isSelf}
                      onCheckedChange={(v) => setRole(u.id, v)}
                    />
                  </div>
                  <ResetPasswordDialog rtb={rtb} userId={u.id} email={u.email} />
                  <DeleteUserDialog
                    rtb={rtb}
                    userId={u.id}
                    email={u.email}
                    disabled={isSelf}
                    onChanged={refresh}
                    onDisable={() => disableUser(u.id)}
                  />
                </div>
              );
            })}
            {loadError && (
              <div className="flex items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
                <span className="flex-1">Couldn't load users: {(loadError as Error).message}</span>
                <Button size="sm" variant="outline" onClick={() => refetch()}>
                  Retry
                </Button>
              </div>
            )}
            {!isLoading && !loadError && !data?.length && (
              <div className="text-sm text-muted-foreground">No users.</div>
            )}
          </CardContent>
        </Card>
      </div>
    </AppLayout>
  );
}

function CreateUserDialog({ rtb, onCreated }: { rtb: boolean; onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [admin, setAdmin] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (!email || !password) return toast.error("Email + password required");
    const policyErr = passwordPolicyError(password);
    if (policyErr) return toast.error(policyErr);
    setBusy(true);
    try {
      if (rtb) {
        await usersApi.createUser({
          email,
          temporary_password: password,
          role: admin ? "admin" : "user",
        });
      } else {
        const { error } = await invokeAdminUsers("admin-users?action=create", {
          email,
          password,
          role: admin ? "admin" : "user",
        });
        if (error) throw error;
      }
      toast.success("User created");
      setOpen(false);
      setEmail("");
      setPassword("");
      setAdmin(false);
      onCreated();
    } catch (e) {
      toast.error(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus className="h-4 w-4 mr-1" /> Create user
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader><DialogTitle>New user</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <Input placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)} />
          <Input
            placeholder={rtb ? "Temporary password" : "Password"}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {rtb && <p className="text-xs text-muted-foreground">12–64 characters.</p>}
          <div className="flex items-center gap-2">
            <Switch id="ca" checked={admin} onCheckedChange={setAdmin} />
            <Label htmlFor="ca">Make admin</Label>
          </div>
        </div>
        <DialogFooter>
          <Button onClick={submit} disabled={busy}>
            {busy ? "Creating…" : "Create"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ResetPasswordDialog({
  rtb,
  userId,
  email,
}: {
  rtb: boolean;
  userId: string;
  email: string;
}) {
  const [open, setOpen] = useState(false);
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    const policyErr = passwordPolicyError(pw);
    if (policyErr) return toast.error(policyErr);
    setBusy(true);
    try {
      if (rtb) {
        await usersApi.patchUser(userId, { temporary_password: pw });
      } else {
        const { error } = await invokeAdminUsers("admin-users?action=reset-password", {
          user_id: userId,
          password: pw,
        });
        if (error) throw error;
      }
      toast.success("Password reset");
      setOpen(false);
      setPw("");
    } catch (e) {
      toast.error(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="icon" variant="ghost" title="Reset password">
          <KeyRound className="h-4 w-4" />
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Reset password — {email}</DialogTitle>
        </DialogHeader>
        <Input placeholder="New password" type="password" value={pw} onChange={(e) => setPw(e.target.value)} />
        {rtb && <p className="text-xs text-muted-foreground">12–64 characters. User must change on next sign-in.</p>}
        <DialogFooter>
          <Button onClick={submit} disabled={busy}>
            {busy ? "Saving…" : "Reset"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function DeleteUserDialog({
  rtb,
  userId,
  email,
  disabled,
  onChanged,
  onDisable,
}: {
  rtb: boolean;
  userId: string;
  email: string;
  disabled?: boolean;
  onChanged: () => void;
  onDisable: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<usersApi.UserDeletePreview | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [blockDelete, setBlockDelete] = useState(false);

  const loadPreview = async () => {
    if (!rtb) return;
    setLoadingPreview(true);
    setPreview(null);
    setBlockDelete(false);
    try {
      const p = await usersApi.deletePreview(userId);
      setPreview(p);
      setBlockDelete(!p.can_delete);
    } catch (e) {
      toast.error(apiErrorMessage(e));
      setOpen(false);
    } finally {
      setLoadingPreview(false);
    }
  };

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    if (next && rtb) void loadPreview();
    if (!next) {
      setPreview(null);
      setBlockDelete(false);
    }
  };

  const runDelete = async () => {
    setBusy(true);
    try {
      if (rtb) {
        await usersApi.deleteUser(userId);
      } else {
        if (!confirm(`Delete ${email}?`)) return;
        const { error } = await invokeAdminUsers("admin-users?action=delete", { user_id: userId });
        if (error) throw error;
      }
      toast.success("User deleted");
      setOpen(false);
      onChanged();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && (e.code === "in_use" || e.body?.blocking)) {
        setBlockDelete(true);
        toast.error("User is in use and cannot be deleted");
        return;
      }
      toast.error(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const supabaseDelete = async () => {
    if (!confirm(`Delete ${email}?`)) return;
    await runDelete();
  };

  if (!rtb) {
    return (
      <Button size="icon" variant="ghost" disabled={disabled} onClick={supabaseDelete}>
        <Trash2 className="h-4 w-4 text-destructive" />
      </Button>
    );
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        <Button size="icon" variant="ghost" disabled={disabled} title="Delete user">
          <Trash2 className="h-4 w-4 text-destructive" />
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Delete user — {email}</DialogTitle>
          <DialogDescription>Review impact before deleting this account.</DialogDescription>
        </DialogHeader>
        {loadingPreview && <p className="text-sm text-muted-foreground">Loading preview…</p>}
        {preview && (
          <div className="space-y-2 text-sm">
            <div>Roles: {preview.roles.join(", ") || "—"}</div>
            <div>Sessions: {preview.sessions}</div>
            {preview.blocking.length > 0 && (
              <div className="space-y-1">
                <div className="font-medium">Blocking references</div>
                <ul className="list-disc pl-5 text-muted-foreground">
                  {preview.blocking.map((b) => (
                    <li key={b.table}>
                      {b.table}: {b.count}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
        {blockDelete && (
          <p className="text-sm text-destructive">
            This user cannot be deleted while referenced. You can disable the account instead.
          </p>
        )}
        <DialogFooter className="gap-2 sm:gap-0">
          {blockDelete && (
            <Button
              variant="secondary"
              onClick={() => {
                onDisable();
                setOpen(false);
              }}
            >
              Disable instead
            </Button>
          )}
          <Button variant="destructive" onClick={runDelete} disabled={busy || blockDelete || loadingPreview}>
            {busy ? "Deleting…" : "Delete"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}