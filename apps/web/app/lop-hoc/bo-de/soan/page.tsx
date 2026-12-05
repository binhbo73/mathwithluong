"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { Icon } from "../../../icons";
import { useData, type Question, type RubricItem, type Topic } from "../../data";
import { FileImport } from "../../file-import";
import { MathText, splitMath } from "../../math-text";
import { HttpError, request, uploadFile } from "../../request";
import { useSession } from "../../session";
import { SourcePreview } from "../../source-preview";
import { Badge, EmptyState, PageHeader, Pager, SearchBox, Tabs, normalize, useToast } from "../../ui";

/** Câu đang soạn; ``number`` là số câu trong tệp gốc (để cuộn tệp gốc tới đúng câu), null nếu thêm tay. */
type Draft = Question & { key: number; rubric: RubricItem[]; number: number | null };
type Block = { number: number | null; text: string };
type ParsedRubric = { number: number; max_score: string | null; items: RubricItem[]; notes: string };
type Prepared = {
  title: string; description: string; blocks: Block[]; answers: Block[];
  parsed: ((Question & { number: number })[] | ParsedRubric[]) | null; warnings: string[]; ai: boolean;
};
type Part = { number: number | null; question: string; rubric: string };
type Found = Question & { number: number; rubric: RubricItem[] };
type Extracted = { questions: Found[]; warnings: string[]; generated_rubrics: number; engine: "ai" | "rules" };
type Progress = { stage: string; done: number; total: number; found: number; waiting?: number };
type Report = { summary: string; warnings: string[]; engine: "ai" | "rules"; generated: number };
type Filter = "all" | "check";
type View = "paper" | "questions" | "rubric";

const PAGE_SIZE = 50;
// Nhóm nhỏ để mỗi lượt AI trả lời trong khoảng 10–30 giây.
const CHUNK_PARTS = 10;
const CHUNK_CHARS = 12000;
const PARALLEL = 2;

let counter = 0;
const keyed = (question: Question & { number?: number | null }): Draft =>
  ({ ...question, rubric: question.rubric ?? [], number: question.number || null, key: ++counter });
const blank = (): Draft => keyed({ topic_id: null, prompt_md: "", answer_key: "", max_score: "1", rubric: [] });
const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));
const round = (value: number) => Math.round(value * 100) / 100;
const rubricTotal = (items: RubricItem[]) => round(items.reduce((sum, item) => sum + (Number(item.points) || 0), 0));
const balanced = (question: Draft) => question.rubric.length > 0 && rubricTotal(question.rubric) === round(Number(question.max_score));
const defaultRubric = (answer: string, score: string): RubricItem[] => [{
  code: "B1", description: answer ? `Ra đúng kết quả: ${answer}`.slice(0, 2000) : "Lời giải đúng và đầy đủ",
  points: score, required: true,
}];

/** Ghép khối barem/đáp án với khối đề: theo số câu khi số không trùng nhau, nếu không thì theo thứ tự. */
function pairing(questions: Block[], extra: Block[]): (index: number) => string {
  if (!extra.length || extra.every((block) => block.number === null)) return () => "";
  const unique = (blocks: Block[]) => blocks.every((block) => block.number !== null)
    && new Set(blocks.map((block) => block.number)).size === blocks.length;
  if (unique(questions) && unique(extra)) {
    const byNumber = new Map(extra.map((block) => [block.number, block.text]));
    return (index) => byNumber.get(questions[index].number) ?? "";
  }
  return (index) => extra[index]?.text ?? "";
}

function chunk(parts: Part[]): Part[][] {
  const chunks: Part[][] = [];
  let current: Part[] = [];
  let size = 0;
  for (const part of parts) {
    const length = part.question.length + part.rubric.length;
    if (current.length && (current.length >= CHUNK_PARTS || size + length > CHUNK_CHARS)) {
      chunks.push(current);
      current = [];
      size = 0;
    }
    current.push({ ...part, question: part.question.slice(0, 20000), rubric: part.rubric.slice(0, 20000) });
    size += length;
  }
  if (current.length) chunks.push(current);
  return chunks;
}

export default function CreateQuestionSet() {
  const { token } = useSession();
  const { topics, reloadSets } = useData();
  const { push } = useToast();
  const router = useRouter();
  const tokenRef = useRef(token);
  const stop = useRef(false);
  tokenRef.current = token;

  const [ai, setAi] = useState<{ enabled: boolean; model: string | null } | null>(null);
  const [questionFile, setQuestionFile] = useState<File | null>(null);
  const [rubricFile, setRubricFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [questions, setQuestions] = useState<Draft[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [adding, setAdding] = useState<Draft | null>(null);
  const [focused, setFocused] = useState<number | null>(null);
  const [view, setView] = useState<View>("paper");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    request<{ enabled: boolean; model: string | null }>(token, "/imports/ai").then(setAi).catch(() => setAi(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => { if (!rubricFile) setView((current) => current === "rubric" ? "paper" : current); }, [rubricFile]);
  useEffect(() => { if (!questionFile) setView((current) => current === "questions" ? "paper" : current); }, [questionFile]);

  /** Gửi lại khi AI/OCR tạm bận: 429 (hết lượt trong phút), 5xx hoặc mất kết nối. */
  async function retrying<T>(send: () => Promise<T>): Promise<T> {
    for (let attempt = 0; ; attempt++) {
      try {
        return await send();
      } catch (failure) {
        // 429: hết lượt miễn phí trong phút; 500/502/503/504 hoặc mất kết nối: lỗi tạm thời.
        const status = failure instanceof HttpError ? failure.status : 0;
        const temporary = status === 429 || status >= 500 || !(failure instanceof HttpError);
        if (!temporary || attempt >= 6 || stop.current) throw failure;
        const wait = failure instanceof HttpError && failure.retryAfter ? failure.retryAfter : 10 * (attempt + 1);
        setProgress((current) => current && { ...current, waiting: wait });
        await sleep(wait * 1000);
        setProgress((current) => current && { ...current, waiting: undefined });
      }
    }
  }

  function extractChunk(parts: Part[], shared: string): Promise<Extracted> {
    return retrying(() => request<Extracted>(tokenRef.current, "/imports/extract", { parts, shared_rubric: shared }));
  }

  async function analyse() {
    if (!questionFile) return;
    if (questions.length && !window.confirm(`Thay ${questions.length} câu hiện có bằng kết quả đọc mới?`)) return;
    stop.current = false;
    setError("");
    setReport(null);
    setProgress({ stage: "Đang đọc tệp đề…", done: 0, total: 0, found: 0 });
    try {
      const prepared = await retrying(() => uploadFile<Prepared>(tokenRef.current, "/imports/prepare?kind=questions", questionFile));
      let rubric: Prepared | null = null;
      if (rubricFile) {
        setProgress((current) => current && { ...current, stage: "Đang đọc tệp barem…" });
        rubric = await retrying(() => uploadFile<Prepared>(tokenRef.current, "/imports/prepare?kind=rubric", rubricFile));
      }
      setTitle((current) => current || prepared.title);
      setDescription((current) => current || prepared.description);
      const warnings = [...prepared.warnings, ...(rubric?.warnings ?? [])];
      const rubricTable = new Map((rubric?.parsed as ParsedRubric[] | null ?? []).map((item) => [item.number, item]));
      const rubricBlocks = rubric && !rubric.parsed ? rubric.blocks : [];
      const structured = prepared.parsed as (Question & { number: number })[] | null;
      const blocks: Block[] = structured
        ? structured.map((item) => ({
          number: item.number,
          text: `Câu ${item.number} (${item.max_score} điểm). ${item.prompt_md}${item.answer_key ? `\nĐáp án: ${item.answer_key}` : ""}`,
        }))
        : prepared.blocks;

      // Barem hoặc đề không đánh số câu: gửi cả barem làm “barem chung”, AI tự khớp theo nội dung từng câu.
      const loose = (list: Block[]) => list.length > 0 && list.some((block) => block.number === null);
      const rubricText = rubricBlocks.map((block) => block.text).join("\n\n");
      let shared = "";
      if (rubricBlocks.length && (loose(rubricBlocks) || loose(blocks))) {
        if (prepared.ai && rubricText.length <= 30000) shared = rubricText;
        else warnings.push(prepared.ai
          ? "Tệp barem quá dài và không đánh số “Câu 1, Câu 2…” nên chưa ghép được với từng câu."
          : "Tệp barem không đánh số “Câu 1, Câu 2…”: cần bật AI để tự ghép barem với từng câu.");
      }

      let engine: Report["engine"] = prepared.ai ? "ai" : "rules";
      let generated = 0;
      let found: Found[];
      if (structured && !rubricBlocks.length && !prepared.answers.length) {
        found = structured.map((item) => ({ ...item, rubric: [] }));
      } else {
        const fromRubric = shared ? () => "" : pairing(blocks, rubricBlocks);
        const fromAnswers = pairing(blocks, prepared.answers);
        const chunks = chunk(blocks.map((block, index) => ({
          number: block.number, question: block.text,
          rubric: [fromRubric(index), fromAnswers(index)].filter(Boolean).join("\n\n"),
        })));
        const output: Found[][] = new Array(chunks.length);
        let next = 0;
        let done = 0;
        let count = 0;
        setProgress({ stage: prepared.ai ? "AI đang đọc đề và barem" : "Đang tách câu theo mẫu", done: 0, total: chunks.length, found: 0 });
        const worker = async () => {
          while (next < chunks.length) {
            if (stop.current) throw new Error("Đã dừng đọc tệp.");
            const index = next++;
            const result = await extractChunk(chunks[index], shared);
            output[index] = result.questions;
            warnings.push(...result.warnings);
            generated += result.generated_rubrics;
            engine = result.engine;
            done += 1;
            count += result.questions.length;
            setProgress((current) => current && { ...current, done, found: count });
          }
        };
        await Promise.all(Array.from({ length: Math.min(PARALLEL, chunks.length) }, worker));
        found = output.flat();
      }

      const drafts = found.map((item) => {
        const table = rubricTable.get(item.number);
        if (table?.items.length) {
          return keyed({ ...item, rubric: table.items, max_score: table.max_score ?? String(rubricTotal(table.items)) });
        }
        if (!item.rubric.length) {
          generated += 1;
          return keyed({ ...item, rubric: defaultRubric(item.answer_key, item.max_score) });
        }
        return keyed(item);
      });
      if (!drafts.length) throw new Error("Không tìm thấy câu hỏi nào trong tệp.");
      if (drafts.length > 2000) warnings.push(`Bộ đề tối đa 2000 câu, đã bỏ ${drafts.length - 2000} câu cuối.`);
      setQuestions(drafts.slice(0, 2000));
      setEditing(null);
      setAdding(null);
      setFocused(null);
      setPage(0);
      setFilter("all");
      if (generated) warnings.unshift(`${generated} câu chưa có barem chi tiết: đã tạo 1 mục “ra đúng kết quả” bằng toàn bộ điểm.`);
      setReport({ summary: `Đã đọc ${Math.min(drafts.length, 2000)} câu`, warnings, engine, generated });
      push({ tone: "success", title: "Đã đọc xong tệp", text: `${Math.min(drafts.length, 2000)} câu, kiểm tra lại rồi bấm Lưu.` });
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setProgress(null);
    }
  }

  function saveQuestion(question: Draft) {
    setQuestions((items) => items.some((item) => item.key === question.key)
      ? items.map((item) => item.key === question.key ? question : item)
      : [...items, question]);
    setEditing(null);
    setAdding(null);
    setFocused(question.key);
  }

  function removeQuestion(question: Draft, index: number) {
    if (!window.confirm(`Xoá câu ${index + 1} khỏi bộ đề?`)) return;
    setQuestions((items) => items.filter((item) => item.key !== question.key));
    if (editing === question.key) setEditing(null);
  }

  function startAdding() {
    setEditing(null);
    setAdding(blank());
    setFilter("all");
    setQuery("");
    // Ô soạn câu mới nằm cuối trang cuối hiện có (kể cả khi trang đó đã đủ PAGE_SIZE câu).
    setPage(Math.max(0, Math.ceil(questions.length / PAGE_SIZE) - 1));
  }

  function save() {
    setError("");
    if (!title.trim()) { setError("Hãy đặt tên bộ đề."); window.scrollTo({ top: 0, behavior: "smooth" }); return; }
    const empty = questions.findIndex((question) => !question.prompt_md.trim());
    if (empty >= 0) { setError(`Câu ${empty + 1} chưa có đề bài.`); return; }
    if (editing !== null || adding) { setError("Còn một câu đang sửa: bấm “Lưu câu” hoặc “Huỷ” trước khi lưu bộ đề."); return; }
    setBusy(true);
    request<{ id: string }>(token, "/question-sets", {
      title, description,
      questions: questions.map(({ key: _key, number: _number, rubric, ...question }) => ({
        ...question, rubric: rubric.filter((item) => item.description.trim()),
      })),
    })
      .then(async () => {
        await reloadSets();
        push({ tone: "success", title: "Đã lưu bộ đề", text: `${title} · ${questions.length} câu` });
        router.push("/lop-hoc/bo-de");
      })
      .catch((failure: Error) => { setError(failure.message); window.scrollTo({ top: 0, behavior: "smooth" }); })
      .finally(() => setBusy(false));
  }

  const total = round(questions.reduce((sum, question) => sum + (Number(question.max_score) || 0), 0));
  const ready = questions.filter(balanced).length;
  const needCheck = questions.length - ready;
  const visible = questions
    .map((question, index) => ({ question, index }))
    .filter(({ question }) => (filter === "all" || !balanced(question))
      && (!query || normalize(`${question.prompt_md} ${question.answer_key} ${question.rubric.map((item) => item.description).join(" ")}`)
        .includes(normalize(query))));
  const pages = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const shown = visible.slice(page * PAGE_SIZE, page * PAGE_SIZE + PAGE_SIZE);
  const reading = progress !== null;
  const percent = progress?.total ? Math.round((progress.done / progress.total) * 100) : 0;
  const sourceFile = view === "rubric" ? rubricFile : view === "questions" ? questionFile : null;
  const focusNumber = questions.find((question) => question.key === focused)?.number ?? null;
  const viewTabs: { id: View; label: string; count?: number }[] = [{ id: "paper", label: "Bộ đề", count: questions.length }];
  if (questionFile) viewTabs.push({ id: "questions", label: "Tệp đề gốc" });
  if (rubricFile) viewTabs.push({ id: "rubric", label: "Tệp barem gốc" });

  return <div className="form create-set">
    <PageHeader title="Soạn bộ đề chi tiết" back={{ href: "/lop-hoc/bo-de", label: "Bộ đề" }}
      description="Soạn tay từng câu, hoặc đọc tệp rồi xem và sửa từng câu ngay trên tờ đề trước khi lưu. Muốn nhanh, dùng “Tạo bộ đề” để hệ thống phân tích ngầm." />
    {error && <p className="form-error" role="alert">{error}</p>}

    <div className="create-top">
      <section className="card">
        <header className="card-head">
          <div><h2>1. Tải tệp lên</h2><p>Word, PDF, Excel, ảnh chụp, PowerPoint, TXT… Mỗi tệp tối đa 10 MB.</p></div>
          {ai && (ai.enabled
            ? <Badge tone="green"><Icon name="sparkle" width={14} height={14} />AI đang bật</Badge>
            : <Badge tone="amber">Chưa bật AI</Badge>)}
        </header>
        {ai && !ai.enabled && <p className="hint-box"><Icon name="info" width={18} height={18} />
          <span>Chưa bật AI nên chỉ tách được tệp đánh số <b>Câu 1, Câu 2…</b> và barem có điểm từng bước (ví dụ “… 0,5đ”).
            Bật AI Gemini miễn phí để đọc mọi kiểu trình bày, kể cả PDF scan.</span></p>}
        <div className="import-pair">
          <FileImport title="Tệp đề bài" hint="Bắt buộc · có thể kèm đáp án ở cuối tệp" disabled={reading || busy}
            busy={reading && !progress?.total} onFile={(file) => { setQuestionFile(file); }}
            templates={[{ href: "/mau/bo-de-mau.txt", label: "Mẫu văn bản" }, { href: "/mau/bo-de-mau.csv", label: "Mẫu Excel" }]} />
          <FileImport title="Tệp barem / đáp án" hint="Nên có · điểm từng bước để chấm tự động" disabled={reading || busy}
            onFile={setRubricFile}
            templates={[{ href: "/mau/barem-mau.txt", label: "Mẫu văn bản" }, { href: "/mau/barem-mau.csv", label: "Mẫu Excel" }]} />
        </div>
        {reading ? <div className="progress-panel" role="status" aria-live="polite">
          <div className="progress-head">
            <strong><span className="spinner dark" />{progress.stage}</strong>
            <button type="button" className="secondary small" onClick={() => { stop.current = true; }}>Dừng</button>
          </div>
          <div className="progress-track" aria-hidden="true"><span style={{ width: `${progress.total ? percent : 8}%` }} /></div>
          <p className="muted">
            {progress.total ? `Phần ${progress.done}/${progress.total} · đã tách ${progress.found} câu` : "Đang chuẩn bị…"}
            {progress.waiting ? ` · AI miễn phí giới hạn số lượt mỗi phút, tự chạy tiếp sau ${progress.waiting} giây` : ""}
          </p>
        </div> : <div className="import-actions">
          <button type="button" disabled={!questionFile || busy} onClick={() => void analyse()}>
            <Icon name="sparkle" />{questionFile ? (rubricFile ? "Đọc đề và barem" : "Đọc đề (chưa có barem)") : "Chọn tệp đề để bắt đầu"}
          </button>
          <button type="button" className="secondary" disabled={busy} onClick={startAdding}>
            <Icon name="plus" />Thêm câu thủ công</button>
        </div>}
        {report && <div className="import-report" role="status">
          <div className="import-report-head">
            <Icon name="check" /><strong>{report.summary}</strong>
            <Badge tone={report.engine === "ai" ? "green" : "neutral"}>{report.engine === "ai" ? "Đọc bằng AI" : "Đọc theo mẫu"}</Badge>
            <button type="button" className="icon-button" aria-label="Đóng" onClick={() => setReport(null)}><Icon name="close" width={16} height={16} /></button>
          </div>
          {report.warnings.length > 0 && <details>
            <summary>{report.warnings.length} lưu ý cần xem</summary>
            <ul>{report.warnings.slice(0, 200).map((warning, index) => <li key={index}>{warning}</li>)}</ul>
          </details>}
        </div>}
      </section>

      <section className="card">
        <header className="card-head"><div><h2>2. Thông tin bộ đề</h2></div></header>
        <label>Tên bộ đề<input value={title} maxLength={160} placeholder="Ví dụ: Ngân hàng đề ôn thi vào 10"
          onChange={(event) => setTitle(event.target.value)} /></label>
        <label>Mô tả <span className="optional">không bắt buộc</span><textarea value={description} maxLength={4000} rows={3}
          onChange={(event) => setDescription(event.target.value)} /></label>
      </section>
    </div>

    <section className="card preview-card">
      <header className="card-head padded">
        <div><h2>3. Xem trước bộ đề</h2>
          <p>{questionFile ? "Chuyển tab để đối chiếu bộ đề hệ thống đọc được với tệp gốc. Bấm “Xem gốc” ở một câu để mở tệp đề đúng chỗ câu đó; bấm “Sửa” để sửa ngay tại chỗ."
            : "Bộ đề hiện đúng như học sinh và giáo viên sẽ thấy, kể cả công thức. Bấm “Sửa” ở mỗi câu để sửa ngay tại chỗ."}</p></div>
      </header>
      {viewTabs.length > 1 && <div className="preview-tabs">
        <Tabs label="Nội dung đang xem" value={view} onChange={(value) => setView(value as View)} items={viewTabs} />
      </div>}

      {sourceFile ? <div className="preview-body">
        <SourcePreview key={view} file={sourceFile} token={token} focus={view === "questions" ? focusNumber : null} />
      </div> : <>
      <div className="toolbar">
        <SearchBox value={query} onChange={(value) => { setQuery(value); setPage(0); }} placeholder="Tìm trong đề bài, đáp án, barem…" />
        <Tabs label="Lọc câu hỏi" value={filter} onChange={(value) => { setFilter(value as Filter); setPage(0); }}
          items={[{ id: "all", label: "Tất cả", count: questions.length }, { id: "check", label: "Cần xem barem", count: needCheck }]} />
      </div>

      <div className="preview-body">
        <div className="sheet" aria-label="Bộ đề">
          <header className="sheet-title">
            <h3>{title.trim() || "Bộ đề chưa đặt tên"}</h3>
            {description.trim() && <p><MathText text={description} /></p>}
            <span className="sheet-meta">{questions.length} câu · {total} điểm{needCheck > 0 ? ` · ${needCheck} câu cần xem barem` : ""}</span>
          </header>
          {!questions.length && !adding ? <EmptyState icon="file" title="Chưa có câu hỏi"
            text={questionFile ? "Bấm “Đọc đề” ở bước 1, bộ đề sẽ hiện tại đây." : "Tải tệp đề ở bước 1 hoặc thêm câu thủ công."} />
            : !visible.length && !adding ? <EmptyState icon="check" title={filter === "check" ? "Mọi câu đều có barem khớp điểm" : "Không tìm thấy câu phù hợp"} />
            : <ol className="sheet-list">
              {shown.map(({ question, index }) => editing === question.key
                ? <li key={question.key}><QuestionForm question={question} index={index} topics={topics}
                  onCancel={() => setEditing(null)} onSave={saveQuestion} /></li>
                : <li key={question.key}><PaperQuestion question={question} index={index} topics={topics}
                  focused={focused === question.key} onFocus={() => setFocused(question.key)}
                  onSource={questionFile && question.number !== null ? () => { setFocused(question.key); setView("questions"); } : undefined}
                  onEdit={() => { setAdding(null); setEditing(question.key); setFocused(question.key); }}
                  onRemove={() => removeQuestion(question, index)} /></li>)}
              {adding && page === pages - 1 && <li><QuestionForm question={adding} index={questions.length} topics={topics} isNew
                onCancel={() => setAdding(null)} onSave={saveQuestion} /></li>}
            </ol>}
          {questions.length > 0 && !adding && <button type="button" className="add-row" onClick={startAdding}>
            <Icon name="plus" width={16} height={16} />Thêm câu</button>}
          <Pager page={page} pages={pages} total={visible.length} onChange={setPage} />
        </div>
      </div>
      </>}
    </section>

    <div className="save-bar" role="region" aria-label="Lưu bộ đề">
      <dl>
        <div><dt>Số câu</dt><dd>{questions.length}</dd></div>
        <div><dt>Tổng điểm</dt><dd>{total}</dd></div>
        <div><dt>Barem khớp điểm</dt><dd data-warn={needCheck > 0 || undefined}>{ready}/{questions.length}</dd></div>
      </dl>
      {needCheck > 0 && <span className="save-note">{needCheck} câu cần xem lại barem, vẫn lưu được.</span>}
      <div className="save-actions">
        <button type="button" className="secondary" onClick={() => router.push("/lop-hoc/bo-de")}>Huỷ</button>
        <button type="button" disabled={busy || reading || !questions.length} data-loading={busy || undefined}
          onClick={save}>Lưu bộ đề</button>
      </div>
    </div>
  </div>;
}

function topicName(topics: Topic[], id: string | null) {
  const topic = topics.find((item) => item.id === id);
  return topic ? `Khối ${topic.grade_level} · ${topic.name}` : null;
}

function RubricStatus({ question }: { question: Draft }) {
  const sum = rubricTotal(question.rubric);
  if (!question.rubric.length) return <Badge tone="red">Chưa có barem</Badge>;
  if (balanced(question)) return <Badge tone="green">Barem {question.rubric.length} mục</Badge>;
  return <Badge tone="amber">Barem lệch {sum}/{question.max_score}</Badge>;
}

/** Một câu trên tờ đề: đề bài, đáp án và barem đúng như khi lưu. */
function PaperQuestion({ question, index, topics, focused, onFocus, onSource, onEdit, onRemove }: {
  question: Draft; index: number; topics: Topic[]; focused: boolean;
  onFocus: () => void; onSource?: () => void; onEdit: () => void; onRemove: () => void;
}) {
  const topic = topicName(topics, question.topic_id);
  const stopping = (action: () => void) => (event: MouseEvent) => { event.stopPropagation(); action(); };
  return <article className="sheet-question" data-focused={focused || undefined} data-check={!balanced(question) || undefined}
    onClick={onFocus} onDoubleClick={onEdit}>
    <header className="sheet-question-head">
      <strong className="sheet-number">Câu {index + 1}</strong>
      <span className="sheet-score">{question.max_score} điểm</span>
      {question.number !== null && question.number !== index + 1 && <span className="sheet-origin">câu {question.number} trong tệp</span>}
      {topic && <span className="sheet-topic">{topic}</span>}
      <RubricStatus question={question} />
      <span className="sheet-actions">
        {onSource && <button type="button" className="secondary small" onClick={stopping(onSource)}>Xem gốc</button>}
        <button type="button" className="secondary small" onClick={stopping(onEdit)}>Sửa</button>
        <button type="button" className="icon-button subtle danger" aria-label={`Xoá câu ${index + 1}`} onClick={stopping(onRemove)}>
          <Icon name="close" width={16} height={16} /></button>
      </span>
    </header>
    <div className="sheet-prompt"><MathText text={question.prompt_md} /></div>
    {question.answer_key && <p className="sheet-answer"><b>Đáp án:</b> <MathText text={question.answer_key} /></p>}
    {question.rubric.length > 0 && <ol className="sheet-rubric" aria-label={`Barem câu ${index + 1}`}>
      {question.rubric.map((item, itemIndex) => <li key={itemIndex}>
        <span className="sheet-code">{item.code}</span>
        <span className="sheet-criterion"><MathText text={item.description} /></span>
        <span className="sheet-points">{item.points} đ</span>
        {item.required && <span className="sheet-required">bắt buộc</span>}
      </li>)}
    </ol>}
  </article>;
}

/** Sửa một câu ngay trên tờ đề, có xem trước công thức khi gõ. */
function QuestionForm({ question, index, topics, isNew, onCancel, onSave }: {
  question: Draft; index: number; topics: Topic[]; isNew?: boolean;
  onCancel: () => void; onSave: (question: Draft) => void;
}) {
  const [draft, setDraft] = useState<Draft>(question);
  const first = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { first.current?.focus({ preventScroll: false }); }, []);
  const edit = (changes: Partial<Draft>) => setDraft((current) => ({ ...current, ...changes }));
  const updateItem = (itemIndex: number, changes: Partial<RubricItem>) =>
    setDraft((current) => ({ ...current, rubric: current.rubric.map((item, position) => position === itemIndex ? { ...item, ...changes } : item) }));
  const nextCode = () => {
    const used = new Set(draft.rubric.map((item) => item.code.toLowerCase()));
    let position = draft.rubric.length + 1;
    while (used.has(`b${position}`)) position += 1;
    return `B${position}`;
  };
  const sum = rubricTotal(draft.rubric);
  const ok = balanced(draft);
  const hasMath = useMemo(() => [draft.prompt_md, draft.answer_key, ...draft.rubric.map((item) => item.description)]
    .some((text) => splitMath(text).some((piece) => piece.math)), [draft]);
  const codes = draft.rubric.map((item) => item.code.trim().toLowerCase());
  const duplicate = codes.some((code, position) => code && codes.indexOf(code) !== position);
  const missingCode = draft.rubric.some((item) => !item.code.trim());

  return <article className="sheet-question editing" aria-label={isNew ? "Thêm câu" : `Sửa câu ${index + 1}`}>
    <header className="sheet-question-head">
      <strong className="sheet-number">{isNew ? "Câu mới" : `Sửa câu ${index + 1}`}</strong>
      <Badge tone={ok ? "green" : draft.rubric.length ? "amber" : "red"}>Barem {sum}/{draft.max_score || 0} điểm</Badge>
    </header>
    <div className="form">
      <label>Đề bài <span className="optional">viết công thức bằng LaTeX trong $…$, ví dụ $x^2 - 5x + 6 = 0$</span>
        <textarea ref={first} value={draft.prompt_md} maxLength={12000} rows={5} required
          onChange={(event) => edit({ prompt_md: event.target.value })} /></label>
      <label>Đáp án <span className="optional">giáo viên xem khi chấm</span><textarea value={draft.answer_key} maxLength={12000} rows={2}
        onChange={(event) => edit({ answer_key: event.target.value })} /></label>
      <div className="field-row">
        <label>Điểm tối đa<input type="number" min="0.01" max="9999.99" step="0.01" value={draft.max_score}
          onChange={(event) => edit({ max_score: event.target.value })} /></label>
        <label>Chủ đề<select value={draft.topic_id ?? ""} onChange={(event) => edit({ topic_id: event.target.value || null })}>
          <option value="">Chưa chọn</option>
          {topics.map((topic) => <option value={topic.id} key={topic.id}>Khối {topic.grade_level} · {topic.name}</option>)}
        </select></label>
      </div>
      <div className="rubric-head"><h3>Barem chấm</h3>
        <span className="optional">mỗi mục là một bước, tổng điểm các mục bằng điểm của câu</span></div>
      <div className="rubric-items">
        {draft.rubric.map((item, itemIndex) => <div className="rubric-item" key={itemIndex}>
          <input aria-label={`Mã mục ${itemIndex + 1}`} className="mono" maxLength={32} value={item.code} placeholder="Mã"
            onChange={(event) => updateItem(itemIndex, { code: event.target.value.replace(/[^a-zA-Z0-9_-]/g, "") })} />
          <input aria-label={`Tiêu chí mục ${itemIndex + 1}`} maxLength={2000} value={item.description}
            placeholder="Tiêu chí, ví dụ: Tính đúng $\Delta = 1$" onChange={(event) => updateItem(itemIndex, { description: event.target.value })} />
          <input aria-label={`Điểm mục ${itemIndex + 1}`} type="number" min="0" step="0.01" value={item.points}
            onChange={(event) => updateItem(itemIndex, { points: event.target.value })} />
          <label className="check-label compact"><input type="checkbox" checked={item.required}
            onChange={(event) => updateItem(itemIndex, { required: event.target.checked })} />Bắt buộc</label>
          <button type="button" className="icon-button subtle danger" aria-label={`Bỏ mục ${itemIndex + 1}`}
            onClick={() => setDraft((current) => ({ ...current, rubric: current.rubric.filter((_, position) => position !== itemIndex) }))}>
            <Icon name="close" width={16} height={16} /></button>
        </div>)}
        <button type="button" className="add-row small" disabled={draft.rubric.length >= 100}
          onClick={() => setDraft((current) => ({ ...current, rubric: [...current.rubric, { code: nextCode(), description: "", points: "0", required: false }] }))}>
          <Icon name="plus" width={16} height={16} />Thêm mục barem</button>
      </div>
      {(duplicate || missingCode) && <p className="field-error" role="alert">
        {missingCode ? "Mỗi mục barem cần một mã (ví dụ B1)." : "Hai mục barem đang trùng mã."}</p>}
      {hasMath && <div className="live-preview" aria-live="polite">
        <span className="live-label">Xem trước công thức</span>
        <div className="sheet-prompt"><MathText text={draft.prompt_md} /></div>
        {draft.answer_key && <p className="sheet-answer"><b>Đáp án:</b> <MathText text={draft.answer_key} /></p>}
        {draft.rubric.some((item) => item.description.trim()) && <ol className="sheet-rubric">
          {draft.rubric.filter((item) => item.description.trim()).map((item, itemIndex) => <li key={itemIndex}>
            <span className="sheet-code">{item.code}</span><span className="sheet-criterion"><MathText text={item.description} /></span>
            <span className="sheet-points">{item.points} đ</span></li>)}
        </ol>}
      </div>}
      <div className="form-actions">
        <button type="button" className="secondary" onClick={onCancel}>Huỷ</button>
        <button type="button" disabled={!draft.prompt_md.trim() || duplicate || missingCode} onClick={() => onSave(draft)}>
          <Icon name="check" />{isNew ? "Thêm vào bộ đề" : "Lưu câu"}</button>
      </div>
    </div>
  </article>;
}
