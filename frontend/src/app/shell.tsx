import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import {
  AudioLines,
  Bot,
  CheckSquare,
  CircleDot,
  ChevronsUpDown,
  Cpu,
  LayoutDashboard,
  LogOut,
  Menu,
  Mic,
  Moon,
  Upload,
  Settings,
  ShieldCheck,
  Sun,
  Monitor,
  Users,
  ScrollText,
  Search,
  Archive, // Phase 7
  BarChart3, // Phase 7
  CalendarClock, // Phase 7
  BookA, // Phase 8 glossary
} from "lucide-react";
import { HeaderSearch } from "@/components/search/HeaderSearch";
import { useAuth } from "@/lib/auth";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { Avatar } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import {
  Dropdown,
  DropdownContent,
  DropdownItem,
  DropdownLabel,
  DropdownSeparator,
  DropdownTrigger,
} from "@/components/ui/dropdown";

const nav = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/meetings", label: "Meetings", icon: Mic },
  { to: "/search", label: "Search", icon: Search },
  { to: "/action-items", label: "Action items", icon: CheckSquare },
  { to: "/upload", label: "Upload", icon: Upload },
  { to: "/record", label: "Record", icon: CircleDot }, // Phase 5
  { to: "/capture", label: "Capture", icon: Bot }, // Phase 5
  { to: "/calendar", label: "Calendar", icon: CalendarClock }, // Phase 7
  { to: "/glossary", label: "Glossary", icon: BookA }, // Phase 8 glossary
  { to: "/teams", label: "Teams", icon: Users },
];

const adminNav = [
  { to: "/admin/users", label: "People & invites", icon: ShieldCheck },
  { to: "/admin/audit", label: "Audit log", icon: ScrollText },
  { to: "/admin/system", label: "System", icon: Cpu },
  { to: "/admin/voice-profiles", label: "Voice profiles", icon: AudioLines },
  { to: "/admin/usage", label: "Usage", icon: BarChart3 }, // Phase 7
  { to: "/admin/retention", label: "Data retention", icon: Archive }, // Phase 7
];

function NavItem({ to, label, icon: Icon, end }: { to: string; label: string; icon: typeof Users; end?: boolean }) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        cn(
          "flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors",
          isActive ? "bg-primary-soft text-primary" : "text-fg-muted hover:bg-bg-subtle hover:text-fg",
        )
      }
    >
      <Icon className="size-4" />
      {label}
    </NavLink>
  );
}

function Sidebar({ className }: { className?: string }) {
  const user = useAuth((s) => s.user);
  const org = useAuth((s) => s.organization);
  return (
    <aside className={cn("flex h-full w-60 flex-col border-r border-border bg-bg-elevated", className)}>
      <div className="flex h-14 items-center gap-2 px-4">
        <span className="flex size-8 items-center justify-center rounded-md bg-primary text-primary-fg">
          <AudioLines className="size-4" />
        </span>
        <div className="min-w-0">
          <div className="text-sm font-semibold leading-tight">MeetMind</div>
          <div className="truncate text-xs text-fg-subtle">{org?.name ?? ""}</div>
        </div>
      </div>
      <nav className="flex-1 space-y-0.5 px-3 py-2">
        {nav.map((item) => (
          <NavItem key={item.to} {...item} />
        ))}
        {user?.is_org_admin ? (
          <>
            <div className="px-2.5 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wide text-fg-subtle">Admin</div>
            {adminNav.map((item) => (
              <NavItem key={item.to} {...item} />
            ))}
          </>
        ) : null}
      </nav>
      <UserMenu />
    </aside>
  );
}

function UserMenu() {
  const user = useAuth((s) => s.user);
  const logout = useAuth((s) => s.logout);
  const { theme, setTheme } = useTheme();
  const navigate = useNavigate();
  if (!user) return null;
  return (
    <div className="border-t border-border p-3">
      <Dropdown>
        <DropdownTrigger asChild>
          <button className="flex w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left hover:bg-bg-subtle">
            <Avatar name={user.name} />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium">{user.name}</div>
              <div className="truncate text-xs text-fg-subtle">{user.email}</div>
            </div>
            <ChevronsUpDown className="size-4 text-fg-subtle" />
          </button>
        </DropdownTrigger>
        <DropdownContent align="start" className="w-56">
          <DropdownLabel>Theme</DropdownLabel>
          <DropdownItem onSelect={() => setTheme("light")} className={cn(theme === "light" && "text-primary")}>
            <Sun /> Light
          </DropdownItem>
          <DropdownItem onSelect={() => setTheme("dark")} className={cn(theme === "dark" && "text-primary")}>
            <Moon /> Dark
          </DropdownItem>
          <DropdownItem onSelect={() => setTheme("system")} className={cn(theme === "system" && "text-primary")}>
            <Monitor /> System
          </DropdownItem>
          <DropdownSeparator />
          <DropdownItem onSelect={() => navigate("/settings")}>
            <Settings /> Settings
          </DropdownItem>
          <DropdownItem destructive onSelect={() => void logout().then(() => navigate("/login"))}>
            <LogOut /> Sign out
          </DropdownItem>
        </DropdownContent>
      </Dropdown>
    </div>
  );
}

export function AppShell() {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex h-dvh overflow-hidden">
      <Sidebar className="hidden md:flex" />
      {open ? (
        <div className="fixed inset-0 z-40 md:hidden">
          <div className="absolute inset-0 bg-black/40" onClick={() => setOpen(false)} />
          <div className="absolute inset-y-0 left-0" onClick={() => setOpen(false)}>
            <Sidebar />
          </div>
        </div>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center gap-2 border-b border-border bg-bg-elevated px-4 md:px-8">
          <Button variant="ghost" size="icon" className="md:hidden" onClick={() => setOpen(true)} aria-label="Open navigation">
            <Menu />
          </Button>
          <span className="text-sm font-semibold md:hidden">MeetMind</span>
          <HeaderSearch className="ml-auto md:ml-0" />
        </header>
        <main className="flex-1 overflow-y-auto scrollbar-thin">
          <div className="mx-auto w-full max-w-6xl px-4 py-6 md:px-8 md:py-8">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description ? <p className="mt-1 text-sm text-fg-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
    </div>
  );
}
