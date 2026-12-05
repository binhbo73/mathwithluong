from dataclasses import dataclass, field
from decimal import Decimal
from time import perf_counter
from uuid import UUID

from apps.api.assignment_schema import Snapshot

from . import scoring
from .coverage import check_coverage
from .examples import Examples
from .preprocess import Page
from .providers import Extraction, ItemEvidence, ProviderError, configured_providers
from .rubric import scoring_questions
from .verification import check_answers, check_crops


@dataclass(frozen=True)
class Evaluation:
    result: scoring.Result
    recognition: dict[str, Decimal]
    items: dict[tuple[UUID, str], ItemEvidence]
    warnings: tuple[str, ...]
    transcripts: dict[str, str] = field(default_factory=dict)


def criteria_for(snapshot: Snapshot, examples: Examples | None = None) -> list[dict]:
    def item_payload(question, index, item) -> dict:
        payload = {"item": index, "criterion": item.description}
        found = (examples or {}).get((question.question_id, item.code))
        if found:
            payload["teacher_examples"] = [example.payload() for example in found]
        return payload

    return [{
        "question": position, "prompt": question.prompt_md, "reference": question.answer_key,
        "items": [item_payload(question, index, item) for index, item in enumerate(question.items, 1)],
    } for position, question in enumerate(snapshot.questions, 1)]


def evaluate(snapshot: Snapshot, extraction: Extraction, pages: dict[int, Page]) -> Evaluation:
    recognition = {}
    transcripts = {}
    items = {}
    evidence = {}
    for found in extraction.questions:
        if found.question > len(snapshot.questions):
            raise ProviderError("ocr_invalid_reference")
        question = snapshot.questions[found.question - 1]
        question_id = str(question.question_id)
        if question_id in recognition:
            raise ProviderError("ocr_invalid_reference")
        recognition[question_id] = Decimal(str(found.recognition))
        if found.transcript:
            transcripts[question_id] = found.transcript
        for match in found.items:
            if match.item > len(question.items) or (match.page is not None and match.page not in pages):
                raise ProviderError("ocr_invalid_reference")
            item = question.items[match.item - 1]
            key = (question.question_id, item.code)
            if key in items:
                raise ProviderError("ocr_invalid_reference")
            if match.bbox is not None and match.page is not None:
                # Đổi toạ độ trên ảnh đã cắt (che phần đầu trang, cắt theo mép giấy) về toạ độ trang gốc giáo viên xem.
                page = pages[match.page]
                crop = page.cropped_fraction
                x0, y0, x1, y1 = page.box or (0.0, crop, 1.0, 1.0)
                left, top, right, bottom = match.bbox
                match = match.model_copy(update={"bbox": [
                    x0 + left * (x1 - x0), y0 + top * (y1 - y0), x0 + right * (x1 - x0), y0 + bottom * (y1 - y0),
                ]})
            items[key] = match
            evidence[f"{question_id}:{item.code}"] = scoring.Evidence(match.status, Decimal(str(match.confidence)))
    result = scoring.grade(scoring_questions(snapshot), evidence, recognition, pass_score=snapshot.pass_score)
    return Evaluation(result, recognition, items, tuple(extraction.warnings), transcripts)


def extract(snapshot: Snapshot, pages: list[Page], audit: dict,
            examples: Examples | None = None) -> tuple[Evaluation, list[str]]:
    selected = None
    selected_output = None
    selected_provider = None
    failure = None
    warnings = []
    criteria = criteria_for(snapshot, examples)
    example_count = sum(len(found) for found in (examples or {}).values())
    example_ids = sorted({str(example.id) for found in (examples or {}).values() for example in found if example.id})
    by_page = {page.number: page for page in pages}
    for provider in configured_providers():
        attempt = {"provider": provider.name, "model": provider.model, "examples": example_count,
                   "example_ids": example_ids}
        audit["provider_calls"].append(attempt)
        start = perf_counter()
        try:
            output = provider.extract(pages, criteria)
            attempt.update(model_version=output.model_version, usage=output.usage)
            current = evaluate(snapshot, output.extraction, by_page)
        except ProviderError as error:
            audit.update(provider=provider.name, model=provider.model)
            attempt["outcome"] = error.code
            if failure is None or error.retryable:
                failure = error
            continue
        finally:
            attempt["elapsed_ms"] = round((perf_counter() - start) * 1000)
        attempt["outcome"] = "ok"
        if selected is not None and any(
            match.status != selected.items[key].status
            and "uncertain" not in (match.status, selected.items[key].status)
            for key, match in current.items.items() if key in selected.items
        ):
            warnings.append("ocr_disagreement")
        current_issues = len(current.warnings) + sum(
            reason.startswith(("recognition:", "evidence:")) for reason in current.result.review_reasons
        )
        if selected is None or current_issues < selected_issues:
            selected, selected_issues = current, current_issues
            selected_output, selected_provider = output, provider
        warnings.extend(current.warnings)
        if not any(
            reason.startswith(("recognition:", "evidence:")) for reason in current.result.review_reasons
        ) and not current.warnings:
            break
    if selected is None:
        raise failure or ProviderError("ocr_not_configured")
    audit.update(provider=selected_provider.name, model=selected_output.model_version)
    for question in selected_output.extraction.questions:
        for item in question.items:
            if "[?]" in item.excerpt:
                warnings.append(f"unreadable_evidence:{question.question}:{item.item}")
    warnings.extend(check_answers(snapshot, selected, audit))
    warnings.extend(check_coverage(selected_provider, pages, selected_output.extraction, len(snapshot.questions), audit))
    warnings.extend(check_crops(selected_output.extraction, by_page, audit))
    return selected, warnings
