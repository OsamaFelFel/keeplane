"""Use cases and the switches for caching and context cost (ADR 034 section 7).

Each switch has two parts: *allowed* (a ceiling) and *on* (the choice within
it). The levels, in order, are: the built-in defaults, the organisation (what
the server returns for the project, nothing in Open Source), the project (its
``.keeplane/caching.json`` and the data class's ceilings), and the use case
(``keeplane code --use-case``). A level can narrow what is allowed but never
widen it. A switch is on only if every level allows it and the last level that
sets it turns it on; otherwise it takes the built-in default within what is
allowed.

The project file, ``<repo root>/.keeplane/caching.json``::

    {
      "version": 1,
      "allow": {"stored_answers": false},
      "use_cases": {"coding": {"trimming": false}, "ci": {"stored_answers": true}},
      "trimming": {"keep": 10, "characters": 48000, "batch": 16}
    }

``allow`` can only turn a switch's ceiling off. ``use_cases`` chooses on or off
inside the ceiling, for one use case. ``trimming`` can only make trimming do
less: keep more recent results (``keep``, 6 to 50), start trimming later
(``characters``, 24000 to 400000), move the boundary in larger steps
(``batch``, 8 to 64). Anything else in the file is refused.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

SWITCHES = (
    "provider_caching",
    "trimming",
    "tool_result_cache",
    "stored_answers",
    "similar_answers",
    "knowledge_layers",
)
USE_CASES = ("coding", "ci", "chat")
FILE = Path(".keeplane") / "caching.json"
MAX_FILE = 64 * 1024

# ADR 034 section 7: (allowed, on) for each switch and use case. Trimming "on"
# means the relay trims as the provider adapter decides (section 4): with a cache in
# use only near the model's limit, otherwise as before.
_ALL = (True, True)
_NOT = (False, False)
_OFF = (True, False)
DEFAULTS = {
    "coding": {
        "provider_caching": _ALL, "trimming": _ALL, "tool_result_cache": _ALL,
        "stored_answers": _NOT, "similar_answers": _NOT, "knowledge_layers": _ALL,
    },
    "ci": {
        "provider_caching": _ALL, "trimming": _ALL, "tool_result_cache": _ALL,
        "stored_answers": _OFF, "similar_answers": _NOT, "knowledge_layers": _ALL,
    },
    "chat": {
        "provider_caching": _ALL, "trimming": _ALL, "tool_result_cache": _ALL,
        "stored_answers": _NOT, "similar_answers": _OFF, "knowledge_layers": _ALL,
    },
}

# What a project may set for trimming: only toward changing the prompt less.
TRIMMING_DEFAULTS = {"keep": 6, "characters": 24000, "batch": 8}
TRIMMING_BOUNDS = {"keep": (6, 50), "characters": (24000, 400000), "batch": (8, 64)}

SIMILAR_REFUSED = "Answers for similar questions are for chat only."
STORED_REFUSED = "Stored answers are for the CI use case only."
STORED_ONLY_CI = "Stored answers are for the CI use case only."
LABELS = {
    "provider_caching": "provider caching",
    "trimming": "trimming",
    "tool_result_cache": "tool-result cache",
    "stored_answers": "stored answers",
    "similar_answers": "answers for similar questions",
    "knowledge_layers": "knowledge layers",
}


class SettingsError(ValueError):
    pass


@dataclass
class Setting:
    allowed: bool
    on: bool
    allowed_by: str = "built-in default"
    on_by: str = "built-in default"


@dataclass
class Resolved:
    use_case: str
    switches: dict
    trimming: dict
    warnings: list = field(default_factory=list)

    def on(self, name):
        return self.switches[name].on

    def table(self):
        lines = ["Use case: " + self.use_case,
                 "{:<30}{:<14}{:<7}{}".format("Switch", "Allowed", "On", "Set by")]
        for name in SWITCHES:
            setting = self.switches[name]
            origin = setting.allowed_by if not setting.allowed else setting.on_by
            lines.append("{:<30}{:<14}{:<7}{}".format(
                LABELS[name], "yes" if setting.allowed else "no",
                "on" if setting.on else "off", origin))
        t = self.trimming
        lines.append("Trimming keeps the last {} results. With a provider cache in use it "
                     "happens only near the model's limit; otherwise it starts above {} "
                     "characters and moves in steps of {}.".format(
                         t["keep"], t["characters"], t["batch"]))
        return "\n".join(lines)


def _is_map(value):
    return isinstance(value, dict)


def _switch_map(value, where, *, allow_only_off=False):
    """A ``{switch: bool}`` map, checked strictly."""
    if not _is_map(value):
        raise SettingsError(where + " must be an object of switch names.")
    for name, flag in value.items():
        if name not in SWITCHES:
            raise SettingsError(
                "{}: unknown switch {!r}. Switches: {}.".format(
                    where, name, ", ".join(SWITCHES)))
        if type(flag) is not bool:
            raise SettingsError("{}: {} must be true or false.".format(where, name))
    return dict(value)


def read_project_file(directory):
    """The project's settings from ``.keeplane/caching.json``, or None without one."""
    path = Path(directory) / FILE
    try:
        if path.is_symlink():
            raise SettingsError("{} must be a regular file.".format(FILE))
        if not path.is_file():
            return None
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FILE + 1)
    except OSError as error:
        raise SettingsError("Cannot read {}: {}".format(FILE, error.strerror)) from None
    if len(raw) > MAX_FILE:
        raise SettingsError("{} is too large.".format(FILE))
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise SettingsError("{} is not valid JSON.".format(FILE)) from None
    return check_project(data)


def check_project(data):
    """The project settings, checked: unknown keys and bad values are refused."""
    if not _is_map(data):
        raise SettingsError("{} must hold one JSON object.".format(FILE))
    unknown = sorted(set(data) - {"version", "allow", "use_cases", "trimming"})
    if unknown:
        raise SettingsError("{}: unknown key {!r}.".format(FILE, unknown[0]))
    if data.get("version") != 1 or type(data.get("version")) is not int:
        raise SettingsError('{}: "version" must be 1.'.format(FILE))
    project = {"allow": {}, "use_cases": {}, "trimming": {}}
    if "allow" in data:
        project["allow"] = _switch_map(data["allow"], FILE.name + ' "allow"')
    if "use_cases" in data:
        cases = data["use_cases"]
        if not _is_map(cases):
            raise SettingsError('{}: "use_cases" must be an object.'.format(FILE))
        for case, values in cases.items():
            if case not in USE_CASES:
                raise SettingsError("{}: unknown use case {!r}. Use cases: {}.".format(
                    FILE, case, ", ".join(USE_CASES)))
            project["use_cases"][case] = _switch_map(
                values, FILE.name + ' use case "{}"'.format(case))
            if case != "chat" and project["use_cases"][case].get("similar_answers"):
                raise SettingsError(SIMILAR_REFUSED)
            if case != "ci" and project["use_cases"][case].get("stored_answers"):
                raise SettingsError(STORED_REFUSED)
    if "trimming" in data:
        numbers = data["trimming"]
        if not _is_map(numbers):
            raise SettingsError('{}: "trimming" must be an object.'.format(FILE))
        for name, value in numbers.items():
            if name not in TRIMMING_BOUNDS:
                raise SettingsError("{}: unknown trimming setting {!r}.".format(FILE, name))
            low, high = TRIMMING_BOUNDS[name]
            if type(value) is not int or not low <= value <= high:
                raise SettingsError(
                    "{}: trimming {} must be a whole number from {} to {} "
                    "(a project can only make trimming do less).".format(
                        FILE, name, low, high))
            project["trimming"][name] = value
    return project


def check_organisation(data):
    """What the server returned for the organisation: ``{"allow", "on", "use_cases"}``."""
    if data is None:
        return None
    if not _is_map(data) or set(data) - {"allow", "on", "use_cases"}:
        raise SettingsError("The server returned organisation settings Keeplane cannot use.")
    result = {"allow": {}, "on": {}, "use_cases": {}}
    for part in ("allow", "on"):
        if part in data:
            result[part] = _switch_map(data[part], "Organisation settings")
    for case, values in (data.get("use_cases") or {}).items():
        if case not in USE_CASES or not _is_map(values) or set(values) - {"allow", "on"}:
            raise SettingsError("The server returned organisation settings Keeplane cannot use.")
        result["use_cases"][case] = {
            part: _switch_map(values.get(part, {}), "Organisation settings")
            for part in ("allow", "on")}
    return result


def check_ceilings(data):
    """The data class ceilings the server returned: ``{"provider_caching", "stored_answers"}``."""
    if data is None:
        return {}
    if (not _is_map(data) or set(data) - {"provider_caching", "stored_answers"}
            or any(type(value) is not bool for value in data.values())):
        raise SettingsError("The server returned data class settings Keeplane cannot use.")
    return dict(data)


def resolve(use_case="coding", *, project=None, ceilings=None, organisation=None,
            requested=None):
    """The switches for ``use_case`` after every level.

    ``project`` is ``check_project``'s result, ``ceilings`` the data class's,
    ``organisation`` ``check_organisation``'s, and ``requested`` what this run
    asked for on the command line (``{switch: bool}``).
    """
    if use_case not in USE_CASES:
        raise SettingsError("Use case must be one of: {}.".format(", ".join(USE_CASES)))
    project = project or {"allow": {}, "use_cases": {}, "trimming": {}}
    ceilings = ceilings or {}
    organisation = organisation or {"allow": {}, "on": {}, "use_cases": {}}
    requested = requested or {}
    case_org = organisation["use_cases"].get(use_case, {"allow": {}, "on": {}})
    project_on = project["use_cases"].get(use_case, {})
    if project_on.get("similar_answers") and use_case != "chat":
        raise SettingsError(SIMILAR_REFUSED)
    if requested.get("similar_answers") and use_case != "chat":
        raise SettingsError(SIMILAR_REFUSED)
    if requested.get("stored_answers") and use_case != "ci":
        raise SettingsError(STORED_ONLY_CI)
    # (name, ceilings it sets, choices it makes), in order.
    levels = (
        ("organisation", organisation["allow"], organisation["on"]),
        ("organisation, " + use_case, case_org["allow"], case_org["on"]),
        ("project file", project["allow"], project_on),
        ("data class", ceilings, {}),
        ("use case", {}, requested),
    )
    warnings = []
    switches = {}
    for name in SWITCHES:
        allowed, on = DEFAULTS[use_case][name]
        setting = Setting(allowed, on and allowed)
        for level, allow_map, on_map in levels:
            if allow_map.get(name) is False and setting.allowed:
                setting.allowed, setting.on, setting.allowed_by = False, False, level
            if name in on_map:
                if not setting.allowed:
                    if on_map[name]:
                        warnings.append(
                            "{} cannot be turned on for {} ({}).".format(
                                LABELS[name].capitalize(), use_case,
                                "not allowed by " + setting.allowed_by))
                elif name == "similar_answers":
                    pass  # Not built: allowed in chat, and never on.
                else:
                    setting.on, setting.on_by = on_map[name], level
        switches[name] = setting
    trimming = dict(TRIMMING_DEFAULTS)
    trimming.update(project["trimming"])
    return Resolved(use_case, switches, trimming, warnings)


def load(directory, use_case="coding", *, ceilings=None, organisation=None,
         requested=None):
    """``resolve`` with the project file read from the repo at ``directory``."""
    return resolve(use_case, project=read_project_file(directory),
                   ceilings=check_ceilings(ceilings),
                   organisation=check_organisation(organisation),
                   requested=requested)

