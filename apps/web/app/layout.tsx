import type { Metadata, Viewport } from "next";
import { Be_Vietnam_Pro } from "next/font/google";
import type { ReactNode } from "react";
import "./styles.css";

const font = Be_Vietnam_Pro({
  subsets: ["latin", "vietnamese"],
  weight: ["400", "500", "600", "700", "800"],
  display: "swap",
  variable: "--font-sans",
});

export const metadata: Metadata = {
  title: "Học toán cùng anh Lương",
  description: "Làm bài trên giấy. Nhận phản hồi từng bước.",
};

export const viewport: Viewport = { themeColor: "#d0182a" };

export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="vi" className={font.variable} data-scroll-behavior="smooth"><body suppressHydrationWarning>{children}</body></html>;
}
