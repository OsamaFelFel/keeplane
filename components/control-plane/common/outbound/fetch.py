"""One read-only page fetch from a checked address (ADR 036 section 2).

The host is resolved once. Every address it resolves to is checked, and the
connection is made to the address that was checked, with the host name for TLS and the
``Host`` header, so the name cannot be resolved again to somewhere else. The fetcher
sends a plain ``GET`` with no body, cookies or credentials, connects directly (the
proxy settings in the environment are not read), never follows a redirect, and
stops at 10 seconds in all and 2 MB of body.
"""

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
from html.parser import HTMLParser

from web_access.addresses import Refused

TIMEOUT = 10  # seconds for the whole request, connect and read
MAX_BODY = 2 * 1024 * 1024
CHUNK = 64 * 1024
TEXT_TYPES = (
    "application/json",
    "application/xml",
    "application/xhtml+xml",
)
HTML_TYPES = ("text/html", "application/xhtml+xml")
USER_AGENT = "Keeplane-web-access/1"
PORT = 443

CARRIER_GRADE = ipaddress.ip_network("100.64.0.0/10")
THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")
NAT64 = ipaddress.ip_network("64:ff9b::/96")
SIX_TO_FOUR = ipaddress.ip_network("2002::/16")
SITE_LOCAL = ipaddress.ip_network("fec0::/10")
METADATA = (
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("fd00:ec2::254"),
)


def resolve(host):
    """Every address of ``host`` (strings), asked for once. Tests replace this."""
    found = []
    for family, _, _, _, address in socket.getaddrinfo(
        host, PORT, type=socket.SOCK_STREAM
    ):
        if family in (socket.AF_INET, socket.AF_INET6) and address[0] not in found:
            found.append(address[0])
    return found


def lookup(host, started):
    """``resolve(host)`` within what is left of the 10 seconds; raises ``Refused`` on time out."""
    box = {}

    def work():
        try:
            box["found"] = resolve(host)
        except BaseException as error:  # noqa: BLE001 - only that it failed is kept
            box["error"] = type(error).__name__

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(max(TIMEOUT - (time.monotonic() - started), 0))
    if thread.is_alive():
        raise Refused("timeout", "The address could not be looked up in time.")
    if "found" not in box:
        raise Refused("error", "The address could not be looked up.")
    return box["found"]


def open_socket(address, port, timeout):
    """A connected socket to the checked address. Tests replace this."""
    return socket.create_connection((address, port), timeout)


def embedded(address):
    """The IPv4 address written inside an IPv4-mapped, NAT64 or 6to4 address, else the address."""
    if address.version == 6:
        if address.ipv4_mapped is not None:
            return address.ipv4_mapped
        if address in NAT64:
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if address in SIX_TO_FOUR:
            return ipaddress.IPv4Address((int(address) >> 80) & 0xFFFFFFFF)
    return address


def refusal(value, internal):
    """True when ``value`` (an address as text) may not be connected to.

    Loopback, link-local (the cloud metadata address included), unspecified,
    multicast and reserved addresses are refused always. Other addresses that are
    not public (private, shared 100.64.0.0/10, unique-local) are refused unless the
    matching entry is marked internal.
    """
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return True
    address = embedded(address)
    if (
        address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or address in METADATA
        or (address.version == 6 and address in SITE_LOCAL)
        or (address.version == 4 and address in THIS_NETWORK)
    ):
        return True
    if address.is_global:
        return False
    return not internal


class Pinned(http.client.HTTPSConnection):
    """An HTTPS connection to one checked address, verified against the host name."""

    def __init__(self, host, address, timeout, context):
        super().__init__(host, PORT, timeout=timeout, context=context)
        self.pinned = address

    def connect(self):
        sock = open_socket(self.pinned, PORT, self.timeout)
        # Kept before the handshake, so the time limit can close it while it runs.
        self.sock = sock
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Unreachable(Exception):
    """The connection to one address could not be made; another address may be tried."""


class Page:
    """What a fetch got: ``status`` and, for a page that was read, its ``text``."""

    def __init__(self, status, bytes_read=0, text=None, location=None):
        self.status = status
        self.bytes = bytes_read
        self.text = text
        self.location = location


class Plain(HTMLParser):
    """HTML as plain text: no script, style or hidden parts; one line per block."""

    DROP = {"script", "style", "noscript", "template", "svg"}
    BREAKS = {
        "p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article",
        "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "hr", "header",
        "footer", "nav", "main", "dd", "dt", "dl", "form", "title",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skipping = 0
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
            return
        if tag in self.DROP:
            self.skipping += 1
        elif tag in self.BREAKS:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in self.BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag in self.DROP:
            self.skipping = max(self.skipping - 1, 0)
        elif tag in self.BREAKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skipping:
            self.parts.append(data)

    def result(self):
        lines = (" ".join(line.split()) for line in "".join(self.parts).split("\n"))
        body = "\n".join(line for line in lines if line)
        title = " ".join(self.title.split())
        return (title + "\n\n" + body) if title else body


def html_text(raw):
    parser = Plain()
    try:
        parser.feed(raw)
        parser.close()
    except (ValueError, RecursionError, AssertionError):
        pass  # whatever was read before the error is kept
    return parser.result()


def media_type(header):
    return (header or "").split(";", 1)[0].strip().lower()


# Only these are used; any other name (some codecs are slow or not text at all) is read as UTF-8.
CHARSETS = frozenset(
    {"utf-8", "us-ascii", "iso-8859-1", "iso-8859-15", "utf-16", "utf-16le", "utf-16be",
     "utf-32", "shift_jis", "euc-jp", "euc-kr", "gb18030", "gbk", "big5"}
    | {"windows-125%d" % number for number in range(10)}
)


def charset(header):
    match = re.search(r"charset\s*=\s*\"?([A-Za-z0-9._:-]{1,40})", header or "", re.I)
    name = match.group(1).lower() if match else "utf-8"
    return name if name in CHARSETS else "utf-8"


def decode(data, header):
    try:
        return data.decode(charset(header), errors="replace")
    except (LookupError, ValueError):
        return data.decode("utf-8", errors="replace")


def read_body(response, started, call):
    """The body, at most ``MAX_BODY`` bytes. Raises ``Refused`` when it is longer or late."""
    length = response.getheader("Content-Length")
    if length is not None and length.isdigit() and int(length) > MAX_BODY:
        raise Refused("too_large", "The page is larger than 2 MB.")
    data = bytearray()
    while True:
        if call.expired or time.monotonic() - started >= TIMEOUT:
            raise Refused("timeout", "The page did not arrive within 10 seconds.")
        chunk = response.read(min(CHUNK, MAX_BODY + 1 - len(data)))
        if not chunk:
            if call.expired or time.monotonic() - started >= TIMEOUT:
                raise Refused("timeout", "The page did not arrive within 10 seconds.")
            return bytes(data)
        data += chunk
        if len(data) > MAX_BODY:
            raise Refused("too_large", "The page is larger than 2 MB.")


class Deadline:
    """Closes the connection when the request runs out of time."""

    def __init__(self):
        self.expired = False
        self.connection = None
        self.lock = threading.Lock()

    def cut(self):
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


def get(host, address, request_target, context=None, started=None):
    """Fetch one page from ``address`` for ``host``. Returns a ``Page`` or raises ``Refused``.

    ``started`` is when the whole request began (``time.monotonic()``); the 10
    seconds run from there. ``Unreachable`` means no connection could be made.
    """
    context = context or ssl.create_default_context()
    started = time.monotonic() if started is None else started
    left = TIMEOUT - (time.monotonic() - started)
    if left <= 0:
        raise Refused("timeout", "The page did not arrive within 10 seconds.")
    call = Deadline()
    stopper = threading.Timer(left, call.cut)
    stopper.daemon = True
    connection = Pinned(host, address, left, context)
    call.connection = connection
    stopper.start()
    try:
        try:
            connection.connect()
        except ssl.SSLError:
            raise Refused("error", "The page could not be opened.") from None
        except (socket.timeout, TimeoutError):
            raise Refused("timeout", "The page did not arrive within 10 seconds.") from None
        except OSError:
            if call.expired:
                raise Refused("timeout", "The page did not arrive within 10 seconds.") from None
            raise Unreachable from None
        if call.expired or time.monotonic() - started >= TIMEOUT:
            raise Refused("timeout", "The page did not arrive within 10 seconds.")
        connection.putrequest("GET", request_target, skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", host)
        connection.putheader("User-Agent", USER_AGENT)
        connection.putheader("Accept", "text/html, text/plain, application/json, application/xml;q=0.9")
        connection.putheader("Accept-Encoding", "identity")
        connection.putheader("Connection", "close")
        connection.endheaders()
        response = connection.getresponse()
        status = response.status
        if 300 <= status < 400:
            return Page(status, location=response.getheader("Location"))
        if not 200 <= status < 300:
            return Page(status)
        encoding = (response.getheader("Content-Encoding") or "identity").strip().lower()
        kind = media_type(response.getheader("Content-Type"))
        if encoding != "identity" or not (
            kind.startswith("text/") or kind in TEXT_TYPES
        ):
            raise Refused("not_text", "Only text pages can be opened.")
        data = read_body(response, started, call)
        raw = decode(data, response.getheader("Content-Type"))
        if kind in HTML_TYPES:
            raw = html_text(raw)
        return Page(status, len(data), raw)
    except Refused:
        raise
    except (socket.timeout, TimeoutError):
        raise Refused("timeout", "The page did not arrive within 10 seconds.") from None
    except (OSError, http.client.HTTPException, ssl.SSLError, ValueError):
        if call.expired or time.monotonic() - started >= TIMEOUT:
            raise Refused("timeout", "The page did not arrive within 10 seconds.") from None
        raise Refused("error", "The page could not be opened.") from None
    finally:
        stopper.cancel()
        try:
            connection.close()
        except OSError:
            pass
