"""Render the chart for an install from a private registry (REL-01 to REL-03).

Cases are in chart-release-cases.md. Every image the chart uses has one value,
and the app's pull secret reaches every pod the chart makes.
"""

import copy
import json
import re

import pytest

from tests.integration.test_chart_model_enroller import with_enroller

MIRROR = "registry.internal.example/keeplane"
APP = MIRROR + "/app@sha256:" + "b" * 64
GATEWAY = MIRROR + "/gateway@sha256:" + "c" * 64
SECRET = "mirror-pull"
POD_KINDS = ("Deployment", "StatefulSet", "Job", "Pod", "DaemonSet", "CronJob")


@pytest.fixture(scope="module")
def chart():
    from tests.integration import test_chart_installation_shape as shape

    return shape


def mirrored(chart, extra=None):
    values = with_enroller(chart.postgres_values("managed"))
    values["app"].update(
        image=APP, imagePullSecrets=[{"name": SECRET}], cliSignIn={"enabled": True}
    )
    values["agentgateway-standalone"]["image"] = GATEWAY
    values["trust"] = {"extraCaBundle": {"secretName": "extra-ca", "key": "ca.crt"}}
    return copy.deepcopy(values)


def render(chart, tmp_path, values, *args):
    path = tmp_path / "values.json"
    path.write_text(json.dumps(values))
    result = chart.run(
        "template", "keeplane", chart.CHART, "--namespace", "keeplane",
        "-f", str(path), *args,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    return result.stdout


def documents(output):
    return [doc for doc in output.split("\n---\n") if doc.strip()]


def kind_and_name(document):
    kind = re.search(r"^kind: (\w+)", document, re.MULTILINE).group(1)
    name = re.search(r"^  name: (\S+)", document, re.MULTILINE).group(1)
    return kind, name.strip("\"'")


def images(document):
    return re.findall(r"^\s*(?:- )?image: (\S+)", document, re.MULTILINE)


def test_rel_01_every_image_is_one_value(chart, tmp_path):
    output = render(chart, tmp_path, mirrored(chart))
    used = {image.strip("\"'") for image in images(output)}
    assert used == {APP, GATEWAY}, used


def test_rel_02_the_pull_secret_reaches_every_pod(chart, tmp_path):
    output = render(chart, tmp_path, mirrored(chart))
    seen = []
    for document in documents(output):
        kind, name = kind_and_name(document)
        if kind not in POD_KINDS:
            continue
        replicas = re.search(r"^  replicas: (\d+)", document, re.MULTILINE)
        if replicas and replicas.group(1) == "0":
            # The bundled gateway chart's own Deployment runs no pod: the
            # chart keeps it at zero and runs the copies itself.
            continue
        assert re.search(rf"imagePullSecrets:\s*\n\s*- name: {SECRET}\b", document), (
            f"{kind} {name} has no pull secret"
        )
        seen.append((kind, name))
    kinds = {kind for kind, _ in seen}
    assert {"Deployment", "StatefulSet", "Job"} <= kinds, seen


def test_rel_02_the_pull_secret_reaches_the_copies_without_extras(chart, tmp_path):
    values = chart.postgres_values("managed")
    values["app"]["imagePullSecrets"] = [{"name": SECRET}]
    output = render(chart, tmp_path, values)
    copies = next(
        doc
        for doc in documents(output)
        if kind_and_name(doc) == ("StatefulSet", "keeplane-gateway")
    )
    assert f"- name: {SECRET}" in copies


def test_rel_03_the_bundled_gateway_deployment_stays_at_zero(chart, tmp_path):
    output = render(chart, tmp_path, mirrored(chart))
    bundled = [
        doc
        for doc in documents(output)
        if kind_and_name(doc)[0] == "Deployment"
        and kind_and_name(doc)[1] != "keeplane-app"
    ]
    assert bundled
    for document in bundled:
        assert re.search(r"^  replicas: 0$", document, re.MULTILINE), kind_and_name(
            document
        )
