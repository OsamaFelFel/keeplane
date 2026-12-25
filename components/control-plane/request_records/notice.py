"""The one sentence the admin's "Gateway connection" view shows.

It is built in the plain server from its own settings and the link's state.
"""

from . import tls
from .gate import credential, static_refusal, turned_on

SENTENCES = {
    "not_encrypted": (
        "Request records are off: the connection from the gateway to Keeplane is "
        "not encrypted."
    ),
    "port_open": "Request records are off: port 3000 is still open to the gateway.",
    "not_available": "Request records are off: they are not available on this install.",
    "no_credential": "Request records are off: no record credential is set up.",
    "no_reader": (
        "Request records are off: the reader for the gateway's records did not load."
    ),
    "not_checked": "Request records are off: the connection could not be checked.",
}


def sentence(environ, link):
    """Why records are off, or None. ``link`` is ``gateway_link``'s report."""
    if not turned_on(environ) or not link.get("applies") or "encrypted" not in link:
        return None
    if link.get("state") == "reading":
        return None
    refused = static_refusal(environ)
    if refused is None and link["encrypted"] is False:
        refused = "not_encrypted"
    if refused is None and link.get("plain_port") == "open":
        refused = "port_open"
    if refused is None and credential(environ) is None:
        refused = "no_credential"
    if refused is None and tls.READER_FAILED.exists():
        refused = "no_reader"
    if refused is None and link.get("plain_port") != "closed":
        refused = "not_checked"
    return None if refused is None else SENTENCES[refused]
