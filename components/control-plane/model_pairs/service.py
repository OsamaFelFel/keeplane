"""Which pairs a developer may use, and the two checks that decide it (ADR 035 section 5).

Each model of a pair must be allowed for the project and its data class on its own
(the same policy check as any model), because the advisor reads the task and parts of
the conversation. The pairs that remain are offered to any installed access layer
(kind ``model_pairs``, the pair names, in name order), and then each remaining pair's
models are offered to the layers for their roles (``role:executor``, ``role:advisor``).
With no layer installed nothing is narrowed. Layers run outside database transactions.
"""

from common import access_layers

from .models import ModelPair

MAX_REASON = 200


class PairRefused(Exception):
    """The task can't use this pair; ``reason`` is short, plain ASCII, for the developer."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = ascii_reason(reason)


def ascii_reason(text):
    text = "".join(c if 32 <= ord(c) < 127 else " " for c in str(text))
    return " ".join(text.split())[:MAX_REASON]


def sentence(text):
    text = ascii_reason(text).rstrip(" .")
    return text + "." if text else ""


def _why(model, reasons):
    """The wording for a model that is not allowed, with a layer's reason if it gave one."""
    if model in reasons:
        detail = reasons[model]
        return "not allowed by an installed policy" + (": " + detail if detail else "")
    return "not allowed for this project"


def role_reasons(context, pairs):
    """``(ok_executors, ok_advisors, reasons)`` for the models of ``pairs``.

    ``reasons`` maps ``("executor" | "advisor", model)`` to the layer's reason.
    """
    allowed, reasons = {}, {}
    for role in ("executor", "advisor"):
        models = sorted({getattr(pair, role + "_model") for pair in pairs})
        left, given = access_layers.restrict(context, "role:" + role, models)
        allowed[role] = set(left)
        for model in models:
            if model not in allowed[role]:
                reasons[(role, model)] = given.get(model, "")
    return allowed["executor"], allowed["advisor"], reasons


def usable(policy, project_id, user_id):
    """The pairs the developer may use now, in name order.

    Returns ``(pairs, state)`` where ``state`` holds what ``choose`` needs to explain a
    refusal. Raises the policy's own errors when the policy can't be read.
    """
    context = {"project_id": project_id, "user_id": user_id}
    left_out = {}
    eligible = policy.eligibility(project_id, None, user_id, left_out)[0]
    everything = list(ModelPair.objects.order_by("name"))
    both = [
        p for p in everything
        if p.executor_model in eligible and p.advisor_model in eligible
    ]
    names, named_reasons = access_layers.restrict(
        context, "model_pairs", [p.name for p in both]
    )
    offered = [p for p in both if p.name in set(names)]
    executors, advisors, roles = role_reasons(context, offered)
    final = [
        p for p in offered
        if p.executor_model in executors and p.advisor_model in advisors
    ]
    return final, {
        "everything": everything,
        "eligible": eligible,
        "left_out": left_out,
        "offered": offered,
        "layer_reasons": named_reasons,
        "roles": roles,
    }


def choose(policy, project_id, user_id, name):
    """``(pair, note)`` for a task that asked for pair ``name``, or ``PairRefused``.

    The asked pair is used when the developer may use it. When an installed policy
    left it out of the pairs offered, the first pair left in the list is used and the
    note says so; when none is left the task is refused with the reason. A pair whose
    model is not allowed for the project, or may not hold its role, refuses the task:
    Keeplane does not quietly run without the advisor.
    """
    final, state = usable(policy, project_id, user_id)
    asked = next((p for p in state["everything"] if p.name == name), None)
    if asked is None:
        raise PairRefused("There is no pair with that name, so nothing was sent.")
    problems = []
    for role in ("executor", "advisor"):
        model = getattr(asked, role + "_model")
        if model not in state["eligible"]:
            problems.append(
                "The %s %s is %s." % (role, model, _why(model, state["left_out"]))
            )
    if problems:
        raise PairRefused(" ".join(problems) + " Nothing was sent.")
    if asked in state["offered"]:
        if asked in final:
            return asked, None
        for role in ("executor", "advisor"):
            model = getattr(asked, role + "_model")
            if (role, model) in state["roles"]:
                detail = state["roles"][(role, model)]
                raise PairRefused(
                    "The %s %s may not hold that role%s Nothing was sent."
                    % (role, model, ": " + sentence(detail) if detail else ".")
                )
    if final:
        other = final[0]
        return other, (
            "The pair %s isn't available to you, so this task uses the pair %s instead."
            % (name, other.name)
        )
    detail = state["layer_reasons"].get(name)
    raise PairRefused(
        "The pair %s isn't available to you%s No other pair is available, so "
        "nothing was sent." % (name, ": " + sentence(detail) if detail else ".")
    )


def describe(pair):
    return {
        "name": pair.name,
        "executor": pair.executor_model,
        "advisor": pair.advisor_model,
        "advice_limit": pair.advice_limit,
    }
