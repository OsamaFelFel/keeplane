"""What the server says about a project's caching settings (ADR 034 section 7).

Open Source answers with the data class's ceilings and no organisation level.
``installed_layers`` is the one place a settings layer from an installed
package would be added; it returns none here. A layer is a function from a
project ID to ``{"allow": {...}, "on": {...}, "use_cases": {...}}`` (or None),
and ``organisation_settings`` combines them so that they can only narrow.
"""

SWITCHES = (
    "provider_caching", "trimming", "tool_results",
    "stored_answers", "similar_answers", "knowledge",
)
USE_CASES = ("coding", "ci", "chat")


def installed_layers():
    """The settings layers installed with this server: none in Open Source."""
    return ()


def _merge(into, part):
    """Add ``part`` to ``into``: ceilings only narrow, the last choice wins."""
    for name, flag in (part.get("allow") or {}).items():
        if name in SWITCHES and flag is False:
            into["allow"][name] = False
    for name, flag in (part.get("on") or {}).items():
        if name in SWITCHES and type(flag) is bool:
            into["on"][name] = flag


def organisation_settings(project_id, layers=None):
    """The organisation level for a project, or None when no layer says anything."""
    found = {"allow": {}, "on": {}, "use_cases": {}}
    used = False
    for layer in installed_layers() if layers is None else layers:
        answer = layer(project_id)
        if not isinstance(answer, dict):
            continue
        used = True
        _merge(found, answer)
        for case, part in (answer.get("use_cases") or {}).items():
            if case in USE_CASES and isinstance(part, dict):
                _merge(found["use_cases"].setdefault(case, {"allow": {}, "on": {}}), part)
    return found if used else None
