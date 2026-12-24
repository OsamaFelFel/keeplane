"""What the admin reads when not every gateway copy confirms a model change.

Each answer has a short title and the error text the admin dialog shows.
"""

BAD_LIST = (
    "Keeplane can't check every gateway copy because the gateway copy list in "
    "its settings isn't valid."
)
# Start of the reason when the provider answered 401 or 403; " (status NNN)." follows.
REFUSED_KEY = "The provider refused the key"
ASK_INSTALLER = "Ask whoever installed Keeplane to fix it."


def _did(readback):
    return f"{readback.confirmed} of {readback.total} did."


def not_added(model_id, readback, undone):
    title = f"{model_id} wasn't added"
    if readback.misconfigured:
        tail = (
            "Nothing was saved."
            if undone
            else "It may still be listed in the gateway, but it gets no work."
        )
        return {"title": title, "error": f"{BAD_LIST} {tail} {ASK_INSTALLER}"}
    if undone:
        body = (
            f"Not every gateway copy confirmed it: {_did(readback)} "
            "Nothing was saved. Check the gateway and try again."
        )
    else:
        body = (
            f"Not every gateway copy confirmed it: {_did(readback)} It may still "
            "be listed in the gateway, but it gets no work. Check Models."
        )
    return {"title": title, "error": body}


def not_changed(model_id, readback):
    title = f"{model_id} wasn't changed"
    if readback.misconfigured:
        return {
            "title": title,
            "error": f"{BAD_LIST} Nothing was saved. {ASK_INSTALLER}",
        }
    return {
        "title": title,
        "error": f"Not every gateway copy confirmed the change: {_did(readback)} "
        "Nothing was saved, and its earlier setup stays. Check the gateway and "
        "try again.",
    }


def key_not_changed(model_id, readback, restored):
    title = f"{model_id} wasn't changed"
    if readback.misconfigured:
        tail = (
            "Nothing was saved."
            if restored
            else "The model may need admin attention."
        )
        return {"title": title, "error": f"{BAD_LIST} {tail} {ASK_INSTALLER}"}
    if restored:
        body = (
            f"Not every gateway copy confirmed the new key: {_did(readback)} "
            "Nothing was saved, and the earlier key stays. Check the gateway and "
            "try again."
        )
    else:
        body = (
            f"Not every gateway copy confirmed the new key: {_did(readback)} "
            "The model may need admin attention. Check Models."
        )
    return {"title": title, "error": body}


def removed_but_listed(model_id, readback):
    title = f"{model_id} was removed"
    if readback.misconfigured:
        return {
            "title": title,
            "error": f"Developers can't use it, but {BAD_LIST} {ASK_INSTALLER}",
        }
    unconfirmed = readback.total - readback.confirmed
    return {
        "title": title,
        "error": "Developers can't use it, but Keeplane couldn't confirm it's "
        f"gone from {unconfirmed} of {readback.total} gateway copies. Check the "
        "gateway.",
    }


# The managed gateway's read of each copy's loaded models (``loaded_confirm``).

LOADED_REASONS = {
    "not loaded": "It has not loaded the model.",
    "old definition": "It still has the old definition.",
    "still loaded": "It still has the model loaded.",
    "cannot be read": "Keeplane can't read it.",
}
REFUSED_UNTIL_SHOWN = "Developers are refused on a copy until it shows the change."
KEY_STORED = "Stored; confirmed on each copy when its fingerprint moves."


def _named(name):
    return f"Copy {name}" if name else "The gateway"


def _copies(found):
    return [{"name": name, "reason": reason} for name, reason in found]


def _behind_text(found):
    return " ".join(
        f"{_named(name)} has not shown this change. {LOADED_REASONS[reason]}"
        for name, reason in found
    )


def behind_refused(body, shown, tail):
    """``body``, the flow's own refusal, naming the copies and why."""
    if tail.startswith("Nothing was"):
        tail += " Check the gateway and try again."
    return {
        "title": body["title"],
        "error": f"{_behind_text(shown.behind)} {tail}",
        "copies": _copies(shown.behind),
    }


def removed_behind(model_id, shown):
    return {
        "title": f"{model_id} was removed",
        "error": f"Developers can't use it, but {_behind_text(shown.behind)} "
        "Check the gateway.",
        "copies": _copies(shown.behind),
    }


def not_yet_confirmed(subject, shown, still):
    """Saved, and ``still`` is not yet shown by every copy."""
    found = shown.behind + shown.pending
    named = " ".join(f"{_named(name)} has not shown this change." for name, _ in found)
    return {
        "title": f"{subject} was saved, not yet confirmed",
        "detail": f"{named} Still to be shown: {still}. {REFUSED_UNTIL_SHOWN}",
        "copies": _copies(found),
    }


def key_stored(subject, shown):
    """A replaced key: never confirmed, or in use, at once."""
    found = shown.behind + shown.pending
    named = "".join(f" {_named(name)} has not shown this change." for name, _ in found)
    return {
        "title": f"{subject}: new key saved, not yet confirmed",
        "detail": f"{KEY_STORED}{named} {REFUSED_UNTIL_SHOWN}",
        "copies": _copies(found),
    }
