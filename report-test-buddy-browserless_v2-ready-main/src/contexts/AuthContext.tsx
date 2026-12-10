import { createContext, useContext, useEffect, useState, ReactNode } from "react";
import { Session, User } from "@supabase/supabase-js";
import { supabase } from "@/integrations/supabase/client";
import { isRtbAuth } from "@/lib/authMode";
import * as rtbAuth from "@/api/auth";

type AppUser = User | { id: string; email?: string | null };

type Ctx = {
  user: AppUser | null;
  session: Session | null;
  roles: string[];
  isAdmin: boolean;
  mustChangePassword: boolean;
  loading: boolean;
  refreshRoles: () => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthCtx = createContext<Ctx>({
  user: null,
  session: null,
  roles: [],
  isAdmin: false,
  mustChangePassword: false,
  loading: true,
  refreshRoles: async () => {},
  signOut: async () => {},
});

function SupabaseAuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [roles, setRoles] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);

  const loadRoles = async (uid: string | null) => {
    if (!uid) return setRoles([]);
    const { data } = await supabase.from("user_roles").select("role").eq("user_id", uid);
    setRoles((data || []).map((r: any) => r.role));
  };

  useEffect(() => {
    const { data: sub } = supabase.auth.onAuthStateChange((event, sess) => {
      // TOKEN_REFRESHED can briefly report a null session on this VDI. Keep
      // the current user so ProtectedRoute does not bounce to /auth.
      if (event === "TOKEN_REFRESHED" && !sess) return;
      setSession(sess);
      setUser(sess?.user ?? null);
      setTimeout(() => loadRoles(sess?.user?.id ?? null), 0);
    });
    supabase.auth.getSession().then(({ data: { session } }) => {
      setSession(session);
      setUser(session?.user ?? null);
      loadRoles(session?.user?.id ?? null).finally(() => setLoading(false));
    });
    return () => sub.subscription.unsubscribe();
  }, []);

  return (
    <AuthCtx.Provider
      value={{
        user,
        session,
        roles,
        isAdmin: roles.includes("admin"),
        mustChangePassword: false,
        loading,
        refreshRoles: () => loadRoles(user?.id ?? null),
        signOut: async () => {
          await supabase.auth.signOut();
        },
      }}
    >
      {children}
    </AuthCtx.Provider>
  );
}

function RtbAuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AppUser | null>(null);
  const [roles, setRoles] = useState<string[]>([]);
  const [mustChangePassword, setMustChangePassword] = useState(false);
  const [loading, setLoading] = useState(true);

  const loadMe = async () => {
    try {
      const data = await rtbAuth.me();
      setUser({ id: data.id, email: data.email });
      setRoles(data.roles || []);
      setMustChangePassword(Boolean(data.must_change_password));
    } catch {
      setUser(null);
      setRoles([]);
      setMustChangePassword(false);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadMe();
  }, []);

  return (
    <AuthCtx.Provider
      value={{
        user,
        session: null,
        roles,
        isAdmin: roles.includes("admin"),
        mustChangePassword,
        loading,
        refreshRoles: async () => {
          await loadMe();
        },
        signOut: async () => {
          try {
            await rtbAuth.logout();
          } finally {
            setUser(null);
            setRoles([]);
            setMustChangePassword(false);
          }
        },
      }}
    >
      {children}
    </AuthCtx.Provider>
  );
}

export function AuthProvider({ children }: { children: ReactNode }) {
  if (isRtbAuth()) {
    return <RtbAuthProvider>{children}</RtbAuthProvider>;
  }
  return <SupabaseAuthProvider>{children}</SupabaseAuthProvider>;
}

export const useAuth = () => useContext(AuthCtx);
