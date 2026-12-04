"use client";

import { ReviewQueue } from "../review";
import { useSession } from "../session";
import { EmptyState } from "../ui";

export default function Page() {
  const { token, user } = useSession();
  if (user.role !== "teacher") return <EmptyState icon="review" title="Chỉ dành cho giáo viên" />;
  return <ReviewQueue token={token} />;
}
