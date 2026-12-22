"""Connections to a local model runner: no redirect is followed.

The caller checks that the address is a listed runner before it asks. The opener is
built when this module is imported and uses the proxy settings it finds then.
"""

import json
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRunnerRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


RUNNER_OPENER = build_opener(NoRunnerRedirect)


def read_json(url, timeout):
    """The JSON a GET of ``url`` answers; network and parse errors are raised."""
    with RUNNER_OPENER.open(url, timeout=timeout) as response:
        return json.load(response)


def post_json(url, body, timeout):
    """The JSON a POST of ``body`` to ``url`` answers; errors are raised."""
    request = Request(
        url,
        method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with RUNNER_OPENER.open(request, timeout=timeout) as response:
        return json.load(response)
