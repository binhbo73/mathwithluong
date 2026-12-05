"use client";

import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import type { Quality } from "./image-quality";
import { UploadProblem, prepareUpload, rotateUpload, type Prepared } from "./prepare-upload";
import { kickJobs, request } from "./request";
import { MathText } from "./math-text";
import { QuestionResultCard, type QuestionResult } from "./result-detail";
import { ResourceList, type Resource } from "./resources";

/** Giờ hiện tại, cập nhật mỗi 30 giây (mỗi giây khi còn dưới 2 phút) để khoá nộp đúng lúc hết hạn. */
function useClock(due: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const left = due - now;
    if (left < -60_000) return;
    const timer = window.setTimeout(() => setNow(Date.now()), left > 120_000 ? Math.min(30_000, left - 110_000) : 1000);
    return () => window.clearTimeout(timer);
  }, [due, now]);
  return now;
}

function remaining(ms: number) {
  const minutes = Math.max(0, Math.floor(ms / 60_000));
  const days = Math.floor(minutes / 1440), hours = Math.floor((minutes % 1440) / 60), rest = minutes % 60;
  if (days) return `${days} ngày ${hours} giờ`;
  if (hours) return `${hours} giờ ${rest} phút`;
  return minutes ? `${rest} phút` : `${Math.max(0, Math.ceil(ms / 1000))} giây`;
}

type Attempt = {
  id: string; attempt_no: number; version_no: number; status: string;
  queue_status?: "pending" | "dispatched"; submitted_at: string | null;
  files: { id: string; page_count: number }[];
  return_reason?: string | null;
};
type Upload = { id: string; upload_url: string; mime: string };
type Score = {
  total: string; passed: boolean; status: "graded" | "approved";
  questions: QuestionResult[]; reveal?: boolean; feedback?: string | null;
};
/** accepted: học sinh đã xác nhận vẫn gửi ảnh bị đánh giá "không đạt". */
type Selected = { id: string; file: File; quality: Quality | null; accepted?: boolean; uploadId?: string };
type Props = {
  token: string; assignmentId: string; maxAttempts: number; allowLate: boolean; dueAt: string;
};

const MAX_FILE_BYTES = 10 * 1024 * 1024;
const MAX_TOTAL_BYTES = 40 * 1024 * 1024;
// Ảnh nào cũng nhận: prepareUpload chuyển HEIC/WebP/ảnh quá lớn sang JPEG trước khi gửi.
const ACCEPT = "image/*,application/pdf,.heic,.heif";

function attemptStatus(attempt: Attempt) {
  switch (attempt.status) {
    case "draft": return "Đang soạn";
    case "grading": return "Đang đọc và đối chiếu bài";
    case "review": return "Đang chờ giáo viên duyệt";
    case "graded": return "Có điểm tạm tính";
    case "approved": return "Đã duyệt điểm";
    case "returned": return "Thầy cô yêu cầu nộp lại (không tính lượt)";
    case "withdrawn": return "Em đã rút để sửa bài (không tính lượt)";
    default: return attempt.queue_status === "dispatched"
      ? "Đã nộp, đã chuyển hàng đợi chấm" : "Đã nộp, đang chờ chuyển chấm";
  }
}

/** Ảnh các trang bài em đã nộp (máy chủ đã chuẩn hoá), xem ngay trên trang và tải về được. */
function SubmittedPages({ token, attempt, pages }: { token: string; attempt: Attempt; pages: number }) {
  const [open, setOpen] = useState(false);
  const [urls, setUrls] = useState<(string | null)[]>([]);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    const made: string[] = [];
    Promise.all(Array.from({ length: pages }, (_, index) =>
      fetch(`/api/backend/submissions/${attempt.id}/pages/${index + 1}`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      }).then(async (response) => {
        if (!response.ok) return null;
        const url = URL.createObjectURL(await response.blob());
        made.push(url);
        return url;
      }).catch(() => null),
    )).then((found) => { if (!cancelled) setUrls(found); });
    return () => { cancelled = true; made.forEach((url) => URL.revokeObjectURL(url)); };
  }, [open, attempt.id, pages, token]);
  return <details className="submitted-pages" onToggle={(event) => setOpen((event.target as HTMLDetailsElement).open)}>
    <summary>Xem lại bài đã nộp ({pages} trang)</summary>
    {open && !urls.length && <p className="muted"><span className="spinner dark small" /> Đang tải ảnh bài làm…</p>}
    <div className="submitted-grid">{urls.map((url, index) => <figure key={index}>
      {url ? <a href={url} target="_blank" rel="noreferrer">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={url} alt={`Trang ${index + 1} bài đã nộp`} />
      </a> : <p className="muted">Không tải được trang {index + 1}</p>}
      <figcaption>Trang {index + 1}{url && <> · <a href={url} download={`bai-nop-${attempt.attempt_no}-trang-${index + 1}.jpg`}>Tải về</a></>}</figcaption>
    </figure>)}</div>
  </details>;
}

/** Bài em đang ở bước nào: Đã nộp → AI chấm → Thầy cô duyệt → Có điểm. */
const STEPS = ["Đã nộp", "AI đang chấm", "Chờ thầy cô duyệt", "Đã có điểm chính thức"];
function StatusSteps({ status }: { status: string }) {
  const current = status === "approved" ? 3 : status === "review" || status === "graded" ? 2
    : status === "grading" ? 1 : status === "queued" ? 1 : -1;
  if (current < 0) return null;
  return <ol className="status-steps" aria-label="Tiến trình chấm bài">{STEPS.map((label, index) =>
    <li key={label} data-state={index < current ? "done" : index === current ? "current" : "todo"}>
      <span aria-hidden="true">{index < current || status === "approved" ? "✓" : index + 1}</span>{label}
    </li>)}</ol>;
}

function FilePreview({ file }: { file: File }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);
  if (!url) return null;
  if (file.type === "application/pdf") return <a href={url} target="_blank" rel="noreferrer">Xem PDF đã chọn</a>;
  // The preview is a temporary browser URL for the file chosen by the student.
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={`Xem trước ${file.name}`} className="submission-thumbnail" />;
}

const verdictLabel = { good: "Ảnh rõ", warn: "Nên chụp lại", bad: "Ảnh chưa đạt" } as const;

function QualityNote({ quality }: { quality: Quality | null }) {
  if (!quality) return null;
  return <div className="quality-note" data-verdict={quality.verdict}>
    <strong>{verdictLabel[quality.verdict]}</strong>
    {quality.issues.length > 0 && <ul>{quality.issues.map((issue) => <li key={issue.code}>{issue.message}</li>)}</ul>}
  </div>;
}

export function Submission({ token, assignmentId, maxAttempts, allowLate, dueAt }: Props) {
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [files, setFiles] = useState<Selected[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [scores, setScores] = useState<Record<string, Score>>({});
  const [recommendations, setRecommendations] = useState<Record<string, Resource[]>>({});
  const requestId = useRef<string>(null);
  const retakeInput = useRef<HTMLInputElement>(null);
  const retakeTarget = useRef<string>(null);
  const activeSubmissionId = useRef<string>(null);
  const path = `/submissions?assignment_id=${assignmentId}`;

  // Tự cập nhật trạng thái: 10 giây khi AI đang chấm, 30 giây khi chờ thầy cô duyệt.
  const pending = attempts.some((attempt) => attempt.status === "queued" || attempt.status === "grading");
  const awaiting = attempts.some((attempt) => attempt.status === "review" || attempt.status === "graded");
  useEffect(() => {
    if (!pending && !awaiting) return;
    if (pending) kickJobs(token);
    const timer = window.setInterval(() => {
      if (pending) kickJobs(token);
      request<Attempt[]>(token, path).then(setAttempts).catch(() => undefined);
    }, pending ? 10_000 : 30_000);
    return () => window.clearInterval(timer);
  }, [pending, awaiting, path, token]);

  // Có điểm (AI chấm hoặc thầy cô vừa duyệt): tự hiện kết quả, barem và công thức liên quan.
  useEffect(() => {
    for (const attempt of attempts) {
      if ((attempt.status === "graded" || attempt.status === "approved") && scores[attempt.id]?.status !== attempt.status) {
        void viewResult(attempt.id);
      }
    }
    // viewResult chỉ đọc token; chạy lại khi danh sách lượt nộp đổi trạng thái.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempts]);

  useEffect(() => {
    let active = true;
    request<Attempt[]>(token, path)
      .then((rows) => { if (active) setAttempts(rows); })
      .catch((failure: Error) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [path, token]);

  async function choose(event: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!picked.length) return;
    setError("");
    setPreparing(true);
    let chosen: Prepared[];
    try {
      chosen = [];
      for (const file of picked) chosen.push(await prepareUpload(file));
    } catch (failure) {
      setError(failure instanceof UploadProblem ? failure.message : "Không xử lý được tệp đã chọn.");
      return;
    } finally {
      setPreparing(false);
    }
    if (chosen.some((item) => item.file.size > MAX_FILE_BYTES)) {
      setError("Mỗi tệp tối đa 10 MiB.");
      return;
    }
    const target = retakeTarget.current;
    retakeTarget.current = null;
    // Chụp lại: thay đúng trang đang chọn, giữ nguyên vị trí trong bài.
    const selection = target && chosen.length === 1
      ? files.map((item) => item.id === target ? { ...chosen[0], id: crypto.randomUUID() } : item)
      : [...files, ...chosen.map((item) => ({ ...item, id: crypto.randomUUID() }))];
    if (selection.length > 10 || selection.reduce((total, item) => total + item.file.size, 0) > MAX_TOTAL_BYTES) {
      setError("Một bài được chọn tối đa 10 tệp và 40 MiB.");
      return;
    }
    setFiles(selection);
  }

  function retake(id: string) {
    retakeTarget.current = id;
    retakeInput.current?.click();
  }

  async function rotate(item: Selected) {
    setError("");
    setPreparing(true);
    try {
      const rotated = await rotateUpload(item.file, 1);
      setFiles((current) => current.map((selected) => selected.id === item.id
        ? { ...rotated, id: crypto.randomUUID(), accepted: selected.accepted } : selected));
    } catch (failure) {
      setError(failure instanceof UploadProblem ? failure.message : "Không xoay được ảnh.");
    } finally {
      setPreparing(false);
    }
  }

  function move(index: number, offset: number) {
    const ordered = [...files];
    [ordered[index], ordered[index + offset]] = [ordered[index + offset], ordered[index]];
    setFiles(ordered);
  }

  function updateAttempt(attempt: Attempt) {
    setAttempts((rows) => [attempt, ...rows.filter((item) => item.id !== attempt.id)]
      .sort((left, right) => right.attempt_no - left.attempt_no));
  }

  async function refresh() {
    setError("");
    try {
      const rows = await request<Attempt[]>(token, path);
      setAttempts(rows);
      setScores({});
      setRecommendations({});
      if (rows.some((row) => row.id === activeSubmissionId.current && row.submitted_at)) {
        setFiles([]);
        requestId.current = null;
        activeSubmissionId.current = null;
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa tải được trạng thái bài nộp.");
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || files.length === 0 || blocked) return;
    setBusy(true);
    setError("");
    setProgress("Đang chuẩn bị lượt nộp…");
    try {
      const key = requestId.current ?? crypto.randomUUID();
      requestId.current = key;
      const draft = attempts.find((attempt) => attempt.status === "draft") ??
        await request<Attempt>(token, "/submissions", { assignment_id: assignmentId, request_id: key });
      activeSubmissionId.current = draft.id;
      updateAttempt(draft);
      if (draft.status !== "draft") {
        setFiles([]);
        requestId.current = null;
        activeSubmissionId.current = null;
        return;
      }
      const fileIds: string[] = [];
      for (const [index, item] of files.entries()) {
        setProgress(`Đang tải tệp ${index + 1}/${files.length}…`);
        if (item.uploadId) {
          fileIds.push(item.uploadId);
          continue;
        }
        const upload = await request<Upload>(token, `/submissions/${draft.id}/files/presign`, {
          client_id: item.id, mime: item.file.type, size_bytes: item.file.size,
        });
        const url = upload.upload_url.startsWith("/") ? `/api/backend${upload.upload_url}` : upload.upload_url;
        const response = await fetch(url, {
          method: "PUT", headers: { "Content-Type": upload.mime }, body: item.file,
        });
        if (!response.ok) throw new Error(`Chưa tải được tệp ${index + 1}. Bấm gửi lại để tiếp tục.`);
        fileIds.push(upload.id);
        setFiles((items) => items.map((selected) => selected.id === item.id ? { ...selected, uploadId: upload.id } : selected));
      }
      setProgress("Đang kiểm tra và ghi nhận bài…");
      const finalized = await request<Attempt>(token, `/submissions/${draft.id}/submit`, { file_ids: fileIds });
      updateAttempt(finalized);
      setFiles([]);
      requestId.current = null;
      activeSubmissionId.current = null;
    } catch (failure) {
      setError(failure instanceof Error && !(failure instanceof TypeError)
        ? failure.message : "Mất kết nối khi gửi. Bấm gửi lại để tiếp tục.");
    } finally {
      setBusy(false);
      setProgress("");
    }
  }

  // Lượt bị giáo viên trả lại và lượt em tự rút để sửa không tính vào số lượt.
  const usedAttempts = attempts.filter((attempt) => !["draft", "returned", "withdrawn"].includes(attempt.status)).length;

  async function withdraw(attempt: Attempt) {
    if (!window.confirm(`Sửa lại bài nộp lượt ${attempt.attempt_no}? Bài này sẽ được rút về (không tính lượt) `
      + "và em chụp, gửi lại bài mới trước hạn nộp.")) return;
    setError("");
    setBusy(true);
    try {
      updateAttempt(await request<Attempt>(token, `/submissions/${attempt.id}/withdraw`, {}));
      setFiles([]);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa sửa được bài nộp.");
    } finally {
      setBusy(false);
    }
  }
  const blocked = files.some((item) => item.quality?.verdict === "bad" && !item.accepted);
  const due = new Date(dueAt).getTime();
  const clock = useClock(due);
  const overdue = clock > due;
  const expired = !allowLate && overdue;

  async function viewResult(id: string) {
    setError("");
    try {
      const score = await request<Score>(token, `/submissions/${id}/result`);
      setScores((current) => ({ ...current, [id]: score }));
      if (score.status === "approved") {
        const resources = await request<Resource[]>(token, `/submissions/${id}/recommendations`);
        setRecommendations((current) => ({ ...current, [id]: resources }));
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa tải được điểm.");
    }
  }

  return <div className="submission-form">
    <h3>Nộp bài</h3>
    {loading && <p role="status">Đang tải lượt nộp…</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {progress && <p role="status">{progress}</p>}
    {attempts.length > 0 && <ul>{attempts.map((attempt) => <li key={attempt.id}>
      Lượt {attempt.attempt_no} · Barem {attempt.version_no} · {attemptStatus(attempt)}
      <StatusSteps status={attempt.status} />
      {attempt.status === "returned" && attempt.return_reason && <p className="return-note">Lời nhắn: {attempt.return_reason}</p>}
      {attempt.files.length > 0 && <p className="muted small-note">
        {attempt.files.length} tệp · {attempt.files.reduce((sum, file) => sum + file.page_count, 0)} trang
      </p>}
      {attempt.files.length > 0 && <SubmittedPages token={token} attempt={attempt}
        pages={attempt.files.reduce((total, file) => total + file.page_count, 0)} />}
      {["queued", "grading", "review"].includes(attempt.status) && !expired && <div className="attempt-actions">
        <button type="button" className="secondary" disabled={busy} onClick={() => void withdraw(attempt)}>
          Thay bài đã nộp</button>
        <span className="muted">Được sửa khi bài chưa có điểm và còn hạn nộp.</span>
      </div>}
      {(attempt.status === "graded" || attempt.status === "approved") && !scores[attempt.id] && <p className="muted">
        <span className="spinner dark small" /> Đang tải kết quả…</p>}
      {scores[attempt.id] && <div className="result-panel">
        <p className="result-total" data-passed={scores[attempt.id].passed || undefined}>
          <span>{scores[attempt.id].status === "approved" ? "Điểm đã duyệt" : "Điểm tạm tính (chờ thầy cô duyệt)"}</span>
          <strong>{scores[attempt.id].total}</strong>
          <span>{scores[attempt.id].passed ? "Đạt" : "Chưa đạt"}</span>
        </p>
        {scores[attempt.id].feedback && <div className="result-feedback">
          <b>Lời nhắn của thầy cô</b>
          <p><MathText text={scores[attempt.id].feedback ?? ""} /></p>
        </div>}
        {!scores[attempt.id].reveal && <p className="muted">Barem chi tiết và đáp án sẽ hiện khi thầy cô duyệt bài (hoặc khi
          em hết lượt nộp, hết hạn nộp). Bây giờ em xem được bước nào đạt, bước nào chưa, và ôn lại công thức liên quan.</p>}
        {scores[attempt.id].reveal && <p className="muted">Dưới đây là barem từng bước, đáp án và công thức liên quan để em
          xem lại chỗ sai.</p>}
        <ol className="result-list">{scores[attempt.id].questions.map((question) =>
          <QuestionResultCard key={question.question_id} question={question} reveal={Boolean(scores[attempt.id].reveal)} />)}</ol>
        {recommendations[attempt.id]?.length > 0 && <>
          <p>Tài liệu ôn tập</p>
          <ResourceList token={token} items={recommendations[attempt.id]} />
        </>}
      </div>}
    </li>)}</ul>}
    <button type="button" className="secondary" disabled={loading || busy} onClick={() => void refresh()}>Cập nhật trạng thái nộp</button>
    {!loading && <p className="deadline-line" data-state={expired ? "closed" : overdue ? "late" : due - clock < 3600_000 ? "soon" : "open"} role="status">
      {expired ? `Đã hết hạn lúc ${new Date(dueAt).toLocaleString("vi-VN")}. Bài nộp sau hạn không được nhận.`
        : overdue ? "Đã quá hạn. Thầy/cô vẫn nhận bài nhưng bài sẽ ghi là nộp trễ và mất chuỗi đúng hạn."
        : `Còn ${remaining(due - clock)} để nộp (hạn ${new Date(dueAt).toLocaleString("vi-VN")}). Nộp đúng hạn để giữ chuỗi.`}
    </p>}
    {!loading && (expired ? null : usedAttempts >= maxAttempts ? <p>Đã dùng hết lượt nộp.</p> :
      <form onSubmit={(event) => void submit(event)}>
        <fieldset disabled={busy || preparing}>
          <legend>Ảnh hoặc PDF bài làm</legend>
          <details className="capture-tips">
            <summary>Cách chụp bài rõ nét</summary>
            <ul>
              <li>Đặt bài trên mặt bàn tối màu, chụp thẳng từ trên xuống, tờ giấy nằm trọn trong khung.</li>
              <li>Chụp ở chỗ sáng, tắt đèn flash, không để bóng tay hoặc điện thoại che chữ.</li>
              <li>Chạm vào chữ trên màn hình để lấy nét, giữ máy yên rồi mới bấm chụp.</li>
              <li>Mỗi trang một ảnh, chụp theo đúng thứ tự trang. Viết bằng bút mực đậm, ghi rõ “Câu 1”, “Câu 2”…</li>
            </ul>
          </details>
          <label>Chụp ảnh bài làm<input type="file" accept="image/*" capture="environment" onChange={(event) => void choose(event)} /></label>
          <label>Chọn ảnh hoặc PDF<input type="file" accept={ACCEPT} multiple onChange={(event) => void choose(event)} /></label>
          <input ref={retakeInput} type="file" accept="image/*" capture="environment" hidden aria-hidden="true" tabIndex={-1}
            onChange={(event) => void choose(event)} />
          {preparing && <p role="status">Đang chuẩn bị và kiểm tra ảnh…</p>}
          {files.length > 0 && <ol>{files.map((item, index) => <li key={item.id} className="submission-file" data-verdict={item.quality?.verdict}>
            <div>Trang {index + 1} · {item.file.name}{item.uploadId && " · Đã tải lên"}</div>
            <FilePreview file={item.file} />
            <QualityNote quality={item.quality} />
            {item.quality?.verdict === "bad" && <label className="check-label">
              <input type="checkbox" checked={Boolean(item.accepted)} onChange={(event) => setFiles((current) =>
                current.map((selected) => selected.id === item.id ? { ...selected, accepted: event.target.checked } : selected))} />
              Em xác nhận chữ trong ảnh vẫn đọc được và muốn gửi ảnh này.
            </label>}
            <div className="submission-file-actions">
              {item.file.type !== "application/pdf" && !item.uploadId && <>
                <button type="button" className="secondary" onClick={() => retake(item.id)}>Chụp lại trang {index + 1}</button>
                <button type="button" className="secondary" onClick={() => void rotate(item)}>Xoay 90°</button>
              </>}
              {index > 0 && <button type="button" className="secondary" onClick={() => move(index, -1)}>Đưa lên</button>}
              {index < files.length - 1 && <button type="button" className="secondary" onClick={() => move(index, 1)}>Đưa xuống</button>}
              <button type="button" className="secondary" onClick={() => setFiles(files.filter((file) => file.id !== item.id))}>Bỏ trang {index + 1}</button>
            </div>
          </li>)}</ol>}
          {blocked && <p className="form-error" role="alert">Có ảnh chưa đạt. Hãy chụp lại, hoặc đánh dấu xác nhận vẫn gửi ảnh đó.</p>}
        </fieldset>
        <button className="submission-send" disabled={busy || preparing || files.length === 0 || blocked}>
          {busy ? "Đang gửi bài…" : "Nộp bài"}
        </button>
      </form>)}
  </div>;
}
