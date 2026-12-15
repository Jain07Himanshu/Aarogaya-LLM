import { createContext, useContext, useState, type ReactNode } from "react";

interface AdminAuthContextValue {
  adminToken: string;
  setAdminToken: (token: string) => void;
  clearAdminToken: () => void;
}

const AdminAuthContext = createContext<AdminAuthContextValue | null>(null);

/**
 * Shared React state for X-Admin-Token.
 * Stored strictly in React memory for the current tab session and never persisted
 * to localStorage, sessionStorage, cookies, or logs.
 */
export function AdminAuthProvider({ children }: { children: ReactNode }) {
  const [adminToken, setAdminToken] = useState("");
  return (
    <AdminAuthContext.Provider
      value={{
        adminToken,
        setAdminToken,
        clearAdminToken: () => setAdminToken(""),
      }}
    >
      {children}
    </AdminAuthContext.Provider>
  );
}

export function useAdminAuth(): AdminAuthContextValue {
  const ctx = useContext(AdminAuthContext);
  const [fallbackToken, setFallbackToken] = useState("");
  if (ctx) {
    return ctx;
  }
  return {
    adminToken: fallbackToken,
    setAdminToken: setFallbackToken,
    clearAdminToken: () => setFallbackToken(""),
  };
}
