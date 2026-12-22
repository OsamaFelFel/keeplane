"""EE-07, EE-08, EE-14, EE-15, EE-23, EE-29 and EE-30, from the command.

A developer signs in from the `keeplane` command and starts tasks with
`keeplane code` against the live preview. The models are stand-ins on the
runner address (one process that can be made to answer 503 or to refuse a task
as too big, as a provider would) and the preview's cloud-provider fixture for
a model that takes each developer's own key. No real provider is called.

The file name sorts after test_user_story_ee_09_no_models.py on purpose
(`with_models` after `ee_09`): EE-09
needs an install with no models, so it runs first (the order rule in
user-story-cases.md). The seven tests share one set of models, set up by the
module fixture and removed at its end, which also puts back the data-class
mode, the developers and the stand-in, and checks that it did. A removed
model holds the model enroller for about three minutes, so the end of this
module waits for it. EE-23 is the last test so that it reads what Keeplane
sent the runner during all the others.
"""

import json
import re
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from integrations.gateway.agentgateway.runtime_config import RETRY_ATTEMPTS

from components.cli import coding, project_identity
from components.cli.keeplane import SWITCHED
from tests.e2e import test_developer_journey as journey
from tests.e2e import test_preview_sign_in_live as preview
from tests.fixtures.journey_coder import ANSWER, JourneyCoder
from tests.support.client import Browser
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only, pytest.mark.user_story]

REPORT = report_path("user-story-ee-07-to-30.json")
# The gateway sends a request to a model once and retries it twice; the
# product sets the count in integrations/gateway/agentgateway/runtime_config.py
# (RETRY_ATTEMPTS). Every client request the gateway logs for a down model
# therefore shows this many requests at the model and `retry.attempt` of one less.
GATEWAY_ATTEMPTS = RETRY_ATTEMPTS + 1
# A task far past what the stand-in "small context" model takes, and a
# normal one well under it.
LIMIT = 20000
BIG_TASK = "Make the failing test pass. " + ("Background note " + "x" * 80 + "\n") * 700
# The models and the classes each is approved for: two for Public so a task
# has another model to be shown, one each for Internal and Confidential so a
# classed project has no other, and one on each developer's own key.
APPROVALS = {
    "coder": ("Public",),
    "small": ("Public",),
    "inner": ("Internal",),
    "conf": ("Confidential",),
    "own": ("Public",),
}


@pytest.fixture(scope="module")
def world():
    reason = preview.unavailable_reason()
    assert reason is None, reason
    binary = journey.runtime_binary()
    assert binary is not None, "KEEPLANE_OPENCODE_V2_BIN must name the pinned runtime"
    install = journey.PREVIEW
    suffix = uuid.uuid4().hex[:8]
    approvals = APPROVALS
    name = {key: f"ee-{key}-{suffix}" for key in approvals}
    upstream = {key: f"ee-up-{key}-{suffix}" for key in approvals if key != "own"}
    users = {key: f"ee-{key}-dev-{suffix}" for key in ("dev", "other")}
    secrets = {key: uuid.uuid4().hex + uuid.uuid4().hex for key in users}
    password = install.secret("first-admin-password")
    admin = Browser(install.base)
    state = {"users": [], "models": []}
    failures, observed = [], {}
    held = {}
    with (
        tempfile.TemporaryDirectory(prefix="keeplane-ee-dev-") as directory,
        JourneyCoder(list(upstream.values()), port=install.runner_port) as coder,
    ):
        root = Path(directory)
        people = {
            key: journey.Developer(
                root / key, users[key], secrets[key], binary, install.base
            )
            for key in users
        }
        world = SimpleNamespace(
            install=install,
            admin=admin,
            coder=coder,
            name=name,
            upstream=upstream,
            people=people,
            dev=people["dev"],
            other=people["other"],
            suffix=suffix,
            observed=observed,
            root=root,
            counter=0,
            cache={},
            projects=[],
        )
        try:
            assert admin.login("first-admin", password)[0] == 200
            status, listing, _ = admin.fetch("/api/models")
            assert status == 200, status
            before = sorted(r["id"] for r in listing["models"] if r.get("approved"))
            held["models_before"] = sorted(r["id"] for r in listing["models"])
            held["mode"] = admin.fetch("/api/data-classes")[1]["enabled"]
            assert install.settled(preview.settled(len(before)), 300), (
                "The model enroller did not settle before the tests"
            )
            assert (
                admin.fetch("/api/data-classes/mode", {"enabled": True}, method="PUT")[
                    0
                ]
                == 200
            )
            for key, user in users.items():
                status, row, _ = admin.fetch(
                    "/api/users",
                    {"username": user, "role": "developer", "password": secrets[key]},
                    method="POST",
                )
                assert status == 201, status
                state["users"].append(row["id"])
            for key, classes in approvals.items():
                payload = {
                    "name": name[key],
                    "approved_classes": list(classes),
                }
                if key == "own":
                    payload.update(
                        model=journey.OWN_KEY_UPSTREAM,
                        source="openai",
                        key_choice="personal",
                    )
                else:
                    payload.update(
                        model=upstream[key],
                        source="runner",
                        address=install.runner_address,
                    )
                status, result, _ = admin.fetch("/api/models", payload, method="POST")
                assert status == 200, (key, status, result)
                state["models"].append(name[key])
            assert install.settled(
                preview.settled(len(before) + len(state["models"])), 300
            ), "The model enroller did not enroll the models"
            for person in people.values():
                code, out, _ = person.run(
                    "login", "--server", install.base, "--timeout", "60"
                )
                assert code == 0 and out.endswith("Signed in to Keeplane."), out[-200:]
            yield world
        finally:
            for person in people.values():
                signed_in = (person.profile() / "credential.json").exists()
                if signed_in and person.run("logout")[0]:
                    failures.append(f"{person.username} logout failed")
            journey.restore(install, password, state, failures)
            try:
                back = Browser(install.base)
                assert back.login("first-admin", password)[0] == 200
                for project in world.projects:
                    back.fetch(
                        f"/api/projects/{project}/class",
                        {"class_id": None},
                        method="PUT",
                    )
                _, listed, _ = back.fetch("/api/projects?search=" + suffix)
                classed = [
                    row["name"]
                    for row in (listed or {}).get("projects", [])
                    if row.get("data_class")
                ]
                if classed:
                    failures.append(f"projects keep a data class: {classed}")
                if "mode" in held:
                    status = back.fetch(
                        "/api/data-classes/mode",
                        {"enabled": held["mode"]},
                        method="PUT",
                    )[0]
                    if status != 200:
                        failures.append(f"mode restore returned {status}")
                    if back.fetch("/api/data-classes")[1]["enabled"] != held["mode"]:
                        failures.append("the data-class mode was not put back")
                _, after, _ = back.fetch("/api/models")
                left = sorted(r["id"] for r in after["models"])
                if "models_before" in held and left != held["models_before"]:
                    failures.append(f"models left behind: {left}")
                for key, user in users.items():
                    status, found, _ = back.fetch("/api/users?search=" + user)
                    names = [r["username"] for r in (found or {}).get("users", [])]
                    if user in names:
                        failures.append(f"{user} was not removed")
            except Exception as error:  # noqa: BLE001 - report an incomplete restore.
                failures.append(f"restore check raised {type(error).__name__}")
            writes = [
                row
                for row in coder.log
                if row[0] != "GET" and row != ("POST", "/v1/chat/completions")
            ]
            if writes:
                failures.append(f"Keeplane sent the runner: {writes}")
            if "models_before" in held and not install.settled(
                preview.settled(len(before)), 300
            ):
                failures.append("the model enroller did not settle after clean-up")
            REPORT.write_text(
                json.dumps(
                    {"observed": observed, "cleanup": failures or "complete"},
                    indent=2,
                    default=str,
                )
                + "\n"
            )
        assert failures == [], failures


def counts(world):
    return Counter(world.coder.calls)


def delta(world, before):
    after = counts(world)
    return {key: after[up] - before[up] for key, up in world.upstream.items()}


def repo_for(world, person, label):
    """A new sample repo with a remote of its own, so a project of its own."""
    world.counter += 1
    leaf = f"{label}-{world.suffix}"
    remote = f"https://git.example.test/ee/{leaf}.git"
    path = journey.sample_repo(person.home / leaf, remote)
    return SimpleNamespace(
        path=path,
        id=project_identity.remote_project(remote).id,
        name=f"ee/{leaf}",
    )


def register(world, person, repo):
    """The project is known to Keeplane, so an admin can set its class."""
    status, _, _ = Browser(world.install.base).fetch(
        "/api/runtime/projects",
        {"project_id": repo.id, "name": repo.name},
        method="POST",
        csrf=False,
        headers={"Authorization": "Bearer " + person.token()},
    )
    assert status == 200, status
    world.projects.append(repo.id)


def set_class(world, repo, value):
    status, result, _ = world.admin.fetch(
        f"/api/projects/{repo.id}/class", {"class_id": value}, method="PUT"
    )
    assert status == 200, (status, result)


def task(world, person, repo, *arguments, prompt=journey.TASK, watch=None):
    """`keeplane code` in the repo; what it said, and what each stand-in model got."""
    world.coder.target = repo.path / "calc.py"
    before, served = counts(world), world.coder.served()
    seen = len(gateway_lines(world, watch)) if watch else 0
    code, out, err = person.run("code", *arguments, prompt, cwd=repo.path)
    lines = []
    if watch:
        time.sleep(2)  # Let the gateway write the lines of the last request.
        lines = gateway_lines(world, watch)[seen:]
    return SimpleNamespace(
        gateway=lines,
        code=code,
        out=out,
        err=err,
        delta=delta(world, before),
        answers=world.coder.served() - served,
    )


def only(result, key):
    """Whether this stand-in model got every request there was, and some."""
    return result.delta[key] > 0 and all(
        n == 0 for other, n in result.delta.items() if other != key
    )


def gateway_lines(world, key):
    """The guarded gateway's log lines for client requests to one stand-in model."""
    logs = journey.classes.compose(
        "--profile",
        "runtime",
        "logs",
        "--no-color",
        "--no-log-prefix",
        "gateway",
        runtime=True,
        timeout=60,
    )
    assert logs.returncode == 0, "The gateway's log could not be read"
    needle = "gen_ai.request.model=" + world.upstream[key]
    return [
        line
        for line in logs.stdout.splitlines()
        if "listener=keeplane-runtime" in line and needle in line
    ]


def retried_by_the_gateway(result, key):
    """Each client request got GATEWAY_ATTEMPTS requests at the model, all 503.

    The coding runtime sends a failed step again itself (12 sends observed
    with the pinned runtime), so the count at the model is that many client
    requests times the gateway's attempts. Reading the gateway's own lines
    separates the two: the stand-in count must be GATEWAY_ATTEMPTS times the
    number of client requests the gateway logged, and each logged request ended
    on the last attempt with 503.
    """
    lines = result.gateway
    print(f"{key}: {len(lines)} client requests, {result.delta[key]} at the model")
    assert lines, "The gateway logged no request for the model"
    assert result.delta[key] == GATEWAY_ATTEMPTS * len(lines), (
        result.delta,
        len(lines),
    )
    for line in lines:
        assert "http.status=503" in line, line
        assert f"retry.attempt={GATEWAY_ATTEMPTS - 1}" in line, line


def alone_down(world):
    """One task on a Confidential project whose only approved model is down.

    It answers both EE-14's "down, and no other model allowed" and EE-30's "no
    approved model is up", so the runtime's back-off is waited once. The first
    caller runs it; the result is kept whatever the caller then asserts.
    """
    if "alone_down" in world.cache:
        return world.cache["alone_down"]
    dev, coder = world.dev, world.coder
    repo = repo_for(world, dev, "ee30")
    register(world, dev, repo)
    set_class(world, repo, "confidential")
    coder.down = {world.upstream["conf"]}
    cloud_before, _ = cloud(world)
    try:
        result = task(world, dev, repo, watch="conf")
    finally:
        coder.down = set()
        set_class(world, repo, None)
    result.repo = repo
    # Nothing went to the provider fixture either (the own-key model is unapproved).
    result.cloud_moved = cloud(world)[0]["count"] - cloud_before["count"]
    world.cache["alone_down"] = result
    return result


def fixed(repo):
    return (
        (repo.path / "calc.py").read_text() == journey.FIXED
        and journey.changed_files(repo.path) == ["calc.py"]
        and journey.sample_tests_pass(repo.path)
    )


def untouched(repo):
    return journey.changed_files(repo.path) == []


def listed_after(text, lead):
    """The model names the CLI lists after ``lead``, up to the full stop."""
    assert lead in text, text[-600:]
    return text.split(lead, 1)[1].split(".")[0].split(", ")


def cloud(world):
    state = journey.cloud_state(world.install)
    assert state is not None, "The cloud-provider fixture did not answer"
    return state[0], state[1]


def own_key(world, person, repo, key):
    journey.mark_key(world.install, key, "accepted")
    return person.run(
        "keys",
        "set",
        "--model",
        world.name["own"],
        "--key-stdin",
        cwd=repo.path,
        stdin=key + "\n",
    )


def test_ee_07_after_removing_my_key_my_next_tasks_go_to_another_model(world):
    own, dev = world.name["own"], world.dev
    repo = repo_for(world, dev, "ee07")
    keys = ["own-" + uuid.uuid4().hex + uuid.uuid4().hex for _ in range(2)]
    seen = []

    def used(key, before, after):
        return [
            a - b
            for a, b in zip(
                journey.key_calls(after, key), journey.key_calls(before, key)
            )
        ]

    # Given: a model on each developer's own key, and a key the developer added.
    assert journey.key_list_status(dev, repo.path, own) == (0, True, "missing")
    added = own_key(world, dev, repo, keys[0])
    assert added[0] == 0 and json.loads(added[1])["status"] == "added", added
    chosen = dev.run("use", own, cwd=repo.path)
    assert chosen[:2] == (0, SWITCHED.format(model=own)), chosen

    # Their tasks use that key.
    before, _ = cloud(world)
    first = task(world, dev, repo, prompt="Say hello")
    after, raw = cloud(world)
    assert first.code == 0, (first.out[-300:], first.err[-300:])
    assert coding.ANSWERED_BY.format(models=own) in first.err
    assert used(keys[0], before, after)[0] >= 1 and used(keys[0], before, after)[1] == 0
    assert sum(first.delta.values()) == 0

    # When they replace it: their next tasks use the new key.
    replaced = own_key(world, dev, repo, keys[1])
    assert replaced[0] == 0 and json.loads(replaced[1])["status"] == "added"
    before, _ = cloud(world)
    second = task(world, dev, repo, prompt="Say hello")
    after, raw = cloud(world)
    assert second.code == 0, (second.out[-300:], second.err[-300:])
    assert coding.ANSWERED_BY.format(models=own) in second.err
    assert used(keys[1], before, after)[0] >= 1
    assert used(keys[0], before, after) == [0, 0]
    seen += [first.out, first.err, second.out, second.err]

    # When they remove it: their next tasks go to another allowed model.
    removed = dev.run("keys", "remove", "--model", own, cwd=repo.path)
    assert removed[0] == 0 and json.loads(removed[1])["status"] == "missing", removed
    before, _ = cloud(world)
    third = task(world, dev, repo)
    after, raw = cloud(world)
    moved = [key for key, n in third.delta.items() if n]
    seen += [third.out, third.err]
    try:
        assert third.code == 0, (third.out[-300:], third.err[-300:])
        assert len(moved) == 1 and moved[0] != "own", third.delta
        other = world.name[moved[0]]
        assert (
            coding.OWN_KEY_MOVED.format(
                model=own,
                state=coding.OWN_KEY["missing"],
                task="this task",
                other=other,
            )
            in third.err
        )
        assert coding.ANSWERED_BY.format(models=other) in third.err
        assert fixed(repo)
        # Nothing more went to the provider, with either key.
        assert after["count"] == before["count"]
        assert used(keys[1], before, after) == [0, 0]
        assert journey.key_list_status(dev, repo.path, own) == (0, True, "missing")
        # No key was ever shown.
        assert not any(key in text for key in keys for text in seen + [raw])
    finally:
        dev.run("use", "--auto", cwd=repo.path)
    world.observed["EE-07"] = {"moved_to": moved, "own_key_calls": after["count"]}


def test_ee_08_with_no_key_yet_the_task_goes_to_another_model_and_says_why(world):
    own, person = world.name["own"], world.other
    repo = repo_for(world, person, "ee08")
    # Given: a model on each developer's own key, and no key added for it.
    assert journey.key_list_status(person, repo.path, own) == (0, True, "missing")
    chosen = person.run("use", own, cwd=repo.path)
    assert chosen[:2] == (0, SWITCHED.format(model=own)), chosen
    before, _ = cloud(world)
    # When: the task would go to that model.
    result = task(world, person, repo)
    after, _ = cloud(world)
    try:
        # Then: it goes to another allowed model, and the CLI says why.
        assert result.code == 0, (result.out[-300:], result.err[-300:])
        moved = [key for key, n in result.delta.items() if n]
        assert len(moved) == 1 and moved[0] != "own", result.delta
        other = world.name[moved[0]]
        assert (
            coding.OWN_KEY_MOVED.format(
                model=own,
                state=coding.OWN_KEY["missing"],
                task="this task",
                other=other,
            )
            in result.err
        )
        assert coding.ANSWERED_BY.format(models=other) in result.err
        assert after["count"] == before["count"], "The provider was sent a request"
        assert fixed(repo)
        world.observed["EE-08"] = {"moved_to": moved}
    finally:
        person.run("use", "--auto", cwd=repo.path)


def test_ee_14_a_down_model_is_retried_then_the_developer_is_told(world):
    coder, dev = world.coder, world.dev
    small, main = world.upstream["small"], world.upstream["coder"]

    # A model is down: retried, then told, shown the others, never switched.
    repo = repo_for(world, dev, "ee14a")
    coder.down = {small}
    try:
        down = task(world, dev, repo, "--model", world.name["small"], watch="small")
    finally:
        coder.down = set()
    assert down.code != 0, down.out[-300:]
    lead = coding.STOPPED["down"].format(model=world.name["small"]) + (
        coding.SWITCH["down"] + ": "
    )
    shown = listed_after(down.err, lead)
    assert world.name["coder"] in shown, shown
    assert world.name["small"] not in shown and set(shown) <= set(world.name.values())
    retried_by_the_gateway(down, "small")
    assert all(n == 0 for key, n in down.delta.items() if key != "small"), down.delta
    assert untouched(repo)

    # The model answers on a retry: the developer gets the answer as usual.
    repo_b = repo_for(world, dev, "ee14b")
    coder.flaky = {main: 1}
    try:
        retried = task(
            world, dev, repo_b, "--model", world.name["coder"], watch="coder"
        )
    finally:
        left, coder.flaky = coder.flaky[main], {}
    assert left == 0, "The model never answered 503"
    assert retried.code == 0, (retried.out[-300:], retried.err[-300:])
    assert ANSWER in retried.out and fixed(repo_b)
    assert "unavailable right now" not in retried.err
    assert coding.ANSWERED_BY.format(models=world.name["coder"]) in retried.err
    assert only(retried, "coder") and retried.delta["coder"] == retried.answers + 1
    # The gateway logged one client request per answer: the failed request was
    # retried by the gateway, not sent again by the runtime.
    print(
        f"coder: {len(retried.gateway)} client requests, "
        f"{retried.delta['coder']} at the model, {retried.answers} answers"
    )
    assert len(retried.gateway) == retried.answers, retried.gateway

    # Down, and no other model allowed for the project (the task EE-30 reads too).
    stopped = alone_down(world)
    assert stopped.code != 0, stopped.out[-300:]
    assert (
        coding.NO_OTHER_MODEL["down"].format(model=world.name["conf"]) in stopped.err
    ), stopped.err[-500:]
    retried_by_the_gateway(stopped, "conf")
    assert only(stopped, "conf")
    assert untouched(stopped.repo)
    world.observed["EE-14"] = {
        "down_calls": down.delta["small"],
        "no_other_calls": stopped.delta["conf"],
        "alternatives_shown": shown,
    }


def test_ee_15_a_task_too_big_for_its_model_is_stopped_and_the_developer_told(world):
    coder, dev = world.coder, world.dev
    small = world.upstream["small"]

    # A task too big for the chosen model: it stops; the others are listed.
    repo = repo_for(world, dev, "ee15a")
    coder.limit = {small: LIMIT}
    try:
        big = task(world, dev, repo, "--model", world.name["small"], prompt=BIG_TASK)
        assert big.code != 0, big.out[-300:]
        lead = coding.STOPPED["too_big"].format(model=world.name["small"]) + (
            coding.SWITCH["too_big"] + ": "
        )
        shown = listed_after(big.err, lead)
        assert world.name["coder"] in shown, shown
        assert world.name["small"] not in shown
        assert big.delta["small"] >= 1, big.delta
        assert all(n == 0 for key, n in big.delta.items() if key != "small")
        assert untouched(repo)
        # The same model takes a task that fits: it was the size that stopped it.
        fits = task(world, dev, repo, "--model", world.name["small"])
        assert fits.code == 0, (fits.out[-300:], fits.err[-300:])
        assert fixed(repo)
    finally:
        coder.limit = {}

    # Too big, and no other model allowed for the project.
    repo_b = repo_for(world, dev, "ee15b")
    register(world, dev, repo_b)
    set_class(world, repo_b, "internal")
    coder.limit = {world.upstream["inner"]: LIMIT}
    try:
        alone = task(world, dev, repo_b, prompt=BIG_TASK)
    finally:
        coder.limit = {}
        set_class(world, repo_b, None)
    assert alone.code != 0, alone.out[-300:]
    assert (
        coding.NO_OTHER_MODEL["too_big"].format(model=world.name["inner"]) in alone.err
    ), alone.err[-500:]
    assert only(alone, "inner")
    assert untouched(repo_b)
    world.observed["EE-15"] = {
        "too_big_calls": big.delta["small"],
        "alternatives_shown": shown,
    }


def test_ee_29_a_classed_projects_work_goes_only_to_models_approved_for_it(world):
    dev = world.dev
    repo = repo_for(world, dev, "ee29")
    register(world, dev, repo)
    # Given: a project with the Confidential class; one model is approved for
    # it, others are not and are up.
    set_class(world, repo, "confidential")
    try:
        listed = dev.run("models", cwd=repo.path)
        assert listed[0] == 0, listed
        ids = {row["id"] for row in json.loads(listed[1])["models"]}
        assert ids == {world.name["conf"]}, ids
        # When: the repo's own settings point to a model of another class.
        (repo.path / "opencode.json").write_text(
            json.dumps(
                {
                    "$schema": "https://opencode.ai/config.json",
                    "model": "keeplane/" + world.name["coder"],
                }
            )
        )
        result = task(world, dev, repo)
        refused = task(world, dev, repo, "--model", world.name["coder"], prompt="x")
    finally:
        set_class(world, repo, None)
    # Then: each task goes only to the approved model.
    assert result.code == 0, (result.out[-300:], result.err[-300:])
    assert only(result, "conf") and result.delta["conf"] >= 3, result.delta
    assert coding.ANSWERED_BY.format(models=world.name["conf"]) in result.err
    assert fixed(repo)
    assert refused.code != 0 and coding.NOT_ALLOWED in refused.err, refused.err
    assert sum(refused.delta.values()) == 0
    world.observed["EE-29"] = {"models_listed": sorted(ids), "calls": result.delta}


def test_ee_30_with_no_approved_model_up_the_task_stops_and_nothing_goes_elsewhere(
    world,
):
    # Given: the only model approved for the class is down; unapproved ones are up.
    result = alone_down(world)
    # Then: the task stops with a clear message and nothing went elsewhere.
    assert result.code != 0, result.out[-300:]
    assert (
        coding.NO_OTHER_MODEL["down"].format(model=world.name["conf"]) in result.err
    ), result.err[-500:]
    retried_by_the_gateway(result, "conf")
    assert only(result, "conf") and result.cloud_moved == 0
    assert untouched(result.repo)
    world.observed["EE-30"] = {"calls": result.delta}


def test_ee_23_keeplane_only_reads_from_and_sends_tasks_to_the_local_runner(world):
    dev, coder = world.dev, world.coder
    repo = repo_for(world, dev, "ee23")
    before = len(coder.log)
    # When: Keeplane routes work to the runner.
    result = task(world, dev, repo, "--model", world.name["coder"])
    assert result.code == 0, (result.out[-300:], result.err[-300:])
    assert fixed(repo)
    # Then: of everything it sent the runner since the start of this module
    # (adding, enrolling and every task of the tests before this one), the
    # only requests that are not reads are the tasks themselves.
    log = list(coder.log)
    chats = [row for row in log if row == ("POST", "/v1/chat/completions")]
    others = [row for row in log if row[0] != "GET" and row not in chats]
    assert len(log) > before and chats
    assert others == [], others
    reads = sorted({path for method, path in log if method == "GET"})
    assert all(re.match(r"^/[\w./-]*$", path) for path in reads), reads
    world.observed["EE-23"] = {"chat_requests": len(chats), "reads": reads}
