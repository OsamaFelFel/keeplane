"""Count the token usage in each gateway answer on its way to the coding runtime.

ADR 029: the CLI reports the token counts it sees in the gateway's answers.
The runtime doesn't print every model call (OpenCode 2.0.27 prints no step
events for a turn's last call, nor any for a subagent's), so `keeplane code`
puts this relay between the runtime and the gateway for one turn.

The relay listens on 127.0.0.1 only, on a port the system picks. It sends each
request on to the gateway as it came, with the runtime's own headers, and
nothing added but the turn's grant in place of the runtime's own one-turn
token (the runtime never holds the grant) and, when the server allowed it for
the project, the prompt-cache breakpoints of `with_breakpoints` (D108), for
a self-hosted OpenAI-compatible model only, the session header of ADR 034 and,
when asked to, old tool output replaced by a reference line (``result_trim``,
ADR 034; the trimmed text goes to the developer's tool-result cache, nowhere
else). It only
asks for an uncompressed answer, so it can read it. It passes each answer back
as it arrives, streamed or not, and reads the ``usage`` object from it. Apart
from the token counts it keeps nothing: no prompt, answer or header, except for
the one case below.

For a CI turn with stored answers on (ADR 034 section 6, ``answer_store``) it
also keeps each complete, successful answer in the CI job's folder and, for an
exact repeat of a request, replays it without calling a model.
"""

import hashlib
import hmac
import math
import http.client
import json
import re
import secrets
import socket
import socketserver
import ssl
import threading
import time
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

if __package__:
    from . import benchmark_answers, result_trim
else:
    import benchmark_answers
    import result_trim

# Headers that belong to one connection, not to the request or answer.
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-connection",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "expect",
        "host",
        "content-length",
        "accept-encoding",
    }
)
MAX_REQUEST = 64 * 1024 * 1024
# The one route besides the gateway's: calls of installed server apps, made with the
# turn's sign-in (see ``Relay.forward_server``).
SERVER_ROUTE = "/keeplane-server"
SERVER_PATH = "/api/ext/"
MAX_SERVER_ANSWER = 10 * 1024 * 1024
SERVER_METHODS = ("GET", "POST")
# Web access (ADR 036): two exact routes, for Keeplane's own tool server. The relay sends
# only the page address to the server, with the turn's own record named in a header.
WEB_OPEN = SERVER_ROUTE + "/web/open"
WEB_STATUS = SERVER_ROUTE + "/web/status"
WEB_SERVER_PATHS = {WEB_OPEN: ("POST", "/api/runtime/web/open"),
                    WEB_STATUS: ("GET", "/api/runtime/web/status")}
WEB_TURN_HEADER = "X-Keeplane-Turn"
WEB_DEADLINE = 20.0  # seconds: the server's own 10 second fetch and the checks around it
MAX_WEB_ANSWER = 512 * 1024
MAX_WEB_URL = 2048
SERVER_REFUSED_HEADER = "x-keeplane-action"
SERVER_DEADLINE = 5.0  # seconds for the whole call to the server
# A whole (not streamed) answer is read for its usage up to this size.
MAX_ANSWER = 16 * 1024 * 1024
# A streamed event line longer than this is passed on but not read.
MAX_LINE = 1024 * 1024
CHUNK = 64 * 1024
# A stored answer is kept up to this size.
MAX_STORED = 16 * 1024 * 1024
# ADR 034 section 3: the provider kinds the server can name. Anything else is "other".
PROVIDER_KINDS = ("anthropic", "openai", "openai_compatible", "other")
SESSION_HEADER = "x-keeplane-session"
# ``input_tokens`` is the sum of new input, cache write and cache read.
# ``requests_without_kinds`` stays in the CLI: answers whose cache kinds were
# not reported count all their input as new. ``requests_cache_unreported`` counts
# answers with usage but no cache field at all (ADR 034 section 3); their input
# is all new input too.
COUNTS = (
    "input_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "output_tokens",
    "requests",
    "requests_without_usage",
    "requests_without_kinds",
    "requests_cache_unreported",
    "requests_estimated",
)
# Added to a model's row by ``Relay.usage`` once an answer was replayed: the
# replays, and the usage those answers first cost (no new tokens are counted).
STORED_COUNTS = ("stored_answer_hits", "saved_input_tokens", "saved_output_tokens")
# Added to a model's row by ``Relay.usage`` once a request of the turn was trimmed.
TRIM_COUNTS = ("trimmed_chars", "trimmed_results")
GATEWAY_UNREACHABLE = (
    b'{"error":{"message":"Keeplane could not reach the gateway.",'
    b'"type":"keeplane_relay"}}'
)


NOT_THIS_TURN = (
    b'{"error":{"message":"This relay serves only this Keeplane turn.",'
    b'"type":"keeplane_relay"}}'
)


NOT_IN_PAIR = (
    b'{"error":{"message":"This turn accepts only the models of its pair.",'
    b'"type":"keeplane_relay"}}'
)


COST_CAPPED = (
    b'{"error":{"message":"This turn reached its cost cap; no further request is sent.",'
    b'"type":"keeplane_relay"}}'
)
PER_MILLION = Decimal(1_000_000)
RATE_KINDS = ("new", "write", "read", "output")
CAP_BLIND = "its cost could not be read"


class RelayError(ValueError):
    pass


def kinds(usage):
    """``(new, cache_write, cache_read, output, kinds_known)`` or None.

    ADR 031 section 6. In the gateway's OpenAI-shaped ``usage``,
    ``prompt_tokens`` is all input, cache kinds included. Read is
    ``prompt_tokens_details.cached_tokens``, or else the top-level
    ``cache_read_input_tokens``; write is ``prompt_tokens_details.cache_write_tokens``,
    or else ``cache_creation_input_tokens``; new is what is left. A missing
    cache field means none of that kind. Parts larger than the whole mean the
    kinds weren't reported: all of the input counts as new and ``kinds_known``
    is False. An Anthropic-shaped ``usage`` (no ``prompt_tokens``) gives
    ``input_tokens`` as new input beside the two top-level cache counts. The
    Responses API's ``input_tokens`` includes ``input_tokens_details.cached_tokens``
    (cache read), so new input is what is left. ``completion_tokens`` includes reasoning.
    """
    if not isinstance(usage, dict):
        return None

    def whole(source, *names):
        if not isinstance(source, dict):
            return None
        for name in names:
            value = source.get(name)
            if type(value) is int and value >= 0:
                return value
        return None

    used_out = whole(usage, "completion_tokens", "output_tokens")
    total = whole(usage, "prompt_tokens")
    if total is not None:
        details = usage.get("prompt_tokens_details")
        read = whole(details, "cached_tokens")
        if read is None:
            read = whole(usage, "cache_read_input_tokens")
        write = whole(details, "cache_write_tokens")
        if write is None:
            write = whole(usage, "cache_creation_input_tokens")
        read, write = read or 0, write or 0
        if read + write > total:
            return total, 0, 0, used_out or 0, False
        return total - read - write, write, read, used_out or 0, True
    used_in = whole(usage, "input_tokens")
    if used_in is None and used_out is None:
        return None
    if "prompt_tokens" in usage:
        # A prompt_tokens that isn't a count: nothing of the OpenAI shape is
        # trusted, and input_tokens counts as it always did.
        return used_in or 0, 0, 0, used_out or 0, True
    cached = whole(usage.get("input_tokens_details"), "cached_tokens")
    if cached is not None and used_in is not None:
        # Responses API: input_tokens includes the cached part.
        if cached > used_in:
            return used_in, 0, 0, used_out or 0, False
        return used_in - cached, 0, cached, used_out or 0, True
    write = whole(usage, "cache_creation_input_tokens") or 0
    read = whole(usage, "cache_read_input_tokens") or 0
    return used_in or 0, write, read, used_out or 0, True


# The most one request's charge may be, in dollars; more is read as no charge.
MAX_REQUEST_CHARGE = Decimal(1000)


def charge_of(usage):
    """The provider's own charge for one request, in US dollars, or None.

    ADR 035 section 9. OpenRouter's OpenAI-shaped ``usage`` carries ``cost``, a number
    of dollars. Only a finite, non-negative number counts (never a boolean or text),
    so a provider that sends nothing, or something else, leaves the charge unknown.
    """
    if not isinstance(usage, dict):
        return None
    value = usage.get("cost")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value < 0 or value > MAX_REQUEST_CHARGE:
        return None  # a figure no single request costs is not trusted
    try:
        return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    except InvalidOperation:
        return None


def tokens(usage):
    """(all input, output) from a ``usage`` object, or None; see ``kinds``."""
    found = kinds(usage)
    if found is None:
        return None
    return found[0] + found[1] + found[2], found[3]


def usage_of(event):
    """The ``usage`` object of an answer or stream event, or None."""
    if not isinstance(event, dict):
        return None
    if kinds(event.get("usage")) is not None:
        return event["usage"]
    if isinstance(event.get("response"), dict):  # Responses API stream
        if kinds(event["response"].get("usage")) is not None:
            return event["response"]["usage"]
    return None


def usage_in(event):
    found = usage_of(event)
    return None if found is None else kinds(found)


# Where an answer carries cache counts (ADR 034 section 3): ``anthropic`` answers
# have the cache read and write counts (the gateway shapes them like OpenAI's
# ``prompt_tokens_details``, and Anthropic's own spelling is read too);
# ``openai`` and ``openai_compatible`` answers have ``cached_tokens``; for
# ``other`` both are tried. Every spelling is read whatever the kind, so one
# provider changing its spelling still counts, and the kind decides only what
# the relay adds to a request.
CACHE_FIELDS = (
    ("prompt_tokens_details", "cached_tokens"),
    ("prompt_tokens_details", "cache_write_tokens"),
    ("input_tokens_details", "cached_tokens"),
    (None, "cache_read_input_tokens"),
    (None, "cache_creation_input_tokens"),
)


def cache_reported(usage):
    """True when the ``usage`` object carries a cache count.

    A count of 0 is a report; a missing field, or one that isn't a count (null),
    is not: that request's input is all counted as new input.
    """
    if not isinstance(usage, dict):
        return False
    for holder, name in CACHE_FIELDS:
        source = usage if holder is None else usage.get(holder)
        if isinstance(source, dict):
            value = source.get(name)
            if type(value) is int and value >= 0:
                return True
    return False


# The cost sources that read an answer (ADR 037 section 3.1): ``standard-usage`` gives the
# tokens and ``usage-cost-field`` the provider's charge and the field that asks for it.
# Only these two built-in sources are used in a turn, through the same loader as any
# source; no installed package is imported or consulted until a connection names its
# sources (step P1). They are resolved once per process, under a lock. The lookup is our
# own code, so an ``Exception`` from it (and nothing else) is caught: that answer is then
# left to the functions above, which are what the built-in sources call, and a turn is
# never stopped by the lookup.
_sources = []
_sources_lock = threading.Lock()
CHARGE_FIELDS = {"usage": {"include": True}}
# The only field a charge source may ask for today.
CHARGE_FIELD_NAMES = frozenset({"usage"})


def forget_sources():
    with _sources_lock:
        del _sources[:]


def cost_sources():
    """``(usage source, charge source)``, either None where the loader gave none."""
    with _sources_lock:
        if _sources:
            return _sources[0]
        found = (None, None)
        try:
            if __package__:
                from . import cost_sources as registry
            else:
                import cost_sources as registry
            shipped = {source.id: source for source in registry.shipped()}
            found = (shipped.get("standard-usage"), shipped.get("usage-cost-field"))
        except Exception:  # noqa: BLE001
            pass
        _sources.append(found)
        return found


def read_usage(event):
    """``(counts, reported, charge)`` of the usage in an answer or stream event, or None.

    ``counts`` is what ``kinds`` gives, ``reported`` what ``cache_reported`` gives and
    ``charge`` what ``charge_of`` gives, each through its cost source.
    """
    usage, charging = cost_sources()
    counts = reported = None
    try:
        if usage is None:
            raise LookupError
        tokens = usage.usage(event)
        if tokens is None:
            return None
        counts = (tokens.new_input, tokens.cache_write, tokens.cache_read,
                  tokens.output, tokens.kinds_known)
        reported = tokens.cache_reported
    except Exception:  # noqa: BLE001
        found = usage_of(event)
        if found is None:
            return None
        counts, reported = kinds(found), cache_reported(found)
    found = usage_of(event)
    charge = None
    try:
        if charging is None:
            raise LookupError
        charge = charging.charge(found, {})
    except Exception:  # noqa: BLE001
        charge = charge_of(found)
    return counts, reported, charge


def charge_request_fields():
    """The request fields that ask for the provider's charge, as a new mapping."""
    _, charging = cost_sources()
    try:
        if charging is None:
            raise LookupError
        fields = dict(charging.charge_fields())
        if set(fields) <= CHARGE_FIELD_NAMES:
            return json.loads(json.dumps(fields))
    except Exception:  # noqa: BLE001
        pass
    return json.loads(json.dumps(CHARGE_FIELDS))


class Reader:
    """Reads the usage of one answer from the bytes passed back to the runtime."""

    def __init__(self, streamed):
        self.streamed = streamed
        self.buffer = bytearray()
        self.skipping = False
        self.found = None
        # Whether the usage that counts carried a cache field (ADR 034).
        self.reported = False
        # The provider's own charge in the usage that counts, or None (ADR 035 section 9).
        self.charge = None

    def feed(self, data):
        if not self.streamed:
            if len(self.buffer) + len(data) > MAX_ANSWER:
                self.skipping = True
            if not self.skipping:
                self.buffer += data
            return
        self.buffer += data
        while True:
            end = self.buffer.find(b"\n")
            if end < 0:
                break
            line = bytes(self.buffer[:end])
            del self.buffer[: end + 1]
            if self.skipping:
                self.skipping = False  # the rest of an overlong line
                continue
            self.line(line)
        if len(self.buffer) > MAX_LINE:
            self.buffer.clear()
            self.skipping = True

    def line(self, line):
        line = line.strip()
        if not line.startswith(b"data:"):
            return
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        try:
            event = json.loads(payload)
        except (ValueError, RecursionError):
            return
        got = read_usage(event)
        if got is not None:
            # A provider that repeats usage in later chunks sends running
            # totals, so the last one counts.
            self.found, self.reported, self.charge = got

    def finish(self):
        if self.streamed:
            if not self.skipping and self.buffer:
                self.line(bytes(self.buffer))
        elif not self.skipping and self.buffer:
            try:
                got = read_usage(json.loads(bytes(self.buffer)))
            except (ValueError, RecursionError):
                got = None
            if got is not None:
                self.found, self.reported, self.charge = got
        self.buffer.clear()
        return self.found


class Call:
    """One call to the server, and whether its deadline has run out."""

    def __init__(self, deadline=None):
        self.lock = threading.Lock()
        self.expired = False
        self.connection = None
        self.deadline = SERVER_DEADLINE if deadline is None else deadline

    def cut(self):
        """End a call that ran out of time: closing the socket ends any read in progress."""
        with self.lock:
            self.expired = True
            connection = self.connection
        sock = getattr(connection, "sock", None)
        try:
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            if connection is not None:
                connection.close()
        except OSError:
            pass

    def over(self, started):
        with self.lock:
            return self.expired or time.monotonic() - started >= self.deadline


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "keeplane-relay"
    sys_version = ""

    def log_message(self, *args):
        pass  # Nothing about a request is written anywhere.

    def do_POST(self):
        self.relay.forward(self)

    do_GET = do_PUT = do_PATCH = do_DELETE = do_POST


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer looks up this host's name, a DNS query; only bind.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


# ADR 035 section 9: for an ``openai_compatible`` connection the relay asks the provider
# for its usage: ``stream_options.include_usage`` on a streamed request and
# ``usage.include`` on every one. A server that answers 400 naming one of them is sent
# the request once more without it, and the field is left out for that server (here the
# gateway address and model) for the rest of the process. A server that ignores them
# is fine.
USAGE_FIELDS = ("stream_options", "usage")
_refused = set()
_refused_lock = threading.Lock()


# Seconds from the first refused request that the runtime is given to list the tool
# server's tools (it lists them about 30 ms after the server starts, but its first
# request does not wait for that). The runtime asks again about 2 s after a 409.
TOOLS_GRACE = 20.0
TOOLS_NOT_OFFERED = b'{"error":"The knowledge tools were not offered to the model."}'
MAX_TOOL_NAMES = 512


def tool_names(body):
    """The names of the tools a chat request offers (any of the common shapes), as a set."""
    rows = body.get("tools") if isinstance(body, dict) else None
    names = set()
    for row in rows[:MAX_TOOL_NAMES] if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        inner = row.get("function")
        name = (inner if isinstance(inner, dict) else row).get("name")
        if isinstance(name, str) and 0 < len(name) <= 200:
            names.add(name)
    return names


def is_chat(path):
    return path.split("?")[0].rstrip("/").split("/")[-2:] == ["chat", "completions"]


def with_usage_request(body, key, fields=None):
    """``(body, added)``: the request with the usage fields asked for.

    ``added`` names what was added (``include_usage`` and ``usage``); a field the
    request already has is never changed, and one this server refused is not added.
    The charge fields come from the ``usage-cost-field`` source. Not a JSON object:
    the body as it was.
    """
    charge = {}
    if fields is None or any(name != "include_usage" for name in fields):
        charge = charge_request_fields()
    if fields is None:
        fields = ("include_usage", *charge)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError, TypeError):
        return body, ()
    if not isinstance(data, dict):
        return body, ()
    added = []
    with _refused_lock:
        refused = {name for (where, name) in _refused if where == key}
    if data.get("stream") is True and "include_usage" in fields and "include_usage" not in refused:
        options = data.get("stream_options")
        if options is None:
            data["stream_options"] = {"include_usage": True}
            added.append("include_usage")
        elif isinstance(options, dict) and "include_usage" not in options:
            options["include_usage"] = True
            added.append("include_usage")
    for name, value in charge.items():
        if name in fields and name not in data and name not in refused:
            data[name] = value
            added.append(name)
    if not added:
        return body, ()
    return dump_json(data), tuple(added)


def was_refused(key, name):
    """True when this server (address and model) refused the field ``name`` before."""
    with _refused_lock:
        return (key, name) in _refused


def remember(key, added):
    """Leave the added fields out of every later request to this server (address and model)."""
    with _refused_lock:
        _refused.update((key, name) for name in added)


MAX_REFUSAL = 64 * 1024


def without_fields(body, added):
    """The request body with the fields named in ``added`` taken out again."""
    try:
        data = json.loads(body)
        for name in added:
            if name != "include_usage":
                data.pop(name, None)
        if "include_usage" in added:
            options = data.get("stream_options")
            if isinstance(options, dict):
                options.pop("include_usage", None)
                if not options:
                    data.pop("stream_options")
    except (ValueError, RecursionError, TypeError, AttributeError):
        return body
    return dump_json(data)


def dump_json(data):
    try:
        return json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate in the text: keep it as an escape
        return json.dumps(data, separators=(",", ":")).encode("ascii")


class Held:
    """An answer read whole beforehand, given back as the answer object ``exchange`` reads."""

    chunked = False

    def __init__(self, answer, data):
        self.status, self.reason, self.data = answer.status, answer.reason, data
        self.headers = [(n, v) for n, v in answer.getheaders()
                        if n.lower() not in ("content-length", "transfer-encoding")]
        self.headers.append(("Content-Length", str(len(data))))

    def getheaders(self):
        return self.headers

    def getheader(self, name, default=None):
        for key, value in self.headers:
            if key.lower() == name.lower():
                return value
        return default

    def read1(self, size):
        data, self.data = self.data[:size], self.data[size:]
        return data


class Tally:
    """What the requests of one unit (a turn, a build) used, per model.

    ``counts`` has each model's row of ``COUNTS``; ``charges`` the provider's own
    charges (sum, requests that carried one); ``dearest`` the largest request so far.
    """

    def __init__(self, lock=None):
        self.lock = lock or threading.RLock()
        self.counts = {}
        self.charges = {}
        self.dearest = {}

    def record(self, model, found, reported=True, charge=None):
        """Count one request (see ``count``); return what it added: ``{name: amount}``.

        The amounts are the model's ``COUNTS`` that changed and, when the request
        carried a provider charge, ``provider_charge_usd`` (as text) and
        ``provider_charge_requests``. A request journal and a per-request report use it.
        """
        with self.lock:
            row = self.counts.get(model) or dict.fromkeys(COUNTS, 0)
            before = dict(row)
            charged = self.charges.get(model, [Decimal(0), 0])
            before_charge = (charged[0], charged[1])
            self.count(model, found, reported, charge)
            row = self.counts[model]
            added = {name: row[name] - before[name] for name in row}
            now = self.charges.get(model, [Decimal(0), 0])
            if now[1] != before_charge[1]:
                added["provider_charge_usd"] = format(now[0] - before_charge[0], "f")
                added["provider_charge_requests"] = now[1] - before_charge[1]
            return added

    def with_unanswered(self, models):
        """``rows()`` as if each model in ``models`` had one more request with no answer.

        Such a request was sent and never answered (it was cut off): it counts as one
        request with no usage, priced at the dearest request so far (ADR 035 section 9).
        This tally is not changed.
        """
        with self.lock:
            other = Tally()
            other.counts = {m: dict(r) for m, r in self.counts.items()}
            other.charges = {m: list(c) for m, c in self.charges.items()}
            other.dearest = dict(self.dearest)
        for model in models:
            other.count(model, None)
        return other.rows()

    def count(self, model, found, reported=True, charge=None):
        """Count one request. ``reported``: its answer carried a cache field.

        ``charge`` is the provider's own charge for it, when the answer had one. A
        request with no usage still counts as one of ADR 029's requests with no
        usage; its tokens are those of the dearest request of this turn and model so
        far (ADR 035 section 9), counted as estimated. With none yet, it adds no
        tokens, and the harness that prices the turn stops when it has no other figure.
        """
        with self.lock:
            row = self.counts.setdefault(model, dict.fromkeys(COUNTS, 0))
            row["requests"] += 1
            if found is None:
                row["requests_without_usage"] += 1
                found = self.dearest.get(model)
                if found is not None:
                    row["requests_estimated"] += 1
                    found = (*found[:4], True)
                    reported = True
                    charge = None
                    self.add_tokens(row, found, reported)
                return
            self.add_tokens(row, found, reported)
            size = found[0] + found[1] + found[2] + found[3]
            best = self.dearest.get(model)
            if best is None or size > best[0] + best[1] + best[2] + best[3]:
                self.dearest[model] = found
            if charge is not None:
                total = self.charges.setdefault(model, [Decimal(0), 0])
                total[0] += charge
                total[1] += 1

    @staticmethod
    def add_tokens(row, found, reported):
        new, write, read, out, known = found
        row["input_tokens"] += new + write + read
        row["cache_write_tokens"] += write
        row["cache_read_tokens"] += read
        row["output_tokens"] += out
        if not known:
            row["requests_without_kinds"] += 1
        if not reported:
            row["requests_cache_unreported"] += 1

    def rows(self):
        """Each model's row with its provider charge, when any request carried one."""
        with self.lock:
            rows = {model: dict(row) for model, row in self.counts.items()}
            for model, (total, seen) in self.charges.items():
                if model in rows and seen:
                    rows[model]["provider_charge_usd"] = format(total, "f")
                    rows[model]["provider_charge_requests"] = seen
            return rows


class Relay:
    """One turn's relay to ``gateway``; use it as a context manager.

    Only requests that carry the runtime's one-turn ``token`` as their bearer
    (the grant itself when no token is given) are sent on, with the grant in
    its place. Another local user or program can reach the port during the
    turn, but any other request is refused with 403: not sent on and not
    counted.

    ``url`` is the address for the runtime's provider. ``usage()`` gives the
    counts per model, keyed by the model each request named.
    """

    def __init__(
        self,
        gateway,
        timeout=300,
        *,
        grant,
        token=None,
        prompt_cache=False,
        provider_kind=None,
        turn_id=None,
        answers=None,
        trimming=None,
        context_window=None,
        server=None,
        ext_routes=True,
        web_turn=None,
        pair=None,
        journal=None,
        tool_prefix=None,
        require_tools=False,
        grace=None,
        clock=time.monotonic,
        max_usd=None,
        rates=None,
    ):
        if not isinstance(grant, str) or not grant:
            raise RelayError("The relay needs this turn's grant.")
        # A cost cap for the turn (US dollars), or None for none. ``rates`` is
        # ``{model: {"new", "write", "read", "output"}}`` in dollars per million tokens;
        # a model with no rates counts only by the provider's own charges.
        if max_usd is not None:
            if isinstance(max_usd, bool) or not isinstance(max_usd, (int, str, Decimal)):
                raise RelayError("The relay's cost cap must be a number of dollars.")
            try:
                max_usd = Decimal(str(max_usd))
            except InvalidOperation:
                raise RelayError("The relay's cost cap must be a number of dollars.") from None
            if not max_usd.is_finite() or max_usd <= 0:
                raise RelayError("The relay's cost cap must be more than zero.")
        self.max_usd = max_usd
        self.rates = {}
        for model, row in (rates or {}).items():
            try:
                self.rates[model] = {k: Decimal(str(row[k])) for k in RATE_KINDS}
            except (KeyError, TypeError, InvalidOperation):
                raise RelayError("The relay's rates need four prices per model.") from None
        # Set once the turn's recorded cost has reached the cap (see ``check_cap``).
        self.capped = threading.Event()
        # Why the turn was stopped: None for its cost reaching the cap, or a plain
        # reason when the turn's cost could not be counted (a cap must not go blind).
        self.cap_reason = None
        if token is not None and (not isinstance(token, str) or not token):
            raise RelayError("The relay's runtime token must be text.")
        # The runtime proves itself with `token` (the grant itself when none is
        # given) and the gateway receives the grant.
        self.authorization = ("Bearer " + (token or grant)).encode("utf-8")
        self.upstream_authorization = "Bearer " + grant
        # The provider kind the server named for the turn's model (ADR 034
        # section 3); anything unknown is "other". None (not given) keeps the
        # older rule: markers follow ``prompt_cache`` alone.
        if provider_kind is not None and provider_kind not in PROVIDER_KINDS:
            provider_kind = "other"
        self.provider_kind = provider_kind
        # Markers only for an anthropic model that the server allowed them for.
        self.prompt_cache = prompt_cache is True and provider_kind in (
            None,
            "anthropic",
        )
        # A self-hosted model server may route by session (ADR 034 section 9):
        # a header of 32 hex characters of the hashed turn, for that kind only.
        self.session = None
        if provider_kind == "openai_compatible":
            turn = turn_id if isinstance(turn_id, str) and turn_id else None
            turn = turn or secrets.token_hex(16)
            self.session = hashlib.sha256(turn.encode("utf-8")).hexdigest()[:32]
        # A ``model_pair.Turn`` for a turn with an advisor (ADR 035 section 5), or None:
        # the relay then accepts only the pair's two models, and the turn gives each
        # request its advice.
        self.pair = pair
        # The names of the tools, starting with ``tool_prefix``, that the first tooled
        # request forwarded to the model offered (a sorted list, names only; empty when the
        # grace ran out), or None before one was forwarded. See ``check_offer``.
        self.tool_prefix = tool_prefix if isinstance(tool_prefix, str) and tool_prefix else None
        self.require_tools = require_tools is True and self.tool_prefix is not None
        self.offered = None
        self.not_offered = False
        self.grace = TOOLS_GRACE if grace is None else grace
        self.clock = clock
        self.first_refusal = None
        self.refusals = 0  # requests refused until the tools came, for the report
        self.stop = threading.Event()  # set when required tools did not come in time
        # An ``answer_store.Store`` for a CI turn with stored answers on, or None.
        self.answers = answers
        self.stored = {}  # model -> STORED_COUNTS
        # A ``result_trim.Settings`` (ADR 034 section 4), or None for no trimming.
        self.trimming = trimming
        # Fixed for the turn (ADR 034 section 4): cache mode trims only near the
        # model's context window (tokens; unknown means 128,000), trim mode by rule.
        self.trim_mode = result_trim.mode_for(self.provider_kind, self.prompt_cache)
        self.window = (
            context_window
            if type(context_window) is int and context_window > 0
            else result_trim.DEFAULT_WINDOW
        )
        self.trims = {}  # model -> trimmed_chars, trimmed_results
        url = urlsplit(gateway)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise RelayError("The relay needs the gateway's HTTP(S) address.")
        self.scheme, self.host, self.port = url.scheme, url.hostname, url.port
        self.netloc = url.netloc
        self.prefix = url.path.rstrip("/")
        self.timeout = timeout
        # The Keeplane server's address, for the routes of installed server apps
        # (``/keeplane-server/api/ext/...``), or None for no such route.
        self.server_url = self.checked_server(server)
        # Whether the tool server's calls of installed server apps (``/api/ext/``) go on.
        self.ext_routes = ext_routes is True
        # The ID the server gave the turn when web access is on for it (ADR 036), or None.
        if web_turn is not None and not (
            isinstance(web_turn, str) and re.fullmatch(r"[0-9a-f]{32}", web_turn)
        ):
            raise RelayError("The relay's web turn must be the server's turn ID.")
        self.web_turn = web_turn
        self.lock = threading.Condition()
        # ADR 035 section 9: the counts, the provider's charges and the dearest request
        # so far (for a request with no usage) of this turn.
        self.tally = Tally(self.lock)
        self.counts = self.tally.counts
        # A ``usage_journal.Journal`` of this turn's requests, or None. Each request is
        # written when it is sent and when it is answered, so a turn that is killed
        # still leaves a record of what it sent. ``pending`` holds the requests sent
        # and not yet answered (number -> model); ``cut`` is set once the turn gave up
        # waiting for answers still on their way.
        self.journal = journal
        self.pending = {}
        self.cut = False
        self.active = set()
        self.upstreams = []  # (host, port) of every connection made, for checks
        # Requests the gateway never answered (009-15): `keeplane code` then
        # says the gateway can't be reached, not that the model is down.
        self.unreachable = 0
        # Numbers only: how the gateway's answers went by class, and the last status.
        self.answered = {"2xx": 0, "4xx": 0, "5xx": 0}
        self.last_status = None
        self.last_model = None
        handler = type("RelayHandler", (Handler,), {"relay": self})
        self.server = Server(("127.0.0.1", 0), handler)
        self.url = (
            "http://127.0.0.1:" + str(self.server.server_address[1]) + self.prefix
        )
        self.thread = None

    def __enter__(self):
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
        )
        self.thread.start()
        return self

    def __exit__(self, kind, *args):
        # A turn that was cancelled or failed: don't wait; its counts so far are
        # still read (task 013-22).
        self.close(wait=0 if kind else 5.0)
        # Whatever the exit, a benchmark that asked gets how the gateway answered.
        by_class, last = self.answer_classes()
        benchmark_answers.write(by_class, last, self.last_model)

    def close(self, wait=5.0):
        """Stop listening, then let answers still in flight finish counting."""
        if self.thread is not None:
            self.server.shutdown()
            self.thread.join(timeout=5)
            self.thread = None
        self.server.server_close()
        deadline = time.monotonic() + wait
        with self.lock:
            while self.active and time.monotonic() < deadline:
                self.lock.wait(deadline - time.monotonic())
            stuck = list(self.active)
        if stuck:
            with self.lock:
                self.cut = True
        for connection in stuck:  # The runtime is gone; unblock their reads.
            try:
                if connection.sock is not None:
                    connection.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        with self.lock:
            self.lock.wait_for(lambda: not self.active, timeout=1)

    def usage(self):
        with self.lock:
            rows = {model: dict(row) for model, row in self.counts.items()}
            # Only a turn that trimmed has the two trimming counts (ADR 034 section 4).
            for model, trimmed in self.trims.items():
                if model in rows:
                    rows[model].update(trimmed)
            for model, extra in self.stored.items():
                rows.setdefault(model, dict.fromkeys(COUNTS, 0)).update(extra)
            for model, row in self.tally.rows().items():
                if model in rows:
                    rows[model].update(
                        {k: v for k, v in row.items() if k.startswith("provider_charge")})
            if getattr(self, "pending", None):
                # Sent and never answered (the turn was cut off): each counts as one
                # request with no usage, priced at the dearest request of its model.
                for model, row in self.tally.with_unanswered(
                    list(self.pending.values())
                ).items():
                    rows.setdefault(model, {}).update(row)
            # The mode the turn ran in, only when trimming was allowed for it.
            if getattr(self, "trimming", None) is not None:
                advisor = getattr(getattr(self, "pair", None), "advisor", None)
                for model, row in rows.items():
                    if model != advisor:  # the advisor's requests are never trimmed
                        row["trim_mode"] = self.trim_mode
            return rows

    def check_offer(self, parsed):
        """Judge one request: True to forward it, False to refuse it (retryable).

        While the tool server may still be starting, the runtime's first tooled request can
        list only its own tools. Until a tooled request has been forwarded, one that lacks the
        knowledge tools is refused so the runtime asks again with them, for ``grace`` seconds
        from the first such refusal. After that it is forwarded (the turn is never blocked by
        a broken tool server) and recorded as offering none, or, when the tools are required,
        refused and the turn is stopped. Requests with no tools at all pass.
        """
        with self.lock:
            if self.offered is not None:
                return True
            names = tool_names(parsed)
            if not names:
                return True  # a request with no tools (a title, say) says nothing
            found = sorted(n for n in names if n.startswith(self.tool_prefix))
            if found:
                self.offered = found
                return True
            now = self.clock()
            if self.first_refusal is None:
                self.first_refusal = now
            if now - self.first_refusal < self.grace:
                self.refusals += 1
                return False
            self.not_offered = True
            if self.require_tools:
                self.stop.set()
                return False
            self.offered = []
            return True

    def record_trim(self, model, characters, results):
        with self.lock:
            row = self.trims.setdefault(model, dict.fromkeys(TRIM_COUNTS, 0))
            row["trimmed_chars"] += characters
            row["trimmed_results"] += results

    def record_stored(self, model, meta):
        """A replayed answer: no request, no new tokens; what it first cost is saved."""
        with self.lock:
            row = self.stored.setdefault(model, dict.fromkeys(STORED_COUNTS, 0))
            row["stored_answer_hits"] += 1
            row["saved_input_tokens"] += meta["input_tokens"]
            row["saved_output_tokens"] += meta["output_tokens"]

    def record(self, model, found, reported=True, charge=None, number=None):
        """Count one request; see ``Tally.record``.

        ``number`` is the request's number in the journal (from ``begin``); a request
        the journal has not seen yet (the advisor's) is written as sent and answered here.
        """
        if number is None:
            number = self.begin(model)
        blind = False
        if getattr(self, "max_usd", None) is not None:
            # With a cap, a request whose cost cannot be counted must not count as zero:
            # no usage and none to price it by, or no rates for its model and no charge.
            # A model whose rates are all zero is free: it can never reach a cap.
            rate = self.rates.get(model)
            free = rate is not None and not any(rate.values())
            blind = not free and (
                (found is None and (rate is None or self.tally.dearest.get(model) is None))
                or (found is not None and rate is None and charge is None)
            )
        self.tally.record(model, found, reported, charge)
        self.finish(number, True, found, reported, charge, 2)
        if blind:
            self.cap_reason = self.cap_reason or CAP_BLIND
            self.capped.set()
        self.check_cap()

    def cost_so_far(self):
        """What the turn has cost so far: the larger of the estimate (tokens by kind at
        ``rates``) and the provider's charges, a partial charge counting as a floor
        (the figure a spending limit uses, ADR 035 section 9)."""
        with self.lock:
            estimate = Decimal(0)
            for model, row in self.counts.items():
                rate = self.rates.get(model)
                if rate is None:
                    continue
                written, read = row["cache_write_tokens"], row["cache_read_tokens"]
                new = row["input_tokens"] - written - read
                estimate += (rate["new"] * new + rate["write"] * written
                             + rate["read"] * read
                             + rate["output"] * row["output_tokens"]) / PER_MILLION
            charged = sum((total for total, _ in self.tally.charges.values()), Decimal(0))
        return max(estimate, charged)

    def check_cap(self):
        """Stop the turn once its recorded cost has reached the cap.

        Called as each request is counted. The request that crosses the cap has
        already been answered and counted; any later one is refused.
        """
        if getattr(self, "max_usd", None) is not None and self.cost_so_far() >= self.max_usd:
            self.capped.set()

    def begin(self, model):
        """Write a request as sent; its number, or None with no journal or model."""
        if getattr(self, "journal", None) is None or model is None:
            return None
        number = self.journal.sent(model)
        with self.lock:
            self.pending[number] = model
        return number

    def finish(self, number, counted, found=None, reported=True, charge=None, status=0):
        """Write a request as answered. ``counted`` is false for a refusal or no answer."""
        if number is None:
            return
        self.journal.answered(number, counted, found, reported, charge, status)
        with self.lock:
            self.pending.pop(number, None)

    def connection(self):
        if self.scheme == "https":
            return http.client.HTTPSConnection(
                self.host,
                self.port,
                timeout=self.timeout,
                context=ssl.create_default_context(),
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)

    def post_gateway(self, path, payload, headers, timeout):
        """One whole POST to the gateway with this turn's grant: ``(status, body)``.

        For the requests Keeplane makes itself (the advisor's, ADR 035 section 5), never
        the runtime's. The answer is read up to ``MAX_ANSWER``; any problem with the
        connection raises ``OSError``.
        """
        if getattr(self, "capped", None) is not None and self.capped.is_set():
            # The turn's cost cap was reached: not even the advisor is asked.
            raise OSError("The turn reached its cost cap.")
        connection = self.connection()
        connection.timeout = min(self.timeout, timeout)
        with self.lock:
            self.active.add(connection)
        try:
            connection.putrequest(
                "POST", self.prefix + path, skip_host=True, skip_accept_encoding=True
            )
            connection.putheader("Host", self.netloc)
            connection.putheader("Authorization", self.upstream_authorization)
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Accept-Encoding", "identity")
            for name, value in headers.items():
                connection.putheader(name, value)
            connection.putheader("Content-Length", str(len(payload)))
            connection.endheaders(payload)
            answer = connection.getresponse()
            try:
                named = json.loads(payload).get("model")
            except (ValueError, AttributeError, RecursionError):
                named = None
            self.note_answer(answer.status, named)
            return answer.status, answer.read(MAX_ANSWER + 1)
        except http.client.HTTPException:
            raise OSError("The gateway's answer could not be read.") from None
        finally:
            connection.close()
            with self.lock:
                self.active.discard(connection)
                self.lock.notify_all()

    @staticmethod
    def checked_server(value):
        if value is None:
            return None
        try:
            url = urlsplit(value)
            url.port  # noqa: B018 (raises for a bad port)
        except (TypeError, ValueError):
            raise RelayError("The server address must be an HTTP(S) address.") from None
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise RelayError("The server address must be an HTTP(S) address.")
        return url

    def forward_server(self, client):
        """A call of an installed server app, made with the turn's sign-in.

        Only paths under ``/api/ext/`` go on, to the sign-in's own server. The
        sign-in's token is added here and never leaves this process otherwise.
        """
        path = client.path[len(SERVER_ROUTE):]
        if client.command not in SERVER_METHODS:
            client.send_error(405)
            return
        if any(name.lower() == SERVER_REFUSED_HEADER for name in client.headers.keys()):
            # The header that changes need on the admin routes: never from this route.
            client.send_error(403)
            return
        if (
            self.server_url is None
            or not self.ext_routes
            or not path.startswith(SERVER_PATH)
            or "?" in path
            or "#" in path
            or "//" in path
            or ".." in path
            or "%" in path
            or any(ord(c) < 33 or ord(c) > 126 for c in path)
        ):
            client.send_error(404)
            return
        try:
            body = request_body(client)
        except RelayError:
            client.send_error(413)
            client.close_connection = True
            return
        self.call_server(client, path, body)

    def call_server(self, client, path, body, headers=(), deadline=None,
                    limit=None, passed=("Content-Type", "Accept")):
        """One call to the signed-in server and its answer sent back to the tool server.

        ``path`` is the server's own path; ``headers`` are added to the call. The turn's
        sign-in is added here and never leaves this process otherwise.
        """
        deadline = SERVER_DEADLINE if deadline is None else deadline
        limit = MAX_SERVER_ANSWER if limit is None else limit
        url = self.server_url
        upstream = None
        started = time.monotonic()
        stopper = None
        call = Call(deadline)
        try:
            if url.scheme == "https":
                upstream = http.client.HTTPSConnection(
                    url.hostname, url.port, timeout=deadline,
                    context=ssl.create_default_context())
            else:
                upstream = http.client.HTTPConnection(
                    url.hostname, url.port, timeout=deadline)
            # One deadline for the whole call, not for each read: a slow answer that
            # drips bytes is cut off when it runs out.
            call.connection = upstream
            stopper = threading.Timer(deadline, call.cut)
            stopper.daemon = True
            stopper.start()
            # Connect first, with the time that is left, and never reopen a cut
            # connection: nothing is sent once the deadline has passed.
            upstream.timeout = max(deadline - (time.monotonic() - started), 0.01)
            upstream.connect()
            upstream.auto_open = 0
            if call.over(started):
                reply(client, 502, GATEWAY_UNREACHABLE)
                return
            upstream.putrequest(
                client.command, url.path.rstrip("/") + path,
                skip_host=True, skip_accept_encoding=True)
            upstream.putheader("Host", url.netloc)
            upstream.putheader("Authorization", self.upstream_authorization)
            for name in passed:
                if client.headers.get(name):
                    upstream.putheader(name, client.headers[name])
            for name, value in headers:
                upstream.putheader(name, value)
            upstream.putheader("Accept-Encoding", "identity")
            if body is not None:
                upstream.putheader("Content-Length", str(len(body)))
            upstream.endheaders(body)
            answer = upstream.getresponse()
            data = answer.read(limit + 1)
        except (OSError, http.client.HTTPException):
            reply(client, 502, GATEWAY_UNREACHABLE)
            return
        finally:
            if stopper is not None:
                stopper.cancel()
            if upstream is not None:
                upstream.close()
        if (
            len(data) > limit
            or 300 <= answer.status < 400
            or time.monotonic() - started > deadline
        ):
            reply(client, 502, GATEWAY_UNREACHABLE)
            return
        try:
            client.send_response_only(answer.status, answer.reason)
            client.send_header(
                "Content-Type", answer.getheader("Content-Type") or "application/json")
            client.send_header("Content-Length", str(len(data)))
            client.end_headers()
            client.wfile.write(data)
            client.wfile.flush()
        except OSError:
            client.close_connection = True

    def forward_web(self, client):
        """``/web/open`` and ``/web/status`` of the tool server (ADR 036 section 1).

        Only for a turn the server recorded as allowed to open pages (``web_turn``).
        For ``open`` the body must be one JSON object holding only ``url``; the server is
        sent just that, with the turn's ID, and takes the project from its own record.
        """
        method, server_path = WEB_SERVER_PATHS[client.path]
        if client.command != method:
            client.send_error(405)
            return
        if any(name.lower() == SERVER_REFUSED_HEADER for name in client.headers.keys()):
            client.send_error(403)
            return
        if self.server_url is None or self.web_turn is None:
            client.send_error(404)
            return
        try:
            body = request_body(client)
        except RelayError:
            client.send_error(413)
            client.close_connection = True
            return
        if method == "POST":
            try:
                given = json.loads(body or b"")
            except (ValueError, RecursionError):
                given = None
            url = given.get("url") if isinstance(given, dict) and set(given) == {"url"} else None
            if not isinstance(url, str) or not 0 < len(url) <= MAX_WEB_URL:
                client.send_error(400)
                return
            body = json.dumps({"url": url}).encode("utf-8")
        else:
            body = None
        headers = [(WEB_TURN_HEADER, self.web_turn)]
        if method == "POST":
            headers.append(("Content-Type", "application/json"))
        self.call_server(client, server_path, body, headers, WEB_DEADLINE, MAX_WEB_ANSWER, ())

    def ours(self, client):
        values = client.headers.get_all("Authorization") or []
        return len(values) == 1 and hmac.compare_digest(
            values[0].encode("utf-8", "replace"), self.authorization
        )

    def forward(self, client):
        if not self.ours(client):
            # Not this turn's runtime: never sent on, never counted.
            client.close_connection = True
            reply(client, 403, NOT_THIS_TURN)
            return
        if client.path.startswith(SERVER_ROUTE + SERVER_PATH):
            self.forward_server(client)
            return
        if client.path in WEB_SERVER_PATHS:
            self.forward_web(client)
            return
        path = client.path
        if not path.startswith("/") or not (
            path == self.prefix
            or path.startswith((self.prefix + "/", self.prefix + "?"))
        ):
            client.send_error(404)
            return
        try:
            body = request_body(client)
        except RelayError:
            client.send_error(413)
            client.close_connection = True
            return
        if client.command == "POST" and self.capped.is_set():
            # The turn's cost cap was reached: nothing more goes to the model.
            reply(client, 403, COST_CAPPED)
            return
        model = parsed = None
        if client.command == "POST" and body:
            try:
                parsed = json.loads(body)
                model = parsed.get("model")
            except (ValueError, RecursionError, AttributeError):
                model = parsed = None
        if not isinstance(model, str) or not 0 < len(model) <= 256:
            model = None
        if self.tool_prefix is not None and parsed is not None and is_chat(path) \
                and not self.check_offer(parsed):
            reply(client, 409, TOOLS_NOT_OFFERED)
            return
        if self.pair is not None and client.command == "POST":
            # ADR 035 section 5: the two models of the pair, and only those. The advice
            # (and the question to the advisor when the executor is stuck) is added
            # before trimming, so the index of the last trimmed result stays right.
            if not self.pair.accepts(model):
                reply(client, 403, NOT_IN_PAIR)
                return
            body = self.pair.before_forward(self, path, body, model)
        # Trimming and breakpoints are optimisations: whatever goes wrong in one,
        # the runtime's request goes on as it was.
        trimmed_to = None
        if self.trimming is not None and client.command == "POST":
            try:
                done = self.trimming.apply(
                    path, body, mode=self.trim_mode, window=self.window
                )
            except Exception:  # noqa: BLE001
                done = None
            if done is not None:
                body, trimmed_to = done.body, done.last
                if model is not None and done.results:
                    self.record_trim(model, done.characters, done.results)
        if self.prompt_cache and client.command == "POST":
            try:
                body = with_breakpoints(path, body, trimmed_to)
            except Exception:  # noqa: BLE001
                pass
        asked = ()
        # Which connections ask for the provider's charge is chosen here. Step P1 moves
        # the choice into the provider's description; until then it is every
        # openai_compatible connection.
        if (
            self.provider_kind == "openai_compatible"
            and client.command == "POST"
            and body
            and is_chat(path)
        ):
            try:
                body, asked = with_usage_request(body, (self.netloc, model))
            except Exception:  # noqa: BLE001
                asked = ()
        key = None
        if self.answers is not None and client.command == "POST" and body and model:
            # ADR 034 section 6: the request as it is sent to the gateway.
            key = self.answers.key_for(model, path, body)
            found = self.answers.get(key) if key else None
            if found is not None:
                self.replay(client, model, found)
                return
        upstream = self.connection()
        with self.lock:
            self.active.add(upstream)
            self.upstreams.append(
                (self.host, self.port or (443 if self.scheme == "https" else 80))
            )
        try:
            self.exchange(client, upstream, body, model, key, asked)
        finally:
            upstream.close()
            with self.lock:
                self.active.discard(upstream)
                self.lock.notify_all()

    def exchange(self, client, upstream, body, model, key=None, asked=()):
        number = self.begin(model) if client.command == "POST" else None
        try:
            upstream.putrequest(
                client.command, client.path, skip_host=True, skip_accept_encoding=True
            )
            upstream.putheader("Host", self.netloc)
            for name, value in client.headers.items():
                if name.lower() == "authorization":
                    value = self.upstream_authorization
                if name.lower() == SESSION_HEADER:
                    continue  # only Keeplane names the session
                if name.lower() not in HOP_BY_HOP:
                    upstream.putheader(name, value)
            if self.session is not None:
                upstream.putheader(SESSION_HEADER, self.session)
            upstream.putheader("Accept-Encoding", "identity")
            if body is not None:
                upstream.putheader("Content-Length", str(len(body)))
            upstream.endheaders(body)
            answer = upstream.getresponse()
            if asked and answer.status == 400:
                # ADR 035 section 9: any 400 to a request that carried fields we added
                # is tried once more without them; the server is remembered only if
                # that second request works.
                held = answer.read(MAX_REFUSAL + 1)
                if len(held) <= MAX_REFUSAL:
                    self.finish(number, False, status=answer.status // 100)
                    status = self.resend(client, without_fields(body, asked), model, key)
                    if status is not None and 200 <= status < 300:
                        remember((self.netloc, model), asked)
                    return status
                answer = Held(answer, held[:MAX_REFUSAL])
        except (OSError, http.client.HTTPException):
            with self.lock:
                self.unreachable += 1
                cut = getattr(self, "cut", False)
            if not cut:
                self.finish(number, False)
            # A request still waiting when the turn gave up stays sent and unanswered.
            reply(client, 502, GATEWAY_UNREACHABLE)
            return
        self.note_answer(answer.status, model)
        # A request that was sent counts when it was answered, or answered with a
        # gateway or provider error (5xx: the model may have run). A 4xx is a refusal.
        counted = model is not None and (200 <= answer.status < 300 or answer.status >= 500)
        streamed = (
            (answer.getheader("Content-Type") or "")
            .lower()
            .startswith("text/event-stream")
        )
        reader = Reader(streamed)
        # An answer to keep: whole 200 answers up to the store's size limit.
        keep = bytearray() if key and answer.status == 200 and counted else None
        finished = False
        try:
            client.send_response_only(answer.status, answer.reason)
            for name, value in answer.getheaders():
                if name.lower() not in HOP_BY_HOP:
                    client.send_header(name, value)
            empty = answer.status in (204, 304) or answer.status < 200
            length = answer.getheader("Content-Length")
            whole = length is not None and not answer.chunked and length.isdigit()
            if empty:
                client.send_header("Content-Length", "0")
            elif whole:
                client.send_header("Content-Length", length)
            else:
                client.send_header("Transfer-Encoding", "chunked")
            client.end_headers()
            while not empty:
                data = answer.read1(CHUNK)
                if not data:
                    break
                if counted:
                    reader.feed(data)
                if keep is not None:
                    keep += data
                    if len(keep) > MAX_STORED:
                        keep = None
                client.wfile.write(
                    data if whole else b"%x\r\n%s\r\n" % (len(data), data)
                )
                client.wfile.flush()
            if not empty and not whole:
                client.wfile.write(b"0\r\n\r\n")
                client.wfile.flush()
            finished = True
        except (OSError, http.client.HTTPException):
            client.close_connection = True
        finally:
            found = reader.finish() if counted else None
            if counted:
                self.record(model, found, reader.reported, reader.charge, number)
            else:
                self.finish(number, False, status=answer.status // 100)
            if finished and keep and found is not None and (whole or answer.chunked):
                # Only an answer that arrived complete (a length or the chunked
                # end, never one ended by the connection closing) and whose
                # usage was read is kept, byte for byte.
                self.answers.put(
                    key,
                    bytes(keep),
                    answer.getheader("Content-Type") or "application/json",
                    found[0] + found[1] + found[2],
                    found[3],
                )
        return answer.status

    def note_answer(self, status, model=None):
        """Keep the class of one final upstream answer, its status and its model (numbers only)."""
        name = {2: "2xx", 4: "4xx", 5: "5xx"}.get(status // 100)
        with self.lock:
            if name:
                self.answered[name] += 1
            self.last_status = status
            self.last_model = model if isinstance(model, str) else None

    def answer_classes(self):
        """``(counts by class, status of the last answer or None)`` of this turn."""
        with self.lock:
            return dict(self.answered), self.last_status

    def resend(self, client, body, model, key):
        """The request again, once, on a new connection, without the refused fields."""
        upstream = self.connection()
        with self.lock:
            self.active.add(upstream)
        try:
            return self.exchange(client, upstream, body, model, key, ())
        finally:
            upstream.close()
            with self.lock:
                self.active.discard(upstream)
                self.lock.notify_all()

    def replay(self, client, model, found):
        """Answer from the store: the same bytes and content type, no model called."""
        meta, data = found
        self.record_stored(model, meta)
        try:
            client.send_response_only(200, "OK")
            client.send_header("Content-Type", meta["content_type"])
            streamed = meta["content_type"].lower().startswith("text/event-stream")
            if streamed:
                client.send_header("Transfer-Encoding", "chunked")
            else:
                client.send_header("Content-Length", str(len(data)))
            client.end_headers()
            for start in range(0, len(data), CHUNK):
                piece = data[start : start + CHUNK]
                client.wfile.write(
                    b"%x\r\n%s\r\n" % (len(piece), piece) if streamed else piece
                )
            if streamed:
                client.wfile.write(b"0\r\n\r\n")
            client.wfile.flush()
        except OSError:
            client.close_connection = True


# D108: Anthropic allows four cache breakpoints; Keeplane uses three.
BREAKPOINTS = 3
BREAKPOINT = {"mode": "explicit"}


def with_stream_usage(path, body):
    """The chat-completions request with ``stream_options.include_usage`` set.

    Some OpenAI-compatible providers send token counts for a streamed answer
    only when asked. Only a streaming chat-completions request is changed, and
    only when ``include_usage`` is absent: a request that already names it (either
    way), is not streaming, or isn't a JSON chat-completions request is returned
    byte for byte. (``with_usage_request`` also asks for the provider's charge.)
    """
    if not body or not is_chat(path):
        return body
    return with_usage_request(body, None, fields=("include_usage",))[0]


def with_breakpoints(path, body, trimmed_to=None):
    """The chat-completions request with explicit prompt-cache breakpoints.

    Up to three, each on a message's last non-blank text part (text content
    becomes a one-part list; the gateway drops a blank part, so one is never
    marked): the last system message, the last message, and the last user or
    assistant message holding text before it. In a tool loop the last message
    is a tool result, so the third marker stays on the conversation's text and
    the cached prefix keeps growing. When trimming happened (``trimmed_to`` is
    the index in ``messages`` of the last trimmed tool result, ADR 034 section 4)
    the order is the last system message, that result, then the last message, so
    the trimmed start is cached once for each move of the trimmed region. The gateway turns them into the
    provider's cache markers. Every message with text content becomes a
    one-part list, marked or not, so that it looks the same in every step.
    Anything that isn't a JSON chat-completions request, one that already
    carries a breakpoint (spelled out or escaped), or a body with nothing to
    mark is returned byte for byte.
    """
    if not body or path.split("?")[0].rstrip("/").split("/")[-2:] != [
        "chat",
        "completions",
    ]:
        return body
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return body
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or "prompt_cache_breakpoint" in json.dumps(data):
        return body
    rows = [row for row in messages if isinstance(row, dict)]
    system = [row for row in rows if row.get("role") == "system"][-1:]
    if (
        type(trimmed_to) is int
        and 0 <= trimmed_to < len(messages)
        and isinstance(messages[trimmed_to], dict)
    ):
        wanted = [system, [messages[trimmed_to]], rows[-1:]]
    else:
        wanted = [
            system,
            rows[-1:],
            [
                row
                for row in rows[:-1]
                if row.get("role") in ("user", "assistant") and text(row)
            ][-1:],
        ]
    marked = []
    for group in wanted:
        for message in group:
            if (
                len(marked) < BREAKPOINTS
                and not any(message is other for other in marked)
                and mark(message)
            ):
                marked.append(message)
    if not marked:
        return body
    # A message's form must not depend on where the markers are this step (ADR
    # 034 section 2): the first user message is marked in one step and not the
    # next, and its text would otherwise change between a string and a part
    # list, changing the bytes of the start the provider has cached.
    for message in rows:
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            message["content"] = [{"type": "text", "text": content}]
    try:
        return json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate in the text: keep it as an escape
        return json.dumps(data, separators=(",", ":")).encode("ascii")


def text(message):
    """The message's last non-blank text part (or its text), or None."""
    content = message.get("content")
    if isinstance(content, str):
        return content if content.strip() else None
    if isinstance(content, list):
        for part in reversed(content):
            if (
                isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
                and part["text"].strip()
            ):
                return part
    return None


def mark(message):
    """Put a breakpoint on the message's last text part; say whether it did."""
    found = text(message)
    if found is None:
        return False
    if isinstance(found, str):
        message["content"] = [{"type": "text", "text": found}]
        found = message["content"][0]
    found["prompt_cache_breakpoint"] = dict(BREAKPOINT)
    return True


def request_body(client):
    """The request's body as bytes, or None when it has none."""
    if "chunked" in (client.headers.get("Transfer-Encoding") or "").lower():
        body = bytearray()
        while True:
            size = client.rfile.readline(1024).split(b";")[0].strip()
            try:
                size = int(size, 16)
            except ValueError:
                raise RelayError("Malformed chunked request.") from None
            if size == 0:
                while client.rfile.readline(1024) not in (b"\r\n", b"\n", b""):
                    pass
                return bytes(body)
            if len(body) + size > MAX_REQUEST:
                raise RelayError("Request too large.")
            body += client.rfile.read(size)
            client.rfile.readline(1024)
    length = client.headers.get("Content-Length")
    if length is None:
        return None
    if not length.isdigit() or int(length) > MAX_REQUEST:
        raise RelayError("Request too large.")
    return client.rfile.read(int(length))


def reply(client, status, payload):
    try:
        client.send_response_only(status)
        client.send_header("Content-Type", "application/json")
        client.send_header("Content-Length", str(len(payload)))
        client.end_headers()
        client.wfile.write(payload)
        client.wfile.flush()
    except OSError:
        client.close_connection = True
