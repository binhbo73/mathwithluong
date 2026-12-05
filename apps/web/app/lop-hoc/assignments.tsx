"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Icon } from "../icons";
import { FileImport, ImportReport } from "./file-import";
import { request, uploadFile } from "./request";
import { AnswerGuide } from "./answer-guide";
import { MathText, PromptText } from "./math-text";
import { SourceView } from "./source-view";
import { Submission } from "./submission";
import { Badge, Drawer, EmptyState, PageHeader, SearchBox, SkeletonRows, Tabs, normalize, useToast } from "./ui";

type Item = { code: string; description: string; points: string; required: boolean };
type Adjustment = { item_code: string; when: "met" | "not_met"; kind: "cap" | "deduct"; points: string };
type Source = { question_id: string; prompt_md: string; max_score: string; rubric?: Item[] };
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
type StudentAssignment = Settings & {
  id: string; class_id: string; version_no: number; questions: Source[];
  /** Có tệp đề gốc (PDF, ảnh hoặc Word đổi sang PDF) để xem đúng như bản in. */
  has_source?: boolean;
};
type Version = { version_no: number; draft_revision: number; published_at: string; snapshot: Draft };
type Preview = { total: string; passed: boolean | null; review_reasons: string[] };
type RubricImport = {
  questions: { number: number; max_score: string | null; items: Item[]; notes: string }[];
  warnings: string[];
};
type Props = {
  token: string; teacher: boolean; classes: { id: string; name: string }[];
  sets: { id: string; title: string; status?: string }[];
  initialOpen?: string | null; startNew?: boolean;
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

const formatTime = (time: string) => new Date(time).toLocaleString("vi-VN", { dateStyle: "medium", timeStyle: "short" });
const sum = (values: string[]) => Math.round(values.reduce((total, value) => total + (Number(value) || 0), 0) * 100) / 100;

/** Câu lấy từ bộ đề mang sẵn barem đã lưu trong bộ đề. */
function fromSource({ rubric, ...source }: Source): Question {
  return { ...source, notes: "", items: (rubric ?? []).map((item) => ({ ...item, points: String(item.points) })) };
}

function status(row: Saved) {
  if (!row.published_version) return <Badge tone="amber">Nháp</Badge>;
  return new Date(row.draft.due_at).getTime() < Date.now()
    ? <Badge>Đã hết hạn · v{row.published_version}</Badge>
    : <Badge tone="green">Đang mở · v{row.published_version}</Badge>;
}

export function Assignments({ token, teacher, classes, sets, initialOpen, startNew }: Props) {
  const { push } = useToast();
  const [rows, setRows] = useState<(Saved | StudentAssignment)[]>([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [classId, setClassId] = useState("");
  const [saved, setSaved] = useState<Saved | null>(null);
  const [history, setHistory] = useState<Version[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [dirty, setDirty] = useState(false);
  const [met, setMet] = useState<string[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [importing, setImporting] = useState(false);
  const [report, setReport] = useState<{ summary: string; warnings: string[] } | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "draft" | "open" | "closed">("all");
  const [working, setWorking] = useState<StudentAssignment | null>(null);
  const [handled, setHandled] = useState(false);
  const [sourceQuery, setSourceQuery] = useState("");
  const [range, setRange] = useState({ from: 1, to: 20 });

  useEffect(() => {
    let active = true;
    request<(Saved | StudentAssignment)[]>(token, "/assignments")
      .then((result) => { if (active) setRows(result); })
      .catch((failure: Error) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Mở sẵn bài theo đường dẫn (?mo=… hoặc ?tao=1) từ trang tổng quan.
  useEffect(() => {
    if (loading || handled || (startNew && teacher && !classes.length)) return;
    setHandled(true);
    if (startNew && teacher && classes.length) loadEditor(null);
    const target = initialOpen && rows.find((row) => row.id === initialOpen);
    if (!target) return;
    if ("draft" in target) openEditor(target);
    else setWorking(target);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, handled, classes.length, startNew, initialOpen, teacher]);

  async function run(operation: () => Promise<void>, success?: string) {
    setBusy(true);
    setError("");
    try {
      await operation();
      if (success) push({ tone: "success", title: success });
    } catch (failure) {
      const message = failure instanceof Error ? failure.message : "Không thể hoàn tất yêu cầu.";
      setError(message);
      push({ tone: "error", title: "Chưa thực hiện được", text: message });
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
    setReport(null);
    setError("");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function closeEditor() {
    if (dirty && !window.confirm("Bài giao có thay đổi chưa lưu. Đóng mà không lưu?")) return;
    setDraft(null);
    setSaved(null);
    setDirty(false);
    setReport(null);
    setError("");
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
          title: settings.title, open_at: settings.open_at, due_at: settings.due_at,
          max_attempts: settings.max_attempts, allow_late: settings.allow_late,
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
    }, "Đã lưu bản nháp");
  }

  function publish() {
    if (!saved) return;
    void run(async () => {
      const path = `/assignments/${saved.id}`;
      const version = await request<Version>(token, `${path}/publish`, { expected_revision: saved.revision });
      updateRow({ ...saved, published_version: version.version_no });
      setHistory(await request<Version[]>(token, `${path}/rubric/versions`));
    }, "Đã phát hành bài giao, học sinh đã thấy bài");
  }

  function deleteAssignment(row: Saved) {
    if (!window.confirm(`Xoá bài giao “${row.draft.title || "Chưa đặt tên"}”? Bài đã có học sinh nộp thì không xoá được.`)) return;
    void run(async () => {
      await request(token, `/assignments/${row.id}`, undefined, "DELETE");
      setRows((current) => current.filter((item) => item.id !== row.id));
      if (saved?.id === row.id) {
        setDraft(null);
        setSaved(null);
        setDirty(false);
      }
    }, "Đã xoá bài giao");
  }

  function importRubric(file: File) {
    if (!draft) return;
    setReport(null);
    setImporting(true);
    void run(async () => {
      const result = await uploadFile<RubricImport>(token, "/imports/rubric", file);
      const warnings = [...result.warnings];
      // Khớp theo số câu trong tệp; nếu số câu không khớp với bài thì khớp theo thứ tự.
      const byNumber = result.questions.every((item) => item.number >= 1 && item.number <= draft.questions.length);
      let applied = 0;
      const questions = draft.questions.map((question, position) => {
        const source = byNumber
          ? result.questions.find((item) => item.number === position + 1)
          : result.questions[position];
        if (!source || !source.items.length) return question;
        applied += 1;
        const total = sum(source.items.map((item) => item.points));
        if (Math.abs(total - Number(question.max_score)) > 0.001) {
          warnings.push(`Câu ${position + 1}: tổng barem ${total} khác điểm tối đa ${question.max_score}.`);
        }
        const codes = new Set(source.items.map((item) => item.code));
        return {
          ...question, items: source.items,
          notes: source.notes || question.notes,
          adjustments: (question.adjustments ?? []).filter((rule) => codes.has(rule.item_code)),
        };
      });
      const extra = result.questions.length - applied;
      if (extra > 0) warnings.push(`${extra} câu trong tệp không khớp với câu nào của bài giao nên được bỏ qua.`);
      if (!applied) throw new Error("Không câu nào trong tệp khớp với các câu của bài giao.");
      edit({ questions });
      setReport({ summary: `Đã nhập barem cho ${applied}/${draft.questions.length} câu từ “${file.name}”`, warnings });
    }).finally(() => setImporting(false));
  }

  const className = (id: string) => classes.find((room) => room.id === id)?.name ?? "—";

  /* ============================================================== Học sinh */
  if (!teacher) {
    const list = (rows as StudentAssignment[]).filter((row) => normalize(row.title).includes(normalize(query)));
    return <>
      <PageHeader title="Bài tập" description="Xem đề, chụp bài làm trên giấy và nộp trước hạn." />
      <div className="toolbar plain"><SearchBox value={query} onChange={setQuery} placeholder="Tìm bài tập…" /></div>
      {loading ? <SkeletonRows /> : !rows.length ? <section className="card"><EmptyState icon="clipboard" title="Chưa có bài tập"
        text="Khi giáo viên giao bài cho lớp của bạn, bài sẽ hiện ở đây." /></section>
        : <div className="assignment-grid">{list.map((row) => {
          const overdue = new Date(row.due_at).getTime() < Date.now();
          return <button type="button" key={row.id} className="assignment-card" onClick={() => setWorking(row)}>
            <span className="assignment-card-top">
              <span className="row-icon"><Icon name="clipboard" width={18} height={18} /></span>
              {overdue ? <Badge>{row.allow_late ? "Quá hạn · vẫn nhận bài" : "Đã hết hạn"}</Badge> : <Badge tone="green">Đang mở</Badge>}
            </span>
            <strong>{row.title}</strong>
            <span className="muted">{className(row.class_id)} · {row.questions.length} câu · {sum(row.questions.map((q) => q.max_score))} điểm</span>
            <span className="assignment-card-foot"><Icon name="calendar" width={14} height={14} />Hạn {formatTime(row.due_at)}</span>
          </button>;
        })}</div>}

      <Drawer open={Boolean(working)} onClose={() => setWorking(null)} size="xl" title={working?.title ?? ""}
        description={working ? `${className(working.class_id)} · Hạn nộp ${formatTime(working.due_at)} · Tối đa ${working.max_attempts} lượt` : undefined}>
        {working && <>
          <SourceView token={token} assignmentId={working.id} hasSource={Boolean(working.has_source)}>
            <ol className="question-list">{working.questions.map((question, index) => <li key={question.question_id}>
              <div className="question-head"><span className="question-no">Câu {index + 1}</span><Badge tone="red">{question.max_score} điểm</Badge></div>
              <p className="question-prompt"><PromptText text={question.prompt_md} /></p>
            </li>)}</ol>
          </SourceView>
          <AnswerGuide questions={working.questions} open />
          <Submission token={token} assignmentId={working.id} dueAt={working.due_at}
            maxAttempts={working.max_attempts} allowLate={working.allow_late} />
        </>}
      </Drawer>
    </>;
  }

  /* ============================================================== Giáo viên: danh sách */
  if (!draft) {
    const teacherRows = rows as Saved[];
    const now = Date.now();
    const counts = {
      all: teacherRows.length,
      draft: teacherRows.filter((row) => !row.published_version).length,
      open: teacherRows.filter((row) => row.published_version && new Date(row.draft.due_at).getTime() >= now).length,
      closed: teacherRows.filter((row) => row.published_version && new Date(row.draft.due_at).getTime() < now).length,
    };
    const list = teacherRows.filter((row) => {
      const due = new Date(row.draft.due_at).getTime() < now;
      const keep = filter === "all" || (filter === "draft" ? !row.published_version
        : filter === "open" ? row.published_version && !due : row.published_version && due);
      return keep && normalize(`${row.draft.title} ${className(row.class_id)}`).includes(normalize(query));
    });
    const create = <button type="button" disabled={loading || busy || !classes.length} onClick={() => loadEditor(null)}>
      <Icon name="plus" />Tạo bài giao
    </button>;
    return <>
      <PageHeader title="Bài giao" description="Giao bộ đề cho lớp, đặt hạn nộp và barem chấm từng bước." actions={create} />
      <Tabs label="Lọc bài giao" value={filter} onChange={(value) => setFilter(value as typeof filter)} items={[
        { id: "all", label: "Tất cả", count: counts.all }, { id: "open", label: "Đang mở", count: counts.open },
        { id: "draft", label: "Nháp", count: counts.draft }, { id: "closed", label: "Đã hết hạn", count: counts.closed },
      ]} />
      <section className="card table-card">
        <div className="toolbar">
          <SearchBox value={query} onChange={setQuery} placeholder="Tìm theo tên bài, lớp…" />
          {busy && <span className="spinner dark" />}
        </div>
        {loading ? <SkeletonRows /> : !rows.length ? <EmptyState icon="clipboard" title="Chưa có bài giao"
          text={classes.length ? "Chọn một bộ đề, đặt hạn nộp và barem để giao cho lớp." : "Hãy tạo lớp trước khi giao bài."}
          action={classes.length ? create : undefined} />
          : !list.length ? <EmptyState icon="search" title="Không có bài giao phù hợp" />
          : <div className="table-wrap"><table aria-label="Bài giao" role="table" className="table table-stacked clickable">
            <thead role="rowgroup"><tr role="row"><th role="columnheader">Tên bài</th><th role="columnheader">Lớp</th><th role="columnheader">Trạng thái</th><th role="columnheader">Hạn nộp</th><th role="columnheader" aria-label="Thao tác" /></tr></thead>
            <tbody role="rowgroup">{list.map((row) => <tr role="row" key={row.id} tabIndex={0} onClick={() => openEditor(row)}
              onKeyDown={(event) => { if (event.target === event.currentTarget && event.key === "Enter") openEditor(row); }}>
              <td role="cell"><span className="cell-title"><span className="row-icon"><Icon name="clipboard" width={18} height={18} /></span>{row.draft.title || "Chưa đặt tên"}</span></td>
              <td role="cell" data-label="Lớp">{className(row.class_id)}</td>
              <td role="cell" data-label="Trạng thái">{status(row)}</td>
              <td role="cell" data-label="Hạn nộp" className="nowrap">{formatTime(row.draft.due_at)}</td>
              <td role="cell" className="cell-end nowrap" onClick={(event) => event.stopPropagation()}>
                <button type="button" className="icon-button subtle" aria-label={`Sửa ${row.draft.title}`} title="Sửa bài giao"
                  onClick={() => openEditor(row)}><Icon name="edit" width={17} height={17} /></button>
                <button type="button" className="icon-button subtle danger" aria-label={`Xoá ${row.draft.title}`} title="Xoá bài giao"
                  disabled={busy} onClick={() => deleteAssignment(row)}><Icon name="trash" width={17} height={17} /></button>
              </td>
            </tr>)}</tbody>
          </table></div>}
      </section>
    </>;
  }

  /* ============================================================== Giáo viên: soạn bài giao */
  const canPublish = saved && !dirty && !saved.publication_errors.length;
  const locked = Boolean(saved?.published_version);
  const totalScore = sum(draft.questions.map((question) => question.max_score));
  const rubricReady = draft.questions.filter((question) =>
    question.items.length && sum(question.items.map((item) => item.points)) === Number(question.max_score)).length;
  const remaining = sources.filter((source) => !draft.questions.some((question) => question.question_id === source.question_id));
  const matching = remaining.filter((source) => normalize(source.prompt_md).includes(normalize(sourceQuery)));
  const room = 100 - draft.questions.length;

  return <form className="form" onSubmit={save}>
    <header className="page-header">
      <div className="page-header-text">
        <button type="button" className="back-link" onClick={closeEditor}><Icon name="chevron-left" width={16} height={16} />Bài giao</button>
        <h1>{saved ? draft.title || "Bài giao" : "Bài giao mới"}</h1>
        <p>{saved ? <>{status(saved)} · {className(saved.class_id)}</> : "Điền thông tin, chọn câu hỏi rồi đặt barem cho từng câu."}</p>
      </div>
      {saved && <div className="page-actions">
        <button type="button" className="secondary danger-text" disabled={busy} onClick={() => deleteAssignment(saved)}>
          <Icon name="trash" />Xoá bài giao</button>
      </div>}

    </header>

    <div className="editor-layout">
      <div className="editor-main">
        <section className="card">
          <header className="card-head"><div><h2>Thông tin bài giao</h2>
            {locked && <p>Bài đã phát hành: sửa tên, giờ mở, hạn nộp, số lượt rồi bấm “Lưu” và “Phát hành bản cập nhật”
              để học sinh thấy thay đổi. Danh sách câu giữ nguyên.</p>}</div></header>
          <fieldset disabled={busy} className="plain-fieldset">
            <div className="field-row">
              <label>Lớp<select required value={classId} disabled={Boolean(saved)} onChange={(e) => { setClassId(e.target.value); setDirty(true); }}>
                {classes.map((room) => <option value={room.id} key={room.id}>{room.name}</option>)}
              </select></label>
              <label>Tên bài<input value={draft.title} maxLength={160} required placeholder="Ví dụ: Kiểm tra 15 phút"
                onChange={(e) => edit({ title: e.target.value })} /></label>
            </div>
            <div className="field-row">
              <label>Giờ mở<input type="datetime-local" required value={draft.open_at} onChange={(e) => edit({ open_at: e.target.value })} /></label>
              <label>Hạn nộp<input type="datetime-local" required value={draft.due_at} onChange={(e) => edit({ due_at: e.target.value })} /></label>
            </div>
            <div className="field-row">
              <label>Số lượt nộp tối đa<input type="number" min={1} max={20} required value={draft.max_attempts}
                onChange={(e) => edit({ max_attempts: e.target.valueAsNumber })} /></label>
              <label className="switch-label"><input type="checkbox" role="switch" checked={draft.allow_late}
                onChange={(e) => edit({ allow_late: e.target.checked })} /><span>Cho phép nộp muộn</span></label>
            </div>
          </fieldset>
        </section>

        <section className="card">
          <header className="card-head"><div><h2>Câu hỏi và barem</h2>
            <p>Mỗi câu cần ít nhất một mục barem, tổng điểm các mục bằng điểm của câu.</p></div></header>
          <fieldset disabled={busy} className="plain-fieldset">
            {!locked && <div className="source-picker">
              <label>Lấy câu từ bộ đề<select defaultValue="" onChange={(e) => {
                const id = e.target.value;
                setSources([]);
                if (id) void run(async () => {
                  const set = await request<{ questions: (Omit<Source, "question_id"> & { id: string })[] }>(token, `/question-sets/${id}`);
                  setSources(set.questions.map(({ id, ...question }) => ({ ...question, question_id: id })));
                  setRange({ from: 1, to: Math.min(20, set.questions.length) });
                  setSourceQuery("");
                });
              }}>
                <option value="">Chọn một bộ đề</option>
                {sets.map((set) => <option value={set.id} key={set.id} disabled={Boolean(set.status && set.status !== "ready")}>
                  {set.title}{set.status === "processing" ? " (đang phân tích…)" : set.status === "failed" ? " (lỗi phân tích)" : ""}
                </option>)}
              </select></label>
              {remaining.length > 0 && <div className="source-list">
                <div className="source-tools">
                  <SearchBox value={sourceQuery} onChange={setSourceQuery} placeholder="Tìm câu trong bộ đề…" />
                  <label>Từ câu<input type="number" min={1} max={sources.length} value={range.from}
                    onChange={(e) => setRange({ ...range, from: Number(e.target.value) })} /></label>
                  <label>đến<input type="number" min={1} max={sources.length} value={range.to}
                    onChange={(e) => setRange({ ...range, to: Number(e.target.value) })} /></label>
                  <button type="button" disabled={room <= 0} onClick={() => {
                    const picked = sources.slice(Math.max(0, range.from - 1), Math.max(0, range.to))
                      .filter((source) => remaining.includes(source)).slice(0, room);
                    edit({ questions: [...draft.questions, ...picked.map(fromSource)] });
                  }}><Icon name="plus" />Thêm các câu này</button>
                </div>
                {matching.slice(0, 60).map((source) => <button type="button" key={source.question_id} className="source-chip"
                  disabled={room <= 0}
                  onClick={() => edit({ questions: [...draft.questions, fromSource(source)] })}>
                  <Icon name="plus" width={14} height={14} /><span><PromptText text={source.prompt_md} /></span><em>{source.max_score}đ</em>
                </button>)}
                <p className="source-more">
                  {matching.length > 60 ? `Đang hiện 60/${matching.length} câu, gõ để tìm hoặc thêm theo khoảng số câu. ` : ""}
                  Mỗi bài giao tối đa 100 câu{room < 100 ? `, còn thêm được ${Math.max(0, room)} câu` : ""}. Barem có sẵn trong bộ đề được điền tự động.
                </p>
              </div>}
            </div>}

            <FileImport title="Nhập barem từ tệp" busy={importing} disabled={busy || !draft.questions.length}
              hint={draft.questions.length
                ? "Word, Excel, PDF, ảnh chụp, CSV, TXT… Mỗi mục cần có số điểm, ví dụ “Tính Δ … 0,5đ”."
                : "Thêm câu từ bộ đề trước, rồi kéo thả tệp barem vào đây."}
              templates={[{ href: "/mau/barem-mau.csv", label: "Bảng (Excel/CSV)" }, { href: "/mau/barem-mau.txt", label: "Văn bản" }]}
              onFile={importRubric} />
            {report && <ImportReport {...report} onClose={() => setReport(null)} />}

            {!draft.questions.length && <EmptyState icon="book" title="Chưa có câu hỏi" text="Chọn bộ đề ở trên để thêm câu vào bài giao." />}
            {draft.questions.map((question, position) => {
              const adjustments = question.adjustments ?? [];
              const itemTotal = sum(question.items.map((item) => item.points));
              const balanced = question.items.length > 0 && itemTotal === Number(question.max_score);
              const update = (changes: Partial<Question>) => edit({ questions: draft.questions.map(
                (item, index) => index === position ? { ...item, ...changes } : item,
              ) });
              return <details className="rubric-question" key={question.question_id} open={!balanced}>
                <summary>
                  <span className="question-no">Câu {position + 1}</span>
                  <span className="rubric-prompt"><PromptText text={question.prompt_md} /></span>
                  <Badge tone={balanced ? "green" : "amber"}>{itemTotal}/{question.max_score} điểm</Badge>
                </summary>
                <div className="rubric-items">
                  {question.items.map((item, index) => {
                    const updateItem = (changes: Partial<Item>) => update({ items: question.items.map(
                      (value, itemIndex) => itemIndex === index ? { ...value, ...changes } : value,
                    ) });
                    return <div className="rubric-item" key={index}>
                      <input aria-label={`Mã mục ${index + 1}`} className="mono" required maxLength={32} value={item.code}
                        placeholder="Mã" onChange={(e) => updateItem({ code: e.target.value })} />
                      <input aria-label={`Tiêu chí mục ${index + 1}`} required maxLength={2000} value={item.description}
                        placeholder="Tiêu chí, ví dụ: Tính đúng Δ" onChange={(e) => updateItem({ description: e.target.value })} />
                      <input aria-label={`Điểm mục ${index + 1}`} type="number" min="0" max={question.max_score} step="0.01" required
                        value={item.points} onChange={(e) => updateItem({ points: e.target.value })} />
                      <label className="check-label compact" title="Bắt buộc để đạt"><input type="checkbox" checked={item.required}
                        onChange={(e) => updateItem({ required: e.target.checked })} />Bắt buộc</label>
                      <button type="button" className="icon-button subtle danger" aria-label={`Bỏ mục ${index + 1}`}
                        onClick={() => update({ items: question.items.filter((_, i) => i !== index) })}><Icon name="close" width={16} height={16} /></button>
                    </div>;
                  })}
                  <button type="button" className="add-row small" disabled={question.items.length >= 100} onClick={() => update({
                    items: [...question.items, { code: `B${question.items.length + 1}`, description: "", points: "0", required: false }],
                  })}><Icon name="plus" width={16} height={16} />Thêm mục barem</button>
                </div>
                <label>Ghi chú chấm cho giáo viên<textarea rows={2} maxLength={4000} value={question.notes}
                  onChange={(e) => update({ notes: e.target.value })} /></label>
                <details className="nested">
                  <summary>Quy tắc trừ hoặc giới hạn điểm ({adjustments.length})</summary>
                  {adjustments.map((rule, index) => {
                    const updateRule = (changes: Partial<Adjustment>) => update({ adjustments: adjustments.map(
                      (item, ruleIndex) => ruleIndex === index ? { ...item, ...changes } : item,
                    ) });
                    return <div className="rule-row" key={index}>
                      <select aria-label="Mục điều kiện" required value={rule.item_code} onChange={(e) => updateRule({ item_code: e.target.value })}>
                        <option value="">Chọn mục</option>
                        {question.items.filter((item) => item.code).map((item, i) =>
                          <option key={i} value={item.code}>{item.code} · {item.description}</option>)}
                      </select>
                      <select aria-label="Áp dụng khi" value={rule.when} onChange={(e) => updateRule({ when: e.target.value as Adjustment["when"] })}>
                        <option value="met">khi đạt</option><option value="not_met">khi chưa đạt</option>
                      </select>
                      <select aria-label="Cách tính" value={rule.kind} onChange={(e) => updateRule({ kind: e.target.value as Adjustment["kind"] })}>
                        <option value="cap">giới hạn điểm câu</option><option value="deduct">trừ điểm câu</option>
                      </select>
                      <input aria-label="Số điểm" type="number" min="0" step="0.01" max={question.max_score} required
                        value={rule.points} onChange={(e) => updateRule({ points: e.target.value })} />
                      <button type="button" className="icon-button subtle danger" aria-label={`Bỏ quy tắc ${index + 1}`}
                        onClick={() => update({ adjustments: adjustments.filter((_, i) => i !== index) })}><Icon name="close" width={16} height={16} /></button>
                    </div>;
                  })}
                  <button type="button" className="add-row small" disabled={!question.items.length || adjustments.length >= 30}
                    onClick={() => update({ adjustments: [...adjustments, { item_code: "", when: "not_met", kind: "cap", points: "0" }] })}>
                    <Icon name="plus" width={16} height={16} />Thêm quy tắc</button>
                </details>
                {!locked && <button type="button" className="text-button danger" onClick={() => edit({
                  questions: draft.questions.filter((_, i) => i !== position),
                })}>Bỏ câu {position + 1} khỏi bài giao</button>}
              </details>;
            })}
          </fieldset>
        </section>

        {history.length > 0 && <section className="card">
          <header className="card-head"><div><h2>Lịch sử barem</h2></div></header>
          {history.map((version) => <details key={version.version_no}>
            <summary>Phiên bản {version.version_no} · {formatTime(version.published_at)}</summary>
            <p>Điểm đạt {version.snapshot.pass_score}</p>
            <ol>{version.snapshot.questions.map((question) => <li key={question.question_id}>
              <PromptText text={question.prompt_md} />
              <ul>{question.items.map((item) => <li key={item.code}><MathText text={item.description} /> · {item.points} điểm{item.required ? " · Bắt buộc" : ""}</li>)}</ul>
            </li>)}</ol>
          </details>)}
        </section>}
      </div>

      <aside className="editor-aside">
        <section className="card summary-card">
          <h2>Tóm tắt</h2>
          <dl>
            <div><dt>Số câu</dt><dd>{draft.questions.length}</dd></div>
            <div><dt>Tổng điểm</dt><dd>{totalScore}</dd></div>
            <div><dt>Barem hợp lệ</dt><dd>{rubricReady}/{draft.questions.length}</dd></div>
          </dl>
          <label>Điểm đạt<input type="number" step="0.01" min="0" max="999999.99" required value={draft.pass_score}
            disabled={busy} onChange={(e) => edit({ pass_score: e.target.value })} /></label>
          <button className="block" disabled={!dirty || busy} data-loading={busy || undefined}>Lưu bản nháp</button>
          {canPublish && <button type="button" className="block success"
            disabled={busy || history.length > 0 && saved.revision === history[history.length - 1].draft_revision}
            onClick={publish}><Icon name="sparkle" />{locked ? "Phát hành bản cập nhật" : "Phát hành cho học sinh"}</button>}
          {dirty && <p className="hint">Có thay đổi chưa lưu.</p>}
          {!dirty && saved && saved.publication_errors.length > 0 && <ul className="form-error">
            {saved.publication_errors.map((issue) => <li key={issue}>{issue}</li>)}
          </ul>}
          {error && <p className="form-error" role="alert">{error}</p>}
        </section>

        {canPublish && <section className="card">
          <details className="nested">
            <summary>Thử tính điểm</summary>
            {draft.questions.map((question, index) => <fieldset key={question.question_id} disabled={busy} className="plain-fieldset">
              <legend className="mini-legend">Câu {index + 1}</legend>
              {question.items.map((item) => {
                const key = `${question.question_id}:${item.code}`;
                return <label key={key} className="check-label"><input type="checkbox" checked={met.includes(key)}
                  onChange={(e) => {
                    setMet(e.target.checked ? [...met, key] : met.filter((id) => id !== key));
                    setPreview(null);
                  }} /> {item.description} · {item.points}đ</label>;
              })}
            </fieldset>)}
            <button type="button" className="secondary block" disabled={busy} onClick={() => void run(async () => {
              setPreview(await request<Preview>(token, `/assignments/${saved.id}/rubric/preview`, {
                expected_revision: saved.revision, met_items: met,
              }));
            })}>Tính thử</button>
            {preview && <p className="preview-result">{preview.total} điểm · {preview.passed === null ? "Cần giáo viên duyệt" : preview.passed ? "Đạt" : "Chưa đạt"}</p>}
          </details>
        </section>}
      </aside>
    </div>
  </form>;
}
