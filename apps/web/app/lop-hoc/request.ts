export async function request<T>(token: string, path: string, body?: unknown, method?: "PUT" | "PATCH" | "DELETE"): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    method: method ?? (body === undefined ? "GET" : "POST"),
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  return readResponse<T>(response);
}

/** Lỗi từ API, kèm mã HTTP và số giây nên chờ (Retry-After) để có thể tự thử lại. */
export class HttpError extends Error {
  status: number;
  retryAfter: number | null;
  constructor(message: string, status: number, retryAfter: number | null = null) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

async function readResponse<T>(response: Response): Promise<T> {
  if (response.status === 401) throw new HttpError("Phiên đã hết hạn. Hãy đăng xuất và đăng nhập lại.", 401);
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const wait = Number(response.headers.get("retry-after"));
    if (typeof detail === "string") throw new HttpError(detail, response.status, wait > 0 ? wait : null);
    if (Array.isArray(detail)) {
      const messages = detail.map((item) => typeof item === "string" ? item : item?.msg);
      const readable = messages.filter((message): message is string => typeof message === "string");
      if (readable.length) throw new Error(readable.map((message) => message.replace(/^Value error, /, "")).join(" · "));
    }
    throw new Error(response.status === 413 ? "Tệp quá lớn (tối đa 10 MB)." : "Không thể lưu. Kiểm tra lại dữ liệu đã nhập.");
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

/** Gửi nguyên tệp lên API (không cần multipart); tên tệp đi kèm trong tham số filename. */
export async function uploadFile<T>(token: string, path: string, file: File): Promise<T> {
  const separator = path.includes("?") ? "&" : "?";
  const response = await fetch(`/api/backend${path}${separator}filename=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": file.type || "application/octet-stream" },
    body: file,
    cache: "no-store",
  });
  return readResponse<T>(response);
}

export function saveDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Gửi tệp và nhận lại tệp nhị phân (ví dụ bản PDF dựng từ Word). Lỗi trả về giống `uploadFile`. */
export async function uploadForBlob(token: string, path: string, file: File, signal?: AbortSignal): Promise<Blob> {
  const separator = path.includes("?") ? "&" : "?";
  const response = await fetch(`/api/backend${path}${separator}filename=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": file.type || "application/octet-stream" },
    body: file,
    cache: "no-store",
    signal,
  });
  if (!response.ok) await readResponse(response);
  return response.blob();
}

let jobsRunning = false;
let jobsFinished = 0;

/**
 * Nhờ máy chủ chạy việc ngầm (AI chấm bài, đọc đề, soạn công thức). Trên Vercel không có tiến trình nền nên
 * trang đang chờ kết quả gọi hàm này; mỗi lúc chỉ một yêu cầu, cách nhau ít nhất 15 giây, lỗi thì bỏ qua.
 */
export function kickJobs(token: string) {
  if (jobsRunning || Date.now() - jobsFinished < 15_000) return;
  jobsRunning = true;
  fetch("/api/backend/jobs/kick", { method: "POST", headers: { Authorization: `Bearer ${token}` }, cache: "no-store" })
    .catch(() => undefined)
    .finally(() => { jobsRunning = false; jobsFinished = Date.now(); });
}
