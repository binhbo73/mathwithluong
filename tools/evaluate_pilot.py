"""Compare anonymized reference and predicted judgments by case ID."""

import argparse
import json
import math
from decimal import Decimal, InvalidOperation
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
    group: str | None = Field(default=None, min_length=1, max_length=80)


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


def evaluate(reference: dict[str, Case], predictions: dict[str, Case], serious_error: Decimal = Decimal("0.5")) -> dict:
    if not reference or reference.keys() != predictions.keys():
        raise ValueError("Both inputs must contain the same nonempty set of unique case IDs")
    total_formulas = exact_formulas = total_maps = exact_maps = tp = fp = fn = 0
    failures = passes = false_pass = false_fail = held = 0
    errors, released_errors = [], []
    serious = exact_scores = rubric_correct = rubric_total = 0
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
            if actual.passed is not None:
                released_errors.append(errors[-1])
                exact_scores += errors[-1] == 0
                serious += errors[-1] >= serious_error or actual.passed != expected.passed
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
            rubric_prediction = actual.rubric_items or {}
            rubric_total += len(expected.rubric_items.keys() | rubric_prediction.keys())
            rubric_correct += sum(rubric_prediction.get(key) is status for key, status in expected.rubric_items.items())
            tp += len(correct & found)
            fp += len(found - correct)
            fn += len(correct - found)
    released = len(released_errors)
    upper = None
    if released:
        rate = serious / released
        z = 1.6448536269514722
        upper = (rate + z*z/(2*released) + z*math.sqrt(rate*(1-rate)/released + z*z/(4*released*released))) / (1 + z*z/released)
    return {
        "cases": len(reference), "scored_cases": len(errors), "released_cases": len(reference) - held,
        "release_rate": ratio(released, len(reference)), "released_exact_score_rate": ratio(exact_scores, released),
        "released_mean_absolute_score_error": float(sum(released_errors) / released) if released else None,
        "released_serious_error_rate": ratio(serious, released), "released_serious_error_upper95_wilson": upper,
        "released_serious_errors": serious, "rubric_accuracy": ratio(rubric_correct, rubric_total),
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
    parser.add_argument("--serious-error", default="0.5", help="Significant absolute error, in score units")
    parser.add_argument("--compare", action="append", type=Path, default=[], help="Additional prediction JSONL with matching case IDs")
    options = parser.parse_args()
    try:
        serious_error = Decimal(options.serious_error)
        if not serious_error.is_finite() or serious_error <= 0:
            raise ValueError("Significant absolute error must be positive and finite")
        reference = load(options.reference)

        def report_for(path):
            predictions = load(path)
            report = evaluate(reference, predictions, serious_error)
            groups = sorted({item.group for item in reference.values() if item.group})
            if groups:
                report["groups"] = {}
                for group in groups:
                    subset = {key: item for key, item in reference.items() if item.group == group}
                    report["groups"][group] = evaluate(subset, {key: predictions[key] for key in subset}, serious_error)
            return report

        report = report_for(options.predictions)
        if options.compare:
            report["comparisons"] = {str(path): report_for(path) for path in options.compare}
        misses = []
        if options.thresholds:
            thresholds = json.loads(options.thresholds.read_text(encoding="utf-8-sig"))
            if not isinstance(thresholds, dict) or not thresholds:
                raise ValueError("Thresholds must be a nonempty object")
            for metric, rule in thresholds.items():
                parts = metric.split(".")
                scope, key = report, metric
                if len(parts) == 3 and parts[0] == "groups":
                    scope, key = report.get("groups", {}).get(parts[1], {}), parts[2]
                    valid_metric = key in report and type(report[key]) in (int, float, type(None))
                else:
                    valid_metric = key in scope
                if not valid_metric or not isinstance(rule, dict) or len(rule) != 1:
                    raise ValueError(f"Invalid threshold for {metric}")
                operator, limit = next(iter(rule.items()))
                if operator not in ("min", "max") or type(limit) not in (int, float) or not 0 <= limit < float("inf"):
                    raise ValueError(f"Invalid threshold for {metric}")
                value = scope.get(key)
                if value is None or type(value) not in (int, float) or (value < limit if operator == "min" else value > limit):
                    misses.append(metric)
            report["threshold_misses"] = misses
        print(json.dumps(report, indent=2))
        if misses:
            raise SystemExit(2)
    except InvalidOperation:
        parser.error("Significant absolute error must be a decimal number")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
