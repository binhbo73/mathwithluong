"""Export automatic grading predictions for locally mapped, anonymized cases."""

import argparse
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from apps.api.assignment_schema import Snapshot, versions
from apps.api.database import database_engine
from apps.api.grading_schema import grade_evidence, grading_runs, question_grades
from apps.api.submission_schema import submissions


def predictions(engine, cases: dict[str, UUID], include_excerpts: bool, pilot_candidates: bool = False) -> list[dict]:
    records = []
    with engine.connect() as db:
        for case_id, submission in cases.items():
            run = db.execute(select(grading_runs).join(submissions).where(
                grading_runs.c.submission_id == submission, grading_runs.c.status.in_(("graded", "review")),
                submissions.c.status != "deleting",
            )).mappings().one_or_none()
            if run is None:
                raise ValueError(f"Case {case_id} has no available automatic decision")
            evidence = db.execute(select(grade_evidence, question_grades.c.position).join(
                question_grades, (question_grades.c.grading_run_id == grade_evidence.c.grading_run_id)
                & (question_grades.c.question_id == grade_evidence.c.question_id),
            ).where(grade_evidence.c.grading_run_id == run["id"])).mappings()
            items, formulas, pages = {}, {}, {}
            for row in evidence:
                question = f"q{row['position']}"
                item = f"{question}:{row['item_code']}"
                items[item] = {"met": True, "not_met": False, "uncertain": None}[row["status"]]
                if row["page"] is not None:
                    pages.setdefault(question, set()).add(row["page"])
                if include_excerpts and row["excerpt"]:
                    formulas[item] = row["excerpt"]
            record = {
                "case_id": case_id, "score": str(run["total"]) if run["total"] is not None else None,
                "passed": run["passed"], "question_pages": {key: sorted(value) for key, value in pages.items()},
                "rubric_items": items,
            }
            if pilot_candidates and run["review_reasons"] == ["pilot_teacher_review"]:
                for call in reversed(run["provider_calls"]):
                    if call.get("provider") == "pilot" and type(call.get("candidate_passed")) is bool:
                        record["passed"] = call["candidate_passed"]
                        break
            if include_excerpts:
                record["formulas"] = formulas
            records.append(record)
    return records


def transcript_templates(engine, cases: dict[str, UUID]) -> list[dict]:
    records = []
    with engine.connect() as db:
        for case_id, submission in cases.items():
            run = db.execute(select(grading_runs.c.id, versions.c.snapshot).select_from(
                grading_runs.join(submissions, grading_runs.c.submission_id == submissions.c.id)
                .join(versions, submissions.c.rubric_version_id == versions.c.id),
            ).where(grading_runs.c.submission_id == submission, grading_runs.c.status.in_(("graded", "review")),
                    submissions.c.status != "deleting")).one_or_none()
            if run is None:
                raise ValueError(f"Case {case_id} has no available automatic decision")
            snapshot = Snapshot.model_validate(run.snapshot)
            found = dict(db.execute(select(question_grades.c.position, question_grades.c.transcript).where(
                question_grades.c.grading_run_id == run.id,
            )).all())
            positions = range(1, len(snapshot.questions) + 1)
            records.append({"case_id": case_id, "snapshot": snapshot.model_dump(mode="json"),
                            "ai": {str(pos): found.get(pos) or "[?]" for pos in positions},
                            "teacher": {str(pos): None for pos in positions}})
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mapping", type=Path, help="JSON mapping from anonymous case ID to submission UUID")
    parser.add_argument("output", type=Path)
    parser.add_argument("--include-excerpts", action="store_true", help="Include only excerpts already checked for identifiers")
    parser.add_argument("--pilot-candidates", action="store_true", help="Measure automatic decisions hidden only by forced pilot review")
    parser.add_argument("--transcript-template", action="store_true",
                        help="Export AI transcripts and the pinned rubric for local review and anonymization")
    args = parser.parse_args()
    try:
        source = json.loads(args.mapping.read_text(encoding="utf-8-sig"))
        if not isinstance(source, dict) or not source or any(
            not key or len(key) > 120 or not isinstance(value, str) for key, value in source.items()
        ):
            raise ValueError("Mapping must contain anonymous case IDs and submission UUID strings")
        cases = {key: UUID(value) for key, value in source.items()}
        engine = database_engine(os.environ["DATABASE_URL"])
        if args.transcript_template:
            if args.include_excerpts or args.pilot_candidates:
                raise ValueError("Transcript templates and grading prediction flags are separate exports")
            records = transcript_templates(engine, cases)
        else:
            records = predictions(engine, cases, args.include_excerpts, args.pilot_candidates)
        with args.output.open("x", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
