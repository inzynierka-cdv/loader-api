"""Measure the extraction against calls labelled by hand, next to the regex rules it is meant to beat.

    # 1. A sample of current calls to label: fill every "expected" field by hand (null = the text says nothing)
    python -m scripts.eval_extraction export --per-source 8 > tests/eval/gold_calls.jsonl

    # 2. Score the regex rules already in silver (free) and the model (calls Vertex AI, costs money)
    python -m scripts.eval_extraction score tests/eval/gold_calls.jsonl --baseline-only
    python -m scripts.eval_extraction score tests/eval/gold_calls.jsonl

Fields that are sets (sizes, regions...) are scored per item: a call for micro and small firms predicted
as micro only is one hit and one miss. Single values (amounts, percentages) are hits when equal within 1%.
Precision says how often a stated fact is right, recall how many of the true facts were found. Precision
matters more here: a wrong fact can hide a call from a company, a missing one only leaves it uncertain.
"""

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text

from app.db.session import engine
from app.config import settings
from app.extraction.client import PROMPT_VERSION, GeminiExtractor
from app.extraction.validate import validate

SET_FIELDS = (
    "sizes",
    "groups",
    "regions",
    "themes",
    "pkd_allowed",
    "pkd_excluded",
    "pkd_guess",
    # The matcher compares guessed PKD by division ("03"), so that is scored too; derived, not labelled
    "pkd_guess_division",
    "activity_profiles",
)
LABELLED_FIELDS = tuple(name for name in SET_FIELDS if name != "pkd_guess_division")
VALUE_FIELDS = (
    "amount_min",
    "amount_max",
    "aid_intensity_min",
    "aid_intensity_max",
    "own_contribution_min",
    "support_form",
)
FIELDS = LABELLED_FIELDS + VALUE_FIELDS
TOLERANCE = 0.01
# USD per million tokens of the default model (gemini-3.8-flash, global endpoint, December 2026: the price
# doubles to 1.50/7.50 on 1 January 2027). Prices change: check the Vertex AI price list and pass
# --price-in/--price-out.
PRICE_IN, PRICE_OUT = 0.75, 3.75
GROUPS = ("startup", "consortium", "research_body", "local_authority")


def flatten(output: dict[str, Any]) -> dict[str, Any]:
    """Validated model output (app.extraction.validate) → the flat shape of a gold record."""
    pkd = output.get("pkd") or {}
    amount = output.get("amount") or {}
    intensity = output.get("aid_intensity") or {}
    return {
        "sizes": (output.get("sizes") or {}).get("values"),
        "groups": (output.get("groups") or {}).get("values"),
        "regions": (output.get("regions") or {}).get("values"),
        "themes": (output.get("themes") or {}).get("values"),
        "pkd_allowed": pkd.get("allowed") or None,
        "pkd_excluded": pkd.get("excluded") or None,
        "pkd_guess": (output.get("pkd_guess") or {}).get("codes") or None,
        "activity_profiles": (output.get("activity_profiles") or {}).get("values"),
        "amount_min": amount.get("min"),
        "amount_max": amount.get("max"),
        "aid_intensity_min": intensity.get("min_percent"),
        "aid_intensity_max": intensity.get("max_percent"),
        "own_contribution_min": (output.get("own_contribution") or {}).get("min_percent"),
        "support_form": (output.get("support_form") or {}).get("value"),
    }


# What the deterministic rules of 007-010 already know about a call, in the same flat shape
_BASELINE_SQL = text(
    """
    SELECT c.call_number,
           (SELECT array_agg(DISTINCT k.value_text) FROM silver.criterion k
             WHERE k.call_number = c.call_number AND k.code = 'SIZE' AND k.operator = 'in'
               AND k.confidence <> 'llm') AS sizes,
           (SELECT array_agg(DISTINCT g.group_code) FROM silver.call_group g
             WHERE g.call_number = c.call_number AND g.group_code = ANY(:groups)) AS groups,
           (SELECT array_agg(DISTINCT r.region_code) FROM silver.call_region r
             WHERE r.call_number = c.call_number) AS regions,
           (SELECT array_agg(DISTINCT t.theme_code) FROM silver.call_theme t
             WHERE t.call_number = c.call_number AND t.confidence <> 'llm') AS themes,
           c.amount_min::float AS amount_min,
           c.amount_max::float AS amount_max,
           c.aid_intensity_min::float AS aid_intensity_min,
           c.aid_intensity_max::float AS aid_intensity_max,
           (SELECT min(k.value_num)::float FROM silver.criterion k
             WHERE k.call_number = c.call_number AND k.code = 'OWN_CONTRIBUTION'
               AND k.confidence <> 'llm') AS own_contribution_min,
           silver.support_form_code(c.support_form) AS support_form
    FROM silver.call c
    WHERE c.call_number = ANY(:numbers)
    """
)

_SAMPLE_SQL = text(
    """
    SELECT call_number, source, input_text FROM (
        SELECT i.call_number, c.source, i.input_text,
               row_number() OVER (PARTITION BY c.source ORDER BY md5(i.call_number || :seed)) AS n
        FROM silver.v_extraction_input i
        JOIN silver.call c USING (call_number)
    ) s
    WHERE n <= :per_source
    ORDER BY source, call_number
    """
)


@dataclass
class Score:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p and r else None


@dataclass
class Report:
    scores: dict[str, Score] = field(default_factory=lambda: defaultdict(Score))
    calls: int = 0
    failed: int = 0
    facts_kept: int = 0
    facts_rejected: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, expected: dict[str, Any], predicted: dict[str, Any]) -> None:
        self.calls += 1
        expected, predicted = _with_divisions(expected), _with_divisions(predicted)
        for name in SET_FIELDS:
            want, got = set(expected.get(name) or ()), set(predicted.get(name) or ())
            score = self.scores[name]
            score.tp += len(want & got)
            score.fp += len(got - want)
            score.fn += len(want - got)
        for name in VALUE_FIELDS:
            want, got = expected.get(name), predicted.get(name)
            score = self.scores[name]
            if got is not None and want is not None and _equal(want, got):
                score.tp += 1
                continue
            if got is not None:
                score.fp += 1
            if want is not None:
                score.fn += 1


def _with_divisions(record: dict[str, Any]) -> dict[str, Any]:
    codes = record.get("pkd_guess")
    return {**record, "pkd_guess_division": sorted({code[:2] for code in codes}) if codes else None}


def _equal(want: Any, got: Any) -> bool:
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(want - got) <= TOLERANCE * max(abs(want), 1)
    return want == got


def export(per_source: int, seed: str) -> None:
    with engine.connect() as conn:
        rows = conn.execute(_SAMPLE_SQL, {"per_source": per_source, "seed": seed}).mappings().all()
    for row in rows:
        record = {**row, "expected": {name: None for name in FIELDS}}
        print(json.dumps(record, ensure_ascii=False))


def load(path: str) -> list[dict[str, Any]]:
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def baseline(records: list[dict[str, Any]]) -> Report:
    with engine.connect() as conn:
        rows = conn.execute(
            _BASELINE_SQL, {"numbers": [r["call_number"] for r in records], "groups": list(GROUPS)}
        ).mappings().all()
    known = {row["call_number"]: dict(row) for row in rows}
    report = Report()
    for record in records:
        report.add(record["expected"], known.get(record["call_number"], {}))
    return report


def model(records: list[dict[str, Any]]) -> Report:
    extractor = GeminiExtractor.from_settings()
    report = Report()
    for record in records:
        result = extractor.extract(record["input_text"])
        report.input_tokens += result.input_tokens or 0
        report.output_tokens += result.output_tokens or 0
        if result.extraction is None:
            report.failed += 1
            report.add(record["expected"], {})
            continue
        kept, rejected = validate(result.extraction, record["input_text"])
        report.facts_kept += len(kept)
        report.facts_rejected += len(rejected)
        report.add(record["expected"], flatten(kept))
        print(f"  {record['call_number']}: {len(kept)} facts, {len(rejected)} rejected", file=sys.stderr)
    return report


def _pct(value: float | None) -> str:
    return "   -" if value is None else f"{100 * value:4.0f}"


def show(reports: dict[str, Report], price_in: float = PRICE_IN, price_out: float = PRICE_OUT) -> None:
    names = list(reports)
    print("field".ljust(22) + "".join(f"{n:>22}" for n in names))
    print(" " * 22 + "".join(f"{'P    R   F1  n':>22}" for _ in names))
    for name in FIELDS:
        cells = []
        for report in reports.values():
            s = report.scores[name]
            cells.append(f"{_pct(s.precision)} {_pct(s.recall)} {_pct(s.f1)} {s.tp + s.fn:3d}".rjust(22))
        print(name.ljust(22) + "".join(cells))
    for label, report in reports.items():
        if label == "regex":
            continue
        share = report.facts_rejected / max(1, report.facts_kept + report.facts_rejected)
        cost = (report.input_tokens * price_in + report.output_tokens * price_out) / 1e6
        print(
            f"\n{label}: {report.calls} calls, {report.failed} failed, {100 * share:.0f}% facts rejected "
            f"(quote not in text or nonsense), {report.input_tokens} in / {report.output_tokens} out tokens, "
            f"~${cost:.4f} (${cost / max(1, report.calls):.5f} per call)"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("export", help="print a sample of calls to label, as JSONL")
    sample.add_argument("--per-source", type=int, default=8)
    sample.add_argument("--seed", default="gold-v1", help="another seed gives another sample")
    score = commands.add_parser("score", help="score the regex rules and the model against a labelled file")
    score.add_argument("path")
    score.add_argument("--baseline-only", action="store_true", help="skip the model (no cost)")
    score.add_argument("--price-in", type=float, default=PRICE_IN, help="USD per million input tokens")
    score.add_argument("--price-out", type=float, default=PRICE_OUT, help="USD per million output tokens")
    args = parser.parse_args()

    if args.command == "export":
        export(args.per_source, args.seed)
        return
    records = load(args.path)
    reports = {"regex": baseline(records)}
    if not args.baseline_only:
        reports[f"{settings.llm_model} {PROMPT_VERSION}"] = model(records)
    show(reports, args.price_in, args.price_out)


if __name__ == "__main__":
    main()
