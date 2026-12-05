from contextlib import closing
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
from math import isfinite
import os
from threading import Lock

import pypdfium2 as pdfium
from PIL import Image, ImageFilter, ImageMath, ImageOps, ImageStat


# raster-v2: cắt theo mép giấy, làm phẳng ánh sáng (khử bóng), tăng nét, ảnh lớn hơn cho chữ viết tay.
PREPROCESS_VERSION = "raster-v2"
MAX_INPUT_BYTES = 14 * 1024 * 1024  # Gemini nhận tối đa ~20 MB mỗi yêu cầu sau khi mã hoá base64.
pdfium_lock = Lock()


def max_side() -> int:
    """Cạnh dài ảnh gửi AI. 1600 px làm mất nét chữ viết tay nhỏ; 2400 px đọc tốt mà vẫn nhẹ."""
    try:
        return max(1200, min(3200, int(os.getenv("GRADING_MAX_SIDE", "2400"))))
    except ValueError:
        return 2400


MAX_SIDE = max_side()


class InvalidDocument(ValueError):
    pass


Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Page:
    number: int
    jpeg: bytes
    cropped_fraction: float = 0
    # Vùng ảnh đã gửi AI, theo tỉ lệ 0–1 của trang gốc [trái, trên, phải, dưới]; dùng để đổi toạ độ bằng chứng về trang gốc.
    box: Box | None = None
    quality: dict = field(default_factory=dict)


def otsu(histogram: list[int]) -> tuple[int, float]:
    """Ngưỡng Otsu và khoảng cách độ sáng giữa hai lớp (giấy và nền/mực)."""
    total = sum(histogram)
    weighted = sum(index * count for index, count in enumerate(histogram))
    background = background_sum = 0
    best = (0.0, 128, 0.0)
    for threshold, count in enumerate(histogram):
        background += count
        if not background or background == total:
            continue
        background_sum += threshold * count
        mean_dark = background_sum / background
        mean_bright = (weighted - background_sum) / (total - background)
        between = background * (total - background) * (mean_dark - mean_bright) ** 2
        if between > best[0]:
            best = (between, threshold, mean_bright - mean_dark)
    return best[1], best[2]


def longest_run(values: list[float], minimum: float) -> tuple[int, int]:
    start = best_start = best_end = 0
    running = False
    for index, value in enumerate([*values, -1.0]):
        if value >= minimum and not running:
            start, running = index, True
        elif value < minimum and running:
            running = False
            if index - start > best_end - best_start:
                best_start, best_end = start, index
    return best_start, best_end


def paper_box(gray: Image.Image) -> Box:
    """Tìm tờ giấy sáng trên nền bàn tối. Chỉ cắt khi chắc chắn (giấy chiếm 30–96% ảnh, tương phản rõ)."""
    small = gray.copy()
    small.thumbnail((256, 256))
    width, height = small.size
    threshold, separation = otsu(small.histogram())
    if separation < 60 or width < 32 or height < 32:
        return (0.0, 0.0, 1.0, 1.0)
    pixels = small.point(lambda value: 255 if value > threshold else 0).tobytes()
    rows = [pixels[y * width:(y + 1) * width].count(255) / width for y in range(height)]
    columns = [sum(1 for y in range(height) if pixels[y * width + x] == 255) / height for x in range(width)]
    top, bottom = longest_run(rows, 0.5)
    left, right = longest_run(columns, 0.5)
    area = (bottom - top) * (right - left) / (width * height)
    if not 0.3 <= area <= 0.96:
        return (0.0, 0.0, 1.0, 1.0)
    pad = 0.015  # Chừa mép để không cắt mất chữ sát lề.
    return (max(0.0, left / width - pad), max(0.0, top / height - pad),
            min(1.0, right / width + pad), min(1.0, bottom / height + pad))


def flatten_light(gray: Image.Image) -> Image.Image:
    """Khử bóng tay/bóng điện thoại và ánh sáng không đều: chia ảnh cho nền giấy ước lượng (đã xoá nét chữ)."""
    width, height = gray.size
    small = gray.resize((max(1, width // 16), max(1, height // 16)), Image.Resampling.BILINEAR)
    with small.filter(ImageFilter.MaxFilter(5)) as paper, paper.filter(ImageFilter.GaussianBlur(2)) as smooth:
        background = smooth.resize((width, height), Image.Resampling.BILINEAR)
    with background:
        return ImageMath.lambda_eval(
            lambda names: names["convert"](names["min"](names["page"] * 255 / (names["paper"] + 1), 255), "L"),
            page=gray, paper=background,
        )


def page_quality(gray: Image.Image, enhanced: Image.Image) -> dict:
    """Chỉ số để báo giáo viên trang nào khó đọc: độ nét (phương sai Laplacian) và tỉ lệ nét mực."""
    width, height = gray.size
    # Chỉ đo phần trong trang: mép giấy giáp mặt bàn luôn sắc nét, làm ảnh mờ trông như rõ.
    sample = gray.crop((width // 10, height // 10, width - width // 10, height - height // 10))
    sample.thumbnail((1024, 1024))
    with sample, sample.filter(ImageFilter.Kernel((3, 3), [0, 1, 0, 1, -4, 1, 0, 1, 0], scale=1, offset=128)) as edges:
        # Pillow để nguyên điểm ảnh ở viền khi lọc: bỏ viền 2 px kẻo phương sai bị cộng sai.
        with edges.crop((2, 2, max(3, edges.width - 2), max(3, edges.height - 2))) as inner:
            sharpness = ImageStat.Stat(inner).var[0]
    histogram = enhanced.histogram()
    ink = sum(histogram[:128]) / max(1, sum(histogram))
    return {"sharpness": round(sharpness, 1), "ink": round(ink, 4)}


def encode_page(image: Image.Image, crop_top: float) -> tuple[bytes, Box, dict]:
    with ImageOps.exif_transpose(image) as oriented:
        with oriented.convert("RGBA") as rgba:
            with Image.new("RGB", rgba.size, "white") as background:
                background.paste(rgba, mask=rgba.getchannel("A"))
                full_width, full_height = background.size
                top = int(full_height * crop_top)
                with background.crop((0, top, full_width, full_height)).convert("L") as gray:
                    left, upper, right, lower = paper_box(gray)
                    width, height = gray.size
                    region = (int(left * width), int(upper * height), max(int(left * width) + 1, int(right * width)),
                              max(int(upper * height) + 1, int(lower * height)))
                    with gray.crop(region) as paper:
                        paper.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
                        with flatten_light(paper) as flat, ImageOps.autocontrast(flat, cutoff=1) as stretched:
                            with stretched.filter(ImageFilter.UnsharpMask(radius=1.5, percent=60, threshold=3)) as sharp:
                                output = BytesIO()
                                sharp.save(output, "JPEG", quality=85, optimize=True)
                                quality = page_quality(paper, sharp)
                box = (region[0] / full_width, (top + region[1]) / full_height,
                       region[2] / full_width, (top + region[3]) / full_height)
                return output.getvalue(), box, quality


def render_file(data: bytes, mime: str, page_count: int, crop_top: float):
    try:
        if mime == "application/pdf":
            with pdfium_lock, pdfium.PdfDocument(data) as document:
                if len(document) != page_count:
                    raise InvalidDocument("page_count_mismatch")
                for index in range(len(document)):
                    with closing(document[index]) as page:
                        width, height = page.get_size()
                        if not all(isfinite(value) and value > 0 for value in (width, height)):
                            raise InvalidDocument("invalid_page_size")
                        with closing(page.render(scale=min(3, MAX_SIDE / max(width, height)))) as bitmap:
                            with bitmap.to_pil() as image:
                                yield encode_page(image, crop_top)
        elif mime in ("image/jpeg", "image/png") and page_count == 1:
            with Image.open(BytesIO(data)) as image:
                yield encode_page(image, crop_top)
        else:
            raise InvalidDocument("page_count_mismatch")
    except (OSError, pdfium.PdfiumError, Image.DecompressionBombError) as error:
        raise InvalidDocument("unreadable_document") from error


def review_page(data: bytes, mime: str, index: int) -> bytes:
    def as_jpeg(image: Image.Image) -> bytes:
        with image.convert("RGBA") as rgba, Image.new("RGB", rgba.size, "white") as page:
            page.paste(rgba, mask=rgba.getchannel("A"))
            page.thumbnail((MAX_SIDE, MAX_SIDE))
            output = BytesIO()
            page.save(output, "JPEG", quality=87)
            return output.getvalue()

    try:
        if mime == "application/pdf":
            with pdfium_lock, pdfium.PdfDocument(data) as document, closing(document[index]) as page:
                width, height = page.get_size()
                if not all(isfinite(value) and value > 0 for value in (width, height)):
                    raise InvalidDocument("invalid_page_size")
                with closing(page.render(scale=min(3, MAX_SIDE / max(width, height)))) as bitmap:
                    with bitmap.to_pil() as image:
                        return as_jpeg(image)
        with Image.open(BytesIO(data)) as image:
            return as_jpeg(image)
    except (OSError, IndexError, pdfium.PdfiumError, Image.DecompressionBombError) as error:
        raise InvalidDocument("unreadable_document") from error


def prepare(files, read, crop_top: float) -> tuple[list[Page], str, list[str]]:
    pages = []
    warnings = []
    hashes = set()
    input_hash = sha256()
    total_bytes = number = 0
    for entry in files:
        for jpeg, box, quality in render_file(read(entry["storage_key"]), entry["mime"], entry["page_count"], crop_top):
            number += 1
            digest = sha256(jpeg).digest()
            input_hash.update(digest)
            if digest in hashes:
                warnings.append(f"duplicate_page:{number}")
                continue
            hashes.add(digest)
            total_bytes += len(jpeg)
            if total_bytes > MAX_INPUT_BYTES:
                raise InvalidDocument("ocr_input_too_large")
            # Trang có chữ nhưng quá mờ: vẫn gửi AI nhưng chuyển giáo viên kiểm tra. Trang trắng (mặt sau,
            # trang thừa) không cần duyệt: AI tự báo thiếu bài nếu câu nào không có lời giải.
            if quality["ink"] >= 0.002 and quality["sharpness"] < 12:
                warnings.append(f"low_quality_page:{number}")
            pages.append(Page(number, jpeg, box[1], box, quality))
    if not pages:
        raise InvalidDocument("no_pages")
    return pages, input_hash.hexdigest(), warnings
