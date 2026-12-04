"""Compare anonymized reference and predicted judgments by case ID."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(min_length=1, max_length=120)
    score: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    passed: bool | None
    formulas: dict[str, str] | None = None
    question_pages: dict[str, list[int]] | None = None
    rubric_items: dict[str, bool | None] | None = None


def load(path: Path) -> dict[str, Case]:
    records = {}
    for index, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = Case.model_validate_json(line)
            if case.case_id in records:
                raise ValueError("duplicate case_id")
        except ValueError as error:
            raise ValueError(f"{path.name}, line {index}: {type(error).__name__}") from error
        records[case.case_id] = case
    return records


def ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def evaluate(reference: dict[str, Case], predictions: dict[str, Case]) -> dict:
    if not reference or reference.keys() != predictions.keys():
        raise ValueError("Both inputs must contain the same nonempty set of unique case IDs")
    total_formulas = exact_formulas = total_maps = exact_maps = tp = fp = fn = 0
    failures = passes = false_pass = false_fail = held = 0
    errors = []
    for key, expected in reference.items():
        actual = predictions[key]
        if expected.score is None or expected.passed is None:
            raise ValueError("Every reference case requires a score and pass/fail label")
        if actual.passed is not None and actual.score is None:
            raise ValueError("Every released prediction requires a score")
        held += actual.passed is None
        failures += not expected.passed
        passes += expected.passed
        false_pass += not expected.passed and actual.passed is True
        false_fail += expected.passed and actual.passed is False
        if actual.score is not None:
            errors.append(abs(expected.score - actual.score))
        if expected.formulas is not None:
            found = actual.formulas or {}
            keys = expected.formulas.keys() | found.keys()
            total_formulas += len(keys)
            exact_formulas += sum(key in expected.formulas and found.get(key) == expected.formulas[key] for key in keys)
        if expected.question_pages is not None:
            found = actual.question_pages or {}
            keys = expected.question_pages.keys() | found.keys()
            total_maps += len(keys)
            exact_maps += sum(
                key in expected.question_pages and key in found
                and set(expected.question_pages[key]) == set(found[key]) for key in keys
            )
        if expected.rubric_items is not None:
            if None in expected.rubric_items.values():
                raise ValueError("Reference rubric items require true or false labels")
            correct = {key for key, status in expected.rubric_items.items() if status}
            found = {key for key, status in (actual.rubric_items or {}).items() if status}
            tp += len(correct & found)
            fp += len(found - correct)
            fn += len(correct - found)
    return {
        "cases": len(reference), "scored_cases": len(errors), "released_cases": len(reference) - held,
        "formula_exact_match": ratio(exact_formulas, total_formulas),
        "question_segmentation_accuracy": ratio(exact_maps, total_maps),
        "rubric_precision": ratio(tp, tp + fp), "rubric_recall": ratio(tp, tp + fn),
        "mean_absolute_score_error": float(sum(errors) / len(errors)) if errors else None,
        "false_pass_rate": ratio(false_pass, failures), "false_fail_rate": ratio(false_fail, passes),
        "review_rate": ratio(held, len(reference)),
        "counts": {"formulas": total_formulas, "question_labels": total_maps, "expected_fail": failures,
                   "expected_pass": passes, "false_pass": false_pass, "false_fail": false_fail, "held": held},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--thresholds", type=Path)
    options = parser.parse_args()
    try:
        report = evaluate(load(options.reference), load(options.predictions))
        misses = []
        if options.thresholds:
            thresholds = json.loads(options.thresholds.read_text(encoding="utf-8-sig"))
            if not isinstance(thresholds, dict) or not thresholds:
                raise ValueError("Thresholds must be a nonempty object")
            for metric, rule in thresholds.items():
                if metric not in report or not isinstance(rule, dict) or len(rule) != 1:
                    raise ValueError(f"Invalid threshold for {metric}")
                operator, limit = next(iter(rule.items()))
                if operator not in ("min", "max") or type(limit) not in (int, float) or not 0 <= limit < float("inf"):
                    raise ValueError(f"Invalid threshold for {metric}")
                value = report[metric]
                if value is None or type(value) not in (int, float) or (value < limit if operator == "min" else value > limit):
                    misses.append(metric)
            report["threshold_misses"] = misses
        print(json.dumps(report, indent=2))
        if misses:
            raise SystemExit(2)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
