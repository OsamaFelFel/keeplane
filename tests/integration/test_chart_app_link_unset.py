"""With no value of the app's TLS link set, the chart renders as it did before.

Case AL-01 in chart-app-link-cases.md. The pinned digests are of the
render by the chart before the link's values existed, with Helm 3.19.0. A
change that means to alter one of these renders updates its digest: the three
with the store check's network rules since carry their delete policy. Skipped
when Helm is missing. NOTES.txt is not part of `helm template`.
"""

import hashlib
import json

import pytest

from tests.integration import test_chart_installation_shape as shape
from tests.integration import test_chart_model_enroller as enroller
from tests.integration import test_chart_network_policies as policies

DIGEST = "@sha256:" + "a" * 64
LOCAL = ["-f", "deploy/local/values.yaml"]
PROTECTED = ["-f", "deploy/local/protected-values.yaml",
             "--set", "app.image=docker.io/library/keeplane-protected" + DIGEST]
ISOLATED = ["-f", "tests/fixtures/isolated-network/values.yaml",
            "--set", "app.image=172.30.0.200:5000/keeplane/app" + DIGEST]
# The values files the chart checks and the cluster jobs render.
FILES = {
    "local": LOCAL,
    "local-existing": ["-f", "deploy/local/existing-values.yaml"],
    "protected": PROTECTED,
    "isolated": ISOLATED,
    "isolated-protected": [
        *PROTECTED, "-f", "tests/fixtures/isolated-network/protected-values.yaml",
    ],
}
EGRESS = {"egressEnabled": True, "appIngressEnabled": True,
          "publicEntry": enroller.PUBLIC_ENTRY}


def built():
    """The installer shapes the other chart tests build in code."""
    managed = shape.postgres_values("managed")
    protected = enroller.with_enroller(managed)
    closed = enroller.with_enroller(managed)
    closed["networkPolicy"].update(EGRESS, egress=policies.egress())
    return {
        "postgres-managed": managed,
        "postgres-existing": shape.postgres_values("existing"),
        "postgres-enroller": protected,
        "postgres-enroller-policies": closed,
    }


def digest(args):
    result = shape.run("template", "keeplane", shape.CHART, "--namespace", "keeplane", *args)
    assert result.returncode == 0, result.stderr
    return hashlib.sha256(result.stdout.encode()).hexdigest()


PINNED = {
    "local": "49e78fd7453e32da4772b219109125d9171c9db902f0919c027e56e3a9ba0262",
    "local-existing": (
        "0a63023a8d7127019e205925f9b28217750f64b869ba14b143f32b63e7ec25ba"
    ),
    "protected": (
        "f57daeb79d0a06a174e7cd9389aa85f557e58125d3162ac3beec983b3895ec29"
    ),
    "isolated": "eea25d91a9bfc9d39e9a373e4f8638ef564368693f1da4f7b0e96286b277f6ff",
    "isolated-protected": (
        "327ecbbc86c7e9beacee93415a919357c52af968f45a6d39fc552b9eb06c0b82"
    ),
    "postgres-managed": (
        "c27b648a94b8a54daddc5a80c4150df3a954862432a31a4b78b322cf6a7cd9c3"
    ),
    "postgres-existing": (
        "4bd92bfb4866d0f0f3884154e57c01aa6b80814aa7a8f417ab4cf6c495ccd4ac"
    ),
    "postgres-enroller": (
        "1bf85ddf781065f187ffcdcc06be27d780a7dd9114e2f535abee9b8240c70dcb"
    ),
    "postgres-enroller-policies": (
        "eac18f3b5460dc8281130396b985114a8026e5bbc8ccd3f5a0ea9aa8e49fd357"
    ),
}


@pytest.mark.parametrize("name", [*FILES, *built()])
def test_al_01_the_render_is_unchanged(name, tmp_path):
    args = FILES.get(name)
    if args is None:
        path = tmp_path / "values.json"
        path.write_text(json.dumps(built()[name]))
        args = ["-f", str(path)]
    assert digest(args) == PINNED[name]
