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
import { VoiceProfilesPage } from "@/pages/admin/VoiceProfilesPage";
import { ActionItemsPage } from "@/pages/ActionItemsPage";
import { CapturePage } from "@/pages/CapturePage";
import { RecordPage } from "@/pages/RecordPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { ErrorPage } from "@/pages/ErrorPage";
import { MeetingDetailPage } from "@/pages/meetings/MeetingDetailPage";
import { MeetingsPage } from "@/pages/meetings/MeetingsPage";
import { UploadPage } from "@/pages/meetings/UploadPage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { SearchPage } from "@/pages/SearchPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { TeamDetailPage } from "@/pages/teams/TeamDetailPage";
import { TeamsPage } from "@/pages/teams/TeamsPage";
import { CalendarPage } from "@/pages/CalendarPage"; // Phase 7
import { RetentionPage } from "@/pages/admin/RetentionPage"; // Phase 7
import { SharePage } from "@/pages/SharePage"; // Phase 7
import { UsagePage } from "@/pages/admin/UsagePage"; // Phase 7
import { GlossaryPage } from "@/pages/GlossaryPage"; // Phase 8 glossary

export const router = createBrowserRouter([
  {
    element: <Root />,
    errorElement: <ErrorPage />,
    children: [
      // Public read-only meeting view (Phase 7 share links): outside every auth guard.
      { path: "/share/:token", element: <SharePage /> },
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
              { path: "/search", element: <SearchPage /> },
              { path: "/upload", element: <UploadPage /> },
              { path: "/record", element: <RecordPage /> },
              { path: "/capture", element: <CapturePage /> },
              { path: "/teams", element: <TeamsPage /> },
              { path: "/teams/:teamId", element: <TeamDetailPage /> },
              { path: "/settings", element: <SettingsPage /> },
              { path: "/calendar", element: <CalendarPage /> },
              { path: "/glossary", element: <GlossaryPage /> },
              {
                element: <RequireOrgAdmin />,
                children: [
                  { path: "/admin/usage", element: <UsagePage /> },
                  { path: "/admin/retention", element: <RetentionPage /> },
                  { path: "/admin/users", element: <UsersPage /> },
                  { path: "/admin/audit", element: <AuditPage /> },
                  { path: "/admin/system", element: <SystemPage /> },
                  { path: "/admin/voice-profiles", element: <VoiceProfilesPage /> },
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
