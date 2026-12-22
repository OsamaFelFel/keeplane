"""The outbound point: where the server opens connections to outside addresses.

Only this package opens a connection to an outside address or to an approved web
destination (ADR 038, decision 6). Calls to the gateway and the database stay with
the code that owns them.

The interface. A caller asks for one of these kinds of call, never for a socket:

- check a developer's own provider key: ``provider_key_http.py``, a worker process
- check that a provider answers, with no key: ``provider_probe_http.py``, a worker
- read one key's own usage: ``key_usage_http.py``, a worker process
- open a page on an approved web destination: ``fetch``
- ask a listed local runner: ``runners``
- check the health of a demo service of the Docker preview: ``preview``

A worker is one file that uses the standard library only, because it runs with
``python -I``. The caller starts it, sends it the request on stdin and ends it.
Every guard of a call (who may be called, time and size limits, TLS, redirects and
proxies) stays with that call.

How a call gets out is one setting, ``KEEPLANE_OUTBOUND``, with one way for each
value. ``direct``, the default and the only one built, connects from the server
itself. Two more ways are named for later and are not built: through the gateway's
outbound proxy, and through another forward proxy. Any other value stops the server
when it starts.
"""

SETTING = "KEEPLANE_OUTBOUND"


class Direct:
    """Each call connects from the server itself, as the modules above do."""

    name = "direct"


WAYS = {Direct.name: Direct}


def way(environment):
    """The way out that ``environment`` asks for; raises ``ValueError`` when not built."""
    strategy = WAYS.get(environment.get(SETTING, Direct.name))
    if strategy is None:
        raise ValueError(
            f"{SETTING} must be direct: Keeplane has no other way out yet."
        )
    return strategy()
