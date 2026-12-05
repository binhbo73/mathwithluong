"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { Icon } from "../../../icons";
import { useData } from "../../data";
import { FileImport } from "../../file-import";
import { request } from "../../request";
import { useSession } from "../../session";
import { PageHeader, useToast } from "../../ui";

/** Gửi nguyên tệp lên máy chủ (giữ bản gốc); máy chủ phân tích ngầm sau khi lưu. */
async function sendSource(token: string, setId: string, kind: "questions" | "rubric", file: File) {
  const response = await fetch(`/api/backend/question-sets/${setId}/sources/${kind}?filename=${encodeURIComponent(file.name)}`, {
    method: "PUT",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": file.type || "application/octet-stream" },
    body: file,
    cache: "no-store",
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === "string" ? body.detail : `Chưa tải được ${file.name}. Hãy thử lại.`);
  }
}

/**
 * Tạo bộ đề chỉ cần tệp đề và tệp barem. Bấm Lưu là xong: máy chủ đọc tệp, tách câu và ghép barem
 * ở phía sau (thường 1–3 phút), giáo viên không phải chờ. Bộ đề sẵn sàng thì giao bài được ngay.
 */
export default function CreateQuestionSet() {
  const { token } = useSession();
  const { reloadSets } = useData();
  const { push } = useToast();
  const router = useRouter();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [questionFile, setQuestionFile] = useState<File | null>(null);
  const [rubricFile, setRubricFile] = useState<File | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!questionFile) { setError("Hãy chọn tệp đề."); return; }
    setError("");
    try {
      setBusy("Đang tạo bộ đề…");
      const created = await request<{ id: string }>(token, "/question-sets/imports", { title, description });
      setBusy(`Đang tải ${questionFile.name}…`);
      await sendSource(token, created.id, "questions", questionFile);
      if (rubricFile) {
        setBusy(`Đang tải ${rubricFile.name}…`);
        await sendSource(token, created.id, "rubric", rubricFile);
      }
      await request(token, `/question-sets/${created.id}/analyse`, {});
      await reloadSets();
      push({ tone: "success", title: "Đã lưu bộ đề",
        text: "Hệ thống đang phân tích đề và barem ở phía sau, xong sẽ tự chuyển sang “Sẵn sàng”." });
      router.push("/lop-hoc/bo-de");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Chưa lưu được bộ đề.");
      setBusy("");
    }
  }

  return <form className="form create-simple" onSubmit={(event) => void save(event)}>
    <PageHeader title="Tạo bộ đề" back={{ href: "/lop-hoc/bo-de", label: "Bộ đề" }}
      description="Tải tệp đề lên để hệ thống tách câu hỏi. Có thể đính kèm barem để chấm theo từng bước." />
    {error && <p className="form-error" role="alert">{error}</p>}

    <section className="card">
      <header className="card-head"><div><h2>Tệp đề và barem</h2>
        <p>Word, PDF, Excel, ảnh chụp, PowerPoint, TXT… Mỗi tệp tối đa 10 MB.</p></div></header>
      <div className="import-pair">
        <FileImport title="Tệp đề bài" hint="Bắt buộc · có thể kèm đáp án ở cuối tệp" disabled={Boolean(busy)}
          onFile={setQuestionFile} templates={[
            { href: "/mau/bo-de-mau.txt", label: "Mẫu văn bản" }, { href: "/mau/bo-de-mau.csv", label: "Mẫu Excel" },
          ]} />
        <FileImport title="Tệp barem / đáp án" hint="Nên có · điểm từng bước để chấm tự động" disabled={Boolean(busy)}
          onFile={setRubricFile} templates={[
            { href: "/mau/barem-mau.txt", label: "Mẫu văn bản" }, { href: "/mau/barem-mau.csv", label: "Mẫu Excel" },
          ]} />
      </div>
    </section>

    <section className="card">
      <header className="card-head"><div><h2>Thông tin <span className="optional">không bắt buộc</span></h2>
        <p>Để trống tên thì hệ thống lấy tên ghi trong tệp đề.</p></div></header>
      <label>Tên bộ đề<input value={title} maxLength={160} disabled={Boolean(busy)} placeholder="Ví dụ: Ôn tập cuối học kỳ I"
        onChange={(event) => setTitle(event.target.value)} /></label>
      <label>Mô tả<textarea value={description} maxLength={4000} rows={2} disabled={Boolean(busy)}
        onChange={(event) => setDescription(event.target.value)} /></label>
    </section>

    <div className="save-bar" role="region" aria-label="Lưu bộ đề">
      <p className="muted">{busy
        ? <span role="status">{busy}</span>
        : <Link href="/lop-hoc/bo-de/soan">Soạn và chỉnh từng câu</Link>}</p>
      <div className="save-actions">
        <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => router.push("/lop-hoc/bo-de")}>Huỷ</button>
        <button disabled={Boolean(busy) || !questionFile}>
          {busy ? <span className="spinner" /> : <Icon name="check" width={18} height={18} />}
          {busy ? "Đang tạo bộ đề…" : "Tạo bộ đề"}</button>
      </div>
    </div>
  </form>;
}
