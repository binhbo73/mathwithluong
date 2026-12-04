"use client";

import { useEffect, useState, type FormEvent } from "react";
import { request } from "./request";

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
  start_seconds: number; positions?: number[];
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
  const [items, setItems] = useState<Resource[]>([]);
  const [kind, setKind] = useState("link");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    request<Resource[]>(token, "/learning-resources").then((rows) => { if (active) setItems(rows); })
      .catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [token]);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const resource = await request<Resource>(token, "/learning-resources", {
        class_id: values.get("class_id"), topic_id: values.get("topic_id"), title: values.get("title"),
        error_code: values.get("error_code") || null,
        ...(kind === "link" ? { url: values.get("url") } : {
          stream_uid: values.get("stream_uid"), start_seconds: Number(values.get("start_seconds")),
        }),
      });
      setItems((current) => [...current, resource]);
      setNotice("Đã thêm tài liệu.");
      form.reset();
      setKind("link");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa thêm được tài liệu.");
    } finally {
      setBusy(false);
    }
  }

  return <section className="panel assignment-panel">
    <h2>Tài liệu học lại</h2>
    {error && <p role="alert" className="form-error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {items.length > 0 && <ResourceList token={token} items={items} />}
    {!classes.length || !topics.length ? <p>Cần có lớp và chủ đề để thêm tài liệu.</p> :
      <form onSubmit={(event) => void add(event)}>
        <fieldset disabled={busy}>
          <legend>Thêm tài liệu</legend>
          <label>Tên tài liệu<input name="title" required maxLength={160} /></label>
          <label>Lớp áp dụng<select name="class_id" required defaultValue="">
            <option value="">Chọn lớp</option>
            {classes.map((room) => <option value={room.id} key={room.id}>{room.name}</option>)}
          </select></label>
          <label>Chủ đề tài liệu<select name="topic_id" required defaultValue="">
            <option value="">Chọn chủ đề</option>
            {topics.map((topic) => <option key={topic.id} value={topic.id}>Khối {topic.grade_level} · {topic.name}</option>)}
          </select></label>
          <label>Mã lỗi tài liệu<select name="error_code" defaultValue="">
            <option value="">Dùng chung cho chủ đề</option>
            {Object.entries(errorLabels).map(([code, label]) => <option value={code} key={code}>{label}</option>)}
          </select></label>
          <label>Loại tài liệu<select value={kind} onChange={(event) => setKind(event.target.value)}>
            <option value="link">Liên kết HTTPS</option><option value="video">Video Stream riêng tư</option>
          </select></label>
          {kind === "link" ? <label>Liên kết tài liệu<input name="url" type="url" maxLength={2000} required /></label> :
            <>
              <label>Mã video Stream<input name="stream_uid" pattern="[a-f0-9]{32}" required /></label>
              <label>Bắt đầu ở giây<input name="start_seconds" type="number" min="0" max="86400" defaultValue={0} required /></label>
            </>}
          <button>Thêm tài liệu</button>
        </fieldset>
      </form>}
  </section>;
}
