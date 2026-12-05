"""Đổi tài liệu văn phòng (Word, PowerPoint, Excel, OpenDocument, RTF) sang PDF giống hệt bản gốc.

PDF giữ nguyên bố cục, bảng và công thức (kể cả MathType, vốn chỉ là ảnh WMF trong tệp Word) nên dùng cho:
- bản xem tệp gốc cạnh bộ đề (trình duyệt hiển thị PDF trực tiếp);
- AI đọc đề/barem bằng hình khi chữ rút ra từ tệp bị thiếu công thức.

Bộ chuyển: LibreOffice (máy chủ Linux, hoặc Windows đã cài) rồi đến Microsoft Office qua COM (chỉ Windows).
Chọn bằng ``DOCUMENT_RENDERER`` = auto | libreoffice | office | off. Macro luôn bị tắt khi mở tệp.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

OFFICE_TYPES = {
    ".doc": "word", ".docx": "word", ".docm": "word", ".dot": "word", ".dotx": "word", ".odt": "word", ".rtf": "word",
    ".ppt": "powerpoint", ".pptx": "powerpoint", ".pps": "powerpoint", ".ppsx": "powerpoint", ".odp": "powerpoint",
    ".xls": "excel", ".xlsx": "excel", ".xlsm": "excel", ".ods": "excel",
}
TIMEOUT = 120
CACHE_LIMIT = 200
_lock = threading.Lock()

# Đường dẫn tệp đi qua biến môi trường, không ghép vào câu lệnh. AutomationSecurity = 3: tắt mọi macro.
# Chỉ tắt ứng dụng khi không còn tài liệu nào mở, để không bao giờ đóng tài liệu người dùng đang mở.
POWERSHELL = {
    "word": r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Word.Application
try {
  $app.Visible = $false; $app.DisplayAlerts = 0; $app.AutomationSecurity = 3
  $doc = $app.Documents.Open($env:RENDER_IN, $false, $true, $false)
  try { $doc.ExportAsFixedFormat($env:RENDER_OUT, 17) } finally { $doc.Close($false) }
} finally { try { if ($app.Documents.Count -eq 0) { $app.Quit() } } catch {} }
""",
    "powerpoint": r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {
  $app.AutomationSecurity = 3; $app.DisplayAlerts = 1
  $deck = $app.Presentations.Open($env:RENDER_IN, -1, 0, 0)
  try { $deck.SaveAs($env:RENDER_OUT, 32) } finally { $deck.Close() }
} finally { try { if ($app.Presentations.Count -eq 0) { $app.Quit() } } catch {} }
""",
    "excel": r"""
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject Excel.Application
try {
  $app.Visible = $false; $app.DisplayAlerts = $false; $app.AutomationSecurity = 3
  $book = $app.Workbooks.Open($env:RENDER_IN, 0, $true)
  try { $book.ExportAsFixedFormat(0, $env:RENDER_OUT) } finally { $book.Close($false) }
} finally { try { if ($app.Workbooks.Count -eq 0) { $app.Quit() } } catch {} }
""",
}


class RenderUnavailable(RuntimeError):
    """Máy chủ không có bộ chuyển nào dùng được."""


class RenderFailed(ValueError):
    """Tệp không đổi được sang PDF (hỏng, có mật khẩu, quá thời gian)."""


def office_kind(filename: str) -> str | None:
    return OFFICE_TYPES.get(os.path.splitext(filename.lower())[1])


def libreoffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                      r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                      "/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice",
                      "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if os.path.exists(candidate):
            return candidate
    return None


def office_available(kind: str) -> bool:
    if sys.platform != "win32":
        return False
    executable = {"word": "WINWORD.EXE", "powerpoint": "POWERPNT.EXE", "excel": "EXCEL.EXE"}[kind]
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    return any(
        (Path(root) / "Microsoft Office" / folder / executable).exists()
        for root in roots for folder in ("root/Office16", "Office16", "root/Office15", "Office15")
    )


def renderer(kind: str) -> str | None:
    choice = os.getenv("DOCUMENT_RENDERER", "auto").lower()
    if choice == "off":
        return None
    if choice in ("auto", "libreoffice") and libreoffice():
        return "libreoffice"
    if choice in ("auto", "office") and office_available(kind):
        return "office"
    return None


def can_render(filename: str) -> bool:
    kind = office_kind(filename)
    return kind is not None and renderer(kind) is not None


def cache_dir() -> Path:
    path = Path(os.getenv("DOCUMENT_RENDER_CACHE") or Path(tempfile.gettempdir()) / "mathwithluong-render")
    path.mkdir(parents=True, exist_ok=True)
    return path


def trim_cache(directory: Path) -> None:
    files = sorted(directory.glob("*.pdf"), key=lambda item: item.stat().st_mtime, reverse=True)
    for stale in files[CACHE_LIMIT:]:
        stale.unlink(missing_ok=True)


def run_libreoffice(source: Path, work: Path) -> Path:
    profile = (work / "profile").resolve().as_uri()
    command = [libreoffice(), "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nofirststartwizard",
               f"-env:UserInstallation={profile}", "--convert-to", "pdf", "--outdir", str(work), str(source)]
    subprocess.run(command, check=True, timeout=TIMEOUT, capture_output=True)
    return work / f"{source.stem}.pdf"


def run_office(kind: str, source: Path, work: Path) -> Path:
    target = work / "output.pdf"
    environment = {**os.environ, "RENDER_IN": str(source.resolve()), "RENDER_OUT": str(target.resolve())}
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", POWERSHELL[kind]],
        check=True, timeout=TIMEOUT, capture_output=True, env=environment,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return target


def to_pdf(content: bytes, filename: str) -> bytes:
    """PDF của tài liệu, lấy từ bộ đệm nếu cùng nội dung đã đổi trước đó."""
    kind = office_kind(filename)
    if kind is None:
        raise RenderFailed("Định dạng này không cần đổi sang PDF")
    engine = renderer(kind)
    if engine is None:
        raise RenderUnavailable("Máy chủ chưa có LibreOffice hoặc Microsoft Office để hiển thị bản gốc")
    extension = os.path.splitext(filename.lower())[1]
    digest = hashlib.sha256(content).hexdigest()
    directory = cache_dir()
    cached = directory / f"{digest}.pdf"
    if cached.exists():
        os.utime(cached)
        return cached.read_bytes()
    # Office qua COM và LibreOffice cùng một hồ sơ đều không chạy song song an toàn: chuyển từng tệp một.
    with _lock, tempfile.TemporaryDirectory(prefix="render-") as folder:
        work = Path(folder)
        source = work / f"source{extension}"
        source.write_bytes(content)
        try:
            output = run_libreoffice(source, work) if engine == "libreoffice" else run_office(kind, source, work)
        except subprocess.TimeoutExpired as error:
            raise RenderFailed("Đổi tệp sang PDF quá lâu, hãy thử lại hoặc lưu tệp thành PDF") from error
        except (subprocess.CalledProcessError, OSError) as error:
            raise RenderFailed("Không mở được tệp để hiển thị (tệp hỏng hoặc có mật khẩu)") from error
        if not output.exists() or not output.read_bytes().startswith(b"%PDF-"):
            raise RenderFailed("Không tạo được bản PDF của tệp")
        data = output.read_bytes()
    partial = directory / f"{digest}.{uuid.uuid4().hex}.tmp"
    partial.write_bytes(data)
    partial.replace(cached)
    trim_cache(directory)
    return data
