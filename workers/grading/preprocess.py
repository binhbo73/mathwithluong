from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from math import isfinite
from threading import Lock

import pypdfium2 as pdfium
from PIL import Image, ImageOps


PREPROCESS_VERSION = "raster-v1"
MAX_SIDE = 1600
MAX_INPUT_BYTES = 12 * 1024 * 1024
pdfium_lock = Lock()


class InvalidDocument(ValueError):
    pass


@dataclass(frozen=True)
class Page:
    number: int
    jpeg: bytes
    cropped_fraction: float = 0


def encode_page(image: Image.Image, crop_top: float) -> tuple[bytes, float]:
    with ImageOps.exif_transpose(image) as oriented:
        with oriented.convert("RGBA") as rgba:
            with Image.new("RGB", rgba.size, "white") as background:
                background.paste(rgba, mask=rgba.getchannel("A"))
                top = int(background.height * crop_top)
                with background.crop((0, top, background.width, background.height)) as page:
                    page.thumbnail((MAX_SIDE, MAX_SIDE))
                    with ImageOps.autocontrast(page.convert("L"), cutoff=1) as normalized:
                        output = BytesIO()
                        normalized.save(output, "JPEG", quality=82, optimize=True)
                        return output.getvalue(), top / background.height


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
                        with closing(page.render(scale=min(2, MAX_SIDE / max(width, height)))) as bitmap:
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
                with closing(page.render(scale=min(2, MAX_SIDE / max(width, height)))) as bitmap:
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
        for jpeg, fraction in render_file(read(entry["storage_key"]), entry["mime"], entry["page_count"], crop_top):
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
            pages.append(Page(number, jpeg, fraction))
    if not pages:
        raise InvalidDocument("no_pages")
    return pages, input_hash.hexdigest(), warnings
