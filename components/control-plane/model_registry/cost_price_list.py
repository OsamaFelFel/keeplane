"""The ``price-list`` cost source: question 4, a price list as an estimate.

A thin wrapper over what ``usage.costs`` reads today (ADR 037 section 3.1): the rates
registered for a model on a connection first, then the shipped list's row for a cloud
model's provider and name. It calls ``usage.costs.pricing``, so the rule is the old
one and is not written twice; the estimate itself still runs in ``usage.costs``.
"""

from common import cost_source

LIST_SOURCE = "price list"
REGISTERED_SOURCE = "registered on the connection"


class PriceList(cost_source.Source):
    id = "price-list"
    answers = frozenset({cost_source.RATES})

    def rates(self, connection, model, on):
        """The model's rates, or None when it has none (a local or an unlisted model).

        ``on`` is not used: the shipped list has one date, which is the answer's date.
        """
        from usage import costs  # not at import: it needs the server's models

        if connection is None:
            connection = cost_source.Connection()
        if not isinstance(connection, cost_source.Connection) or not isinstance(
            model, str
        ):
            return None  # not a question this source can read
        own = connection.registered
        origin = {
            "origin": connection.origin,
            "provider": connection.provider,
            "provider_model": model,
        }
        if own is not None:
            origin.update(
                rate_input=own.input,
                rate_output=own.output,
                rate_cache_write=own.cache_write,
                rate_cache_read=own.cache_read,
            )
        listed = costs.price_list()
        _, price = costs.pricing(origin, listed)
        if price is None:
            return None
        if costs.own_price(origin) is not None:
            source, when = own.source, own.date
        else:
            source, when = LIST_SOURCE, listed.date
        return cost_source.Rates(
            price.input_per_million,
            price.output_per_million,
            price.cache_write_per_million,
            price.cache_read_per_million,
            source,
            when,
        )
