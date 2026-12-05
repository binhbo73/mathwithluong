"""Báo cáo dữ liệu của người dùng ở dạng dễ đọc: JSON cho trang in PDF và tệp Word (.docx)."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from decimal import Decimal
from xml.sax.saxutils import escape

from fastapi import APIRouter, Response
from sqlalchemy import func, select

from .assignment_schema import Snapshot, assignments, versions
from .auth import Actor, User
from .catalog_schema import classes, memberships, question_sets, questions
from .database import Database
from .privacy import export_data
from .submission_schema import submissions

router = APIRouter(tags=["privacy"])

STATUS = {
    "draft": "Đang soạn", "queued": "Đã nộp, chờ chấm", "grading": "Đang chấm", "review": "Chờ giáo viên duyệt",
    "graded": "Có điểm tạm tính", "approved": "Đã duyệt điểm", "returned": "Giáo viên yêu cầu nộp lại", "withdrawn": "Học sinh đã rút để nộp lại",
}


def when(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")


def number(value) -> str:
    if value is None:
        return "—"
    text = format(Decimal(str(value)).normalize(), "f")
    return text


def build_report(actor: User, db) -> dict:
    generated = datetime.now(timezone.utc)
    report = {"role": actor.role, "generated_at": generated.isoformat(), "sections": []}
    if actor.role == "teacher":
        student_counts = dict(db.execute(select(memberships.c.class_id, func.count()).group_by(memberships.c.class_id)).all())
        rooms = db.execute(select(classes).where(classes.c.teacher_id == actor.id).order_by(classes.c.name)).mappings().all()
        names = {room["id"]: room["name"] for room in rooms}
        report["sections"].append({
            "title": "Lớp học",
            "columns": ["Tên lớp", "Năm học", "Mã tham gia", "Số học sinh"],
            "rows": [[room["name"], room["school_year"], room["join_code"], str(student_counts.get(room["id"], 0))] for room in rooms],
        })

        stats = dict((row[0], (row[1], row[2])) for row in db.execute(
            select(questions.c.set_id, func.count(), func.sum(questions.c.max_score)).group_by(questions.c.set_id)).all())
        banks = db.execute(select(question_sets).where(question_sets.c.teacher_id == actor.id)
                           .order_by(question_sets.c.title)).mappings().all()
        report["sections"].append({
            "title": "Bộ đề",
            "columns": ["Tên bộ đề", "Mô tả", "Số câu", "Tổng điểm"],
            "rows": [[bank["title"], bank["description"] or "—", str(stats.get(bank["id"], (0, 0))[0]),
                      number(stats.get(bank["id"], (0, 0))[1] or 0)] for bank in banks],
        })

        submitted = dict(db.execute(select(submissions.c.assignment_id, func.count(func.distinct(submissions.c.student_id)))
                                    .where(submissions.c.status != "draft").group_by(submissions.c.assignment_id)).all())
        rows = []
        for item in db.execute(select(assignments).where(assignments.c.class_id.in_(list(names)))
                               .order_by(assignments.c.id)).mappings():
            draft = Snapshot.model_validate(item["draft"])
            rows.append([
                draft.title, names.get(item["class_id"], "—"),
                f"Đã phát hành (phiên bản {item['published_version']})" if item["published_version"] else "Nháp",
                when(draft.due_at), str(len(draft.questions)), number(draft.pass_score),
                str(submitted.get(item["id"], 0)),
            ])
        report["sections"].append({
            "title": "Bài giao",
            "columns": ["Tên bài", "Lớp", "Trạng thái", "Hạn nộp", "Số câu", "Điểm đạt", "Học sinh đã nộp"],
            "rows": rows,
        })
        return report

    data = export_data(actor, db, Response())
    report["sections"].append({
        "title": "Lớp đã tham gia",
        "columns": ["Tên lớp", "Năm học", "Ngày tham gia"],
        "rows": [[room["name"], room["school_year"], when(room.get("joined_at"))] for room in data["classes"]],
    })
    rows = []
    for entry in data["submissions"]:
        result = entry.get("result") or {}
        outcome = "—" if not result else ("Đạt" if result.get("passed") else "Chưa đạt")
        rows.append([
            entry["assignment_title"], str(entry["attempt_no"]), when(entry.get("submitted_at")),
            STATUS.get(entry["status"], entry["status"]), number(result.get("total")), outcome,
        ])
    report["sections"].append({
        "title": "Bài đã nộp",
        "columns": ["Bài tập", "Lượt", "Thời gian nộp", "Trạng thái", "Điểm", "Kết quả"],
        "rows": rows,
    })
    return report


# ---------------------------------------------------------------- Tệp Word (.docx) tối giản, không cần thư viện

RED = "B3121F"


def run(text: str, *, bold: bool = False, color: str | None = None, size: int | None = None) -> str:
    props = "".join([
        "<w:b/>" if bold else "",
        f'<w:color w:val="{color}"/>' if color else "",
        f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>' if size else "",
    ])
    lines = escape(text).split("\n")
    body = "<w:br/>".join(f'<w:t xml:space="preserve">{line}</w:t>' for line in lines)
    return f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}{body}</w:r>"


def paragraph(content: str, style: str | None = None, spacing_after: int | None = None) -> str:
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + (
        f'<w:spacing w:after="{spacing_after}"/>' if spacing_after is not None else "")
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{content}</w:p>"


def table(columns: list[str], rows: list[list[str]]) -> str:
    border = '<w:{0} w:val="single" w:sz="4" w:space="0" w:color="E6C3C7"/>'
    borders = "".join(border.format(side) for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    head = "".join(
        f'<w:tc><w:tcPr><w:shd w:val="clear" w:color="auto" w:fill="{RED}"/></w:tcPr>'
        f'{paragraph(run(column, bold=True, color="FFFFFF"), spacing_after=0)}</w:tc>' for column in columns
    )
    body = ""
    for index, row in enumerate(rows):
        fill = '<w:shd w:val="clear" w:color="auto" w:fill="FFF6F6"/>' if index % 2 else ""
        body += "<w:tr>" + "".join(
            f"<w:tc><w:tcPr>{fill}</w:tcPr>{paragraph(run(str(cell)), spacing_after=0)}</w:tc>" for cell in row
        ) + "</w:tr>"
    return (f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{borders}</w:tblBorders>'
            f'<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/>'
            f'<w:bottom w:w="60" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>'
            f'<w:tr><w:trPr><w:tblHeader/></w:trPr>{head}</w:tr>{body}</w:tbl>')


STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial" w:eastAsia="Arial"/>
<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="vi-VN"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/>
<w:pPr><w:spacing w:after="80"/></w:pPr><w:rPr><w:b/><w:color w:val="{RED}"/><w:sz w:val="44"/><w:szCs w:val="44"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>
<w:pPr><w:keepNext/><w:spacing w:before="360" w:after="120"/><w:outlineLvl w:val="0"/>
<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="4" w:color="{RED}"/></w:pBdr></w:pPr>
<w:rPr><w:b/><w:color w:val="1F1214"/><w:sz w:val="30"/><w:szCs w:val="30"/></w:rPr></w:style>
</w:styles>"""

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""


def report_docx(report: dict) -> bytes:
    role = "Giáo viên" if report["role"] == "teacher" else "Học sinh"
    generated = when(report["generated_at"])
    parts = [
        paragraph(run("Học toán cùng anh Lương", bold=True, color=RED, size=20), spacing_after=40),
        paragraph(run("Báo cáo dữ liệu của tôi"), "Title"),
        paragraph(run(f"Vai trò: {role}   ·   Tạo lúc: {generated}", color="7B6467", size=20)),
    ]
    for section in report["sections"]:
        parts.append(paragraph(run(f"{section['title']} ({len(section['rows'])})"), "Heading1"))
        if section["rows"]:
            parts.append(table(section["columns"], section["rows"]))
            parts.append(paragraph(""))
        else:
            parts.append(paragraph(run("Chưa có dữ liệu.", color="7B6467")))
    parts.append(paragraph(run("Tài liệu được tạo tự động từ hệ thống. Chỉ chia sẻ với người có quyền xem.",
                               color="7B6467", size=18)))
    landscape = '<w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
    margins = '<w:pgMar w:top="1000" w:right="1000" w:bottom="1000" w:left="1000" w:header="600" w:footer="600" w:gutter="0"/>'
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                + "".join(parts) + f"<w:sectPr>{landscape}{margins}</w:sectPr></w:body></w:document>")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("word/_rels/document.xml.rels", DOCUMENT_RELS)
        archive.writestr("word/styles.xml", STYLES)
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


@router.get("/me/report")
def my_report(actor: Actor, db: Database, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return build_report(actor, db)


@router.get("/me/export.docx")
def my_report_docx(actor: Actor, db: Database):
    return Response(report_docx(build_report(actor, db)), headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": 'attachment; filename="bao-cao-hoc-toan.docx"',
    }, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
