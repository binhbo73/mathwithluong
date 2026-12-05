"use client";

import Link from "next/link";
import {
  createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Icon, type IconName } from "../icons";

/* ------------------------------------------------------------------ Thông báo nổi */

type Tone = "success" | "error" | "info";
type Toast = { id: number; tone: Tone; title: string; text?: string; leaving?: boolean };
type ToastApi = { push: (toast: Omit<Toast, "id">) => void };

const ToastContext = createContext<ToastApi | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const counter = useRef(0);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.map((item) => item.id === id ? { ...item, leaving: true } : item));
    window.setTimeout(() => setItems((current) => current.filter((item) => item.id !== id)), 220);
  }, []);

  const push = useCallback((toast: Omit<Toast, "id">) => {
    const id = ++counter.current;
    setItems((current) => [...current.slice(-3), { ...toast, id }]);
    window.setTimeout(() => dismiss(id), toast.tone === "error" ? 7000 : 3800);
  }, [dismiss]);

  const icons: Record<Tone, IconName> = { success: "check", error: "alert", info: "info" };
  return <ToastContext.Provider value={{ push }}>
    {children}
    <div className="toast-stack" aria-live="polite">
      {items.map((item) => <div key={item.id} className="toast" data-tone={item.tone} data-leaving={item.leaving || undefined}
        role={item.tone === "error" ? "alert" : "status"}>
        <span className="toast-icon"><Icon name={icons[item.tone]} width={18} height={18} /></span>
        <div className="toast-body"><strong>{item.title}</strong>{item.text && <span>{item.text}</span>}</div>
        <button type="button" className="icon-button" aria-label="Đóng thông báo" onClick={() => dismiss(item.id)}>
          <Icon name="close" width={16} height={16} />
        </button>
      </div>)}
    </div>
  </ToastContext.Provider>;
}

export function useToast() {
  const context = useContext(ToastContext);
  if (!context) throw new Error("useToast phải nằm trong ToastProvider");
  return context;
}

/* ------------------------------------------------------------------ Tiêu đề trang */

export function PageHeader({ title, description, actions, back, eyebrow }: {
  title: string; description?: ReactNode; actions?: ReactNode; eyebrow?: string;
  back?: { href: string; label: string };
}) {
  return <header className="page-header">
    <div className="page-header-text">
      {back && <Link href={back.href} className="back-link"><Icon name="chevron-left" width={16} height={16} />{back.label}</Link>}
      {eyebrow && <span className="eyebrow">{eyebrow}</span>}
      <h1>{title}</h1>
      {description && <p>{description}</p>}
    </div>
    {actions && <div className="page-actions">{actions}</div>}
  </header>;
}

/* ------------------------------------------------------------------ Ngăn trượt và hộp thoại */

function useLayer(open: boolean, onClose: () => void) {
  const [mounted, setMounted] = useState(open);
  const [closing, setClosing] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const previous = useRef<Element | null>(null);
  const close = useRef(onClose);

  useEffect(() => { close.current = onClose; }, [onClose]);

  useEffect(() => {
    if (open) {
      previous.current = document.activeElement;
      setMounted(true);
      setClosing(false);
      return;
    }
    if (!mounted) return;
    setClosing(true);
    const timer = window.setTimeout(() => { setMounted(false); setClosing(false); }, 220);
    (previous.current as HTMLElement | null)?.focus?.();
    return () => window.clearTimeout(timer);
  }, [open, mounted]);

  useEffect(() => {
    if (!open) return;
    function onKey(event: KeyboardEvent) {
      const current = panel.current;
      const dialogs = document.querySelectorAll('[role="dialog"][data-state="open"]');
      if (!current || dialogs[dialogs.length - 1] !== current) return;
      if (event.key === "Escape") {
        event.preventDefault();
        close.current();
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(current.querySelectorAll<HTMLElement>(
        'a[href], button, input:not([type="hidden"]), select, textarea, summary, iframe, [tabindex]',
      )).filter((element) => element.tabIndex >= 0 && !element.matches(":disabled") && element.getClientRects().length);
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!first || !active || !current.contains(active) || active === current ||
          (event.shiftKey ? active === first : active === last)) {
        event.preventDefault();
        (event.shiftKey ? last ?? current : first ?? current).focus();
      }
    }
    document.addEventListener("keydown", onKey);
    const focusTimer = window.setTimeout(() => {
      panel.current?.focus({ preventScroll: true });
    }, 60);
    return () => {
      document.removeEventListener("keydown", onKey);
      window.clearTimeout(focusTimer);
    };
  }, [open]);

  return { mounted, closing, panel };
}

export function Drawer({ open, onClose, title, description, children, footer, size = "md" }: {
  open: boolean; onClose: () => void; title: string; description?: string;
  children: ReactNode; footer?: ReactNode; size?: "md" | "lg" | "xl";
}) {
  const { mounted, closing, panel } = useLayer(open, onClose);
  const titleId = useId();
  if (!mounted) return null;
  return createPortal(<div className="overlay" data-state={closing ? "closed" : "open"}
    onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div ref={panel} className="drawer" data-size={size} data-state={closing ? "closed" : "open"}
      role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
      <header className="layer-head">
        <div><h2 id={titleId}>{title}</h2>{description && <p>{description}</p>}</div>
        <button type="button" className="icon-button" aria-label="Đóng" onClick={onClose}><Icon name="close" /></button>
      </header>
      <div className="layer-body">{children}</div>
      {footer && <footer className="layer-foot">{footer}</footer>}
    </div>
  </div>, document.body);
}

export function Modal({ open, onClose, title, description, children, footer }: {
  open: boolean; onClose: () => void; title: string; description?: string; children: ReactNode; footer?: ReactNode;
}) {
  const { mounted, closing, panel } = useLayer(open, onClose);
  const titleId = useId();
  if (!mounted) return null;
  return createPortal(<div className="overlay center" data-state={closing ? "closed" : "open"}
    onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div ref={panel} className="modal" data-state={closing ? "closed" : "open"} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
      <header className="layer-head">
        <div><h2 id={titleId}>{title}</h2>{description && <p>{description}</p>}</div>
        <button type="button" className="icon-button" aria-label="Đóng" onClick={onClose}><Icon name="close" /></button>
      </header>
      <div className="layer-body">{children}</div>
      {footer && <footer className="layer-foot">{footer}</footer>}
    </div>
  </div>, document.body);
}

/* ------------------------------------------------------------------ Tab */

export function Tabs<T extends string>({ items, value, onChange, label }: {
  items: { id: T; label: string; count?: number }[]; value: T; onChange: (id: T) => void; label: string;
}) {
  return <div className="tabs" role="tablist" aria-label={label}>
    {items.map((item, index) => <button key={item.id} type="button" role="tab" className="tab"
      aria-selected={item.id === value} tabIndex={item.id === value ? 0 : -1} onClick={() => onChange(item.id)}
      onKeyDown={(event) => {
        const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: items.length - 1 }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        const target = (next + items.length) % items.length;
        event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[target]?.focus();
        onChange(items[target].id);
      }}>
      {item.label}{item.count !== undefined && <span className="tab-count">{item.count}</span>}
    </button>)}
  </div>;
}

/* ------------------------------------------------------------------ Thành phần nhỏ */

export function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (value: string) => void; placeholder: string }) {
  return <label className="search-box">
    <Icon name="search" width={18} height={18} />
    <input type="search" value={value} placeholder={placeholder} aria-label={placeholder}
      onChange={(event) => onChange(event.target.value)} />
  </label>;
}

export function EmptyState({ icon, title, text, action }: { icon: IconName; title: string; text?: string; action?: ReactNode }) {
  return <div className="empty-state">
    <span className="empty-icon"><Icon name={icon} width={26} height={26} /></span>
    <h3>{title}</h3>
    {text && <p>{text}</p>}
    {action}
  </div>;
}

export function Badge({ tone = "neutral", children }: { tone?: "neutral" | "red" | "green" | "amber" | "blue"; children: ReactNode }) {
  return <span className="badge-pill" data-tone={tone}>{children}</span>;
}

export function CopyButton({ text, label = "Sao chép" }: { text: string; label?: string }) {
  const { push } = useToast();
  return <button type="button" className="icon-button subtle" aria-label={label} title={label}
    onClick={() => {
      if (!navigator.clipboard) {
        push({ tone: "error", title: "Không sao chép được", text: "Hãy chọn và sao chép nội dung thủ công." });
        return;
      }
      void navigator.clipboard?.writeText(text).then(
        () => push({ tone: "success", title: "Đã sao chép" }),
        () => push({ tone: "error", title: "Không sao chép được" }),
      );
    }}>
    <Icon name="copy" width={16} height={16} />
  </button>;
}

export function SkeletonRows({ rows = 4 }: { rows?: number }) {
  return <div className="skeleton-list" aria-hidden="true">
    {Array.from({ length: rows }, (_, index) => <div key={index} className="skeleton-row" style={{ animationDelay: `${index * 80}ms` }} />)}
  </div>;
}

export function Card({ title, description, actions, children, className = "" }: {
  title?: string; description?: string; actions?: ReactNode; children: ReactNode; className?: string;
}) {
  return <section className={`card ${className}`}>
    {(title || actions) && <header className="card-head">
      <div>{title && <h2>{title}</h2>}{description && <p>{description}</p>}</div>
      {actions}
    </header>}
    {children}
  </section>;
}

export function normalize(text: string) {
  return text.normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/đ/g, "d").replace(/Đ/g, "D").toLowerCase();
}

/** Phân trang cho bảng dài (trang tính từ 0). */
export function Pager({ page, pages, total, onChange }: { page: number; pages: number; total: number; onChange: (page: number) => void }) {
  if (pages <= 1) return null;
  return <div className="pager">
    <span className="pager-info">Trang {page + 1}/{pages} · {total} dòng</span>
    <button type="button" className="secondary small" disabled={page === 0} onClick={() => onChange(page - 1)}>
      <Icon name="chevron-left" width={16} height={16} />Trước</button>
    <button type="button" className="secondary small" disabled={page >= pages - 1} onClick={() => onChange(page + 1)}>
      Sau<Icon name="chevron-right" width={16} height={16} /></button>
  </div>;
}
