"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { request } from "./request";
import type { StudyNotes } from "./result-detail";
import { useSession } from "./session";

export type Classroom = { id: string; name: string; school_year: string; join_code?: string };
export type Topic = { id: string; name: string; slug: string; grade_level: number };
export type RubricItem = { code: string; description: string; points: string; required: boolean };
export type Question = {
  topic_id: string | null; prompt_md: string; answer_key: string; max_score: string; rubric?: RubricItem[];
  /** Công thức, kiến thức liên quan AI soạn sẵn cho học sinh ôn sau khi nộp bài. */
  study_notes?: StudyNotes | null;
};
export type QuestionSet = {
  id: string; title: string; description: string; questions?: (Question & { id: string })[];
  /** Phân tích tệp đề + barem chạy ngầm: processing → ready | failed. */
  status?: "draft" | "processing" | "ready" | "failed"; import_error?: string | null; import_warnings?: string[] | null;
  question_count?: number;
  /** AI soạn kiến thức liên quan, chạy ngầm sau khi phân tích xong. */
  notes_status?: "pending" | "ready" | "failed" | null;
};

type Data = {
  loading: boolean;
  classes: Classroom[];
  topics: Topic[];
  sets: QuestionSet[];
  reloadClasses: () => Promise<void>;
  reloadTopics: () => Promise<void>;
  reloadSets: () => Promise<void>;
};

const DataContext = createContext<Data | null>(null);

/** Dữ liệu dùng chung giữa các trang (lớp, chủ đề, bộ đề), tải một lần sau khi đăng nhập. */
export function DataProvider({ children }: { children: ReactNode }) {
  const { token, user } = useSession();
  const teacher = user.role === "teacher";
  const [loading, setLoading] = useState(true);
  const [classes, setClasses] = useState<Classroom[]>([]);
  const [topics, setTopics] = useState<Topic[]>([]);
  const [sets, setSets] = useState<QuestionSet[]>([]);

  const reloadClasses = useCallback(async () => setClasses(await request(token, "/classes")), [token]);
  const reloadTopics = useCallback(async () => setTopics(await request(token, "/topics")), [token]);
  const reloadSets = useCallback(async () => setSets(await request(token, "/question-sets")), [token]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    Promise.allSettled([
      request<Classroom[]>(token, "/classes"),
      teacher ? request<Topic[]>(token, "/topics") : Promise.resolve([]),
      teacher ? request<QuestionSet[]>(token, "/question-sets") : Promise.resolve([]),
    ]).then(([rooms, catalog, banks]) => {
      if (!active) return;
      if (rooms.status === "fulfilled") setClasses(rooms.value);
      if (catalog.status === "fulfilled") setTopics(catalog.value as Topic[]);
      if (banks.status === "fulfilled") setSets(banks.value as QuestionSet[]);
      setLoading(false);
    });
    return () => { active = false; };
    // Chỉ tải lại khi đổi người dùng, không phải mỗi lần làm mới token.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user.id, teacher]);

  const value = useMemo(() => ({
    loading, classes, topics, sets, reloadClasses, reloadTopics, reloadSets,
  }), [loading, classes, topics, sets, reloadClasses, reloadTopics, reloadSets]);
  return <DataContext.Provider value={value}>{children}</DataContext.Provider>;
}

export function useData() {
  const context = useContext(DataContext);
  if (!context) throw new Error("useData phải nằm trong DataProvider");
  return context;
}
