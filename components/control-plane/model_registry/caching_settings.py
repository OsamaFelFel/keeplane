"""What the server says about a project's caching settings (ADR 034 section 7).

Open Source answers with the data class's ceilings and no organisation level.
``installed_layers`` is the one place a settings layer from an installed
package would be added; it returns none here. A layer is a function called as
``layer(context, use_case)`` with ``context = {"project_id": ...}`` that
returns ``{"ceilings": {switch: bool}, "choices": {switch: bool}}`` (either part
optional). ``organisation_settings`` asks each layer once per use case and
combines the answers so that they can only narrow: a ceiling can only turn a
switch's allowance off, and the last choice wins.
"""

SWITCHES = (
    "provider_caching", "trimming", "tool_result_cache",
    "stored_answers", "similar_answers", "knowledge_layers",
)
USE_CASES = ("coding", "ci", "chat")


def installed_layers():
    """The settings layers installed with this server: none in Open Source."""
    return ()


def _narrow(into, answer):
    for name, flag in (answer.get("ceilings") or {}).items():
        if name in SWITCHES and flag is False:
            into["allow"][name] = False
    for name, flag in (answer.get("choices") or {}).items():
        if name in SWITCHES and type(flag) is bool:
            into["on"][name] = flag


def organisation_settings(project_id, layers=None):
    """The organisation level for a project, or None when no layer says anything.

    ``{"allow": {}, "on": {}, "use_cases": {use case: {"allow": {}, "on": {}}}}``,
    which is what the CLI reads. A layer that fails is skipped.
    """
    found = {"allow": {}, "on": {}, "use_cases": {}}
    used = False
    layers = installed_layers() if layers is None else layers
    for case in USE_CASES:
        part = {"allow": {}, "on": {}}
        for layer in layers:
            try:
                answer = layer({"project_id": project_id}, case)
            except Exception:
                continue
            if isinstance(answer, dict):
                used = True
                _narrow(part, answer)
        if part["allow"] or part["on"]:
            found["use_cases"][case] = part
    return found if used else None
