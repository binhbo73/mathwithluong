import Link from "next/link";

export default function Home() {
  return (
    <main>
      <header>Học toán cùng anh Lương</header>
      <article>
        <h1>Làm bài trên giấy.<br />Nhận phản hồi từng bước.</h1>
        <p>Không gian học toán và theo dõi bài làm dành cho giáo viên và học sinh.</p>
        <Link className="action" href="/lop-hoc">Vào lớp học</Link>
      </article>
    </main>
  );
}
