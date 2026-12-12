import { cn, initials } from "@/lib/utils";

const PALETTE = [
  "oklch(62% 0.17 262)",
  "oklch(60% 0.16 150)",
  "oklch(64% 0.17 30)",
  "oklch(60% 0.15 300)",
  "oklch(62% 0.14 200)",
  "oklch(66% 0.16 70)",
  "oklch(58% 0.15 340)",
  "oklch(60% 0.13 110)",
];

export function colorFor(key: string) {
  let h = 0;
  for (const ch of key) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

export function Avatar({
  name,
  size = "md",
  className,
  color,
}: {
  name: string;
  size?: "sm" | "md" | "lg";
  className?: string;
  color?: string;
}) {
  const sizes = { sm: "h-6 w-6 text-[10px]", md: "h-8 w-8 text-xs", lg: "h-12 w-12 text-base" };
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-white",
        sizes[size],
        className,
      )}
      style={{ background: color ?? colorFor(name) }}
      aria-hidden
    >
      {initials(name) || "?"}
    </span>
  );
}
