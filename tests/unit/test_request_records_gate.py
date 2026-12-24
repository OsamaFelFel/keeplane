"""When request records are on. Cases RR-06 in request-records-cases.md."""

import secrets

import pytest
from django.test import override_settings
from request_records import gate


def write(path, text):
    path.write_text(text + "\n")
    return str(path)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Every condition met; each test breaks one."""
    keys = {name: secrets.token_urlsafe(32)
            for name in ("record", "callback", "runtime", "admin")}
    files = {name: write(tmp_path / name, key) for name, key in keys.items()}
    environ = {
        gate.ON: "1",
        "KEEPLANE_APP_TLS": "1",
        "KEEPLANE_APP_TLS_CLOSE_PLAIN": "1",
        gate.CREDENTIAL_FILE: files["record"],
        "GATEWAY_RUNTIME_KEY_FILE": files["runtime"],
        "GATEWAY_ADMIN_KEY_FILE": files["admin"],
        "KEEPLANE_APP_TLS_CA_FILE": write(tmp_path / "ca.pem", "made-up authority"),
    }
    ports = {"plain": "closed", "listener": None}
    monkeypatch.setattr(gate, "plain_runtime_answer", lambda port, timeout: ports["plain"])
    monkeypatch.setattr(
        gate, "listener_presents",
        lambda port, name, ca, timeout: (ports["listener"], None),
    )
    now = [1000.0]

    def built():
        made = gate.Gate(
            environ, lambda: gate.ports_answer(environ, 3443), clock=lambda: now[0]
        )
        made.refresh()
        return made

    with override_settings(
        RUNTIME_AUTHORIZER_KEY_FILE=files["callback"], GUARD_STATUS_CHECK=False
    ):
        yield type("Setup", (), dict(
            environ=environ, files=files, keys=keys, ports=ports, now=now,
            built=staticmethod(built),
        ))


def test_rr_06_open_when_everything_holds(setup):
    assert setup.built().open()
    setup.environ["GATEWAY_MODE"] = "managed"
    assert setup.built().open()
    # A process given no runtime or admin key has none to compare with.
    del setup.environ["GATEWAY_RUNTIME_KEY_FILE"], setup.environ["GATEWAY_ADMIN_KEY_FILE"]
    assert setup.built().open()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("KEEPLANE_APP_TLS", None),
        ("KEEPLANE_APP_TLS", "true"),
        ("KEEPLANE_APP_TLS_CLOSE_PLAIN", None),
        ("KEEPLANE_APP_TLS_CLOSE_PLAIN", "0"),
        ("GATEWAY_MODE", "existing"),
        ("GATEWAY_MODE", "Managed"),
        ("GATEWAY_MODE", ""),
        ("GATEWAY_COPY_URLS", "http://gateway-0:4000"),
        ("GATEWAY_COPY_URLS", ""),
        ("KUBERNETES_SERVICE_HOST", "10.0.0.1"),
    ],
)
def test_rr_06_a_setting_of_this_process_keeps_records_off(setup, name, value):
    if value is None:
        del setup.environ[name]
    else:
        setup.environ[name] = value
    made = setup.built()
    assert made.refused and not made.open()


def test_rr_06_per_copy_checks_keep_records_off(setup):
    with override_settings(GUARD_STATUS_CHECK=True):
        assert not setup.built().open()


@pytest.mark.parametrize(
    "case",
    ["no setting", "missing", "short", "not text", "relative", "callback",
     "runtime", "admin", "callback gone", "runtime unreadable"],
)
def test_rr_06_without_a_credential_of_its_own_records_are_off(setup, case, tmp_path):
    record = setup.files["record"]
    if case == "no setting":
        del setup.environ[gate.CREDENTIAL_FILE]
    elif case == "missing":
        setup.environ[gate.CREDENTIAL_FILE] = str(tmp_path / "gone")
    elif case == "short":
        write(tmp_path / "record", "a" * 31)
    elif case == "not text":
        write(tmp_path / "record", "a" * 40 + " b")
    elif case == "relative":
        setup.environ[gate.CREDENTIAL_FILE] = "record"
    elif case in ("callback", "runtime", "admin"):
        write(tmp_path / "record", setup.keys[case])
    elif case == "callback gone":
        (tmp_path / "callback").unlink()
    else:
        (tmp_path / "runtime").unlink()
    assert gate.credential(setup.environ) is None, record
    assert not setup.built().open()


def test_rr_06_the_credential_is_read_for_each_use(setup, tmp_path):
    made = setup.built()
    assert made.open()
    (tmp_path / "record").unlink()
    assert not made.open()


@pytest.mark.parametrize("answer", ["open", None])
def test_rr_06_port_3000_not_closed_keeps_records_off(setup, answer):
    setup.ports["plain"] = answer
    assert not setup.built().open()


@pytest.mark.parametrize(
    "problem",
    ["listener_not_answering", "other_authority", "wrong_name", "authority_unreadable"],
)
def test_rr_06_each_problem_of_the_listener_keeps_records_off(setup, problem):
    setup.ports["listener"] = problem
    assert not setup.built().open()


@pytest.mark.parametrize("case", ["unset", "missing", "empty"])
def test_rr_06_without_the_authoritys_certificate_records_are_off(setup, case, tmp_path):
    if case == "unset":
        del setup.environ["KEEPLANE_APP_TLS_CA_FILE"]
    elif case == "missing":
        (tmp_path / "ca.pem").unlink()
    else:
        (tmp_path / "ca.pem").write_text("")
    assert not setup.built().open()


def test_rr_06_a_read_lasts_60_seconds_and_no_request_reads(setup):
    asked = []
    made = gate.Gate(
        setup.environ, lambda: asked.append(1) or True, clock=lambda: setup.now[0]
    )
    assert not made.open()  # not read yet
    made.refresh()
    for after, expected in ((0, True), (60, True), (60.1, False)):
        setup.now[0] = 1000.0 + after
        assert made.open() is expected, after
    assert asked == [1]


def test_rr_06_a_read_that_raises_is_not_known(setup):
    answers = [True]

    def ask():
        if not answers:
            raise ValueError("CANARY")
        return answers.pop()

    made = gate.Gate(setup.environ, ask, clock=lambda: setup.now[0])
    made.refresh()
    assert made.open()
    made.refresh()
    assert not made.open()


def test_rr_06_ports_are_asked_only_while_the_other_conditions_hold(setup, tmp_path):
    asked = []
    setup.environ["KEEPLANE_APP_TLS_CLOSE_PLAIN"] = "0"
    gate.Gate(setup.environ, lambda: asked.append(1)).refresh()
    setup.environ["KEEPLANE_APP_TLS_CLOSE_PLAIN"] = "1"
    (tmp_path / "record").unlink()
    gate.Gate(setup.environ, lambda: asked.append(1)).refresh()
    assert asked == []
