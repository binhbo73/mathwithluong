"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { Assignments } from "./assignments";
import { request, saveDownload } from "./request";
import { ReviewQueue } from "./review";
import { ResourceLibrary } from "./resources";

type User = { id: string; role: "teacher" | "student" };
type Classroom = { id: string; name: string; school_year: string; join_code?: string };
type Topic = { id: string; name: string; grade_level: number };
type Question = { topic_id: string | null; prompt_md: string; answer_key: string; max_score: string };
type QuestionSet = { id: string; title: string; description: string; questions?: Question[] };

const emptyQuestion = (): Question => ({ topic_id: null, prompt_md: "", answer_key: "", max_score: "1" });

export default function ClassroomPage() {
  const [session, setSession] = useState<{ user: User; token: string } | null>(null);
  const [classes, setClasses] = useState<Classroom[]>([]);
  const [topics, setTopics] = useState<Topic[]>([]);
  const [sets, setSets] = useState<QuestionSet[]>([]);
  const [selected, setSelected] = useState<QuestionSet | null>(null);
  const [draft, setDraft] = useState<Question[]>([emptyQuestion()]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function exportAccount() {
    if (!session) return;
    void run(async () => {
      const data = await request<unknown>(session.token, "/me/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      saveDownload(blob, "hoc-toan-export.json");
    });
  }

  async function run(operation: () => Promise<void>) {
    setError("");
    setBusy(true);
    try {
      await operation();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Không thể hoàn tất yêu cầu.");
    } finally {
      setBusy(false);
    }
  }

  function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void run(async () => {
      const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
      const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
      if (!url || !key) throw new Error("Trang web chưa được cấu hình Supabase.");
      const response = await fetch(`${url.replace(/\/$/, "")}/auth/v1/token?grant_type=password`, {
        method: "POST",
        headers: { apikey: key, "Content-Type": "application/json" },
        body: JSON.stringify({ email: form.get("email"), password: form.get("password") }),
      });
      if (!response.ok) throw new Error("Không đăng nhập được. Kiểm tra email và mật khẩu.");
      const { access_token: token } = await response.json();
      const [user, rows] = await Promise.all([
        request<User>(token, "/me"), request<Classroom[]>(token, "/classes"),
      ]);
      if (user.role === "teacher") {
        const [catalog, questionSets] = await Promise.all([
          request<Topic[]>(token, "/topics"), request<QuestionSet[]>(token, "/question-sets"),
        ]);
        setTopics(catalog);
        setSets(questionSets);
      }
      setClasses(rows);
      setSession({ user, token });
    });
  }

  function submit(event: FormEvent<HTMLFormElement>, path: string, operation: (form: FormData) => unknown, refresh: () => Promise<void>) {
    event.preventDefault();
    if (!session) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    void run(async () => {
      await request(session.token, path, operation(data));
      form.reset();
      await refresh();
    });
  }

  const teacher = session?.user.role === "teacher";

  return (
    <main className="workspace">
      <header><Link href="/">Học toán cùng anh Lương</Link></header>
      <h1>{session ? "Lớp học" : "Đăng nhập"}</h1>
      {error && <p className="form-error" role="alert">{error}</p>}
      {!session ? (
        <form className="panel" onSubmit={login}>
          <label>Email<input name="email" type="email" autoComplete="username" required /></label>
          <label>Mật khẩu<input name="password" type="password" autoComplete="current-password" required /></label>
          <button disabled={busy}>Đăng nhập</button>
        </form>
      ) : (
        <>
          <button type="button" className="secondary" disabled={busy} onClick={() => {
            setSession(null);
            setClasses([]);
            setTopics([]);
            setSets([]);
            setSelected(null);
            setDraft([emptyQuestion()]);
            setError("");
          }}>Đăng xuất</button>
          <div className="workspace-grid">
            <section className="panel">
              <h2>{teacher ? "Lớp của tôi" : "Lớp đã tham gia"}</h2>
              {classes.length ? <ul>{classes.map((room) => (
                <li key={room.id}>{room.name} · {room.school_year}
                  {room.join_code && <div>Mã tham gia <code>{room.join_code}</code></div>}
                </li>
              ))}</ul> : <p>Chưa có lớp học.</p>}
            </section>
            <form className="panel" onSubmit={(event) => submit(
              event, teacher ? "/classes" : "/classes/join",
              (form) => Object.fromEntries(form),
              async () => setClasses(await request(session.token, "/classes")),
            )}>
              <h2>{teacher ? "Tạo lớp" : "Tham gia lớp"}</h2>
              {teacher ? <>
                <label>Tên lớp<input name="name" maxLength={120} required /></label>
                <label>Năm học<input name="school_year" placeholder="2026-2027" pattern="[0-9]{4}-[0-9]{4}" required /></label>
              </> : <label>Mã tham gia<input name="code" autoCapitalize="characters" pattern="[A-Fa-f0-9]{16}" required /></label>}
              <button disabled={busy}>{teacher ? "Tạo lớp" : "Tham gia"}</button>
            </form>
          </div>
          {teacher && <div className="workspace-grid">
            <section className="panel">
              <h2>Bộ đề của tôi</h2>
              {sets.length ? <ul>{sets.map((set) => <li key={set.id}><button type="button" className="secondary" disabled={busy}
                onClick={() => void run(async () => setSelected(await request(session.token, `/question-sets/${set.id}`)))}>
                {set.title}
              </button></li>)}</ul> : <p>Chưa có bộ đề.</p>}
              {selected && <div>
                <h3>{selected.title}</h3>
                {selected.description && <p>{selected.description}</p>}
                <ol>{selected.questions?.map((question, index) => <li key={index}>
                  <p>{question.prompt_md}</p>
                  <p>Đáp án {question.answer_key || "chưa nhập"} · {question.max_score} điểm</p>
                </li>)}</ol>
              </div>}
              <form onSubmit={(event) => submit(event, "/topics", (form) => ({
                name: form.get("name"), slug: form.get("slug"), grade_level: Number(form.get("grade_level")),
              }), async () => setTopics(await request(session.token, "/topics")))}>
                <h3>Thêm chủ đề</h3>
                <label>Tên chủ đề<input name="name" maxLength={200} required /></label>
                <label>Mã chủ đề<input name="slug" placeholder="phuong-trinh" pattern="[a-z0-9]+(-[a-z0-9]+)*" maxLength={200} required /></label>
                <label>Khối<input name="grade_level" type="number" min={6} max={12} required /></label>
                <button disabled={busy}>Thêm chủ đề</button>
              </form>
            </section>
            <form className="panel" onSubmit={(event) => submit(event, "/question-sets",
              (form) => ({ ...Object.fromEntries(form), questions: draft }),
              async () => {
                setDraft([emptyQuestion()]);
                setSets(await request(session.token, "/question-sets"));
              })}>
              <h2>Tạo bộ đề</h2>
              <label>Tên bộ đề<input name="title" maxLength={160} required /></label>
              <label>Mô tả<textarea name="description" maxLength={4000} /></label>
              {draft.map((question, index) => {
                const update = (values: Partial<Question>) => setDraft((items) => items.map(
                  (item, position) => position === index ? { ...item, ...values } : item,
                ));
                return <fieldset key={index}>
                  <legend>Câu {index + 1}</legend>
                  <label>Đề bài<textarea value={question.prompt_md} maxLength={12000} required onChange={(e) => update({ prompt_md: e.target.value })} /></label>
                  <label>Đáp án<textarea value={question.answer_key} maxLength={12000} onChange={(e) => update({ answer_key: e.target.value })} /></label>
                  <label>Điểm tối đa<input type="number" min="0.01" max="9999.99" step="0.01" required value={question.max_score} onChange={(e) => update({ max_score: e.target.value })} /></label>
                  <label>Chủ đề<select value={question.topic_id ?? ""} onChange={(e) => update({ topic_id: e.target.value || null })}>
                    <option value="">Chưa chọn</option>
                    {topics.map((topic) => <option value={topic.id} key={topic.id}>Khối {topic.grade_level} · {topic.name}</option>)}
                  </select></label>
                  {draft.length > 1 && <button type="button" className="secondary" disabled={busy}
                    onClick={() => setDraft((items) => items.filter((_, position) => position !== index))}>Bỏ câu {index + 1}</button>}
                </fieldset>;
              })}
              <button type="button" className="secondary" disabled={busy || draft.length >= 100}
                onClick={() => setDraft((items) => [...items, emptyQuestion()])}>Thêm câu</button>
              <button disabled={busy}>Lưu bộ đề</button>
            </form>
          </div>}
          <Assignments token={session.token} teacher={teacher} classes={classes} sets={sets} />
          <section className="panel assignment-panel">
            <h2>Dữ liệu của tôi</h2>
            <button type="button" className="secondary" disabled={busy} onClick={exportAccount}>Tải dữ liệu</button>
          </section>
          {teacher && <>
            <ReviewQueue token={session.token} />
            <ResourceLibrary token={session.token} classes={classes} topics={topics} />
          </>}
        </>
      )}
    </main>
  );
}
