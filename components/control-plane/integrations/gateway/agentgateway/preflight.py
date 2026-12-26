"""Check compatibility without changing a supplied gateway's configuration."""

from http.client import HTTPException
import json
import os
from pathlib import Path
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


URL = os.environ.get("GATEWAY_URL", "").rstrip("/")
EXPECTED_VERSION = os.environ.get("EXPECTED_GATEWAY_VERSION", "")
MODEL = os.environ.get("GATEWAY_PREFLIGHT_MODEL", "")
RUNTIME_KEY_FILE = os.environ.get("GATEWAY_RUNTIME_KEY_FILE", "")
ADMIN_KEY_FILE = os.environ.get("GATEWAY_ADMIN_KEY_FILE", "")
CA_FILE = os.environ.get("KEEPLANE_GATEWAY_CA_FILE", "")
# fetch() status for a gateway whose TLS certificate is not trusted; the
# result is then the verification message. It is never retried.
TLS_REFUSED = -1


def tls_context():
    """System CAs plus the mounted gateway CA, as the app copies use."""
    context = ssl.create_default_context()
    if CA_FILE:
        context.load_verify_locations(cafile=CA_FILE)
    return context


def fetch(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"} if data is not None else {}
    key_file = ADMIN_KEY_FILE if path.startswith("/api/") else RUNTIME_KEY_FILE
    if key_file:
        try:
            key = Path(key_file).read_text().strip()
        except OSError:
            return 0, None
        if not key:
            return 0, None
        headers["Authorization"] = "Bearer " + key
    request = Request(URL + path, data=data, headers=headers)
    tls = {}
    if URL.startswith("https:"):
        try:
            tls["context"] = tls_context()
        except (OSError, ssl.SSLError):
            return TLS_REFUSED, "the gateway CA file cannot be read"
    try:
        with urlopen(request, timeout=8, **tls) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, None
    except URLError as error:
        if isinstance(error.reason, ssl.SSLCertVerificationError):
            return TLS_REFUSED, error.reason.verify_message or "certificate not trusted"
        return 0, None
    except (
        URLError,
        TimeoutError,
        OSError,
        ValueError,
        json.JSONDecodeError,
        HTTPException,
    ):
        return 0, None


def fetch_read(path):
    """Retry one unavailable read; never retry a model call or an auth refusal."""
    for attempt in range(2):
        status, result = fetch(path)
        if status not in (0, 429) and status < 500:
            return status, result
        if attempt == 0:
            time.sleep(1)
    return status, result


def check():
    if not URL.startswith(("http://", "https://")) or not EXPECTED_VERSION:
        return False, "Set a gateway URL and expected version"
    for attempt in range(3):
        status, runtime = fetch("/api/runtime")
        if status == 200 and isinstance(runtime, dict):
            break
        if status == TLS_REFUSED:
            return False, "Gateway TLS certificate is not trusted: " + runtime
        if attempt < 2:
            time.sleep(1)
    else:
        return False, "Gateway runtime API did not answer"
    version = (
        runtime.get("build", {}).get("version")
        if isinstance(runtime.get("build"), dict)
        else None
    )
    if version != EXPECTED_VERSION:
        return False, "Gateway version differs from the pinned integration version"
    status, listing = fetch_read("/v1/models")
    if (
        status != 200
        or not isinstance(listing, dict)
        or not isinstance(listing.get("data"), list)
    ):
        return False, "Gateway model-list API is unavailable"
    status, resources = fetch_read("/api/config/resources/llm.model")
    if (
        status != 200
        or not isinstance(resources, dict)
        or not isinstance(resources.get("resources"), list)
    ):
        return False, "Gateway model-management read API is unavailable"
    if MODEL:
        if MODEL not in {
            item.get("id") for item in listing["data"] if isinstance(item, dict)
        }:
            return False, "Preflight model is absent from the gateway"
        status, answer = fetch(
            "/v1/chat/completions",
            {
                "model": MODEL,
                "messages": [{"role": "user", "content": "Reply OK."}],
                "max_tokens": 1,
            },
        )
        if (
            status != 200
            or not isinstance(answer, dict)
            or not isinstance(answer.get("choices"), list)
            or not answer["choices"]
        ):
            return False, "Preflight model did not answer through the gateway"
    return True, "Existing gateway passed compatibility checks"


def main():
    """Print the check's result as one JSON line and return the exit code."""
    passed, message = check()
    print(
        json.dumps(
            {
                "passed": passed,
                "message": message,
                "expected_version": EXPECTED_VERSION,
                "inference_checked": bool(MODEL),
            }
        )
    )
    return 0 if passed else 1
