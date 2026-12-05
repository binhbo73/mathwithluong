"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { Icon } from "../../icons";
import { useData } from "../data";
import { request } from "../request";
import { useSession } from "../session";
import { CopyButton, Drawer, EmptyState, PageHeader, SearchBox, SkeletonRows, normalize, useToast } from "../ui";

function ClassesPage() {
  const { token, user } = useSession();
  const { classes, loading, reloadClasses } = useData();
  const { push } = useToast();
  const params = useSearchParams();
  const teacher = user.role === "teacher";
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (params.get("tao") || params.get("tham-gia")) setOpen(true);
  }, [params]);

  const rows = classes.filter((room) => normalize(`${room.name} ${room.school_year}`).includes(normalize(query)));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries([...new FormData(form)].filter(([, value]) => String(value).trim()));
    setBusy(true);
    setError("");
    request<{ name: string }>(token, teacher ? "/classes" : "/classes/join", data)
      .then(async (room) => {
        await reloadClasses();
        form.reset();
        setOpen(false);
        push({ tone: "success", title: teacher ? "Đã tạo lớp" : "Đã tham gia lớp", text: room.name });
      })
      .catch((failure: Error) => setError(failure.message))
      .finally(() => setBusy(false));
  }

  const year = new Date().getFullYear();
  const action = <button type="button" onClick={() => setOpen(true)}><Icon name="plus" />{teacher ? "Tạo lớp" : "Tham gia lớp"}</button>;

  return <>
    <PageHeader title="Lớp học" actions={action}
      description={teacher ? "Quản lý các lớp, tài khoản học sinh, bảng xếp hạng và mã tham gia." : "Các lớp em đã tham gia. Mở lớp để xem bảng xếp hạng và chuỗi làm bài."} />

    <section className="card table-card">
      <div className="toolbar">
        <SearchBox value={query} onChange={setQuery} placeholder="Tìm theo tên lớp, năm học…" />
        <span className="muted">{rows.length} lớp</span>
      </div>
      {loading ? <SkeletonRows /> : !classes.length ? <EmptyState icon="users"
        title={teacher ? "Chưa có lớp nào" : "Bạn chưa tham gia lớp nào"}
        text={teacher ? "Tạo lớp đầu tiên để nhận mã tham gia gửi cho học sinh." : "Nhập mã tham gia giáo viên đã gửi để vào lớp."}
        action={action} /> : !rows.length ? <EmptyState icon="search" title="Không tìm thấy lớp phù hợp" /> :
        <div className="table-wrap"><table aria-label="Danh sách lớp" role="table" className="table table-stacked">
          <thead role="rowgroup"><tr role="row"><th role="columnheader">Tên lớp</th><th role="columnheader">Năm học</th>{teacher && <th role="columnheader">Mã tham gia</th>}</tr></thead>
          <tbody role="rowgroup">{rows.map((room) => <tr role="row" key={room.id}>
            <td role="cell"><Link className="cell-title cell-link" href={`/lop-hoc/lop/chi-tiet?id=${room.id}`}>
              <span className="row-icon"><Icon name="users" width={18} height={18} /></span>{room.name}
              <Icon name="chevron-right" width={16} height={16} className="cell-chevron" /></Link></td>
            <td role="cell" data-label="Năm học">{room.school_year}</td>
            {teacher && <td role="cell" data-label="Mã tham gia">{room.join_code && <span className="code-cell"><code>{room.join_code}</code><CopyButton text={room.join_code} label="Sao chép mã" /></span>}</td>}
          </tr>)}</tbody>
        </table></div>}
    </section>

    <Drawer open={open} onClose={() => { setOpen(false); setError(""); }}
      title={teacher ? "Tạo lớp mới" : "Tham gia lớp"}
      description={teacher ? "Sau khi tạo, gửi mã tham gia cho học sinh để các em vào lớp." : "Nhập mã 16 ký tự giáo viên đã gửi."}
      footer={<>
        <button type="button" className="secondary" onClick={() => setOpen(false)}>Huỷ</button>
        <button form="class-form" disabled={busy} data-loading={busy || undefined}>{teacher ? "Tạo lớp" : "Tham gia"}</button>
      </>}>
      <form id="class-form" className="form" onSubmit={submit}>
        {error && <p className="form-error" role="alert">{error}</p>}
        {teacher ? <>
          <label>Tên lớp<input name="name" maxLength={120} placeholder="Ví dụ: Lớp 9A" required /></label>
          <label>Năm học<input name="school_year" placeholder={`${year}-${year + 1}`} defaultValue={`${year}-${year + 1}`}
            pattern="[0-9]{4}-[0-9]{4}" required /><span className="hint">Hai năm liên tiếp, ví dụ {year}-{year + 1}.</span></label>
        </> : <>
          <label>Mã tham gia<input name="code" autoCapitalize="characters" pattern="[A-Fa-f0-9]{16}"
            placeholder="Ví dụ: 4D7EF5304483F843" required className="mono" /></label>
          <label>Họ và tên của em<input name="full_name" maxLength={120} autoComplete="name" placeholder="Ví dụ: Nguyễn Văn An" />
            <span className="hint">Tên hiện trong danh sách lớp và bảng xếp hạng. Bỏ trống nếu thầy/cô đã tạo tài khoản cho em.</span></label>
        </>}
      </form>
    </Drawer>
  </>;
}

export default function Page() {
  return <Suspense fallback={<SkeletonRows />}><ClassesPage /></Suspense>;
}
