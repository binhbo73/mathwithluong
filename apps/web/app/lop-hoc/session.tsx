"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { request } from "./request";

export type Role = "teacher" | "student";
export type Session = {
  token: string;
  refreshToken: string;
  expiresAt: number; // giây (epoch)
  user: { id: string; role: Role; email: string };
};
type AuthReply = { access_token: string; refresh_token: string; expires_at?: number; expires_in: number; user?: { email?: string } };
type State = { status: "loading" } | { status: "anonymous" } | { status: "ready"; session: Session };

const STORAGE_KEY = "hoc-toan.session.v1";
const REFRESH_MARGIN = 120; // làm mới phiên trước khi hết hạn 2 phút

function supabaseConfig() {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
  if (!url || !key) throw new Error("Trang web chưa được cấu hình Supabase.");
  return { url: url.replace(/\/$/, ""), key };
}

async function auth(grant: "password" | "refresh_token", body: Record<string, string>): Promise<AuthReply> {
  const { url, key } = supabaseConfig();
  const response = await fetch(`${url}/auth/v1/token?grant_type=${grant}`, {
    method: "POST",
    headers: { apikey: key, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw new Error(grant === "password"
      ? "Email hoặc mật khẩu chưa đúng."
      : "Phiên đăng nhập đã hết hạn, hãy đăng nhập lại.");
  }
  return response.json();
}

function toSession(reply: AuthReply, user: Session["user"]): Session {
  const expiresAt = reply.expires_at ?? Math.floor(Date.now() / 1000) + reply.expires_in;
  return { token: reply.access_token, refreshToken: reply.refresh_token, expiresAt, user };
}

function readStored(): Session | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) as Session : null;
    return parsed?.token && parsed.refreshToken && parsed.user?.role ? parsed : null;
  } catch {
    return null;
  }
}

function store(session: Session | null) {
  try {
    if (session) window.localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Trình duyệt chặn lưu trữ: phiên vẫn dùng được cho tới khi tải lại trang.
  }
}

type Context = {
  state: State;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
};

const SessionContext = createContext<Context | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "loading" });
  const timer = useRef<number | undefined>(undefined);

  const apply = useCallback((session: Session | null) => {
    store(session);
    setState(session ? { status: "ready", session } : { status: "anonymous" });
  }, []);

  const refresh = useCallback(async (current: Session) => {
    const reply = await auth("refresh_token", { refresh_token: current.refreshToken });
    const next = toSession(reply, { ...current.user, email: reply.user?.email ?? current.user.email });
    apply(next);
    return next;
  }, [apply]);

  // Khôi phục phiên đã lưu khi tải lại trang (F5).
  useEffect(() => {
    const saved = readStored();
    if (!saved) {
      setState({ status: "anonymous" });
      return;
    }
    if (saved.expiresAt - REFRESH_MARGIN > Date.now() / 1000) {
      setState({ status: "ready", session: saved });
      return;
    }
    refresh(saved).catch(() => apply(null));
  }, [apply, refresh]);

  // Tự làm mới phiên trước khi hết hạn.
  useEffect(() => {
    window.clearTimeout(timer.current);
    if (state.status !== "ready") return;
    const wait = Math.max(5, state.session.expiresAt - REFRESH_MARGIN - Date.now() / 1000) * 1000;
    timer.current = window.setTimeout(() => {
      refresh(state.session).catch(() => apply(null));
    }, wait);
    return () => window.clearTimeout(timer.current);
  }, [state, refresh, apply]);

  // Đăng xuất ở tab khác thì tab này cũng đăng xuất.
  useEffect(() => {
    const sync = (event: StorageEvent) => {
      if (event.key !== STORAGE_KEY) return;
      const saved = readStored();
      setState(saved ? { status: "ready", session: saved } : { status: "anonymous" });
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    const reply = await auth("password", { email, password });
    const me = await request<{ id: string; role: Role }>(reply.access_token, "/me");
    apply(toSession(reply, { id: me.id, role: me.role, email: reply.user?.email ?? email }));
  }, [apply]);

  const logout = useCallback(() => {
    if (state.status === "ready") {
      try {
        const { url, key } = supabaseConfig();
        void fetch(`${url}/auth/v1/logout`, {
          method: "POST", headers: { apikey: key, Authorization: `Bearer ${state.session.token}` },
        }).catch(() => undefined);
      } catch {
        // Không có cấu hình thì chỉ cần xoá phiên ở trình duyệt.
      }
    }
    apply(null);
  }, [apply, state]);

  const value = useMemo(() => ({ state, login, logout }), [state, login, logout]);
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useAuth() {
  const context = useContext(SessionContext);
  if (!context) throw new Error("useAuth phải nằm trong SessionProvider");
  return context;
}

/** Phiên hiện tại; chỉ dùng trong các trang đã đăng nhập. */
export function useSession(): Session {
  const { state } = useAuth();
  if (state.status !== "ready") throw new Error("Chưa đăng nhập");
  return state.session;
}
