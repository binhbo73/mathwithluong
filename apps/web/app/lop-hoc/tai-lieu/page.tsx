"use client";

import { useData } from "../data";
import { ResourceLibrary } from "../resources";
import { useSession } from "../session";
import { EmptyState, SkeletonRows } from "../ui";

export default function Page() {
  const { token, user } = useSession();
  const { classes, topics, loading } = useData();
  if (user.role !== "teacher") return <EmptyState icon="play" title="Chỉ dành cho giáo viên" />;
  if (loading) return <SkeletonRows rows={5} />;
  return <ResourceLibrary token={token} classes={classes} topics={topics} />;
}
