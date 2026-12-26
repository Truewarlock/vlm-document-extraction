"""Accuracy per field and time per document, against hand-made labels.

See eval/README.md for the label format.

    uv run python eval/run_eval.py --draft     write draft labels to correct by hand
    uv run python eval/run_eval.py             measure and print
    uv run python eval/run_eval.py --save      also add the summary to results.md
"""

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import median

from pydantic import ValidationError

from document_extractor import config
from document_extractor.extract import PROMPT_VERSION, Extraction, extract_image
from document_extractor.prepare import prepare_image
from document_extractor.schema import Document, Item
from document_extractor.validate import find_issues

TEST_SET_DIR = config.DATA_DIR / "testset"
RUNS_DIR = config.DATA_DIR / "eval"
RESULTS_PATH = Path(__file__).with_name("results.md")

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
KEY_FIELDS = ("total", "document_date", "currency")
FIELDS = (
    *KEY_FIELDS,
    "document_type",
    "vendor",
    "vendor_tax_id",
    "due_date",
    "warranty_months",
    "items",
)


class Label(Document):
    """The correct values. Leave `items` out to skip scoring them."""

    items: list[Item] | None = None


@dataclass(frozen=True)
class Outcome:
    field: str
    expected: object
    actual: object
    correct: bool

    @property
    def invented(self) -> bool:
        """The model gave a value for something that is not on the document."""
        return self.expected is None and self.actual is not None


def _comparable(field: str, value: object) -> object:
    if value is None:
        return None
    if field == "vendor":  # ignore case, spacing and punctuation: "S.R.L." is "SRL"
        return re.sub(r"[\W_]+", "", value.casefold())
    if field == "vendor_tax_id":  # the RO prefix only marks VAT registration
        return re.sub(r"[\W_]+", "", value.upper()).removeprefix("RO")
    if field == "items":  # wording varies, so compare the amounts
        return Counter(item.line_total for item in value)
    return value


def score(label: Label, document: Document | None) -> list[Outcome]:
    """Compare every labelled field. A failed extraction gets every field wrong."""
    outcomes = []
    for field in FIELDS:
        expected = getattr(label, field)
        if field == "items" and expected is None:
            continue
        actual = getattr(document, field) if document else None
        correct = document is not None and (
            _comparable(field, expected) == _comparable(field, actual)
        )
        outcomes.append(Outcome(field, expected, actual, correct))
    return outcomes


def find_images(folder: Path) -> list[Path]:
    images = sorted(p for p in folder.glob("*") if p.suffix.lower() in IMAGE_SUFFIXES)
    repeated = [s for s, n in Counter(p.stem for p in images).items() if n > 1]
    if repeated:
        raise SystemExit(f"Images share a name, so labels are ambiguous: {repeated}")
    return images


def load_labels(images: list[Path]) -> dict[Path, Label]:
    """Read every label before the slow part, so that all mistakes show up at once."""
    labels, problems = {}, []
    for image in images:
        path = image.with_suffix(".json")
        if not path.exists():
            continue
        try:
            labels[image] = Label.model_validate_json(path.read_text(encoding="utf-8-sig"))
        except ValidationError as exc:
            problems += [
                f"{path.name}: {'.'.join(map(str, e['loc']))}: {e['msg']}"
                for e in exc.errors()
            ]
    if problems:
        raise SystemExit("Fix these labels first:\n" + "\n".join(problems))
    return labels


def write_drafts(images: list[Path], model: str) -> None:
    for image in images:
        draft = image.with_suffix(".draft.json")
        if image.with_suffix(".json").exists() or draft.exists():
            continue
        result = extract_image(prepare_image(image), model=model)
        if result.document is None:
            print(f"{image.name}: no draft, label it by hand ({result.error})")
            continue
        # Amounts as JSON numbers, which are easier to correct than strings.
        data = result.document.model_dump(mode="json")
        for amounts, keys in [(data, ["total"])] + [
            (item, ["quantity", "unit_price", "line_total"]) for item in data["items"]
        ]:
            for key in keys:
                if amounts[key] is not None:
                    amounts[key] = float(amounts[key])
        draft.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{image.name}: wrote {draft.name}", flush=True)


def summarize(
    runs: list[tuple[Path, Extraction, list[Outcome]]], model: str, when: datetime
) -> str:
    """Counts only: results.md is committed, so it must not hold document data."""
    times = [result.duration_seconds for _, result, _ in runs]
    failed = sum(result.document is None for _, result, _ in runs)
    key_fields_correct = [
        all(o.correct for o in outcomes if o.field in KEY_FIELDS) for _, _, outcomes in runs
    ]
    accepted_correct = [
        correct
        for (_, result, _), correct in zip(runs, key_fields_correct)
        if result.document and not find_issues(result.document)
    ]
    lines = [
        f"## {when:%Y-%m-%d %H:%M}, {model}, prompt {PROMPT_VERSION}",
        "",
        f"- Documents: {len(runs)}, of which {failed} failed to extract",
        f"- Total, date and currency all correct: {_share(sum(key_fields_correct), len(runs))}",
        f"- Auto-accepted: {_share(len(accepted_correct), len(runs))}",
        "- Auto-accepted with total, date and currency all correct: "
        f"{_share(sum(accepted_correct), len(accepted_correct))}",
        f"- Time per document: median {median(times):.1f} s, slowest {max(times):.1f} s",
        "",
        "| Field | Correct | Invented |",
        "|---|---|---|",
    ]
    for field in FIELDS:
        scored = [o for _, _, outcomes in runs for o in outcomes if o.field == field]
        if not scored:
            continue
        absent = sum(o.expected is None for o in scored)
        invented = f"{sum(o.invented for o in scored)} of {absent}" if absent else "-"
        correct = _share(sum(o.correct for o in scored), len(scored))
        lines.append(f"| `{field}` | {correct} | {invented} |")
    return "\n".join(lines) + "\n"


def _share(part: int, whole: int) -> str:
    if not whole:
        return "none"
    return f"{part}/{whole} ({part / whole:.0%})"


def evaluate(labels: dict[Path, Label], model: str):
    runs = []
    for number, (image, label) in enumerate(labels.items(), start=1):
        result = extract_image(prepare_image(image), model=model)
        outcomes = score(label, result.document)
        runs.append((image, result, outcomes))
        print(f"[{number}/{len(labels)}] {image.name}: {result.duration_seconds:.1f} s")
        if result.document is None:
            print(f"    failed: {result.error}")
        else:
            for o in outcomes:
                if not o.correct:
                    print(f"    {o.field}: expected {_show(o.expected)}, got {_show(o.actual)}")
            issues = find_issues(result.document)
            print(f"    -> {'review: ' + ', '.join(issues) if issues else 'accepted'}")
        sys.stdout.flush()
    return runs


def _show(value: object) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(str(item.line_total) for item in value) + "]"
    return str(value)


def save_details(runs, model: str, when: datetime) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{when:%Y%m%d-%H%M%S}-{re.sub(r'[^\w.-]', '_', model)}.json"
    details = [
        {
            "file": image.name,
            "seconds": round(result.duration_seconds, 2),
            "error": result.error,
            "wrong": [o.field for o in outcomes if not o.correct],
            "issues": find_issues(result.document) if result.document else [],
            "raw_output": result.raw_output,
        }
        for image, result, outcomes in runs
    ]
    path.write_text(json.dumps(details, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure extraction accuracy.")
    parser.add_argument("--model", default=config.MODEL)
    parser.add_argument("--folder", type=Path, default=TEST_SET_DIR)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--draft", action="store_true", help="write draft labels and stop")
    mode.add_argument("--save", action="store_true", help="add the summary to results.md")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    images = find_images(args.folder)
    if not images:
        raise SystemExit(f"No JPG or PNG images in {args.folder}")
    if args.draft:
        write_drafts(images, args.model)
        return

    labels = load_labels(images)
    if len(labels) < len(images):
        print(f"Skipping {len(images) - len(labels)} images without a finished label")
    if not labels:
        raise SystemExit("No labels yet. Start with --draft, see eval/README.md")

    when = datetime.now()
    runs = evaluate(labels, args.model)
    summary = summarize(runs, args.model, when)
    print(f"\n{summary}\nDetails: {save_details(runs, args.model, when)}")
    if args.save:
        with RESULTS_PATH.open("a", encoding="utf-8") as results:
            results.write(f"\n{summary}")
        print(f"Added to {RESULTS_PATH}")


if __name__ == "__main__":
    main()
