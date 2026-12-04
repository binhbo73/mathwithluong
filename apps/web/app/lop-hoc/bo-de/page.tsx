"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";
import { Icon } from "../../icons";
import { useData, type QuestionSet } from "../data";
import { request } from "../request";
import { useSession } from "../session";
import { Badge, Drawer, EmptyState, PageHeader, Pager, SearchBox, SkeletonRows, Tabs, normalize, useToast } from "../ui";

type Tab = "bo-de" | "chu-de";

function slugify(text: string) {
  return normalize(text).replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 200);
}

function QuestionBank() {
  const { token } = useSession();
  const { sets, topics, loading } = useData();
  const params = useSearchParams();
  const router = useRouter();
  const [tab, setTab] = useState<Tab>(params.get("tab") === "chu-de" ? "chu-de" : "bo-de");
  const [query, setQuery] = useState("");
  const [grade, setGrade] = useState<number | null>(null);
  const [detail, setDetail] = useState<QuestionSet | null>(null);
  const [opening, setOpening] = useState("");
  const [topicOpen, setTopicOpen] = useState(false);
  const [detailPage, setDetailPage] = useState(0);
  const { push } = useToast();

  function changeTab(next: Tab) {
    setTab(next);
    setQuery("");
    router.replace(next === "chu-de" ? "/lop-hoc/bo-de?tab=chu-de" : "/lop-hoc/bo-de", { scroll: false });
  }

  function open(set: QuestionSet) {
    setOpening(set.id);
    request<QuestionSet>(token, `/question-sets/${set.id}`)
      .then((result) => { setDetailPage(0); setDetail(result); })
      .catch((failure: Error) => push({ tone: "error", title: "Không mở được bộ đề", text: failure.message }))
      .finally(() => setOpening(""));
  }

  const topicName = (id: string | null) => topics.find((topic) => topic.id === id)?.name;
  const visibleSets = sets.filter((set) => normalize(`${set.title} ${set.description}`).includes(normalize(query)));
  const grades = [...new Set(topics.map((topic) => topic.grade_level))].sort((a, b) => a - b);
  const visibleTopics = topics.filter((topic) => (grade === null || topic.grade_level === grade)
    && normalize(`${topic.name} ${topic.slug}`).includes(normalize(query)));
  const total = detail?.questions?.reduce((sum, question) => sum + Number(question.max_score), 0) ?? 0;

  return <>
    <PageHeader title="Bộ đề" description="Ngân hàng câu hỏi dùng để giao bài cho các lớp."
      actions={tab === "bo-de"
        ? <Link className="action" href="/lop-hoc/bo-de/tao"><Icon name="plus" />Tạo bộ đề</Link>
        : <button type="button" onClick={() => setTopicOpen(true)}><Icon name="plus" />Thêm chủ đề</button>} />

    <Tabs label="Ngân hàng đề" value={tab} onChange={changeTab}
      items={[{ id: "bo-de", label: "Bộ đề", count: sets.length }, { id: "chu-de", label: "Chủ đề", count: topics.length }]} />

    <section className="card table-card" key={tab}>
      <div className="toolbar">
        <SearchBox value={query} onChange={setQuery} placeholder={tab === "bo-de" ? "Tìm bộ đề…" : "Tìm chủ đề…"} />
        {tab === "chu-de" && grades.length > 1 && <div className="filter-chips" role="group" aria-label="Lọc theo khối">
          <button type="button" className="chip-button" aria-pressed={grade === null} onClick={() => setGrade(null)}>Tất cả</button>
          {grades.map((value) => <button key={value} type="button" className="chip-button" aria-pressed={grade === value}
            onClick={() => setGrade(value)}>Khối {value}</button>)}
        </div>}
      </div>

      {loading ? <SkeletonRows /> : tab === "bo-de" ? (
        !sets.length ? <EmptyState icon="book" title="Chưa có bộ đề"
          text="Soạn bộ đề trực tiếp hoặc nhập từ tệp Word, Excel, PDF có sẵn."
          action={<Link className="action" href="/lop-hoc/bo-de/tao"><Icon name="plus" />Tạo bộ đề</Link>} />
          : !visibleSets.length ? <EmptyState icon="search" title="Không tìm thấy bộ đề phù hợp" />
          : <div className="table-wrap"><table className="table clickable">
            <thead><tr><th>Tên bộ đề</th><th>Mô tả</th><th aria-label="Mở" /></tr></thead>
            <tbody>{visibleSets.map((set) => <tr key={set.id} onClick={() => open(set)} tabIndex={0}
              onKeyDown={(event) => { if (event.key === "Enter") open(set); }}>
              <td><span className="cell-title"><span className="row-icon"><Icon name="book" width={18} height={18} /></span>{set.title}</span></td>
              <td className="muted clamp">{set.description || "—"}</td>
              <td className="cell-end">{opening === set.id ? <span className="spinner dark" /> : <Icon name="chevron-right" width={18} height={18} />}</td>
            </tr>)}</tbody>
          </table></div>
      ) : !topics.length ? <EmptyState icon="layers" title="Chưa có chủ đề"
        text="Chủ đề giúp gắn câu hỏi và gợi ý tài liệu ôn tập theo đúng phần học sinh còn yếu."
        action={<button type="button" onClick={() => setTopicOpen(true)}><Icon name="plus" />Thêm chủ đề</button>} />
        : !visibleTopics.length ? <EmptyState icon="search" title="Không tìm thấy chủ đề phù hợp" />
        : <div className="table-wrap"><table className="table">
          <thead><tr><th>Chủ đề</th><th>Mã</th><th>Khối</th></tr></thead>
          <tbody>{visibleTopics.map((topic) => <tr key={topic.id}>
            <td><span className="cell-title"><span className="row-icon"><Icon name="layers" width={18} height={18} /></span>{topic.name}</span></td>
            <td><code>{topic.slug}</code></td>
            <td><Badge tone="red">Khối {topic.grade_level}</Badge></td>
          </tr>)}</tbody>
        </table></div>}
    </section>

    <Drawer open={Boolean(detail)} onClose={() => setDetail(null)} size="lg" title={detail?.title ?? ""}
      description={detail ? `${detail.questions?.length ?? 0} câu · tổng ${total} điểm` : undefined}
      footer={<>
        <button type="button" className="secondary" onClick={() => setDetail(null)}>Đóng</button>
        <Link className="action" href="/lop-hoc/bai-giao?tao=1"><Icon name="clipboard" />Giao bài từ bộ đề</Link>
      </>}>
      {detail?.description && <p className="lead-text">{detail.description}</p>}
      <ol className="question-list" start={detailPage * 30 + 1}>{detail?.questions?.slice(detailPage * 30, detailPage * 30 + 30).map((question, offset) => {
        const index = detailPage * 30 + offset;
        return <li key={question.id}>
        <div className="question-head">
          <span className="question-no">Câu {index + 1}</span>
          {topicName(question.topic_id) && <Badge>{topicName(question.topic_id)}</Badge>}
          <Badge tone="red">{question.max_score} điểm</Badge>
        </div>
        <p className="question-prompt">{question.prompt_md}</p>
        {question.answer_key && <p className="question-answer"><strong>Đáp án</strong>{question.answer_key}</p>}
        {question.rubric && question.rubric.length > 0 && <ul className="rubric-preview">{question.rubric.map((item) => <li key={item.code}>
          <span>{item.description}{item.required && <em> · bắt buộc</em>}</span><b>{item.points}đ</b>
        </li>)}</ul>}
      </li>;
      })}</ol>
      <Pager page={detailPage} pages={Math.ceil((detail?.questions?.length ?? 0) / 30)} total={detail?.questions?.length ?? 0}
        onChange={(next) => { setDetailPage(next); document.querySelector(".drawer .layer-body")?.scrollTo({ top: 0, behavior: "smooth" }); }} />
    </Drawer>

    <TopicDrawer open={topicOpen} onClose={() => setTopicOpen(false)} />
  </>;
}

function TopicDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { token } = useSession();
  const { reloadTopics } = useData();
  const { push } = useToast();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [edited, setEdited] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    request(token, "/topics", { name, slug, grade_level: Number(form.get("grade_level")) })
      .then(async () => {
        await reloadTopics();
        push({ tone: "success", title: "Đã thêm chủ đề", text: name });
        setName(""); setSlug(""); setEdited(false);
        onClose();
      })
      .catch((failure: Error) => setError(failure.message))
      .finally(() => setBusy(false));
  }

  return <Drawer open={open} onClose={onClose} title="Thêm chủ đề" description="Ví dụ: Phương trình bậc hai, Hệ thức lượng…"
    footer={<>
      <button type="button" className="secondary" onClick={onClose}>Huỷ</button>
      <button form="topic-form" disabled={busy} data-loading={busy || undefined}>Thêm chủ đề</button>
    </>}>
    <form id="topic-form" className="form" onSubmit={submit}>
      {error && <p className="form-error" role="alert">{error}</p>}
      <label>Tên chủ đề<input value={name} maxLength={200} required onChange={(event) => {
        setName(event.target.value);
        if (!edited) setSlug(slugify(event.target.value));
      }} /></label>
      <label>Mã chủ đề<input value={slug} maxLength={200} required pattern="[a-z0-9]+(-[a-z0-9]+)*" className="mono"
        onChange={(event) => { setSlug(event.target.value); setEdited(true); }} />
        <span className="hint">Tự tạo từ tên; chỉ gồm chữ thường không dấu, số và dấu gạch ngang.</span></label>
      <label>Khối<select name="grade_level" defaultValue="9" required>
        {[6, 7, 8, 9, 10, 11, 12].map((value) => <option key={value} value={value}>Khối {value}</option>)}
      </select></label>
    </form>
  </Drawer>;
}

export default function Page() {
  return <Suspense fallback={<SkeletonRows />}><QuestionBank /></Suspense>;
}
