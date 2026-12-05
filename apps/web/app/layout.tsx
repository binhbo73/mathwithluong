import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "./styles.css";

export const metadata: Metadata = {
  title: "Học toán cùng anh Lương",
  description: "Làm bài trên giấy. Nhận phản hồi từng bước.",
};

export const viewport: Viewport = { themeColor: "#d0182a" };

export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="vi" data-scroll-behavior="smooth"><body suppressHydrationWarning>{children}</body></html>;
}
