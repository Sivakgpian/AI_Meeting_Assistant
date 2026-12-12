import * as React from "react";
import * as ToastPrimitive from "@radix-ui/react-toast";
import { CheckCircle2, AlertTriangle, Info, X } from "lucide-react";
import { cn } from "@/lib/utils";

type ToastKind = "success" | "error" | "info";
interface ToastItem {
  id: number;
  kind: ToastKind;
  title: string;
  description?: string;
}

interface ToastContextValue {
  toast: (kind: ToastKind, title: string, description?: string) => void;
}

const ToastContext = React.createContext<ToastContextValue | null>(null);
let counter = 0;

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = React.useState<ToastItem[]>([]);
  const toast = React.useCallback((kind: ToastKind, title: string, description?: string) => {
    setItems((prev) => [...prev, { id: ++counter, kind, title, description }]);
  }, []);
  const remove = (id: number) => setItems((prev) => prev.filter((t) => t.id !== id));
  const icons = { success: CheckCircle2, error: AlertTriangle, info: Info };
  const colors = { success: "text-success", error: "text-danger", info: "text-info" };

  return (
    <ToastContext.Provider value={{ toast }}>
      <ToastPrimitive.Provider swipeDirection="right" duration={4500}>
        {children}
        {items.map((t) => {
          const Icon = icons[t.kind];
          return (
            <ToastPrimitive.Root
              key={t.id}
              onOpenChange={(open) => !open && remove(t.id)}
              className={cn(
                "flex items-start gap-3 rounded-lg border border-border bg-bg-elevated p-4 shadow-md",
                "data-[state=open]:animate-in data-[state=closed]:animate-out data-[swipe=end]:translate-x-full",
              )}
            >
              <Icon className={cn("mt-0.5 size-5 shrink-0", colors[t.kind])} />
              <div className="flex-1 min-w-0">
                <ToastPrimitive.Title className="text-sm font-medium">{t.title}</ToastPrimitive.Title>
                {t.description ? (
                  <ToastPrimitive.Description className="mt-0.5 text-sm text-fg-muted">
                    {t.description}
                  </ToastPrimitive.Description>
                ) : null}
              </div>
              <ToastPrimitive.Close className="text-fg-subtle hover:text-fg" aria-label="Dismiss">
                <X className="size-4" />
              </ToastPrimitive.Close>
            </ToastPrimitive.Root>
          );
        })}
        <ToastPrimitive.Viewport className="fixed bottom-4 right-4 z-50 flex w-[360px] max-w-[calc(100vw-2rem)] flex-col gap-2 outline-none" />
      </ToastPrimitive.Provider>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = React.useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used inside ToastProvider");
  return ctx.toast;
}
