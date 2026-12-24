"""Which gateway product is configured, and its ``Gateway``.

``GATEWAY_PRODUCT`` names it. ``agentgateway`` is the default and the only
value. A product's package is imported only when it is asked for, so this
module is safe to load from Django's settings.
"""

import importlib
import os

DEFAULT_PRODUCT = "agentgateway"


def _agentgateway():
    from .agentgateway import preflight, strategy

    return strategy, preflight


PRODUCTS = {DEFAULT_PRODUCT: _agentgateway}


def gateway_product(value):
    """The product ``value`` names, or RuntimeError with a plain sentence."""
    if value is None or value == "":
        return DEFAULT_PRODUCT
    if value not in PRODUCTS:
        raise RuntimeError(
            "GATEWAY_PRODUCT must be agentgateway or left unset: "
            "Keeplane supports no other gateway"
        )
    return value


def _selected(environ=None):
    environ = os.environ if environ is None else environ
    return PRODUCTS[gateway_product(environ.get("GATEWAY_PRODUCT"))]()


def configured_gateway(environ=None):
    """The gateway the server's environment names."""
    strategy, _ = _selected(environ)
    return strategy.configured(environ)


def record_reader(environ=None):
    """The reader of the configured gateway's export of request records.

    Imported only here and only when asked for: it needs packages that nothing
    else uses (see ``request_records``).
    """
    environ = os.environ if environ is None else environ
    name = gateway_product(environ.get("GATEWAY_PRODUCT"))
    return importlib.import_module(f"{__package__}.{name}.record_reader").read


def as_gateway(value):
    """``value`` as a ``Gateway``: itself, or the features over a connection.

    Callers that are handed a connection (an adapter, or a test's stand-in)
    use this to call the facade.
    """
    from .interface import Gateway

    if isinstance(value, Gateway):
        return value
    strategy, _ = _selected()
    return strategy.over(value)


def preflight_main():
    """Run the configured product's compatibility check; return the exit code."""
    _, preflight = _selected()
    return preflight.main()
