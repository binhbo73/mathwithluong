import Link from "next/link";
import { Icon, type IconName } from "./icons";

const features: { icon: IconName; title: string; text: string }[] = [
  { icon: "camera", title: "Nộp bài bằng ảnh chụp", text: "Học sinh làm bài trên giấy như thường lệ, chụp từng trang và nộp ngay trên điện thoại." },
  { icon: "steps", title: "Chấm theo từng bước", text: "Mỗi câu được đối chiếu với barem theo từng bước, chỉ rõ bước nào đúng, bước nào cần xem lại." },
  { icon: "shield", title: "Giáo viên duyệt điểm", text: "Giáo viên xem lại bài làm cạnh kết quả chấm, điều chỉnh khi cần rồi mới công bố điểm." },
  { icon: "play", title: "Tài liệu học lại", text: "Video và tài liệu gắn theo chủ đề giúp học sinh ôn đúng phần còn yếu." },
];

const steps = [
  { title: "Giáo viên giao bài", text: "Chọn bộ đề, đặt hạn nộp và barem chấm cho lớp." },
  { title: "Học sinh chụp và nộp", text: "Làm bài trên giấy, chụp các trang và gửi trong vài giây." },
  { title: "Nhận phản hồi từng bước", text: "Xem điểm cùng nhận xét cho từng bước sau khi giáo viên duyệt." },
];

export default function Home() {
  return (
    <div className="site">
      <header className="topbar">
        <div className="container topbar-inner">
          <Link className="brand" href="/"><span className="brand-mark">∑</span>Học toán cùng anh Lương</Link>
          <nav className="topnav" aria-label="Trang chủ">
            <a href="#tinh-nang">Tính năng</a>
            <a href="#quy-trinh">Cách hoạt động</a>
          </nav>
          <Link className="action small" href="/lop-hoc">Vào lớp học</Link>
        </div>
      </header>

      <main>
        <section className="hero container">
          <div className="hero-copy">
            <span className="eyebrow"><span className="dot" />Học toán lớp 6–12</span>
            <h1>Làm bài trên giấy.<br /><span className="accent">Nhận phản hồi từng bước.</span></h1>
            <p className="lead">Không gian học toán và theo dõi bài làm dành cho giáo viên và học sinh, giữ nguyên thói quen viết tay, thêm phản hồi rõ ràng cho từng bước giải.</p>
            <div className="hero-cta">
              <Link className="action large" href="/lop-hoc">Vào lớp học <Icon name="arrow" /></Link>
              <a className="action large secondary" href="#quy-trinh">Xem cách hoạt động</a>
            </div>
          </div>

          <div className="hero-visual" aria-hidden="true">
            <div className="paper">
              <div className="paper-head">
                <span>Câu 3 · Phương trình bậc hai</span>
                <span className="badge">2/2 điểm</span>
              </div>
              <p className="paper-task">Giải phương trình x² − 5x + 6 = 0</p>
              <ol className="paper-steps">
                <li><span>Δ = 25 − 24 = 1</span><Icon name="check" /></li>
                <li><span>x₁ = (5 + 1) / 2 = 3</span><Icon name="check" /></li>
                <li><span>x₂ = (5 − 1) / 2 = 2</span><Icon name="check" /></li>
              </ol>
            </div>
            <div className="float-chip one"><Icon name="steps" />Chấm từng bước</div>
            <div className="float-chip two"><Icon name="shield" />Giáo viên đã duyệt</div>
          </div>
        </section>

        <section id="tinh-nang" className="container section">
          <div className="section-head reveal">
            <span className="eyebrow">Tính năng</span>
            <h2>Mọi thứ cần cho một lớp toán</h2>
          </div>
          <div className="feature-grid">
            {features.map((item) => (
              <article className="feature reveal" key={item.title}>
                <span className="feature-icon"><Icon name={item.icon} width={24} height={24} /></span>
                <h3>{item.title}</h3>
                <p>{item.text}</p>
              </article>
            ))}
          </div>
        </section>

        <section id="quy-trinh" className="container section">
          <div className="section-head reveal">
            <span className="eyebrow">Cách hoạt động</span>
            <h2>Ba bước, không đổi thói quen</h2>
          </div>
          <ol className="step-list">
            {steps.map((step, index) => (
              <li className="step reveal" key={step.title}>
                <span className="step-no">{index + 1}</span>
                <h3>{step.title}</h3>
                <p>{step.text}</p>
              </li>
            ))}
          </ol>
        </section>

        <section className="container section">
          <div className="cta-band reveal">
            <div>
              <h2>Sẵn sàng vào lớp?</h2>
              <p>Đăng nhập bằng tài khoản giáo viên hoặc học sinh để bắt đầu.</p>
            </div>
            <Link className="action large light" href="/lop-hoc">Vào lớp học <Icon name="arrow" /></Link>
          </div>
        </section>
      </main>

      <footer className="footer container">© {new Date().getFullYear()} Học toán cùng anh Lương</footer>
    </div>
  );
}
