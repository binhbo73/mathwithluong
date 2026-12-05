"""Independent checks can hold a proposal for review without changing its score."""

import ast
import os
import re
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from io import BytesIO
from time import perf_counter

import httpx
from PIL import Image

from .preprocess import Page
from .providers import Extraction


MATHPIX_LIMIT = 3
MATHPIX_VERSION = "mathpix-crop-v1"


def notation(value: str) -> str:
    value = value.translate(str.maketrans({"−": "-", "×": r"\times", "÷": r"\div"}))
    value = re.sub(r"\\(?:left|right|,|;|!)", "", value)
    value = re.sub(r"\\(?:dfrac|tfrac)\b", lambda _: r"\frac", value)
    value = value.replace(r"\(", "").replace(r"\)", "").replace(r"\[", "").replace(r"\]", "")
    value = re.sub(r"\^\{([0-9])\}", r"^\1", value)
    return re.sub(r"\s+|\$", "", value)


NUMBER = r"[+-]?\d{1,12}(?:\.\d{1,12}|/\d{1,12})?"


def solution_set(value: str, *, allow_single: bool) -> frozenset[Fraction] | None:
    if re.search(r"\d\s+\d", value):
        return None
    value = notation(value.rstrip(". ")).replace(r"\{", "{").replace(r"\}", "}")
    value = re.sub(r"\\frac\{([+-]?\d{1,12})\}\{(\d{1,12})\}", r"\1/\2", value)
    if value in (r"S=\emptyset", r"S=\varnothing", "S=∅", "S={}"):
        return frozenset()
    group = re.fullmatch(rf"S=\{{({NUMBER}(?:;{NUMBER}){{0,19}})\}}", value)
    single = re.fullmatch(rf"x=({NUMBER})", value) if allow_single else None
    try:
        if group:
            return frozenset(Fraction(part) for part in group[1].split(";"))
        if single:
            return frozenset([Fraction(single[1])])
    except (ValueError, ZeroDivisionError):
        pass
    return None


def polynomial(value: str) -> dict[int, Fraction] | None:
    """Read a bounded univariate polynomial with exact coefficients and no execution."""
    if re.search(r"\d\s+\d", value):
        return None
    source = notation(value).replace(r"\times", "*").replace(r"\cdot", "*")
    source = re.sub(r"(?<=\d)(?=x)", "*", source).replace("^", "**")
    if len(source) > 160 or not re.fullmatch(r"[x0-9+*/().-]+", source) or "//" in source:
        return None

    def multiply(left, right):
        result = {}
        for degree, coefficient in left.items():
            for other_degree, other_coefficient in right.items():
                power = degree + other_degree
                if power > 8:
                    raise ValueError("excessive degree")
                result[power] = result.get(power, Fraction()) + coefficient * other_coefficient
                if max(result[power].numerator.bit_length(), result[power].denominator.bit_length()) > 1024:
                    raise ValueError("excessive coefficient")
        return result

    def visit(node):
        if isinstance(node, ast.Name) and node.id == "x":
            return {1: Fraction(1)}
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return {0: Fraction(ast.get_source_segment(source, node))}
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return {degree: sign * coefficient for degree, coefficient in visit(node.operand).items()}
        if not isinstance(node, ast.BinOp):
            raise ValueError("unsupported expression")
        left, right = visit(node.left), visit(node.right)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            sign = -1 if isinstance(node.op, ast.Sub) else 1
            return {degree: left.get(degree, Fraction()) + sign * right.get(degree, Fraction())
                    for degree in left.keys() | right.keys()}
        if isinstance(node.op, ast.Mult):
            return multiply(left, right)
        if isinstance(node.op, ast.Div) and right.keys() == {0}:
            return {degree: coefficient / right[0] for degree, coefficient in left.items()}
        if isinstance(node.op, ast.Pow) and isinstance(node.right, ast.Constant) and type(node.right.value) is int:
            exponent = node.right.value
            if 0 <= exponent <= 8 and (exponent or any(left.values())):
                result = {0: Fraction(1)}
                for _ in range(exponent):
                    result = multiply(result, left)
                return result
        raise ValueError("unsupported operation")

    try:
        tree = ast.parse(source, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 32:
            return None
        return {degree: coefficient for degree, coefficient in visit(tree.body).items() if coefficient}
    except (SyntaxError, ValueError, ZeroDivisionError):
        return None


def check_answers(snapshot, evaluation, audit: dict) -> list[str]:
    scores = dict(evaluation.result.question_scores)
    warnings = []
    for position, question in enumerate(snapshot.questions, 1):
        key = str(question.question_id)
        if scores[key] != question.max_score:
            continue
        expected = solution_set(question.answer_key, allow_single=True)
        lines = evaluation.transcripts.get(key, "").splitlines()
        lines = [line.strip() for line in lines if line.strip()]
        actual = solution_set(lines[-1], allow_single=len(lines) == 1) if lines else None
        method = "rational-solutions-v1"
        # Only compare standalone expressions. An equation or a derivation needs different semantics.
        if expected is None and lines and "x" in question.answer_key:
            expected, actual = polynomial(question.answer_key), polynomial(lines[-1])
            method = "polynomial-v1"
        if expected is not None and actual is not None:
            outcome = "agrees" if expected == actual else "disagrees"
            audit["provider_calls"].append({"provider": "exact_math", "model": method,
                                             "question": position, "outcome": outcome})
            if expected != actual:
                warnings.append(f"math_answer_conflict:{position}")
    return warnings


def read_crop(client: httpx.Client, page: Page, bbox: list[float]) -> list[str]:
    with Image.open(BytesIO(page.jpeg)) as image:
        width, height = image.size
        left, top, right, bottom = bbox
        bounds = (max(0, int(left * width) - 12), max(0, int(top * height) - 12),
                  min(width, int(right * width) + 13), min(height, int(bottom * height) + 13))
        with image.crop(bounds) as crop:
            buffer = BytesIO()
            crop.save(buffer, format="JPEG", quality=93)
    response = client.post("https://api.mathpix.com/v3/text",
                           files={"file": ("crop.jpg", buffer.getvalue(), "image/jpeg")},
                           data={"options_json": '{"formats":["text"],"include_line_data":true,'
                                                 '"metadata":{"improve_mathpix":false}}'})
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError("Invalid Mathpix response")
    if body.get("error_id") in ("image_no_content", "math_confidence"):
        return []
    if body.get("error"):
        raise ValueError("Mathpix did not return readable evidence")
    return [notation(line["text"]) for line in body.get("line_data", [])
            if isinstance(line, dict) and isinstance(line.get("text"), str)]


def check_crops(extraction: Extraction, pages: dict[int, Page], audit: dict) -> list[str]:
    mode = os.getenv("GRADING_MATHPIX_MODE", "off")
    if mode not in ("shadow", "review"):
        return []
    distinct = {}
    for question in extraction.questions:
        for item in question.items:
            if item.bbox and item.page is not None and "=" in item.excerpt:
                distinct.setdefault((item.page, tuple(item.bbox)), []).append((question, item))
    ordered = sorted(distinct.items(), key=lambda group: min(
        (item.status != "uncertain", item.confidence, question.recognition) for question, item in group[1]
    ))
    if not ordered:
        return []
    app_id, key = os.getenv("MATHPIX_APP_ID"), os.getenv("MATHPIX_APP_KEY")
    if not app_id or not key:
        audit["provider_calls"].append({"provider": "mathpix", "model": MATHPIX_VERSION, "outcome": "not_configured"})
        return ["independent_ocr_unavailable"] if mode == "review" else []
    warnings = []
    regions = ordered[:MATHPIX_LIMIT]
    with httpx.Client(headers={"app_id": app_id, "app_key": key}, timeout=httpx.Timeout(8, connect=3)) as client:
        def recognize(region):
            (page, bbox), _ = region
            started = perf_counter()
            try:
                lines = read_crop(client, pages[page], bbox)
            except (OSError, TypeError, ValueError, httpx.HTTPError):
                lines = None
            return lines, round((perf_counter() - started) * 1000)

        with ThreadPoolExecutor(max_workers=len(regions)) as pool:
            results = list(pool.map(recognize, regions))
        for ((page, _), matches), (lines, elapsed_ms) in zip(regions, results):
            for question, item in matches:
                if lines is None:
                    outcome = "unavailable"
                elif notation(item.excerpt) in lines:
                    outcome = "agrees"
                else:
                    outcome = "different" if any("=" in line for line in lines) else "unreadable"
                audit["provider_calls"].append({"provider": "mathpix", "model": MATHPIX_VERSION,
                                                "question": question.question, "item": item.item, "page": page,
                                                "mode": mode, "outcome": outcome, "elapsed_ms": elapsed_ms})
                if mode == "review" and outcome != "agrees":
                    warnings.append(f"independent_ocr_{outcome}:{question.question}:{item.item}")
    return warnings
