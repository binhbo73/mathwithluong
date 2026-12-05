from fastapi import APIRouter, Response
from sqlalchemy import select

from .assignment_schema import versions
from .auth import Actor
from .catalog_schema import classes, memberships
from .database import Database
from .submission_schema import submissions
from .submissions import digest_view, submission_result


router = APIRouter(tags=["privacy"])


@router.get("/me/export")
def export_data(actor: Actor, db: Database, response: Response):
    response.headers.update({
        "Cache-Control": "private, no-store",
        "Content-Disposition": 'attachment; filename="hoc-toan-export.json"',
    })
    data = {"account": {"id": actor.id, "role": actor.role}}
    if actor.role == "teacher":
        data["classes"] = [dict(row) for row in db.execute(select(
            classes.c.id, classes.c.name, classes.c.school_year,
        ).where(classes.c.teacher_id == actor.id).order_by(classes.c.id)).mappings()]
        return data

    data["classes"] = [dict(row) for row in db.execute(select(
        classes.c.id, classes.c.name, classes.c.school_year, memberships.c.joined_at,
    ).join(memberships).where(memberships.c.user_id == actor.id).order_by(classes.c.id)).mappings()]
    rows = db.execute(select(submissions, versions.c.snapshot).join(versions,
        versions.c.id == submissions.c.rubric_version_id,
    ).where(
        submissions.c.student_id == actor.id, submissions.c.status != "deleting",
    ).order_by(submissions.c.assignment_id, submissions.c.attempt_no)).mappings()
    data["submissions"] = []
    for row in rows:
        entry = digest_view(row, db)
        entry["assignment_title"] = row["snapshot"]["title"]
        page_count = sum(file["page_count"] for file in entry["files"])
        entry["page_paths"] = [f"/submissions/{row['id']}/pages/{page}" for page in range(1, page_count + 1)]
        if row["status"] in ("graded", "approved"):
            entry["result"] = submission_result(row["id"], actor, db)
        data["submissions"].append(entry)
    return data
