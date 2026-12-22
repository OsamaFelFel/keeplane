"""Health of the Docker preview's demo model and test provider."""

from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def healthy(url, timeout):
    """True when a GET of ``url`` answers 200 within ``timeout`` seconds."""
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except (HTTPError, URLError, TimeoutError):
        return False
