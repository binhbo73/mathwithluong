"""Score anonymized AI or teacher transcripts with the same text-only grader."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from apps.api.assignment_schema import Snapshot
from workers.grading import scoring
from workers.grading.pipeline import criteria_for
from workers.grading.providers import ProviderError, TextGrade, configured_providers
from workers.grading.rubric import scoring_questions


class TranscriptCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(min_length=1, max_length=120)
    snapshot: Snapshot
    ai: dict[int, str]
    teacher: dict[int, str]

    @model_validator(mode="after")
    def validate_positions(self):
        expected = set(range(1, len(self.snapshot.questions) + 1))
        for mapping in (self.ai, self.teacher):
            if mapping.keys() != expected or any(len(text) > 6000 for text in mapping.values()):
                raise ValueError("Both transcripts must cover the same question positions, including blank answers")
        return self


def prediction(case: TranscriptCase, output: TextGrade, source: str) -> dict:
    questions = case.snapshot.questions
    evidence = {}
    items = {}
    statuses = {"met": True, "not_met": False, "uncertain": None}
    for decision in output.decisions:
        if decision.question > len(questions):
            raise ProviderError("ocr_invalid_reference")
        question = questions[decision.question - 1]
        if decision.item > len(question.items):
            raise ProviderError("ocr_invalid_reference")
        code = question.items[decision.item - 1].code
        key = f"{question.question_id}:{code}"
        if key in evidence:
            raise ProviderError("ocr_invalid_reference")
        evidence[key] = scoring.Evidence(decision.status, Decimal(str(decision.confidence)))
        items[f"q{decision.question}:{code}"] = statuses[decision.status]
    recognition = {str(question.question_id): Decimal("1")
                   for position, question in enumerate(questions, 1) if "[?]" not in getattr(case, source)[position]}
    result = scoring.grade(scoring_questions(case.snapshot), evidence, recognition, pass_score=case.snapshot.pass_score)
    return {"case_id": case.case_id, "score": str(result.total), "passed": result.passed, "rubric_items": items}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path, help="Anonymized JSONL with case_id, snapshot, ai and teacher transcripts")
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", choices=("ai", "teacher"), required=True)
    options = parser.parse_args()
    try:
        if options.output.exists():
            raise ValueError("Output already exists")
        cases = []
        seen = set()
        for number, line in enumerate(options.cases.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not line.strip():
                continue
            try:
                case = TranscriptCase.model_validate_json(line)
            except ValueError:
                raise ValueError(f"Invalid transcript case at line {number}") from None
            if case.case_id in seen:
                raise ValueError(f"Duplicate case ID at line {number}")
            seen.add(case.case_id)
            cases.append(case)
        if not cases:
            raise ValueError("No transcript cases were supplied")
        provider = configured_providers()[0]
        records = [prediction(case, provider.grade_transcript(criteria_for(case.snapshot), getattr(case, options.source)),
                              options.source) for case in cases]
        with options.output.open("x", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    except (ProviderError, OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
