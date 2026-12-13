import { createBrowserRouter } from "react-router";
import { PublicOnly, RequireAuth, RequireOrgAdmin, Root } from "@/app/guards";
import { AppShell } from "@/app/shell";
import { AuthLayout } from "@/pages/auth/AuthLayout";
import { InvitePage } from "@/pages/auth/InvitePage";
import { LoginPage } from "@/pages/auth/LoginPage";
import { SetupPage } from "@/pages/auth/SetupPage";
import { AuditPage } from "@/pages/admin/AuditPage";
import { SystemPage } from "@/pages/admin/SystemPage";
import { UsersPage } from "@/pages/admin/UsersPage";
import { ActionItemsPage } from "@/pages/ActionItemsPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { ErrorPage } from "@/pages/ErrorPage";
import { MeetingDetailPage } from "@/pages/meetings/MeetingDetailPage";
import { MeetingsPage } from "@/pages/meetings/MeetingsPage";
import { UploadPage } from "@/pages/meetings/UploadPage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { TeamDetailPage } from "@/pages/teams/TeamDetailPage";
import { TeamsPage } from "@/pages/teams/TeamsPage";

export const router = createBrowserRouter([
  {
    element: <Root />,
    errorElement: <ErrorPage />,
    children: [
      {
        element: <AuthLayout />,
        children: [
          { path: "/setup", element: <SetupPage /> },
          {
            element: <PublicOnly />,
            children: [
              { path: "/login", element: <LoginPage /> },
              { path: "/invite/:token", element: <InvitePage /> },
            ],
          },
        ],
      },
      {
        element: <RequireAuth />,
        children: [
          {
            element: <AppShell />,
            children: [
              { path: "/", element: <DashboardPage /> },
              { path: "/meetings", element: <MeetingsPage /> },
              { path: "/meetings/:meetingId", element: <MeetingDetailPage /> },
              { path: "/action-items", element: <ActionItemsPage /> },
              { path: "/upload", element: <UploadPage /> },
              { path: "/teams", element: <TeamsPage /> },
              { path: "/teams/:teamId", element: <TeamDetailPage /> },
              { path: "/settings", element: <SettingsPage /> },
              {
                element: <RequireOrgAdmin />,
                children: [
                  { path: "/admin/users", element: <UsersPage /> },
                  { path: "/admin/audit", element: <AuditPage /> },
                  { path: "/admin/system", element: <SystemPage /> },
                ],
              },
              { path: "*", element: <NotFoundPage /> },
            ],
          },
        ],
      },
    ],
  },
]);
