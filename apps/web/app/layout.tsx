import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./styles.css";

export const metadata: Metadata = {
  title: "Học toán cùng anh Lương",
  description: "Làm bài trên giấy. Nhận phản hồi từng bước.",
};

export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="vi"><body>{children}</body></html>;
}
