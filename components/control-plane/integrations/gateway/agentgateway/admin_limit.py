"""The gateway's own limit on its admin interface, and the settings that keep it open.

Two controls agentgateway already has, written into the trusted base:

- an authorization rule on the admin interface (``ui.policies.authorization``)
  that lets the admin key read, delete a model and write a model of the shape
  Keeplane writes, and nothing else;
- four frontend settings, pinned so that no stored row can replace them;
- the log level and the request database, so that the gateway's log and
  database keep no request or answer text.

The install's own values (the ``http`` model addresses, the provider key folder
and the proxy port) come from one place, ``install_values``. The app, the
installer and the enroller all use it.

Only the standard library is used: the Docker preview's runtime setup step runs
this file in a plain Python image.
"""

import ipaddress
import json
import re
from copy import deepcopy
from dataclasses import dataclass
from urllib.parse import urlsplit

MODELS_PATH = "/api/config/resources/llm.model"
# The gateway's own ports: model calls and admin (4000), the protected port
# (5000), its private admin, stats and readiness ports, and the outbound proxy.
PROXY_PORT = 3128
GATEWAY_PORTS = (4000, 5000, 15000, 15020, 15021)
# The app's TLS port. No model address may use it, on any host: a rule over an
# address cannot tell what a host name stands for.
APP_TLS_PORT = 3443
ROW_KEYS = ("id", "name", "provider", "params", "auth")
PARAM_KEYS = ("model", "baseUrl")
NAMED_PROVIDERS = ("openAI", "anthropic")
CUSTOM_PROVIDER = {"custom": {"formats": [{"type": "completions"}]}}
# As Keeplane names its key files (keys.py).
KEY_FILE_NAME = "key-[0-9a-f]{32}"
DEFAULT_RUNNERS = "http://qwen:8080"
DEFAULT_KEY_DIRECTORY = "/provider-keys"
PINS = {
    "connect": {"mode": "deny"},
    "networkAuthorization": {"rules": [{"allow": "true"}]},
    "http": {},
    # The access log leaves out the field that can quote a request or answer.
    "accessLog": {"remove": ["error"]},
}
# Under ``config.logging``, which the gateway reads at start only. The one
# component that can quote an answer logs its errors only, and the gateway keeps
# no database of requests.
LOGGING = {"level": "info,agent_llm=error", "database": {"enabled": False}}


class AdminLimitRefused(ValueError):
    """An install value or a trusted base that the limit cannot accept."""


@dataclass(frozen=True)
class InstallValues:
    """What belongs to one install. Changing it needs a new trusted base."""

    http_addresses: tuple
    key_directory: str
    proxy_port: int = PROXY_PORT


def _listed(value):
    return [part.strip().rstrip("/") for part in value.split(",") if part.strip()]


def runner_addresses(environ):
    """The enabled local runner addresses (``PREVIEW_RUNNER_URLS``)."""
    return set(_listed(environ.get("PREVIEW_RUNNER_URLS", DEFAULT_RUNNERS)))


def _loopback(host):
    host = host.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # A name that ends in a number is an older spelling of an IPv4 address,
        # such as 127.1: refused too, as nothing here reads which one.
        return bool(re.fullmatch(r"(0x[0-9a-f]*|[0-9]+)", host.rsplit(".", 1)[-1]))
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_loopback or address.is_unspecified


def _refused_ports(proxy_port):
    """The ports no model address may use: the gateway's own and the app's TLS."""
    return (*GATEWAY_PORTS, proxy_port, APP_TLS_PORT)


def require_listable(address):
    """Refuse a listed ``http`` address on loopback or on a refused port."""
    problem = "A listed http model address cannot be used: "
    if any(not 32 < ord(char) < 127 or char in '"\\$' for char in address):
        raise AdminLimitRefused(problem + "it has a space or an unsupported character")
    try:
        parts = urlsplit(address)
        port = 80 if parts.port is None else parts.port
    except ValueError:
        raise AdminLimitRefused(problem + "it is not an address") from None
    if (
        parts.scheme != "http"
        or not parts.hostname
        or "@" in parts.netloc
        or parts.query
        or parts.fragment
    ):
        raise AdminLimitRefused(problem + "it is not a plain http address")
    if _loopback(parts.hostname):
        raise AdminLimitRefused(problem + "it is on loopback, or written as a short or numeric IPv4 address")
    if port in _refused_ports(PROXY_PORT):
        raise AdminLimitRefused(
            problem + "it is on a port kept for the gateway or for Keeplane's app"
        )


def install_values(environ, key_directory=None):
    """The one source of this install's values.

    Every enabled runner address, with and without ``/v1``, and any fixed model
    address of the install (``KEEPLANE_FIXED_MODEL_URLS``). ``https`` needs no
    listing.
    """
    addresses = set()
    for runner in runner_addresses(environ):
        base = runner.removesuffix("/v1")
        addresses.update((base, base + "/v1"))
    addresses.update(_listed(environ.get("KEEPLANE_FIXED_MODEL_URLS", "")))
    addresses = tuple(
        sorted(item for item in addresses if item.lower().startswith("http:"))
    )
    for address in addresses:
        require_listable(address)
    directory = (
        key_directory or environ.get("PROVIDER_KEY_DIR") or DEFAULT_KEY_DIRECTORY
    )
    directory = str(directory).rstrip("/")
    if not re.fullmatch(r"(/[A-Za-z0-9._-]+)+", directory):
        raise AdminLimitRefused("The provider key folder's path cannot be used")
    return InstallValues(addresses, directory)


def _cel_list(values):
    return "[" + ", ".join(json.dumps(value) for value in values) + "]"


def _ports(values):
    return "|".join(str(port) for port in _refused_ports(values.proxy_port))


def _https_address():
    return r"^(?i:https)://([A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])(:[1-9][0-9]{0,4})?(/[^?# ]*)?$"


def _own_port(values):
    return rf"^(?i:https)://(\[[^\]]*\]|[^/:]*):({_ports(values)})(/|$)"


def _key_file(values):
    folder = values.key_directory.replace(".", r"\.")
    return f"^{folder}/{KEY_FILE_NAME}$"


def _cel_pattern(pattern):
    """A regular expression as a CEL string literal."""
    return '"' + pattern.replace("\\", "\\\\") + '"'


def admin_rule(values):
    """The rule's text, exactly. The gateway keeps it byte for byte."""
    named = " || ".join(f'v.provider == "{name}"' for name in NAMED_PROVIDERS)
    lines = (
        'request.method == "GET" ||',
        '(request.method == "DELETE" &&',
        f' request.path.startsWith("{MODELS_PATH}/"))',
        '|| (request.method == "PUT" &&',
        f'    (request.path == "{MODELS_PATH}"',
        "       ? json(request.body).resources.map(r, r.value)",
        f'       : request.path.startsWith("{MODELS_PATH}/")',
        "         ? [json(request.body).value]",
        "         : [false]",
        "    ).all(v,",
        f"      v.all(k, k in {_cel_list(ROW_KEYS)}) &&",
        "      v.id == v.name &&",
        f"      ({named} ||",
        f"       v.provider == {json.dumps(CUSTOM_PROVIDER)}) &&",
        f"      v.params.all(k, k in {_cel_list(PARAM_KEYS)}) &&",
        "      (!has(v.params.baseUrl) ||",
        f"       v.params.baseUrl in {_cel_list(values.http_addresses)} ||",
        f"       (v.params.baseUrl.matches({_cel_pattern(_https_address())}) &&",
        f"        !v.params.baseUrl.matches({_cel_pattern(_own_port(values))}))) &&",
        "      (!has(v.auth) ||",
        '       (v.auth.all(k, k == "key") && v.auth.key.all(k, k == "value") &&',
        '        (type(v.auth.key.value) == type("") ||',
        '         (v.auth.key.value.all(k, k == "file") &&',
        f"          v.auth.key.value.file.matches({_cel_pattern(_key_file(values))})))))))",
    )
    return "\n".join(lines)


def limited_base(base, values):
    """``base`` with the rule, the pins and the logging settings added.

    A base that already sets one of them to something else is refused rather
    than overwritten.
    """
    result = deepcopy(base)
    refusal = AdminLimitRefused(
        "The gateway configuration already sets the admin authorization rule or a "
        "pinned frontend or logging setting to something else; remove that setting"
    )
    wanted = {"rules": [{"require": admin_rule(values)}]}
    policies = result.setdefault("ui", {}).setdefault("policies", {})
    if policies.setdefault("authorization", wanted) != wanted:
        raise refusal
    frontend = result.setdefault("frontendPolicies", {})
    for name, value in PINS.items():
        if frontend.setdefault(name, deepcopy(value)) != value:
            raise refusal
    logging = result.setdefault("config", {}).setdefault("logging", {})
    for name, value in LOGGING.items():
        if logging.setdefault(name, deepcopy(value)) != value:
            raise refusal
    return result


def limit_of(config):
    """The rule text a loaded configuration carries, or None."""
    try:
        rules = config["ui"]["policies"]["authorization"]["rules"]
        (rule,) = rules
        return rule["require"]
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def require_limited(base, values):
    """Enrol only a base with the rule built here, the pins and the logging."""
    if not isinstance(base, dict) or limit_of(base) is None:
        raise AdminLimitRefused(
            "The gateway's admin interface is not limited yet: finish the upgrade "
            "with a new trusted base"
        )
    frontend = base.get("frontendPolicies")
    config = base.get("config")
    logging = config.get("logging") if isinstance(config, dict) else None
    if (
        limit_of(base) != admin_rule(values)
        or not isinstance(frontend, dict)
        or any(frontend.get(name) != value for name, value in PINS.items())
        or not isinstance(logging, dict)
        or any(logging.get(name) != value for name, value in LOGGING.items())
    ):
        raise AdminLimitRefused(
            "The trusted base's admin rule or pinned settings differ from this "
            "install's settings; make a new trusted base"
        )


def listed_addresses(rule):
    """The ``http`` addresses a rule built here lets through, or None."""
    marker = "v.params.baseUrl in "
    if not isinstance(rule, str) or marker not in rule:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(rule, rule.index(marker) + len(marker))
    except ValueError:
        return None
    return tuple(value) if isinstance(value, list) else None


def row_problems(value, values):
    """What the rule would refuse in a stored model row; empty when nothing.

    The same parts as the rule, for rows that were stored before it applied.
    Only names of fields are returned, never a value.
    """
    if not isinstance(value, dict):
        return ["it is not a model definition"]
    problems = []
    if set(value) - set(ROW_KEYS):
        problems.append("it has a field other than " + ", ".join(ROW_KEYS))
    if "id" not in value or value.get("id") != value.get("name"):
        problems.append("its id and name differ")
    provider = value.get("provider")
    if provider not in NAMED_PROVIDERS and provider != CUSTOM_PROVIDER:
        problems.append("its provider is not one Keeplane writes")
    params = value.get("params")
    if not isinstance(params, dict) or set(params) - set(PARAM_KEYS):
        problems.append("its params hold something other than model and baseUrl")
    elif "baseUrl" in params:
        address = params["baseUrl"]
        if not isinstance(address, str) or not (
            address in values.http_addresses
            or (
                re.fullmatch(_https_address()[1:-1], address)
                and not re.search(_own_port(values).replace("$", r"\Z"), address)
            )
        ):
            problem = "its address is not https to another port, nor a listed http address"
            if isinstance(address, str) and _names_tls_port(address):
                problem += (
                    f"; no model can use port {APP_TLS_PORT}, an outside provider's "
                    "included, so move this one to another port"
                )
            problems.append(problem)
    if "auth" in value and not _key_allowed(value["auth"], values):
        problems.append("its key is neither written in the row nor a Keeplane key file")
    return problems


def _names_tls_port(address):
    """For the wording of a problem only: the rule decides what is refused."""
    pattern = rf"(?i:https?)://(\[[^\]]*\]|[^/:]*):0*{APP_TLS_PORT}(?![0-9])"
    return re.match(pattern, address) is not None


def _key_allowed(auth, values):
    if not isinstance(auth, dict) or set(auth) != {"key"}:
        return False
    key = auth["key"]
    if not isinstance(key, dict) or set(key) != {"value"}:
        return False
    key = key["value"]
    if isinstance(key, str):
        return True
    return (
        isinstance(key, dict)
        and set(key) == {"file"}
        and isinstance(key["file"], str)
        and re.fullmatch(_key_file(values)[1:-1], key["file"]) is not None
    )
