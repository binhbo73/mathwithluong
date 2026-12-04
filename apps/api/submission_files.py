from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageOps
from pypdf import PdfReader
from pypdf.errors import PyPdfError


MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_PIXELS = 24_000_000

IMAGE_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG"}


class InvalidFile(ValueError):
    pass


@dataclass(frozen=True)
class CheckedFile:
    content: bytes
    digest: str
    page_count: int


def check_file(content: bytes, mime: str) -> CheckedFile:
    digest = sha256(content).hexdigest()
    if mime == "application/pdf":
        if not content.startswith(b"%PDF-"):
            raise InvalidFile("Nội dung tệp không phải PDF")
        try:
            pdf = PdfReader(BytesIO(content), strict=True)
            if pdf.is_encrypted:
                raise InvalidFile("PDF có mật khẩu")
            page_count = len(pdf.pages)
        except (PyPdfError, ValueError, KeyError, TypeError, IndexError, RecursionError) as error:
            if isinstance(error, InvalidFile):
                raise
            raise InvalidFile("PDF bị lỗi hoặc chưa tải đủ") from error
        if not 1 <= page_count <= MAX_PAGES:
            raise InvalidFile(f"PDF phải có từ 1 đến {MAX_PAGES} trang")
        return CheckedFile(content, digest, page_count)

    output = BytesIO()
    try:
        with Image.open(BytesIO(content), formats=[IMAGE_FORMATS[mime]]) as image:
            if image.width * image.height > MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
                raise InvalidFile("Ảnh vượt giới hạn độ phân giải hoặc có nhiều khung hình")
            oriented = ImageOps.exif_transpose(image)
            mode = "RGB" if mime == "image/jpeg" else "RGBA"
            with oriented.convert(mode) as normalized:
                normalized.info.clear()
                normalized.save(output, format=IMAGE_FORMATS[mime])
    except (OSError, Image.DecompressionBombError, SyntaxError) as error:
        raise InvalidFile("Ảnh bị lỗi hoặc sai định dạng") from error
    return CheckedFile(output.getvalue(), digest, 1)
