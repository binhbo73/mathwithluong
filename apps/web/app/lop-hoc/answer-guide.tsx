"use client";

/**
 * Mẫu trình bày bài làm, xem ngay trên màn hình (không cần máy in). Học sinh làm trên giấy thường theo đúng mẫu:
 * mỗi câu bắt đầu bằng "Câu k:", trắc nghiệm ghi chữ cái, tự luận mỗi bước một dòng và có câu kết luận.
 * Bài trình bày đúng mẫu giúp máy chấm biết đoạn nào là câu nào và tìm đúng từng bước của barem.
 */

type GuideQuestion = { prompt_md: string; max_score: string | number };
type Kind = "choice" | "true-false" | "essay";

export function questionKind(prompt: string): Kind {
  const options = prompt.match(/^\s*[A-D]\s*[.)]/gm)?.length ?? 0;
  if (options >= 2) return "choice";
  const parts = prompt.match(/^\s*[a-d]\s*\)/gm)?.length ?? 0;
  if (parts >= 2 && /đúng/i.test(prompt) && /sai/i.test(prompt)) return "true-false";
  return "essay";
}

function subparts(prompt: string): string[] {
  const found = prompt.match(/^\s*(\d|[a-d])\s*\)/gm) ?? [];
  return [...new Set(found.map((item) => item.trim()))].slice(0, 4);
}

function SampleLines({ index, question }: { index: number; question: GuideQuestion }) {
  const kind = questionKind(question.prompt_md);
  const head = `Câu ${index + 1}:`;
  if (kind === "choice") return <p className="hand-line"><b>{head}</b> C</p>;
  if (kind === "true-false") return <p className="hand-line hand-options"><b>{head}</b>
    <span>a) Đúng</span><span>b) Sai</span><span>c) Đúng</span><span>d) Đúng</span>
  </p>;
  const parts = subparts(question.prompt_md);
  if (parts.length) return <>
    <p className="hand-line"><b>{head}</b></p>
    {parts.slice(0, 2).map((part) => <div key={part}>
      <p className="hand-line indent"><b>{part}</b> (bước 1) …………… = ……………</p>
      <p className="hand-line indent">(bước 2) …………… = ……………</p>
      <p className="hand-line indent">Vậy ……………</p>
    </div>)}
  </>;
  return <>
    <p className="hand-line"><b>{head}</b> (bước 1) …………… = ……………</p>
    <p className="hand-line indent">(bước 2) ⇔ …………… = ……………</p>
    <p className="hand-line indent">Vậy ……………</p>
  </>;
}

export function AnswerGuide({ questions, open }: { questions: GuideQuestion[]; open?: boolean }) {
  const kinds = questions.map((question) => questionKind(question.prompt_md));
  const shown = questions.map((question, index) => ({ question, index }))
    // Mẫu gọn: tối đa 2 câu mỗi dạng.
    .filter(({ index }) => kinds.slice(0, index).filter((kind) => kind === kinds[index]).length < 2);
  return <details className="answer-guide" open={open}>
    <summary>Mẫu trình bày bài làm trên giấy</summary>
    <div className="answer-guide-body">
      <ul className="answer-rules">
        <li>Làm trên giấy thường. Đầu mỗi câu ghi rõ <b>“Câu 1:”, “Câu 2:”…</b> đúng số câu trong đề, các câu cách nhau một dòng.</li>
        {kinds.includes("choice") && <li>Trắc nghiệm: mỗi câu một dòng, ghi chữ cái đáp án, ví dụ <b>Câu 1: C</b>.</li>}
        {kinds.includes("true-false") && <li>Đúng/sai: ghi từng ý, ví dụ <b>a) Đúng b) Sai</b>.</li>}
        {kinds.includes("essay") && <li>Tự luận: <b>mỗi bước một dòng</b>, ghi ý nhỏ 1), 2) hoặc a), b) nếu đề có, cuối bài có câu <b>“Vậy …”</b>.</li>}
        <li>Viết bằng bút mực đậm, chữ to rõ, chừa lề. Viết sai thì gạch một nét rồi viết lại bên cạnh, không tô đè.</li>
        <li>Hình vẽ vẽ rõ và ghi tên các điểm. Ghi <b>“Trang 1/2”</b> ở góc dưới mỗi trang.</li>
      </ul>
      <div className="hand-paper" aria-label="Mẫu trang bài làm">
        <p className="hand-line muted">Họ tên: Nguyễn Văn A — Lớp 9A</p>
        {shown.map(({ question, index }) => <div key={index} className="hand-question">
          <SampleLines index={index} question={question} />
        </div>)}
        <p className="hand-line page-label">Trang 1/2</p>
      </div>
    </div>
  </details>;
}
