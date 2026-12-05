/**
 * Đo chất lượng ảnh bài làm ngay trên điện thoại, trước khi gửi: mờ, tối, lóa, bóng đổ, ảnh quá nhỏ, không thấy chữ.
 * Chặn ảnh xấu lúc học sinh còn cầm bài thì rẻ hơn nhiều so với phát hiện khi chấm. Không gọi mạng, chạy < 100 ms.
 *
 * Ngưỡng được chọn bảo thủ: "bad" chỉ khi gần như chắc chắn AI không đọc được; "warn" là nên chụp lại.
 */

export type QualityIssue = { code: string; level: "warn" | "bad"; message: string };
export type Quality = {
  verdict: "good" | "warn" | "bad";
  issues: QualityIssue[];
  metrics: { sharpness: number; brightness: number; glare: number; shadow: number; ink: number; shortSide: number };
};

// Ảnh được thu về cạnh dài 1024 px rồi mới đo, để chỉ số không phụ thuộc độ phân giải máy ảnh.
const ANALYSIS_SIDE = 1024;
const GRID = 6;

function grayscale(bitmap: ImageBitmap): { gray: Float32Array; width: number; height: number } {
  const scale = Math.min(1, ANALYSIS_SIDE / Math.max(bitmap.width, bitmap.height));
  const width = Math.max(1, Math.round(bitmap.width * scale));
  const height = Math.max(1, Math.round(bitmap.height * scale));
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("canvas");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, width, height);
  context.drawImage(bitmap, 0, 0, width, height);
  const { data } = context.getImageData(0, 0, width, height);
  canvas.width = canvas.height = 0;
  const gray = new Float32Array(width * height);
  for (let index = 0, pixel = 0; pixel < gray.length; index += 4, pixel += 1) {
    gray[pixel] = 0.299 * data[index] + 0.587 * data[index + 1] + 0.114 * data[index + 2];
  }
  return { gray, width, height };
}

/** Đo trên ảnh xám; tách riêng để kiểm thử không cần trình duyệt. */
export function measure(gray: Float32Array, width: number, height: number, shortSide: number): Quality {
  // Độ nét: phương sai Laplacian ở vùng giữa (bỏ 8% mép, nơi thường là mặt bàn hoặc mép giấy).
  const marginX = Math.floor(width * 0.08), marginY = Math.floor(height * 0.08);
  let sum = 0, sumSquares = 0, count = 0;
  for (let y = Math.max(1, marginY); y < Math.min(height - 1, height - marginY); y += 1) {
    for (let x = Math.max(1, marginX); x < Math.min(width - 1, width - marginX); x += 1) {
      const at = y * width + x;
      const laplacian = 4 * gray[at] - gray[at - 1] - gray[at + 1] - gray[at - width] - gray[at + width];
      sum += laplacian;
      sumSquares += laplacian * laplacian;
      count += 1;
    }
  }
  const sharpness = count ? sumSquares / count - (sum / count) ** 2 : 0;

  // Độ sáng và lóa (điểm cháy sáng).
  let total = 0, glareCount = 0;
  for (const value of gray) {
    total += value;
    if (value >= 250) glareCount += 1;
  }
  const brightness = total / gray.length;
  const glare = glareCount / gray.length;

  // Mỗi ô lưới lấy phân vị 75% làm "màu giấy" tại chỗ. Mực = điểm tối hơn hẳn màu giấy của chính ô đó,
  // nên vùng bóng đổ không bị tính nhầm là mực. Bóng đổ = chênh lệch màu giấy giữa các ô phía trong.
  const cellWidth = Math.max(1, Math.floor(width / GRID)), cellHeight = Math.max(1, Math.floor(height / GRID));
  const innerPaper: number[] = [];
  let inkCount = 0, sampled = 0;
  for (let row = 0; row < GRID; row += 1) {
    for (let column = 0; column < GRID; column += 1) {
      const values: number[] = [];
      for (let y = row * cellHeight; y < Math.min(height, (row + 1) * cellHeight); y += 1) {
        for (let x = column * cellWidth; x < Math.min(width, (column + 1) * cellWidth); x += 1) values.push(gray[y * width + x]);
      }
      if (!values.length) continue;
      const sorted = Float32Array.from(values).sort();
      const paper = sorted[Math.floor(sorted.length * 0.75)];
      const limit = paper - Math.max(25, paper * 0.35);
      for (const value of values) if (value < limit) inkCount += 1;
      sampled += values.length;
      if (row > 0 && row < GRID - 1 && column > 0 && column < GRID - 1) innerPaper.push(paper);
    }
  }
  const shadow = innerPaper.length ? Math.max(...innerPaper) - Math.min(...innerPaper) : 0;
  const ink = sampled ? inkCount / sampled : 0;

  const issues: QualityIssue[] = [];
  if (shortSide < 700) issues.push({ code: "small", level: "bad", message: "Ảnh quá nhỏ, chữ sẽ không đọc được. Hãy chụp lại gần hơn." });
  else if (shortSide < 1000) issues.push({ code: "small", level: "warn", message: "Ảnh hơi nhỏ, nên chụp gần hơn để chữ to và rõ." });
  // Một dòng chữ trên trang A4 đã cho tỉ lệ mực khoảng 0,1%: dưới 0,04% coi như không thấy chữ.
  const empty = ink < 0.0004;
  if (empty) issues.push({ code: "empty", level: "bad", message: "Không thấy chữ rõ trên ảnh: ảnh bị mờ, quá tối hoặc chụp nhầm trang. Hãy chụp lại." });
  else if (sharpness < 25) issues.push({ code: "blurry", level: "bad", message: "Ảnh bị mờ hoặc rung tay. Giữ máy yên, chạm vào chữ để lấy nét rồi chụp lại." });
  else if (sharpness < 70) issues.push({ code: "blurry", level: "warn", message: "Ảnh hơi mờ. Nên chạm vào chữ để lấy nét rồi chụp lại." });
  if (brightness < 60) issues.push({ code: "dark", level: "bad", message: "Ảnh quá tối. Chụp ở chỗ sáng hơn hoặc bật đèn." });
  else if (brightness < 95) issues.push({ code: "dark", level: "warn", message: "Ảnh hơi tối, nên chụp ở chỗ sáng hơn." });
  if (glare > 0.2) issues.push({ code: "glare", level: "bad", message: "Ảnh bị lóa sáng, mất chữ. Tắt đèn flash, nghiêng máy tránh ánh đèn." });
  else if (glare > 0.08) issues.push({ code: "glare", level: "warn", message: "Có vùng bị lóa sáng. Nên tắt đèn flash và tránh ánh đèn chiếu thẳng." });
  if (shadow > 120) issues.push({ code: "shadow", level: "warn", message: "Có bóng đổ trên trang (bóng tay hoặc điện thoại). Nên chụp lại cho đều sáng." });

  const verdict = issues.some((issue) => issue.level === "bad") ? "bad" : issues.length ? "warn" : "good";
  const round = (value: number, digits = 1) => Math.round(value * 10 ** digits) / 10 ** digits;
  return {
    verdict, issues,
    metrics: { sharpness: round(sharpness), brightness: round(brightness), glare: round(glare, 3), shadow: round(shadow), ink: round(ink, 4), shortSide },
  };
}

export function assessBitmap(bitmap: ImageBitmap): Quality | null {
  try {
    const { gray, width, height } = grayscale(bitmap);
    return measure(gray, width, height, Math.min(bitmap.width, bitmap.height));
  } catch {
    return null; // Trình duyệt không hỗ trợ canvas: bỏ qua kiểm tra, máy chủ vẫn kiểm tra lại.
  }
}
