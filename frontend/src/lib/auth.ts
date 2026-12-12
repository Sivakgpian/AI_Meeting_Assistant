import { create } from "zustand";
import { http, refreshAccessToken, setAccessToken } from "@/lib/api";
import type { MeResponse, Organization, TokenResponse, User } from "@/lib/types";

interface AuthState {
  status: "loading" | "anonymous" | "authenticated";
  user: User | null;
  organization: Organization | null;
  bootstrap: () => Promise<void>;
  login: (email: string, password: string) => Promise<void>;
  setup: (body: { org_name: string; email: string; name: string; password: string }) => Promise<void>;
  acceptInvite: (token: string, body: { name: string; password: string }) => Promise<void>;
  register: (body: { email: string; name: string; password: string }) => Promise<void>;
  logout: () => Promise<void>;
  refreshMe: () => Promise<void>;
}

async function loadMe(set: (s: Partial<AuthState>) => void) {
  const me = await http.get<MeResponse>("/auth/me");
  set({ status: "authenticated", user: me.user, organization: me.organization });
}

function applyToken(set: (s: Partial<AuthState>) => void, token: TokenResponse) {
  setAccessToken(token.access_token);
  set({ status: "authenticated", user: token.user });
}

export const useAuth = create<AuthState>((set) => ({
  status: "loading",
  user: null,
  organization: null,

  bootstrap: async () => {
    const ok = await refreshAccessToken();
    if (!ok) {
      set({ status: "anonymous", user: null, organization: null });
      return;
    }
    try {
      await loadMe(set);
    } catch {
      setAccessToken(null);
      set({ status: "anonymous", user: null, organization: null });
    }
  },

  login: async (email, password) => {
    const token = await http.post<TokenResponse>("/auth/login", { email, password }, { noRetry: true });
    applyToken(set, token);
    await loadMe(set);
  },

  setup: async (body) => {
    const token = await http.post<TokenResponse>("/auth/setup", body, { noRetry: true });
    applyToken(set, token);
    await loadMe(set);
  },

  acceptInvite: async (inviteToken, body) => {
    const token = await http.post<TokenResponse>(`/auth/invites/${inviteToken}/accept`, body, { noRetry: true });
    applyToken(set, token);
    await loadMe(set);
  },

  register: async (body) => {
    const token = await http.post<TokenResponse>("/auth/register", body, { noRetry: true });
    applyToken(set, token);
    await loadMe(set);
  },

  logout: async () => {
    try {
      await http.post("/auth/logout", undefined, { noRetry: true });
    } finally {
      setAccessToken(null);
      set({ status: "anonymous", user: null, organization: null });
    }
  },

  refreshMe: async () => {
    await loadMe(set);
  },
}));
