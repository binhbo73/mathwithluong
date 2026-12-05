"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../icons";
import { uploadFile, uploadForBlob } from "./request";

type Preview = { kind: "pdf" | "image" | "text" | "table"; text: string; rows: string[][] | null; truncated: boolean };
type Block = { number: number | null; lines: string[] };

const IMAGE = /\.(png|jpe?g|gif|webp|bmp|avif|svg)$/i;
// Cùng danh sách với máy chủ (document_render.OFFICE_TYPES): đổi sang PDF để xem giống hệt bản gốc.
const OFFICE = /\.(docx?|docm|dotx?|odt|rtf|pptx?|ppsx?|odp|xlsx?|xlsm|ods)$/i;
// Cùng quy ước với máy chủ (QUESTION_HEAD): “Câu 3.”, “Bài 3:”, “- Câu 3)”…
const HEAD = /^\s*(?:[-*•]\s*)?(?:câu|cau|bài|bai|question|q)\s*(\d{1,3})\b/i;
const CELL_NUMBER = /^\s*(?:câu|cau|bài|bai)?\s*(\d{1,3})\s*[.:)]?\s*$/i;

function localKind(file: File): "pdf" | "image" | null {
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) return "pdf";
  if ((file.type.startsWith("image/") && !/hei[cf]/i.test(file.type)) || IMAGE.test(file.name)) return "image";
  return null;
}

function blocksOf(text: string): Block[] {
  const blocks: Block[] = [{ number: null, lines: [] }];
  const seen = new Set<number>();
  for (const line of text.split(/\r?\n/)) {
    const head = HEAD.exec(line);
    const number = head ? Number(head[1]) : null;
    // Chỉ đánh dấu lần xuất hiện đầu tiên: “Câu 3” trong phần đáp án cuối tệp không lấy mất vị trí của đề.
    if (number !== null && !seen.has(number)) {
      seen.add(number);
      blocks.push({ number, lines: [line] });
    } else {
      blocks[blocks.length - 1].lines.push(line);
    }
  }
  return blocks.filter((block) => block.lines.some((line) => line.trim()));
}

function rowNumber(row: string[]): number | null {
  for (const cell of row.slice(0, 2)) {
    const match = CELL_NUMBER.exec(cell);
    if (match) return Number(match[1]);
  }
  return null;
}

/** Tệp gốc giáo viên tải lên, đặt cạnh bộ đề để so từng câu. PDF, ảnh và tài liệu văn phòng (dựng thành PDF) hiển thị nguyên bản; khi không dựng được thì hiện nội dung chữ/bảng. */
export function SourcePreview({ file, token, focus }: { file: File; token: string; focus: number | null }) {
  const kind = localKind(file);
  const office = !kind && OFFICE.test(file.name);
  const [url, setUrl] = useState<string | null>(null);
  const [rendered, setRendered] = useState<string | null>(null);
  const [rendering, setRendering] = useState(false);
  const [renderNote, setRenderNote] = useState("");
  const [view, setView] = useState<"original" | "text">("original");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const scroller = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!kind) { setUrl(null); return; }
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file, kind]);

  // Word, PowerPoint, Excel: máy chủ dựng bản PDF giữ nguyên công thức MathType, bảng và hình.
  useEffect(() => {
    setRendered(null);
    setRenderNote("");
    setView("original");
    if (!office) return;
    const controller = new AbortController();
    let objectUrl: string | null = null;
    setRendering(true);
    uploadForBlob(token, "/imports/render", file, controller.signal)
      .then((blob) => { objectUrl = URL.createObjectURL(blob); setRendered(objectUrl); })
      .catch((failure: Error) => {
        if (controller.signal.aborted) return;
        setView("text");
        setRenderNote(`${failure.message}. Đang hiện phần chữ rút ra, công thức dạng ảnh có thể bị thiếu.`);
      })
      .finally(() => { if (!controller.signal.aborted) setRendering(false); });
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file, office]);

  const wantText = !kind && (!office || view === "text");
  useEffect(() => {
    if (!wantText || preview) return;
    let current = true;
    setError("");
    uploadFile<Preview>(token, "/imports/preview", file)
      .then((result) => { if (current) setPreview(result); })
      .catch((failure: Error) => { if (current) setError(failure.message); });
    return () => { current = false; };
    // Chỉ đọc lại khi đổi tệp, không phải khi phiên làm mới mã đăng nhập.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file, wantText, preview]);

  useEffect(() => { setPreview(null); setError(""); }, [file]);

  const blocks = useMemo(() => preview?.kind === "text" ? blocksOf(preview.text) : [], [preview]);

  useEffect(() => {
    const box = scroller.current;
    if (!box || focus === null) return;
    const target = box.querySelector<HTMLElement>(`[data-number="${focus}"]`);
    if (target) box.scrollTo({ top: Math.max(0, target.offsetTop - 12), behavior: "smooth" });
  }, [focus, blocks, preview, view]);

  const openUrl = url ?? (office && view === "original" ? rendered : null);
  const head = <div className="source-head">
    <Icon name="file" width={16} height={16} /><span className="source-name" title={file.name}>{file.name}</span>
    {office && rendered && <div className="segmented mini" role="radiogroup" aria-label="Cách xem tệp gốc">
      <button type="button" role="radio" aria-checked={view === "original"} onClick={() => setView("original")}>Bản gốc</button>
      <button type="button" role="radio" aria-checked={view === "text"} onClick={() => setView("text")}>Chữ rút ra</button>
    </div>}
    {openUrl && <a className="source-open" href={openUrl} target="_blank" rel="noreferrer">Mở tab mới</a>}
  </div>;

  if (kind === "pdf" && url) {
    return <div className="source-preview">{head}
      <iframe className="source-frame" src={`${url}#view=FitH`} title={`Tệp gốc ${file.name}`} />
    </div>;
  }
  if (kind === "image" && url) {
    return <div className="source-preview">{head}
      <div className="source-scroll">{/* eslint-disable-next-line @next/next/no-img-element */}
        <img className="source-image" src={url} alt={`Tệp gốc ${file.name}`} /></div>
    </div>;
  }
  if (office && view === "original") {
    return <div className="source-preview">{head}
      {rendered ? <iframe className="source-frame" src={`${rendered}#view=FitH`} title={`Bản gốc ${file.name}`} />
        : <div className="source-scroll"><p className="source-message">
          <span className="spinner dark" />{rendering ? "Đang dựng bản gốc (giữ nguyên công thức, bảng, hình)…" : "Đang mở tệp…"}</p></div>}
    </div>;
  }
  return <div className="source-preview">{head}
    <div className="source-scroll" ref={scroller}>
      {renderNote && <p className="source-message source-note" role="status">{renderNote}</p>}
      {error ? <p className="source-message" role="alert">{error}</p>
        : !preview ? <p className="source-message"><span className="spinner dark" />Đang mở tệp…</p>
        : preview.kind === "table" && preview.rows ? <table className="source-table">
          <tbody>{preview.rows.map((row, index) => {
            const number = index > 0 ? rowNumber(row) : null;
            return <tr key={index} data-number={number ?? undefined} data-active={number !== null && number === focus || undefined}>
              {row.map((cell, cellIndex) => index === 0 ? <th key={cellIndex}>{cell}</th> : <td key={cellIndex}>{cell}</td>)}
            </tr>;
          })}</tbody>
        </table>
        : <div className="source-text">
          {blocks.map((block, index) => <div key={index} className="source-block" data-number={block.number ?? undefined}
            data-active={block.number !== null && block.number === focus || undefined}>{block.lines.join("\n")}</div>)}
        </div>}
      {preview?.truncated && <p className="source-message">Tệp rất dài, chỉ hiện phần đầu.</p>}
    </div>
  </div>;
}
