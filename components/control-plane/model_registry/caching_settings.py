"""What the server says about a project's caching settings (ADR 034 section 7).

Open Source answers with the data class's ceilings. The organisation level
comes from the settings layers that an installed package adds; they are loaded
and applied by ``common.settings_layers``, which holds the one set of rules
(narrow only, fail closed, a time limit, the last good answer).
"""

import time

from common import settings_layers

SWITCHES = (
    "provider_caching", "trimming", "tool_result_cache",
    "stored_answers", "similar_answers", "knowledge_layers",
)
USE_CASES = ("coding", "ci", "chat")


def organisation_settings(project_id):
    """The organisation level for a project, or None when no layer is installed.

    ``{"allow": {}, "on": {}, "use_cases": {use case: {"allow": {}, "on": {}}}}``,
    which is what the CLI reads. A layer that cannot answer turns every ceiling
    off for the use case, as ``common.settings_layers`` says.
    """
    if not settings_layers.installed():
        return None
    open_all = {
        "ceilings": {name: True for name in SWITCHES},
        "choices": {name: False for name in SWITCHES},
    }
    found = {"allow": {}, "on": {}, "use_cases": {}}
    # One time limit and one set of failed layers for the whole answer, so that a layer that
    # fails costs one time limit and one warning, not one for each use case.
    deadline = time.monotonic() + settings_layers.TIMEOUT
    failed = set()
    for case in USE_CASES:
        chosen = {}
        result = settings_layers.apply(
            open_all, {"project_id": project_id}, case, chosen, deadline, failed
        )
        part = {
            "allow": {n: False for n in SWITCHES if not result["ceilings"].get(n)},
            "on": {n: v for n, v in chosen.items() if result["ceilings"].get(n)},
        }
        if part["allow"] or part["on"]:
            found["use_cases"][case] = part
    return found
