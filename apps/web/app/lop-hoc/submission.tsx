"use client";

import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { request, saveDownload } from "./request";
import { ResourceList, type Resource } from "./resources";

type Attempt = {
  id: string; attempt_no: number; version_no: number; status: string;
  queue_status?: "pending" | "dispatched"; submitted_at: string | null;
  files: { id: string; page_count: number }[];
};
type Upload = { id: string; upload_url: string; mime: string };
type Score = {
  total: string; passed: boolean; status: "graded" | "approved";
  questions: { question_id: string; position: number; score: string; maximum: string }[];
};
type Selected = { id: string; file: File; uploadId?: string };
type Props = {
  token: string; assignmentId: string; maxAttempts: number; allowLate: boolean; dueAt: string;
};

const MAX_FILE_BYTES = 10 * 1024 * 1024;
const MAX_TOTAL_BYTES = 40 * 1024 * 1024;
const FORMATS = ["image/jpeg", "image/png", "application/pdf"];

function attemptStatus(attempt: Attempt) {
  switch (attempt.status) {
    case "draft": return "Đang soạn";
    case "grading": return "Đang đọc và đối chiếu bài";
    case "review": return "Đang chờ giáo viên duyệt";
    case "graded": return "Có điểm tạm tính";
    case "approved": return "Đã duyệt điểm";
    default: return attempt.queue_status === "dispatched"
      ? "Đã nộp, đã chuyển hàng đợi chấm" : "Đã nộp, đang chờ chuyển chấm";
  }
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

export function Submission({ token, assignmentId, maxAttempts, allowLate, dueAt }: Props) {
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [files, setFiles] = useState<Selected[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [scores, setScores] = useState<Record<string, Score>>({});
  const [recommendations, setRecommendations] = useState<Record<string, Resource[]>>({});
  const requestId = useRef<string>(null);
  const activeSubmissionId = useRef<string>(null);
  const path = `/submissions?assignment_id=${assignmentId}`;

  useEffect(() => {
    let active = true;
    request<Attempt[]>(token, path)
      .then((rows) => { if (active) setAttempts(rows); })
      .catch((failure: Error) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [path, token]);

  function choose(event: ChangeEvent<HTMLInputElement>) {
    const chosen = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!chosen.length) return;
    setError("");
    if (chosen.some((file) => !FORMATS.includes(file.type) || file.size === 0 || file.size > MAX_FILE_BYTES)) {
      setError("Chỉ nhận ảnh JPEG, PNG và PDF, kích thước tối đa 10 MiB mỗi tệp.");
      return;
    }
    const selection = [...files, ...chosen.map((file) => ({ file, id: crypto.randomUUID() }))];
    if (selection.length > 10 || selection.reduce((total, item) => total + item.file.size, 0) > MAX_TOTAL_BYTES) {
      setError("Một bài được chọn tối đa 10 tệp và 40 MiB.");
      return;
    }
    setFiles(selection);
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
    if (busy || files.length === 0) return;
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

  const usedAttempts = attempts.filter((attempt) => attempt.status !== "draft").length;
  const expired = !allowLate && Date.now() > new Date(dueAt).getTime();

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

  async function downloadPage(attempt: Attempt, page: number) {
    setError("");
    try {
      const response = await fetch(`/api/backend/submissions/${attempt.id}/pages/${page}`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error("Không tải được trang bài.");
      saveDownload(await response.blob(), `bai-nop-${attempt.attempt_no}-trang-${page}.jpg`);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Không tải được trang bài.");
    }
  }

  return <div className="submission-form">
    <h3>Nộp bài</h3>
    {loading && <p role="status">Đang tải lượt nộp…</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {progress && <p role="status">{progress}</p>}
    {attempts.length > 0 && <ul>{attempts.map((attempt) => <li key={attempt.id}>
      Lượt {attempt.attempt_no} · Barem {attempt.version_no} · {attemptStatus(attempt)}
      {attempt.files.length > 0 && <> · {attempt.files.length} tệp, {attempt.files.reduce((sum, file) => sum + file.page_count, 0)} trang</>}
      {attempt.files.length > 0 && <details>
        <summary>Tải trang bài đã nộp</summary>
        <ul>{Array.from({ length: attempt.files.reduce((total, file) => total + file.page_count, 0) }, (_, index) =>
          <li key={index}>
            <button type="button" className="secondary" onClick={() => void downloadPage(attempt, index + 1)}>
              Tải trang {index + 1}
            </button>
          </li>,
        )}</ul>
      </details>}
      {(attempt.status === "graded" || attempt.status === "approved") && !scores[attempt.id] && <div>
        <button type="button" className="secondary" onClick={() => void viewResult(attempt.id)}>Xem điểm lượt {attempt.attempt_no}</button>
      </div>}
      {scores[attempt.id] && <div>
        <p>{scores[attempt.id].status === "approved" ? "Điểm đã duyệt" : "Điểm tạm tính"} {scores[attempt.id].total} · {scores[attempt.id].passed ? "Đạt" : "Chưa đạt"}</p>
        <ol>{scores[attempt.id].questions.map((question) => <li key={question.question_id}>
          Câu {question.position} · {question.score}/{question.maximum}
        </li>)}</ol>
        {recommendations[attempt.id]?.length > 0 && <>
          <p>Tài liệu học lại</p>
          <ResourceList token={token} items={recommendations[attempt.id]} />
        </>}
      </div>}
    </li>)}</ul>}
    <button type="button" className="secondary" disabled={loading || busy} onClick={() => void refresh()}>Cập nhật trạng thái nộp</button>
    {!loading && (expired ? <p>Đã hết hạn nộp.</p> : usedAttempts >= maxAttempts ? <p>Đã dùng hết lượt nộp.</p> :
      <form onSubmit={(event) => void submit(event)}>
        <fieldset disabled={busy}>
          <legend>Ảnh hoặc PDF bài làm</legend>
          <label>Chụp ảnh bài làm<input type="file" accept="image/jpeg,image/png" capture="environment" onChange={choose} /></label>
          <label>Chọn ảnh hoặc PDF<input type="file" accept={FORMATS.join(",")} multiple onChange={choose} /></label>
          {files.length > 0 && <ol>{files.map((item, index) => <li key={item.id} className="submission-file">
            <div>{item.file.name}{item.uploadId && " · Đã tải lên"}</div>
            <FilePreview file={item.file} />
            <div>
              {index > 0 && <button type="button" className="secondary" onClick={() => {
                const ordered = [...files];
                [ordered[index - 1], ordered[index]] = [ordered[index], ordered[index - 1]];
                setFiles(ordered);
              }}>Đưa tệp {index + 1} lên</button>}
              <button type="button" className="secondary" onClick={() => setFiles(files.filter((file) => file.id !== item.id))}>Bỏ tệp {index + 1}</button>
            </div>
          </li>)}</ol>}
        </fieldset>
        <button disabled={busy || files.length === 0}>Gửi bài</button>
      </form>)}
  </div>;
}
