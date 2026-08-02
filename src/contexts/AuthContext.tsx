import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type LocalProfile, type LocalUser } from "@/lib/api";
import { clearDeviceTokenCache, getDeviceToken } from "@/lib/device-token";

interface AuthContextType {
  user: LocalUser | null;
  session: { access_token: string } | null;
  profile: LocalProfile | null;
  loading: boolean;
  backendError: string | null;
  signOut: () => Promise<void>;
  refreshProfile: () => Promise<void>;
  refreshAuth: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<LocalUser | null>(null);
  const [session, setSession] = useState<{ access_token: string } | null>(null);
  const [profile, setProfile] = useState<LocalProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [backendError, setBackendError] = useState<string | null>(null);

  const refreshAuth = useCallback(async () => {
    setLoading(true);
    setBackendError(null);
    try {
      const token = await getDeviceToken();
      if (!token) {
        setUser(null);
        setSession(null);
        setProfile(null);
        setBackendError(
          "Device credential not found. Place the shared token at ~/.config/xsimon-agent/device-token (mode 600).",
        );
        return;
      }
      setSession({ access_token: token });
      const me = await api.me();
      setUser(me.user);
      setProfile(me.profile);
    } catch (e) {
      setUser(null);
      setSession(null);
      setProfile(null);
      setBackendError(
        e instanceof Error
          ? e.message
          : "Cannot reach the local backend. Check the SSH tunnel and Ubuntu service.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const refreshProfile = async () => {
    try {
      const me = await api.me();
      setProfile(me.profile);
      setUser(me.user);
    } catch {
      /* ignore */
    }
  };

  const signOut = async () => {
    clearDeviceTokenCache();
    setUser(null);
    setSession(null);
    setProfile(null);
    setBackendError("Signed out of this session. Restart the app to re-read the device credential.");
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        session,
        profile,
        loading,
        backendError,
        signOut,
        refreshProfile,
        refreshAuth,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within AuthProvider");
  return context;
};
