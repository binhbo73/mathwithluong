"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Icon, type IconName } from "../icons";
import { DataProvider } from "./data";
import { saveDownload } from "./request";
import { displayLogin, useAuth, useSession } from "./session";
import { Modal, useToast } from "./ui";

type NavItem = { href: string; label: string; icon: IconName; teacherOnly?: boolean };
const NAV: { group: string; items: NavItem[] }[] = [
  { group: "", items: [{ href: "/lop-hoc", label: "Tổng quan", icon: "home" }] },
  {
    group: "Giảng dạy", items: [
      { href: "/lop-hoc/lop", label: "Lớp học", icon: "users" },
      { href: "/lop-hoc/bo-de", label: "Bộ đề", icon: "book", teacherOnly: true },
      { href: "/lop-hoc/bai-giao", label: "Bài giao", icon: "clipboard" },
    ],
  },
  {
    group: "Chấm và ôn tập", items: [
      { href: "/lop-hoc/duyet-bai", label: "Duyệt bài", icon: "review", teacherOnly: true },
      { href: "/lop-hoc/tai-lieu", label: "Tài liệu ôn tập", icon: "play", teacherOnly: true },
    ],
  },
];

const STUDENT_LABELS: Record<string, string> = { "/lop-hoc/bai-giao": "Bài tập" };

function isActive(pathname: string, href: string) {
  return href === "/lop-hoc" ? pathname === href : pathname === href || pathname.startsWith(`${href}/`);
}

/* ------------------------------------------------------------------ Đăng nhập */

function LoginScreen() {
  const { login } = useAuth();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    login(String(form.get("login")), String(form.get("password")))
      .catch((failure: Error) => setError(failure.message))
      .finally(() => setBusy(false));
  }

  return <div className="login-page">
    <Link className="brand login-brand" href="/"><span className="brand-mark">∑</span>Học toán cùng anh Lương</Link>
    <main className="auth">
      <aside className="auth-aside">
        <span className="brand-mark large">∑</span>
        <h2>Làm bài trên giấy.<br />Nhận phản hồi từng bước.</h2>
        <ul>
          <li><Icon name="check" />Nộp bài bằng ảnh chụp</li>
          <li><Icon name="check" />Chấm theo từng bước giải</li>
          <li><Icon name="check" />Giáo viên duyệt trước khi công bố</li>
        </ul>
      </aside>
      <form className="auth-card form" method="post" onSubmit={submit}>
        <h1>Đăng nhập</h1>
        <p className="muted">Học sinh dùng tên đăng nhập thầy/cô đã phát. Giáo viên dùng email.</p>
        {error && <p className="form-error" role="alert">{error}</p>}
        <label>Tên đăng nhập hoặc email<input name="login" autoComplete="username" autoCapitalize="none" spellCheck={false}
          placeholder="Ví dụ: an.nguyen" pattern="\s*[^\s]{3,}\s*" required /></label>
        <label>Mật khẩu<input name="password" type="password" autoComplete="current-password" placeholder="••••••••" required /></label>
        <button className="block large" disabled={busy} data-loading={busy || undefined}>
          {busy ? "Đang đăng nhập…" : "Đăng nhập"}
        </button>
        <p className="muted small-print">Bạn sẽ duy trì đăng nhập trên thiết bị này cho đến khi đăng xuất.</p>
      </form>
    </main>
  </div>;
}

function Splash() {
  return <div className="splash" role="status" aria-label="Đang tải">
    <span className="brand-mark large">∑</span>
    <span className="splash-bar" />
  </div>;
}

/* ------------------------------------------------------------------ Tải dữ liệu */

function ExportDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { token } = useSession();
  const { push } = useToast();
  const [busy, setBusy] = useState(false);

  async function downloadWord() {
    setBusy(true);
    try {
      const response = await fetch("/api/backend/me/export.docx", {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error("Máy chủ chưa tạo được tệp Word.");
      saveDownload(await response.blob(), `bao-cao-hoc-toan-${new Date().toISOString().slice(0, 10)}.docx`);
      push({ tone: "success", title: "Đã tải tệp Word", text: "Mở bằng Microsoft Word, Google Docs hoặc WPS." });
      onClose();
    } catch (failure) {
      push({ tone: "error", title: "Không tải được", text: failure instanceof Error ? failure.message : undefined });
    } finally {
      setBusy(false);
    }
  }

  return <Modal open={open} onClose={onClose} title="Tải dữ liệu của tôi"
    description="Chọn định dạng để lưu hoặc in báo cáo học tập.">
    <div className="choice-grid">
      <button type="button" className="choice" disabled={busy} onClick={() => void downloadWord()}>
        <span className="choice-icon word"><Icon name="word" width={26} height={26} /></span>
        <span><strong>Tệp Word (.docx)</strong><span>Chỉnh sửa được, mở bằng Word hoặc Google Docs.</span></span>
        {busy ? <span className="spinner dark" /> : <Icon name="download" />}
      </button>
      <a className="choice" href="/lop-hoc/bao-cao?in=1" target="_blank" rel="noopener" onClick={onClose}>
        <span className="choice-icon pdf"><Icon name="file" width={26} height={26} /></span>
        <span><strong>Tệp PDF</strong><span>Mở báo cáo để in hoặc lưu dưới dạng PDF.</span></span>
        <Icon name="chevron-right" />
      </a>
    </div>
  </Modal>;
}

/* ------------------------------------------------------------------ Khung ứng dụng */

function UserMenu({ onExport }: { onExport: () => void }) {
  const { user } = useSession();
  const { logout } = useAuth();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", escape); };
  }, [open]);

  const initial = (user.email[0] ?? "?").toUpperCase();
  return <div className="user-menu" ref={root}>
    {open && <div className="menu" role="menu">
      <button type="button" role="menuitem" onClick={() => { setOpen(false); onExport(); }}>
        <Icon name="download" />Tải dữ liệu của tôi
      </button>
      <hr />
      <button type="button" role="menuitem" className="danger-text" onClick={logout}><Icon name="logout" />Đăng xuất</button>
    </div>}
    <button type="button" className="user-card" aria-expanded={open} aria-haspopup="menu" onClick={() => setOpen(!open)}>
      <span className="avatar">{initial}</span>
      <span className="user-meta"><strong>{displayLogin(user.email)}</strong><span>{user.role === "teacher" ? "Giáo viên" : "Học sinh"}</span></span>
      <Icon name="chevron-down" width={16} height={16} />
    </button>
  </div>;
}

function Sidebar({ open, onClose, onExport }: { open: boolean; onClose: () => void; onExport: () => void }) {
  const pathname = usePathname();
  const { user } = useSession();
  const teacher = user.role === "teacher";
  return <>
    <div className="sidebar-scrim" data-open={open || undefined} onClick={onClose} />
    <aside id="classroom-sidebar" className="sidebar" data-open={open || undefined} aria-label="Điều hướng lớp học">
      <div className="sidebar-header">
        <Link className="brand" href="/lop-hoc" onClick={onClose}><span className="brand-mark">∑</span><span>Học toán<small>cùng anh Lương</small></span></Link>
        <button type="button" className="icon-button subtle sidebar-close" aria-label="Thu gọn thanh bên" onClick={onClose}>
          <Icon name="close" />
        </button>
      </div>
      <nav aria-label="Điều hướng chính">
        {NAV.map((group) => {
          const items = group.items.filter((item) => teacher || !item.teacherOnly);
          if (!items.length) return null;
          return <div className="nav-group" key={group.group || "main"}>
            {group.group && <span className="nav-label">{group.group}</span>}
            {items.map((item) => <Link key={item.href} href={item.href} onClick={onClose}
              aria-current={isActive(pathname, item.href) ? "page" : undefined}>
              <Icon name={item.icon} />{teacher ? item.label : STUDENT_LABELS[item.href] ?? item.label}
            </Link>)}
          </div>;
        })}
      </nav>
      <UserMenu onExport={onExport} />
    </aside>
  </>;
}

function Topbar({ menuOpen, sidebarCollapsed, onMenu, onToggleSidebar }: {
  menuOpen: boolean; sidebarCollapsed: boolean; onMenu: () => void; onToggleSidebar: () => void;
}) {
  const pathname = usePathname();
  const { user } = useSession();
  const crumbs = [{ href: "/lop-hoc", label: "Tổng quan" }];
  for (const group of NAV) {
    for (const item of group.items) {
      if (item.href !== "/lop-hoc" && isActive(pathname, item.href)) {
        crumbs.push({ href: item.href, label: user.role === "teacher" ? item.label : STUDENT_LABELS[item.href] ?? item.label });
      }
    }
  }
  if (pathname.endsWith("/tao")) crumbs.push({ href: pathname, label: "Tạo mới" });
  if (pathname.endsWith("/chi-tiet")) crumbs.push({ href: pathname, label: "Chi tiết lớp" });
  return <header className="app-topbar">
    <button type="button" className="secondary small sidebar-toggle" aria-controls="classroom-sidebar"
      aria-expanded={!sidebarCollapsed} onClick={onToggleSidebar}>
      <Icon name={sidebarCollapsed ? "chevron-right" : "chevron-left"} />
      {sidebarCollapsed ? "Mở thanh bên" : "Thu gọn"}
    </button>
    <button type="button" className="secondary icon-button menu-button" aria-label="Mở thanh bên"
      aria-controls="classroom-sidebar" aria-expanded={menuOpen} onClick={onMenu}><Icon name="menu" /></button>
    <nav className="breadcrumbs" aria-label="Vị trí">
      {crumbs.map((crumb, index) => <span key={crumb.href}>
        {index > 0 && <Icon name="chevron-right" width={14} height={14} />}
        {index === crumbs.length - 1 ? <span aria-current="page">{crumb.label}</span> : <Link href={crumb.href}>{crumb.label}</Link>}
      </span>)}
    </nav>
    <span className="chip">{user.role === "teacher" ? "Giáo viên" : "Học sinh"}</span>
  </header>;
}

export function AppShell({ children }: { children: ReactNode }) {
  const { state } = useAuth();
  const [menu, setMenu] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [exporting, setExporting] = useState(false);
  const pathname = usePathname();

  useEffect(() => {
    if (!menu) return;
    const desktop = window.matchMedia("(width > 60rem)");
    const sidebar = document.getElementById("classroom-sidebar");
    sidebar?.querySelector<HTMLButtonElement>(".sidebar-close")?.focus();
    function dismiss() {
      setMenu(false);
      window.requestAnimationFrame(() => document.querySelector<HTMLButtonElement>(".menu-button")?.focus());
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape" && !event.defaultPrevented) dismiss();
    }
    function onResize(event: MediaQueryListEvent) {
      if (event.matches) setMenu(false);
    }
    document.addEventListener("keydown", onKey);
    desktop.addEventListener("change", onResize);
    return () => {
      document.removeEventListener("keydown", onKey);
      desktop.removeEventListener("change", onResize);
    };
  }, [menu]);

  if (state.status === "loading") return <Splash />;
  if (state.status === "anonymous") return <LoginScreen />;
  if (pathname === "/lop-hoc/bao-cao") return <DataProvider>{children}</DataProvider>;

  return <DataProvider>
    <div className="app-shell" data-sidebar-collapsed={sidebarCollapsed || undefined}>
      <Sidebar open={menu} onClose={() => setMenu(false)} onExport={() => { setMenu(false); setExporting(true); }} />
      <div className="app-main" inert={menu || undefined}>
        <Topbar menuOpen={menu} sidebarCollapsed={sidebarCollapsed} onMenu={() => setMenu(true)}
          onToggleSidebar={() => setSidebarCollapsed((collapsed) => !collapsed)} />
        <main className="app-content">{children}</main>
      </div>
    </div>
    <ExportDialog open={exporting} onClose={() => setExporting(false)} />
  </DataProvider>;
}
