"""Synthetic unit tests for the optional English quantity guard."""

import sys
from fractions import Fraction

import pytest

from edu_grader import reading_quantities as quantities


def test_conjunctions_and_non_numeric_text_need_no_optional_dependencies(monkeypatch):
    def unexpected():
        pytest.fail("loaded the optional parser for a non-numeric phrase")

    monkeypatch.setattr(quantities, "_registry", unexpected)
    for phrase in (
        "Once the rain stopped",
        "Once she arrived",
        "Once she'd sanded it",
        "once she’d sanded it",
        "The second runner finished",
        "The painter kept the violet brush and returned the yellow one.",
        "The red one was chosen.",
        "The one that fell off the shelf",
        "The one who won the race",
        "She kept the one he chose.",
        "They picked the smaller one.",
        "This one was louder.",
        "Once more, she waved.",
        "Go at once!",
    ):
        assert quantities.compare_quantities(phrase, "When she arrived") == "absent"


@pytest.mark.parametrize("missing", ["number_parser", "pint"])
def test_unavailable_dependencies_never_confirm_amounts(monkeypatch, missing):
    quantities._registry.cache_clear()
    monkeypatch.setitem(sys.modules, missing, None)
    assert quantities.compare_quantities("one minute", "60 seconds") == "unknown"
    assert quantities.compare_quantities("30 minutes", "2 hours") == "unknown"
    result = quantities.inspect_quantities("one in four", "25%")
    assert (result.result, result.reason) == ("unknown", "dependency")
    assert not result.expected and not result.actual


def test_comparison_pins_one_registry_across_cold_cache_misses(monkeypatch):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    # Bypass the cache to reproduce concurrent misses without depending on timing.
    monkeypatch.setattr(quantities, "_registry", quantities._registry.__wrapped__)
    assert quantities.compare_quantities("1 minute", "60 seconds") == "equivalent"


def test_invalid_unit_conversion_is_inconclusive(monkeypatch):
    pint = pytest.importorskip("pint")

    def unavailable():
        raise pint.errors.UndefinedUnitError("minute")

    monkeypatch.setattr(quantities, "_registry", unavailable)
    assert quantities.compare_quantities("1 minute", "60 seconds") == "unknown"


@pytest.mark.parametrize(
    ("reference", "claim", "result"),
    [
        ("three and a half kilometres", "3500 m", "equivalent"),
        ("the walk lasted two and a half hours", "150 minutes", "equivalent"),
        ("an hour and a half after lunch", "90 minutes after lunch", "equivalent"),
        ("one and a quarter miles", "6600 feet", "equivalent"),
        ("a day and a quarter", "30 hours", "equivalent"),
        ("six and three quarters of a metre", "675 cm", "equivalent"),
        ("two and a quarter kilograms", "2150 grams", "conflict"),
        ("a mile and half an hour", "30 minutes and 5280 ft", "equivalent"),
        ("two miles and half an hour", "2.5 miles", "unknown"),
        ("nearly a day and a half", "36 hours", "unknown"),
        ("the blue one was 30 cm long", "30 centimetres", "equivalent"),
        ("the one that cost four coins", "five coins", "conflict"),
        ("the one day they waited", "24 hours", "equivalent"),
        ("the one day they waited", "48 hours", "conflict"),
        ("three hundred metres shorter", "300 m shorter.", "equivalent"),
        ("three hundred and twenty-five students", "325 students", "equivalent"),
        ("a quarter of an hour", "15 minutes", "equivalent"),
        (
            "a quarter of an hour before the concert started",
            "The concert got under way 15 minutes after boarding began.",
            "equivalent",
        ),
        ("walked over the bridge for three miles", "3 miles", "equivalent"),
        ("quarter of an hour", "900 seconds", "equivalent"),
        ("three quarters of an hour", "45 min", "equivalent"),
        ("half an hour", "30 minutes", "equivalent"),
        ("1/2 an hour", "0.5 h", "equivalent"),
        ("a minute before", "a minute after", "equivalent"),
        ("half a dozen eggs", "six eggs", "equivalent"),
        ("twelve eggs", "A dozen eggs remained.", "equivalent"),
        ("twelve painted eggs", "A dozen painted eggs remained in the basket.", "equivalent"),
        ("a dozen eggs", "Eleven eggs survived.", "conflict"),
        ("twelve blue eggs", "Twelve red eggs remained.", "unknown"),
        ("twelve egg cartons", "A dozen egg boxes remained.", "unknown"),
        ("twelve eggs", "Twelve eggshells remained.", "unknown"),
        ("the group had two dozen eggs", "24 eggs", "equivalent"),
        ("two hours", "120 minutes", "equivalent"),
        ("one second", "1 s", "equivalent"),
        ("1.5km", "1500 metres", "equivalent"),
        ("300 grams", "0.3 kg", "equivalent"),
        ("1 litre", "1000 ml", "equivalent"),
        ("one mile", "5280 feet", "equivalent"),
        ("walked 3 miles in 2 hours", "In 120 min she walked three miles.", "equivalent"),
        ("three flashes every nine seconds", "3 flashes every 9 seconds", "equivalent"),
        ("went once a day", "went one time daily", "equivalent"),
        ("went twice a day", "went two times per day", "equivalent"),
        ("he called once", "he called 1 time", "equivalent"),
        ("two hours", "2 minutes", "conflict"),
        ("three miles", "three metres", "conflict"),
        ("three miles", "3 hours", "conflict"),
        ("three hundred students", "301 students", "conflict"),
        ("three flashes every nine seconds", "3 flashes every 8 seconds", "conflict"),
        ("once a week", "twice a week", "conflict"),
        ("3 miles in 2 hours", "5 miles in 2 hours", "conflict"),
        ("3 miles in 2 hours", "2 miles in 3 hours", "conflict"),
        ("a quarter of an hour", "14 minutes", "conflict"),
        ("walked three miles", "walked", "unknown"),
        ("walked three miles", "walked 3", "unknown"),
        ("walked three miles", "walked 3 miles in 2 hours", "unknown"),
        ("three eggs", "three apples", "unknown"),
        ("one month", "30 days", "unknown"),
        ("once she arrived", "she arrived once", "unknown"),
        ("3 flashes every 9 seconds", "3 flashes in 9 seconds", "unknown"),
        ("3 miles then 5 miles", "5 miles then 3 miles", "unknown"),
        ("3 miles then 3 miles", "3 miles", "unknown"),
        ("3 miles in 2 hours", "4 hours and 5 miles then 2 hours", "unknown"),
        ("three to five miles", "3 miles", "unknown"),
        ("three-five miles", "3 miles", "unknown"),
        ("3–5 miles", "3 miles", "unknown"),
        ("at least 3 miles", "3 miles", "unknown"),
        ("under a minute", "1 minute", "unknown"),
        ("over three miles", "3 miles", "unknown"),
        ("3 miles/hour", "3 miles", "unknown"),
        ("about three miles", "3 miles", "unknown"),
        ("2.3.4 miles", "4 miles", "unknown"),
        ("one hundred hundred miles", "10000 miles", "unknown"),
        ("3/0 hours", "3 hours", "unknown"),
        ("-2 hours", "2 hours", "unknown"),
        ("2:00 pm", "2 hours", "unknown"),
    ],
)
def test_quantity_comparison(reference, claim, result):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    assert quantities.compare_quantities(reference, claim) == result
    assert quantities.compare_quantities(claim, reference) == result


@pytest.mark.parametrize(
    ("reference", "claim", "result"),
    [
        ("one kilo and two hundred grams", "1200 g", "equivalent"),
        ("one kilo plus a hundred grams", "1100 g", "equivalent"),
        ("The parcel weighed 2 kg 75 g.", "2.075 kilos", "equivalent"),
        ("two metres and seven centimetres", "207 cm", "equivalent"),
        ("three minutes plus twenty seconds", "200 seconds", "equivalent"),
        ("1 min + 4 s", "65 seconds", "conflict"),
        ("one metre fifty centimetres", "105 cm", "conflict"),
        ("two kilos", "200 grams", "conflict"),
        ("one decilitre", "10 centiliters", "equivalent"),
        ("three deciliters", "300 ml", "equivalent"),
        ("two centilitres", "0.2 dl", "equivalent"),
        ("4 cl", "400 ml", "conflict"),
        ("a deciliter every minute", "6 litres per hour", "equivalent"),
        ("one kilo of rice and 200 g of oats", "1200 grams", "unknown"),
        ("The hat and bag weighed 1 kg and 250 g.", "1250 grams", "unknown"),
        ("The lengths were 1 m and 50 cm.", "150 cm", "unknown"),
        ("The bags weighed 2 kg and 500 g.", "2.5 kg", "unknown"),
        ("two minutes then twenty seconds", "140 seconds", "unknown"),
        ("two minutes and three minutes", "5 minutes", "unknown"),
        ("1 km and 500 m per hour", "1.5 km", "unknown"),
        ("2 km per hour and 300 m", "2.3 km", "unknown"),
        ("2 metres plus 4 seconds", "6 metres", "unknown"),
        ("about one kilo and 200 grams", "1200 g", "unknown"),
        ("1 1/2 hours", "90 minutes", "equivalent"),
        ("1½ litres", "150 cl", "equivalent"),
        ("1 and 1/2", "1.5", "equivalent"),
        ("one and a half", "1.5", "equivalent"),
        ("one-and-a-half hours", "90 minutes", "equivalent"),
        ("one and two thirds of an hour", "100 minutes", "equivalent"),
        ("one fifth of a kilo", "200 grams", "equivalent"),
        ("three tenths litre", "30 cl", "equivalent"),
        ("seven-tenths of a metre", "70 cm", "equivalent"),
        ("two thirds of a minute", "40 seconds", "equivalent"),
        ("one third of 30 minutes", "10 minutes", "equivalent"),
        ("60 percent of 1.5 kilograms", "900 grams", "equivalent"),
        ("60 percent of 1.5 kilograms", "600 grams", "conflict"),
        ("one third of 30 minutes per day", "10 minutes", "unknown"),
        ("three fifths", "60 per cent", "equivalent"),
        ("one tenth", "10%", "equivalent"),
        ("40 percent of a kilo", "400 g", "equivalent"),
        ("three fifths of the pupils", "60%", "equivalent"),
        ("one third", "33.33%", "conflict"),
        ("five tenths", "5 percent", "conflict"),
        ("one fifth of the pears", "20% of the apples", "unknown"),
        ("one kilo and 50%", "1.5 kg", "unknown"),
        ("5%0", "1/200", "unknown"),
        ("100%", "one", "unknown"),
        ("1 3/2 hours", "150 minutes", "unknown"),
        ("1 1/0 litres", "1 litre", "unknown"),
        ("The one she picked was one metre long.", "100 cm", "equivalent"),
        ("at once, he walked one kilometre", "2 km", "conflict"),
        ("once more he lifted one kilo", "1000 g", "equivalent"),
        ("one more cup", "two more cups", "conflict"),
        ("one of the boxes", "two of the boxes", "conflict"),
        ("one", "two", "conflict"),
        ("the one day she worked", "48 hours", "conflict"),
        ("once a week", "twice a week", "conflict"),
    ],
)
def test_exact_measures_and_proportions(reference, claim, result):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    assert quantities.compare_quantities(reference, claim) == result
    assert quantities.compare_quantities(claim, reference) == result


def test_structured_amounts_preserve_roles_and_exact_pint_powers():
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    result = quantities.inspect_quantities(
        "250 ml of brine per minute", "15 litres of brine every hour"
    )
    assert result.result == "equivalent"
    assert result.reason == "rate"
    top, base = result.expected
    assert top == quantities.Amount(Fraction(1, 4000), "measure", "meter^3", ("brine",))
    assert base == quantities.Amount(Fraction(60), "measure", "second", per=True)
    assert all(isinstance(a.value, Fraction) for a in result.expected + result.actual)


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("3 out of 8 seats", "six seats in every sixteen", "equivalent"),
        ("three flashes per minute", "one flash every twenty seconds", "equivalent"),
        ("900 grams", "one half kilo plus another 400 g", "equivalent"),
        ("2 kg", "one full kilo plus another thousand grams", "equivalent"),
        ("2 kg", "nearly one full kilo plus another thousand grams", "unknown"),
        ("1 kg and 500 g", "one and a half kilograms", "equivalent"),
        ("1 part oil to 3 parts raw sugar", "3 parts raw sugar to 1 part oil", "equivalent"),
        ("1 part oil to 3 parts raw sugar", "1 part oil to 3 parts raw flour", "unknown"),
        ("1 part oil to 3 parts raw sugar", "raw sugar was 75% and oil was 25%", "equivalent"),
        ("1 part oil to 3 parts raw sugar", "raw sugar was 25% and oil was 75%", "conflict"),
        ("three eighths", "3 in 8", "equivalent"),
        ("37.5% of the seats", "3 of every 8 seats", "equivalent"),
        ("37.5% of the seats", "3 out of 8 tickets", "unknown"),
        ("two fifths", "Four out of every ten sheets were recycled.", "equivalent"),
        ("three in eight", "30 percent", "conflict"),
        ("one in three", "33.33%", "conflict"),
        ("1 out of 0", "1 out of 0", "unknown"),
        ("5 out of 3", "5 out of 3", "unknown"),
        ("two out of every five", "about 40 percent", "unknown"),
        ("a third", "one in 3 hours", "unknown"),
        ("one in three", "one per three hours", "unknown"),
        ("2 wheels per cart", "three carts for every six wheels", "equivalent"),
        ("2 wheels per cart", "three wheels for every six carts", "conflict"),
        ("2 wheels per cart", "two wheels per wagon", "unknown"),
        ("2 wheels per cart", "two wheels per zero carts", "unknown"),
        ("six pages per hour", "two pages every twenty minutes", "equivalent"),
        ("six pages per hour", "two pages in twenty minutes", "unknown"),
        ("six pages per hour", "two pages every twenty seconds", "conflict"),
        ("3 g of salt per litre", "6 g of salt per two litres", "equivalent"),
        ("3 g of salt per litre", "6 g of clay per two litres", "unknown"),
        ("3 g of salt per litre", "6 ml of salt per two litres", "conflict"),
        ("2 metres of silk", "200 cm of wool", "unknown"),
        ("2 metres of silk", "200 cm of silk", "equivalent"),
        ("2 metres of silk", "about 200 cm of silk", "unknown"),
        ("2 kg of rice and 1 kg of oats", "1 kg of oats and 2000 g of rice", "equivalent"),
        ("2 kg of rice and 1 kg of oats", "2 kg of oats and 1000 g of rice", "conflict"),
        ("3 kg then 2 kg", "2 kg then 3 kg", "unknown"),
        ("3 kg then 2 kg", "3 kg then 2 kg.", "equivalent"),
        ("3 kg then 2 kg", "3 kg then 4 kg", "conflict"),
        ("about 3 kg then 2 kg", "about 3 kg then 2 kg", "unknown"),
        ("3 m high and 5 m wide", "3 m wide and 5 m high", "unknown"),
        ("A got 3 kg and B got 2 kg", "B got 3 kg and A got 2 kg", "unknown"),
        ("1 kg of clay and 3 kg of sand", "4 kg", "unknown"),
        ("two paper bags and six paper cups", "six paper cups and two paper bags", "equivalent"),
        ("two paper bags and six paper cups", "two paper cups and six paper bags", "conflict"),
        ("two paper bags and six paper cups", "two paper bags and six paper pots", "unknown"),
    ],
)
def test_quantity_roles_survive_rewording(left, right, expected):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    for a, b in ((left, right), (right, left)):
        result = quantities.inspect_quantities(a, b)
        assert result.result == expected
        assert quantities.compare_quantities(a, b) == result.result


@pytest.mark.parametrize("factor", [1, 3, 7, 12])
def test_scaling_a_share_must_scale_both_sides(factor):
    pytest.importorskip("pint")
    pytest.importorskip("number_parser")
    for a, b in ((1, 7), (4, 11), (7, 13)):
        ref = f"{a}/{b} of the parcels"
        scaled = f"{factor * a} parcels in every {factor * b}"
        changed = f"{factor * a} parcels in every {factor * b + 1}"
        assert quantities.compare_quantities(ref, scaled) == "equivalent"
        assert quantities.compare_quantities(ref, changed) == "conflict"
