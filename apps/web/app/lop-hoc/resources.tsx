"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Icon } from "../icons";
import { request } from "./request";
import { Badge, Drawer, EmptyState, Modal, PageHeader, SearchBox, SkeletonRows, normalize, useToast } from "./ui";

export const errorLabels = {
  arithmetic: "Tính toán",
  algebra: "Biến đổi đại số",
  reasoning: "Lập luận",
  missing_steps: "Thiếu bước giải",
  notation: "Ký hiệu",
};

export type Resource = {
  id: string; title: string; kind: "video" | "link"; url: string | null;
  class_id: string; topic_id: string; error_code: keyof typeof errorLabels | null;
  start_seconds: number; positions?: number[]; stream_uid?: string | null;
};

export function ResourceList({ token, items }: { token: string; items: Resource[] }) {
  const [player, setPlayer] = useState<{ id: string; url: string; expires: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function play(id: string) {
    setError("");
    setPlayer(null);
    setLoading(true);
    try {
      const playback = await request<{ url: string; expires: number }>(token, `/learning-resources/${id}/playback`);
      setPlayer({ id, ...playback });
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa mở được video.");
    } finally {
      setLoading(false);
    }
  }

  return <>
    {error && <p className="form-error" role="alert">{error}</p>}
    <ul>{items.map((resource) => <li key={resource.id}>
      {resource.kind === "link" ? <a href={resource.url} target="_blank" rel="noreferrer">{resource.title}</a> :
        <button type="button" className="secondary" disabled={loading} onClick={() => void play(resource.id)}>
          Xem video {resource.title}
        </button>}
      {(resource.error_code || resource.positions?.length) && <div>
        {resource.positions?.length > 0 && <>Câu {resource.positions.join(", ")} </>}
        {resource.error_code && <>· {errorLabels[resource.error_code]}</>}
      </div>}
      {player?.id === resource.id && <div className="review-video">
        <iframe src={player.url} title={resource.title} allow="autoplay; encrypted-media; picture-in-picture"
          allowFullScreen referrerPolicy="origin" />
        <p>Liên kết có hiệu lực đến {new Date(player.expires * 1000).toLocaleTimeString("vi-VN")}.</p>
        <button type="button" className="secondary" onClick={() => setPlayer(null)}>Đóng video</button>
      </div>}
    </li>)}</ul>
  </>;
}

export function ResourceLibrary({ token, classes, topics }: {
  token: string;
  classes: { id: string; name: string }[];
  topics: { id: string; name: string; grade_level: number }[];
}) {
  const { push } = useToast();
  const [items, setItems] = useState<Resource[] | null>(null);
  const [kind, setKind] = useState("link");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Resource | null>(null);
  const [query, setQuery] = useState("");
  const [classFilter, setClassFilter] = useState("");
  const [player, setPlayer] = useState<{ resource: Resource; url: string; expires: number } | null>(null);

  useEffect(() => {
    let active = true;
    request<Resource[]>(token, "/learning-resources").then((rows) => { if (active) setItems(rows); })
      .catch((failure: Error) => { if (active) { setItems([]); push({ tone: "error", title: "Không tải được tài liệu", text: failure.message }); } });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    setError("");
    setBusy(true);
    try {
      const body = {
        class_id: values.get("class_id"), topic_id: values.get("topic_id"), title: values.get("title"),
        error_code: values.get("error_code") || null,
        ...(kind === "link" ? { url: values.get("url") } : {
          stream_uid: values.get("stream_uid"), start_seconds: Number(values.get("start_seconds")),
        }),
      };
      const resource = editing
        ? await request<Resource>(token, `/learning-resources/${editing.id}`, body, "PUT")
        : await request<Resource>(token, "/learning-resources", body);
      setItems((current) => editing
        ? (current ?? []).map((item) => item.id === resource.id ? resource : item) : [...(current ?? []), resource]);
      push({ tone: "success", title: editing ? "Đã lưu tài liệu" : "Đã thêm tài liệu", text: resource.title });
      form.reset();
      setKind("link");
      setOpen(false);
      setEditing(null);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa thêm được tài liệu.");
    } finally {
      setBusy(false);
    }
  }

  function startEdit(resource: Resource) {
    setEditing(resource);
    setKind(resource.kind);
    setError("");
    setOpen(true);
  }

  async function remove(resource: Resource) {
    if (!window.confirm(`Xoá tài liệu “${resource.title}”?`)) return;
    try {
      await request(token, `/learning-resources/${resource.id}`, undefined, "DELETE");
      setItems((current) => (current ?? []).filter((item) => item.id !== resource.id));
      push({ tone: "success", title: "Đã xoá tài liệu", text: resource.title });
    } catch (failure) {
      push({ tone: "error", title: "Chưa xoá được tài liệu", text: failure instanceof Error ? failure.message : undefined });
    }
  }

  async function play(resource: Resource) {
    try {
      const playback = await request<{ url: string; expires: number }>(token, `/learning-resources/${resource.id}/playback`);
      setPlayer({ resource, ...playback });
    } catch (failure) {
      push({ tone: "error", title: "Chưa mở được video", text: failure instanceof Error ? failure.message : undefined });
    }
  }

  const ready = classes.length > 0 && topics.length > 0;
  const className = (id: string) => classes.find((room) => room.id === id)?.name ?? "—";
  const topicName = (id: string) => topics.find((topic) => topic.id === id)?.name ?? "—";
  const rows = (items ?? []).filter((item) => (!classFilter || item.class_id === classFilter)
    && normalize(`${item.title} ${topicName(item.topic_id)}`).includes(normalize(query)));
  const action = <button type="button" disabled={!ready} title={ready ? undefined : "Cần có lớp và chủ đề trước"}
    onClick={() => { setEditing(null); setKind("link"); setOpen(true); }}><Icon name="plus" />Thêm tài liệu</button>;

  return <>
    <PageHeader title="Tài liệu ôn tập" actions={action}
      description="Video và liên kết ôn tập, tự gợi ý cho học sinh theo chủ đề và lỗi sai sau khi chấm." />
    <section className="card table-card">
      <div className="toolbar">
        <SearchBox value={query} onChange={setQuery} placeholder="Tìm tài liệu, chủ đề…" />
        {classes.length > 1 && <select className="toolbar-select" aria-label="Lọc theo lớp" value={classFilter}
          onChange={(event) => setClassFilter(event.target.value)}>
          <option value="">Tất cả lớp</option>
          {classes.map((room) => <option key={room.id} value={room.id}>{room.name}</option>)}
        </select>}
      </div>
      {items === null ? <SkeletonRows /> : !items.length ? <EmptyState icon="play" title="Chưa có tài liệu"
        text={ready ? "Thêm video hoặc liên kết để học sinh ôn đúng phần còn yếu." : "Cần có ít nhất một lớp và một chủ đề trước khi thêm tài liệu."}
        action={ready ? action : undefined} />
        : !rows.length ? <EmptyState icon="search" title="Không tìm thấy tài liệu phù hợp" />
        : <div className="table-wrap"><table aria-label="Tài liệu ôn tập" role="table" className="table table-stacked">
          <thead role="rowgroup"><tr role="row"><th role="columnheader">Tài liệu</th><th role="columnheader">Chủ đề</th><th role="columnheader">Lớp</th><th role="columnheader">Lỗi gợi ý</th><th role="columnheader" aria-label="Mở" /></tr></thead>
          <tbody role="rowgroup">{rows.map((item) => <tr role="row" key={item.id}>
            <td role="cell"><span className="cell-title"><span className="row-icon"><Icon name={item.kind === "video" ? "play" : "file"} width={18} height={18} /></span>{item.title}</span></td>
            <td role="cell" data-label="Chủ đề">{topicName(item.topic_id)}</td>
            <td role="cell" data-label="Lớp">{className(item.class_id)}</td>
            <td role="cell" data-label="Lỗi thường gặp">{item.error_code ? <Badge tone="amber">{errorLabels[item.error_code]}</Badge> : <span className="muted">Dùng chung</span>}</td>
            <td role="cell" className="cell-end nowrap">{item.kind === "link" && item.url
              ? <a className="text-link" href={item.url} target="_blank" rel="noreferrer">Mở liên kết<Icon name="arrow" width={14} height={14} /></a>
              : <button type="button" className="secondary small" onClick={() => void play(item)}><Icon name="play" width={16} height={16} />Xem video</button>}
              <button type="button" className="icon-button subtle" aria-label={`Sửa ${item.title}`} title="Sửa tài liệu"
                onClick={() => startEdit(item)}><Icon name="edit" width={17} height={17} /></button>
              <button type="button" className="icon-button subtle danger" aria-label={`Xoá ${item.title}`} title="Xoá tài liệu"
                onClick={() => void remove(item)}><Icon name="trash" width={17} height={17} /></button></td>
          </tr>)}</tbody>
        </table></div>}
    </section>

    <Drawer open={open} onClose={() => { setOpen(false); setError(""); setEditing(null); }} title={editing ? "Sửa tài liệu" : "Thêm tài liệu"}
      description="Chọn lớp, chủ đề và lỗi cần ôn tập."
      footer={<>
        <button type="button" className="secondary" onClick={() => setOpen(false)}>Huỷ</button>
        <button form="resource-form" disabled={busy} data-loading={busy || undefined}>
          {busy ? "Đang lưu…" : editing ? "Lưu thay đổi" : "Thêm tài liệu"}
        </button>
      </>}>
      <form id="resource-form" key={editing?.id ?? "new"} className="form" onSubmit={(event) => void add(event)}>
        {error && <p className="form-error" role="alert">{error}</p>}
        <label>Tên tài liệu<input name="title" required maxLength={160} defaultValue={editing?.title}
          placeholder="Ví dụ: Video giải phương trình bậc hai" /></label>
        <div className="segmented" role="radiogroup" aria-label="Loại tài liệu">
          <button type="button" role="radio" aria-checked={kind === "link"} onClick={() => setKind("link")}><Icon name="file" width={16} height={16} />Liên kết</button>
          <button type="button" role="radio" aria-checked={kind === "video"} onClick={() => setKind("video")}><Icon name="play" width={16} height={16} />Video riêng tư</button>
        </div>
        {kind === "link" ? <label>Liên kết (https://…)<input name="url" type="url" maxLength={2000} required placeholder="https://"
          defaultValue={editing?.url ?? undefined} /></label> :
          <div className="field-row">
            <label>Mã video Stream<input name="stream_uid" pattern="[a-f0-9]{32}" required className="mono"
              defaultValue={editing?.stream_uid ?? undefined} /></label>
            <label>Bắt đầu ở giây<input name="start_seconds" type="number" min="0" max="86400" defaultValue={editing?.start_seconds ?? 0} required /></label>
          </div>}
        <div className="field-row">
          <label>Lớp áp dụng<select name="class_id" required defaultValue={editing?.class_id ?? (classes.length === 1 ? classes[0].id : "")}>
            <option value="">Chọn lớp</option>
            {classes.map((room) => <option value={room.id} key={room.id}>{room.name}</option>)}
          </select></label>
          <label>Chủ đề<select name="topic_id" required defaultValue={editing?.topic_id ?? ""}>
            <option value="">Chọn chủ đề</option>
            {topics.map((topic) => <option key={topic.id} value={topic.id}>Khối {topic.grade_level} · {topic.name}</option>)}
          </select></label>
        </div>
        <label>Gợi ý khi học sinh mắc lỗi<select name="error_code" defaultValue={editing?.error_code ?? ""}>
          <option value="">Mọi lỗi trong chủ đề</option>
          {Object.entries(errorLabels).map(([code, label]) => <option value={code} key={code}>{label}</option>)}
        </select></label>
      </form>
    </Drawer>

    <Modal open={Boolean(player)} onClose={() => setPlayer(null)} title={player?.resource.title ?? ""}
      description={player ? `Liên kết xem có hiệu lực đến ${new Date(player.expires * 1000).toLocaleTimeString("vi-VN")}.` : undefined}>
      {player && <div className="review-video"><iframe src={player.url} title={player.resource.title}
        allow="autoplay; encrypted-media; picture-in-picture" allowFullScreen referrerPolicy="origin" /></div>}
    </Modal>
  </>;
}
