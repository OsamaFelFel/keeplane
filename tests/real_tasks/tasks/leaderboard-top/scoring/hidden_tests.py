import pytest
from leaderboard import Leaderboard


def board():
    scores = Leaderboard()
    for player, points in (
        ("mia", 30),
        ("zed", 50),
        ("amy", 50),
        ("bob", 10),
        ("mia", 5),
    ):
        scores.record(player, points)
    return scores


def test_existing_methods_are_unchanged():
    scores = board()
    assert scores.score("mia") == 35
    assert scores.score("nobody") == 0


def test_top_orders_by_score_then_name():
    assert board().top(4) == [("amy", 50), ("zed", 50), ("mia", 35), ("bob", 10)]


def test_top_with_fewer_than_all_players():
    assert board().top(2) == [("amy", 50), ("zed", 50)]
    assert board().top(1) == [("amy", 50)]


def test_top_larger_than_the_player_count_returns_everyone():
    assert len(board().top(100)) == 4
    assert Leaderboard().top(3) == []


@pytest.mark.parametrize("n", [0, -1, -10])
def test_top_of_zero_or_less_is_empty(n):
    assert board().top(n) == []


@pytest.mark.parametrize("n", [2.0, "2", None, True])
def test_top_of_a_non_int_raises_type_error(n):
    with pytest.raises(TypeError):
        board().top(n)


def test_rank_uses_the_same_order_and_none_for_unknown_players():
    scores = board()
    assert [scores.rank(p) for p in ("amy", "zed", "mia", "bob")] == [1, 2, 3, 4]
    assert scores.rank("nobody") is None


def test_top_returns_a_new_list_each_time():
    scores = board()
    first = scores.top(2)
    first.clear()
    assert scores.top(2) == [("amy", 50), ("zed", 50)]
