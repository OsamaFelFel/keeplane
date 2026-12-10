import pytest
from roman import to_roman


def test_documented_examples():
    assert to_roman(1) == "I"
    assert to_roman(4) == "IV"
    assert to_roman(9) == "IX"
    assert to_roman(14) == "XIV"
    assert to_roman(40) == "XL"
    assert to_roman(1994) == "MCMXCIV"
    assert to_roman(3999) == "MMMCMXCIX"


def test_other_known_values():
    known = {
        2: "II",
        3: "III",
        6: "VI",
        8: "VIII",
        19: "XIX",
        49: "XLIX",
        90: "XC",
        400: "CD",
        444: "CDXLIV",
        900: "CM",
        1000: "M",
        2024: "MMXXIV",
        3888: "MMMDCCCLXXXVIII",
    }
    for number, text in known.items():
        assert to_roman(number) == text


def test_every_value_round_trips():
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}

    def back(text):
        total = 0
        for index, symbol in enumerate(text):
            value = values[symbol]
            later = values[text[index + 1]] if index + 1 < len(text) else 0
            total += -value if value < later else value
        return total

    for number in range(1, 4000):
        text = to_roman(number)
        assert back(text) == number
        assert "IIII" not in text and "XXXX" not in text and "CCCC" not in text


@pytest.mark.parametrize("number", [0, -1, -2024, 4000, 10**6])
def test_out_of_range_numbers_raise_value_error(number):
    with pytest.raises(ValueError):
        to_roman(number)


@pytest.mark.parametrize("value", [4.0, 3.5, "4", None, True, False, [4]])
def test_values_that_are_not_ints_raise_value_error(value):
    with pytest.raises(ValueError):
        to_roman(value)
