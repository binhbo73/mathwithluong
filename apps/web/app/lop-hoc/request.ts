export async function request<T>(token: string, path: string, body?: unknown, method?: "PUT"): Promise<T> {
  const response = await fetch(`/api/backend${path}`, {
    method: method ?? (body === undefined ? "GET" : "POST"),
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (response.status === 401) throw new Error("Phiên đã hết hạn. Hãy đăng xuất và đăng nhập lại.");
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    if (typeof detail === "string") throw new Error(detail);
    if (Array.isArray(detail)) {
      const messages = detail.map((item) => typeof item === "string" ? item : item?.msg);
      const readable = messages.filter((message): message is string => typeof message === "string");
      if (readable.length) throw new Error(readable.map((message) => message.replace(/^Value error, /, "")).join(" · "));
    }
    throw new Error("Không thể lưu. Kiểm tra lại dữ liệu đã nhập.");
  }
  return response.json();
}

export function saveDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
