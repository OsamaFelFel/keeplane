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
    monkeypatch.setattr(rf.os, "listxattr", lambda path: [], raising=False)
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


def private_group(monkeypatch, folder, users=None, gid=None):
    """A group of the user's own name on a group-writable folder."""
    import grp
    import pwd

    folder.chmod(0o775)
    own = folder.stat().st_gid
    me = SimpleNamespace(
        pw_name="sam", pw_gid=own if gid is None else gid, pw_uid=os.geteuid()
    )
    monkeypatch.setattr(rf.os, "listxattr", lambda path: [], raising=False)
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: me)
    monkeypatch.setattr(pwd, "getpwall", lambda: [me] if users is None else users)
    monkeypatch.setattr(
        grp, "getgrgid", lambda value: SimpleNamespace(gr_name="sam", gr_mem=[])
    )
    return own


@pytest.mark.parametrize("listed", ["nobody", "another user"])
def test_rf_15_a_user_list_that_does_not_show_exactly_the_user_is_refused(
    base, monkeypatch, listed
):
    folder = made(base)
    other = SimpleNamespace(
        pw_name="kim", pw_gid=base.stat().st_gid, pw_uid=os.geteuid() + 1
    )
    private_group(monkeypatch, base, users=[] if listed == "nobody" else [other])
    assert "sticky" in refused(folder)


@pytest.mark.parametrize("name", ["system.posix_acl_access", "system.nfs4_acl"])
def test_rf_16_an_access_list_ends_the_private_group_exception(
    base, monkeypatch, name
):
    folder = made(base)
    private_group(monkeypatch, base)
    assert rf.check(folder) == folder.resolve()
    monkeypatch.setattr(rf.os, "listxattr", lambda path: [name], raising=False)
    assert "sticky" in refused(folder)


@pytest.mark.parametrize("system", ["no reading of lists", "a failed reading"])
def test_rf_17_unread_access_lists_end_the_private_group_exception(
    base, monkeypatch, system
):
    folder = made(base)
    private_group(monkeypatch, base)
    if system == "a failed reading":

        def fail(path):
            raise OSError("not supported")

        monkeypatch.setattr(rf.os, "listxattr", fail, raising=False)
    else:
        monkeypatch.delattr(rf.os, "listxattr", raising=False)
    assert "sticky" in refused(folder)


def test_rf_18_a_group_that_is_not_the_users_first_group_is_refused(base, monkeypatch):
    folder = made(base)
    private_group(monkeypatch, base, gid=base.stat().st_gid + 1)
    assert "sticky" in refused(folder)


def test_rf_19_others_writing_needs_the_sticky_bit_whatever_the_group(
    base, monkeypatch
):
    folder = made(base)
    private_group(monkeypatch, base)
    base.chmod(0o757)
    assert "sticky" in refused(folder)


SECRETS = [
    ".env",
    "first-admin-password",
    "gateway-admin-key",
    "gateway-runtime-key-hash",
    "gateway-db-password",
    "cloud-provider-tls/provider.key",
    "app-link/ca/ca.key",
    "app-link-closed",
    "kind-protected/signing-secret",
]


@pytest.mark.parametrize("name", SECRETS)
@pytest.mark.parametrize("problem", ["another user's", "a link"])
def test_rf_20_a_credential_file_that_is_not_the_users_own_is_refused(
    base, monkeypatch, name, problem
):
    folder = made(base)
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if problem == "a link":
        (base / "elsewhere").write_text("x")
        path.symlink_to(base / "elsewhere")
        assert "symbolic link" in refused(folder, create=True, tighten=True)
    else:
        path.write_text("x")
        other_owner(monkeypatch, path.resolve())
        said = refused(folder, create=True, tighten=True)
        assert "another user" in said and "sudo chown" in said and str(path) in said


def test_rf_21_a_linked_folder_of_credentials_is_refused(base):
    folder = made(base)
    (base / "elsewhere").mkdir()
    (folder / "app-link").symlink_to(base / "elsewhere")
    assert "symbolic link" in refused(folder)


def test_rf_22_each_read_checks_the_files_owner(base, monkeypatch):
    path = base / "key"
    path.write_text("x")
    real = os.fstat

    def fstat(descriptor):
        info = real(descriptor)
        return SimpleNamespace(st_mode=info.st_mode, st_uid=os.geteuid() + 1)

    monkeypatch.setattr(rf.os, "fstat", fstat)
    with pytest.raises(rf.RuntimeFolderError, match="another user"):
        rf.read_private(path)


@pytest.mark.parametrize("owner", ["another user", "root"])
def test_rf_23_a_link_above_the_folder_must_be_the_users_or_roots(
    base, monkeypatch, owner
):
    (base / "real").mkdir()
    (base / "way").symlink_to("real")
    real = os.lstat
    link = base.resolve() / "way"

    def lstat(path, *args, **kwargs):
        info = real(path, *args, **kwargs)
        if Path(path) != link:
            return info
        uid = 0 if owner == "root" else os.geteuid() + 1000
        return SimpleNamespace(st_mode=info.st_mode, st_uid=uid, st_gid=info.st_gid)

    monkeypatch.setattr(rf.os, "lstat", lstat)
    if owner == "root":
        assert rf.check(link / "local", create=True)
    else:
        assert "The link" in refused(link / "local", create=True)
        assert not (base / "real" / "local").exists()


def test_rf_24_paths_with_loops_files_and_dots(base, monkeypatch):
    (base / "a").symlink_to("b")
    (base / "b").symlink_to("a")
    assert "The link" in refused(base / "a" / "local", create=True)
    (base / "file").write_text("x")
    assert "not a directory" in refused(base / "file" / "local", create=True)
    assert "does not name a folder" in refused(f"{base}/..", create=True)
    folder = made(base)
    assert rf.check(f"{base}/local/../local") == folder.resolve()
    monkeypatch.chdir(base)
    assert rf.check("local") == folder.resolve()


@pytest.mark.parametrize("action", ["prepare", "install"])
def test_rf_25_the_kubernetes_setup_run_by_hand_checks_the_folder(
    base, monkeypatch, action
):
    kind_spec = importlib.util.spec_from_file_location(
        "kind_under_test", ROOT / "deploy/local/kind_protected.py"
    )
    kind = importlib.util.module_from_spec(kind_spec)
    kind_spec.loader.exec_module(kind)
    folder = made(base)
    (base / "link").symlink_to(folder)
    monkeypatch.setattr(kind, "resolves_here", lambda: True)
    monkeypatch.setattr(kind, "Installer", lambda *a: pytest.fail("installed"))
    monkeypatch.setenv("KEEPLANE_KUBECONFIG", str(base / "kubeconfig"))
    monkeypatch.setenv("KEEPLANE_RUNTIME_DIR", str(base / "link"))
    with pytest.raises(SystemExit, match="symbolic link"):
        kind.main([action])
    assert list(folder.iterdir()) == []


def test_rf_26_the_link_certificates_are_never_written_through_a_link(base):
    link_spec = importlib.util.spec_from_file_location(
        "app_link_under_test", ROOT / "deploy/local/app_link.py"
    )
    app_link = importlib.util.module_from_spec(link_spec)
    link_spec.loader.exec_module(app_link)
    (base / "source").write_bytes(b"new")
    (base / "other").write_bytes(b"old")
    real = Path.unlink
    target = base / "target"

    def put_a_link_back(path, *args, **kwargs):
        real(path, *args, **kwargs)
        path.symlink_to(base / "other")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "unlink", put_a_link_back)
        with pytest.raises(OSError):
            app_link._place(base / "source", target, 0o600)
    assert (base / "other").read_bytes() == b"old"
