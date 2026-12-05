"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { Icon } from "../../icons";
import { useData, type QuestionSet, type Topic } from "../data";
import { kickJobs, request } from "../request";
import { MathText, PromptText } from "../math-text";
import { StudyNotesView } from "../result-detail";
import { OriginalFile } from "../source-view";
import { useSession } from "../session";
import { Badge, Drawer, EmptyState, PageHeader, Pager, SearchBox, SkeletonRows, Tabs, normalize, useToast } from "../ui";

type Tab = "bo-de" | "chu-de";

function slugify(text: string) {
  return normalize(text).replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 200);
}

const statusBadge = (set: QuestionSet) => set.status === "processing"
  ? <Badge tone="amber"><span className="spinner dark small" />Đang phân tích</Badge>
  : set.status === "failed" ? <Badge tone="red">Lỗi phân tích</Badge>
  : <span className="badge-row"><Badge tone="green">Sẵn sàng · {set.question_count ?? 0} câu</Badge>
    {set.notes_status === "pending" && <Badge tone="amber">Đang soạn kiến thức</Badge>}</span>;

function QuestionBank() {
  const { token } = useSession();
  const { sets, topics, loading, reloadSets, reloadTopics } = useData();
  const processing = sets.some((set) => set.status === "processing" || set.notes_status === "pending");
  const [retrying, setRetrying] = useState("");
  const params = useSearchParams();
  const router = useRouter();
  const [tab, setTab] = useState<Tab>(params.get("tab") === "chu-de" ? "chu-de" : "bo-de");
  const [query, setQuery] = useState("");
  const [grade, setGrade] = useState<number | null>(null);
  const [detail, setDetail] = useState<QuestionSet | null>(null);
  const [opening, setOpening] = useState("");
  const [topicOpen, setTopicOpen] = useState(false);
  const [editingTopic, setEditingTopic] = useState<Topic | null>(null);
  const [detailPage, setDetailPage] = useState(0);
  const [detailView, setDetailView] = useState<"cau" | "de" | "barem">("cau");
  const { push } = useToast();

  // Bộ đề đang phân tích ngầm: cập nhật danh sách mỗi 5 giây cho tới khi xong.
  useEffect(() => {
    if (!processing) return;
    kickJobs(token);
    const timer = window.setInterval(() => { kickJobs(token); void reloadSets().catch(() => undefined); }, 5000);
    return () => window.clearInterval(timer);
  }, [processing, reloadSets, token]);

  function reanalyse(set: QuestionSet) {
    setRetrying(set.id);
    request(token, `/question-sets/${set.id}/analyse`, {})
      .then(async () => {
        await reloadSets();
        setDetail(null);
        push({ tone: "success", title: "Đang phân tích lại", text: set.title });
      })
      .catch((failure: Error) => push({ tone: "error", title: "Chưa phân tích lại được", text: failure.message }))
      .finally(() => setRetrying(""));
  }

  function prepareNotes(set: QuestionSet) {
    setRetrying(set.id);
    request(token, `/question-sets/${set.id}/notes`, {})
      .then(async () => {
        await reloadSets();
        setDetail({ ...set, notes_status: "pending" });
        push({ tone: "success", title: "AI đang soạn kiến thức liên quan", text: "Thường mất 1–2 phút, chạy ngầm." });
      })
      .catch((failure: Error) => push({ tone: "error", title: "Chưa soạn được", text: failure.message }))
      .finally(() => setRetrying(""));
  }

  function deleteSet(set: QuestionSet) {
    if (!window.confirm(`Xoá bộ đề “${set.title}”? Toàn bộ câu hỏi và tệp gốc của bộ đề sẽ bị xoá, không khôi phục được.`)) return;
    setRetrying(set.id);
    request(token, `/question-sets/${set.id}`, undefined, "DELETE")
      .then(async () => {
        setDetail(null);
        await reloadSets();
        push({ tone: "success", title: "Đã xoá bộ đề", text: set.title });
      })
      .catch((failure: Error) => push({ tone: "error", title: "Chưa xoá được bộ đề", text: failure.message }))
      .finally(() => setRetrying(""));
  }

  function deleteTopic(topic: Topic) {
    if (!window.confirm(`Xoá chủ đề “${topic.name}”? Các câu hỏi đang gắn chủ đề này vẫn giữ nguyên, chỉ bỏ gắn chủ đề.`)) return;
    request(token, `/topics/${topic.id}`, undefined, "DELETE")
      .then(async () => {
        await reloadTopics();
        push({ tone: "success", title: "Đã xoá chủ đề", text: topic.name });
      })
      .catch((failure: Error) => push({ tone: "error", title: "Chưa xoá được chủ đề", text: failure.message }));
  }

  async function downloadSource(set: QuestionSet, kind: "questions" | "rubric") {
    const response = await fetch(`/api/backend/question-sets/${set.id}/sources/${kind}`, {
      headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
    });
    if (!response.ok) { push({ tone: "error", title: "Không có tệp này", text: set.title }); return; }
    const name = decodeURIComponent(response.headers.get("content-disposition")?.split("''")[1] ?? `${kind}`);
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function changeTab(next: Tab) {
    setTab(next);
    setQuery("");
    router.replace(next === "chu-de" ? "/lop-hoc/bo-de?tab=chu-de" : "/lop-hoc/bo-de", { scroll: false });
  }

  function open(set: QuestionSet) {
    if (set.status === "processing") {
      push({ tone: "info", title: "Bộ đề đang được phân tích", text: "Thường mất 1–3 phút. Danh sách sẽ tự cập nhật khi xong." });
      return;
    }
    setOpening(set.id);
    request<QuestionSet>(token, `/question-sets/${set.id}`)
      .then((result) => { setDetailPage(0); setDetailView("cau"); setDetail(result); })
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
        : <button type="button" onClick={() => { setEditingTopic(null); setTopicOpen(true); }}><Icon name="plus" />Thêm chủ đề</button>} />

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
          : <div className="table-wrap"><table aria-label="Bộ đề" role="table" className="table table-stacked clickable">
            <thead role="rowgroup"><tr role="row"><th role="columnheader">Tên bộ đề</th><th role="columnheader">Trạng thái</th><th role="columnheader">Mô tả</th><th role="columnheader" aria-label="Thao tác" /></tr></thead>
            <tbody role="rowgroup">{visibleSets.map((set) => <tr role="row" key={set.id} onClick={() => open(set)} tabIndex={0}
              onKeyDown={(event) => { if (event.target === event.currentTarget && event.key === "Enter") open(set); }}>
              <td role="cell"><button type="button" className="cell-title cell-trigger" onClick={(event) => { event.stopPropagation(); void open(set); }}>
                <span className="row-icon"><Icon name="book" width={18} height={18} /></span>{set.title}</button></td>
              <td role="cell" data-label="Trạng thái" className="nowrap">{statusBadge(set)}</td>
              <td role="cell" data-label="Mô tả" className="muted clamp">{set.status === "failed" ? set.import_error : set.description || "—"}</td>
              <td role="cell" className="cell-end nowrap" onClick={(event) => event.stopPropagation()}>
                {set.status === "ready" && <Link className="icon-button subtle" href={`/lop-hoc/bo-de/sua?id=${set.id}`}
                  aria-label={`Sửa ${set.title}`} title="Sửa bộ đề"><Icon name="edit" width={17} height={17} /></Link>}
                <button type="button" className="icon-button subtle danger" aria-label={`Xoá ${set.title}`} title="Xoá bộ đề"
                  disabled={retrying === set.id || set.status === "processing"} onClick={() => deleteSet(set)}>
                  <Icon name="trash" width={17} height={17} /></button>
                {opening === set.id && <span className="spinner dark" aria-label="Đang mở bộ đề" />}
              </td>
            </tr>)}</tbody>
          </table></div>
      ) : !topics.length ? <EmptyState icon="layers" title="Chưa có chủ đề"
        text="Chủ đề giúp gắn câu hỏi và gợi ý tài liệu ôn tập theo đúng phần học sinh còn yếu."
        action={<button type="button" onClick={() => { setEditingTopic(null); setTopicOpen(true); }}><Icon name="plus" />Thêm chủ đề</button>} />
        : !visibleTopics.length ? <EmptyState icon="search" title="Không tìm thấy chủ đề phù hợp" />
        : <div className="table-wrap"><table aria-label="Chủ đề" role="table" className="table table-stacked">
          <thead role="rowgroup"><tr role="row"><th role="columnheader">Chủ đề</th><th role="columnheader">Mã</th><th role="columnheader">Khối</th><th role="columnheader" aria-label="Thao tác" /></tr></thead>
          <tbody role="rowgroup">{visibleTopics.map((topic) => <tr role="row" key={topic.id}>
            <td role="cell"><span className="cell-title"><span className="row-icon"><Icon name="layers" width={18} height={18} /></span>{topic.name}</span></td>
            <td role="cell" data-label="Mã chủ đề"><code>{topic.slug}</code></td>
            <td role="cell" data-label="Khối lớp"><Badge tone="red">Khối {topic.grade_level}</Badge></td>
            <td role="cell" className="cell-end nowrap">
              <button type="button" className="icon-button subtle" aria-label={`Sửa ${topic.name}`} title="Sửa chủ đề"
                onClick={() => { setEditingTopic(topic); setTopicOpen(true); }}><Icon name="edit" width={17} height={17} /></button>
              <button type="button" className="icon-button subtle danger" aria-label={`Xoá ${topic.name}`} title="Xoá chủ đề"
                onClick={() => deleteTopic(topic)}><Icon name="trash" width={17} height={17} /></button>
            </td>
          </tr>)}</tbody>
        </table></div>}
    </section>

    <Drawer open={Boolean(detail)} onClose={() => setDetail(null)} size="lg" title={detail?.title ?? ""}
      description={detail ? `${detail.questions?.length ?? 0} câu · tổng ${total} điểm` : undefined}
      footer={<>
        <button type="button" className="secondary" onClick={() => setDetail(null)}>Đóng</button>
        {detail && <button type="button" className="secondary danger-text" disabled={retrying === detail.id}
          onClick={() => deleteSet(detail)}><Icon name="trash" />Xoá bộ đề</button>}
        {detail && detail.status === "ready" && <Link className="action secondary" href={`/lop-hoc/bo-de/sua?id=${detail.id}`}>
          <Icon name="file" />Sửa bộ đề</Link>}
        {detail && detail.status !== "ready" && detail.status !== undefined ? null
          : <Link className="action" href="/lop-hoc/bai-giao?tao=1"><Icon name="clipboard" />Giao bài từ bộ đề</Link>}
      </>}>
      {detail?.description && <p className="lead-text">{detail.description}</p>}
      {detail?.status === "failed" && <p className="form-error" role="alert">{detail.import_error}</p>}
      {detail && <div className="set-sources">
        <button type="button" className="secondary small" onClick={() => void downloadSource(detail, "questions")}>
          <Icon name="download" width={16} height={16} />Tệp đề gốc</button>
        <button type="button" className="secondary small" onClick={() => void downloadSource(detail, "rubric")}>
          <Icon name="download" width={16} height={16} />Tệp barem gốc</button>
        <button type="button" className="secondary small" disabled={retrying === detail.id} onClick={() => reanalyse(detail)}>
          <Icon name="sparkle" width={16} height={16} />Phân tích lại từ tệp gốc</button>
        {detail.status === "ready" && <button type="button" className="secondary small"
          disabled={retrying === detail.id || detail.notes_status === "pending"} onClick={() => prepareNotes(detail)}>
          <Icon name="book" width={16} height={16} />
          {detail.notes_status === "ready" ? "Soạn lại kiến thức liên quan" : "Soạn kiến thức liên quan"}</button>}
      </div>}
      {detail?.notes_status === "pending" && <p className="muted"><span className="spinner dark small" /> AI đang soạn công thức và
        kiến thức liên quan cho từng câu. Học sinh sẽ thấy phần này khi xem kết quả.</p>}
      {detail?.notes_status === "failed" && <p className="form-error">Chưa soạn được kiến thức liên quan (AI bận). Bấm “Soạn kiến thức liên quan” để thử lại.</p>}
      {detail?.import_warnings && detail.import_warnings.length > 0 && <details className="import-warnings">
        <summary>{detail.import_warnings.length} lưu ý khi phân tích</summary>
        <ul>{detail.import_warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
      </details>}
      {detail && <Tabs<"cau" | "de" | "barem"> label="Xem bộ đề" value={detailView} onChange={setDetailView} items={[
        { id: "cau", label: "Câu hỏi đã tách", count: detail.questions?.length ?? 0 },
        { id: "de", label: "Đề gốc" }, { id: "barem", label: "Barem gốc" },
      ]} />}
      {detail && detailView !== "cau" && <OriginalFile key={detailView} token={token}
        src={`/question-sets/${detail.id}/sources/${detailView === "de" ? "questions" : "rubric"}/view`}
        title={detailView === "de" ? "Tệp đề gốc" : "Tệp barem gốc"} />}
      {detailView === "cau" && <><ol className="question-list" start={detailPage * 30 + 1}>{detail?.questions?.slice(detailPage * 30, detailPage * 30 + 30).map((question, offset) => {
        const index = detailPage * 30 + offset;
        return <li key={question.id}>
        <div className="question-head">
          <span className="question-no">Câu {index + 1}</span>
          {topicName(question.topic_id) && <Badge>{topicName(question.topic_id)}</Badge>}
          <Badge tone="red">{question.max_score} điểm</Badge>
        </div>
        <p className="question-prompt"><PromptText text={question.prompt_md} /></p>
        {question.answer_key && <p className="question-answer"><strong>Đáp án</strong><MathText text={question.answer_key} /></p>}
        {question.rubric && question.rubric.length > 0 && <ul className="rubric-preview">{question.rubric.map((item) => <li key={item.code}>
          <span><MathText text={item.description} />{item.required && <em> · bắt buộc</em>}</span><b>{item.points}đ</b>
        </li>)}</ul>}
        {question.study_notes && <details className="study-notes-box">
          <summary>Công thức và kiến thức liên quan (học sinh xem sau khi nộp)</summary>
          <StudyNotesView notes={question.study_notes} />
        </details>}
      </li>;
      })}</ol>
      <Pager page={detailPage} pages={Math.ceil((detail?.questions?.length ?? 0) / 30)} total={detail?.questions?.length ?? 0}
        onChange={(next) => { setDetailPage(next); document.querySelector(".drawer .layer-body")?.scrollTo({ top: 0, behavior: "smooth" }); }} /></>}
    </Drawer>

    <TopicDrawer open={topicOpen} topic={editingTopic} onClose={() => { setTopicOpen(false); setEditingTopic(null); }} />
  </>;
}

function TopicDrawer({ open, topic, onClose }: { open: boolean; topic: Topic | null; onClose: () => void }) {
  const { token } = useSession();
  const { reloadTopics } = useData();
  const { push } = useToast();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [edited, setEdited] = useState(false);
  const [grade, setGrade] = useState(9);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // Mở để sửa: điền sẵn chủ đề đang chọn; mở để thêm: để trống.
  useEffect(() => {
    if (!open) return;
    setName(topic?.name ?? "");
    setSlug(topic?.slug ?? "");
    setGrade(topic?.grade_level ?? 9);
    setEdited(Boolean(topic));
    setError("");
  }, [open, topic]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const body = { name, slug, grade_level: grade };
    (topic ? request(token, `/topics/${topic.id}`, body, "PUT") : request(token, "/topics", body))
      .then(async () => {
        await reloadTopics();
        push({ tone: "success", title: topic ? "Đã lưu chủ đề" : "Đã thêm chủ đề", text: name });
        setName(""); setSlug(""); setEdited(false);
        onClose();
      })
      .catch((failure: Error) => setError(failure.message))
      .finally(() => setBusy(false));
  }

  return <Drawer open={open} onClose={onClose} title={topic ? "Sửa chủ đề" : "Thêm chủ đề"}
    description="Ví dụ: Phương trình bậc hai, Hệ thức lượng…"
    footer={<>
      <button type="button" className="secondary" onClick={onClose}>Huỷ</button>
      <button form="topic-form" disabled={busy} data-loading={busy || undefined}>{topic ? "Lưu thay đổi" : "Thêm chủ đề"}</button>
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
      <label>Khối<select name="grade_level" value={grade} onChange={(event) => setGrade(Number(event.target.value))} required>
        {[6, 7, 8, 9, 10, 11, 12].map((value) => <option key={value} value={value}>Khối {value}</option>)}
      </select></label>
    </form>
  </Drawer>;
}

export default function Page() {
  return <Suspense fallback={<SkeletonRows />}><QuestionBank /></Suspense>;
}
