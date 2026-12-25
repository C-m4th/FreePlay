import { useEffect, useState, type ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { AUTH_EXPIRED_EVENT, getAdminToken } from "../lib/auth";

export function RequireAdmin({ children }: { children: ReactNode }) {
  const [authState, setAuthState] = useState<"ok" | "missing" | "expired">(() =>
    getAdminToken() ? "ok" : "missing",
  );

  useEffect(() => {
    const handleExpired = () => {
      setAuthState("expired");
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired);
  }, []);

  if (authState === "expired") {
    return <Navigate to="/admin/login?expired=1" replace />;
  }
  if (authState === "missing") {
    return <Navigate to="/admin/login" replace />;
  }

  return <>{children}</>;
}
