import pytest
from chunks import chunk


def test_uneven_split_keeps_the_short_last_chunk():
    assert chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]


def test_exact_multiple_keeps_every_chunk():
    assert chunk([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]


def test_size_larger_than_the_sequence_gives_one_chunk():
    assert chunk([1, 2, 3], 10) == [[1, 2, 3]]


def test_size_equal_to_the_length_gives_one_chunk():
    assert chunk([1, 2, 3], 3) == [[1, 2, 3]]


def test_empty_sequence_gives_no_chunks():
    assert chunk([], 3) == []


def test_tuples_work_and_the_input_is_unchanged():
    data = (1, 2, 3, 4, 5, 6, 7)
    assert chunk(data, 3) == [[1, 2, 3], [4, 5, 6], [7]]
    assert data == (1, 2, 3, 4, 5, 6, 7)


@pytest.mark.parametrize("size", [0, -1, -5])
def test_a_size_below_one_still_raises_value_error(size):
    with pytest.raises(ValueError):
        chunk([1, 2, 3], size)
