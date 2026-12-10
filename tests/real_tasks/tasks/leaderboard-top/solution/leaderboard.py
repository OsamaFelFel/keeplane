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

    def _ordered(self):
        return sorted(self._scores.items(), key=lambda pair: (-pair[1], pair[0]))

    def top(self, n):
        """The best ``n`` players as ``(player, score)``, best first."""
        if not isinstance(n, int) or isinstance(n, bool):
            raise TypeError("n must be an int")
        if n <= 0:
            return []
        return self._ordered()[:n]

    def rank(self, player):
        """The player's 1-based place, or None for an unknown player."""
        for place, (name, _) in enumerate(self._ordered(), start=1):
            if name == player:
                return place
        return None
