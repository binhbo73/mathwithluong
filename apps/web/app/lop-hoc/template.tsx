import type { ReactNode } from "react";

/** Mỗi lần chuyển trang, nội dung mới hiện dần lên (template được tạo lại theo từng đường dẫn). */
export default function PageTransition({ children }: { children: ReactNode }) {
  return <div className="page-transition">{children}</div>;
}
