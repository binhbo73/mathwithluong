"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { Icon } from "../../../icons";
import { useData, type QuestionSet, type RubricItem } from "../../data";
import { MathText, cleanPrompt } from "../../math-text";
import { request } from "../../request";
import { useSession } from "../../session";
import { OriginalFile } from "../../source-view";
import { Badge, PageHeader, Tabs, useToast } from "../../ui";

type Draft = {
  key: string; id?: string; topic_id: string | null; prompt_md: string; answer_key: string; max_score: string;
  rubric: RubricItem[];
};
type Pane = "questions" | "rubric";

const cents = (value: string | number) => Math.round(Number(value || 0) * 100);
const nextCode = (items: RubricItem[]) => {
  for (let index = 1; ; index += 1) if (!items.some((item) => item.code === `B${index}`)) return `B${index}`;
};

/** Gửi tệp gốc thay thế (chỉ để xem đối chiếu; không phân tích lại để không mất phần đã sửa tay). */
async function replaceSource(token: string, setId: string, kind: Pane, file: File) {
  const response = await fetch(`/api/backend/question-sets/${setId}/sources/${kind}?filename=${encodeURIComponent(file.name)}`, {
    method: "PUT", body: file, cache: "no-store",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": file.type || "application/octet-stream" },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === "string" ? body.detail : "Chưa tải được tệp.");
  }
}

function MathField({ label, value, rows, required, onChange }: {
  label: string; value: string; rows: number; required?: boolean; onChange: (value: string) => void;
}) {
  const [editing, setEditing] = useState(() => Boolean(required && !value.trim()));
  const canPreview = !required || Boolean(value.trim());
  const showEditor = editing || !canPreview;

  return <div className="se-field">
    <div className="se-field-head">
      <b>{label}</b>
      {canPreview && <button type="button" className="secondary small" onClick={() => setEditing(!showEditor)}>
        {showEditor ? "Xem trước" : `Sửa ${label.toLowerCase()}`}
      </button>}
    </div>
    {showEditor ? <label>
      <span className="hint">Viết công thức LaTeX trong $…$, ví dụ $x^2 + 1$.</span>
      <textarea rows={rows} required={required} value={value} aria-label={label}
        onChange={(event) => onChange(event.target.value)} />
    </label> : value.trim() ? <div className="se-preview"><MathText text={value} /></div>
      : <p className="muted se-empty">Chưa có đáp án.</p>}
  </div>;
}

function QuestionEditor({ draft, index, total, topics, change, move, remove }: {
  draft: Draft; index: number; total: number; topics: { id: string; name: string }[];
  change: (part: Partial<Draft>) => void; move: (offset: number) => void; remove: () => void;
}) {
  const rubricTotal = draft.rubric.reduce((sum, item) => sum + cents(item.points), 0);
  const balanced = draft.rubric.length === 0 || rubricTotal === cents(draft.max_score);
  const setItem = (position: number, part: Partial<RubricItem>) =>
    change({ rubric: draft.rubric.map((item, at) => at === position ? { ...item, ...part } : item) });
  return <section className="se-question">
    <header>
      <span className="question-no">Câu {index + 1}</span>
      <label className="se-score"><input type="number" min="0.01" step="0.01" required value={draft.max_score}
        aria-label={`Điểm tối đa câu ${index + 1}`} onChange={(event) => change({ max_score: event.target.value })} /> điểm</label>
      <select value={draft.topic_id ?? ""} aria-label="Chủ đề" onChange={(event) => change({ topic_id: event.target.value || null })}>
        <option value="">Không gắn chủ đề</option>
        {topics.map((topic) => <option key={topic.id} value={topic.id}>{topic.name}</option>)}
      </select>
      <span className="se-tools">
        <button type="button" className="secondary small" disabled={index === 0} onClick={() => move(-1)} aria-label="Đưa lên">↑</button>
        <button type="button" className="secondary small" disabled={index === total - 1} onClick={() => move(1)} aria-label="Đưa xuống">↓</button>
        <button type="button" className="secondary small" onClick={remove}>Xoá câu</button>
      </span>
    </header>
    <MathField label="Đề bài" value={draft.prompt_md} required
      rows={Math.min(14, Math.max(3, draft.prompt_md.split("\n").length + 1))}
      onChange={(prompt_md) => change({ prompt_md })} />
    <MathField label="Đáp án" value={draft.answer_key} rows={2}
      onChange={(answer_key) => change({ answer_key })} />
    <div className="se-rubric">
      <div className="se-rubric-head">
        <b>Barem từng bước</b>
        <Badge tone={balanced ? "green" : "amber"}>{rubricTotal / 100}/{Number(draft.max_score) || 0} điểm</Badge>
      </div>
      {draft.rubric.map((item, position) => <div className="se-rubric-item" key={position}>
        <textarea rows={1} required value={item.description} aria-label={`Bước ${position + 1}`}
          onChange={(event) => setItem(position, { description: event.target.value })} />
        <input type="number" min="0" step="0.01" required value={item.points} aria-label="Điểm bước"
          onChange={(event) => setItem(position, { points: event.target.value })} />
        <label className="check-label"><input type="checkbox" checked={item.required}
          onChange={(event) => setItem(position, { required: event.target.checked })} />Bắt buộc</label>
        <button type="button" className="secondary small" aria-label={`Xoá bước ${position + 1}`}
          onClick={() => change({ rubric: draft.rubric.filter((_, at) => at !== position) })}>✕</button>
      </div>)}
      <button type="button" className="secondary small" onClick={() => change({ rubric: [...draft.rubric, {
        code: nextCode(draft.rubric), description: "", points: "0", required: false,
      }] })}><Icon name="plus" width={14} height={14} />Thêm bước</button>
      {!balanced && <p className="rv-warn">Tổng điểm các bước phải bằng điểm của câu.</p>}
    </div>
  </section>;
}

function EditQuestionSet() {
  const { token } = useSession();
  const { topics, reloadSets } = useData();
  const { push } = useToast();
  const router = useRouter();
  const id = useSearchParams().get("id") ?? "";
  const [set, setSet] = useState<QuestionSet | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [pane, setPane] = useState<Pane>("questions");
  const [paneVersion, setPaneVersion] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!id) return;
    request<QuestionSet>(token, `/question-sets/${id}`).then((found) => {
      setSet(found);
      setTitle(found.title);
      setDescription(found.description);
      setDrafts((found.questions ?? []).map((question) => ({
        key: question.id, id: question.id, topic_id: question.topic_id,
        // Bỏ sẵn chữ thừa của tệp gốc ("Câu 12. (3,0 điểm).", "Trang 2"…); thầy cô xem lại trước khi lưu.
        prompt_md: cleanPrompt(question.prompt_md), answer_key: question.answer_key,
        max_score: String(Number(question.max_score)),
        rubric: (question.rubric ?? []).map((item) => ({ ...item, points: String(Number(item.points)) })),
      })));
    }).catch((failure: Error) => setError(failure.message));
  }, [id, token]);

  const update = (key: string, part: Partial<Draft>) =>
    setDrafts((current) => current.map((draft) => draft.key === key ? { ...draft, ...part } : draft));
  const move = (index: number, offset: number) => setDrafts((current) => {
    const ordered = [...current];
    [ordered[index], ordered[index + offset]] = [ordered[index + offset], ordered[index]];
    return ordered;
  });
  const total = drafts.reduce((sum, draft) => sum + cents(draft.max_score), 0) / 100;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const unbalanced = drafts.findIndex((draft) => draft.rubric.length > 0
      && draft.rubric.reduce((sum, item) => sum + cents(item.points), 0) !== cents(draft.max_score));
    if (unbalanced >= 0) { setError(`Câu ${unbalanced + 1}: tổng điểm các bước chưa bằng điểm của câu.`); return; }
    setBusy(true);
    try {
      await request(token, `/question-sets/${id}`, {
        title, description,
        questions: drafts.map(({ key: _key, ...draft }) => ({
          ...draft, max_score: draft.max_score,
          rubric: draft.rubric.map((item) => ({ ...item, description: item.description.trim() })),
        })),
      }, "PUT");
      await reloadSets();
      push({ tone: "success", title: "Đã lưu bộ đề", text: "Bài giao sau sẽ dùng nội dung mới. Bài đã giao giữ nguyên." });
      router.push("/lop-hoc/bo-de");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa lưu được bộ đề.");
    } finally {
      setBusy(false);
    }
  }

  async function replace(kind: Pane, file: File | undefined) {
    if (!file) return;
    try {
      await replaceSource(token, id, kind, file);
      setPane(kind);
      setPaneVersion((value) => value + 1);
      push({ tone: "success", title: "Đã thay tệp gốc", text: file.name });
    } catch (failure) {
      push({ tone: "error", title: "Chưa thay được tệp", text: failure instanceof Error ? failure.message : "" });
    }
  }

  if (!id) return <p className="form-error">Thiếu mã bộ đề.</p>;
  return <form onSubmit={(event) => void save(event)}>
    <PageHeader title="Sửa bộ đề" back={{ href: "/lop-hoc/bo-de", label: "Bộ đề" }}
      description="Đối chiếu tệp gốc khi sửa đề, đáp án và barem. Dùng chế độ xem trước để kiểm tra công thức."
      actions={<button disabled={busy || !set}><Icon name="check" />{busy ? "Đang lưu…" : "Lưu bộ đề"}</button>} />
    {error && <p className="form-error" role="alert">{error}</p>}
    {!set ? !error && <p className="muted"><span className="spinner dark small" /> Đang tải bộ đề…</p> : <div className="se-layout">
      <aside className="se-source">
        <Tabs<Pane> label="Tệp gốc" value={pane} onChange={setPane}
          items={[{ id: "questions", label: "Đề gốc" }, { id: "rubric", label: "Barem gốc" }]} />
        <OriginalFile key={`${pane}:${paneVersion}`} token={token} src={`/question-sets/${id}/sources/${pane}/view`}
          title={pane === "questions" ? "Tệp đề gốc" : "Tệp barem gốc"} />
        <label className="se-replace">Thay {pane === "questions" ? "tệp đề" : "tệp barem"} gốc
          <input type="file" accept=".pdf,.docx,.doc,.xlsx,.png,.jpg,.jpeg,.txt"
            onChange={(event) => { void replace(pane, event.target.files?.[0]); event.target.value = ""; }} /></label>
      </aside>
      <div className="se-main">
        <section className="se-meta">
          <label>Tên bộ đề<input value={title} required maxLength={160} onChange={(event) => setTitle(event.target.value)} /></label>
          <label>Mô tả<textarea rows={3} maxLength={4000} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
          <p className="muted">{drafts.length} câu · tổng {total} điểm</p>
        </section>
        {drafts.map((draft, index) => <QuestionEditor key={draft.key} draft={draft} index={index} total={drafts.length}
          topics={topics} change={(part) => update(draft.key, part)} move={(offset) => move(index, offset)}
          remove={() => {
            if (window.confirm(`Xoá câu ${index + 1}?`)) setDrafts((current) => current.filter((item) => item.key !== draft.key));
          }} />)}
        <button type="button" className="secondary" onClick={() => setDrafts((current) => [...current, {
          key: crypto.randomUUID(), topic_id: null, prompt_md: "", answer_key: "", max_score: "1",
          rubric: [{ code: "B1", description: "Ra đúng kết quả", points: "1", required: false }],
        }])}><Icon name="plus" />Thêm câu</button>
        <div className="se-save"><button disabled={busy}><Icon name="check" />{busy ? "Đang lưu…" : "Lưu bộ đề"}</button></div>
      </div>
    </div>}
  </form>;
}

export default function EditQuestionSetPage() {
  return <Suspense fallback={null}><EditQuestionSet /></Suspense>;
}
