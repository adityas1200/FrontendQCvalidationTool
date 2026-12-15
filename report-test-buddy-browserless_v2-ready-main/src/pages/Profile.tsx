import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { changePassword } from "@/api/auth";
import { ApiError } from "@/api/client";
import { isRtbAuth } from "@/lib/authMode";
import { useAuth } from "@/contexts/AuthContext";
import { useTheme } from "@/contexts/ThemeContext";
import { AppLayout } from "@/components/AppLayout";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Moon, Sun } from "lucide-react";
import { toast } from "sonner";

function passwordPolicyError(pw: string): string | null {
  if (pw.length < 12) return "Password must be at least 12 characters";
  if (pw.length > 64) return "Password must be at most 64 characters";
  return null;
}

export default function Profile() {
  const rtb = isRtbAuth();
  const [searchParams] = useSearchParams();
  const redirectedForPasswordChange = searchParams.get("reason") === "password_change_required";
  const { user, roles, mustChangePassword, signOut, refreshRoles } = useAuth();
  const { theme, setTheme } = useTheme();
  const [currentPw, setCurrentPw] = useState("");
  const [pw, setPw] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);

  const updatePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    const policyErr = passwordPolicyError(pw);
    if (policyErr) return toast.error(policyErr);
    if (pw !== confirm) return toast.error("Passwords don't match");
    if (rtb && !currentPw) return toast.error("Current password is required");
    setBusy(true);
    try {
      if (rtb) {
        await changePassword(currentPw, pw);
        await refreshRoles();
      } else {
        const { supabase } = await import("@/integrations/supabase/client");
        const { error } = await supabase.auth.updateUser({ password: pw });
        if (error) throw error;
      }
      toast.success("Password updated");
      setCurrentPw("");
      setPw("");
      setConfirm("");
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError ? err.code : (err as { message?: string })?.message || "Update failed";
      toast.error(msg);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AppLayout>
      <div className="w-full max-w-2xl mx-auto p-8 space-y-6">
        <div className="text-center">
          <h1 className="text-2xl font-semibold">Profile</h1>
          <p className="text-sm text-muted-foreground">Your account and password.</p>
        </div>

        {rtb && (mustChangePassword || redirectedForPasswordChange) && (
          <Alert variant="destructive">
            <AlertTitle>Password change required</AlertTitle>
            <AlertDescription>You must change your password in Profile → Change Password before accessing screens, runs, or dashboard data.</AlertDescription>
          </Alert>
        )}

        <Card className="shadow-sm">
          <CardHeader><CardTitle className="text-base">Account</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div><span className="text-muted-foreground">Email:</span> {user?.email}</div>
            <div><span className="text-muted-foreground">Roles:</span> {roles.join(", ") || "—"}</div>
            <div><span className="text-muted-foreground">User ID:</span> <span className="mono text-xs">{user?.id}</span></div>
            <Button variant="outline" size="sm" onClick={signOut}>Sign out</Button>
          </CardContent>
        </Card>

        <Card className="shadow-sm">
          <CardHeader><CardTitle className="text-base">Appearance</CardTitle></CardHeader>
          <CardContent>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                {theme === "dark" ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
                <div>
                  <div className="text-sm font-medium">Dark mode</div>
                  <div className="text-xs text-muted-foreground">Toggle between light and dark themes.</div>
                </div>
              </div>
              <Switch
                checked={theme === "dark"}
                onCheckedChange={(checked) => setTheme(checked ? "dark" : "light")}
                aria-label="Toggle dark mode"
              />
            </div>
          </CardContent>
        </Card>

        <Card className="shadow-sm">
          <CardHeader><CardTitle className="text-base">Change password</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={updatePassword} className="space-y-3">
              {rtb && (
                <div className="space-y-1">
                  <Label htmlFor="cur-pw">Current password</Label>
                  <Input
                    id="cur-pw"
                    type="password"
                    autoComplete="current-password"
                    value={currentPw}
                    onChange={(e) => setCurrentPw(e.target.value)}
                  />
                </div>
              )}
              <div className="space-y-1">
                <Label htmlFor="pw">New password</Label>
                <Input
                  id="pw"
                  type="password"
                  autoComplete="new-password"
                  value={pw}
                  onChange={(e) => setPw(e.target.value)}
                />
                {rtb && (
                  <p className="text-xs text-muted-foreground">12–64 characters.</p>
                )}
              </div>
              <div className="space-y-1">
                <Label htmlFor="cp">Confirm</Label>
                <Input
                  id="cp"
                  type="password"
                  autoComplete="new-password"
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                />
              </div>
              <Button type="submit" disabled={busy}>{busy ? "Saving…" : "Update password"}</Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </AppLayout>
  );
}