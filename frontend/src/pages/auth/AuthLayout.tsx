import { useEffect } from "react";
import { Outlet } from "react-router";
import { AudioLines } from "lucide-react";
import { useTheme } from "@/lib/theme";

export function AuthLayout() {
  const initTheme = useTheme((s) => s.init);
  useEffect(() => initTheme(), [initTheme]);
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center bg-bg px-4 py-10">
      <div className="mb-8 flex items-center gap-2.5">
        <span className="flex size-9 items-center justify-center rounded-lg bg-primary text-primary-fg shadow-sm">
          <AudioLines className="size-5" />
        </span>
        <span className="text-lg font-semibold tracking-tight">MeetMind</span>
      </div>
      <div className="w-full max-w-md">
        <Outlet />
      </div>
      <p className="mt-8 text-xs text-fg-subtle">Self-hosted meeting intelligence. Your audio never leaves your servers.</p>
    </div>
  );
}
