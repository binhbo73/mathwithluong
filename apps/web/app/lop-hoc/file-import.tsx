"use client";

import { useId, useRef, useState, type DragEvent } from "react";
import { Icon } from "../icons";

type Props = {
  title: string;
  hint: string;
  disabled?: boolean;
  busy?: boolean;
  templates?: { href: string; label: string }[];
  onFile: (file: File) => void;
};

/** Ô kéo-thả hoặc chọn tệp; nhận mọi định dạng, máy chủ sẽ tự nhận dạng. */
export function FileImport({ title, hint, disabled, busy, templates, onFile }: Props) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [name, setName] = useState("");

  function pick(file: File | undefined) {
    if (!file || disabled) return;
    setName(file.name);
    onFile(file);
    if (input.current) input.current.value = "";
  }

  function drop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    pick(event.dataTransfer.files[0]);
  }

  return <div className="file-import">
    <label htmlFor={id} className="dropzone" data-dragging={dragging || undefined} data-busy={busy || undefined}
      aria-disabled={disabled || undefined}
      onDragOver={(event) => { event.preventDefault(); if (!disabled) setDragging(true); }}
      onDragLeave={() => setDragging(false)} onDrop={drop}>
      <span className="dropzone-icon">{busy ? <span className="spinner" /> : <Icon name="upload" width={22} height={22} />}</span>
      <span className="dropzone-text">
        <strong>{busy ? `Đang đọc ${name}…` : title}</strong>
        <span>{name && !busy ? name : hint}</span>
        {!busy && !disabled && <span className="dropzone-action">{name ? "Đổi tệp" : "Chọn tệp"}</span>}
      </span>
      <input ref={input} id={id} type="file" disabled={disabled} onChange={(event) => pick(event.target.files?.[0])} />
    </label>
    {templates && <div className="file-templates" role="group" aria-label="Tệp mẫu">
      {templates.map((template) => <a key={template.href} href={template.href} download>
        <Icon name="download" width={14} height={14} />{template.label}</a>)}
    </div>}
  </div>;
}

/** Danh sách cảnh báo sau khi nhập tệp. */
export function ImportReport({ summary, warnings, onClose }: { summary: string; warnings: string[]; onClose: () => void }) {
  return <div className="import-report" role="status">
    <div className="import-report-head">
      <Icon name="check" /><strong>{summary}</strong>
      <button type="button" className="icon-button" aria-label="Đóng" onClick={onClose}><Icon name="close" width={16} height={16} /></button>
    </div>
    {warnings.length > 0 && <ul>{warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>}
    <p className="muted">Kiểm tra lại nội dung bên dưới trước khi lưu.</p>
  </div>;
}
