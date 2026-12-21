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
        """The tokens of an answer or a stream event, read as the relay's ``Reader`` reads it.

        Only the envelope counts: ``usage`` or ``response.usage``. A bare usage object is
        not an answer, so it gives None here as it does for the relay.
        """
        found = usage_relay.usage_of(answer)
        if found is None:
            return None
        new, write, read, output, known = usage_relay.kinds(found)
        return cost_source.Tokens(
            new, write, read, output, known, usage_relay.cache_reported(found)
        )
