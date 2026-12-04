"""Export automatic grading predictions for locally mapped, anonymized cases."""

import argparse
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import select

from apps.api.database import database_engine
from apps.api.grading_schema import grade_evidence, grading_runs, question_grades
from apps.api.submission_schema import submissions


def predictions(engine, cases: dict[str, UUID], include_excerpts: bool) -> list[dict]:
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
            if include_excerpts:
                record["formulas"] = formulas
            records.append(record)
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mapping", type=Path, help="JSON mapping from anonymous case ID to submission UUID")
    parser.add_argument("output", type=Path)
    parser.add_argument("--include-excerpts", action="store_true", help="Include only excerpts already checked for identifiers")
    args = parser.parse_args()
    try:
        source = json.loads(args.mapping.read_text(encoding="utf-8-sig"))
        if not isinstance(source, dict) or not source or any(
            not key or len(key) > 120 or not isinstance(value, str) for key, value in source.items()
        ):
            raise ValueError("Mapping must contain anonymous case IDs and submission UUID strings")
        cases = {key: UUID(value) for key, value in source.items()}
        records = predictions(database_engine(os.environ["DATABASE_URL"]), cases, args.include_excerpts)
        with args.output.open("x", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
