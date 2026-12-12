"""Task 015-05: stored answers for exact repeats in CI (ADR 034 section 6).

Cases: tests/unit/caching-settings-cases.md.
"""

import http.client
import json
import os
import stat
import subprocess
import uuid
from urllib.parse import urlsplit

import pytest

from components.cli import answer_store, opencode_adapter, usage_relay
from tests.unit import test_cli_usage as base
from tests.unit.test_cli_project_profile import code, connected, runtime  # noqa: F401

GRANT, Gateway = base.GRANT, base.Gateway
gateway = base.gateway
PROJECT = str(uuid.uuid4())


def git(repo, *arguments):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(repo), *arguments],
        check=True, capture_output=True,
    )


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-q")
    (folder / "a.txt").write_text("one\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "first")
    return folder


@pytest.fixture
def store(tmp_path, repo):
    return answer_store.Store(tmp_path / "answers", PROJECT, repo)


def ask(relay, prompt="x", model="coder", stream=True, path="/chat/completions"):
    """One request; the status, the answer's bytes and its content type."""
    url = urlsplit(relay.url)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    body = json.dumps(
        {"model": model, "stream": stream, "messages": [{"role": "user", "content": prompt}]}
    ).encode()
    connection.request(
        "POST", url.path + path, body,
        {"Authorization": "Bearer " + GRANT, "Content-Type": "application/json"},
    )
    answer = connection.getresponse()
    data = answer.read()
    kind = answer.getheader("Content-Type")
    connection.close()
    return answer.status, data, kind


def test_sa_01_a_repeat_is_replayed_and_calls_no_model(gateway, store):
    Gateway.mode = "whole"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        first = ask(relay, stream=False)
        assert len(Gateway.seen) == 1
        second = ask(relay, stream=False)
    assert len(Gateway.seen) == 1  # the model was not called again
    assert second == first and first[2] == "application/json"
    row = relay.usage()["coder"]
    # One request, its tokens counted once; the replay counted as a stored answer.
    assert (row["requests"], row["input_tokens"], row["output_tokens"]) == (1, 10, 5)
    assert row["stored_answer_hits"] == 1
    assert (row["saved_input_tokens"], row["saved_output_tokens"]) == (10, 5)


def test_sa_02_a_streamed_answer_is_replayed_byte_for_byte(gateway, store):
    Gateway.mode = "stream"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        first = ask(relay)
        second = ask(relay)
    assert len(Gateway.seen) == 1
    assert second == first and first[2] == "text/event-stream"
    assert first[1].endswith(b"data: [DONE]\n\n")
    assert relay.usage()["coder"]["stored_answer_hits"] == 1


def test_sa_03_a_one_byte_change_misses(gateway, store):
    Gateway.mode = "whole"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay, "Fix the bug.")
        ask(relay, "Fix the bud.")
        ask(relay, "Fix the bug.", model="reviewer")
        ask(relay, "Fix the bug.", path="/other/completions")
        ask(relay, "Fix the bug.", stream=False)  # the same words, another request
    assert len(Gateway.seen) == 5
    assert "stored_answer_hits" not in relay.usage()["coder"]


def test_sa_04_a_new_commit_or_a_changed_file_misses(gateway, store, repo):
    Gateway.mode = "whole"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)
        assert len(Gateway.seen) == 1
        (repo / "a.txt").write_text("two\n")  # an edit in the working tree
        ask(relay)
        assert len(Gateway.seen) == 2
        ask(relay)  # the same edit again: a hit
        assert len(Gateway.seen) == 2
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "second")  # a new commit
        ask(relay)
        assert len(Gateway.seen) == 3
        (repo / "new.txt").write_text("x")  # an untracked file
        ask(relay)
        assert len(Gateway.seen) == 4


def test_sa_05_only_a_successful_answer_is_kept(gateway, store):
    Gateway.mode = "refuse"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        assert ask(relay)[0] == 401
        assert ask(relay)[0] == 401
    assert len(Gateway.seen) == 2
    assert [p for p in store.folder.iterdir()] == []


def test_sa_06_entries_are_private_and_last_thirty_days(gateway, store, tmp_path):
    Gateway.mode = "whole"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)
    assert stat.S_IMODE(store.folder.stat().st_mode) == 0o700
    files = sorted(store.folder.iterdir())
    assert len(files) == 2 and {f.suffix for f in files} == {".body", ".json"}
    assert all(stat.S_IMODE(f.stat().st_mode) == 0o600 for f in files)
    old = store.clock() - answer_store.MAX_AGE - 10
    for entry in files:
        os.utime(entry, (old, old))
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)  # too old: the model is called again
    assert len(Gateway.seen) == 2
    # Opening the store removes entries past 30 days.
    for entry in store.folder.iterdir():
        os.utime(entry, (old, old))
    answer_store.Store(store.folder, PROJECT, store.repo)
    assert list(store.folder.iterdir()) == []


def test_sa_07_without_the_switch_nothing_is_kept(gateway, tmp_path):
    Gateway.mode = "whole"
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        ask(relay)
        ask(relay)
    assert len(Gateway.seen) == 2
    assert not (tmp_path / "answers").exists()


def test_sa_08_other_methods_and_other_projects_do_not_share(gateway, store, tmp_path, repo):
    Gateway.mode = "whole"
    other = answer_store.Store(store.folder, str(uuid.uuid4()), repo)
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=other) as relay:
        ask(relay)
    assert len(Gateway.seen) == 2


def test_sa_09_no_git_means_no_key_and_nothing_is_kept(gateway, tmp_path):
    Gateway.mode = "whole"
    plain = tmp_path / "plain"
    plain.mkdir()
    store = answer_store.Store(tmp_path / "answers", PROJECT, plain)
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)
        ask(relay)
    assert len(Gateway.seen) == 2 and list(store.folder.iterdir()) == []


# --- which use cases may store, and the folder -----------------------------------


@pytest.mark.parametrize("case", ["coding", "chat"])
def test_sa_10_coding_and_chat_refuse_the_store(case, tmp_path, repo):
    with pytest.raises(answer_store.StoreError, match="CI use case only"):
        answer_store.open_store(case, PROJECT, repo, {"KEEPLANE_ANSWER_STORE": str(tmp_path / "s")})


def test_sa_11_ci_needs_the_folder(tmp_path, repo):
    with pytest.raises(answer_store.StoreError, match="KEEPLANE_ANSWER_STORE"):
        answer_store.open_store("ci", PROJECT, repo, {})
    store = answer_store.open_store("ci", PROJECT, repo, {"KEEPLANE_ANSWER_STORE": str(tmp_path / "s")})
    assert store.folder.is_dir()


def test_sa_12_a_linked_folder_is_refused(tmp_path, repo):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    with pytest.raises(answer_store.StoreError):
        answer_store.Store(tmp_path / "link", PROJECT, repo)


def test_sa_20_a_folder_inside_the_repo_must_be_ignored(tmp_path, repo):
    inside = repo / "answers"
    with pytest.raises(answer_store.StoreError, match="outside the repository"):
        answer_store.open_store("ci", PROJECT, repo, {"KEEPLANE_ANSWER_STORE": str(inside)})
    assert not inside.exists()
    # Neither is the repo itself, nor a folder under .git.
    for folder in (repo, repo / ".git" / "answers"):
        with pytest.raises(answer_store.StoreError):
            answer_store.open_store("ci", PROJECT, repo, {"KEEPLANE_ANSWER_STORE": str(folder)})
    (repo / ".gitignore").write_text("answers/\n")
    kept = answer_store.open_store("ci", PROJECT, repo, {"KEEPLANE_ANSWER_STORE": str(inside)})
    assert kept.folder.is_dir()
    # Outside the repo is fine; so is a link that resolves inside it, as a refusal.
    outside = answer_store.open_store(
        "ci", PROJECT, repo, {"KEEPLANE_ANSWER_STORE": str(tmp_path / "elsewhere")})
    assert outside.folder.is_dir()


def test_sa_21_a_folder_open_to_others_is_refused_not_changed(tmp_path, repo):
    folder = tmp_path / "open"
    folder.mkdir()
    folder.chmod(0o755)
    with pytest.raises(answer_store.StoreError):
        answer_store.Store(folder, PROJECT, repo)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o755


def test_sa_22_an_entry_with_a_repeated_key_or_open_to_others_is_not_used(gateway, store):
    Gateway.mode = "whole"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)
    meta = next(store.folder.glob("*.json"))
    meta.write_text(meta.read_text().replace("{", '{"length": 1, ', 1))
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)  # a repeated key reads as no entry: the model is called again
    assert len(Gateway.seen) == 2
    meta.chmod(0o644)
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        ask(relay)  # open to others: not used
    assert len(Gateway.seen) == 3


def test_sa_23_an_answer_without_usage_is_not_kept(gateway, store):
    Gateway.mode = "whole-no-usage"
    with usage_relay.Relay(gateway.url, grant=GRANT, answers=store) as relay:
        assert ask(relay)[0] == 200
        assert ask(relay)[0] == 200
    assert len(Gateway.seen) == 2
    assert list(store.folder.iterdir()) == []


def test_sa_13_the_change_digest_follows_edits(repo):
    first = answer_store.repo_files.change_digest(repo)
    assert first == answer_store.repo_files.change_digest(repo)
    (repo / "a.txt").write_text("changed\n")
    changed = answer_store.repo_files.change_digest(repo)
    assert changed != first
    (repo / "a.txt").write_text("one\n")
    assert answer_store.repo_files.change_digest(repo) == first
    assert answer_store.repo_files.change_digest(repo / "missing") is None


# --- `keeplane code` ----------------------------------------------------------------


@pytest.fixture
def adapter(monkeypatch):
    seen = []

    def run(*args, **kwargs):
        seen.append(kwargs)
        return subprocess.CompletedProcess(args, 0, "Done.\n", "")

    monkeypatch.setattr(opencode_adapter, "run", run)
    return seen


def test_sa_14_ci_with_stored_answers_but_no_folder_stops_before_anything_is_sent(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    allow(connected)
    monkeypatch.delenv("KEEPLANE_ANSWER_STORE", raising=False)
    result = code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                  "--use-case", "ci", "--stored-answers")
    assert result == 1
    assert "KEEPLANE_ANSWER_STORE" in capsys.readouterr().err
    assert adapter == []


@pytest.fixture(autouse=True)
def no_git_in_the_wiring_tests(request, monkeypatch):
    """The `runtime` fixture replaces subprocess.run: Git can't answer in those tests."""
    if "runtime" in request.fixturenames:
        monkeypatch.setattr(answer_store.repo_files, "head", lambda repo: None)


def allow(connected):
    connected.caching_status = 200
    connected.caching_reply = {
        "ceilings": {"provider_caching": True, "stored_answers": True},
        "organisation": None,
    }


def test_sa_15_ci_with_the_folder_gives_the_relay_a_store(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    allow(connected)
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci", "--stored-answers") == 0
    assert isinstance(adapter[0]["answers"], answer_store.Store)


def test_sa_16_stored_answers_are_off_by_default_even_in_ci(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci") == 0
    assert "answers" not in adapter[0]
    assert not (tmp_path / "answers").exists()


def test_sa_17_a_project_file_turns_them_on_for_ci_only(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    allow(connected)
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    (tmp_path / ".keeplane").mkdir()
    (tmp_path / ".keeplane" / "caching.json").write_text(
        json.dumps({"version": 1, "use_cases": {"ci": {"stored_answers": True}}}))
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path) == 0
    assert "answers" not in adapter[0]  # coding
    adapter.clear()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci") == 0
    assert "answers" in adapter[0]


def test_sa_18_a_data_class_that_does_not_allow_them_stores_none(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    connected.caching_status = 200
    connected.caching_reply = {
        "ceilings": {"provider_caching": True, "stored_answers": False},
        "organisation": {"allow": {}, "on": {"stored_answers": True}, "use_cases": {}},
    }
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci", "--stored-answers") == 0
    assert "answers" not in adapter[0]
    assert "cannot be turned on" in capsys.readouterr().err
    assert not (tmp_path / "answers").exists()


def test_sa_19_a_project_with_no_class_may_store_for_ci(  # noqa: F811
    connected, runtime, adapter, monkeypatch, tmp_path
):
    # The server says so: a project with no class (or classes off) has no ceiling.
    monkeypatch.setenv("KEEPLANE_ANSWER_STORE", str(tmp_path / "answers"))
    allow(connected)
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), tmp_path,
                "--use-case", "ci", "--stored-answers") == 0
    assert "answers" in adapter[0]


def test_a_body_with_a_repeated_key_has_no_key():
    key = answer_store.request_key
    args = ("p", "c", "d", "m", "/chat/completions")
    assert key(*args, b'{"a":1,"b":2}') is not None
    # Two readers could disagree on which "a" counts, so there is no key.
    assert key(*args, b'{"a":1,"a":2}') is None
    assert key(*args, b'{"x":{"a":1,"a":1}}') is None
