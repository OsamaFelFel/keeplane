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

Where the guards are. The limits on time and size, TLS, redirect and proxy
handling of a connection are in this package, with these parts in the caller: it
passes the time limit to ``runners`` and ``preview``, and it ends a worker that runs
too long. The CALLER also decides which address may be called:

- ``integrations/runners.py``: only a runner on the allowed list
- ``model_registry/registration.py``: the two fixed addresses of the preview
- ``web_access/service.py``: it calls ``fetch.lookup`` and ``fetch.refusal`` to
  refuse an internal address before it calls ``fetch.get``
- ``model_registry/key_validation.py`` and ``provider_probe.py``: the rules for a
  provider's address
- ``model_registry/cost_key_usage.py``: the address of a connection's usage reading

``runners.read_json(url)``, ``runners.post_json(url)`` and ``preview.healthy(url)``
open any URL they are given.

``KEEPLANE_OUTBOUND`` names the way a call is to get out. ``direct``, the default
and the only one built, connects from the server itself. Two more ways are named
for later and are not built: through the gateway's outbound proxy, and through
another forward proxy. Any other value stops the server when it starts.

The setting is only checked at start: no call reads it yet. A second way must not
be added to ``WAYS`` until every call in this package uses the chosen way. That
step changes:

- the three workers. They run as single files under ``python -I`` and cannot import
  this package, so their three callers (``key_validation.py``, ``provider_probe.py``
  and ``cost_key_usage.py``) must pass the chosen way in the stdin request
- ``fetch.py`` (``open_socket``)
- ``runners.py``
- ``preview.py``
"""

SETTING = "KEEPLANE_OUTBOUND"


class Direct:
    """Each call connects from the server itself, as the modules above do.

    The setting is only checked at start: no call reads it yet. A second way must
    not be added to ``WAYS`` until every call in this package uses the chosen way.
    """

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
