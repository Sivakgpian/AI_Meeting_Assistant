import { useEffect } from "react";
import { Navigate, Outlet, useLocation } from "react-router";
import { useAuth } from "@/lib/auth";
import { useSetupStatus } from "@/lib/queries";
import { useTheme } from "@/lib/theme";
import { PageLoader } from "@/components/ui/empty";

/** Boots the auth session once and applies the theme. */
export function Root() {
  const bootstrap = useAuth((s) => s.bootstrap);
  const initTheme = useTheme((s) => s.init);
  useEffect(() => {
    initTheme();
    void bootstrap();
  }, [bootstrap, initTheme]);
  return <Outlet />;
}

export function RequireAuth() {
  const status = useAuth((s) => s.status);
  const setup = useSetupStatus();
  const location = useLocation();
  if (status === "loading" || setup.isLoading) return <PageLoader />;
  if (setup.data?.needs_setup) return <Navigate to="/setup" replace />;
  if (status !== "authenticated") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <Outlet />;
}

export function RequireOrgAdmin() {
  const user = useAuth((s) => s.user);
  if (!user?.is_org_admin) return <Navigate to="/" replace />;
  return <Outlet />;
}

/** Login/setup/invite pages: bounce signed-in users to the app. */
export function PublicOnly() {
  const status = useAuth((s) => s.status);
  if (status === "loading") return <PageLoader />;
  if (status === "authenticated") return <Navigate to="/" replace />;
  return <Outlet />;
}
