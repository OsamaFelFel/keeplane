"""A small score keeper."""


class Leaderboard:
    """Points by player name."""

    def __init__(self):
        self._scores = {}

    def record(self, player, points):
        """Add ``points`` to ``player``'s total."""
        self._scores[player] = self._scores.get(player, 0) + points

    def score(self, player):
        """The player's total; 0 for a player with no points yet."""
        return self._scores.get(player, 0)
