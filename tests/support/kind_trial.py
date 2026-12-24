"""Where the local kind trial keeps its kubeconfig.

`KEEPLANE_KUBECONFIG` names the file. Without it, the file is `kind-kubeconfig`
in the trial's runtime folder, as `deploy/local/kind-up.sh` writes it:
`KEEPLANE_RUNTIME_DIR`, else `/private/tmp/keeplane-accounts-trial` on macOS and
`.keeplane/local` elsewhere. When the file is there, the folder is checked as
the launchers check it (`deploy/local/runtime_folder.py`) before it is used.
"""

import importlib.util
import os
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]
MAC_TEMPORARY = Path("/private/tmp")
CONTEXT = "kind-keeplane"


def _check(folder):
    spec = importlib.util.spec_from_file_location(
        "keeplane_runtime_folder", REPO / "deploy/local/runtime_folder.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check(folder)


def runtime_folder(environ, temporary=MAC_TEMPORARY):
    chosen = environ.get("KEEPLANE_RUNTIME_DIR")
    if chosen:
        return Path(chosen)
    if temporary.is_dir():
        return temporary / "keeplane-accounts-trial"
    return REPO / ".keeplane/local"


def kind_kubeconfig(environ=None, temporary=MAC_TEMPORARY):
    environ = os.environ if environ is None else environ
    chosen = environ.get("KEEPLANE_KUBECONFIG")
    if chosen:
        return chosen
    folder = runtime_folder(environ, temporary)
    # Several test modules ask for this as they are imported, the Docker
    # preview's among them, so a folder with no kubeconfig is left alone.
    if os.path.lexists(folder / "kind-kubeconfig"):
        folder = _check(folder)
    return str(folder / "kind-kubeconfig")
