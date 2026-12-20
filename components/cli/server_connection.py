"""List server-authorized project models using an experimental session transport."""

import argparse
import getpass
import json
import os
import re
import ssl
import sys
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

if __package__:
    from . import benchmark_answers
else:
    import benchmark_answers

LIMIT = 1024 * 1024


class ConnectionError(Exception):
    """``detail`` is the server's own short refusal reason, when it gave one."""

    def __init__(self, message, status=None, detail=None):
        super().__init__(message)
        self.status = status
        self.detail = detail


def refusal_reason(error):
    """The server's ``{"error": "..."}`` text from a refusal: short and plain, or None."""
    try:
        if error.headers.get_content_type() != "application/json":
            return None
        data = json.loads(error.read(4097))
        reason = data.get("error") if isinstance(data, dict) else None
    except (ValueError, UnicodeError, RecursionError, OSError, AttributeError):
        return None
    if (not isinstance(reason, str) or not 0 < len(reason) <= 200
            or any(ord(c) < 32 or ord(c) > 126 for c in reason)):
        return None
    return reason


# Spec 009 ST29 (D190, ADR 028), wording decided by the associate product owner.
EXPIRED = "Your Keeplane sign-in has expired, so nothing was sent."
EXPIRED_MORE = "Your Keeplane sign-in has expired, so nothing more was sent."
SIGN_IN_AGAIN = "Run `keeplane login` to sign in again."


class SignInExpired(ConnectionError):
    """A 401 from the server or the gateway: the sign-in has expired (ADR 028).

    ``more`` says that earlier steps of the same task already went out; ``result``
    keeps a coding turn's output from before the gateway refused it.
    """

    def __init__(self, *, more=False, result=None):
        self.more = more
        self.notice = EXPIRED_MORE if more else EXPIRED
        super().__init__(self.notice + " " + SIGN_IN_AGAIN, 401)
        self.result = result
        # A benchmark that asked is told this was Keeplane's own refusal, not the provider's.
        benchmark_answers.mark("sign_in")


class Unreachable(ConnectionError):
    """Nothing answered: Keeplane is down, restarting or out of reach."""


class KeeplaneUnavailable(ConnectionError):
    """Keeplane, or a proxy in front of it, answered 502, 503 or 504."""


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def origin(server):
    if not isinstance(server, str):
        raise ConnectionError("Use a server origin.")
    url = urlsplit(server)
    if (any(ord(c) < 33 or ord(c) > 126 for c in server)
            or url.scheme not in {"https", "http"} or not url.hostname
            or url.username is not None or url.password is not None or url.query or url.fragment
            or url.path not in {"", "/"}):
        raise ConnectionError("Use a server origin without a path, credentials or query parameters.")
    if url.scheme == "http" and url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ConnectionError("Use HTTPS for a server outside this machine.")
    host = "[" + url.hostname + "]" if ":" in url.hostname else url.hostname
    port = url.port
    suffix = "" if port is None or port == (443 if url.scheme == "https" else 80) else ":" + str(port)
    return url.scheme + "://" + host + suffix


# Set by `request` itself; a caller can't replace them.
RESERVED_HEADERS = frozenset({"authorization", "accept", "content-type", "host", "content-length"})


def request(server, path, credential, *, method="GET", expected=200, payload=None, query=None, headers=None, timeout=10):
    server = origin(server)
    if not isinstance(credential, str) or re.fullmatch(r"[A-Za-z0-9._~-]{1,4096}", credential) is None:
        raise ConnectionError("Supply an opaque Keeplane session credential.")
    if not path.startswith("/api/runtime/") or "?" in path or "#" in path:
        raise ConnectionError("Use a supported runtime route.")
    if query is not None and (not isinstance(query, dict) or any(
            not isinstance(name, str) or not isinstance(value, str)
            for name, value in query.items())):
        raise ConnectionError("Use supported runtime query fields.")
    target = path + ("?" + urlencode(query) if query else "")
    outgoing = Request(
        server.rstrip("/") + target, method=method,
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + credential, "Accept": "application/json"},
    )
    if payload is not None:
        outgoing.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        if name.lower() in RESERVED_HEADERS:
            raise ConnectionError("Use a supported request header.")
        outgoing.add_header(name, value)
    # No ambient proxy, cookies, browser password store or redirect can carry the credential elsewhere.
    opener = build_opener(ProxyHandler({}), NoRedirects())
    try:
        with opener.open(outgoing, timeout=timeout) as response:
            if response.status != expected or (expected != 204 and response.headers.get_content_type() != "application/json"):
                raise ConnectionError("The server returned an unexpected response.")
            body = response.read(LIMIT + 1)
    except HTTPError as error:
        try:
            if error.code == 401:
                raise SignInExpired() from None
            detail = refusal_reason(error) if error.code == 403 else None
        finally:
            error.close()
        messages = {400: "The server refused these request details.",
                    403: "The requested action is unavailable.", 503: "Keeplane is temporarily unavailable; retry later."}
        kind = KeeplaneUnavailable if error.code in (502, 503, 504) else ConnectionError
        raise kind(messages.get(error.code, "The server refused this action."), error.code,
                   detail) from None
    except URLError as error:
        if isinstance(error.reason, ssl.SSLError):
            # A certificate or TLS problem, not an outage.
            raise ConnectionError("Cannot reach Keeplane securely; check the server and certificate configuration.") from None
        raise Unreachable("Cannot reach Keeplane securely; check the server and certificate configuration.") from None
    except (ssl.SSLEOFError, ssl.SSLZeroReturnError, ssl.SSLSyscallError):
        # The TLS connection was cut after a valid handshake, while the answer
        # was read: Keeplane or a proxy stopped, not a certificate problem.
        raise Unreachable("Cannot reach Keeplane securely; check the server and certificate configuration.") from None
    except ssl.SSLError:
        # Any other TLS error, during or after the handshake, is a TLS problem.
        raise ConnectionError("Cannot reach Keeplane securely; check the server and certificate configuration.") from None
    except OSError:
        raise Unreachable("Cannot reach Keeplane securely; check the server and certificate configuration.") from None
    except ValueError:
        raise ConnectionError("Cannot reach Keeplane securely; check the server and certificate configuration.") from None
    if len(body) > LIMIT:
        raise ConnectionError("The server response exceeds the supported size.")
    return body


def logout(server, credential):
    """Revoke only the supplied current session; never downgrade to cookie auth."""
    request(server, "/api/runtime/session", credential, method="DELETE", expected=204)


def gateway_endpoint(value):
    """The CLI's gateway check: an origin followed by ``/v1``, returned normalized.

    It holds for ``--gateway`` and for the address the server gives at sign-in.
    """
    if not isinstance(value, str):
        raise ConnectionError("Use the operator's protected gateway URL ending in /v1.")
    try:
        url = urlsplit(value)
    except ValueError:
        raise ConnectionError("Use the operator's protected gateway URL ending in /v1.") from None
    if url.path.rstrip("/") != "/v1" or url.query or url.fragment:
        raise ConnectionError("Use the operator's protected gateway URL ending in /v1.")
    try:
        return origin(value[:len(value) - len(url.path)]) + "/v1"
    except ValueError:  # Such as a port out of range.
        raise ConnectionError("Use the operator's protected gateway URL ending in /v1.") from None


def session_data(server, credential):
    """The checked ``GET /api/runtime/session`` answer, ``gateway_url`` included."""
    try:
        data = json.loads(request(server, "/api/runtime/session", credential))
        # A server with task 009-02 also gives "gateway_url": a string or null.
        if (not isinstance(data, dict)
                or set(data) - {"gateway_url"} != {"id", "username", "role"}
                or data["id"] != str(uuid.UUID(data["id"]))
                or not isinstance(data["username"], str)
                or not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", data["username"])
                or data["role"] not in {"admin", "developer"}
                or not isinstance(data.get("gateway_url"), (str, type(None)))):
            raise ValueError
    except (ValueError, TypeError, AttributeError, RecursionError):
        raise ConnectionError("The server returned an invalid account.") from None
    return data


def account(server, credential):
    data = session_data(server, credential)
    return {"id": data["id"], "username": data["username"], "role": data["role"]}


def session(server, credential):
    """The signed-in account and the gateway address the server gives (009-02).

    The address passes the CLI's gateway check. It is ``None`` when the server
    doesn't know it, or is older than task 009-02 and sends no ``gateway_url``.
    """
    data = session_data(server, credential)
    gateway = data.get("gateway_url")
    if gateway is not None:
        try:
            gateway = gateway_endpoint(gateway)
        except ConnectionError:
            raise ConnectionError(
                "The server gave a gateway address the CLI can't use, so you aren't "
                "signed in. Ask your admin to check `KEEPLANE_GATEWAY_PUBLIC_URL`.") from None
    return {"id": data["id"], "username": data["username"], "role": data["role"]}, gateway


def models(server, project_id, credential):
    try:
        project_id = str(uuid.UUID(str(project_id)))
    except (ValueError, TypeError, AttributeError):
        raise ConnectionError("Use a valid project UUID.") from None
    body = request(server, "/api/runtime/projects/" + project_id + "/models", credential)
    try:
        data = json.loads(body)
        if not isinstance(data, dict) or set(data) != {"project_id", "models"}:
            raise ValueError
        if data["project_id"] != project_id or not isinstance(data["models"], list):
            raise ValueError
        ids = []
        for row in data["models"]:
            if not isinstance(row, dict) or set(row) != {"id"} or not isinstance(row["id"], str) or not 0 < len(row["id"]) <= 256:
                raise ValueError
            ids.append(row["id"])
        if len(set(ids)) != len(ids):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise ConnectionError("The server returned an invalid model catalog.") from None
    return {"project_id": project_id, "models": [{"id": value} for value in sorted(ids)]}


PROVIDER_KINDS = ("anthropic", "openai", "openai_compatible", "other")
# The second header asks for the model's context window; an older server ignores it.
PROVIDER_KIND_HEADER = {"Keeplane-Provider-Kind": "1", "Keeplane-Context-Window": "1"}


class CachingAnswer(tuple):
    """``(markers allowed, provider kind)`` with the model's ``window`` (tokens, or None)."""

    window = None

    def __new__(cls, allowed, kind, window=None):
        self = super().__new__(cls, (allowed, kind))
        self.window = window
        return self


def prompt_caching_answer(server, project_id, model_id, credential):
    """``(markers allowed, provider kind)`` for the turn's model (D108, ADR 034),
    with ``.window``, the model's context window in tokens or None when unknown.

    Markers are allowed only for an exact, current answer for this project and
    model that says so; the server says yes only for a model on the anthropic
    provider whose project class allows caching. The kind is one of
    ``PROVIDER_KINDS``. An older server has no such route, or leaves the kind
    out, and a changed or unclear answer is not trusted: the markers are off,
    the kind is ``other``, and the turn runs as it always did.
    """
    try:
        project_id = str(uuid.UUID(str(project_id)))
    except (ValueError, TypeError, AttributeError):
        raise ConnectionError("Use a valid project UUID.") from None
    body = request(server, "/api/runtime/projects/" + project_id + "/prompt-caching",
                   credential, query={"model_id": model_id},
                   headers=PROVIDER_KIND_HEADER)
    try:
        data = json.loads(body)
        base = {"project_id", "model_id", "prompt_caching"}
        extra = {"provider_kind", "context_window"}
        if not (isinstance(data, dict) and base <= set(data) <= base | extra
                and ("context_window" not in data or "provider_kind" in data)
                and data["project_id"] == project_id and data["model_id"] == model_id
                and data["prompt_caching"] in (True, False)
                and type(data["prompt_caching"]) is bool):
            return CachingAnswer(False, "other")
        kind = data.get("provider_kind", "other")
        if kind not in PROVIDER_KINDS:
            kind = "other"
        window = data.get("context_window")
        if type(window) is not int or window < 1:
            window = None  # unknown: the relay uses 128,000
        return CachingAnswer(data["prompt_caching"], kind, window)
    except (ValueError, UnicodeError, RecursionError, TypeError):
        return CachingAnswer(False, "other")


PRICE_FIELDS = ("input_per_million", "output_per_million")
# Sent by newer servers only; a cache kind with no rate is priced at the input rate.
CACHE_PRICE_FIELDS = ("cache_write_per_million", "cache_read_per_million")


def model_price(server, model_id, credential):
    """``{"model", "price", "provider_model"}`` for a model: its list rates in US
    dollars per million tokens (``price`` is None when it has none, or the server
    is older and has no such route) and the provider's own model name or None."""
    unknown = {"model": model_id, "price": None, "provider_model": None}
    try:
        body = request(server, "/api/runtime/model-price", credential,
                       query={"model_id": model_id})
    except ConnectionError as error:
        if error.status == 404:
            return unknown
        raise
    try:
        data = json.loads(body)
        price = data["price"]
        if price is not None:
            if not isinstance(price, dict) or not all(
                    isinstance(price.get(k), str)
                    and re.fullmatch(r"\d{1,6}(\.\d{1,6})?", price[k]) for k in PRICE_FIELDS):
                raise ValueError
            if not all(price.get(k) is None or (
                    isinstance(price[k], str) and re.fullmatch(r"\d{1,6}(\.\d{1,6})?", price[k]))
                    for k in CACHE_PRICE_FIELDS):
                raise ValueError
            price = {k: price[k] for k in PRICE_FIELDS + CACHE_PRICE_FIELDS
                     if price.get(k) is not None}
        name = data.get("provider_model")
        if data["model_id"] != model_id or not (name is None or (
                isinstance(name, str) and 0 < len(name) <= 256)):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError, RecursionError):
        raise ConnectionError("The server returned an invalid price.") from None
    return {"model": model_id, "price": price, "provider_model": name}


def prompt_caching(server, project_id, model_id, credential):
    """Whether the turn's model may get prompt-cache markers (D108); see above."""
    return prompt_caching_answer(server, project_id, model_id, credential)[0]


def caching_settings(server, project_id, credential):
    """The server's levels of a project's caching settings (ADR 034 section 7).

    ``{"ceilings": {...}, "organisation": {...} or None}``. An older server
    has no such route (404): then the data class sets no ceiling beyond today's
    prompt caching, and there is no organisation level. Any other answer the
    CLI can't use is an error, because ignoring a ceiling would widen.
    An older server can't say whether the project's data class allows stored
    answers, so they are not allowed (ADR 034 section 7: not allowed unless the
    class allows them); the other ceilings are today's.
    """
    try:
        project_id = str(uuid.UUID(str(project_id)))
    except (ValueError, TypeError, AttributeError):
        raise ConnectionError("Use a valid project UUID.") from None
    try:
        body = request(server, "/api/runtime/projects/" + project_id + "/caching-settings",
                       credential)
    except ConnectionError as error:
        if error.status == 404:
            return {"ceilings": {"stored_answers": False}, "organisation": None}
        raise
    try:
        data = json.loads(body)
        ceilings = data["ceilings"]
        if (not isinstance(data, dict)
                or set(data) != {"project_id", "ceilings", "organisation"}
                or data["project_id"] != project_id
                or not isinstance(ceilings, dict)
                or set(ceilings) - {"provider_caching", "stored_answers"}
                or any(type(value) is not bool for value in ceilings.values())
                or not (data["organisation"] is None or isinstance(data["organisation"], dict))):
            raise ValueError
    except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
        raise ConnectionError("The server returned invalid caching settings.") from None
    return {"ceilings": ceilings, "organisation": data["organisation"]}


def web_turn(server, project_id, credential):
    """The turn's ID when web access is on for the project (ADR 036), else None.

    The server records the turn (its project is checked then, and read from that
    record later); an older server has no such route (404), and web access is an extra,
    so an answer the CLI can't use is "off" too.
    """
    try:
        project_id = str(uuid.UUID(str(project_id)))
    except (ValueError, TypeError, AttributeError):
        return None
    try:
        body = request(server, "/api/runtime/web/turn", credential, method="POST",
                       payload={"project_id": project_id})
        data = json.loads(body)
        turn = data.get("turn_id") if isinstance(data, dict) else None
    except SignInExpired:
        raise
    except (ConnectionError, Unreachable, KeeplaneUnavailable, ValueError, TypeError,
            UnicodeError, RecursionError):
        return None
    if isinstance(data, dict) and data.get("on") is True and isinstance(turn, str) and re.fullmatch(r"[0-9a-f]{32}", turn):
        return turn
    return None


def model_choice(server, project_id, model_id, credential):
    """Ask which allowed model a task should use; the gateway still checks it."""
    try:
        project_id = str(uuid.UUID(str(project_id)))
    except (ValueError, TypeError, AttributeError):
        raise ConnectionError("Use a valid project UUID.") from None
    body = request(server, "/api/runtime/projects/" + project_id + "/model-choice",
                   credential, query={"model_id": model_id})

    def valid_id(value):
        return (isinstance(value, str) and 0 < len(value) <= 256
                and not any(ord(c) < 32 or ord(c) == 127 for c in value))

    try:
        data = json.loads(body)
        if (not isinstance(data, dict)
                or set(data) != {"project_id", "requested_model_id", "model_id", "reason"}
                or data["project_id"] != project_id or data["requested_model_id"] != model_id
                or data["reason"] not in {None, "missing", "refused", "outdated", "unavailable"}
                or (data["model_id"] is not None and not valid_id(data["model_id"]))
                or (data["reason"] is None and data["model_id"] != model_id)
                or (data["reason"] is not None and data["model_id"] == model_id)
                or (data["reason"] == "unavailable" and data["model_id"] is not None)):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError):
        raise ConnectionError("The server returned an invalid model choice.") from None
    return data


def model_alternatives(server, project_id, model_id, credential):
    """List other allowed models a developer may choose; nothing is switched."""
    try:
        project_id = str(uuid.UUID(str(project_id)))
    except (ValueError, TypeError, AttributeError):
        raise ConnectionError("Use a valid project UUID.") from None
    body = request(server, "/api/runtime/projects/" + project_id + "/model-alternatives",
                   credential, query={"model_id": model_id})
    try:
        data = json.loads(body)
        if (not isinstance(data, dict)
                or set(data) != {"project_id", "model_id", "alternatives"}
                or data["project_id"] != project_id or data["model_id"] != model_id
                or not isinstance(data["alternatives"], list)):
            raise ValueError
        ids = data["alternatives"]
        if (len(ids) > 32 or len(set(ids)) != len(ids) or model_id in ids
                or not all(isinstance(value, str) and 0 < len(value) <= 256
                           and not any(c.isspace() or ord(c) < 32 or ord(c) == 127
                                       for c in value)
                           for value in ids)):
            raise ValueError
    except (ValueError, UnicodeError, RecursionError, TypeError):
        raise ConnectionError("The server returned invalid model alternatives.") from None
    return ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("--project", required=True)
    args = parser.parse_args()
    credential = os.environ.pop("KEEPLANE_SESSION_CREDENTIAL", None)
    try:
        if credential is None:
            if not sys.stdin.isatty():
                raise ConnectionError("Set KEEPLANE_SESSION_CREDENTIAL for noninteractive use.")
            credential = getpass.getpass("Keeplane test session credential: ")
        result = models(args.server, args.project, credential)
    except ConnectionError as error:
        print(str(error), file=sys.stderr)
        return 1
    except ValueError:
        # URL parser errors may contain input; never print raw exception text.
        print("Model discovery failed. Check the server, session and project; no credential was saved.", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2).replace(credential, "[redacted]"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
