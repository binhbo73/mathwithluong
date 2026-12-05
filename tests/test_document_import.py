import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image

from apps.api.database import database_engine
from apps.api.document_import import (
    ImportFailed, parse_question_set, parse_rubric, preview_document, read_document,
)
from apps.api.main import app

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" ' \
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'

QUESTION_TEXT = """ĐỀ KIỂM TRA 15 PHÚT
Môn Toán 9
Câu 1 (3 điểm). Giải phương trình x² − 5x + 6 = 0.
Chủ đề: Phương trình bậc hai
Đáp án: x = 2 hoặc x = 3
Câu 2. Rút gọn A = √50 − 3√8 + √18.
Điểm: 4
Lời giải:
A = 5√2 − 6√2 + 3√2
A = 2√2
"""

RUBRIC_TEXT = """HƯỚNG DẪN CHẤM
Câu 1 (3 điểm)
- Tính đúng Δ = 1 (bắt buộc) ... 1 điểm
- Tìm đúng x₁ = 3: 1đ
- Tìm đúng x₂ = 2 (1đ)
Lưu ý: chấp nhận cách nhẩm nghiệm.
Câu 2 (4 điểm)
a) Đưa các căn về dạng k√2 ...... 2,0 đ
0,5đ: Cộng trừ đúng
* Kết luận A = 2√2 – 1,5 điểm
"""


def zip_bytes(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def docx(body: str) -> bytes:
    return zip_bytes({"word/document.xml": f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>'})


def para(text: str) -> str:
    return f"<w:p><w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def xlsx(rows: list[list[str]]) -> bytes:
    strings, cells = [], []
    for r, row in enumerate(rows, start=1):
        values = []
        for c, value in enumerate(row):
            ref = f"{chr(65 + c)}{r}"
            if value.replace(".", "", 1).isdigit():
                values.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                strings.append(value)
                values.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        cells.append(f'<row r="{r}">{"".join(values)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    shared = "".join(f"<si><t>{value}</t></si>" for value in strings)
    return zip_bytes({
        "xl/workbook.xml": f"<workbook {ns}/>",
        "xl/sharedStrings.xml": f"<sst {ns}>{shared}</sst>",
        "xl/worksheets/sheet1.xml": f"<worksheet {ns}><sheetData>{''.join(cells)}</sheetData></worksheet>",
    })


def text_pdf(lines: list[str]) -> bytes:
    stream = "BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(f"({line}) '" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


TOPICS = [{"id": "11111111-1111-1111-1111-111111111111", "name": "Phương trình bậc hai", "slug": "phuong-trinh-bac-hai"}]


class QuestionSetFormats(unittest.TestCase):
    def check_two_questions(self, result):
        questions = result["questions"]
        self.assertEqual(len(questions), 2, result)
        self.assertIn("x² − 5x + 6 = 0", questions[0]["prompt_md"])
        self.assertEqual(questions[0]["max_score"], "3")
        self.assertEqual(questions[0]["answer_key"], "x = 2 hoặc x = 3")
        self.assertEqual(questions[1]["max_score"], "4")
        self.assertIn("A = 2√2", questions[1]["answer_key"])
        return questions

    def test_plain_text(self):
        result = parse_question_set(read_document(QUESTION_TEXT.encode(), "de.txt"), TOPICS)
        questions = self.check_two_questions(result)
        self.assertEqual(result["title"], "ĐỀ KIỂM TRA 15 PHÚT")
        self.assertEqual(result["description"], "Môn Toán 9")
        self.assertEqual(questions[0]["topic_id"], TOPICS[0]["id"])
        self.assertNotIn("Chủ đề", questions[0]["prompt_md"])

    def test_utf16_and_windows_1258_text(self):
        self.check_two_questions(parse_question_set(read_document(QUESTION_TEXT.encode("utf-16"), "de.txt"), []))

    def test_docx_with_word_equation_and_table(self):
        equation = ('<m:oMath><m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>'
                    '<m:r><m:t>−4=0</m:t></m:r></m:oMath>')
        body = para("Câu 1 (2 điểm). Giải phương trình ") .replace("</w:p>", equation + "</w:p>") + para("Đáp án: x = ±2")
        result = parse_question_set(read_document(docx(body), "de.docx"), [])
        self.assertEqual(result["questions"][0]["prompt_md"], "Giải phương trình x^2−4=0")
        self.assertEqual(result["questions"][0]["answer_key"], "x = ±2")

        table = "<w:tbl>" + "".join(
            "<w:tr>" + "".join(f"<w:tc>{para(cell)}</w:tc>" for cell in row) + "</w:tr>"
            for row in [["STT", "Đề bài", "Đáp án", "Điểm"], ["1", "Tính 2 + 3", "5", "1,5"], ["2", "Tính 7 − 4", "3", "2"]]
        ) + "</w:tbl>"
        result = parse_question_set(read_document(docx(para("Bộ đề số học") + table), "bang.docx"), [])
        self.assertEqual([q["prompt_md"] for q in result["questions"]], ["Tính 2 + 3", "Tính 7 − 4"])
        self.assertEqual(result["questions"][0]["max_score"], "1.5")

    def test_spreadsheets(self):
        rows = [["Câu hỏi", "Đáp án", "Điểm tối đa", "Chủ đề"],
                ["Giải x² − 5x + 6 = 0", "x = 2; x = 3", "3", "phuong-trinh-bac-hai"],
                ["Tính √49", "7", "1", ""]]
        for name, content in (
            ("de.xlsx", xlsx(rows)),
            ("de.csv", "\n".join(",".join(f'"{c}"' for c in row) for row in rows).encode("utf-8-sig")),
            ("de.tsv", "\n".join("\t".join(row) for row in rows).encode()),
        ):
            with self.subTest(name):
                questions = parse_question_set(read_document(content, name), TOPICS)["questions"]
                self.assertEqual(len(questions), 2)
                self.assertEqual(questions[0]["topic_id"], TOPICS[0]["id"])
                self.assertEqual(questions[1]["answer_key"], "7")

    def test_semicolon_csv_without_extension(self):
        content = "Đề bài;Đáp án;Điểm\nTính 1+1;2;0,5\nTính 2+2;4;0,5\n".encode()
        questions = parse_question_set(read_document(content, "export"), [])["questions"]
        self.assertEqual([q["max_score"] for q in questions], ["0.5", "0.5"])

    def test_opendocument_text_and_pptx(self):
        odt = zip_bytes({
            "mimetype": "application/vnd.oasis.opendocument.text",
            "content.xml": '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                           'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><office:body><office:text>'
                           + "".join(f"<text:p>{line}</text:p>" for line in QUESTION_TEXT.splitlines())
                           + "</office:text></office:body></office:document-content>",
        })
        self.check_two_questions(parse_question_set(read_document(odt, "de.odt"), []))
        slide = ('<p:sld xmlns:p="p" xmlns:a="a"><a:p><a:r><a:t>Câu 1 (2 điểm). Tính 3 × 4</a:t></a:r></a:p>'
                 '<a:p><a:r><a:t>Đáp án: 12</a:t></a:r></a:p></p:sld>')
        pptx = zip_bytes({"ppt/presentation.xml": "<p/>", "ppt/slides/slide1.xml": slide})
        result = parse_question_set(read_document(pptx, "de.pptx"), [])
        self.assertEqual(result["questions"][0]["answer_key"], "12")

    def test_html_rtf_json_latex(self):
        html = "<html><body><h1>Đề ôn</h1><p>Câu 1 (2 điểm). Tính x<sup>2</sup> khi x = 3</p><p>Đáp án: 9</p></body></html>"
        result = parse_question_set(read_document(html.encode(), "de.html"), [])
        self.assertEqual(result["questions"][0]["prompt_md"], "Tính x^2 khi x = 3")

        rtf = r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 C\u226?u 1 (2 \u273?i\u7875?m). T\u237?nh 5 + 5\par \u272?\u225?p \u225?n: 10\par}"
        result = parse_question_set(read_document(rtf.encode(), "de.rtf"), [])
        self.assertEqual(result["questions"][0]["prompt_md"], "Tính 5 + 5")
        self.assertEqual(result["questions"][0]["answer_key"], "10")

        data = {"title": "Bộ JSON", "questions": [{"prompt": "Tính 6:2", "answer": "3", "score": 1}]}
        result = parse_question_set(read_document(json.dumps(data).encode(), "de.json"), [])
        self.assertEqual((result["title"], result["questions"][0]["answer_key"]), ("Bộ JSON", "3"))

        tex = r"\begin{enumerate}\item Câu 1 (1 điểm). Tính $\sqrt{16}$ \\ Đáp án: 4\end{enumerate}"
        result = parse_question_set(read_document(tex.encode(), "de.tex"), [])
        self.assertEqual(result["questions"][0]["answer_key"], "4")

    def test_pdf_with_text_layer(self):
        pdf = text_pdf(["Cau 1 (2 diem). Tinh 8 / 2", "Dap an: 4", "Cau 2 (1 diem). Tinh 9 - 1", "Dap an: 8"])
        questions = parse_question_set(read_document(pdf, "de.pdf"), [])["questions"]
        self.assertEqual([(q["max_score"], q["answer_key"]) for q in questions], [("2", "4"), ("1", "8")])

    def test_separate_answer_section_and_inline_answer_heading(self):
        text = ("Câu 1. Tính 2+2\nCâu 2. Tính 3+3\n\nĐÁP ÁN VÀ BIỂU ĐIỂM\nCâu 1: 4\nCâu 2: 6\n")
        questions = parse_question_set(read_document(text.encode(), "de.txt"), [])["questions"]
        self.assertEqual([q["answer_key"] for q in questions], ["4", "6"])
        text = "Câu 1 (1 điểm). Tính 2+2\nĐáp án:\n4\nCâu 2 (1 điểm). Tính 3+3\nĐáp án:\n6\n"
        questions = parse_question_set(read_document(text.encode(), "de.txt"), [])["questions"]
        self.assertEqual([q["answer_key"] for q in questions], ["4", "6"])

    def test_legacy_word_document(self):
        ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504
        body = "Câu 1 (2 điểm). Tính 4 + 4\rĐáp án: 8\r".encode("utf-16-le")
        result = parse_question_set(read_document(ole + body + b"\x00" * 64, "de.doc"), [])
        self.assertEqual(result["questions"][0]["answer_key"], "8")
        self.assertTrue(result["warnings"])

    def test_images_need_ocr_configuration(self):
        buffer = io.BytesIO()
        Image.new("RGB", (40, 40), "white").save(buffer, format="PNG")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("IMPORT_EXTERNAL_OCR", None)
            with self.assertRaisesRegex(ImportFailed, "OCR"):
                read_document(buffer.getvalue(), "de.png")

    def test_images_use_ocr_when_configured(self):
        buffer = io.BytesIO()
        Image.new("RGB", (40, 40), "white").save(buffer, format="JPEG")
        env = {"IMPORT_EXTERNAL_OCR": "gemini", "GEMINI_API_KEY": "k", "GEMINI_MODEL": "gemini-test"}

        class Reply:
            status_code = 200
            is_success = True

            def json(self):
                return {"candidates": [{"content": {"parts": [{"text": "Câu 1 (2 điểm). Tính 1+1\nĐáp án: 2"}]}}]}

        with patch.dict(os.environ, env), patch("apps.api.document_import.httpx.post", return_value=Reply()) as post:
            result = parse_question_set(read_document(buffer.getvalue(), "anh-chup.jpg"), [])
        self.assertEqual(result["questions"][0]["answer_key"], "2")
        self.assertIn("gemini-test", post.call_args.args[0])

    def test_ocr_falls_back_to_the_next_model_and_reports_busy(self):
        from apps.api.document_import import OCRBusy, ocr_images
        env = {"IMPORT_EXTERNAL_OCR": "gemini", "GEMINI_API_KEY": "k", "IMPORT_OCR_MODEL": "m-one,m-two",
               "GEMINI_MODEL": "", "GEMINI_FALLBACK_MODEL": "", "IMPORT_AI_MODEL": ""}

        class Reply:
            def __init__(self, status, text=""):
                self.status_code, self.is_success, self.text_value = status, status == 200, text
                self.headers = {"retry-after": "7"}

            def json(self):
                if self.status_code != 200:
                    return {"error": {}}
                return {"candidates": [{"content": {"parts": [{"text": self.text_value}]}}]}

        image = Image.new("RGB", (40, 40), "white")
        replies = [Reply(503), Reply(200, "Câu 1. Tính 1+1")]
        with patch.dict(os.environ, env), patch("apps.api.document_import.httpx.post", side_effect=replies) as post:
            self.assertIn("Câu 1", ocr_images([image]))
        self.assertIn("m-two", post.call_args.args[0])

        with patch.dict(os.environ, env), patch("apps.api.document_import.httpx.post",
                                                side_effect=[Reply(429), Reply(503), Reply(503), Reply(503)]):
            with self.assertRaises(OCRBusy) as caught:
                ocr_images([image])
        self.assertEqual(caught.exception.retry_after, 7)

    def test_rejects_unreadable_files(self):
        for content in (b"", b"\x00\x01\x02binary\x00", b"PK\x03\x04broken"):
            with self.subTest(content=content[:8]), self.assertRaises(ImportFailed):
                parse_question_set(read_document(content, "x.bin"), [])
        doctype = zip_bytes({"word/document.xml": '<!DOCTYPE x [<!ENTITY a "aaaa">]><w:document/>'})
        with self.assertRaises(ImportFailed):
            read_document(doctype, "bomb.docx")


class RubricFormats(unittest.TestCase):
    def test_text_rubric(self):
        result = parse_rubric(read_document(RUBRIC_TEXT.encode(), "barem.txt"))
        first, second = result["questions"]
        self.assertEqual([item["points"] for item in first["items"]], ["1", "1", "1"])
        self.assertEqual(first["items"][0]["description"], "Tính đúng Δ = 1")
        self.assertTrue(first["items"][0]["required"])
        self.assertIn("chấp nhận cách nhẩm", first["notes"])
        self.assertEqual([item["points"] for item in second["items"]], ["2", "0.5", "1.5"])
        self.assertEqual(second["items"][1]["description"], "Cộng trừ đúng")
        self.assertTrue(second["items"][2]["required"])
        self.assertEqual(len({item["code"] for item in second["items"]}), 3)
        self.assertEqual(result["warnings"], [])

    def test_mismatched_total_warns(self):
        result = parse_rubric(read_document("Câu 1 (2 điểm)\n- Bước 1: 0,5đ\n".encode(), "b.txt"))
        self.assertIn("tổng các mục", result["warnings"][0])

    def test_table_rubric(self):
        rows = [["Câu", "Mã", "Tiêu chí", "Điểm", "Bắt buộc"],
                ["1", "delta", "Tính Δ", "1", "x"], ["", "x1", "Nghiệm x₁", "1", ""],
                ["2", "", "Rút gọn", "4", "có"]]
        for name, content in (("barem.xlsx", xlsx(rows)),
                              ("barem.csv", "\n".join(",".join(row) for row in rows).encode())):
            with self.subTest(name):
                questions = parse_rubric(read_document(content, name))["questions"]
                self.assertEqual([q["number"] for q in questions], [1, 2])
                self.assertEqual([i["code"] for i in questions[0]["items"]], ["delta", "x1"])
                self.assertTrue(questions[0]["items"][0]["required"])
                self.assertFalse(questions[0]["items"][1]["required"])
                self.assertEqual(questions[1]["items"][0]["code"], "B1")

    def test_json_rubric(self):
        data = {"questions": [{"number": 1, "items": [{"code": "a", "description": "Đúng", "points": "2"}]}]}
        result = parse_rubric(read_document(json.dumps(data).encode(), "barem.json"))
        self.assertEqual(result["questions"][0]["items"][0]["points"], "2")

    def test_rubric_without_points_fails(self):
        with self.assertRaisesRegex(ImportFailed, "mục barem"):
            parse_rubric(read_document("Câu 1\nGiải đúng\n".encode(), "b.txt"))


class SourcePreview(unittest.TestCase):
    def test_word_keeps_text_and_equations(self):
        equation = ('<w:p><w:r><w:t xml:space="preserve">Câu 1 (2 điểm). Giải </w:t></w:r>'
                    '<m:oMath><m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>'
                    '<m:r><m:t>=4</m:t></m:r></m:oMath></w:p>')
        result = preview_document(docx(equation + para("Đáp án: x = ±2")), "de.docx")
        self.assertEqual(result["kind"], "text")
        self.assertIn("Câu 1 (2 điểm). Giải x^2=4", result["text"])
        self.assertIn("Đáp án: x = ±2", result["text"])
        self.assertIsNone(result["rows"])
        self.assertFalse(result["truncated"])

    def test_spreadsheet_is_a_table(self):
        result = preview_document(xlsx([["Câu", "Đề bài", "Điểm"], ["1", "Tính 2+2", "1"]]), "de.xlsx")
        self.assertEqual(result["kind"], "table")
        self.assertEqual(result["rows"], [["Câu", "Đề bài", "Điểm"], ["1", "Tính 2+2", "1"]])

    def test_pdf_and_images_are_shown_by_the_browser_without_ocr(self):
        buffer = io.BytesIO()
        Image.new("RGB", (20, 20), "white").save(buffer, format="PNG")
        with patch("apps.api.document_import.ocr_images") as ocr:
            self.assertEqual(preview_document(text_pdf(["Cau 1"]), "de.pdf")["kind"], "pdf")
            self.assertEqual(preview_document(buffer.getvalue(), "anh.png")["kind"], "image")
        ocr.assert_not_called()

    def test_json_long_text_and_bad_files(self):
        result = preview_document(json.dumps({"title": "Đề"}).encode(), "de.json")
        self.assertIn('"title": "Đề"', result["text"])
        result = preview_document(("Câu 1. " + "x" * 250_000).encode(), "de.txt")
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["text"]), 200_000)
        for content in (b"", b"PKbroken"):
            with self.subTest(content=content), self.assertRaises(ImportFailed):
                preview_document(content, "x.docx")


class ImportEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.url = os.getenv("CATALOG_TEST_DATABASE_URL") or f"sqlite:///{Path(directory.name) / 'test.sqlite3'}"
        env = patch.dict(os.environ, {"DATABASE_URL": cls.url})
        env.start()
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(database_engine(cls.url).dispose)
        command.upgrade(Config("apps/api/alembic.ini"), "head")

    def setUp(self):
        self.client = TestClient(app)
        users = {name: {"id": str(uuid4()), "app_metadata": {"math_role": name}} for name in ("teacher", "student")}
        auth = patch("apps.api.auth.fetch_auth_user", side_effect=users.__getitem__)
        auth.start()
        self.addCleanup(auth.stop)

    def post(self, path, content, actor="teacher", filename="de.txt"):
        return self.client.post(path, params={"filename": filename}, content=content,
                                headers={"Authorization": f"Bearer {actor}", "Content-Type": "application/octet-stream"})

    def test_teacher_can_preview_question_set_and_rubric(self):
        response = self.post("/imports/question-set", QUESTION_TEXT.encode())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["questions"]), 2)
        response = self.post("/imports/rubric", RUBRIC_TEXT.encode(), filename="barem.txt")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["questions"]), 2)

    def test_errors_and_permissions(self):
        self.assertEqual(self.post("/imports/question-set", QUESTION_TEXT.encode(), actor="student").status_code, 403)
        failed = self.post("/imports/question-set", b"chi co chu, khong co cau nao")
        self.assertEqual(failed.status_code, 422)
        self.assertIn("Câu 1", failed.json()["detail"])
        self.assertEqual(self.post("/imports/rubric", b"x" * (10 * 1024 * 1024 + 1)).status_code, 413)

    def test_source_preview_endpoint(self):
        response = self.post("/imports/preview", QUESTION_TEXT.encode())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["kind"], "text")
        self.assertIn("Câu 2. Rút gọn", response.json()["text"])
        self.assertEqual(self.post("/imports/preview", QUESTION_TEXT.encode(), actor="student").status_code, 403)
        self.assertEqual(self.post("/imports/preview", b"PKbroken", filename="de.docx").status_code, 422)


    def test_render_endpoint_returns_the_original_as_pdf(self):
        from apps.api.document_render import RenderFailed, RenderUnavailable
        word = docx(para("Câu 1. Tính 2 + 3."))
        with patch("apps.api.imports.to_pdf", return_value=b"%PDF-1.7 ban goc") as convert:
            response = self.post("/imports/render", word, filename="De.docx")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["content-type"], "application/pdf")
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertEqual(response.content, b"%PDF-1.7 ban goc")
            convert.assert_called_once_with(word, "De.docx")
            self.assertEqual(self.post("/imports/render", word, actor="student", filename="De.docx").status_code, 403)
            self.assertEqual(self.post("/imports/render", b"%PDF-1.7", filename="de.pdf").status_code, 415)
        with patch("apps.api.imports.to_pdf", side_effect=RenderUnavailable("chua co")):
            self.assertEqual(self.post("/imports/render", word, filename="De.docx").status_code, 503)
        with patch("apps.api.imports.to_pdf", side_effect=RenderFailed("hong")):
            self.assertEqual(self.post("/imports/render", word, filename="De.docx").status_code, 422)
        teacher = {"Authorization": "Bearer teacher"}
        with patch("apps.api.imports.can_render", return_value=True):
            status = self.client.get("/imports/render", params={"filename": "de.docx"}, headers=teacher)
        self.assertEqual(status.json(), {"office": True, "available": True})
        status = self.client.get("/imports/render", params={"filename": "de.png"}, headers=teacher)
        self.assertEqual(status.json(), {"office": False, "available": False})
