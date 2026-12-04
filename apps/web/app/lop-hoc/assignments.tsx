"use client";

import { useEffect, useState, type FormEvent } from "react";
import { request } from "./request";
import { Submission } from "./submission";

type Item = { code: string; description: string; points: string; required: boolean };
type Adjustment = { item_code: string; when: "met" | "not_met"; kind: "cap" | "deduct"; points: string };
type Source = { question_id: string; prompt_md: string; max_score: string };
type Question = Source & { items: Item[]; notes: string; adjustments?: Adjustment[] };
type Settings = {
  title: string; open_at: string; due_at: string; pass_score: string;
  max_attempts: number; allow_late: boolean;
};
type Draft = Settings & { questions: Question[] };
type Saved = {
  id: string; class_id: string; revision: number; published_version: number;
  draft: Draft; publication_errors: string[];
};
type StudentAssignment = Settings & { id: string; class_id: string; version_no: number; questions: Source[] };
type Version = { version_no: number; draft_revision: number; published_at: string; snapshot: Draft };
type Preview = { total: string; passed: boolean | null; review_reasons: string[] };
type Props = {
  token: string; teacher: boolean; classes: { id: string; name: string }[];
  sets: { id: string; title: string }[];
};

function localInput(iso: string) {
  const instant = new Date(iso);
  return new Date(instant.getTime() - instant.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function freshDraft(): Draft {
  const now = new Date();
  return {
    title: "", open_at: localInput(now.toISOString()),
    due_at: localInput(new Date(now.getTime() + 7 * 86400000).toISOString()),
    pass_score: "0", max_attempts: 1, allow_late: false, questions: [],
  };
}

function editableDraft(draft: Draft): Draft {
  return { ...draft, open_at: localInput(draft.open_at), due_at: localInput(draft.due_at) };
}

const formatTime = (time: string) => new Date(time).toLocaleString("vi-VN");

export function Assignments({ token, teacher, classes, sets }: Props) {
  const [rows, setRows] = useState<(Saved | StudentAssignment)[]>([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [classId, setClassId] = useState("");
  const [saved, setSaved] = useState<Saved | null>(null);
  const [history, setHistory] = useState<Version[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [dirty, setDirty] = useState(false);
  const [met, setMet] = useState<string[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [opened, setOpened] = useState<Set<string>>(() => new Set());

  useEffect(() => {
    let active = true;
    request<(Saved | StudentAssignment)[]>(token, "/assignments")
      .then((result) => { if (active) setRows(result); })
      .catch((failure: Error) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [token]);

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await operation();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Không thể hoàn tất yêu cầu.");
    } finally {
      setBusy(false);
    }
  }

  function edit(changes: Partial<Draft>) {
    setDraft((current) => current && { ...current, ...changes });
    setDirty(true);
    setPreview(null);
  }

  function loadEditor(row: Saved | null) {
    setSaved(row);
    setDraft(row ? editableDraft(row.draft) : freshDraft());
    setClassId(row?.class_id ?? classes[0]?.id ?? "");
    setDirty(!row);
    setHistory([]);
    setSources([]);
    setMet([]);
    setPreview(null);
  }

  function updateRow(row: Saved) {
    setRows((current) => current.some((item) => item.id === row.id)
      ? current.map((item) => item.id === row.id ? row : item) : [...current, row]);
    setSaved(row);
  }

  function openEditor(row: Saved) {
    void run(async () => {
      const current = await request<Saved>(token, `/assignments/${row.id}`);
      loadEditor(current);
      if (current.published_version) {
        setHistory(await request<Version[]>(token, `/assignments/${row.id}/rubric/versions`));
      }
    });
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft) return;
    void run(async () => {
      const questions = draft.questions.map(({ question_id, items, notes, adjustments }) => ({
        question_id, items, notes, adjustments: adjustments ?? [],
      }));
      const settings = {
        ...draft, questions, open_at: new Date(draft.open_at).toISOString(),
        due_at: new Date(draft.due_at).toISOString(),
      };
      let row: Saved;
      if (!saved) {
        row = await request<Saved>(token, "/assignments", { ...settings, class_id: classId });
      } else if (saved.published_version) {
        row = await request<Saved>(token, `/assignments/${saved.id}/rubric/versions`, {
          expected_revision: saved.revision, questions, pass_score: draft.pass_score,
        });
      } else {
        row = await request<Saved>(token, `/assignments/${saved.id}`, {
          ...settings, expected_revision: saved.revision,
        }, "PUT");
      }
      updateRow(row);
      setDraft(editableDraft(row.draft));
      setDirty(false);
      setMet([]);
      setPreview(null);
      setNotice("Đã lưu bản nháp.");
    });
  }

  function publish() {
    if (!saved) return;
    void run(async () => {
      const path = `/assignments/${saved.id}`;
      const version = await request<Version>(token, `${path}/publish`, { expected_revision: saved.revision });
      updateRow({ ...saved, published_version: version.version_no });
      setHistory(await request<Version[]>(token, `${path}/rubric/versions`));
      setNotice(`Đã phát hành phiên bản ${version.version_no}.`);
    });
  }

  const canPublish = saved && !dirty && !saved.publication_errors.length;
  const locked = Boolean(saved?.published_version);

  return <section className="panel assignment-panel" aria-labelledby="assignments-title">
    <h2 id="assignments-title">Bài giao</h2>
    {error && <p className="form-error" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {loading ? <p role="status">Đang tải bài giao…</p> : rows.length === 0 && <p>Chưa có bài giao.</p>}
    <ul>{rows.map((row) => <li key={row.id}>{"draft" in row ? (
      <button type="button" className="secondary" disabled={busy || dirty} onClick={() => openEditor(row)}>
        {row.draft.title} · {row.published_version ? `Phiên bản ${row.published_version}` : "Nháp"}
      </button>
    ) : <details onToggle={(event) => {
      if (event.currentTarget.open) setOpened((current) => new Set(current).add(row.id));
    }}>
      <summary>{row.title}</summary>
      <p>Hạn nộp {formatTime(row.due_at)} · Phiên bản {row.version_no} · Tối đa {row.max_attempts} lượt</p>
      <ol>{row.questions.map((question) => <li key={question.question_id}>{question.prompt_md} · {question.max_score} điểm</li>)}</ol>
      {opened.has(row.id) && <Submission token={token} assignmentId={row.id} dueAt={row.due_at}
        maxAttempts={row.max_attempts} allowLate={row.allow_late} />}
    </details>}</li>)}</ul>
    {teacher && <button type="button" disabled={loading || busy || dirty || !classes.length} onClick={() => loadEditor(null)}>Tạo bài giao</button>}
    {teacher && draft && <>
      <form onSubmit={save}>
        <h3>{saved ? "Chỉnh sửa bài giao" : "Bài giao mới"}</h3>
        <fieldset disabled={busy || locked}>
          <legend>Thông tin bài giao</legend>
          <label>Lớp<select required value={classId} disabled={Boolean(saved)} onChange={(e) => { setClassId(e.target.value); setDirty(true); }}>
            {classes.map((room) => <option value={room.id} key={room.id}>{room.name}</option>)}
          </select></label>
          <label>Tên bài<input value={draft.title} maxLength={160} required onChange={(e) => edit({ title: e.target.value })} /></label>
          <label>Giờ mở theo thiết bị<input type="datetime-local" required value={draft.open_at} onChange={(e) => edit({ open_at: e.target.value })} /></label>
          <label>Hạn nộp theo thiết bị<input type="datetime-local" required value={draft.due_at} onChange={(e) => edit({ due_at: e.target.value })} /></label>
          <label>Số lượt nộp tối đa<input type="number" min={1} max={20} required value={draft.max_attempts} onChange={(e) => edit({ max_attempts: e.target.valueAsNumber })} /></label>
          <label className="check-label"><input type="checkbox" checked={draft.allow_late} onChange={(e) => edit({ allow_late: e.target.checked })} /> Cho phép nộp muộn</label>
        </fieldset>
        <fieldset disabled={busy}>
          <legend>Barem</legend>
          <label>Điểm đạt<input type="number" step="0.01" min="0" max="999999.99" required value={draft.pass_score} onChange={(e) => edit({ pass_score: e.target.value })} /></label>
          {!locked && <>
            <label><span id="assignment-source-label">Bộ đề nguồn</span><select aria-labelledby="assignment-source-label" defaultValue="" onChange={(e) => {
              const id = e.target.value;
              setSources([]);
              if (id) void run(async () => {
                const set = await request<{ questions: (Omit<Source, "question_id"> & { id: string })[] }>(token, `/question-sets/${id}`);
                setSources(set.questions.map(({ id, ...question }) => ({ ...question, question_id: id })));
              });
            }}>
              <option value="">Chọn một bộ đề</option>
              {sets.map((set) => <option value={set.id} key={set.id}>{set.title}</option>)}
            </select></label>
            <ul>{sources.filter((source) => !draft.questions.some((question) => question.question_id === source.question_id))
              .map((source) => <li key={source.question_id}>
                <button type="button" className="secondary" disabled={draft.questions.length >= 100}
                  onClick={() => edit({ questions: [...draft.questions, { ...source, notes: "", items: [] }] })}>
                  Thêm {source.prompt_md}
                </button>
              </li>)}</ul>
          </>}
          {draft.questions.map((question, position) => {
            const adjustments = question.adjustments ?? [];
            const update = (changes: Partial<Question>) => edit({ questions: draft.questions.map(
              (item, index) => index === position ? { ...item, ...changes } : item,
            ) });
            return <fieldset key={question.question_id}>
              <legend>Câu {position + 1} · {question.max_score} điểm</legend>
              <p>{question.prompt_md}</p>
              {question.items.map((item, index) => {
                const updateItem = (changes: Partial<Item>) => update({ items: question.items.map(
                  (value, itemIndex) => itemIndex === index ? { ...value, ...changes } : value,
                ) });
                return <fieldset key={index}>
                  <legend>Mục {index + 1}</legend>
                  <label>Mã mục<input required maxLength={32} value={item.code} onChange={(e) => updateItem({ code: e.target.value })} /></label>
                  <label>Tiêu chí<textarea required maxLength={2000} value={item.description} onChange={(e) => updateItem({ description: e.target.value })} /></label>
                  <label>Điểm<input type="number" min="0" max={question.max_score} step="0.01" required value={item.points} onChange={(e) => updateItem({ points: e.target.value })} /></label>
                  <label className="check-label"><input type="checkbox" checked={item.required} onChange={(e) => updateItem({ required: e.target.checked })} /> Bắt buộc để đạt</label>
                  <button type="button" className="secondary" onClick={() => update({ items: question.items.filter((_, i) => i !== index) })}>Bỏ mục {index + 1}</button>
                </fieldset>;
              })}
              <label>Ghi chú chấm cho giáo viên<textarea maxLength={4000} value={question.notes} onChange={(e) => update({ notes: e.target.value })} /></label>
              <details>
                <summary>Quy tắc trừ hoặc giới hạn điểm</summary>
                {adjustments.map((rule, index) => {
                  const updateRule = (changes: Partial<Adjustment>) => update({ adjustments: adjustments.map(
                    (item, ruleIndex) => ruleIndex === index ? { ...item, ...changes } : item,
                  ) });
                  return <fieldset key={index}>
                    <legend>Quy tắc {index + 1}</legend>
                    <label>Mục điều kiện<select required value={rule.item_code} onChange={(e) => updateRule({ item_code: e.target.value })}>
                      <option value="">Chọn mục barem</option>
                      {question.items.filter((item) => item.code).map((item, i) =>
                        <option key={i} value={item.code}>{item.code} · {item.description}</option>)}
                    </select></label>
                    <label>Áp dụng khi<select value={rule.when} onChange={(e) => updateRule({ when: e.target.value as Adjustment["when"] })}>
                      <option value="met">Mục đạt</option><option value="not_met">Mục chưa đạt</option>
                    </select></label>
                    <label>Cách tính<select value={rule.kind} onChange={(e) => updateRule({ kind: e.target.value as Adjustment["kind"] })}>
                      <option value="cap">Giới hạn điểm câu</option><option value="deduct">Trừ điểm câu</option>
                    </select></label>
                    <label>Số điểm<input type="number" min="0" step="0.01" max={question.max_score} required
                      value={rule.points} onChange={(e) => updateRule({ points: e.target.value })} /></label>
                    <button type="button" className="secondary" onClick={() => update({
                      adjustments: adjustments.filter((_, i) => i !== index),
                    })}>Bỏ quy tắc {index + 1}</button>
                  </fieldset>;
                })}
                <button type="button" className="secondary" disabled={!question.items.length || adjustments.length >= 30}
                  onClick={() => update({
                    adjustments: [...adjustments, { item_code: "", when: "not_met", kind: "cap", points: "0" }],
                  })}>Thêm quy tắc điểm</button>
              </details>
              <button type="button" className="secondary" disabled={question.items.length >= 100} onClick={() => update({
                items: [...question.items, { code: "", description: "", points: "0", required: false }],
              })}>Thêm mục barem</button>
              {!locked && <button type="button" className="secondary" onClick={() => edit({
                questions: draft.questions.filter((_, i) => i !== position),
              })}>Bỏ câu {position + 1}</button>}
            </fieldset>;
          })}
        </fieldset>
        <button disabled={!dirty || busy}>Lưu bản nháp</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => {
          setDraft(null); setDirty(false); setNotice(""); setError("");
        }}>Đóng trình sửa</button>
      </form>
      {!dirty && saved?.publication_errors.length > 0 && <ul className="form-error">
        {saved.publication_errors.map((issue) => <li key={issue}>{issue}</li>)}
      </ul>}
      {canPublish && <div className="assignment-actions">
        <details>
          <summary>Thử tính điểm từ các mục đạt</summary>
          {draft.questions.map((question, index) => <fieldset key={question.question_id} disabled={busy}>
            <legend>Câu {index + 1}</legend>
            {question.items.map((item) => {
              const key = `${question.question_id}:${item.code}`;
              return <label key={key} className="check-label"><input type="checkbox" checked={met.includes(key)}
                onChange={(e) => {
                  setMet(e.target.checked ? [...met, key] : met.filter((id) => id !== key));
                  setPreview(null);
                }} /> {item.description} · {item.points} điểm</label>;
            })}
          </fieldset>)}
          <button type="button" className="secondary" disabled={busy} onClick={() => void run(async () => {
            setPreview(await request<Preview>(token, `/assignments/${saved.id}/rubric/preview`, {
              expected_revision: saved.revision, met_items: met,
            }));
          })}>Tính thử</button>
          {preview && <p role="status">{preview.total} điểm · {preview.passed === null ? "Cần giáo viên duyệt" : preview.passed ? "Đạt" : "Chưa đạt"}</p>}
        </details>
        <button type="button" disabled={busy || history.length > 0 && saved.revision === history[history.length - 1].draft_revision}
          onClick={publish}>Phát hành barem</button>
      </div>}
      {history.length > 0 && <section className="assignment-actions">
        <h3>Lịch sử barem</h3>
        {history.map((version) => <details key={version.version_no}>
          <summary>Phiên bản {version.version_no} · {formatTime(version.published_at)}</summary>
          <p>Điểm đạt {version.snapshot.pass_score}</p>
          <ol>{version.snapshot.questions.map((question) => <li key={question.question_id}>
            {question.prompt_md}
            <ul>{question.items.map((item) => <li key={item.code}>{item.description} · {item.points} điểm{item.required ? " · Bắt buộc" : ""}</li>)}</ul>
            {question.adjustments?.map((rule, index) => <p key={index}>
              Mục {rule.item_code} {rule.when === "met" ? "đạt" : "chưa đạt"} ·
              {" "}{rule.kind === "cap" ? "Giới hạn" : "Trừ"} {rule.points} điểm
            </p>)}
          </li>)}</ol>
        </details>)}
      </section>}
    </>}
  </section>;
}
