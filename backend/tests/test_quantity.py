"""수량 비교: 부호·지수·단위 대소문자·분모가 다르면 다른 값이다."""
import pytest

from app import embedding, search
from app.quantity import folded, contains, identity, negative, quantities


@pytest.mark.parametrize("left, right", [
    ("1 MPa", "1 mPa"), ("5 MW", "5 mW"), ("-70 ℃", "70 ℃"), ("−70 ℃", "70 ℃"), ("10³ CFU", "103 CFU"), ("10⁻³ M", "10³ M"),
    ("2 mg/mL", "2 mg/L"), ("2 mg/kg", "2 mg"), ("1.5 L", "15 L"), ("5 m", "5 m²")])
def test_different_quantities_keep_different_names(left, right):
    assert [whole for _, whole, _ in quantities(left)] != [whole for _, whole, _ in quantities(right)]
    assert search.text_key("기준 " + left) != search.text_key("기준 " + right)


@pytest.mark.parametrize("left, right", [
    ("-70 ℃", "−70°C"), ("15.0 ml", "15.0 mL"), ("10 μL", "10 µL"), ("1,000 mg", "1000 mg"), ("80 RPM", "80 rpm"), ("5 HZ", "5 Hz")])
def test_the_same_quantity_written_differently_has_one_name(left, right):
    assert [whole for _, whole, _ in quantities(left)] == [whole for _, whole, _ in quantities(right)] != [""]


def test_a_joining_dash_is_not_a_sign():
    assert not any(negative(text, text.index("8")) for text in ("2-8 ℃", "A-8", "(1)-8"))
    assert negative("-8", 1) and negative("보관 -8 ℃", 4) and negative("(-8)", 2)


def test_units_without_numbers_are_told_apart_in_headers():
    assert identity("압력 (MPa)") != identity("압력 (mPa)")


@pytest.mark.parametrize("phrase, text, found", [
    ("70 ℃", "보관 -70 ℃", False), ("-70 ℃", "보관 | -70 | ℃", True), ("70 ℃", "보관 70 ℃ 이하", True), ("5 MPa", "5 mPa", False),
    ("5 mpa", "압력 5 MPa", True), ("15.0", "115.0", False), ("15.0", "15.05", False), ("SOP-104", "문서 sop-104 개정", True)])
def test_expected_phrases_are_found_only_with_the_same_value(phrase, text, found):
    assert contains(phrase, folded(text)) is found
    assert embedding.phrase_in(phrase, embedding.fold_text(text)) is found
