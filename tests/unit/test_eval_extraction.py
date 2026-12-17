import io
from pathlib import Path

import pytest
import yaml

from scripts.eval_extraction import (
    FIELDS,
    GATED_FIELDS,
    MIN_CASES,
    gate,
    main,
    LABELS,
    Report,
    flatten,
    load,
    load_inputs,
    problems,
    write_inputs,
    write_labels,
)

ROW = {
    "call_number": "portal:abc",
    "source": "portal",
    "title": 'Nabór "Ścieżka SMART" # 2026\x0b',
    "url": None,
    "input_text": "Tytuł: x\x0b\n---\n  wcięty # wiersz",
    "text_hash": "h",
}


def test_sets_are_scored_per_item_and_values_within_tolerance() -> None:
    report = Report()
    report.add(
        {"sizes": ["micro", "small"], "amount_max": 500000, "support_form": "grant", "regions": "absent"},
        {"sizes": ["micro", "large"], "amount_max": 502000, "support_form": None, "regions": ["country"]},
    )
    sizes, amount, form, regions = (report.scores[n] for n in ("sizes", "amount_max", "support_form", "regions"))
    assert (sizes.tp, sizes.fp, sizes.fn) == (1, 1, 1)
    assert (amount.tp, amount.fp, amount.fn) == (1, 0, 0)  # 0.4% off, within the 1% tolerance
    assert (form.tp, form.fp, form.fn) == (0, 0, 1)
    assert (regions.tp, regions.fp, regions.fn) == (0, 1, 0)


def test_flatten_model_output() -> None:
    flat = flatten(
        {
            "amount": {"min": None, "max": 1e6, "currency": "PLN", "evidence": "x"},
            "pkd": {"allowed": [], "excluded": ["01.11.Z"], "evidence": "x"},
            "support_form": {"value": "loan", "evidence": "x"},
        }
    )
    assert flat["amount_max"] == 1e6
    assert (flat["pkd_allowed"], flat["pkd_excluded"]) == (None, ["01.11.Z"])
    assert flat["support_form"] == "loan"
    assert flat["sizes"] is None


def test_guessed_pkd_is_also_scored_by_division() -> None:
    report = Report()
    report.add({"pkd_guess": ["03.12.Z"]}, flatten({"pkd_guess": {"codes": ["03.22.Z"], "evidence": "x"}}))
    exact, division = report.scores["pkd_guess"], report.scores["pkd_guess_division"]
    assert (exact.tp, exact.fp, exact.fn) == (0, 1, 1)
    assert (division.tp, division.fp, division.fn) == (1, 0, 0)


def test_flatten_activity_profiles() -> None:
    flat = flatten({"activity_profiles": {"values": ["FISHING", "AQUACULTURE"], "evidence": "x"}})
    assert flat["activity_profiles"] == ["FISHING", "AQUACULTURE"]


def test_flags_are_single_values_and_places_are_compared_without_case() -> None:
    report = Report()
    report.add(
        {"consortium_required": True, "rd_required": False, "areas": ["Powiat  Bieszczadzki"]},
        {"consortium_required": False, "rd_required": False, "areas": ["powiat bieszczadzki", "gmina Lesko"]},
    )
    consortium, rd, areas = (report.scores[n] for n in ("consortium_required", "rd_required", "areas"))
    assert (consortium.tp, consortium.fp, consortium.fn) == (0, 1, 1)
    assert (rd.tp, rd.fp, rd.fn) == (1, 0, 0)
    assert (areas.tp, areas.fp, areas.fn) == (1, 1, 0)


def test_one_item_without_brackets_is_a_set_of_one() -> None:
    report = Report()
    report.add({"sizes": "micro", "pkd_guess": "03.12.Z"}, {"sizes": ["micro"], "pkd_guess": ["03.22.Z"]})
    assert report.scores["sizes"].tp == 1
    assert report.scores["pkd_guess_division"].tp == 1


def test_the_report_shows_every_labelled_field_and_the_guessed_divisions() -> None:
    assert set(FIELDS) == {label.name for label in LABELS} | {"pkd_guess_division"}
    assert FIELDS.index("pkd_guess_division") == FIELDS.index("pkd_guess") + 1


def test_the_export_is_yaml_with_every_field_to_fill_and_the_input_beside_it(tmp_path: Path) -> None:
    labels = io.StringIO()
    write_labels([ROW], labels, "gold-v1")
    (record,) = [doc for doc in yaml.safe_load_all(labels.getvalue()) if doc]
    assert record["title"] == 'Nabór "Ścieżka SMART" # 2026 '  # a control character YAML cannot hold
    assert record["url"] is None
    assert record["expected"] == {label.name: None for label in LABELS}
    assert problems(record) == []

    path = tmp_path / "gold.yaml"
    path.write_text(labels.getvalue(), encoding="utf-8")
    with open(tmp_path / "gold.inputs.jsonl", "w", encoding="utf-8") as out:
        write_inputs([ROW], out)
    assert load(path)[0]["call_number"] == "portal:abc"
    assert load_inputs(path) == {"portal:abc": ROW["input_text"]}  # exactly the text the model read


def test_typos_in_labels_are_refused_not_scored(tmp_path: Path) -> None:
    expected = {
        "sizes": ["micro", "smal"],
        "pkd_allowed": [62.01],
        "consortium_required": "tak",
        "amount_max": "500 tys.",
        "selection_mode": "konkurs",
        "beneficiary": ["ngo"],
        "beneficiaries": ["enterprise", "ngo"],
        "areas": ["gmina Lesko"],
        "min_trl": 4,
    }
    found = problems({"expected": expected})
    assert len(found) == 6, found
    assert any("unknown field beneficiary" in problem for problem in found)

    path = tmp_path / "gold.yaml"
    path.write_text(yaml.safe_dump({"call_number": "x", "expected": expected}), encoding="utf-8")
    with pytest.raises(ValueError, match="6 problems"):
        load(path)


def test_unreviewed_is_not_verified_absence():
    report = Report()
    report.add({"sizes": None}, {"sizes": ["micro"], "pkd_guess": ["01.11.Z"]})
    assert report.scores["sizes"].fp == report.scores["pkd_guess_division"].fp == 0
    report.add({"sizes": "absent", "rd_required": "absent"}, {"sizes": ["micro"], "rd_required": False})
    assert report.scores["sizes"].fp == report.scores["rd_required"].fp == 1


def test_gate_requires_independent_cases_predictions_and_recall():
    report = Report()
    expected = dict.fromkeys(GATED_FIELDS, 1)
    assert len(gate(report)) == len(GATED_FIELDS)
    for _ in range(MIN_CASES - 1):
        report.add(expected, expected)
    assert gate(report)
    report.add(expected, expected)
    assert gate(report) == []
    report.add(expected, {**expected, "min_closed_fiscal_years": None})
    assert len(gate(report)) == 1 and "recall" in gate(report)[0]
    report = Report()
    report.add({"pkd_allowed": list(range(20))}, {"pkd_allowed": list(range(20))})
    assert any("pkd_allowed insufficient" in failure for failure in gate(report))


def test_unlabelled_sample_stops_before_database_or_model(tmp_path, monkeypatch):
    labels = tmp_path / "empty.yaml"
    labels.write_text("call_number: abc\nexpected: {sizes: null}")
    monkeypatch.setattr("sys.argv", ["eval_extraction", "score", str(labels)])
    with pytest.raises(SystemExit, match="No reviewed"):
        main()
