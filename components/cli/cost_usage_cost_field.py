"""The ``usage-cost-field`` cost source: question 1, the provider's charge for one request.

A thin wrapper over what the relay reads today (ADR 037 section 3.1): ``charge_of`` reads
the ``cost`` a provider puts in its ``usage`` object, and the request field that asks for
it is ``usage: {"include": true}``. It adds no logic. Which connections ask for the charge
is decided by the caller, not here, and a server that answers 400 to the field is still
sent the request again without it by the relay.
"""

if __package__:
    from . import cost_source, usage_relay
else:
    import cost_source
    import usage_relay


class UsageCostField(cost_source.Source):
    id = "usage-cost-field"
    answers = frozenset({cost_source.CHARGE})

    def charge_fields(self):
        """The request fields that ask the provider for its charge (a new mapping each time)."""
        return {"usage": {"include": True}}

    def charge(self, usage, headers):
        """The provider's own charge in a ``usage`` object, in US dollars, or None.

        Only a finite, non-negative number of at most 1000 dollars counts; the headers
        are not read.
        """
        return usage_relay.charge_of(usage)
