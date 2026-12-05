"use client";

import { MathText, TranscriptText } from "./math-text";

export type StudyNotes = {
  formulas: { name: string; latex: string; note: string }[];
  concepts: string[];
  mistakes: string[];
  advanced: string;
};
export type ItemResult = {
  code: string; points: string; required: boolean; status: "met" | "not_met" | "uncertain"; description: string | null;
};
export type QuestionResult = {
  question_id: string; position: number; score: string; maximum: string;
  transcript?: string | null; items?: ItemResult[]; answer_key?: string | null; study_notes?: StudyNotes | null;
  /** Nhận xét, hướng dẫn của thầy cô cho câu này (khi đã duyệt). */
  comment?: string | null;
};

const mark = { met: "✓", not_met: "✗", uncertain: "?" } as const;
const label = { met: "Đạt", not_met: "Chưa đạt", uncertain: "Chờ thầy cô xem" } as const;

/** Công thức và kiến thức liên quan do AI soạn sẵn khi giáo viên tải bộ đề lên. */
export function StudyNotesView({ notes }: { notes: StudyNotes }) {
  return <div className="study-notes">
    {notes.formulas.length > 0 && <>
      <h5>Công thức cần nhớ</h5>
      <ul className="formula-list">{notes.formulas.map((formula, index) => <li key={index}>
        {formula.name && <strong>{formula.name}</strong>}
        <MathText className="formula" text={`$${formula.latex}$`} />
        {formula.note && <span className="muted"><MathText text={formula.note} /></span>}
      </li>)}</ul>
    </>}
    {notes.concepts.length > 0 && <>
      <h5>Kiến thức cần nắm</h5>
      <ul>{notes.concepts.map((item, index) => <li key={index}><MathText text={item} /></li>)}</ul>
    </>}
    {notes.mistakes.length > 0 && <>
      <h5>Lỗi hay gặp</h5>
      <ul>{notes.mistakes.map((item, index) => <li key={index}><MathText text={item} /></li>)}</ul>
    </>}
    {notes.advanced && <>
      <h5>Nâng cao</h5>
      <p><MathText text={notes.advanced} /></p>
    </>}
  </div>;
}

/** Kết quả một câu: điểm, từng bước barem đạt/chưa đạt, bài làm máy đọc được và phần ôn tập. */
export function QuestionResultCard({ question, reveal }: { question: QuestionResult; reveal: boolean }) {
  const full = Number(question.score) >= Number(question.maximum);
  return <li className="result-question" data-full={full || undefined}>
    <header>
      <strong>Câu {question.position}</strong>
      <span className="result-score">{question.score}/{question.maximum} điểm</span>
    </header>
    {question.items && question.items.length > 0 && <ol className="result-items">
      {question.items.map((item, index) => <li key={item.code} data-status={item.status}>
        <span className="result-mark" aria-hidden="true">{mark[item.status]}</span>
        <span>{item.description ? <MathText text={item.description} /> : `Bước ${index + 1}`}
          {item.required && <em> · bắt buộc</em>}</span>
        <span className="result-points">{item.status === "met" ? item.points : "0"}/{item.points}đ · {label[item.status]}</span>
      </li>)}
    </ol>}
    {question.comment && <p className="result-comment"><b>Thầy cô nhận xét:</b> <MathText text={question.comment} /></p>}
    {reveal && question.answer_key && <p className="result-answer"><b>Đáp án:</b> <MathText text={question.answer_key} /></p>}
    {question.transcript && <details className="transcript">
      <summary>Máy đã đọc bài em như sau</summary>
      <TranscriptText text={question.transcript} />
      <p className="muted">Nếu máy đọc sai chữ của em, hãy báo thầy cô. Dấu [?] là chỗ máy không đọc được.</p>
    </details>}
    {question.study_notes ? <details className="study-notes-box" open={!full}>
      <summary>Công thức và kiến thức liên quan</summary>
      <StudyNotesView notes={question.study_notes} />
    </details> : <p className="muted small-note">Công thức và kiến thức liên quan đang được soạn, em quay lại xem sau nhé.</p>}
  </li>;
}
