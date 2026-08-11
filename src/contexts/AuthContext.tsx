import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, type LocalProfile, type LocalUser } from "@/lib/api";
import {
  clearDeviceTokenCache,
  getSessionToken,
  hasDeviceCredential,
} from "@/lib/device-token";
import { isDesktop } from "@/lib/platform";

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
      if (isDesktop()) {
        const hasCred = await hasDeviceCredential();
        if (!hasCred) {
          setUser(null);
          setSession(null);
          setProfile(null);
          setBackendError(
            "Device credential not found. Place the token at ~/.config/xsimon-prompt-generator/device-token (mode 600). The credential never enters the webview.",
          );
          return;
        }
      }

      // Short-lived session only — Rust exchanges the device credential.
      let token: string | null = null;
      try {
        token = await getSessionToken(true);
      } catch (sessionErr) {
        setUser(null);
        setSession(null);
        setProfile(null);
        setBackendError(
          sessionErr instanceof Error
            ? sessionErr.message
            : "Could not create a backend session. Check the SSH tunnel and Ubuntu backend.",
        );
        return;
      }
      if (!token) {
        setUser(null);
        setSession(null);
        setProfile(null);
        setBackendError(
          isDesktop()
            ? "Could not create a backend session. Check the SSH tunnel and Ubuntu backend."
            : "Desktop shell required. The browser cannot hold the device credential.",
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
    try {
      await api.delete("session").catch(() => undefined);
    } catch {
      /* ignore */
    }
    clearDeviceTokenCache();
    setUser(null);
    setSession(null);
    setProfile(null);
    setBackendError("Session cleared. Restart or reconnect to mint a new short-lived session.");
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
