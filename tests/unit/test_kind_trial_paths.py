"""The kind trial's kubeconfig is named, or in the checked runtime folder."""

from pathlib import Path

import pytest

from tests.support.kind_trial import REPO, kind_kubeconfig, runtime_folder


def test_kind_trial_kubeconfig_comes_from_the_environment(tmp_path):
    chosen = str(tmp_path / "config")
    assert kind_kubeconfig({"KEEPLANE_KUBECONFIG": chosen}, tmp_path) == chosen


def test_kind_trial_kubeconfig_is_in_the_runtime_folder(tmp_path):
    folder = tmp_path / "runtime"
    environ = {"KEEPLANE_RUNTIME_DIR": str(folder), "KEEPLANE_KUBECONFIG": ""}
    expected = str(folder / "kind-kubeconfig")
    assert kind_kubeconfig(environ, tmp_path) == expected
    folder.mkdir(mode=0o700)
    (folder / "kind-kubeconfig").write_text("x")
    assert kind_kubeconfig(environ, tmp_path) == str(Path(expected).resolve())


def test_kind_trial_default_runtime_folder_follows_the_script(tmp_path):
    assert runtime_folder({}, tmp_path) == tmp_path / "keeplane-accounts-trial"
    assert runtime_folder({}, tmp_path / "absent") == REPO / ".keeplane/local"


def test_kind_trial_kubeconfig_is_not_taken_from_a_folder_that_fails_the_check(
    tmp_path,
):
    (tmp_path / "real").mkdir(mode=0o700)
    (tmp_path / "real/kind-kubeconfig").write_text("x")
    (tmp_path / "keeplane-accounts-trial").symlink_to(tmp_path / "real")
    with pytest.raises(RuntimeError, match="symbolic link"):
        kind_kubeconfig({}, tmp_path)


def test_kind_trial_folder_without_a_kubeconfig_is_left_alone(tmp_path):
    folder = tmp_path / "runtime"
    folder.mkdir()
    folder.chmod(0o755)
    environ = {"KEEPLANE_RUNTIME_DIR": str(folder)}
    assert kind_kubeconfig(environ) == str(folder / "kind-kubeconfig")
