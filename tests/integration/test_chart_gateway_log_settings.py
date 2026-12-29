"""The gateway's log and request database settings in the chart's default values.

Cases GLS-01 to GLS-07 in chart-gateway-log-settings-cases.md. All render the
chart with Helm and are skipped when Helm is missing.
"""

import copy
import json
import shutil
import textwrap
from pathlib import Path

import pytest
from integrations.gateway.agentgateway import admin_limit

from tests.integration import test_chart_installation_shape as shape
from tests.integration import test_chart_model_enroller as enroller
from tests.integration import test_chart_network_policies as policies

ROOT = Path(__file__).resolve().parents[2]
CHART = ROOT / shape.CHART
RELEASE = "pg"
GUIDE = "docs/guide/gateway-configuration.md#what-the-gateway-logs-and-keeps"
# The block in values.yaml, without which the chart holds none of the settings.
BLOCK = """\
    # What the gateway logs and keeps:
    # docs/guide/gateway-configuration.md#what-the-gateway-logs-and-keeps
    frontendPolicies:
      accessLog:
        remove: [error]
    config:
      logging:
        level: info,agent_llm=error
        database:
          enabled: false
"""
ACCESS_LOG = ("frontendPolicies", "accessLog", "remove")
LEVEL = ("config", "logging", "level")
DATABASE = ("config", "logging", "database", "enabled")
DEFAULTS = {ACCESS_LOG: "[error]", LEVEL: "info,agent_llm=error", DATABASE: "false"}


def full_path(path):
    return "agentgateway-standalone.config." + ".".join(path)


def overridden(values, path, value):
    """values with ``value`` at ``path`` inside agentgateway-standalone.config."""
    values = copy.deepcopy(values)
    if not path:
        # All of the gateway's file.
        values["agentgateway-standalone"]["config"] = value
        return values
    parent = values["agentgateway-standalone"].setdefault("config", {})
    for key in path[:-1]:
        parent = parent.setdefault(key, {})
    parent[path[-1]] = value
    return values


@pytest.fixture
def make(tmp_path):
    def build(values, chart=CHART):
        path = tmp_path / f"values-{len(list(tmp_path.iterdir()))}.json"
        path.write_text(json.dumps(values))
        return shape.run("template", RELEASE, str(chart), "--namespace", "keeplane",
                         "-f", str(path))
    return build


@pytest.fixture
def without_block(tmp_path):
    """A copy of the chart whose default values hold none of the three."""
    chart = tmp_path / "chart"
    shutil.copytree(CHART, chart)
    values = chart / "values.yaml"
    text = values.read_text()
    assert text.count(BLOCK) == 1
    values.write_text(text.replace(BLOCK, ""))
    return chart


def gateway_file(result):
    """The gateway's configuration file as the rendered ConfigMap holds it."""
    output = enroller.rendered(result)
    document = next(doc for doc in shape.of_kind(output, "ConfigMap")
                    if shape.name_of(doc) == f"{RELEASE}-config")
    text = document.split("\n  config.yaml: |\n", 1)[1]
    return policies.parse(textwrap.dedent(text))


def settings(config):
    """The three settings as the file holds them, by path; absent ones left out."""
    found = {}
    for path in DEFAULTS:
        value = config
        for key in path:
            if not isinstance(value, dict) or key not in value:
                break
            value = value[key]
        else:
            found[path] = value
    return found


EXPECTED = {
    ACCESS_LOG: admin_limit.PINS["accessLog"]["remove"],
    LEVEL: admin_limit.LOGGING["level"],
    DATABASE: admin_limit.LOGGING["database"]["enabled"],
}


@pytest.mark.parametrize("mode", ["database", "readonly"])
def test_gls_01_the_defaults_are_the_trusted_bases_settings(make, mode):
    values = shape.postgres_values("managed")
    values["agentgateway-standalone"]["mode"] = mode
    if mode == "readonly":
        del values["agentgateway-standalone"]["database"]
    config = gateway_file(make(values))
    assert config["frontendPolicies"] == {"accessLog": admin_limit.PINS["accessLog"]}
    assert config["config"]["logging"] == admin_limit.LOGGING


# Another key beside the three, at each level.
BESIDE = [
    ("frontendPolicies", "accessLog", "add"),
    ("config", "logging", "format"),
    ("config", "workerThreads"),
]


@pytest.mark.parametrize("path", BESIDE, ids=".".join)
def test_gls_02_another_key_is_kept_beside_the_three(make, path):
    value = {"a": "b"} if path[-1] == "add" else 2
    config = gateway_file(make(overridden(shape.postgres_values("managed"), path, value)))
    assert settings(config) == EXPECTED
    for key in path:
        config = config[key]
    assert config == value


OTHER = [
    (ACCESS_LOG, []),
    (ACCESS_LOG, ["error", "reason"]),
    (LEVEL, "debug"),
    (LEVEL, ""),
    (DATABASE, True),
]


@pytest.mark.parametrize("path,value", OTHER, ids=str)
def test_gls_03_another_value_is_rendered_as_given(make, path, value):
    config = gateway_file(make(overridden(shape.postgres_values("managed"), path, value)))
    assert settings(config) == {**EXPECTED, path: value}


def test_gls_03_the_three_set_by_hand_render_the_same(make):
    values = shape.postgres_values("managed")
    by_hand = values
    for path, value in EXPECTED.items():
        by_hand = overridden(by_hand, path, value)
    assert enroller.rendered(make(by_hand)) == enroller.rendered(make(values))


# Where an install sets null or something that is no mapping, and which of the
# three are then absent.
ABSENT = [
    (ACCESS_LOG, None, [ACCESS_LOG]),
    (ACCESS_LOG[:2], None, [ACCESS_LOG]),
    (ACCESS_LOG[:1], None, [ACCESS_LOG]),
    (ACCESS_LOG[:1], [], [ACCESS_LOG]),
    (LEVEL, None, [LEVEL]),
    (DATABASE, None, [DATABASE]),
    (DATABASE[:3], None, [DATABASE]),
    (DATABASE[:2], None, [LEVEL, DATABASE]),
    (DATABASE[:2], "x", [LEVEL, DATABASE]),
    (DATABASE[:1], None, [LEVEL, DATABASE]),
    ((), None, [ACCESS_LOG, LEVEL, DATABASE]),
]


def assert_refused(result, missing):
    enroller.refused(result, "templates/checks/first/what-the-gateway-logs.yaml", GUIDE,
                     "--reset-values")
    for path, default in DEFAULTS.items():
        phrase = f"{full_path(path)} (the chart's default is {default})"
        assert (phrase in result.stderr) == (path in missing), (phrase, result.stderr)


@pytest.mark.parametrize("path,value,missing", ABSENT, ids=str)
def test_gls_04_an_absent_or_null_setting_is_refused(make, path, value, missing):
    assert_refused(make(overridden(shape.postgres_values("managed"), path, value)),
                   missing)


def test_gls_05_values_that_hold_none_of_the_three_are_refused(make, without_block):
    assert_refused(make(shape.postgres_values("managed"), without_block), list(DEFAULTS))


def enroller_base(result):
    parsed = enroller.copies_of(shape, policies, enroller.rendered(result))
    init = enroller.named(enroller.pod(parsed)["initContainers"],
                          "prepare-model-enroller")
    return json.loads(enroller.env_map(init)[enroller.BASE])


def test_gls_06_with_the_enroller_the_trusted_base_is_unchanged(make, without_block):
    values = enroller.with_enroller(shape.postgres_values("managed"))
    install = admin_limit.InstallValues((), "/provider-keys")
    limited = admin_limit.limited_base(enroller_base(make(values)), install)
    # Without the defaults the base leaves the three out, and they are added.
    before = enroller_base(make(values, without_block))
    assert not settings(before)
    assert limited == admin_limit.limited_base(before, install)
    for path, value in OTHER:
        base = enroller_base(make(overridden(values, path, value)))
        with pytest.raises(admin_limit.AdminLimitRefused):
            admin_limit.limited_base(base, install)


@pytest.mark.parametrize("path,value", [
    (None, None),
    (ACCESS_LOG[:1], None),
    (DATABASE[:2], None),
    (LEVEL, "debug"),
], ids=str)
def test_gls_07_a_customer_run_gateway_renders_as_before(make, without_block, path, value):
    values = shape.postgres_values("existing")
    values["agentgateway-standalone"] = {}
    if path:
        values = overridden(values, path, value)
    rendered = enroller.rendered(make(values))
    assert rendered == enroller.rendered(make(values, without_block))
