"""The ``standard-usage`` cost source: question 0, the tokens of one answer.

A thin wrapper over the one reader of every known usage shape in ``usage_relay``
(ADR 037 section 3.1). It adds no logic: the same ``usage_of``, ``kinds`` and
``cache_reported`` functions answer, and the relay still calls them directly.
"""

if __package__:
    from . import cost_source, usage_relay
else:
    import cost_source
    import usage_relay


class StandardUsage(cost_source.Source):
    id = "standard-usage"
    answers = frozenset({cost_source.USAGE})

    def usage(self, answer):
        """The tokens of an answer or stream event (or of a bare ``usage`` object), or None."""
        found = usage_relay.usage_of(answer)
        if found is None:
            found = answer  # a bare usage object, which ``kinds`` reads on its own
        counts = usage_relay.kinds(found)
        if counts is None:
            return None
        new, write, read, output, known = counts
        return cost_source.Tokens(
            new, write, read, output, known, usage_relay.cache_reported(found)
        )
