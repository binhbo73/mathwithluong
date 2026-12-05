import io
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from apps.api import document_import, document_render
from apps.api.document_import import needs_visual, read_document
from apps.api.document_render import RenderFailed, RenderUnavailable, can_render, office_kind, renderer, to_pdf

W = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:v="urn:schemas-microsoft-com:vml" '
     'xmlns:o="urn:schemas-microsoft-com:office:office" '
     'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
PDF = b"%PDF-1.7\n% gia lap\n"


def docx(body: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>')
    return buffer.getvalue()


PLAIN = docx('<w:p><w:r><w:t>Câu 1. Tính 2 + 3.</w:t></w:r></w:p>')
# MathType trong Word: một đối tượng OLE kèm ảnh WMF, không có chữ nào của công thức.
MATHTYPE = docx('<w:p><w:r><w:t>Câu 1. Rút gọn </w:t></w:r><w:r><w:object><v:shape><v:imagedata r:id="rId5"/></v:shape>'
                '<o:OLEObject ProgID="Equation.DSMT4"/></w:object></w:r></w:p>')


class Renderer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        env = patch.dict(os.environ, {"DOCUMENT_RENDER_CACHE": folder.name, "DOCUMENT_RENDERER": "auto"})
        env.start()
        self.addCleanup(env.stop)

    def fake_libreoffice(self, data=PDF):
        calls = []

        def run(source, work):
            calls.append(source.read_bytes())
            target = work / f"{source.stem}.pdf"
            target.write_bytes(data)
            return target
        return calls, run

    def test_office_kinds(self):
        self.assertEqual(office_kind("De Thi.DOCX"), "word")
        self.assertEqual(office_kind("barem.rtf"), "word")
        self.assertEqual(office_kind("slide.pptx"), "powerpoint")
        self.assertEqual(office_kind("diem.ods"), "excel")
        self.assertIsNone(office_kind("de.pdf"))
        self.assertIsNone(office_kind("anh.png"))

    def test_renderer_choice(self):
        with patch.object(document_render, "libreoffice", return_value="/usr/bin/soffice"), \
                patch.object(document_render, "office_available", return_value=True):
            self.assertEqual(renderer("word"), "libreoffice")
            with patch.dict(os.environ, {"DOCUMENT_RENDERER": "office"}):
                self.assertEqual(renderer("word"), "office")
            with patch.dict(os.environ, {"DOCUMENT_RENDERER": "off"}):
                self.assertIsNone(renderer("word"))
                self.assertFalse(can_render("de.docx"))
        with patch.object(document_render, "libreoffice", return_value=None), \
                patch.object(document_render, "office_available", return_value=True):
            self.assertEqual(renderer("word"), "office")
            with patch.dict(os.environ, {"DOCUMENT_RENDERER": "libreoffice"}):
                self.assertIsNone(renderer("word"))
        with patch.object(document_render, "libreoffice", return_value=None), \
                patch.object(document_render, "office_available", return_value=False):
            self.assertFalse(can_render("de.docx"))
            with self.assertRaises(RenderUnavailable):
                to_pdf(PLAIN, "de.docx")

    def test_converts_once_then_uses_cache(self):
        calls, run = self.fake_libreoffice()
        with patch.object(document_render, "libreoffice", return_value="soffice"), \
                patch.object(document_render, "run_libreoffice", side_effect=run):
            self.assertEqual(to_pdf(MATHTYPE, "de.docx"), PDF)
            self.assertEqual(to_pdf(MATHTYPE, "ten-khac.docx"), PDF)
            self.assertEqual(calls, [MATHTYPE])
            self.assertEqual(len(list(self.cache.glob("*.pdf"))), 1)
            self.assertEqual(list(self.cache.glob("*.tmp")), [])
            to_pdf(PLAIN, "de.docx")
            self.assertEqual(len(calls), 2)

    def test_cache_is_bounded(self):
        calls, run = self.fake_libreoffice()
        with patch.object(document_render, "CACHE_LIMIT", 2), \
                patch.object(document_render, "libreoffice", return_value="soffice"), \
                patch.object(document_render, "run_libreoffice", side_effect=run):
            for index in range(4):
                to_pdf(docx(f"<w:p><w:r><w:t>Câu {index}</w:t></w:r></w:p>"), "de.docx")
        self.assertEqual(len(list(self.cache.glob("*.pdf"))), 2)

    def test_failures(self):
        with patch.object(document_render, "libreoffice", return_value="soffice"):
            for error in (subprocess.TimeoutExpired("soffice", 120), subprocess.CalledProcessError(1, "soffice"), OSError()):
                with patch.object(document_render, "run_libreoffice", side_effect=error), self.assertRaises(RenderFailed):
                    to_pdf(PLAIN, "de.docx")
            _, not_pdf = self.fake_libreoffice(b"<html>loi</html>")
            with patch.object(document_render, "run_libreoffice", side_effect=not_pdf), self.assertRaises(RenderFailed):
                to_pdf(PLAIN, "de.docx")
            with self.assertRaises(RenderFailed):
                to_pdf(PDF, "de.pdf")
        self.assertEqual(list(self.cache.glob("*.pdf")), [])

    def test_office_script_gets_paths_from_environment(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(document_render.subprocess, "run") as run:
            work = Path(folder)
            document_render.run_office("word", work / "source.docx", work)
        command, options = run.call_args.args[0], run.call_args.kwargs
        self.assertNotIn(str(work), " ".join(command))
        self.assertEqual(options["env"]["RENDER_OUT"], str((work / "output.pdf").resolve()))
        self.assertIn("AutomationSecurity = 3", document_render.POWERSHELL["word"])


class VisualReading(unittest.TestCase):
    def test_detects_formulas_stored_as_pictures(self):
        self.assertTrue(needs_visual(MATHTYPE, ".docx"))
        self.assertFalse(needs_visual(PLAIN, ".docx"))
        self.assertTrue(needs_visual(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64, ".doc"))
        self.assertTrue(needs_visual(rb"{\rtf1 Cau 1 {\object\objemb}}", ".rtf"))
        self.assertFalse(needs_visual(rb"{\rtf1 Cau 1. Tinh 2+3}", ".rtf"))
        self.assertFalse(needs_visual(b"PKbroken", ".docx"))
        self.assertFalse(needs_visual("Câu 1. 2+3".encode(), ".txt"))

    def test_reads_rendered_pages_when_formulas_are_pictures(self):
        page = Image.new("RGB", (20, 20), "white")
        env = {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "khoa-thu"}
        with patch.dict(os.environ, env), \
                patch.object(document_render, "can_render", return_value=True), \
                patch.object(document_render, "to_pdf", return_value=PDF) as convert, \
                patch.object(document_import, "render_pdf", return_value=[page]), \
                patch.object(document_import, "ocr_images", return_value="Câu 1. Rút gọn $\\sqrt{x}$") as ocr:
            document = read_document(MATHTYPE, "de.docx", True)
            self.assertEqual(document.text, "Câu 1. Rút gọn $\\sqrt{x}$")
            self.assertIn("MathType", document.warnings[0])
            convert.assert_called_once()
            ocr.assert_called_once_with([page])
            # Không có công thức dạng ảnh, hoặc không yêu cầu đọc bằng hình: đọc chữ như cũ, không gọi AI.
            self.assertIn("Tính 2 + 3", read_document(PLAIN, "de.docx", True).text)
            self.assertIn("Rút gọn", read_document(MATHTYPE, "de.docx").text)
            self.assertEqual(ocr.call_count, 1)

    def test_falls_back_to_text_when_rendering_is_unavailable(self):
        with patch.dict(os.environ, {"IMPORT_AI": "gemini", "GEMINI_API_KEY": "khoa-thu"}), \
                patch.object(document_render, "can_render", return_value=True), \
                patch.object(document_render, "to_pdf", side_effect=RenderFailed("hong")), \
                patch.object(document_import, "ocr_images") as ocr:
            self.assertIn("Rút gọn", read_document(MATHTYPE, "de.docx", True).text)
        with patch.dict(os.environ, {"IMPORT_AI": "", "IMPORT_EXTERNAL_OCR": "", "GEMINI_API_KEY": ""}), \
                patch.object(document_render, "to_pdf") as convert:
            self.assertIn("Rút gọn", read_document(MATHTYPE, "de.docx", True).text)
            convert.assert_not_called()
        ocr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
