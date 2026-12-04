"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Icon, type IconName } from "../icons";
import { useData } from "./data";
import { request } from "./request";
import { useSession } from "./session";
import { Badge, Card, EmptyState, PageHeader, SkeletonRows } from "./ui";

type TeacherAssignment = { id: string; class_id: string; published_version: number; draft: { title: string; due_at: string } };
type StudentAssignment = { id: string; class_id: string; title: string; due_at: string; max_attempts: number };
type Row = TeacherAssignment | StudentAssignment;

const formatDate = (iso: string) => new Date(iso).toLocaleString("vi-VN", { dateStyle: "medium", timeStyle: "short" });

function greeting() {
  const hour = new Date().getHours();
  return hour < 11 ? "Chào buổi sáng" : hour < 14 ? "Chào buổi trưa" : hour < 18 ? "Chào buổi chiều" : "Chào buổi tối";
}

function Stat({ href, icon, label, value, loading }: { href: string; icon: IconName; label: string; value: number; loading: boolean }) {
  return <Link href={href} className="stat-card">
    <span className="stat-icon"><Icon name={icon} /></span>
    <span className="stat-label">{label}</span>
    <strong className="stat-value">{loading ? <span className="skeleton-text" /> : value}</strong>
    <Icon name="arrow" width={18} height={18} className="stat-arrow" />
  </Link>;
}

export default function Overview() {
  const { token, user } = useSession();
  const { classes, sets, topics, loading } = useData();
  const teacher = user.role === "teacher";
  const [assignments, setAssignments] = useState<Row[] | null>(null);

  useEffect(() => {
    let active = true;
    request<Row[]>(token, "/assignments").then((rows) => { if (active) setAssignments(rows); })
      .catch(() => { if (active) setAssignments([]); });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user.id]);

  const className = (id: string) => classes.find((room) => room.id === id)?.name ?? "";
  const now = Date.now();
  const upcoming = (assignments ?? [])
    .map((row) => "draft" in row
      ? { id: row.id, title: row.draft.title, due: row.draft.due_at, cls: className(row.class_id), published: row.published_version > 0 }
      : { id: row.id, title: row.title, due: row.due_at, cls: className(row.class_id), published: true })
    .sort((a, b) => new Date(a.due).getTime() - new Date(b.due).getTime())
    .slice(0, 6);

  const actions: { href: string; icon: IconName; title: string; text: string }[] = teacher ? [
    { href: "/lop-hoc/lop?tao=1", icon: "users", title: "Tạo lớp mới", text: "Nhận mã tham gia để gửi học sinh" },
    { href: "/lop-hoc/bo-de/tao", icon: "book", title: "Soạn bộ đề", text: "Gõ trực tiếp hoặc nhập từ Word, Excel, PDF" },
    { href: "/lop-hoc/bai-giao", icon: "clipboard", title: "Giao bài", text: "Chọn bộ đề, đặt hạn nộp và barem" },
    { href: "/lop-hoc/duyet-bai", icon: "review", title: "Duyệt bài", text: "Xem bài làm và công bố điểm" },
  ] : [
    { href: "/lop-hoc/bai-giao", icon: "clipboard", title: "Làm bài tập", text: "Xem đề và nộp ảnh bài làm" },
    { href: "/lop-hoc/lop?tham-gia=1", icon: "users", title: "Tham gia lớp", text: "Nhập mã lớp giáo viên gửi" },
  ];

  return <>
    <PageHeader eyebrow={teacher ? "Bảng điều khiển giáo viên" : "Góc học tập"} title={`${greeting()}!`}
      description={teacher ? "Tổng quan lớp học, bộ đề và các bài đang giao." : "Các lớp bạn đã tham gia và bài tập cần làm."} />

    <div className="stat-grid">
      <Stat href="/lop-hoc/lop" icon="users" label={teacher ? "Lớp đang dạy" : "Lớp đã tham gia"} value={classes.length} loading={loading} />
      <Stat href="/lop-hoc/bai-giao" icon="clipboard" label={teacher ? "Bài giao" : "Bài tập"} value={assignments?.length ?? 0} loading={assignments === null} />
      {teacher && <Stat href="/lop-hoc/bo-de" icon="book" label="Bộ đề" value={sets.length} loading={loading} />}
      {teacher && <Stat href="/lop-hoc/bo-de?tab=chu-de" icon="layers" label="Chủ đề" value={topics.length} loading={loading} />}
    </div>

    <div className="overview-grid">
      <Card title={teacher ? "Bài giao theo hạn nộp" : "Bài tập sắp đến hạn"}
        actions={<Link href="/lop-hoc/bai-giao" className="text-link">Xem tất cả <Icon name="chevron-right" width={16} height={16} /></Link>}>
        {assignments === null ? <SkeletonRows rows={3} /> : upcoming.length ? <ul className="timeline">
          {upcoming.map((item) => {
            const overdue = new Date(item.due).getTime() < now;
            return <li key={item.id}>
              <Link href={`/lop-hoc/bai-giao?mo=${item.id}`}>
                <span className="timeline-dot" data-overdue={overdue || undefined} />
                <span className="timeline-main"><strong>{item.title || "Chưa đặt tên"}</strong><span>{item.cls}</span></span>
                <span className="timeline-meta">
                  {!item.published ? <Badge tone="amber">Nháp</Badge> : overdue ? <Badge>Đã hết hạn</Badge> : <Badge tone="green">Đang mở</Badge>}
                  <span><Icon name="calendar" width={14} height={14} />{formatDate(item.due)}</span>
                </span>
              </Link>
            </li>;
          })}
        </ul> : <EmptyState icon="clipboard" title={teacher ? "Chưa có bài giao" : "Chưa có bài tập"}
          text={teacher ? "Tạo bài giao từ một bộ đề để học sinh bắt đầu nộp bài." : "Khi giáo viên giao bài, bài tập sẽ hiện ở đây."} />}
      </Card>

      <Card title="Thao tác nhanh">
        <div className="quick-actions">
          {actions.map((action) => <Link key={action.title} href={action.href} className="quick-action">
            <span className="quick-icon"><Icon name={action.icon} /></span>
            <span><strong>{action.title}</strong><span>{action.text}</span></span>
            <Icon name="chevron-right" width={18} height={18} />
          </Link>)}
        </div>
      </Card>
    </div>
  </>;
}
