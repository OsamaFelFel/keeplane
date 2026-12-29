"""The chart's values for the app's TLS link to the managed gateway.

Cases AL-02 to AL-20 in chart-app-link-cases.md. Skipped when Helm is missing.
The rendering with a cluster answers Helm's `lookup` from a local stand-in API
(`helm template --dry-run=server`).
"""

import json
import re
import shutil
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.integration import test_chart_installation_shape as shape
from tests.integration import test_chart_model_enroller as enroller
from tests.integration import test_chart_network_policies as policies

ROOT = Path(__file__).resolve().parents[2]
SECRET = "installer-link-certificate"
# The chart checks the form only; a real certificate is not needed to render.
CA = "-----BEGIN CERTIFICATE-----\nTUlJQmZpeHR1cmU=\n-----END CERTIFICATE-----\n"
LINK = {"certificateSecret": SECRET, "ca": CA}
CALLS = {**LINK, "gatewayCalls": True}
CLOSE = {**CALLS, "closePlainPort": True}
HOST = "pg-app-tls.keeplane.svc"
CHECK = "exec deploy/pg-app -c app -- python manage.py check_plain_port_closing"


def values(link=None, *, closed=False, **changes):
    found = enroller.with_enroller(shape.postgres_values("managed"))
    if closed:
        found["networkPolicy"].update(
            egressEnabled=True, appIngressEnabled=True,
            publicEntry=enroller.PUBLIC_ENTRY, egress=policies.egress())
    if link is not None:
        found["gatewayLink"] = link
    found.update(changes)
    return found


@pytest.fixture
def make(tmp_path):
    def build(content, *args):
        path = tmp_path / f"values-{len(list(tmp_path.iterdir()))}.json"
        path.write_text(json.dumps(content))
        return shape.run("template", "pg", shape.CHART, "--namespace", "keeplane",
                         "-f", str(path), *args)
    return build


def documents(result):
    assert result.returncode == 0, result.stderr
    return {(shape.kind_of(doc), shape.name_of(doc)): doc
            for doc in shape.manifests(result.stdout)}


def refused(result, *phrases):
    assert result.returncode != 0, "rendered"
    for phrase in phrases:
        assert phrase in result.stderr, (phrase, result.stderr)


def changed(before, after):
    return {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}


def test_al_02_the_first_upgrade_changes_the_app_and_never_the_gateway_copies(make):
    before = documents(make(values(closed=True)))
    after = documents(make(values(LINK, closed=True)))
    assert changed(before, after) == {
        ("Deployment", "pg-app"), ("Service", "pg-app-tls"),
        ("ConfigMap", "pg-app-tls-ca"), ("Job", "pg-gateway-store-check"),
        ("NetworkPolicy", "pg-app-ingress"), ("NetworkPolicy", "pg-gateway-egress"),
        # The store check's rules run in the check's events, after the roll too.
        ("NetworkPolicy", "pg-gateway-store-check-egress"),
        ("NetworkPolicy", "pg-gateway-store-check-ingress"),
    }
    assert before[("StatefulSet", "pg-gateway")] == after[("StatefulSet", "pg-gateway")]


def test_al_03_the_second_upgrade_changes_the_gateway_copies_and_not_the_app(make):
    before = documents(make(values(LINK, closed=True)))
    after = documents(make(values(CALLS, closed=True)))
    assert changed(before, after) == {("StatefulSet", "pg-gateway")}
    copies = after[("StatefulSet", "pg-gateway")]
    assert f'- "{HOST}:3443"' in copies and "pg-app:3000" not in copies
    # The gateway and the enroller read the CA at one path; neither has a key.
    assert copies.count("mountPath: /run/keeplane-app-tls-ca") == 2
    assert copies.count("name: pg-app-tls-ca") == 1
    assert SECRET not in copies and "KEEPLANE_APP_TLS_KEY_FILE" not in copies


def test_al_04_the_service_is_its_own_and_only_serving_pods_are_behind_it(make):
    found = documents(make(values(LINK, **{})))
    service = found[("Service", "pg-app-tls")]
    assert "type: ClusterIP" in service and "nodePort" not in service
    assert "name: tls-gateway" in service and "port: 3443" in service
    assert 'keeplane.io/app-tls: "serving"' in service
    assert 'keeplane.io/app-tls: "serving"' in found[("Deployment", "pg-app")]
    assert "3443" not in found[("Service", "pg-app")]
    assert not any("pg-app-tls" in doc for (kind, _), doc in found.items() if kind == "Ingress")
    assert "BEGIN CERTIFICATE" in found[("ConfigMap", "pg-app-tls-ca")]


def test_al_05_the_network_rules_add_the_gateway_to_app_port_and_nothing_else(make):
    before = policies.policies(policies.rendered(make(values(closed=True))))
    after = policies.policies(policies.rendered(make(values(CALLS, closed=True))))
    tcp = lambda rule: sorted(int(port["port"]) for port in rule["ports"])
    ingress = after["pg-app-ingress"]["spec"]["ingress"]
    assert [tcp(rule) for rule in ingress] == [[3000], [3000, 3443]]
    assert [rule["from"] for rule in ingress] == [
        rule["from"] for rule in before["pg-app-ingress"]["spec"]["ingress"]]
    egress = after["pg-gateway-egress"]["spec"]["egress"]
    assert [rule["to"] for rule in egress] == [
        rule["to"] for rule in before["pg-gateway-egress"]["spec"]["egress"]]
    assert [tcp(rule) for rule in egress if 3443 in tcp(rule)] == [[3000, 3443]]
    for name in set(after) - {"pg-app-ingress", "pg-gateway-egress"}:
        assert after[name]["spec"] == before[name]["spec"], name


def test_al_06_the_private_key_reaches_the_app_container_only(make):
    found = documents(make(values(CALLS)))
    app = found[("Deployment", "pg-app")]
    assert f'secretName: "{SECRET}"' in app and "key: tls.key" in app
    assert app.count("mountPath: /run/keeplane-app-tls\n") == 1
    check = found[("Job", "pg-gateway-store-check")]
    assert "key: tls.crt" in check and "tls.key" not in check
    for key, doc in found.items():
        if key not in (("Deployment", "pg-app"), ("Job", "pg-gateway-store-check")):
            assert SECRET not in doc, key


def test_al_07_the_check_runs_before_and_after_the_roll_with_the_certificate(make):
    check = documents(make(values(LINK)))[("Job", "pg-gateway-store-check")]
    assert '"helm.sh/hook": pre-upgrade,post-upgrade' in check
    assert f'value: "{HOST}"' in check and "KEEPLANE_APP_TLS_CHECK_CA" in check
    plain = documents(make(values()))[("Job", "pg-gateway-store-check")]
    assert '"helm.sh/hook": pre-upgrade\n' in plain
    off = values(LINK)
    off["gateway"]["storeCheck"] = {"enabled": False}
    assert ("Job", "pg-gateway-store-check") not in documents(make(off))


@pytest.mark.parametrize("ca", [
    CA + "-----BEGIN PRIVATE KEY-----\nTUlJ\n-----END PRIVATE KEY-----\n",
    "-----BEGIN RSA PRIVATE KEY-----\nTUlJ\n-----END RSA PRIVATE KEY-----\n",
    "-----BEGIN CERTIFICATE-----\nTUlJ\n-----BEGIN PRIVATE KEY-----\nTUlJ\n"
    "-----END PRIVATE KEY-----\n-----END CERTIFICATE-----\n",
    "a note\n" + CA,
])
@pytest.mark.parametrize("validation", [[], ["--skip-schema-validation"]])
def test_al_08_the_ca_value_takes_certificates_only(make, ca, validation):
    result = make(values({**LINK, "ca": ca}), *validation)
    refused(result, "gatewayLink.ca must hold only PEM certificates")
    said = result.stdout + result.stderr
    # Nothing of what was pasted is printed.
    assert not [line for line in ca.split("\n")
                if line and line != "-----END CERTIFICATE-----" and line in said]


@pytest.mark.parametrize("validation", [[], ["--skip-schema-validation"]])
def test_al_09_there_is_no_value_for_the_ca_key(make, validation):
    result = make(values({**LINK, "caKey": "x"}), *validation)
    assert result.returncode != 0 and "caKey" in result.stderr


@pytest.mark.parametrize("link, phrase", [
    ({"certificateSecret": SECRET}, "certificateSecret and ca together"),
    ({"ca": CA}, "certificateSecret and ca together"),
    ({"gatewayCalls": True}, "needs gatewayLink.certificateSecret"),
])
def test_al_10_incomplete_settings_are_refused(make, link, phrase):
    refused(make(values(link)), phrase)


def test_al_10_a_customer_run_gateway_and_no_enroller_are_refused(make):
    existing = shape.postgres_values("existing")
    existing["gatewayLink"] = LINK
    refused(make(existing), "applies only to the managed gateway")
    without = shape.postgres_values("managed")
    without["gatewayLink"] = LINK
    refused(make(without), "needs gateway.enroller.enabled")


# A stand-in for the cluster, for `lookup`.
def deployment(*, label=True, updated=2, replicas=2, observed=3, closed=False):
    env = [{"name": "KEEPLANE_APP_TLS_CLOSE_PLAIN", "value": "1"}] if closed else []
    return {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": "pg-app", "namespace": "keeplane", "generation": 3},
        "spec": {"replicas": 2, "template": {"metadata": {"labels": {
            "app": "pg-app", **({"keeplane.io/app-tls": "serving"} if label else {})}},
            "spec": {"containers": [{"name": "app", "env": env}]}}},
        "status": {"observedGeneration": observed, "replicas": replicas,
                   "updatedReplicas": updated, "availableReplicas": 2},
    }


def statefulset(*, moved, updated=2, replicas=2, ready=2, observed=4):
    env = [{"name": "KEEPLANE_APP_TLS", "value": "1"}] if moved else []
    return {
        "apiVersion": "apps/v1", "kind": "StatefulSet",
        "metadata": {"name": "pg-gateway", "namespace": "keeplane", "generation": 4},
        "spec": {"replicas": 2, "template": {"spec": {"containers": [
            {"name": "agentgateway"}, {"name": "model-enroller", "env": env}]}}},
        "status": {"observedGeneration": observed, "replicas": replicas,
                   "updatedReplicas": updated, "readyReplicas": ready},
    }


@contextmanager
def cluster(tmp_path, *objects):
    kinds = {"Deployment": "deployments", "StatefulSet": "statefulsets"}
    found = {
        f"/apis/apps/v1/namespaces/keeplane/{kinds[o['kind']]}/{o['metadata']['name']}": o
        for o in objects if o["kind"] in kinds
    }
    rules = "/apis/networking.k8s.io/v1"
    found.update({
        f"{rules}/namespaces/keeplane/networkpolicies/{o['metadata']['name']}": o
        for o in objects if o["kind"] == "NetworkPolicy"
    })
    discovery = {
        "/version": {"major": "1", "minor": "33", "gitVersion": "v1.33.0"},
        "/api": {"kind": "APIVersions", "versions": ["v1"]},
        "/api/v1": {"kind": "APIResourceList", "groupVersion": "v1", "resources": []},
        "/apis": {"kind": "APIGroupList", "groups": [{"name": "apps", "versions": [
            {"groupVersion": "apps/v1", "version": "v1"}],
            "preferredVersion": {"groupVersion": "apps/v1", "version": "v1"}},
            {"name": "networking.k8s.io", "versions": [
                {"groupVersion": "networking.k8s.io/v1", "version": "v1"}],
             "preferredVersion": {"groupVersion": "networking.k8s.io/v1", "version": "v1"}}]},
        rules: {"kind": "APIResourceList", "groupVersion": "networking.k8s.io/v1",
                "resources": [{"name": "networkpolicies", "kind": "NetworkPolicy",
                               "namespaced": True, "verbs": ["get", "list"]}]},
        "/apis/apps/v1": {"kind": "APIResourceList", "groupVersion": "apps/v1",
                          "resources": [
                              {"name": name, "kind": kind, "namespaced": True,
                               "verbs": ["get", "list"]} for kind, name in kinds.items()]},
    }
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            body = discovery.get(path) or found.get(path)
            if "/namespaces/" in path:
                asked.append(path)
            status = 200 if body else 404
            payload = json.dumps(body or {
                "kind": "Status", "apiVersion": "v1", "status": "Failure",
                "reason": "NotFound", "code": 404}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = tmp_path / "kubeconfig"
    config.write_text(json.dumps({
        "apiVersion": "v1", "kind": "Config", "current-context": "stand-in",
        "clusters": [{"name": "stand-in", "cluster": {
            "server": f"http://127.0.0.1:{server.server_address[1]}"}}],
        "users": [{"name": "stand-in", "user": {}}],
        "contexts": [{"name": "stand-in", "context": {
            "cluster": "stand-in", "user": "stand-in"}}],
    }))
    try:
        yield ["--dry-run=server", "--kubeconfig", str(config)], asked
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("app", [
    deployment(label=False), deployment(updated=1), deployment(replicas=3),
    deployment(observed=2),
])
def test_al_11_with_a_cluster_the_calls_wait_for_the_app_to_roll_out(make, tmp_path, app):
    with cluster(tmp_path, app, statefulset(moved=False)) as (args, asked):
        refused(make(values(CALLS), *args), "does not serve the TLS port on every pod yet",
                "rollout status deployment/pg-app")
    assert any(path.endswith("/deployments/pg-app") for path in asked)


def test_al_11_with_a_cluster_a_rolled_out_app_and_moved_copies_render(make, tmp_path):
    with cluster(tmp_path, deployment(), statefulset(moved=False)) as (args, asked):
        documents(make(values(CALLS), *args))
    assert asked
    # Copies already on TLS are not held back, so a broken rollout can be repaired.
    with cluster(tmp_path, deployment(updated=0), statefulset(moved=True)) as (args, _):
        documents(make(values(CALLS), *args))


def test_al_11_the_first_upgrade_asks_only_whether_the_port_is_closed(make, tmp_path):
    with cluster(tmp_path, deployment(label=False)) as (args, asked):
        documents(make(values(LINK), *args))
    # The copies are asked about only when the calls are to move or the port to close.
    assert {path for path in asked if "/apis/apps/" in path} == {
        "/apis/apps/v1/namespaces/keeplane/deployments/pg-app"}


def test_al_12_without_a_cluster_it_renders(make):
    assert re.search(r"pg-app-tls\.keeplane\.svc:3443", make(values(CALLS)).stdout)


def test_al_13_the_notes_say_what_to_confirm_and_how_to_go_back(make, tmp_path):
    # `helm template` prints no NOTES: a copy of the chart renders them.
    copied = tmp_path / "chart"
    shutil.copytree(ROOT / shape.CHART, copied)
    (copied / "templates/notes-under-test.yaml").write_text(
        'notes: {{ include (print $.Template.BasePath "/NOTES.txt") . | quote }}\n')

    def notes(content):
        path = tmp_path / "notes.json"
        path.write_text(json.dumps(content))
        result = shape.run("template", "pg", str(copied), "--namespace", "keeplane",
                           "-f", str(path), "--show-only", "templates/notes-under-test.yaml")
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout.split("notes: ", 1)[1].strip())

    assert notes(values()) == ""
    first, second = notes(values(LINK)), notes(values(CALLS))
    assert "kubectl -n keeplane rollout status deployment/pg-app" in first
    assert "rollout status deployment/pg-app" in second
    assert CHECK in second and "Port 3000 stays open to them" in second
    third = notes(values(CLOSE))
    assert "Port 3000 is closed to the gateway" in third and CHECK not in third
    assert "rendered without the cluster" in third
    assert "first upgrade with closePlainPort=false alone" in third
    assert "one step at a time" in second and "helm rollback" in second
    guide = (ROOT / "docs/guide/certificate-operations.md").read_text()
    for text in (second, guide):
        assert (
            "Do not go back to 0.1.2 or earlier with helm rollback alone: its gateway "
            "does not start on a database this release has used."
        ) in " ".join(text.replace("`", "").split())


@pytest.mark.parametrize("link", [None, LINK, CALLS])
def test_al_14_not_set_null_and_false_render_the_same(make, link):
    unset = documents(make(values(link, closed=True)))
    for value in (None, False):
        given = {**(link or {}), "closePlainPort": value}
        assert documents(make(values(given, closed=True))) == unset, value


def test_al_15_closing_adds_the_setting_and_takes_3000_from_the_gateway_rules(make):
    before, after = make(values(CALLS, closed=True)), make(values(CLOSE, closed=True))
    old, new = documents(before), documents(after)
    assert changed(old, new) == {
        ("Deployment", "pg-app"), ("NetworkPolicy", "pg-app-ingress"),
        ("NetworkPolicy", "pg-gateway-egress")}
    setting = [line.strip() for line in new[("Deployment", "pg-app")].splitlines()]
    at = setting.index("- name: KEEPLANE_APP_TLS_CLOSE_PLAIN")
    assert setting[at + 1] == 'value: "1"'
    del setting[at:at + 2]
    assert setting == [line.strip() for line in old[("Deployment", "pg-app")].splitlines()]
    was = policies.policies(policies.rendered(before))
    now = policies.policies(policies.rendered(after))
    for name, rules in (("pg-app-ingress", "ingress"), ("pg-gateway-egress", "egress")):
        expected = was[name]["spec"]
        app_rule = [rule for rule in expected[rules]
                    if 3443 in [int(port["port"]) for port in rule["ports"]]]
        assert len(app_rule) == 1
        app_rule[0]["ports"] = [
            port for port in app_rule[0]["ports"] if int(port["port"]) != 3000]
        assert now[name]["spec"] == expected, name
    # The public entry keeps the plain port.
    entry = now["pg-app-ingress"]["spec"]["ingress"][0]
    assert [int(port["port"]) for port in entry["ports"]] == [3000]


@pytest.mark.parametrize("link", [{**LINK, "closePlainPort": True},
                                  {"closePlainPort": True}])
def test_al_16_closing_needs_the_calls_over_tls(make, link):
    refused(make(values(link)), "closePlainPort needs gatewayLink.gatewayCalls")


@pytest.mark.parametrize("validation", [[], ["--skip-schema-validation"]])
def test_al_16_the_setting_is_true_or_false(make, validation):
    result = make(values({**CALLS, "closePlainPort": "true"}), *validation)
    assert result.returncode != 0 and "closePlainPort" in result.stderr


@pytest.mark.parametrize("copies", [
    statefulset(moved=False), statefulset(moved=True, updated=1),
    statefulset(moved=True, replicas=3), statefulset(moved=True, ready=1),
    statefulset(moved=True, observed=3),
])
def test_al_17_a_first_closing_waits_for_every_copy(make, tmp_path, copies):
    with cluster(tmp_path, deployment(), copies) as (args, _):
        refused(make(values(CLOSE), *args), "every gateway copy has been replaced",
                "rollout status statefulset/pg-gateway")


def test_al_17_a_first_closing_of_moved_and_ready_copies_renders(make, tmp_path):
    with cluster(tmp_path, deployment(), statefulset(moved=True)) as (args, asked):
        documents(make(values(CLOSE), *args))
    assert any(path.endswith("/statefulsets/pg-gateway") for path in asked)


def test_al_18_a_closed_release_is_not_held_back(make, tmp_path):
    broken = statefulset(moved=True, updated=0, ready=0)
    with cluster(tmp_path, deployment(closed=True, updated=0), broken) as (args, _):
        documents(make(values(CLOSE), *args))
        documents(make(values({**CALLS, "closePlainPort": False}), *args))


@pytest.mark.parametrize("link", [None, LINK, CALLS, {**CALLS, "closePlainPort": None}])
def test_al_18_a_closed_release_is_not_opened_by_a_missing_value(make, tmp_path, link):
    with cluster(tmp_path, deployment(closed=True), statefulset(moved=True)) as (args, _):
        refused(make(values(link), *args), "closePlainPort is not set",
                "true to stay closed", "false to open port 3000")


def test_al_19_on_install_only_the_static_refusal_applies(make, tmp_path):
    with cluster(tmp_path) as (args, _):
        documents(make(values(CLOSE), *args))
        refused(make(values({**LINK, "closePlainPort": True}), *args),
                "closePlainPort needs gatewayLink.gatewayCalls")


@pytest.mark.parametrize("link", [LINK, CALLS, CLOSE])
def test_al_20_the_readiness_check_gets_three_seconds_with_the_link_on(make, link):
    app = documents(make(values(link, closed=True)))[("Deployment", "pg-app")]
    readiness, liveness = app.split("readinessProbe:")[1].split("livenessProbe:")
    assert "timeoutSeconds: 3\n" in readiness and "timeoutSeconds" not in liveness
    assert app.count("timeoutSeconds") == 1
    unset = documents(make(values(closed=True)))[("Deployment", "pg-app")]
    assert "timeoutSeconds" not in unset
