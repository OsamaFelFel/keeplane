"""Private metadata-only policy decisions for a gateway integration."""

import hmac
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

from accounts.authentication import RuntimeSessionAuthentication, runtime_bearer_only
from accounts.cli_credentials import RuntimeIdentity
from common.api import DATA_CLASSES, IDENTITY, MODEL_GATEWAY, MODEL_GATEWAY_COPIES
from common.errors import StorageUnavailable
from common.middleware import CHECK_LIMIT
from django.conf import settings
from django.db import DatabaseError
from django.views.decorators.cache import never_cache
from personal_data.inspection import NOT_SENT, Verdict, inspector, request_text
from projects.access import organization_project_access
from request_records.tls import ENVIRON_KEY as RECORDS
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .authorization import DjangoModelAuthorization, ModelAccessDenied
from .developer_keys import DeveloperKeyMissing
from .guard_status import installed_gate, per_copy_check, valid_copy_name
from .held_request_records import FINAL_CHECK_REASONS, record_held_request
from .installed_runtime import unique_pairs
from .model_answer_records import record_sent_request
from .models import ModelApproval, ProviderKeyChoice
from .personal_dispatch import DjangoPersonalDispatch
from .policy import ModelPolicyUnavailable
from .provider_keys import DjangoSharedKeyAvailability
from .runtime_views import model_policy


PROMPT_CACHE_OFF = (
    "Provider prompt caching is turned off for this project's data class, so "
    "nothing was sent."
)


def private_key(filename):
    """Read current private credentials; no client may select the file."""
    path = Path(filename)
    if not path.is_absolute():
        raise ModelPolicyUnavailable("Gateway authorization is unavailable")
    try:
        with path.open("rb") as source:
            raw = source.read(259)
    except OSError:
        raise ModelPolicyUnavailable("Gateway authorization is unavailable")
    key = raw.strip()
    if len(raw) > 258 or not re.fullmatch(rb"[A-Za-z0-9_-]{32,256}", key):
        raise ModelPolicyUnavailable("Gateway authorization is unavailable")
    return key


def gateway_key():
    return private_key(settings.RUNTIME_AUTHORIZER_KEY_FILE)


class OperatorValidationUnavailable(APIException):
    status_code = 503

    def __init__(self):
        super().__init__({"error": "Operator validation is unavailable"})


class OperatorValidationAuthentication(BaseAuthentication):
    """Both current private credentials, never a browser cookie or user Bearer."""

    def authenticate(self, request):
        supplied = re.fullmatch(
            r"Bearer ([A-Za-z0-9_-]{32,256})",
            request.headers.get("Authorization", ""),
            flags=re.IGNORECASE,
        )
        callback = request.headers.get("X-Keeplane-Gateway-Credential", "")
        try:
            expected = private_key(os.environ.get("GATEWAY_RUNTIME_KEY_FILE", ""))
            expected_callback = gateway_key()
        except ModelPolicyUnavailable:
            raise OperatorValidationUnavailable() from None
        if (
            os.environ.get("GATEWAY_MODE", "managed") != "managed"
            or request.headers.get("X-Keeplane-Installed-Runtime") != "operator"
            or supplied is None
            or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", callback)
            or not hmac.compare_digest(supplied[1].encode("ascii"), expected)
            or not hmac.compare_digest(callback.encode("ascii"), expected_callback)
        ):
            raise AuthenticationFailed({"error": "Operator validation is unavailable"})
        return SimpleNamespace(is_authenticated=True), None


class RuntimeKeyCheckUnavailable(APIException):
    status_code = 503

    def __init__(self):
        super().__init__({"error": "Gateway authorization is unavailable"})


class RuntimeKeyAuthentication(BaseAuthentication):
    """Keeplane's own setup probe on a customer-run gateway, and nothing else.

    Admits the gateway's current runtime key as the Bearer value together with
    the private callback key. Never a browser cookie, a developer session or a
    CLI sign-in: none of them is read, and none can equal the runtime key.
    """

    def authenticate(self, request):
        if os.environ.get("GATEWAY_MODE", "managed") != "existing":
            # A managed gateway validates on its installed operator listener.
            raise AuthenticationFailed(
                {"error": "Managed gateways use the installed runtime checks"}
            )
        supplied = re.fullmatch(
            r"Bearer ([A-Za-z0-9_-]{32,256})",
            request.headers.get("Authorization", ""),
            flags=re.IGNORECASE,
        )
        callback = request.headers.get("X-Keeplane-Gateway-Credential", "")
        try:
            expected = private_key(os.environ.get("GATEWAY_RUNTIME_KEY_FILE", ""))
            expected_callback = gateway_key()
        except ModelPolicyUnavailable:
            raise RuntimeKeyCheckUnavailable() from None
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", callback):
            callback = ""
        # Both comparisons always run, each in constant time.
        runtime_ok = hmac.compare_digest(
            supplied[1].encode("ascii") if supplied else b"", expected
        )
        callback_ok = hmac.compare_digest(callback.encode("ascii"), expected_callback)
        if not (runtime_ok and callback_ok):
            raise AuthenticationFailed(
                {"error": "Only Keeplane's runtime key is accepted"}
            )
        return SimpleNamespace(is_authenticated=True), None


def callback_metadata(
    request, *, selected=False, with_project=True, copy=False, cache=False
):
    """The check's metadata; ``copy`` requires the sending gateway copy's name.

    ``cache`` is the installed entry check, which may also say whether the
    request carries prompt-cache breakpoints (``"prompt_cache"``, a boolean).
    """
    expected = gateway_key()
    supplied = request.headers.get("X-Keeplane-Gateway-Credential", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", supplied) or not hmac.compare_digest(
        supplied.encode("ascii"), expected
    ):
        return Response({"error": "Gateway credential is invalid"}, status=403)
    if request.content_type != "application/json":
        return Response({"error": "Send JSON metadata"}, status=415)
    raw = request.read(MAX_CHECKED_BODY + 1)
    if len(raw) > MAX_CHECKED_BODY:
        return Response({"error": "Authorization metadata is too large"}, status=413)
    try:
        body = json.loads(raw, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeDecodeError, RecursionError):
        if len(raw) > 4096:
            return Response(
                {"error": "Authorization metadata is too large"}, status=413
            )
        return Response({"error": "Send valid JSON metadata"}, status=400)
    # The project is read from a request header by the gateway. From gateway
    # 1.7 a header sent more than once arrives as a list: one value is that
    # value, two or more are refused below (never "the first wins").
    if with_project and isinstance(body, dict):
        project = body.get("project_id")
        if isinstance(project, list) and len(project) == 1:
            body["project_id"] = project[0]
    # A request check may carry the request's messages for personal-data
    # detection (Spec 005 ST20); metadata alone keeps its 4 KiB limit.
    messages = MISSING
    if with_project and isinstance(body, dict) and "messages" in body:
        messages = body.pop("messages")
    elif len(raw) > 4096:
        return Response({"error": "Authorization metadata is too large"}, status=413)
    fields = {"model_id"}
    if with_project:
        fields.add("project_id")
    if selected:
        fields.add("definition_fingerprint")
    if copy:
        fields.add("gateway_copy")
    if cache and isinstance(body, dict) and "prompt_cache" in body:
        if type(body["prompt_cache"]) is not bool:
            return Response({"error": "Send only a project ID and model ID"}, status=400)
        fields.add("prompt_cache")
    if (
        not isinstance(body, dict)
        or set(body) != fields
        or (
            with_project
            and (
                not isinstance(body["project_id"], str)
                or not 0 < len(body["project_id"]) <= 64
            )
        )
        or not isinstance(body["model_id"], str)
        or not 0 < len(body["model_id"]) <= 256
        or (
            selected
            and (
                not isinstance(body["definition_fingerprint"], str)
                or not re.fullmatch(r"[a-f0-9]{64}", body["definition_fingerprint"])
            )
        )
        or (copy and not valid_copy_name(body["gateway_copy"]))
    ):
        message = (
            "Send only a project ID and model ID"
            if with_project
            else "Send only model validation metadata"
        )
        return Response({"error": message}, status=400)
    if messages is not MISSING:
        body["messages"] = messages
    return body


# The largest request check read: metadata plus the request's messages.
# A larger one is refused before any decision, never passed on unchecked.
MAX_CHECKED_BODY = CHECK_LIMIT
MISSING = object()


def personal_data_verdict(policy, body):
    """Inspect the request only while detection is on; text never leaves here.

    While detection reads as off, the request is marked not inspected: the
    locked policy read ignores that unless detection was turned on in
    between, and then holds the request.
    """
    if not policy.detection_on():
        return Verdict(True, NOT_SENT)
    text = request_text(body.get("messages")) if "messages" in body else None
    return inspector().check(text)


def held_request(hold, verdict):
    """Record a request held back by detection (Spec 006 ST21, ADR 025).

    Never raises and never changes the decision; see held_request_records.
    """
    record_held_request(hold, verdict)


ENTRY, FINAL = "entry", "final"


def records_hold(check, verdict):
    """Whether this check records a hold (see held_request_records).

    The entry check records every hold. The final check, run per backend
    attempt, records only reasons the entry check may not have met.
    """
    if check == ENTRY:
        return True
    return check == FINAL and getattr(verdict, "reason", None) in FINAL_CHECK_REASONS


def authorized_model(request, body, *, record_hold=None, refuse=None):
    """Authorize; at a recording gateway check, also record a held request.

    ``record_hold`` is ENTRY, FINAL or None (this check never records).
    ``refuse`` may raise ModelAccessDenied for an authorized request; it runs
    before any hold is recorded, so a request refused by it records none.
    """
    policy = model_policy()
    verdict = personal_data_verdict(policy, body)
    try:
        result = DjangoModelAuthorization(
            RuntimeIdentity(IDENTITY),
            policy,
            project_access=organization_project_access,
        ).authorize(
            request.auth, body["project_id"], body["model_id"], personal_data=verdict
        )
    except ModelAccessDenied as error:
        if error.held is not None and records_hold(record_hold, verdict):
            held_request(error.held, verdict)
        raise
    if refuse is not None:
        refuse(result)
    if "held_class" in result and records_hold(record_hold, verdict):
        held_request({**result, "allowed": True}, verdict)
    return result, verdict


def decision(result):
    """The response: actor, project and model only, as before detection."""
    return {key: result[key] for key in ("actor_id", "project_id", "model_id")}


@never_cache
@runtime_bearer_only
@api_view(["POST"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def authorize(request, *, selected=False):
    """The shared check a customer-run gateway calls.

    `/internal/runtime/authorize` is the route check, once per request: in
    customer-run mode it writes the "Held-back requests" record when detection
    holds the request, and never a "Model answers" record. The `/selected`
    variant is the last check before the model, run again for each backend
    attempt: in customer-run mode it writes the "Model answers" record, and a
    held-back record only when detection was down, too slow or failed there.
    A managed gateway records on its installed checks instead, so `/selected`
    refuses there and the plain check records no hold.
    """
    try:
        body = callback_metadata(request)
        if isinstance(body, Response):
            return body
        if selected and os.environ.get("GATEWAY_MODE", "managed") == "managed":
            return Response(
                {"error": "Managed gateways use the installed runtime checks"},
                status=503,
            )
        managed = os.environ.get("GATEWAY_MODE", "managed") == "managed"
        result, _ = authorized_model(
            request,
            body,
            record_hold=None if managed else (FINAL if selected else ENTRY),
        )
        DjangoSharedKeyAvailability(
            MODEL_GATEWAY, os.environ.get("PROVIDER_KEY_DIR", "")
        ).require_available(result["model_id"])
    except ModelAccessDenied as error:
        return Response({"error": error.message}, status=error.status)
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Gateway authorization is unavailable"}, status=503)
    if selected:
        # The final check before the model: the request is sent from here on.
        record_sent_request(result)
    return Response(decision(result))


@never_cache
@runtime_bearer_only
@api_view(["POST"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def authorize_installed(request, *, selected=False):
    """Fixed operator enrollment only; this does not install a public listener."""
    try:
        body = callback_metadata(
            request,
            selected=selected,
            copy=per_copy_check(),
            cache=not selected,
        )
        if isinstance(body, Response):
            return body
        prompt_cache = body.pop("prompt_cache", False)
        if os.environ.get("GATEWAY_MODE", "managed") != "managed":
            raise ModelPolicyUnavailable("Managed runtime installation is required")
        # In Kubernetes (ADR 027) the sending copy's own confirmed guard-status
        # row and applied state; otherwise the private declaration file.
        enrollment = installed_gate(
            body,
            MODEL_GATEWAY,
            settings.RUNTIME_GUARD_MANIFEST_FILE,
            os.environ.get("PROVIDER_KEY_DIR", ""),
            MODEL_GATEWAY_COPIES,
        ).require_installed(body["model_id"], body.get("definition_fingerprint"))
        body.pop("gateway_copy", None)
        def caching(result):
            # D108: the class decides, never the client's header. Caching is on
            # unless the project's class (or the class a detected request is
            # handled as) turns it off. Checked before a hold is recorded.
            if prompt_cache and not DATA_CLASSES.prompt_caching_allowed(
                result["project_id"], result.get("held_class")
            ):
                raise ModelAccessDenied(403, PROMPT_CACHE_OFF)

        result, _ = authorized_model(
            request,
            body,
            record_hold=FINAL if selected else ENTRY,
            refuse=caching,
        )
        if not selected and enrollment["key_choice"] == "personal":
            # Missing keys must fail before native backend selection, where a
            # failed token exchange would change the enrolled backend's health.
            # Discard this private value; the final transport resolves it again.
            DjangoPersonalDispatch(
                RuntimeIdentity(IDENTITY),
                model_policy(),
                MODEL_GATEWAY,
                os.environ.get("PROVIDER_KEY_DIR", ""),
                project_access=organization_project_access,
            ).resolve(
                request.auth,
                body["project_id"],
                body["model_id"],
                definition_fingerprint=enrollment["fingerprint"],
            )
    except DeveloperKeyMissing:
        return Response({"error": "Add or replace your provider key"}, status=403)
    except ModelAccessDenied as error:
        return Response({"error": error.message}, status=error.status)
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Gateway authorization is unavailable"}, status=503)
    if selected:
        # The final check before the model: the request is sent from here on.
        record_sent_request(result)
    response = Response(decision(result))
    # Set only by the TLS server with request records turned on. Every check of
    # the entry call has passed here, so only an allowed request gets an id.
    records = request.META.get(RECORDS)
    if records is not None and not selected:
        request_id = records.give(request.user.pk, result)
        if request_id is not None:
            response["x-keeplane-request-id"] = request_id
    return response


@never_cache
@runtime_bearer_only
@api_view(["POST"])
@authentication_classes([OperatorValidationAuthentication])
@permission_classes([IsAuthenticated])
def authorize_operator_validation(request):
    """Preserve private raw-listener validation; never authorize developer work."""
    try:
        body = callback_metadata(request, selected=True, with_project=False)
        if isinstance(body, Response):
            return body
    except ModelPolicyUnavailable:
        return Response({"error": "Operator validation is unavailable"}, status=503)
    try:
        if ModelApproval.objects.filter(
            pk=body["model_id"], key_choice=ProviderKeyChoice.PERSONAL
        ).exists():
            return Response(
                {"error": "Personal models use their provider check"}, status=403
            )
    except DatabaseError:
        return Response({"error": "Operator validation is unavailable"}, status=503)
    # This privileged callback deliberately does not attest approval, enrollment or
    # user access: model setup validates before approval and while enrollment is off.
    return Response({"allowed": True})


@never_cache
@runtime_bearer_only
@api_view(["POST"])
@authentication_classes([RuntimeKeyAuthentication])
@permission_classes([IsAuthenticated])
def authorize_runtime_key(request):
    """The key-only check for unmarked traffic on a customer-run gateway.

    Keeplane's own model setup probe reaches each model through `gateway.url`
    with the gateway's runtime key and no developer session; the model's
    backend check sends it here instead of to `/selected`. It reads no body and
    attests no developer, project, approval or class: only that Keeplane sent it.
    """
    return Response({"allowed": True})
