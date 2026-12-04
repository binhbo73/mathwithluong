"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { Assignments } from "../assignments";
import { useData } from "../data";
import { useSession } from "../session";
import { SkeletonRows } from "../ui";

function AssignmentsPage() {
  const { token, user } = useSession();
  const { classes, sets, loading } = useData();
  const params = useSearchParams();
  if (loading) return <SkeletonRows rows={5} />;
  return <Assignments token={token} teacher={user.role === "teacher"} classes={classes} sets={sets}
    initialOpen={params.get("mo")} startNew={params.get("tao") === "1"} />;
}

export default function Page() {
  return <Suspense fallback={<SkeletonRows rows={5} />}><AssignmentsPage /></Suspense>;
}
