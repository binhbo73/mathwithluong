"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Icon } from "../icons";
import { errorLabels } from "./resources";
import { Badge, EmptyState, PageHeader, Tabs } from "./ui";
import { request } from "./request";

type Candidate = { id: string; title: string; class_name: string; student_id: string; attempt_no: number; status: string };
type Queue = { items: Candidate[]; next_offset: number | null };
type Question = {
  question_id: string; prompt_md: string; answer_key: string; max_score: string;
  items: { code: string; description: string; points: string; required: boolean }[];
};
type Evidence = {
  question_id: string; item_code: string; page: number | null; bbox: number[] | null;
  excerpt: string; confidence: number; status: "met" | "not_met" | "uncertain";
};
type Scores = {
  total: string | null; passed: boolean | null; required_met?: boolean;
  questions: { question_id: string; score: string; error_code?: string }[];
};
type Action = { id: string; revision: number; reason: string; before_result: Scores; after_result: Scores; created_at: string };
type Review = {
  submission: { id: string; version_no: number; files: { page_count: number }[] };
  result: Scores & { review_reasons: string[]; evidence: Evidence[] };
  rubric: { pass_score: string; questions: Question[] };
  history: Action[];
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
};

function reasonLabel(reason: string) {
  if (reason.startsWith("recognition:")) return "Có câu OCR thiếu tin cậy";
  if (reason.startsWith("evidence:")) return "Có mục barem thiếu bằng chứng chắc chắn";
  if (reason.startsWith("duplicate_page:")) return `Trang ${reason.split(":")[1]} bị trùng`;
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

function ReviewEditor({ token, detail, applied }: { token: string; detail: Review; applied: () => Promise<void> }) {
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Evidence | null>(null);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [decisions, setDecisions] = useState(() => Object.fromEntries(detail.rubric.questions.map((question) => {
    const current = detail.result.questions.find((score) => score.question_id === question.question_id);
    return [question.question_id, { score: current?.score ?? "", error_code: current?.error_code ?? "" }];
  })));
  const [requiredMet, setRequiredMet] = useState(
    detail.history[0] ? String(detail.history[0].after_result.required_met) : "",
  );
  const retry = useRef<{ payload: string; key: string }>(null);
  const totalPages = detail.submission.files.reduce((total, file) => total + file.page_count, 0);
  const hasRequired = detail.rubric.questions.some((question) => question.items.some((item) => item.required));

  async function approve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form = {
      expected_revision: detail.history[0]?.revision ?? 0,
      reason, required_met: hasRequired ? requiredMet === "true" : null,
      questions: detail.rubric.questions.map((question) => ({
        question_id: question.question_id, score: decisions[question.question_id].score,
        error_code: decisions[question.question_id].error_code || null,
      })),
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

  return <>
    <p>Barem {detail.submission.version_no} · Điểm đạt {detail.rubric.pass_score} ·
      {" "}{detail.history.length ? "Điểm đã duyệt" : "Điểm tạm tính"} {detail.result.total ?? "chưa có"}</p>
    {detail.result.review_reasons.length > 0 && <ul>{[...new Set(detail.result.review_reasons.map(reasonLabel))]
      .map((item) => <li key={item}>{item}</li>)}</ul>}
    <div className="review-grid">
      <div className="review-document">
        <div className="review-pager">
          <button type="button" className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Trang trước</button>
          <span role="status">Trang {page}/{totalPages}</span>
          <button type="button" className="secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Trang sau</button>
        </div>
        {totalPages > 0 && <Preview key={page} token={token} id={detail.submission.id} page={page} selected={selected} />}
        {selected?.page === page && <p>{selected.excerpt || "Không có trích đoạn"} · {statusLabels[selected.status]}</p>}
      </div>
      <form onSubmit={(event) => void approve(event)}>
        <fieldset disabled={busy}>
          <legend>Điểm và bằng chứng</legend>
          {detail.rubric.questions.map((question, position) => {
            const decision = decisions[question.question_id];
            const change = (part: Partial<typeof decision>) => setDecisions((current) => ({
              ...current, [question.question_id]: { ...current[question.question_id], ...part },
            }));
            return <fieldset key={question.question_id}>
              <legend>Câu {position + 1} · tối đa {question.max_score}</legend>
              <p>{question.prompt_md}</p>
              {question.answer_key && <p>Đáp án {question.answer_key}</p>}
              <ul>{question.items.map((item) => {
                const evidence = detail.result.evidence.find((match) =>
                  match.question_id === question.question_id && match.item_code === item.code);
                return <li key={item.code}>
                  {item.description} · {item.points} điểm{item.required ? " · Bắt buộc" : ""}
                  {evidence ? <div>
                    {statusLabels[evidence.status]} · {Math.round(evidence.confidence * 100)}%
                    {evidence.page !== null && <div><button type="button" className="secondary"
                      aria-pressed={selected === evidence}
                      onClick={() => { setSelected(evidence); setPage(evidence.page); }}
                    >Xem bằng chứng {item.code} câu {position + 1}</button></div>}
                    {evidence.page === null && evidence.excerpt && <p>{evidence.excerpt}</p>}
                  </div> : " · Chưa có bằng chứng"}
                </li>;
              })}</ul>
              <label>Điểm câu {position + 1}<input type="number" min="0" max={question.max_score} step="0.01"
                value={decision.score} onChange={(event) => change({ score: event.target.value })} required /></label>
              <label>Lỗi cần ôn<select value={decision.error_code} onChange={(event) => change({ error_code: event.target.value })}>
                <option value="">Chưa gắn lỗi</option>
                {Object.entries(errorLabels).map(([code, label]) => <option value={code} key={code}>{label}</option>)}
              </select></label>
            </fieldset>;
          })}
          {hasRequired && <label>Điều kiện bắt buộc<select value={requiredMet} required onChange={(event) => setRequiredMet(event.target.value)}>
            <option value="">Chọn kết luận</option><option value="true">Đã đạt</option><option value="false">Chưa đạt</option>
          </select></label>}
          <label>Lý do duyệt<textarea value={reason} onChange={(event) => setReason(event.target.value)}
            minLength={3} maxLength={1200} required /></label>
          {error && <p className="form-error" role="alert">{error}</p>}
          <button disabled={busy}>{detail.history.length ? "Lưu lần duyệt mới" : "Duyệt và công bố điểm"}</button>
        </fieldset>
      </form>
    </div>
    {detail.history.length > 0 && <details>
      <summary>Lịch sử duyệt điểm</summary>
      <ol>{detail.history.map((entry) => <li key={entry.id}>
        <div>Lần {entry.revision} · {new Date(entry.created_at).toLocaleString("vi-VN")}</div>
        <div>{entry.before_result.total ?? "Chưa có điểm"} → {entry.after_result.total} điểm</div>
        <p>{entry.reason}</p>
      </li>)}</ol>
    </details>}
  </>;
}

export function ReviewQueue({ token }: { token: string }) {
  const [mode, setMode] = useState<"pending" | "approved">("pending");
  const [queue, setQueue] = useState<Queue>({ items: [], next_offset: null });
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

  function open(candidate: Candidate) {
    setBusy(true);
    setError("");
    setNotice("");
    setDetail(null);
    setSelected(candidate);
    request<Review>(token, `/submissions/${candidate.id}/review`)
      .then(setDetail).catch((failure: Error) => setError(failure.message)).finally(() => setBusy(false));
  }

  const statusLabel: Record<string, string> = { review: "Chờ duyệt", graded: "Có điểm tạm tính", approved: "Đã duyệt" };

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
    <section className="card review-card">
      <ReviewEditor key={`${detail.submission.id}:${detail.history[0]?.revision ?? 0}`} token={token} detail={detail}
        applied={async () => {
          setDetail(await request<Review>(token, `/submissions/${selected.id}/review`));
          setNotice("Đã duyệt và công bố điểm cho học sinh.");
          try { setQueue(await request<Queue>(token, queuePath)); }
          catch (failure) { setError(failure instanceof Error ? failure.message : "Chưa tải được danh sách."); }
        }} />
    </section>
  </>;

  return <>
    <PageHeader title="Duyệt bài" description="Kiểm tra bài làm cạnh kết quả chấm tự động, điều chỉnh rồi công bố điểm."
      actions={<button type="button" className="secondary" onClick={() => {
        setError("");
        request<Queue>(token, queuePath).then(setQueue).catch((failure: Error) => setError(failure.message));
      }}><Icon name="sparkle" />Làm mới</button>} />
    <Tabs label="Trạng thái duyệt" value={mode} onChange={(value) => { setMode(value); setOffset(0); }}
      items={[{ id: "pending", label: "Chờ duyệt" }, { id: "approved", label: "Đã duyệt" }]} />
    {error && <p role="alert" className="form-error">{error}</p>}
    <section className="card table-card">
      {queue.items.length ? <div className="table-wrap"><table className="table clickable">
        <thead><tr><th>Bài giao</th><th>Lớp</th><th>Học sinh</th><th>Lượt</th><th>Trạng thái</th><th aria-label="Mở" /></tr></thead>
        <tbody>{queue.items.map((candidate) => <tr key={candidate.id} tabIndex={0}
          onClick={() => { if (!busy) open(candidate); }} onKeyDown={(event) => { if (event.key === "Enter" && !busy) open(candidate); }}>
          <td><span className="cell-title"><span className="row-icon"><Icon name="review" width={18} height={18} /></span>{candidate.title}</span></td>
          <td>{candidate.class_name}</td>
          <td><code>{candidate.student_id.slice(0, 8)}</code></td>
          <td>{candidate.attempt_no}</td>
          <td><Badge tone={candidate.status === "approved" ? "green" : "amber"}>{statusLabel[candidate.status] ?? candidate.status}</Badge></td>
          <td className="cell-end">{busy && selected?.id === candidate.id ? <span className="spinner dark" /> : <Icon name="chevron-right" width={18} height={18} />}</td>
        </tr>)}</tbody>
      </table></div> : <EmptyState icon="review" title={mode === "pending" ? "Không có bài chờ duyệt" : "Chưa có bài đã duyệt"}
        text={mode === "pending" ? "Bài cần giáo viên xem lại sẽ hiện ở đây sau khi học sinh nộp." : undefined} />}
      {(offset > 0 || queue.next_offset !== null) && <div className="pager">
        <button type="button" className="secondary small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 30))}>
          <Icon name="chevron-left" width={16} height={16} />Trước</button>
        <button type="button" className="secondary small" disabled={queue.next_offset === null}
          onClick={() => setOffset(queue.next_offset ?? offset)}>Tiếp<Icon name="chevron-right" width={16} height={16} /></button>
      </div>}
    </section>
  </>;
}
