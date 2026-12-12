import { create } from "zustand";

type Theme = "light" | "dark" | "system";
const STORAGE_KEY = "mm.theme";

function readStored(): Theme {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    if (v === "light" || v === "dark" || v === "system") return v;
  } catch {
    /* storage unavailable */
  }
  return "system";
}

function apply(theme: Theme) {
  const prefersDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
  const dark = theme === "dark" || (theme === "system" && prefersDark);
  document.documentElement.classList.toggle("dark", dark);
}

interface ThemeState {
  theme: Theme;
  setTheme: (t: Theme) => void;
  init: () => void;
}

export const useTheme = create<ThemeState>((set) => ({
  theme: "system",
  setTheme: (theme) => {
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      /* ignore */
    }
    apply(theme);
    set({ theme });
  },
  init: () => {
    const theme = readStored();
    apply(theme);
    set({ theme });
    window.matchMedia?.("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (readStored() === "system") apply("system");
    });
  },
}));
