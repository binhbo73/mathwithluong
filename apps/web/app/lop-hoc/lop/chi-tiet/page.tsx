"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Icon } from "../../../icons";
import { useData } from "../../data";
import { request, saveDownload } from "../../request";
import { useSession } from "../../session";
import {
  Badge, CopyButton, Drawer, EmptyState, Modal, PageHeader, SearchBox, SkeletonRows, Tabs, normalize, useToast,
} from "../../ui";

type Student = { user_id: string; full_name: string | null; username: string | null; managed: boolean; active: boolean; joined_at: string | null };
type Cell = { score: string | null; status: "scored" | "pending" | "missing" | "open"; late: boolean; submitted_at: string | null };
type Standing = {
  user_id: string; full_name: string; active: boolean; rank: number | null; points: string; possible: string; percent: number | null;
  completed: number; on_time: number; streak: number; best_streak: number; cells: Record<string, Cell>;
};
type Task = { id: string; title: string; open_at: string; due_at: string; allow_late: boolean; closed: boolean; max_score: string };
type Board = {
  class: { id: string; name: string; school_year: string; show_leaderboard: boolean };
  assignments: Task[]; rows: Standing[]; leaderboard_visible: boolean; me: string | null;
};
type Credential = { user_id?: string; full_name: string; username: string; password: string };
type CreateResult = { created: Credential[]; failed: { full_name: string; username: string | null; error: string }[] };
type Tab = "students" | "board" | "tasks";

const dateTime = (iso: string) => new Date(iso).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" });
const LOGIN_PAGE = () => `${window.location.origin}/lop-hoc`;

function escapeHtml(text: string) {
  return text.replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]!);
}

function csv(rows: (string | number | null)[][]) {
  const cell = (value: string | number | null) => {
    const text = value === null ? "" : String(value);
    return /[",\n;]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  // BOM để Excel mở đúng tiếng Việt.
  return new Blob(["﻿" + rows.map((row) => row.map(cell).join(",")).join("\r\n")], { type: "text/csv;charset=utf-8" });
}

/** Phiếu đăng nhập in ra cắt phát cho từng học sinh. */
function printSlips(className: string, items: Credential[]) {
  const login = LOGIN_PAGE();
  const slips = items.map((item) => `<div class="slip"><strong>${escapeHtml(item.full_name)}</strong>
    <span>Lớp: ${escapeHtml(className)}</span><span>Trang: ${escapeHtml(login)}</span>
    <span>Tên đăng nhập: <b>${escapeHtml(item.username)}</b></span><span>Mật khẩu: <b>${escapeHtml(item.password)}</b></span></div>`).join("");
  const html = `<!doctype html><html lang="vi"><head><meta charset="utf-8"><title>Phiếu đăng nhập ${escapeHtml(className)}</title>
    <style>body{font-family:system-ui,sans-serif;margin:16px}h1{font-size:18px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
    .slip{display:flex;flex-direction:column;gap:4px;padding:12px;border:1px dashed #999;border-radius:8px;break-inside:avoid;font-size:14px}
    b{font-family:ui-monospace,Consolas,monospace;font-size:16px}@media print{button{display:none}}</style></head>
    <body><h1>Phiếu đăng nhập lớp ${escapeHtml(className)}</h1><button onclick="print()">In phiếu</button>
    <div class="grid">${slips}</div></body></html>`;
  const url = URL.createObjectURL(new Blob([html], { type: "text/html;charset=utf-8" }));
  window.open(url, "_blank");
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

function parseRoster(text: string) {
  return text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean).map((line) => {
    const [name, username] = line.split(/[;\t,]/).map((part) => part.trim());
    return { full_name: name.replace(/^\d+[.)]\s*/, "").replace(/\s+/g, " "), ...(username ? { username: username.toLowerCase() } : {}) };
  }).filter((item) => item.full_name);
}

function Medal({ rank }: { rank: number | null }) {
  if (rank === null) return <span className="muted">—</span>;
  return <span className="rank" data-top={rank <= 3 ? rank : undefined}>{rank}</span>;
}

function Streak({ value, best }: { value: number; best?: number }) {
  return <span className="streak" data-on={value > 0 || undefined} title={best !== undefined ? `Kỷ lục ${best} bài liên tiếp` : undefined}>
    <Icon name="sparkle" width={15} height={15} />{value}
  </span>;
}

function ScoreCell({ cell, task }: { cell: Cell | undefined; task: Task }) {
  if (!cell || cell.status === "open") return <span className="muted" title={`Hạn ${dateTime(task.due_at)}`}>·</span>;
  if (cell.status === "missing") return <Badge tone="red">Thiếu</Badge>;
  const late = cell.late ? <small className="late-mark" title="Nộp sau hạn">trễ</small> : null;
  if (cell.status === "pending") return <span className="score-cell"><Badge tone="amber">Chờ chấm</Badge>{late}</span>;
  return <span className="score-cell"><strong>{cell.score}</strong><small>/{task.max_score}</small>{late}</span>;
}

function DetailPage() {
  const params = useSearchParams();
  const id = params.get("id") ?? "";
  const { token, user } = useSession();
  const { classes, reloadClasses } = useData();
  const { push } = useToast();
  const teacher = user.role === "teacher";
  const room = classes.find((item) => item.id === id);

  const [tab, setTab] = useState<Tab>(teacher ? "students" : "board");
  const [board, setBoard] = useState<Board | null>(null);
  const [students, setStudents] = useState<Student[] | null>(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");

  const [adding, setAdding] = useState(false);
  const [roster, setRoster] = useState("");
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");
  const [result, setResult] = useState<CreateResult | null>(null);
  const [renaming, setRenaming] = useState<Student | null>(null);
  const [confirm, setConfirm] = useState<{ student: Student; action: "remove" | "delete" | "lock" | "unlock" | "password" } | null>(null);
  const [secret, setSecret] = useState<Credential | null>(null);
  const [editingClass, setEditingClass] = useState(false);
  const router = useRouter();

  const load = useCallback(async () => {
    if (!id) return;
    setError("");
    try {
      const [standings, roll] = await Promise.all([
        request<Board>(token, `/classes/${id}/standings`),
        teacher ? request<Student[]>(token, `/classes/${id}/students`) : Promise.resolve(null),
      ]);
      setBoard(standings);
      setStudents(roll);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Không tải được lớp");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, teacher]);

  useEffect(() => { void load(); }, [load]);

  const byUser = useMemo(() => new Map(board?.rows.map((row) => [row.user_id, row]) ?? []), [board]);
  const parsed = useMemo(() => parseRoster(roster), [roster]);
  const name = board?.class.name ?? room?.name ?? "Lớp học";
  const mine = board?.rows.find((row) => row.user_id === board.me) ?? null;

  async function createStudents(event: FormEvent) {
    event.preventDefault();
    if (!parsed.length) { setFormError("Nhập ít nhất một họ tên."); return; }
    if (parsed.length > 60) { setFormError("Mỗi lần tạo tối đa 60 học sinh."); return; }
    setBusy(true);
    setFormError("");
    try {
      const reply = await request<CreateResult>(token, `/classes/${id}/students`, { students: parsed });
      setResult(reply);
      setAdding(false);
      setRoster("");
      await load();
    } catch (failure) {
      setFormError(failure instanceof Error ? failure.message : "Không tạo được tài khoản");
    } finally {
      setBusy(false);
    }
  }

  async function rename(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!renaming) return;
    const fullName = String(new FormData(event.currentTarget).get("full_name") ?? "").trim();
    setBusy(true);
    try {
      await request(token, `/classes/${id}/students/${renaming.user_id}`, { full_name: fullName }, "PATCH");
      push({ tone: "success", title: "Đã đổi tên", text: fullName });
      setRenaming(null);
      await load();
    } catch (failure) {
      push({ tone: "error", title: "Không đổi được tên", text: failure instanceof Error ? failure.message : undefined });
    } finally {
      setBusy(false);
    }
  }

  async function runConfirmed() {
    if (!confirm) return;
    const { student, action } = confirm;
    const base = `/classes/${id}/students/${student.user_id}`;
    setBusy(true);
    try {
      if (action === "password") {
        const reply = await request<Credential>(token, `${base}/password`, {});
        setSecret({ ...reply, full_name: student.full_name ?? "" });
      } else if (action === "lock" || action === "unlock") {
        await request(token, `${base}/lock`, { locked: action === "lock" });
        push({ tone: "success", title: action === "lock" ? "Đã khoá tài khoản" : "Đã mở khoá tài khoản", text: student.full_name ?? undefined });
      } else {
        await request(token, action === "delete" ? `${base}?delete_account=true` : base, undefined, "DELETE");
        push({ tone: "success", title: action === "delete" ? "Đã xoá tài khoản" : "Đã xoá khỏi lớp", text: student.full_name ?? undefined });
      }
      setConfirm(null);
      await load();
    } catch (failure) {
      push({ tone: "error", title: "Chưa thực hiện được", text: failure instanceof Error ? failure.message : undefined });
    } finally {
      setBusy(false);
    }
  }

  async function saveClass(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = { name: String(form.get("name") ?? "").trim(), school_year: String(form.get("school_year") ?? "").trim() };
    setBusy(true);
    try {
      await request(token, `/classes/${id}`, body, "PATCH");
      await Promise.all([load(), reloadClasses()]);
      setEditingClass(false);
      push({ tone: "success", title: "Đã lưu thông tin lớp", text: body.name });
    } catch (failure) {
      push({ tone: "error", title: "Chưa lưu được", text: failure instanceof Error ? failure.message : undefined });
    } finally {
      setBusy(false);
    }
  }

  async function deleteClass() {
    if (!window.confirm(`Xoá lớp “${name}”? Học sinh sẽ rời lớp (tài khoản vẫn giữ). Lớp còn bài giao thì cần xoá bài giao trước.`)) return;
    setBusy(true);
    try {
      await request(token, `/classes/${id}`, undefined, "DELETE");
      await reloadClasses();
      push({ tone: "success", title: "Đã xoá lớp", text: name });
      router.replace("/lop-hoc/lop");
    } catch (failure) {
      push({ tone: "error", title: "Chưa xoá được lớp", text: failure instanceof Error ? failure.message : undefined });
    } finally {
      setBusy(false);
    }
  }

  async function toggleBoard(show: boolean) {
    try {
      await request(token, `/classes/${id}`, { show_leaderboard: show }, "PATCH");
      await Promise.all([load(), reloadClasses()]);
      push({ tone: "success", title: show ? "Học sinh đã thấy bảng xếp hạng" : "Đã ẩn bảng xếp hạng với học sinh" });
    } catch (failure) {
      push({ tone: "error", title: "Chưa lưu được", text: failure instanceof Error ? failure.message : undefined });
    }
  }

  function exportBoard() {
    if (!board) return;
    const head = ["Hạng", "Họ và tên", "Điểm", "Tối đa", "%", "Chuỗi hiện tại", "Chuỗi dài nhất", "Đã nộp", "Đúng hạn",
      ...board.assignments.map((task) => task.title)];
    const label: Record<Cell["status"], string> = { scored: "", pending: "Chờ chấm", missing: "Thiếu", open: "" };
    const rows = board.rows.map((row) => [row.rank, row.full_name, row.points, row.possible, row.percent, row.streak, row.best_streak,
      row.completed, row.on_time, ...board.assignments.map((task) => {
        const cell = row.cells[task.id];
        return cell ? `${cell.score ?? label[cell.status]}${cell.late ? " (trễ)" : ""}` : "";
      })]);
    saveDownload(csv([head, ...rows]), `bang-xep-hang-${normalize(name).replace(/\s+/g, "-")}.csv`);
  }

  function exportCredentials(items: Credential[]) {
    saveDownload(csv([["Họ và tên", "Tên đăng nhập", "Mật khẩu", "Trang đăng nhập"],
      ...items.map((item) => [item.full_name, item.username, item.password, LOGIN_PAGE()])]), `tai-khoan-${normalize(name).replace(/\s+/g, "-")}.csv`);
  }

  if (!id) return <EmptyState icon="users" title="Chưa chọn lớp" action={<Link className="action" href="/lop-hoc/lop">Về danh sách lớp</Link>} />;

  const tabs: { id: Tab; label: string; count?: number }[] = [
    ...(teacher ? [{ id: "students" as Tab, label: "Học sinh", count: students?.length }] : []),
    { id: "board", label: "Bảng xếp hạng" },
    { id: "tasks", label: "Bài giao & hạn nộp", count: board?.assignments.length },
  ];
  const filtered = (students ?? []).filter((item) => normalize(`${item.full_name ?? ""} ${item.username ?? ""}`).includes(normalize(query)));
  const now = Date.now();

  return <>
    <PageHeader title={name} eyebrow={board?.class.school_year ?? room?.school_year}
      back={{ href: "/lop-hoc/lop", label: "Lớp học" }}
      description={teacher ? "Danh sách học sinh, tài khoản, bảng xếp hạng và chuỗi làm bài của lớp." : "Bảng xếp hạng, chuỗi làm bài và hạn nộp của lớp."}
      actions={teacher ? <>
        <button type="button" className="secondary" onClick={() => setEditingClass(true)}><Icon name="edit" />Sửa lớp</button>
        <button type="button" className="secondary danger-text" disabled={busy} onClick={() => void deleteClass()}><Icon name="trash" />Xoá lớp</button>
        <button type="button" onClick={() => { setAdding(true); setFormError(""); }}><Icon name="plus" />Thêm học sinh</button>
      </> : undefined} />

    {error && <p className="form-error" role="alert">{error}</p>}

    {!teacher && mine && <section className="streak-hero card">
      <div className="streak-flame" data-on={mine.streak > 0 || undefined}><Icon name="sparkle" width={30} height={30} /></div>
      <div className="streak-main">
        <strong>{mine.streak > 0 ? `${mine.streak} bài liên tiếp đúng hạn` : "Bắt đầu chuỗi mới nào!"}</strong>
        <span className="muted">Nộp mỗi bài trước hạn để giữ chuỗi. Bỏ bài hoặc nộp trễ thì chuỗi về 0. Kỷ lục của em: {mine.best_streak} bài.</span>
      </div>
      <dl className="streak-stats">
        <div><dt>Hạng</dt><dd>{mine.rank ?? "—"}</dd></div>
        <div><dt>Điểm</dt><dd>{mine.points}<small>/{mine.possible}</small></dd></div>
        <div><dt>Đã nộp</dt><dd>{mine.completed}<small>/{board?.assignments.length ?? 0}</small></dd></div>
      </dl>
    </section>}

    {teacher && room && board && <section className="card class-settings">
      <div className="setting">
        <span className="muted">Mã tham gia</span>
        {room.join_code && <span className="code-cell"><code>{room.join_code}</code><CopyButton text={room.join_code} label="Sao chép mã" /></span>}
      </div>
      <label className="switch-label">
        <input type="checkbox" role="switch" checked={board.class.show_leaderboard} onChange={(event) => void toggleBoard(event.target.checked)} />
        <span>Cho học sinh xem bảng xếp hạng<span className="hint"> · Tắt thì mỗi em chỉ thấy điểm và chuỗi của mình.</span></span>
      </label>
    </section>}

    <section className="card table-card">
      <div className="toolbar">
        <Tabs<Tab> items={tabs} value={tab} onChange={setTab} label="Nội dung lớp" />
        {tab === "students" && <SearchBox value={query} onChange={setQuery} placeholder="Tìm học sinh…" />}
        {tab === "board" && teacher && board?.rows.length ? <button type="button" className="secondary" onClick={exportBoard}>
          <Icon name="download" />Tải CSV</button> : null}
      </div>

      {!board && !error ? <SkeletonRows /> : !board ? null : tab === "students" ? (
        !students?.length ? <EmptyState icon="users" title="Lớp chưa có học sinh"
          text="Tạo tài khoản cho cả lớp từ danh sách họ tên, hoặc gửi mã tham gia để học sinh tự vào."
          action={<button type="button" onClick={() => setAdding(true)}><Icon name="plus" />Thêm học sinh</button>} />
        : <div className="table-wrap"><table aria-label="Danh sách học sinh" role="table" className="table table-stacked">
          <thead role="rowgroup"><tr role="row"><th role="columnheader" aria-label="Số thứ tự">STT</th><th role="columnheader">Họ và tên</th><th role="columnheader">Tên đăng nhập</th><th role="columnheader">Chuỗi</th><th role="columnheader">Điểm</th><th role="columnheader">Trạng thái</th><th role="columnheader" className="cell-end">Thao tác</th></tr></thead>
          <tbody role="rowgroup">{filtered.map((student, index) => {
            const standing = byUser.get(student.user_id);
            return <tr role="row" key={student.user_id} data-muted={!student.active || undefined}>
              <td role="cell" data-label="Số thứ tự" className="muted">{index + 1}</td>
              <td role="cell"><strong>{student.full_name ?? <span className="muted">Chưa đặt tên</span>}</strong></td>
              <td role="cell" data-label="Tên đăng nhập">{student.username ? <code>{student.username}</code> : <span className="muted">Tự đăng ký</span>}</td>
              <td role="cell" data-label="Chuỗi đúng hạn">{standing && <Streak value={standing.streak} best={standing.best_streak} />}</td>
              <td role="cell" data-label="Điểm">{standing ? <>{standing.points}<span className="muted">/{standing.possible}</span></> : "—"}</td>
              <td role="cell" data-label="Trạng thái">{student.active ? <Badge tone="green">Hoạt động</Badge> : <Badge tone="red">Đã khoá</Badge>}</td>
              <td role="cell" className="cell-end"><div className="row-actions">
                <button type="button" className="ghost small" onClick={() => setRenaming(student)}>Sửa tên</button>
                {student.managed && <>
                  <button type="button" className="ghost small" onClick={() => setConfirm({ student, action: "password" })}>Mật khẩu mới</button>
                  <button type="button" className="ghost small" onClick={() => setConfirm({ student, action: student.active ? "lock" : "unlock" })}>
                    {student.active ? "Khoá" : "Mở khoá"}</button>
                </>}
                <button type="button" className="ghost small danger-text" onClick={() => setConfirm({ student, action: student.managed ? "delete" : "remove" })}>Xoá</button>
              </div></td>
            </tr>;
          })}</tbody>
        </table></div>
      ) : tab === "board" ? (
        !board.rows.length ? <EmptyState icon="users" title="Chưa có học sinh để xếp hạng" />
        : <>
          {!board.leaderboard_visible && <p className="hint-box"><Icon name="info" width={18} height={18} />
            Thầy/cô đang ẩn bảng xếp hạng. Em chỉ thấy kết quả của mình.</p>}
          <div className="table-wrap board-scroll" tabIndex={0} role="region" aria-label="Điểm theo từng bài"><table aria-label="Bảng xếp hạng" className="table board-table">
            <thead><tr><th>Hạng</th><th>Họ và tên</th><th>Điểm</th><th>Chuỗi</th><th>Đã nộp</th>
              {board.assignments.map((task) => <th key={task.id} className="task-col" title={`Hạn ${dateTime(task.due_at)}`}>
                <span>{task.title}</span><small>{task.closed ? "Đã đóng" : `Hạn ${dateTime(task.due_at)}`}</small></th>)}
            </tr></thead>
            <tbody>{board.rows.map((row) => <tr key={row.user_id} data-me={row.user_id === board.me || undefined}>
              <td><Medal rank={row.rank} /></td>
              <td><strong>{row.full_name}</strong>{row.user_id === board.me && <span className="me-tag">Em</span>}</td>
              <td className="nowrap"><strong>{row.points}</strong><span className="muted">/{row.possible}</span>
                {row.percent !== null && <small className="muted"> · {row.percent}%</small>}</td>
              <td><Streak value={row.streak} best={row.best_streak} /></td>
              <td className="nowrap">{row.completed}/{board.assignments.length}</td>
              {board.assignments.map((task) => <td key={task.id}><ScoreCell cell={row.cells[task.id]} task={task} /></td>)}
            </tr>)}</tbody>
          </table></div>
          <p className="hint board-legend">Xếp hạng theo tổng điểm cao nhất đã công bố của từng bài. “Thiếu” là quá hạn chưa nộp.
            Chuỗi là số bài liên tiếp nộp đúng hạn.</p>
        </>
      ) : (
        !board.assignments.length ? <EmptyState icon="clipboard" title="Chưa có bài giao nào đang mở" />
        : <div className="table-wrap"><table aria-label="Bài giao và hạn nộp" role="table" className="table table-stacked">
          <thead role="rowgroup"><tr role="row"><th role="columnheader">Bài giao</th><th role="columnheader">Mở lúc</th><th role="columnheader">Hạn nộp</th><th role="columnheader">Điểm tối đa</th><th role="columnheader">{teacher ? "Đã nộp" : "Của em"}</th></tr></thead>
          <tbody role="rowgroup">{board.assignments.map((task) => {
            const due = new Date(task.due_at).getTime();
            const submitted = board.rows.filter((row) => row.cells[task.id] && !["missing", "open"].includes(row.cells[task.id].status)).length;
            const cell = mine?.cells[task.id];
            const soon = !task.closed && due - now < 24 * 3600 * 1000;
            return <tr role="row" key={task.id}>
              <td role="cell"><strong>{task.title}</strong></td>
              <td role="cell" data-label="Mở lúc">{dateTime(task.open_at)}</td>
              <td role="cell" data-label="Hạn nộp" className="nowrap">{dateTime(task.due_at)}{" "}
                {task.closed ? <Badge tone={task.allow_late ? "amber" : "neutral"}>{task.allow_late ? "Quá hạn · vẫn nhận bài trễ" : "Đã khoá nộp"}</Badge>
                  : <Badge tone={soon ? "red" : "blue"}>{soon ? "Sắp hết hạn" : "Đang mở"}</Badge>}</td>
              <td role="cell" data-label="Điểm tối đa">{task.max_score}</td>
              <td role="cell" data-label={teacher ? "Đã nộp" : "Của em"}>{teacher ? `${submitted}/${board.rows.length}` : <ScoreCell cell={cell} task={task} />}
                {!teacher && cell?.status === "open" && <Link className="inline-link" href="/lop-hoc/bai-giao"> Nộp bài</Link>}</td>
            </tr>;
          })}</tbody>
        </table></div>
      )}
    </section>

    <Drawer open={adding} onClose={() => setAdding(false)} title="Thêm học sinh"
      description="Tạo tài khoản cho từng em. Mật khẩu chỉ hiện một lần sau khi tạo, hãy tải hoặc in phiếu ngay."
      footer={<>
        <button type="button" className="secondary" onClick={() => setAdding(false)}>Huỷ</button>
        <button form="roster-form" disabled={busy || !parsed.length} data-loading={busy || undefined}>Tạo {parsed.length || ""} tài khoản</button>
      </>}>
      <form id="roster-form" className="form" onSubmit={createStudents}>
        {formError && <p className="form-error" role="alert">{formError}</p>}
        <label>Danh sách học sinh
          <textarea rows={10} value={roster} onChange={(event) => setRoster(event.target.value)}
            placeholder={"Nguyễn Văn An\nTrần Thị Bình\nLê Minh Châu; chau.le"} />
          <span className="hint">Mỗi dòng một em. Có thể dán từ Excel. Tên đăng nhập tự tạo (vd. an.nguyen); muốn tự đặt thì ghi sau dấu “;”.</span>
        </label>
        {parsed.length > 0 && <ul className="roster-preview">
          {parsed.slice(0, 60).map((item, index) => <li key={index}><span>{item.full_name}</span>{item.username && <code>{item.username}</code>}</li>)}
        </ul>}
        <p className="hint-box"><Icon name="shield" width={18} height={18} />
          Học sinh đăng nhập bằng tên đăng nhập và mật khẩu, không cần email. Tài khoản do thầy/cô tạo có thể đặt lại mật khẩu, khoá hoặc xoá.</p>
      </form>
    </Drawer>

    <Modal open={result !== null} onClose={() => setResult(null)} title="Đã tạo tài khoản"
      description="Mật khẩu chỉ hiện lần này. Tải CSV hoặc in phiếu để phát cho học sinh."
      footer={<>
        {result?.created.length ? <>
          <button type="button" className="secondary" onClick={() => exportCredentials(result.created)}><Icon name="download" />Tải CSV</button>
          <button type="button" className="secondary" onClick={() => printSlips(name, result.created)}><Icon name="print" />In phiếu</button>
        </> : null}
        <button type="button" onClick={() => setResult(null)}>Xong</button>
      </>}>
      {result && <>
        {result.created.length > 0 && <div className="table-wrap"><table aria-label="Tài khoản vừa tạo" role="table" className="table table-stacked credential-table">
          <thead role="rowgroup"><tr role="row"><th role="columnheader">Họ và tên</th><th role="columnheader">Tên đăng nhập</th><th role="columnheader">Mật khẩu</th></tr></thead>
          <tbody role="rowgroup">{result.created.map((item) => <tr role="row" key={item.username}>
            <td role="cell">{item.full_name}</td><td role="cell" data-label="Tên đăng nhập"><code>{item.username}</code></td><td role="cell" data-label="Mật khẩu"><code>{item.password}</code></td></tr>)}</tbody>
        </table></div>}
        {result.failed.length > 0 && <div className="form-error" role="alert">
          <strong>Chưa tạo được {result.failed.length} em:</strong>
          <ul>{result.failed.map((item, index) => <li key={index}>{item.full_name}{item.username ? ` (${item.username})` : ""}: {item.error}</li>)}</ul>
        </div>}
      </>}
    </Modal>

    <Modal open={editingClass} onClose={() => setEditingClass(false)} title="Sửa thông tin lớp"
      footer={<><button type="button" className="secondary" onClick={() => setEditingClass(false)}>Huỷ</button>
        <button form="class-edit-form" disabled={busy} data-loading={busy || undefined}>Lưu</button></>}>
      {editingClass && <form id="class-edit-form" className="form" onSubmit={saveClass}>
        <label>Tên lớp<input name="name" defaultValue={name} maxLength={120} required autoFocus /></label>
        <label>Năm học<input name="school_year" defaultValue={board?.class.school_year ?? room?.school_year ?? ""}
          pattern="[0-9]{4}-[0-9]{4}" required /><span className="hint">Hai năm liên tiếp, ví dụ 2026-2027.</span></label>
      </form>}
    </Modal>

    <Modal open={renaming !== null} onClose={() => setRenaming(null)} title="Sửa họ tên"
      footer={<><button type="button" className="secondary" onClick={() => setRenaming(null)}>Huỷ</button>
        <button form="rename-form" disabled={busy} data-loading={busy || undefined}>Lưu</button></>}>
      {renaming && <form id="rename-form" className="form" onSubmit={rename}>
        <label>Họ và tên<input name="full_name" defaultValue={renaming.full_name ?? ""} maxLength={120} required autoFocus /></label>
      </form>}
    </Modal>

    <Modal open={confirm !== null} onClose={() => setConfirm(null)} title={confirm ? {
      remove: "Xoá khỏi lớp?", delete: "Xoá học sinh?", lock: "Khoá tài khoản?", unlock: "Mở khoá tài khoản?", password: "Tạo mật khẩu mới?",
    }[confirm.action] : ""}
      footer={<><button type="button" className="secondary" onClick={() => setConfirm(null)}>Huỷ</button>
        <button type="button" className={confirm?.action === "delete" || confirm?.action === "remove" ? "danger" : undefined}
          disabled={busy} data-loading={busy || undefined} onClick={() => void runConfirmed()}>Đồng ý</button></>}>
      {confirm && <p>{{
        remove: `${confirm.student.full_name ?? "Học sinh"} sẽ rời lớp. Bài đã nộp vẫn được giữ.`,
        delete: `Xoá ${confirm.student.full_name ?? "học sinh"} khỏi lớp và xoá luôn tài khoản (chỉ được khi em chưa nộp bài nào). Nếu em đã có bài nộp, hãy khoá tài khoản.`,
        lock: `${confirm.student.full_name ?? "Học sinh"} sẽ không đăng nhập được cho tới khi mở khoá. Điểm và bài nộp vẫn giữ nguyên.`,
        unlock: `${confirm.student.full_name ?? "Học sinh"} sẽ đăng nhập lại được bằng mật khẩu cũ.`,
        password: `Mật khẩu cũ của ${confirm.student.full_name ?? "học sinh"} sẽ không dùng được nữa.`,
      }[confirm.action]}</p>}
    </Modal>

    <Modal open={secret !== null} onClose={() => setSecret(null)} title="Mật khẩu mới"
      description="Chỉ hiện lần này. Gửi cho học sinh rồi đóng cửa sổ."
      footer={<>
        {secret && <button type="button" className="secondary" onClick={() => printSlips(name, [secret])}><Icon name="print" />In phiếu</button>}
        <button type="button" onClick={() => setSecret(null)}>Xong</button></>}>
      {secret && <dl className="secret">
        <div><dt>Học sinh</dt><dd>{secret.full_name}</dd></div>
        <div><dt>Tên đăng nhập</dt><dd><code>{secret.username}</code><CopyButton text={secret.username} /></dd></div>
        <div><dt>Mật khẩu</dt><dd><code>{secret.password}</code><CopyButton text={secret.password} /></dd></div>
      </dl>}
    </Modal>

  </>;
}

export default function Page() {
  return <Suspense fallback={<SkeletonRows />}><DetailPage /></Suspense>;
}
