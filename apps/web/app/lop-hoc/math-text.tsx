"use client";

import katex from "katex";
import "katex/dist/katex.min.css";
import { memo, useMemo } from "react";

type Piece = { math: false; text: string } | { math: true; text: string; display: boolean };
type Rendered = { math: false; text: string } | { math: true; text: string; display: boolean; html: string | null };

// $$…$$, \[…\], \(…\) và $…$ (không nhận "$ " hay " $" để tránh nhầm với ký hiệu tiền).
const PATTERN = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$(?!\s)((?:\\\$|[^$\n])+?)(?<!\s)\$(?!\d)/g;

export function splitMath(source: string): Piece[] {
  const pieces: Piece[] = [];
  let last = 0;
  for (const match of source.matchAll(PATTERN)) {
    const start = match.index ?? 0;
    if (start > last) pieces.push({ math: false, text: source.slice(last, start) });
    const [, block, bracket, paren, inline] = match;
    pieces.push({ math: true, text: block ?? bracket ?? paren ?? inline, display: block !== undefined || bracket !== undefined });
    last = start + match[0].length;
  }
  if (last < source.length) pieces.push({ math: false, text: source.slice(last) });
  return pieces;
}

function render(piece: Extract<Piece, { math: true }>): string | null {
  // KaTeX luôn in cảnh báo "No character metrics" cho chữ có dấu tiếng Việt trong \text{…}. Chữ vẫn hiện đúng bằng
  // phông dự phòng, nên chỉ bỏ đúng cảnh báo này cho đỡ rác log.
  const warn = console.warn;
  console.warn = (...args: unknown[]) => {
    if (typeof args[0] === "string" && args[0].startsWith("No character metrics")) return;
    warn(...args);
  };
  try {
    return katex.renderToString(piece.text, {
      displayMode: piece.display, throwOnError: true, strict: "ignore", trust: false, maxSize: 20, maxExpand: 200,
    });
  } catch {
    return null;
  } finally {
    console.warn = warn;
  }
}

// Chữ thừa của tệp gốc (giống apps/api/set_import.py): tiêu đề câu lặp lại ở đầu đề, chân trang, tên trang web.
const HEAD = /^\s*Câu\s*\d+\s*(?:\([^)\n]*\))?\s*[.:)]?\s*(?:\([^)\n]*điểm[^)\n]*\)\s*[.:]?)?\s*/i;
const NOISE = /^\s*(?:trang\s*\d+(?:\s*\/\s*\d+)?|(?:www\.)?[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|vn|edu)(?:\.vn)?\/?|-*\s*-\s*hết\s*-\s*-*|phần\s*\d+\s*\([^)]*điểm\).*|[IVX]{1,4}\.\s*(?:trắc nghiệm|tự luận).*|đáp án\s*:\s*[.…_\s]{3,})\s*$/i;

/** Đề một câu đã bỏ chữ thừa của tệp gốc (cho cả bộ đề nhập trước khi máy chủ tự dọn). */
export function cleanPrompt(text: string): string {
  const lines = text.replace(HEAD, "").split("\n").filter((line) => !NOISE.test(line));
  return lines.join("\n").replace(/\n{3,}/g, "\n\n").trim() || text;
}

/**
 * Dòng bài làm AI chép lại mà quên bọc công thức trong $…$ (ví dụ "\Leftrightarrow x = 2" hay "x^2 - 5x + 6 = 0"):
 * dòng không có chữ tiếng Việt nhưng có lệnh LaTeX hoặc mũ/chỉ số thì coi cả dòng là công thức.
 */
function wrapBareMath(line: string): string {
  const text = line.trim();
  if (!text || text.includes("$") || /\\\(|\\\[/.test(text)) return line;
  if (/[À-ỹ]/.test(text) || /[a-zA-Z]{4,}/.test(text.replace(/\\[a-zA-Z]+/g, ""))) return line;
  return /\\[a-zA-Z]+|[\^_]/.test(text) ? `$${text}$` : line;
}

/** Bài làm máy đọc được: giữ từng dòng, vẽ công thức, tô chỗ máy không đọc được [?]. */
export function TranscriptText({ text }: { text: string }) {
  const lines = text.split("\n");
  return <div className="transcript-body">{lines.map((line, index) => <div key={index} className="transcript-line">
    {line.split("[?]").map((part, at) => <span key={at}>
      {at > 0 && <mark className="unreadable" title="Máy không đọc được chỗ này">[?]</mark>}
      {part && <MathText text={wrapBareMath(part)} />}
    </span>)}
    {!line && <br />}
  </div>)}</div>;
}

/** Đề một câu: đã dọn chữ thừa và vẽ công thức. */
export function PromptText({ text }: { text: string }) {
  return <MathText text={cleanPrompt(text)} />;
}

/** Văn bản đề toán: giữ xuống dòng, công thức LaTeX được KaTeX vẽ; công thức lỗi thì hiện nguyên văn. */
export const MathText = memo(function MathText({ text, className }: { text: string; className?: string }) {
  const pieces = useMemo(() => splitMath(text).map((piece): Rendered =>
    piece.math ? { math: true, text: piece.text, display: piece.display, html: render(piece) }
      : { math: false, text: piece.text }), [text]);
  return <span className={`math-text${className ? ` ${className}` : ""}`}>
    {pieces.map((piece, index) => !piece.math ? <span key={index}>{piece.text}</span>
      : piece.html === null ? <code key={index} className="math-error" title="Công thức chưa đúng cú pháp LaTeX">{piece.text}</code>
      : <span key={index} className={piece.display ? "math-display" : "math-inline"} dangerouslySetInnerHTML={{ __html: piece.html }} />)}
  </span>;
});
