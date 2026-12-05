"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Icon } from "../icons";
import { Tabs } from "./ui";

type Loaded = { url: string; image: boolean } | { error: string } | null;

/** Tệp gốc (PDF, ảnh, hoặc Word/Excel máy chủ đã đổi sang PDF) hiển thị ngay trên trang, kèm nút mở toàn màn hình. */
export function OriginalFile({ token, src, title, onError }: {
  token: string; src: string; title: string; onError?: (message: string) => void;
}) {
  const [loaded, setLoaded] = useState<Loaded>(null);
  useEffect(() => {
    let url = "";
    let cancelled = false;
    setLoaded(null);
    fetch(`/api/backend${src}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) {
          const body = await response.json().catch(() => null) as { detail?: string } | null;
          throw new Error(typeof body?.detail === "string" ? body.detail : "Chưa mở được tệp gốc.");
        }
        const blob = await response.blob();
        url = URL.createObjectURL(blob);
        if (!cancelled) setLoaded({ url, image: blob.type.startsWith("image/") });
      })
      .catch((failure: Error) => {
        if (cancelled) return;
        setLoaded({ error: failure.message });
        onError?.(failure.message);
      });
    return () => { cancelled = true; if (url) URL.revokeObjectURL(url); };
    // onError chỉ để báo lỗi, không cần tải lại khi hàm đổi.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src, token]);

  if (loaded === null) return <p className="muted"><span className="spinner dark small" /> Đang mở {title.toLowerCase()}…</p>;
  if ("error" in loaded) return <p className="muted">{loaded.error}</p>;
  return <div className="original-file">
    <a className="action secondary small original-open" href={loaded.url} target="_blank" rel="noopener noreferrer">
      <Icon name="file" width={16} height={16} />Mở toàn màn hình</a>
    {loaded.image
      // eslint-disable-next-line @next/next/no-img-element
      ? <img className="source-frame image" src={loaded.url} alt={title} />
      : <iframe className="source-frame" src={loaded.url} title={title} />}
  </div>;
}

type View = "goc" | "chu";

/**
 * Đề bài cho học sinh: mặc định là tệp đề gốc giáo viên tải lên (đúng như bản in: công thức, hình vẽ, bảng),
 * kèm thẻ "Đề dạng chữ" là các câu đã tách. Bài không có tệp gốc thì chỉ hiện đề dạng chữ.
 */
export function SourceView({ token, assignmentId, hasSource, children }: {
  token: string; assignmentId: string; hasSource: boolean; children: ReactNode;
}) {
  const [view, setView] = useState<View>(hasSource ? "goc" : "chu");
  if (!hasSource) return <>{children}</>;
  return <div className="source-view">
    <Tabs<View> label="Cách xem đề" value={view} onChange={setView}
      items={[{ id: "goc", label: "Đề gốc của thầy cô" }, { id: "chu", label: "Đề dạng chữ" }]} />
    {view === "goc"
      ? <OriginalFile token={token} src={`/assignments/${assignmentId}/source`} title="Đề bài gốc" onError={() => setView("chu")} />
      : children}
  </div>;
}
