"""Compare a blind, full-page transcription against the proposed transcript."""

import os
import re
from collections import defaultdict
from time import perf_counter

from .preprocess import Page
from .providers import Extraction, Gemini, ProviderError
from .verification import notation


RELATION = re.compile(r"=|[<>≤≥≠∈∉]|\\(?:leq?|geq?|neq?|notin|in)(?![a-zA-Z])")
MATH_SPAN = re.compile(r"\$\$([^$]+)\$\$|\$([^$]+)\$|\\\((.*?)\\\)|\\\[(.*?)\\\]")
MAX_PAGES = 8


def relation_key(text: str) -> str:
    text = text.replace("<=", "≤").replace(">=", "≥").replace("!=", "≠")
    text = text.translate(str.maketrans({"≤": r"\le", "≥": r"\ge", "≠": r"\ne", "∈": r"\in", "∉": r"\notin"}))
    text = re.sub(r"\\(le|ge|ne)q(?![a-zA-Z])", r"\\\1", text)
    return notation(text.strip().rstrip(". ,;"))


def transcript_relations(transcript: str) -> set[str]:
    found = set()
    for line in transcript.splitlines():
        spans = [next(value for value in groups if value) for groups in MATH_SPAN.findall(line)]
        found.update(relation_key(part) for part in spans or [line] if RELATION.search(part) and "[?]" not in part)
    return found


def check_coverage(provider: Gemini, pages: list[Page], extraction: Extraction, question_count: int,
                   audit: dict) -> list[str]:
    mode = os.getenv("GRADING_BLIND_READ_MODE", "off")
    if mode not in ("shadow", "review"):
        return []
    model = os.getenv("GRADING_BLIND_READ_MODEL", "").strip() or provider.model
    entry = {"provider": "blind_formulas", "model": model, "mode": mode, "pages": len(pages)}
    audit["provider_calls"].append(entry)
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,160}", model) or len(pages) > MAX_PAGES:
        entry["outcome"] = "page_limit" if len(pages) > MAX_PAGES else "invalid_model"
        return ["coverage_unavailable"] if mode == "review" else []
    started = perf_counter()
    page_numbers = {page.number for page in pages}
    try:
        reading, metadata = Gemini(model, provider.key).read_formulas(pages)
        entry.update(metadata)
        if any(line.page not in page_numbers or (line.question is not None and line.question > question_count)
               for line in reading.lines):
            raise ProviderError("ocr_invalid_reference")
    except ProviderError as error:
        entry["outcome"] = error.code
        return ["coverage_unavailable"] if mode == "review" else []
    finally:
        entry["elapsed_ms"] = round((perf_counter() - started) * 1000)

    primary = {question.question: transcript_relations(question.transcript) for question in extraction.questions}
    all_known = set().union(*primary.values())
    missing = defaultdict(set)
    readable = 0
    for line in reading.lines:
        if not RELATION.search(line.formula) or "[?]" in line.formula:
            continue
        readable += 1
        known = all_known if line.question is None else primary.get(line.question, set())
        formula = relation_key(line.formula)
        if formula not in known:
            missing[line.question, line.page].add(formula)
    entry.update(missing_locations=[{"question": question, "page": page, "count": len(formulas)}
                                   for (question, page), formulas in missing.items()], readable=readable)
    if not readable and all_known:
        entry["outcome"] = "inconclusive"
        return ["coverage_unavailable"] if mode == "review" else []
    entry["outcome"] = "unmatched" if missing else "no_unmatched_formula"
    return [f"coverage_missing:{question or 0}:{page}" for question, page in missing] if mode == "review" else []
