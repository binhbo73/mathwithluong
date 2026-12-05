/**
 * Đưa tệp học sinh chọn về đúng định dạng máy chủ nhận (JPEG, PNG, PDF; tối đa 10 MiB và 24 megapixel)
 * ngay trên trình duyệt. Ảnh HEIC/WebP/AVIF/BMP/GIF, ảnh quá lớn hoặc quá nhiều điểm ảnh được vẽ lại thành JPEG,
 * xoay theo EXIF. Ảnh JPEG/PNG đã hợp lệ được giữ nguyên để không mất nét chữ.
 */
import { assessBitmap, type Quality } from "./image-quality";

const MAX_BYTES = 10 * 1024 * 1024;
const MAX_PIXELS = 24_000_000;
// Đủ rõ cho chữ viết tay trên trang A4 mà vẫn nhẹ khi gửi qua mạng di động.
const MAX_SIDE = 3200;
const IMAGE_NAME = /\.(jpe?g|png|heic|heif|webp|avif|bmp|gif|tiff?)$/i;

/** Tệp đã sẵn sàng gửi, kèm đánh giá chất lượng ảnh (null với PDF hoặc khi trình duyệt không đo được). */
export type Prepared = { file: File; quality: Quality | null };

export class UploadProblem extends Error {}

function renamed(name: string, extension: string) {
  const base = name.replace(/\.[^.]+$/, "") || "bai-lam";
  return `${base}${extension}`;
}

async function decode(file: File): Promise<ImageBitmap> {
  try {
    return await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch {
    if (/hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name)) {
      throw new UploadProblem(`${file.name}: trình duyệt này không mở được ảnh HEIC. Hãy dùng nút “Chụp ảnh bài làm”, `
        + "hoặc trên iPhone chọn Cài đặt › Camera › Định dạng › Tương thích nhất rồi chụp lại.");
    }
    throw new UploadProblem(`${file.name}: không đọc được ảnh, tệp có thể bị hỏng.`);
  }
}

function toBlob(canvas: HTMLCanvasElement, quality: number): Promise<Blob> {
  return new Promise((resolve, reject) => canvas.toBlob(
    (blob) => blob ? resolve(blob) : reject(new UploadProblem("Không chuyển được ảnh sang JPEG.")), "image/jpeg", quality,
  ));
}

export async function prepareUpload(file: File): Promise<Prepared> {
  if (file.size === 0) throw new UploadProblem(`${file.name}: tệp rỗng.`);
  if (file.type === "application/pdf" || /\.pdf$/i.test(file.name)) {
    if (file.size > MAX_BYTES) throw new UploadProblem(`${file.name}: PDF lớn hơn 10 MiB, hãy chia nhỏ hoặc chụp từng trang.`);
    return { file: file.type === "application/pdf" ? file : new File([file], file.name, { type: "application/pdf" }), quality: null };
  }
  if (!file.type.startsWith("image/") && !IMAGE_NAME.test(file.name)) {
    throw new UploadProblem(`${file.name}: chỉ nhận ảnh chụp bài làm hoặc PDF.`);
  }

  const bitmap = await decode(file);
  try {
    return { file: await encode(file, bitmap, 0), quality: assessBitmap(bitmap) };
  } finally {
    bitmap.close();
  }
}

/** Xoay ảnh theo bội số 90° (học sinh chụp ngang). Ảnh xoay được lưu lại thành JPEG chất lượng cao. */
export async function rotateUpload(file: File, quarterTurns: number): Promise<Prepared> {
  const bitmap = await decode(file);
  try {
    return { file: await encode(file, bitmap, ((quarterTurns % 4) + 4) % 4), quality: assessBitmap(bitmap) };
  } finally {
    bitmap.close();
  }
}

async function encode(file: File, bitmap: ImageBitmap, turns: number): Promise<File> {
  const { width, height } = bitmap;
  const pixels = width * height;
  if (!turns && (file.type === "image/jpeg" || file.type === "image/png") && file.size <= MAX_BYTES && pixels <= MAX_PIXELS) {
    return file;
  }
  let scale = Math.min(1, MAX_SIDE / Math.max(width, height), Math.sqrt(MAX_PIXELS / pixels));
  for (let round = 0; round < 4; round += 1) {
    const canvas = document.createElement("canvas");
    const drawWidth = Math.max(1, Math.round(width * scale));
    const drawHeight = Math.max(1, Math.round(height * scale));
    canvas.width = turns % 2 ? drawHeight : drawWidth;
    canvas.height = turns % 2 ? drawWidth : drawHeight;
    const context = canvas.getContext("2d");
    if (!context) throw new UploadProblem("Trình duyệt không hỗ trợ xử lý ảnh.");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.translate(canvas.width / 2, canvas.height / 2);
    context.rotate((turns * Math.PI) / 2);
    context.drawImage(bitmap, -drawWidth / 2, -drawHeight / 2, drawWidth, drawHeight);
    const blob = await toBlob(canvas, round === 0 ? 0.9 : 0.82);
    canvas.width = canvas.height = 0;
    if (blob.size <= MAX_BYTES) return new File([blob], renamed(file.name, ".jpg"), { type: "image/jpeg" });
    scale *= 0.8;
  }
  throw new UploadProblem(`${file.name}: ảnh quá lớn, hãy chụp lại với độ phân giải thấp hơn.`);
}
