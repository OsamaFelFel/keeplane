"""Addresses and the approved list: parse, normalise and match (ADR 036 section 2).

Only the https scheme on port 443 is ever fetched. The host is lower-cased and IDNA
encoded; an address with a user or password part, an IP address as host, or a path
that still holds an encoded ``/`` or ``\\`` after normalising is refused.
"""

import re
from urllib.parse import quote, urlsplit

MAX_URL = 2048
MAX_HOST = 253
MAX_PREFIX = 200
UNRESERVED = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
)
PERCENT = re.compile(r"%([0-9A-Fa-f]{2})")
BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
PATH_SAFE = "/%:@!$&'()*+,;=-._~"
QUERY_SAFE = "/%:@!$&'()*+,;=-._~?[]"


class Refused(Exception):
    """A request that is not made. ``reason`` is one of ``models.REASONS``."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason
        self.message = message


class Target:
    """A normalised address: ``host`` (ASCII), ``path`` (starts with "/"), ``query``."""

    def __init__(self, host, path, query):
        self.host, self.path, self.query = host, path, query

    @property
    def request_target(self):
        return self.path + ("?" + self.query if self.query else "")

    @property
    def text(self):
        return "https://" + self.host + self.request_target


def clean_host(value):
    """The lower-case IDNA form of a host name, or None when it is not one."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    if value.endswith("."):
        value = value[:-1]
    if not value or len(value) > MAX_HOST or any(ord(c) < 33 or ord(c) == 127 for c in value):
        return None
    if any(c in value for c in "/\\?#@:[]%*"):
        return None
    try:
        host = value.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return None
    labels = host.split(".")
    if len(host) > MAX_HOST or not all(LABEL.match(label) for label in labels):
        return None
    # An IP address is not a name: addresses are reached only through names. A last label
    # that is a number (any base) is how some resolvers read one.
    last = labels[-1]
    if all(label.isdigit() for label in labels) or last.isdigit() or last.startswith("0x"):
        return None
    return host


def normal_path(path):
    """The path with unreserved characters decoded and dot segments removed.

    Raises ``ValueError`` for a path that still holds an encoded ``/`` or ``\\``,
    a bad percent sequence, a backslash or a control character.
    """
    if not path:
        path = "/"
    if not path.startswith("/") or "\\" in path or BAD_PERCENT.search(path):
        raise ValueError("path")
    if "%00" in path or re.search(r"(^|/)\.\.;", path):
        raise ValueError("path")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        raise ValueError("path")

    def fold(match):
        char = chr(int(match.group(1), 16))
        return char if char in UNRESERVED else "%" + match.group(1).upper()

    path = quote(PERCENT.sub(fold, path), safe=PATH_SAFE)
    if re.search(r"(^|/)\.\.;", path):
        raise ValueError("path")
    # Decoding can reveal a dot segment (``%2e%2e``): it is removed like any other.
    segments = path.split("/")[1:]
    out = []
    for position, segment in enumerate(segments):
        last = position == len(segments) - 1
        if segment == ".":
            if last:
                out.append("")
        elif segment == "..":
            if out:
                out.pop()
            if last:
                out.append("")
        else:
            out.append(segment)
    path = "/" + "/".join(out)
    if re.search(r"%(2[Ff]|5[Cc])", path):
        raise ValueError("path")
    return path


def parse(url):
    """The ``Target`` of an address, or a ``Refused`` for one that may not be fetched."""
    if (
        not isinstance(url, str)
        or not url.strip()
        or len(url) > MAX_URL
        or any(ord(c) < 33 or ord(c) == 127 for c in url.strip())
    ):
        raise Refused("not_https", "Give one complete https:// address.")
    try:
        parts = urlsplit(url.strip())
        port = parts.port
        user = parts.username or parts.password
    except ValueError:
        raise Refused("not_approved", "The destination is not approved.") from None
    if parts.scheme.lower() != "https" or not parts.netloc:
        raise Refused("not_https", "Only https:// addresses can be opened.")
    if user is not None or "@" in parts.netloc or port not in (None, 443):
        raise Refused("not_approved", "The destination is not approved.")
    host = clean_host(parts.hostname)
    if host is None:
        raise Refused("not_approved", "The destination is not approved.")
    try:
        path = normal_path(parts.path)
    except ValueError:
        raise Refused("not_approved", "The destination is not approved.") from None
    query = quote(parts.query, safe=QUERY_SAFE)
    return Target(host, path, query)


def clean_prefix(value):
    """An admin's path prefix, normalised, or None when it is not valid. "" is no prefix."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or len(value) > MAX_PREFIX or "?" in value or "#" in value:
        return None
    if not value.startswith("/"):
        return None
    try:
        prefix = normal_path(value)
    except ValueError:
        return None
    return "" if prefix == "/" else prefix


def host_matches(entry_host, wildcard, host):
    if wildcard:
        # ``*.python.org`` is every subdomain of python.org, never python.org itself.
        return host.endswith("." + entry_host) and len(host) > len(entry_host) + 1
    return host == entry_host


def path_matches(prefix, path):
    if not prefix:
        return True
    if prefix.endswith("/"):
        return path.startswith(prefix)
    return path == prefix or path.startswith(prefix + "/")


def matching(entries, target):
    """The entries (anything with host, wildcard and path_prefix) that allow ``target``."""
    return [
        entry
        for entry in entries
        if host_matches(entry.host, entry.wildcard, target.host)
        and path_matches(entry.path_prefix, target.path)
    ]
