"""What the model enroller's loop reports after each pass.

Cases ER-01 to ER-11 in enroller-reports-cases.md (issue #253). The loop is
driven with a fake enroller that returns set results, and stops on the sleep
after the last one; nothing is enrolled and no gateway or database is used.
"""

from http.client import BadStatusLine, IncompleteRead
from io import BytesIO, StringIO
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest
from django.core.management import load_command_class
from django.core.management.base import CommandError, OutputWrapper
from integrations.gateway.agentgateway import applied
from integrations.gateway.agentgateway.runtime_config import (
    RuntimeInstallationUnavailable,
)
from model_registry import runtime_installation
from model_registry.management.commands import run_model_enroller as command
from model_registry.model_enroller import Enrolment
from model_registry.runtime_installation import AdminAnswerUnusable

from tests.unit.test_applied_gateway import (
    CUT_OFF,
    SENT,
    cut_off_server,
    redirected,
)

HELD = (
    "A model change is waiting for requests already under way to finish. "
    "Changed or removed models stay refused until then."
)
NONE = "No model is enrolled for protected access."


class Stop(Exception):
    pass


def reports(monkeypatch, settings, *results):
    """The lines the loop writes for these passes, in order."""
    passes = list(results)

    class FakeEnroller:
        def __init__(self, *args, **kwargs):
            pass

        def reconcile(self):
            return passes.pop(0)

    def sleep(_seconds):
        if not passes:
            raise Stop

    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    settings.RUNTIME_AUTHORIZER_KEY_FILE = "/installed/callback-key"
    monkeypatch.setattr(command, "DjangoModelEnroller", FakeEnroller)
    monkeypatch.setattr(command, "DjangoRuntimeInstallation", lambda *a, **k: None)
    monkeypatch.setattr(command, "guard_status_recorder", lambda: (None, None))
    monkeypatch.setattr(command.time, "sleep", sleep)
    out = StringIO()
    runner = load_command_class("model_registry", "run_model_enroller")
    runner.stdout = OutputWrapper(out)
    with pytest.raises(Stop):
        runner.handle(
            once=False,
            interval=1.0,
            directory="/installed",
            trusted_file="/installed/trusted.json",
            callback_host="app:3000",
        )
    return out.getvalue().splitlines()


def test_er01_a_hold_that_ends_with_no_models_is_reported(monkeypatch, settings):
    # The issue: models left from before a full reset are removed after the hold.
    lines = reports(
        monkeypatch,
        settings,
        Enrolment("held", ()),
        Enrolment("held", ()),
        Enrolment("unchanged", ()),
        Enrolment("unchanged", ()),
    )
    assert lines == [HELD, NONE]


def test_er02_a_hold_that_ends_by_withdrawing_every_model_is_reported(
    monkeypatch, settings
):
    lines = reports(
        monkeypatch, settings, Enrolment("held", ()), Enrolment("withdrawn", ())
    )
    assert lines == [HELD, NONE]


def test_er03_a_hold_that_ends_with_models_reports_the_count(monkeypatch, settings):
    lines = reports(
        monkeypatch,
        settings,
        Enrolment("held", ()),
        Enrolment("enrolled", ("a", "b")),
        Enrolment("unchanged", ("a", "b")),
    )
    assert lines == [HELD, "Protected access is ready: 2 models are enrolled."]


def test_er04_a_hold_undone_before_it_ends_reports_the_models_kept(
    monkeypatch, settings
):
    # The change was reverted during the hold, so the guard already matches.
    lines = reports(
        monkeypatch,
        settings,
        Enrolment("enrolled", ("a",)),
        Enrolment("held", ()),
        Enrolment("unchanged", ("a",)),
        Enrolment("unchanged", ("a",)),
    )
    assert lines == [
        "Protected access is ready: 1 model is enrolled.",
        HELD,
        "Protected access is up to date: 1 model is enrolled.",
    ]


def test_er05_passes_with_nothing_new_stay_quiet(monkeypatch, settings):
    lines = reports(
        monkeypatch,
        settings,
        Enrolment("unchanged", ()),
        Enrolment("unchanged", ()),
        Enrolment("enrolled", ("a",)),
        Enrolment("unchanged", ("a",)),
        Enrolment("held", ()),
        Enrolment("held", ()),
    )
    assert lines == [NONE, "Protected access is ready: 1 model is enrolled.", HELD]


@pytest.mark.parametrize(
    ("last", "result", "reported"),
    [
        (None, Enrolment("held", ()), True),
        (Enrolment("held", ()), Enrolment("held", ()), False),
        (Enrolment("held", ()), Enrolment("unchanged", ()), True),
        (Enrolment("held", ()), Enrolment("unchanged", ("a",)), True),
        (Enrolment("restoring", ()), Enrolment("restoring", ()), False),
        (Enrolment("restoring", ()), Enrolment("unchanged", ()), True),
        (Enrolment("unchanged", ()), Enrolment("unchanged", ()), False),
        (Enrolment("enrolled", ("a",)), Enrolment("unchanged", ("a",)), False),
        (Enrolment("enrolled", ("a",)), Enrolment("unchanged", ()), True),
    ],
)
def test_er06_which_passes_are_reported(last, result, reported):
    assert command.changed_report(last, result) is reported


def loop(
    monkeypatch,
    settings,
    passes,
    *,
    readable=True,
    copy_name=None,
    failure=None,
    read=None,
):
    """Run the loop over passes, each a result or a failure; what ended it.

    ``read``, when given, is what a failed pass and the check after it call.
    """
    remaining = list(passes)

    class FakeEnroller:
        installation = SimpleNamespace()

        def __init__(self, *args, **kwargs):
            def read_applied():
                if read:
                    read()
                elif not readable:
                    raise (failure or RuntimeInstallationUnavailable)(
                        "synthetic-private-detail"
                    )

            self.installation.read_applied = read_applied

        def reconcile(self):
            result = remaining.pop(0)
            if result is None and read:
                read()
            if result is None:
                raise RuntimeInstallationUnavailable("synthetic-private-detail")
            return result

    def sleep(_seconds):
        if not remaining:
            raise Stop

    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    settings.RUNTIME_AUTHORIZER_KEY_FILE = "/installed/callback-key"
    monkeypatch.setattr(command, "DjangoModelEnroller", FakeEnroller)
    monkeypatch.setattr(command, "DjangoRuntimeInstallation", lambda *a, **k: None)
    monkeypatch.setattr(command, "guard_status_recorder", lambda: (copy_name, None))
    monkeypatch.setattr(command.time, "sleep", sleep)
    runner = load_command_class("model_registry", "run_model_enroller")
    runner.stdout = OutputWrapper(StringIO())
    with pytest.raises((Stop, CommandError)) as ended:
        runner.handle(
            once=False,
            interval=1.0,
            directory="/installed",
            trusted_file="/installed/trusted.json",
            callback_host="app:3000",
        )
    return ended.value, len(passes) - len(remaining)


LIMIT = command.UNREACHABLE_PASSES


def test_er07_passes_that_cannot_reach_the_gateway_end_the_enroller(
    monkeypatch, settings, caplog
):
    ended, ran = loop(monkeypatch, settings, [None] * (LIMIT + 3), readable=False)
    assert isinstance(ended, CommandError) and ran == LIMIT
    assert str(ended) == command.UNREACHABLE
    assert ended.__suppress_context__
    assert "synthetic-private-detail" not in caplog.text


@pytest.mark.parametrize(
    ("passes", "readable", "copy_name"),
    [
        # A pass that succeeds in between starts the count again.
        (
            [None] * (LIMIT - 1) + [Enrolment("unchanged", ())] + [None] * (LIMIT - 1),
            False,
            None,
        ),
        # Failures with the gateway in reach are not this fault.
        ([None] * (LIMIT + 3), True, None),
        # A Kubernetes copy shares its Pod's network: it keeps trying.
        ([None] * (LIMIT + 3), False, "keeplane-gateway-0"),
    ],
    ids=["interrupted", "reachable", "kubernetes"],
)
def test_er08_the_enroller_otherwise_keeps_trying(
    monkeypatch, settings, passes, readable, copy_name
):
    ended, ran = loop(
        monkeypatch, settings, passes, readable=readable, copy_name=copy_name
    )
    assert isinstance(ended, Stop) and ran == len(passes)


def test_er09_an_unusable_answer_is_not_out_of_reach(monkeypatch, settings, caplog):
    # A malformed or over-1 MiB answer: a restart would not cure it.
    ended, ran = loop(
        monkeypatch,
        settings,
        [None] * (LIMIT + 3),
        readable=False,
        failure=AdminAnswerUnusable,
    )
    assert isinstance(ended, Stop) and ran == LIMIT + 3
    assert command.UNUSABLE in caplog.text and command.FAILED in caplog.text
    assert command.UNREACHABLE not in caplog.text
    assert "synthetic-private-detail" not in caplog.text


@pytest.mark.parametrize("path", ["loopback", "private-route"])
@pytest.mark.parametrize("cut", CUT_OFF)
def test_er11_a_cut_off_answer_leaves_the_enroller_in_its_loop(
    monkeypatch, settings, caplog, tmp_path, cut, path
):
    key = tmp_path / "runtime-key"
    key.write_text("k" * 43)
    passes = [None] * (LIMIT + 3)
    with cut_off_server(CUT_OFF[cut]) as (address, seen):
        if path == "loopback":
            redirected(monkeypatch, address)
            read = runtime_installation.local_applied
        else:
            gateway = SimpleNamespace(base_url=address, runtime_key_file=str(key))

            def read():
                applied.read_applied(gateway)

        ended, ran = loop(
            monkeypatch, settings, passes, copy_name="keeplane-gateway-0", read=read
        )
    assert isinstance(ended, Stop) and ran == len(passes)
    assert len(seen) == len(passes)
    assert command.FAILED in caplog.text
    assert SENT.decode() not in caplog.text


class Answered:
    """One answer of the loopback admin service, as ``urlopen`` gives it."""

    def __init__(self, status, kind, body):
        self.status, self.body = status, body
        self.headers = SimpleNamespace(get_content_type=lambda: kind)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.body[:limit]


class CutBody(Answered):
    """An answer whose body stops partway."""

    def read(self, limit):
        raise IncompleteRead(b"private-sent")


@pytest.mark.parametrize(
    ("answer", "unusable"),
    [
        (Answered(200, "application/json", b"{"), True),
        (Answered(200, "application/json", b"[" * (1024 * 1024 + 2)), True),
        (Answered(200, "text/html", b"{}"), True),
        (HTTPError("http://admin.invalid", 500, "no", {}, BytesIO()), True),
        (URLError(ConnectionRefusedError()), False),
        (TimeoutError(), False),
        (BadStatusLine("private-sent"), False),
        (CutBody(200, "application/json", b""), False),
    ],
)
def test_er10_which_admin_answers_count_as_out_of_reach(monkeypatch, answer, unusable):
    def open_(*args, **kwargs):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(
        "integrations.gateway.agentgateway.applied.build_opener",
        lambda *handlers: SimpleNamespace(open=open_),
    )
    with pytest.raises(RuntimeInstallationUnavailable) as refused:
        runtime_installation.local_applied()
    assert isinstance(refused.value, AdminAnswerUnusable) is unusable
