import unittest
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFilter

from apps.api.assignment_schema import Snapshot
from workers.grading.pipeline import evaluate
from workers.grading.preprocess import Page, encode_page, flatten_light, paper_box, prepare
from workers.grading.providers import Extraction


def photo(blur=0):
    """Ảnh chụp giả: tờ giấy sáng có chữ trên mặt bàn tối, nửa dưới trang có bóng đổ."""
    image = Image.new("RGB", (2000, 1500), (60, 50, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((300, 150, 1700, 1400), fill=(235, 232, 225))
    for line in range(20):
        draw.text((350, 200 + line * 55), f"Cau {line}: x^2 - 5x + 6 = 0", fill=(20, 20, 60))
    return image.filter(ImageFilter.GaussianBlur(blur)) if blur else image


def jpeg(image):
    output = BytesIO()
    image.save(output, "JPEG", quality=92)
    return output.getvalue()


class PreprocessTests(unittest.TestCase):
    def test_paper_is_found_on_a_dark_table_and_whole_page_is_kept_otherwise(self):
        left, top, right, bottom = paper_box(photo().convert("L"))
        self.assertAlmostEqual(left, 300 / 2000, delta=.03)
        self.assertAlmostEqual(top, 150 / 1500, delta=.03)
        self.assertAlmostEqual(right, 1700 / 2000, delta=.03)
        self.assertAlmostEqual(bottom, 1400 / 1500, delta=.03)
        # Ảnh chụp sát tờ giấy (không thấy mặt bàn) thì không cắt gì.
        self.assertEqual(paper_box(Image.new("L", (800, 1000), 235)), (0.0, 0.0, 1.0, 1.0))

    def test_shadow_is_flattened_to_white_paper(self):
        page = Image.new("L", (800, 600), 230)
        ImageDraw.Draw(page).rectangle((0, 300, 800, 600), fill=130)  # bóng tay
        ImageDraw.Draw(page).text((100, 400), "x = 1", fill=20)
        flat = flatten_light(page.filter(ImageFilter.GaussianBlur(25)))
        self.assertGreater(flat.getpixel((400, 500)), 200)
        self.assertGreater(flat.getpixel((400, 100)), 200)

    def test_encoded_page_maps_back_to_the_original_and_reports_quality(self):
        data, box, quality = encode_page(photo(), .1)
        self.assertGreaterEqual(box[1], .1)
        self.assertLess(box[0], .2)
        self.assertGreater(quality["ink"], .002)
        with Image.open(BytesIO(data)) as sent:
            self.assertEqual(sent.mode, "L")
            self.assertLessEqual(max(sent.size), 2400)

    def test_blurred_page_with_writing_is_flagged_but_blank_page_is_not(self):
        files = [{"storage_key": name, "mime": "image/jpeg", "page_count": 1} for name in ("blurry", "blank")]
        content = {"blurry": jpeg(photo(blur=6)), "blank": jpeg(Image.new("RGB", (1200, 1600), "white"))}
        pages, _, warnings = prepare(files, content.__getitem__, 0)
        self.assertEqual(len(pages), 2)
        self.assertIn("low_quality_page:1", warnings)
        self.assertNotIn("low_quality_page:2", warnings)

    def test_evidence_box_is_mapped_from_the_cropped_page(self):
        question_id = uuid4()
        snapshot = Snapshot.model_validate({
            "title": "Bài", "open_at": "2020-01-01T00:00:00Z", "due_at": "2099-01-01T00:00:00Z", "pass_score": "1",
            "questions": [{"question_id": str(question_id), "topic_id": None, "prompt_md": "x", "answer_key": "",
                           "max_score": "2", "items": [{"code": "A", "description": "Đúng", "points": "2"}]}],
        })
        extraction = Extraction.model_validate({"questions": [{
            "question": 1, "recognition": .99, "transcript": "x = 1",
            "items": [{"item": 1, "status": "met", "confidence": .99, "page": 1, "bbox": [0, 0, .5, .5], "excerpt": "x=1"}],
        }], "warnings": []})
        page = Page(1, b"", .1, (.2, .1, .8, .9))
        result = evaluate(snapshot, extraction, {1: page})
        self.assertEqual(result.items[(question_id, "A")].bbox, [.2, .1, .5, .5])
        self.assertEqual(result.transcripts[str(question_id)], "x = 1")
        self.assertEqual(result.result.total, Decimal("2.00"))


if __name__ == "__main__":
    unittest.main()
