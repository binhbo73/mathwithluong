"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Icon } from "../../icons";
import { request } from "../request";
import { useSession } from "../session";

type Report = {
  role: "teacher" | "student";
  generated_at: string;
  sections: { title: string; columns: string[]; rows: string[][] }[];
};

function ReportView() {
  const { token, user } = useSession();
  const params = useSearchParams();
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    request<Report>(token, "/me/report").then(setReport).catch((failure: Error) => setError(failure.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Mở từ menu "Tải PDF": tự mở hộp thoại in để lưu thành PDF.
  useEffect(() => {
    if (!report || params.get("in") !== "1") return;
    const timer = window.setTimeout(() => window.print(), 400);
    return () => window.clearTimeout(timer);
  }, [report, params]);

  return <main className="report-page">
    <div className="report-toolbar no-print">
      <Link href="/lop-hoc" className="back-link"><Icon name="chevron-left" width={16} height={16} />Về lớp học</Link>
      <div>
        <span className="muted">Để tải PDF, chọn “Lưu dưới dạng PDF” trong hộp thoại in.</span>
        <button type="button" onClick={() => window.print()} disabled={!report}><Icon name="print" />In hoặc lưu PDF</button>
      </div>
    </div>
    <article className="report-sheet">
      <header className="report-head">
        <div className="brand"><span className="brand-mark">∑</span>Học toán cùng anh Lương</div>
        <h1>Báo cáo dữ liệu của tôi</h1>
        <p className="report-meta"><span>{user.email}</span><span>{user.role === "teacher" ? "Giáo viên" : "Học sinh"}</span>
          {report && <time dateTime={report.generated_at}>Tạo lúc {new Date(report.generated_at).toLocaleString("vi-VN")}</time>}</p>
      </header>
      {error && <p className="form-error" role="alert">{error}</p>}
      {!report && !error && <p className="muted">Đang tạo báo cáo…</p>}
      {report?.sections.map((section) => <section key={section.title} className="report-section">
        <h2>{section.title} <span>({section.rows.length})</span></h2>
        {section.rows.length ? <div className="table-wrap"><table className="table-stacked" role="table" aria-label={section.title}>
          <thead role="rowgroup"><tr role="row">{section.columns.map((column) => <th role="columnheader" scope="col" key={column}>{column}</th>)}</tr></thead>
          <tbody role="rowgroup">{section.rows.map((row, index) => <tr role="row" key={index}>{row.map((cell, cellIndex) =>
            <td role="cell" data-label={cellIndex ? section.columns[cellIndex] : undefined} key={cellIndex}>{cell}</td>)}</tr>)}</tbody>
        </table></div> : <p className="muted">Chưa có dữ liệu.</p>}
      </section>)}
      <footer className="report-foot">Tài liệu được tạo tự động từ hệ thống. Chỉ chia sẻ với người có quyền xem.</footer>
    </article>
  </main>;
}

export default function Page() {
  return <Suspense fallback={null}><ReportView /></Suspense>;
}
