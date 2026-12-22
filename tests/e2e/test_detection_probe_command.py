"""A probe, not a user-story case: what `keeplane code` does with detection on.

Every earlier run named a Public-only model, so each task was treated as
Confidential and refused for that model. This runs the same one-word task by
several routes, each recorded on its own: a Public-only model, a
Confidential-only model, and no model at all (Keeplane picks), the last with
detection off first as the comparison. Each route has its own project. For each
it writes only the exit code, whether the product's sentence appeared in the
command's output, the model call counts, whether the task completed (a stand-in
answered and the command exited 0) and the reasons Audit gives with how many
records each has. No request text, key or token is written. The test asserts
only its own setup: detection is on, recording is on, and the command ran.

It carries the marker `user_story` only so that the docker and kind groups of
tests/run_regression.py do not collect it; it is not on the must-run list and
its name is not test_ee_NN_, so the check ignores it. Only the job
`live-e2e-detection` runs it (marker `detection`).
"""

import json
import re
import tempfile
import uuid
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from tests.e2e import test_developer_journey as journey
from tests.e2e import test_preview_sign_in_live as preview
from tests.e2e.test_user_story_with_models_developer_command import (
    register,
    repo_for,
    set_class,
    task,
)
from tests.fixtures.journey_coder import JourneyCoder
from tests.support.client import Browser
from tests.support.reporting import report_path

pytestmark = [
    pytest.mark.live,
    pytest.mark.docker_only,
    pytest.mark.user_story,
    pytest.mark.detection,
]

REPORT = report_path("detection-probe-cleanup.json")
PROBE = report_path("detection-probe.json")
HELD = re.compile(
    r"held back (by detection|because detection couldn't check it), handled as \w+ \(([^)]*)\)"
)
APPROVALS = {"pub": ("Public",), "conf": ("Confidential",)}


def held_message(model):
    return (
        f"This request is handled as Confidential and {model} isn't approved for "
        "it, so nothing was sent. Run it with a model approved for Confidential, "
        "or ask your admin to approve one."
    )


def recording(admin):
    status, listing, _ = admin.fetch("/api/audit/options")
    assert status == 200, status
    return listing["options"]["held_requests"]


def levels(admin):
    status, listing, _ = admin.fetch("/api/models")
    assert status == 200, status
    return {row["level"]: row for row in listing["levels"]}


def pick_all_levels(admin, model):
    """Send every complexity level to one model (None: Keeplane's own pick)."""
    for level in ("simple", "standard", "complex"):
        status = admin.fetch(
            f"/api/levels/{level}", {"model_id": model}, method="POST"
        )[0]
        assert status == 200, (level, status)
    assert all(
        row["changed_by_admin"] is (model is not None) for row in levels(admin).values()
    )


def detection(admin):
    status, listing, _ = admin.fetch("/api/data-classes")
    assert status == 200, status
    return listing["detection"]


@pytest.fixture(scope="module")
def world():
    reason = preview.unavailable_reason()
    assert reason is None, reason
    binary = journey.runtime_binary()
    assert binary is not None, "KEEPLANE_OPENCODE_V2_BIN must name the pinned runtime"
    install = journey.PREVIEW
    suffix = uuid.uuid4().hex[:8]
    name = {key: f"ee-d-{key}-{suffix}" for key in APPROVALS}
    upstream = {key: f"ee-d-up-{key}-{suffix}" for key in APPROVALS}
    username = f"ee-d-dev-{suffix}"
    secret = uuid.uuid4().hex + uuid.uuid4().hex
    password = install.secret("first-admin-password")
    admin = Browser(install.base)
    state = {"users": [], "models": []}
    failures, held = [], {}
    with (
        tempfile.TemporaryDirectory(prefix="keeplane-ee-det-") as directory,
        JourneyCoder(list(upstream.values()), port=install.runner_port) as coder,
    ):
        root = Path(directory)
        dev = journey.Developer(root / "dev", username, secret, binary, install.base)
        world = SimpleNamespace(
            install=install,
            admin=admin,
            coder=coder,
            name=name,
            upstream=upstream,
            dev=dev,
            suffix=suffix,
            root=root,
            counter=0,
            cache={},
            projects=[],
        )
        try:
            assert admin.login("first-admin", password)[0] == 200
            held["mode"] = admin.fetch("/api/data-classes")[1]["enabled"]
            assert held["mode"] is False, (
                "data classes are off at the start (order rule)"
            )
            before = sorted(
                r["id"]
                for r in admin.fetch("/api/models")[1]["models"]
                if r.get("approved")
            )
            held["models_before"] = sorted(
                r["id"] for r in admin.fetch("/api/models")[1]["models"]
            )
            assert install.settled(preview.settled(len(before)), 300), (
                "The model enroller did not settle before the tests"
            )
            assert (
                admin.fetch("/api/data-classes/mode", {"enabled": True}, method="PUT")[
                    0
                ]
                == 200
            )
            held["detection"] = detection(admin)
            assert held["detection"]["available"] is True, held["detection"]
            assert held["detection"]["enabled"] is False, held["detection"]
            held["recording"] = recording(admin)
            assert held["recording"] is False, (
                "held-back recording is off at the start (order rule)"
            )
            status, row, _ = admin.fetch(
                "/api/users",
                {"username": username, "role": "developer", "password": secret},
                method="POST",
            )
            assert status == 201, status
            state["users"].append(row["id"])
            for key, classes in APPROVALS.items():
                payload = {
                    "name": name[key],
                    "model": upstream[key],
                    "source": "runner",
                    "address": install.runner_address,
                    "approved_classes": list(classes),
                }
                status, result, _ = admin.fetch("/api/models", payload, method="POST")
                assert status == 200, (key, status, result)
                state["models"].append(name[key])
            assert install.settled(
                preview.settled(len(before) + len(state["models"])), 300
            ), "The model enroller did not enroll the models"
            code, out, _ = dev.run("login", "--server", install.base, "--timeout", "60")
            assert code == 0 and out.endswith("Signed in to Keeplane."), out[-200:]
            put = admin.fetch(
                "/api/data-classes/detection",
                {"enabled": True, "class_id": "confidential"},
                method="PUT",
            )[0]
            assert put == 200, put
            assert detection(admin) == {
                "enabled": True,
                "class_id": "confidential",
                "available": True,
            }
            put = admin.fetch(
                "/api/audit/options/held_requests", {"enabled": True}, method="PUT"
            )[0]
            assert put == 200, put
            assert recording(admin) is True
            yield world
        finally:
            try:
                if (dev.profile() / "credential.json").exists() and dev.run("logout")[
                    0
                ]:
                    failures.append("the developer's logout failed")
            except Exception as error:  # noqa: BLE001 - report an incomplete restore.
                failures.append(f"logout raised {type(error).__name__}")
            try:
                back = Browser(install.base)
                assert back.login("first-admin", password)[0] == 200
                if "detection" in held:
                    previous = held["detection"]
                    status = back.fetch(
                        "/api/data-classes/detection",
                        {
                            "enabled": previous["enabled"],
                            "class_id": previous["class_id"],
                        },
                        method="PUT",
                    )[0]
                    if status != 200 or detection(back) != previous:
                        failures.append("detection was not put back")
            except Exception as error:  # noqa: BLE001
                failures.append(f"detection restore raised {type(error).__name__}")
            try:
                back = Browser(install.base)
                assert back.login("first-admin", password)[0] == 200
                if "recording" in held:
                    back.fetch(
                        "/api/audit/options/held_requests",
                        {"enabled": held["recording"]},
                        method="PUT",
                    )
                    if recording(back) != held["recording"]:
                        failures.append("held-back recording was not put back")
            except Exception as error:  # noqa: BLE001
                failures.append(f"recording restore raised {type(error).__name__}")
            try:
                back = Browser(install.base)
                assert back.login("first-admin", password)[0] == 200
                for project in world.projects:
                    current = back.fetch(f"/api/projects/{project}/class")[1] or {}
                    if current.get("data_class"):
                        failures.append("a project class was left set")
                        back.fetch(
                            f"/api/projects/{project}/class",
                            {"class_id": None},
                            method="PUT",
                        )
                for level, row in levels(back).items():
                    if row["changed_by_admin"]:
                        failures.append(f"the {level} level was left changed")
                        back.fetch(
                            f"/api/levels/{level}", {"model_id": None}, method="POST"
                        )
            except Exception as error:  # noqa: BLE001
                failures.append(f"routing restore raised {type(error).__name__}")
            journey.restore(install, password, state, failures)
            try:
                back = Browser(install.base)
                assert back.login("first-admin", password)[0] == 200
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
                left = sorted(r["id"] for r in back.fetch("/api/models")[1]["models"])
                if "models_before" in held and left != held["models_before"]:
                    failures.append(f"models left behind: {left}")
                found = back.fetch("/api/users?search=" + username)[1] or {}
                if username in [r["username"] for r in found.get("users", [])]:
                    failures.append(f"{username} was not removed")
            except Exception as error:  # noqa: BLE001
                failures.append(f"restore check raised {type(error).__name__}")
            REPORT.write_text(
                json.dumps(
                    {
                        "cleanup": failures or "complete",
                        "observed": held.get("observed"),
                    },
                    indent=2,
                )
                + "\n"
            )
        assert failures == [], failures


SENTENCE = "isn't approved for it, so nothing was sent"


def switch_detection(admin, on):
    status = admin.fetch(
        "/api/data-classes/detection",
        {"enabled": on, "class_id": "confidential"},
        method="PUT",
    )[0]
    assert status == 200, status
    assert detection(admin)["enabled"] is on


def one_route(world, label, *arguments, project_class=None):
    """One one-word task in a project of its own; what the probe may keep of it."""
    repo = repo_for(world, world.dev, label)
    register(world, world.dev, repo)
    if project_class:
        set_class(world, repo, project_class)
    try:
        result = task(
            world, world.dev, repo, *arguments, prompt="Reply with the word ok."
        )
    finally:
        if project_class:
            set_class(world, repo, None)
    status, listing, _ = world.admin.fetch(
        "/api/audit/records?"
        + urlencode({"kind": "held_requests", "search": repo.path.name, "page": "1"})
    )
    assert status == 200, status
    reasons = Counter()
    for record in listing["records"]:
        found = HELD.search(record["what"])
        reasons[f"{found.group(1)}, {found.group(2)}" if found else "other"] += 1
    return {
        "exit": result.code,
        "held_sentence": SENTENCE in result.out + result.err,
        "calls": {
            "public_only_model": result.delta["pub"],
            "confidential_only_model": result.delta["conf"],
        },
        "completed": result.code == 0 and result.answers > 0,
        "records": sum(reasons.values()),
        "reasons": dict(reasons),
    }


def attempt(world, name, *arguments, **options):
    """A route that cannot be run is recorded as such; the others still run."""
    try:
        return one_route(world, name, *arguments, **options)
    except Exception as error:  # noqa: BLE001 - keep the other routes.
        return {"ran": False, "error": type(error).__name__}


def test_probe_what_a_task_does_by_each_route(world):
    assert detection(world.admin)["enabled"] is True
    assert recording(world.admin) is True
    probe = {"detection_off": {}, "detection_on": {}, "pick_is_public_only": {}}
    # The comparison first: detection off, no model named, a clean one-word task.
    switch_detection(world.admin, False)
    try:
        probe["detection_off"]["no_model_no_class"] = attempt(world, "off-free")
        probe["detection_off"]["no_model_class_confidential"] = attempt(
            world, "off-conf", project_class="confidential"
        )
        # Keeplane's pick is the Public-only model: every level is sent to it
        # through the admin API (as the routing tests do), then put back.
        pick_all_levels(world.admin, world.name["pub"])
        try:
            probe["pick_is_public_only"]["detection_off"] = attempt(world, "pick-off")
            switch_detection(world.admin, True)
            probe["pick_is_public_only"]["detection_on"] = attempt(world, "pick-on")
        finally:
            pick_all_levels(world.admin, None)
    finally:
        switch_detection(world.admin, True)
    assert detection(world.admin)["enabled"] is True
    on = probe["detection_on"]
    on["public_only_model"] = attempt(world, "on-pub", "--model", world.name["pub"])
    on["confidential_only_model"] = attempt(
        world, "on-conf", "--model", world.name["conf"]
    )
    on["no_model_no_class"] = attempt(world, "on-free")
    on["no_model_class_confidential"] = attempt(
        world, "on-class", project_class="confidential"
    )
    assert any(r.get("exit") is not None for r in on.values()), "the command ran"
    PROBE.write_text(json.dumps(probe, indent=2) + "\n")
    print("detection probe:", PROBE.read_text())
