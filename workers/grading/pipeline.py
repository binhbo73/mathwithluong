from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from apps.api.assignment_schema import Snapshot

from . import scoring
from .preprocess import Page
from .providers import Extraction, ItemEvidence, ProviderError, configured_providers
from .rubric import scoring_questions


@dataclass(frozen=True)
class Evaluation:
    result: scoring.Result
    recognition: dict[str, Decimal]
    items: dict[tuple[UUID, str], ItemEvidence]
    warnings: tuple[str, ...]


def criteria_for(snapshot: Snapshot) -> list[dict]:
    return [{
        "question": position, "prompt": question.prompt_md, "reference": question.answer_key,
        "items": [{"item": index, "criterion": item.description} for index, item in enumerate(question.items, 1)],
    } for position, question in enumerate(snapshot.questions, 1)]


def evaluate(snapshot: Snapshot, extraction: Extraction, pages: dict[int, Page]) -> Evaluation:
    recognition = {}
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
        for match in found.items:
            if match.item > len(question.items) or (match.page is not None and match.page not in pages):
                raise ProviderError("ocr_invalid_reference")
            item = question.items[match.item - 1]
            key = (question.question_id, item.code)
            if key in items:
                raise ProviderError("ocr_invalid_reference")
            if match.bbox is not None and match.page is not None:
                crop = pages[match.page].cropped_fraction
                left, top, right, bottom = match.bbox
                match = match.model_copy(update={"bbox": [left, crop + top * (1 - crop), right, crop + bottom * (1 - crop)]})
            items[key] = match
            evidence[f"{question_id}:{item.code}"] = scoring.Evidence(match.status, Decimal(str(match.confidence)))
    result = scoring.grade(scoring_questions(snapshot), evidence, recognition, pass_score=snapshot.pass_score)
    return Evaluation(result, recognition, items, tuple(extraction.warnings))


def extract(snapshot: Snapshot, pages: list[Page], audit: dict) -> tuple[Evaluation, list[str]]:
    selected = None
    failure = None
    warnings = []
    criteria = criteria_for(snapshot)
    by_page = {page.number: page for page in pages}
    for provider in configured_providers():
        attempt = {"provider": provider.name, "model": provider.model}
        audit["provider_calls"].append(attempt)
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
        attempt["outcome"] = "ok"
        if selected is not None and any(
            match.status != selected.items[key].status
            and "uncertain" not in (match.status, selected.items[key].status)
            for key, match in current.items.items() if key in selected.items
        ):
            warnings.append("ocr_disagreement")
        selected = current
        audit.update(provider=provider.name, model=output.model_version)
        warnings.extend(current.warnings)
        if not any(
            reason.startswith(("recognition:", "evidence:")) for reason in current.result.review_reasons
        ) and not current.warnings:
            break
    if selected is None:
        raise failure or ProviderError("ocr_not_configured")
    return selected, warnings
