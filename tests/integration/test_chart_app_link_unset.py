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
    "local": "b91bf9f3b4936e3b6d42e0dc6599cf4bc4a639b5d5bab47b69eb9357c632da9a",
    "local-existing": (
        "0a63023a8d7127019e205925f9b28217750f64b869ba14b143f32b63e7ec25ba"
    ),
    "protected": (
        "52705b2af45cf7cec5e4d00b40d0b44d94bcbea1d712ca8d1f5b669f5ad6c01f"
    ),
    "isolated": "ee53afd51c5f3a745568002b7633a4cfdcbc95e4afda2735c84e254c6d3bfad4",
    "isolated-protected": (
        "b066acbf003375443b09368221abde91779a2a12f0e5f5273f4f9805ba7b35bc"
    ),
    "postgres-managed": (
        "23979d5ff954b1379270c6bd79f3711152d77185682d9bd2ce414a346608b2f7"
    ),
    "postgres-existing": (
        "4bd92bfb4866d0f0f3884154e57c01aa6b80814aa7a8f417ab4cf6c495ccd4ac"
    ),
    "postgres-enroller": (
        "228a5bff4a9ef2d13a372854ec9c8195b7d9d6f5700c1c8a657347e65b5ee6fb"
    ),
    "postgres-enroller-policies": (
        "84d483fdd9fa52ad5dba7a83887395a37c6533b2cff455bc9090eb5a6298298c"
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
