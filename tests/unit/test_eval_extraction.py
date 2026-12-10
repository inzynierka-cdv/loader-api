from scripts.eval_extraction import Report, flatten


def test_sets_are_scored_per_item_and_values_within_tolerance() -> None:
    report = Report()
    report.add(
        {"sizes": ["micro", "small"], "amount_max": 500000, "support_form": "grant", "regions": None},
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
