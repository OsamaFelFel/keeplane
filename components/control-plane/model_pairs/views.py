"""Admin routes for pairs: ``api/pairs`` and ``api/pairs/<name>`` (ADR 035 section 5)."""

import re

from common import access_layers
from common.api import AUDIT, action_error, admin, failure, settings_result
from common.storage import settings_change
from django.db import IntegrityError
from model_registry.models import ModelApproval
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import DEFAULT_LIMIT, MAX_LIMIT, MIN_LIMIT, ModelPair
from .service import ascii_reason, describe, sentence

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
FIELDS = {"executor_model", "advisor_model", "advice_limit"}


def shown(pair):
    row = describe(pair)
    return {
        "name": row["name"],
        "executor_model": row["executor"],
        "advisor_model": row["advisor"],
        "advice_limit": row["advice_limit"],
        "created_by": pair.created_by,
        "created_at": pair.created_at.isoformat(),
    }


def model_id(value, what):
    if not isinstance(value, str) or not 0 < len(value) <= 256:
        raise ValueError("Choose the " + what + " model")
    return value


def limit(value):
    if type(value) is not int or not MIN_LIMIT <= value <= MAX_LIMIT:
        raise ValueError(
            "Advice limit must be a whole number from %d to %d" % (MIN_LIMIT, MAX_LIMIT)
        )
    return value


def checked(executor, advisor, changed, user):
    """A failure response, or None: two approved models that may hold their roles.

    Installed access layers are asked for each model that is new in the pair, never
    inside a database transaction. Wording stays general.
    """
    if executor == advisor:
        return failure(400, "A pair needs two different models")
    for role, model in (("executor", executor), ("advisor", advisor)):
        if not ModelApproval.objects.filter(pk=model).exists():
            return failure(400, "%s isn't a model Keeplane has set up" % ascii_reason(model))
    for role, model in changed:
        allowed, reasons = access_layers.restrict(
            {"project_id": None, "user_id": str(user["id"])}, "role:" + role, [model]
        )
        if model not in allowed:
            detail = reasons.get(model)
            return failure(
                403,
                ascii_reason(
                    "%s may not be the %s%s"
                    % (model, role, ": " + sentence(detail) if detail else ".")
                ),
            )
    return None


@api_view(["GET", "POST"])
def pairs(request):
    user, denied = admin(request)
    if denied:
        return denied
    if request.method == "GET":
        return Response({"pairs": [shown(p) for p in ModelPair.objects.order_by("name")]})
    denied = action_error(request)
    if denied:
        return denied
    body = request.data
    if set(body) - FIELDS - {"name"} or not {"name", "executor_model", "advisor_model"} <= set(body):
        return failure(400, "Send a name, an executor model and an advisor model")
    name = body["name"]
    if not isinstance(name, str) or NAME.fullmatch(name) is None:
        return failure(400, "A pair name uses lower-case letters, digits and hyphens")
    try:
        executor = model_id(body["executor_model"], "executor")
        advisor = model_id(body["advisor_model"], "advisor")
        advice = limit(body.get("advice_limit", DEFAULT_LIMIT))
    except ValueError as error:
        return failure(400, str(error))
    denied = checked(
        executor, advisor, [("executor", executor), ("advisor", advisor)], user
    )
    if denied:
        return denied

    def add():
        try:
            with settings_change():
                if ModelPair.objects.filter(name=name).exists():
                    return failure(409, "A pair with that name exists")
                pair = ModelPair.objects.create(
                    name=name,
                    executor_model=executor,
                    advisor_model=advisor,
                    advice_limit=advice,
                    created_by=user["username"],
                )
                AUDIT.record_in_transaction(
                    "settings", user["id"], user["username"],
                    "Added the pair %s: executor %s, advisor %s, advice limit %d"
                    % (name, executor, advisor, advice),
                )
        except IntegrityError:
            return failure(409, "A pair with that name exists")
        return Response(shown(pair), status=201)

    return settings_result(add)


@api_view(["GET", "PATCH", "DELETE"])
def pair_detail(request, name):
    user, denied = admin(request)
    if denied:
        return denied
    pair = ModelPair.objects.filter(name=name).first()
    if request.method == "GET":
        return Response(shown(pair)) if pair else failure(404, "No such pair")
    denied = action_error(request)
    if denied:
        return denied
    if pair is None:
        return failure(404, "No such pair")
    if request.method == "DELETE":

        def remove():
            with settings_change():
                if ModelPair.objects.filter(pk=pair.pk).delete()[0]:
                    AUDIT.record_in_transaction(
                        "settings", user["id"], user["username"], "Removed the pair " + name
                    )
            return Response(status=204)

        return settings_result(remove)
    body = request.data
    if not body or set(body) - FIELDS:
        return failure(400, "Send the executor model, advisor model or advice limit")
    try:
        executor = model_id(body.get("executor_model", pair.executor_model), "executor")
        advisor = model_id(body.get("advisor_model", pair.advisor_model), "advisor")
        advice = limit(body.get("advice_limit", pair.advice_limit))
    except ValueError as error:
        return failure(400, str(error))
    changed = [
        (role, model)
        for role, model, before in (
            ("executor", executor, pair.executor_model),
            ("advisor", advisor, pair.advisor_model),
        )
        if model != before
    ]
    denied = checked(executor, advisor, changed, user)
    if denied:
        return denied

    def change():
        with settings_change():
            current = ModelPair.objects.filter(name=name).first()
            if current is None:
                return failure(404, "No such pair")
            current.executor_model = executor
            current.advisor_model = advisor
            current.advice_limit = advice
            current.save(update_fields=["executor_model", "advisor_model", "advice_limit"])
            AUDIT.record_in_transaction(
                "settings", user["id"], user["username"],
                "Changed the pair %s: executor %s, advisor %s, advice limit %d"
                % (name, executor, advisor, advice),
            )
        return Response(shown(current))

    return settings_result(change)
