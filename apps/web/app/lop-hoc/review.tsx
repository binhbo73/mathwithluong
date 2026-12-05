"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Icon } from "../icons";
import { errorLabels } from "./resources";
import { Badge, EmptyState, PageHeader, Tabs } from "./ui";
import { kickJobs, request } from "./request";
import { MathText, PromptText, TranscriptText } from "./math-text";

type Candidate = {
  id: string; title: string; class_name: string; student_id: string; attempt_no: number; status: string;
  ai_total: string | null; ai_passed: boolean | null; review_reasons: string[] | null; max_total: string;
  final_total: string | null;
};
type Queue = { items: Candidate[]; next_offset: number | null };
type Adjustment = { item_code: string; when: "met" | "not_met"; kind: "cap" | "deduct"; points: string };
type Question = {
  question_id: string; prompt_md: string; answer_key: string; max_score: string;
  items: { code: string; description: string; points: string; required: boolean }[];
  adjustments?: Adjustment[];
};
type ItemStatus = "met" | "not_met";
type Evidence = {
  question_id: string; item_code: string; page: number | null; bbox: number[] | null;
  excerpt: string; confidence: number; status: "met" | "not_met" | "uncertain";
};
type Scores = {
  total: string | null; passed: boolean | null; required_met?: boolean; passed_by_teacher?: boolean;
  questions: { question_id: string; score: string; error_code?: string; transcript?: string | null; comment?: string }[];
  feedback?: string;
};
type Action = { id: string; revision: number; reason: string; before_result: Scores; after_result: Scores; created_at: string };
type Review = {
  submission: { id: string; version_no: number; files: { page_count: number }[] };
  result: Scores & { review_reasons: string[]; evidence: Evidence[] };
  rubric: { pass_score: string; questions: Question[] };
  history: Action[];
  item_decisions?: { question_id: string; item_code: string; status: ItemStatus }[];
};

const statusLabels = { met: "Đạt", not_met: "Chưa đạt", uncertain: "Chưa rõ" };
const reviewReasons: Record<string, string> = {
  near_pass_score: "Điểm sát ngưỡng đạt",
  ocr_disagreement: "Hai lượt OCR cho kết quả khác nhau",
  ocr_not_configured: "Chưa cấu hình OCR",
  ocr_unavailable: "Dịch vụ OCR gián đoạn",
  ocr_invalid_output: "Bằng chứng OCR chưa hợp lệ",
  instruction_in_image: "Trang bài có nội dung cần xác minh",
  missing_page_or_cutoff: "OCR nghi thiếu trang hoặc ảnh bị cắt",
  rotated_or_blurry: "Ảnh có thể bị xoay hoặc mờ",
  worker_interrupted: "Máy chấm bị gián đoạn nhiều lần",
  unreadable_document: "Không mở được tệp bài làm",
  ocr_input_too_large: "Bài quá nhiều trang hoặc ảnh quá lớn để chấm tự động",
};

const itemKey = (questionId: string, code: string) => `${questionId}:${code}`;
const cents = (value: string | number) => Math.round(Number(value) * 100);

/** Điểm câu theo các mục đã chọn, cùng quy tắc với máy chấm (workers/grading/scoring.py): cộng mục đạt, trừ điểm, giới hạn trần. */
function scoreFromItems(question: Question, statuses: Record<string, ItemStatus | "">): string | null {
  const status = (code: string) => statuses[itemKey(question.question_id, code)];
  if (question.items.some((item) => !status(item.code))) return null;
  const earned = question.items.reduce((sum, item) => sum + (status(item.code) === "met" ? cents(item.points) : 0), 0);
  const active = (question.adjustments ?? []).filter((rule) => status(rule.item_code) === rule.when);
  const deduct = active.filter((rule) => rule.kind === "deduct").reduce((sum, rule) => sum + cents(rule.points), 0);
  const ceiling = Math.min(cents(question.max_score), ...active.filter((rule) => rule.kind === "cap").map((rule) => cents(rule.points)));
  return (Math.max(0, Math.min(earned - deduct, ceiling)) / 100).toFixed(2);
}

function reasonLabel(reason: string) {
  if (reason === "coverage_unavailable") return "Chưa đối chiếu được độ đầy đủ của bản chép";
  if (reason.startsWith("coverage_missing:")) {
    const [, question, page] = reason.split(":");
    return question === "0" ? `Trang ${page} có công thức chưa khớp bản chép`
      : `Câu ${question}, trang ${page} có công thức chưa khớp bản chép`;
  }
  if (reason === "independent_ocr_unavailable") return "Chưa chạy được lượt đọc ảnh độc lập";
  if (reason === "pilot_teacher_review") return "Giáo viên xác nhận điểm trong đợt thí điểm";
  if (reason.startsWith("math_answer_conflict:")) return `Câu ${reason.split(":")[1]} có kết quả đại số cần đối chiếu`;
  if (reason.startsWith("independent_ocr_") || reason.startsWith("unreadable_evidence:")) {
    const [, question, item] = reason.split(":");
    return `Câu ${question}, mục ${item} cần đối chiếu ảnh bài làm`;
  }
  if (reason.startsWith("recognition:")) return "Có câu OCR thiếu tin cậy";
  if (reason.startsWith("evidence:")) return "Có mục barem thiếu bằng chứng chắc chắn";
  if (reason.startsWith("duplicate_page:")) return `Trang ${reason.split(":")[1]} bị trùng`;
  if (reason.startsWith("low_quality_page:")) return `Trang ${reason.split(":")[1]} mờ, khó đọc`;
  return reviewReasons[reason] ?? "Bài cần được kiểm tra lại";
}

function Preview({ token, id, page, selected }: { token: string; id: string; page: number; selected: Evidence | null }) {
  const [image, setImage] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setImage("");
    setError("");
    let objectUrl = "";
    fetch(`/api/backend/submissions/${id}/pages/${page}`, {
      headers: { Authorization: `Bearer ${token}` }, cache: "no-store", signal: controller.signal,
    }).then((response) => {
      if (!response.ok) throw new Error("Không tải được trang bài.");
      return response.blob();
    }).then((blob) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setImage(objectUrl);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Không tải được trang bài.");
    });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [token, id, page]);

  if (error) return <p className="form-error" role="alert">{error}</p>;
  if (!image) return <p role="status">Đang tải trang bài…</p>;
  const box = selected?.page === page ? selected.bbox : null;
  return <div className="review-image">
    <img src={image} alt={`Bài làm, trang ${page}`} />
    {box && <span className="review-mark" aria-hidden="true" style={{
      left: `${box[0] * 100}%`, top: `${box[1] * 100}%`,
      width: `${(box[2] - box[0]) * 100}%`, height: `${(box[3] - box[1]) * 100}%`,
    }} />}
  </div>;
}

/** Trả bài để học sinh chụp và nộp lại, khi ảnh không đủ rõ để chấm công bằng. Không tính vào số lượt nộp. */
function ReturnForm({ token, id, returned }: { token: string; id: string; returned: () => void }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("Ảnh bài làm bị mờ hoặc thiếu trang, thầy/cô chưa đọc được. Em chụp lại rõ từng trang rồi nộp lại nhé.");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!open) return <button type="button" className="secondary" onClick={() => setOpen(true)}>Yêu cầu học sinh nộp lại</button>;
  return <form className="return-form" onSubmit={(event) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    request(token, `/submissions/${id}/return`, { reason })
      .then(returned).catch((failure: Error) => setError(failure.message)).finally(() => setBusy(false));
  }}>
    <label>Lời nhắn cho học sinh<textarea value={reason} minLength={3} maxLength={600} rows={3} required
      onChange={(event) => setReason(event.target.value)} /></label>
    <p className="muted">Lượt này sẽ không tính vào số lượt nộp của học sinh. Hạn nộp vẫn giữ nguyên.</p>
    {error && <p className="form-error" role="alert">{error}</p>}
    <button disabled={busy}>Gửi yêu cầu nộp lại</button>
    <button type="button" className="secondary" disabled={busy} onClick={() => setOpen(false)}>Huỷ</button>
  </form>;
}

/** Chọn trang bài làm: dải số trang để nhảy nhanh, trang có bằng chứng đang chọn được đánh dấu. */
function PageStrip({ total, page, onChange, marked }: {
  total: number; page: number; onChange: (page: number) => void; marked: Set<number>;
}) {
  return <div className="rv-pages" role="tablist" aria-label="Trang bài làm">
    <button type="button" className="secondary small" disabled={page <= 1} onClick={() => onChange(page - 1)}
      aria-label="Trang trước"><Icon name="chevron-left" width={16} height={16} /></button>
    {Array.from({ length: total }, (_, index) => index + 1).map((value) => <button type="button" role="tab" key={value}
      className="rv-page" aria-selected={value === page} data-marked={marked.has(value) || undefined}
      onClick={() => onChange(value)}>{value}</button>)}
    <button type="button" className="secondary small" disabled={page >= total} onClick={() => onChange(page + 1)}
      aria-label="Trang sau"><Icon name="chevron-right" width={16} height={16} /></button>
  </div>;
}

function ReviewEditor({ token, detail, applied, returned, regraded }: {
  token: string; detail: Review; applied: () => Promise<void>; returned: () => void; regraded: () => void;
}) {
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Evidence | null>(null);
  const [reason, setReason] = useState(detail.history.length ? "" : "Đã xem lại kết quả AI chấm.");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const aiFailed = detail.result.total === null && !detail.history.length;
  const [manual, setManual] = useState(false);
  const [decisions, setDecisions] = useState(() => Object.fromEntries(detail.rubric.questions.map((question) => {
    const current = detail.result.questions.find((score) => score.question_id === question.question_id);
    return [question.question_id, {
      score: current?.score ?? "", error_code: current?.error_code ?? "", comment: current?.comment ?? "",
    }];
  })));
  // Mục đạt/chưa đạt: lần duyệt trước nếu có, không thì theo kết quả AI (mục AI chưa chắc để trống cho giáo viên chọn).
  const [statuses, setStatuses] = useState<Record<string, ItemStatus | "">>(() => {
    const initial: Record<string, ItemStatus | ""> = {};
    for (const question of detail.rubric.questions) {
      for (const item of question.items) {
        const evidence = detail.result.evidence.find((match) =>
          match.question_id === question.question_id && match.item_code === item.code);
        initial[itemKey(question.question_id, item.code)] = evidence && evidence.status !== "uncertain" ? evidence.status : "";
      }
    }
    for (const saved of detail.item_decisions ?? []) initial[itemKey(saved.question_id, saved.item_code)] = saved.status;
    return initial;
  });
  const [requiredMet, setRequiredMet] = useState(
    detail.history[0] ? String(detail.history[0].after_result.required_met) : "",
  );
  // Kết luận Đạt/Chưa đạt: null = tự tính theo điểm; giáo viên bấm chọn thì dùng kết luận của giáo viên.
  const [passed, setPassed] = useState<boolean | null>(
    detail.history[0]?.after_result.passed_by_teacher ? detail.history[0].after_result.passed : null,
  );
  const [feedback, setFeedback] = useState(detail.history[0]?.after_result.feedback ?? "");
  const retry = useRef<{ payload: string; key: string }>(null);
  const totalPages = detail.submission.files.reduce((total, file) => total + file.page_count, 0);
  const hasRequired = detail.rubric.questions.some((question) => question.items.some((item) => item.required));
  const maxTotal = detail.rubric.questions.reduce((sum, question) => sum + cents(question.max_score), 0) / 100;
  const total = detail.rubric.questions.reduce((sum, question) => sum + cents(decisions[question.question_id].score || 0), 0) / 100;
  const autoPassed = total >= Number(detail.rubric.pass_score) && (!hasRequired || requiredMet === "true");
  const conclusion = passed ?? autoPassed;
  const uncertainCount = detail.rubric.questions.reduce((count, question) => count + question.items
    .filter((item) => !statuses[itemKey(question.question_id, item.code)]).length, 0);

  async function regrade() {
    setBusy(true);
    setError("");
    try {
      await request(token, `/submissions/${detail.submission.id}/regrade`, {});
      regraded();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa gửi AI chấm lại được.");
      setBusy(false);
    }
  }

  async function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form = {
      expected_revision: detail.history[0]?.revision ?? 0,
      reason, required_met: hasRequired ? requiredMet === "true" : null, passed,
      questions: detail.rubric.questions.map((question) => ({
        question_id: question.question_id, score: decisions[question.question_id].score,
        error_code: decisions[question.question_id].error_code || null,
        comment: decisions[question.question_id].comment.trim(),
      })),
      feedback: feedback.trim(),
      items: detail.rubric.questions.flatMap((question) => question.items
        .filter((item) => statuses[itemKey(question.question_id, item.code)])
        .map((item) => ({
          question_id: question.question_id, item_code: item.code,
          status: statuses[itemKey(question.question_id, item.code)] as ItemStatus,
        }))),
    };
    const serialized = JSON.stringify(form);
    if (retry.current?.payload !== serialized) retry.current = { payload: serialized, key: crypto.randomUUID() };
    try {
      await request<Action>(token, `/submissions/${detail.submission.id}/review`, {
        ...form, request_id: retry.current.key,
      });
      await applied();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa lưu được kết quả duyệt.");
    } finally {
      setBusy(false);
    }
  }

  const reasons = new Map(detail.result.review_reasons.filter((item) => !aiFailed || !item.startsWith("ocr_"))
    .map((item) => [reasonLabel(item), item]));
  const marked = new Set(detail.result.evidence.filter((item) => item.page !== null).map((item) => item.page as number));

  return <>
    <section className="rv-summary">
      <div className="rv-total">
        <span className="muted">{detail.history.length ? "Điểm đã duyệt" : aiFailed ? "AI chưa chấm được" : "AI chấm"}</span>
        <strong>{detail.result.total ?? "—"}<small>/{maxTotal}</small></strong>
      </div>
      {detail.result.passed !== null && <Badge tone={detail.result.passed ? "green" : "red"}>{detail.result.passed ? "Đạt" : "Chưa đạt"}</Badge>}
      <span className="muted">Điểm đạt {detail.rubric.pass_score} · Barem {detail.submission.version_no}</span>
      {reasons.size > 0 && <ul className="rv-reasons">{[...reasons].map(([label, reason]) => {
        const target = reason.startsWith("coverage_missing:") ? Number(reason.split(":")[2]) : 0;
        return <li key={label}>{target > 0 ? <button className="link-button" type="button"
          onClick={() => { setSelected(null); setPage(target); }}>{label}</button> : label}</li>;
      })}</ul>}
      {!detail.history.length && <div className="rv-summary-actions">
        <button type="button" className="secondary" disabled={busy} onClick={() => void regrade()}>
          <Icon name="sparkle" width={16} height={16} />Chấm lại bằng AI</button>
        <ReturnForm token={token} id={detail.submission.id} returned={returned} />
      </div>}
    </section>

    {aiFailed && !manual && <section className="rv-alert" role="status">
      <h2>AI chưa chấm được bài này</h2>
      <p>Lần chấm vừa rồi dịch vụ AI đang bận hoặc hết lượt. Bấm <b>Chấm lại bằng AI</b>: bài sẽ được chấm lại tự động,
        xong sẽ hiện ở đây kèm điểm từng bước để thầy cô duyệt. Nếu ảnh quá mờ, hãy yêu cầu học sinh nộp lại.</p>
      <div className="rv-summary-actions">
        <button type="button" disabled={busy} onClick={() => void regrade()}><Icon name="sparkle" width={16} height={16} />Chấm lại bằng AI</button>
        <button type="button" className="secondary" onClick={() => setManual(true)}>Tôi tự chấm bài này</button>
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
    </section>}

    <div className="rv-layout">
      <aside className="rv-doc">
        {totalPages > 0 ? <>
          <PageStrip total={totalPages} page={page} onChange={setPage} marked={marked} />
          <Preview key={page} token={token} id={detail.submission.id} page={page} selected={selected} />
          {selected?.page === page && <p className="rv-excerpt">
            <b>{statusLabels[selected.status]}</b> · {selected.excerpt || "Không có trích đoạn"}</p>}
        </> : <p className="muted">Bài không có trang ảnh.</p>}
      </aside>

      {(!aiFailed || manual) && <form className="rv-panel" onSubmit={(event) => void approve(event)}>
        <fieldset disabled={busy}>
          {detail.rubric.questions.map((question, position) => {
            const decision = decisions[question.question_id];
            const change = (part: Partial<typeof decision>) => setDecisions((current) => ({
              ...current, [question.question_id]: { ...current[question.question_id], ...part },
            }));
            const choose = (code: string, status: ItemStatus) => {
              const next = { ...statuses, [itemKey(question.question_id, code)]: status };
              setStatuses(next);
              const suggested = scoreFromItems(question, next);
              if (suggested !== null) change({ score: suggested });
            };
            const fromItems = scoreFromItems(question, statuses);
            const ai = detail.result.questions.find((score) => score.question_id === question.question_id);
            const full = cents(decision.score || 0) >= cents(question.max_score);
            return <section className="rv-question" key={question.question_id} data-full={full || undefined}>
              <header>
                <span className="question-no">Câu {position + 1}</span>
                {ai && !aiFailed && <span className="muted">AI: {ai.score}/{question.max_score}</span>}
                <label className="rv-score">
                  <input type="number" min="0" max={question.max_score} step="0.01" value={decision.score} required
                    aria-label={`Điểm câu ${position + 1}`} onChange={(event) => change({ score: event.target.value })} />
                  <span>/{question.max_score} điểm</span>
                </label>
              </header>
              <details className="rv-prompt">
                <summary>Đề bài{question.answer_key ? " và đáp án" : ""}</summary>
                <p className="question-prompt"><PromptText text={question.prompt_md} /></p>
                {question.answer_key && <p><b>Đáp án:</b> <MathText text={question.answer_key} /></p>}
              </details>
              <ul className="rv-items">{question.items.map((item, itemPosition) => {
                const evidence = detail.result.evidence.find((match) =>
                  match.question_id === question.question_id && match.item_code === item.code);
                const chosen = statuses[itemKey(question.question_id, item.code)];
                const needsImageCheck = detail.result.review_reasons.some((reason) =>
                  (reason.startsWith("independent_ocr_") || reason.startsWith("unreadable_evidence:")) &&
                  reason.endsWith(`:${position + 1}:${itemPosition + 1}`));
                const unsure = needsImageCheck || !evidence || evidence.status === "uncertain" || evidence.confidence < 0.85;
                return <li key={item.code} data-status={chosen || "unset"} data-uncertain={unsure || undefined}>
                  <div className="rv-item-text">
                    <MathText text={item.description} />
                    <small>{item.points} điểm{item.required ? " · bắt buộc" : ""}</small>
                  </div>
                  <div className="rv-item-ai">
                    {needsImageCheck && <span className="rv-ai rv-ai-uncertain">Cần đối chiếu ảnh</span>}
                    {evidence ? <>
                      <span className={`rv-ai rv-ai-${evidence.status}`}>AI: {statusLabels[evidence.status]} · {Math.round(evidence.confidence * 100)}%</span>
                      {evidence.page !== null && <button type="button" className="link-button" aria-pressed={selected === evidence}
                        onClick={() => { setSelected(evidence); setPage(evidence.page as number); }}>Xem trong bài (trang {evidence.page})</button>}
                      {evidence.page === null && evidence.excerpt && <span className="muted">{evidence.excerpt}</span>}
                    </> : <span className="rv-ai rv-ai-uncertain">AI chưa tìm thấy</span>}
                  </div>
                  <div className="segmented compact" role="radiogroup" aria-label={`Kết luận mục ${item.code} câu ${position + 1}`}>
                    {(["met", "not_met"] as const).map((value) => <button type="button" role="radio" key={value}
                      aria-checked={chosen === value} data-value={value}
                      onClick={() => choose(item.code, value)}>{statusLabels[value]}</button>)}
                  </div>
                </li>;
              })}</ul>
              {fromItems !== null && cents(fromItems) !== cents(decision.score || 0) && <p className="muted">
                Theo các bước đã chọn: {fromItems} điểm. Thầy cô đang nhập tay {decision.score || 0} điểm.</p>}
              {(() => {
                const transcript = ai?.transcript;
                return transcript ? <details className="transcript">
                  <summary>Bài làm AI đọc được{transcript.includes("[?]") ? " · có chỗ không đọc được [?]" : ""}</summary>
                  <TranscriptText text={transcript} />
                </details> : null;
              })()}
              <label className="rv-comment">Nhận xét, hướng dẫn cho học sinh (tuỳ chọn)
                <textarea rows={2} maxLength={1000} value={decision.comment}
                  placeholder="Ví dụ: Em cần ghi điều kiện x ≥ 0 trước khi bình phương hai vế."
                  onChange={(event) => change({ comment: event.target.value })} /></label>
              <label className="rv-error-code">Lỗi cần ôn<select value={decision.error_code} onChange={(event) => change({ error_code: event.target.value })}>
                <option value="">Không gắn lỗi</option>
                {Object.entries(errorLabels).map(([code, label]) => <option value={code} key={code}>{label}</option>)}
              </select></label>
            </section>;
          })}

          <footer className="rv-footer">
            <div className="rv-footer-total">
              <span className="muted">Tổng điểm</span>
              <strong>{total.toFixed(2)}<small>/{maxTotal}</small></strong>
            </div>
            {hasRequired && <label>Điều kiện bắt buộc<select value={requiredMet} required onChange={(event) => setRequiredMet(event.target.value)}>
              <option value="">Chọn</option><option value="true">Đã đạt</option><option value="false">Chưa đạt</option>
            </select></label>}
            <div className="rv-verdict">
              <span className="muted">Kết luận{passed === null ? " (tự tính theo điểm)" : " (thầy cô chọn)"}</span>
              <div className="segmented" role="radiogroup" aria-label="Kết luận bài làm">
                {([true, false] as const).map((value) => <button type="button" role="radio" key={String(value)}
                  aria-checked={conclusion === value} data-value={value ? "met" : "not_met"}
                  onClick={() => setPassed(value === autoPassed ? null : value)}>{value ? "Đạt" : "Chưa đạt"}</button>)}
              </div>
            </div>
            <label className="rv-feedback">Lời nhắn cho học sinh (hiện cùng điểm, barem và công thức liên quan)
              <textarea rows={2} maxLength={2000} value={feedback} onChange={(event) => setFeedback(event.target.value)}
                placeholder="Ví dụ: Bài làm tốt, chú ý trình bày câu 12 đầy đủ các bước." /></label>
            <label className="rv-note">Ghi chú nội bộ<input value={reason} onChange={(event) => setReason(event.target.value)}
              minLength={3} maxLength={1200} required placeholder="Ví dụ: Sửa câu 12 vì thiếu kết luận" /></label>
            {uncertainCount > 0 && <p className="rv-warn">{uncertainCount} bước AI chưa chắc, thầy cô chọn Đạt/Chưa đạt giúp.</p>}
            {error && <p className="form-error" role="alert">{error}</p>}
            <button disabled={busy}><Icon name="check" width={16} height={16} />
              {detail.history.length ? "Lưu lần duyệt mới" : "Duyệt và công bố điểm"}</button>
          </footer>
        </fieldset>
      </form>}
    </div>
    {detail.history.length > 0 && <details className="rv-history">
      <summary>Lịch sử duyệt điểm ({detail.history.length})</summary>
      <ol>{detail.history.map((entry) => <li key={entry.id}>
        <div>Lần {entry.revision} · {new Date(entry.created_at).toLocaleString("vi-VN")}</div>
        <div>{entry.before_result.total ?? "Chưa có điểm"} → {entry.after_result.total} điểm · {entry.after_result.passed ? "Đạt" : "Chưa đạt"}</div>
        <p>{entry.reason}</p>
      </li>)}</ol>
    </details>}
  </>;
}

export function ReviewQueue({ token }: { token: string }) {
  const [mode, setMode] = useState<"pending" | "approved">("pending");
  const [queue, setQueue] = useState<Queue>({ items: [], next_offset: null });
  const grading = queue.items.some((item) => item.status === "queued" || item.status === "grading");
  const [offset, setOffset] = useState(0);
  const [detail, setDetail] = useState<Review | null>(null);
  const [selected, setSelected] = useState<Candidate | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const queuePath = `/review-queue?state=${mode}&offset=${offset}`;

  useEffect(() => {
    let active = true;
    request<Queue>(token, queuePath).then((rows) => { if (active) setQueue(rows); })
      .catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [token, queuePath]);

  // Bài mới chấm xong (hoặc máy chấm không đọc được, chuyển giáo viên chấm tay) tự hiện trong danh sách chờ duyệt.
  useEffect(() => {
    if (mode !== "pending" || detail) return;
    if (grading) kickJobs(token);
    const timer = window.setInterval(() => {
      if (grading) kickJobs(token);
      request<Queue>(token, queuePath).then(setQueue).catch(() => undefined);
    }, 20_000);
    return () => window.clearInterval(timer);
  }, [mode, detail, token, queuePath, grading]);

  function open(candidate: Candidate) {
    setBusy(true);
    setError("");
    setNotice("");
    setDetail(null);
    setSelected(candidate);
    request<Review>(token, `/submissions/${candidate.id}/review`)
      .then(setDetail).catch((failure: Error) => setError(failure.message)).finally(() => setBusy(false));
  }

  const statusLabel: Record<string, string> = {
    review: "Cần xem kỹ", graded: "AI đã chấm", approved: "Đã duyệt", queued: "AI đang chấm", grading: "AI đang chấm",
  };
  const statusTone = (status: string) => status === "approved" || status === "graded" ? "green"
    : status === "review" ? "amber" : undefined;
  const waiting = (candidate: Candidate) => candidate.status === "queued" || candidate.status === "grading";

  if (detail && selected) return <>
    <header className="page-header">
      <div className="page-header-text">
        <button type="button" className="back-link" onClick={() => { setDetail(null); setSelected(null); setNotice(""); }}>
          <Icon name="chevron-left" width={16} height={16} />Duyệt bài</button>
        <h1>{selected.title}</h1>
        <p>{selected.class_name} · Lượt {selected.attempt_no} · Học sinh {selected.student_id.slice(0, 8)}</p>
      </div>
    </header>
    {notice && <p className="notice" role="status"><Icon name="check" width={18} height={18} />{notice}</p>}
    <section className="review-card">
      <ReviewEditor key={`${detail.submission.id}:${detail.history[0]?.revision ?? 0}`} token={token} detail={detail}
        regraded={() => {
          setDetail(null);
          setSelected(null);
          setNotice("Đã gửi AI chấm lại. Bài sẽ hiện lại trong danh sách khi chấm xong (thường 1–2 phút).");
          request<Queue>(token, queuePath).then(setQueue).catch((failure: Error) => setError(failure.message));
        }}
        returned={() => {
          setDetail(null);
          setSelected(null);
          setNotice("Đã gửi yêu cầu nộp lại cho học sinh.");
          request<Queue>(token, queuePath).then(setQueue).catch((failure: Error) => setError(failure.message));
        }}
        applied={async () => {
          setDetail(await request<Review>(token, `/submissions/${selected.id}/review`));
          setNotice("Đã duyệt và công bố điểm cho học sinh.");
          try { setQueue(await request<Queue>(token, queuePath)); }
          catch (failure) { setError(failure instanceof Error ? failure.message : "Chưa tải được danh sách."); }
        }} />
    </section>
  </>;

  return <>
    <PageHeader title="Duyệt bài" description="Kiểm tra điểm và nhận xét do AI đề xuất trước khi công bố cho học sinh."
      actions={<button type="button" className="secondary" onClick={() => {
        setError("");
        request<Queue>(token, queuePath).then(setQueue).catch((failure: Error) => setError(failure.message));
      }}><Icon name="sparkle" />Làm mới</button>} />
    <Tabs label="Trạng thái duyệt" value={mode} onChange={(value) => { setMode(value); setOffset(0); }}
      items={[{ id: "pending", label: "Chờ duyệt" }, { id: "approved", label: "Đã duyệt" }]} />
    {error && <p role="alert" className="form-error">{error}</p>}
    {notice && <p className="notice" role="status"><Icon name="check" width={18} height={18} />{notice}</p>}
    <section className="card table-card">
      {queue.items.length ? <div className="table-wrap"><table aria-label="Bài chờ duyệt" role="table" className="table table-stacked clickable">
        <thead role="rowgroup"><tr role="row"><th role="columnheader">Bài giao</th><th role="columnheader">Lớp</th><th role="columnheader">Học sinh</th><th role="columnheader">Lượt</th><th role="columnheader">Điểm</th><th role="columnheader">Trạng thái</th><th role="columnheader" aria-label="Mở" /></tr></thead>
        <tbody role="rowgroup">{queue.items.map((candidate) => <tr role="row" key={candidate.id} tabIndex={0} data-waiting={waiting(candidate) || undefined}
          onClick={() => { if (!busy && !waiting(candidate)) open(candidate); }}
          onKeyDown={(event) => { if (event.target === event.currentTarget && event.key === "Enter" && !busy && !waiting(candidate)) open(candidate); }}>
          <td role="cell"><span className="cell-title"><span className="row-icon"><Icon name="review" width={18} height={18} /></span>{candidate.title}</span></td>
          <td role="cell" data-label="Lớp">{candidate.class_name}</td>
          <td role="cell" data-label="Học sinh"><code>{candidate.student_id.slice(0, 8)}</code></td>
          <td role="cell" data-label="Lượt nộp">{candidate.attempt_no}</td>
          <td role="cell" data-label="Điểm" className="nowrap">{(candidate.final_total ?? candidate.ai_total) !== null
            ? <><b>{candidate.final_total ?? candidate.ai_total}</b>/{candidate.max_total}</> : <span className="muted">—</span>}</td>
          <td role="cell" data-label="Trạng thái" className="nowrap"><Badge tone={statusTone(candidate.status)}>
            {waiting(candidate) && <span className="spinner dark small" />}{statusLabel[candidate.status] ?? candidate.status}</Badge></td>
          <td role="cell" className="cell-end">{!waiting(candidate) && <button type="button" className="secondary small" disabled={busy}
            onClick={(event) => { event.stopPropagation(); void open(candidate); }}>
            {busy && selected?.id === candidate.id ? "Đang mở…" : "Mở bài"}<Icon name="chevron-right" width={16} height={16} />
          </button>}</td>
        </tr>)}</tbody>
      </table></div> : <EmptyState icon="review" title={mode === "pending" ? "Không có bài chờ duyệt" : "Chưa có bài đã duyệt"}
        text={mode === "pending" ? "Học sinh nộp bài, AI chấm xong sẽ hiện ở đây để thầy cô duyệt." : undefined} />}
      {(offset > 0 || queue.next_offset !== null) && <div className="pager">
        <button type="button" className="secondary small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 30))}>
          <Icon name="chevron-left" width={16} height={16} />Trước</button>
        <button type="button" className="secondary small" disabled={queue.next_offset === null}
          onClick={() => setOffset(queue.next_offset ?? offset)}>Tiếp<Icon name="chevron-right" width={16} height={16} /></button>
      </div>}
    </section>
  </>;
}
