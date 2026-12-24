"""The check of the folder that holds a local install's credentials.

Cases: runtime-folder-cases.md.
"""

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "deploy/local/runtime_folder.py"
spec = importlib.util.spec_from_file_location("runtime_folder_under_test", MODULE)
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def base(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    base.chmod(0o755)
    return base


def made(base, permissions=0o700):
    folder = base / "local"
    folder.mkdir()
    folder.chmod(permissions)
    return folder


def refused(path, **options):
    with pytest.raises(rf.RuntimeFolderError) as error:
        rf.check(path, **options)
    return str(error.value)


def test_rf_01_a_missing_folder_is_made_private_with_its_parents(base):
    folder = base / "a" / "local"
    previous = os.umask(0)
    try:
        assert rf.check(folder, create=True) == folder.resolve()
    finally:
        os.umask(previous)
    assert mode(folder) == 0o700
    assert mode(folder.parent) == 0o755
    assert rf.check(folder) == folder.resolve()


def test_rf_02_reading_never_makes_a_folder(base):
    assert "no runtime folder" in refused(base / "local")
    assert not (base / "local").exists()


def test_rf_03_a_link_is_refused_and_its_target_left_alone(base):
    target = made(base, 0o755)
    link = base / "link"
    link.symlink_to(target)
    for path in (link, f"{link}/"):
        assert "symbolic link" in refused(path, create=True, tighten=True)
    assert mode(target) == 0o755


@pytest.mark.parametrize("kind", ["file", "dangling link"])
def test_rf_04_something_else_in_the_folders_place_is_refused(base, kind):
    path = base / "local"
    if kind == "file":
        path.write_text("x")
        assert "not a directory" in refused(path, create=True, tighten=True)
        assert path.read_text() == "x"
    else:
        path.symlink_to(base / "nowhere")
        assert "symbolic link" in refused(path, create=True, tighten=True)
        assert not (base / "nowhere").exists()


def other_owner(monkeypatch, target):
    real = os.lstat

    def lstat(path, *args, **kwargs):
        info = real(path, *args, **kwargs)
        if Path(path) != target:
            return info
        return SimpleNamespace(
            st_mode=info.st_mode, st_uid=os.geteuid() + 1000, st_gid=info.st_gid
        )

    monkeypatch.setattr(rf.os, "lstat", lstat)


@pytest.mark.parametrize("which", ["folder", "parent"])
def test_rf_05_another_users_folder_or_parent_is_refused_unchanged(
    base, monkeypatch, which
):
    folder = made(base, 0o755)
    other_owner(monkeypatch, (folder if which == "folder" else base).resolve())
    assert "another user" in refused(folder, create=True, tighten=True)
    assert mode(folder) == 0o755


@pytest.mark.parametrize("permissions", [0o750, 0o705, 0o755, 0o711])
def test_rf_06_the_users_own_open_folder_is_closed_or_reported(
    base, capsys, permissions
):
    folder = made(base, permissions)
    assert f"chmod 700 '{folder.resolve()}'" in refused(folder)
    assert mode(folder) == permissions
    rf.check(folder, create=True, tighten=True)
    assert mode(folder) == 0o700
    assert "now 0700" in capsys.readouterr().out


@pytest.mark.parametrize("permissions", [0o770, 0o702, 0o777])
def test_rf_07_a_folder_others_can_write_to_stops_the_start(base, permissions):
    folder = made(base, permissions)
    said = refused(folder, create=True, tighten=True)
    assert "Check that its files are yours" in said and "chmod 700" in said
    assert mode(folder) == permissions


def test_rf_08_a_parent_others_can_write_to_needs_the_sticky_bit(base):
    folder = made(base)
    base.chmod(0o777)
    assert "sticky" in refused(folder, create=True)
    base.chmod(0o1777)
    assert rf.check(folder, create=True) == folder.resolve()


@pytest.mark.parametrize(
    "group_name, members, accepted",
    [("sam", [], True), ("sam", ["sam"], True), ("staff", [], False),
     ("sam", ["kim"], False)],
)
def test_rf_09_group_write_passes_only_for_the_users_own_private_group(
    base, monkeypatch, group_name, members, accepted
):
    import grp
    import pwd

    folder = made(base)
    base.chmod(0o775)
    gid = base.stat().st_gid
    me = SimpleNamespace(pw_name="sam", pw_gid=gid, pw_uid=os.geteuid())
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: me)
    monkeypatch.setattr(pwd, "getpwall", lambda: [me])
    monkeypatch.setattr(
        grp,
        "getgrgid",
        lambda value: SimpleNamespace(gr_name=group_name, gr_mem=members),
    )
    # The directories above base are the test run's own and not group writable.
    if accepted:
        assert rf.check(folder) == folder.resolve()
    else:
        assert "sticky" in refused(folder)


def test_rf_10_a_link_above_the_folder_is_followed_to_what_it_names(base):
    real = base / "real"
    real.mkdir()
    (base / "way").symlink_to("real")
    assert rf.check(base / "way" / "local", create=True) == (
        real.resolve() / "local"
    )
    real.chmod(0o777)
    assert "sticky" in refused(base / "way" / "local")


def test_rf_11_secret_files_are_private_and_never_reached_through_a_link(base):
    path = base / "key"
    rf.write_private(path, "one-longer\n")
    inode = os.stat(path).st_ino
    path.chmod(0o644)
    rf.write_private(path, "two\n")
    assert (mode(path), rf.read_private(path)) == (0o600, "two\n")
    assert os.stat(path).st_ino == inode
    link = base / "linked-key"
    link.symlink_to(path)
    for use in (lambda: rf.write_private(link, "no\n"), lambda: rf.read_private(link)):
        with pytest.raises(rf.RuntimeFolderError, match="symbolic link"):
            use()
    assert path.read_text() == "two\n"


def test_rf_12_the_script_form_makes_the_folder_or_says_why_not(base):
    def run(path):
        return subprocess.run(
            [sys.executable, str(MODULE), str(path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    assert run(base / "local").returncode == 0
    assert mode(base / "local") == 0o700
    (base / "link").symlink_to(base / "local")
    result = run(base / "link")
    assert result.returncode == 1
    assert "symbolic link" in result.stderr and "Traceback" not in result.stderr


def test_rf_13_ask_checks_the_folder_before_it_reads_the_password(
    base, monkeypatch, capsys
):
    folder = made(base, 0o755)
    (folder / "first-admin-password").write_text("not-to-be-shown\n")
    monkeypatch.setenv("KEEPLANE_RUNTIME_DIR", str(folder))
    monkeypatch.setattr(sys, "argv", ["ask.py", "model", "prompt"])
    ask_spec = importlib.util.spec_from_file_location(
        "ask_under_test", ROOT / "deploy/local/ask.py"
    )
    ask = importlib.util.module_from_spec(ask_spec)
    ask_spec.loader.exec_module(ask)
    monkeypatch.setattr(ask, "post", lambda *a: pytest.fail("signed in"))
    assert ask.main() == 1
    said = capsys.readouterr()
    assert "chmod 700" in said.err and "not-to-be-shown" not in said.err + said.out
    assert mode(folder) == 0o755


@pytest.mark.parametrize("permissions", [0o700, 0o755, 0o770])
def test_rf_14_up_checks_the_folder_before_it_touches_anything_in_it(
    base, monkeypatch, permissions
):
    up_spec = importlib.util.spec_from_file_location(
        "up_under_test", ROOT / "deploy/local/up.py"
    )
    up = importlib.util.module_from_spec(up_spec)
    up_spec.loader.exec_module(up)
    folder = made(base, permissions)
    reached = []

    def stop(runtime, accept):
        reached.append(runtime)
        raise SystemExit(0)

    monkeypatch.setattr(up, "prerequisites", lambda verbose: None)
    monkeypatch.setattr(up, "refuse_host_overrides", lambda environ: None)
    monkeypatch.setattr(up, "app_link_step", stop)
    with pytest.raises((SystemExit, RuntimeError)):
        up.main(["--runtime-dir", str(folder)])
    if permissions == 0o770:
        assert reached == [] and mode(folder) == 0o770
    else:
        assert reached == [folder.resolve()] and mode(folder) == 0o700
