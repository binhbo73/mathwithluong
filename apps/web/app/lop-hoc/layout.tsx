"use client";

import type { ReactNode } from "react";
import { SessionProvider } from "./session";
import { AppShell } from "./shell";
import { ToastProvider } from "./ui";

export default function ClassroomLayout({ children }: { children: ReactNode }) {
  return <SessionProvider>
    <ToastProvider>
      <AppShell>{children}</AppShell>
    </ToastProvider>
  </SessionProvider>;
}
