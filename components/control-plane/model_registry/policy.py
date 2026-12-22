"""Current model eligibility for an already authorized project context.

This is an internal policy query, not authentication or a gateway dispatch gate.
"""

from common import access_layers
from common.storage import storage_service
from data_classes.models import DataClass, ProjectClass, Settings
from django.db import connection, transaction
from integrations.gateway.selection import as_gateway

from .fingerprints import fingerprint
from .models import ModelApproval, ProviderKeyChoice


class ModelPolicyUnavailable(Exception):
    """No eligibility decision can safely be made from the available policy."""


class GatewayUnavailable(ModelPolicyUnavailable):
    """The gateway didn't give its model list or definitions.

    Routes that need the gateway's view answer 503 with ``GATEWAY_UNREACHABLE``,
    so a developer's client can say the gateway, not Keeplane, is the cause.
    """


# The reason runtime routes give with their 503 when the gateway is the cause.
GATEWAY_UNREACHABLE = {
    "error": "Keeplane's gateway can't be reached",
    "code": "gateway_unreachable",
}


def registry_rows(body, field):
    rows = body.get(field) if isinstance(body, dict) else None
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("id"), str)
        or not 0 < len(row["id"]) <= 256
        for row in rows
    ):
        raise ModelPolicyUnavailable("The gateway registry could not be verified")
    if len({row["id"] for row in rows}) != len(rows):
        raise ModelPolicyUnavailable("The gateway registry is ambiguous")
    return rows


def in_own_transaction():
    """Whether code, not only a test's wrapper, has opened a transaction.

    ``_from_testcase`` and ``connection.atomic_blocks`` are Django's own markers
    (``transaction.Atomic.__enter__`` uses them for its ``durable`` check). They are
    not public API: recheck this after a Django upgrade.
    """
    return any(
        not getattr(block, "_from_testcase", False)
        for block in getattr(connection, "atomic_blocks", ())
    )


@storage_service
class DjangoModelPolicy:
    def __init__(self, gateway, file_config=None):
        self.gateway, self.file_config = gateway, file_config

    def eligible_model_ids(
        self, project_id, personal_data=None, user_id=None, layers=True
    ):
        """Read policy on each call; never accept a client-provided data class.

        The caller must authenticate the developer and authorize project access
        first. All policy writers must lock Settings, as settings_change does.
        Provider-key availability and final dispatch require separate checks.
        ``personal_data`` is only for the gateway's request checks; see
        ``eligibility``.
        """
        return self.eligibility(
            project_id, personal_data, user_id, layers=layers
        )[0]

    def detection_on(self):
        """Whether request checks must inspect content now (read without a lock).

        A request that was not inspected because this said off is still held
        if detection is on by the time ``eligibility`` reads the locked policy.
        """
        return Settings.objects.filter(
            pk=1, classes_enabled=True, detection_enabled=True
        ).exists()

    def eligibility(
        self, project_id, personal_data=None, user_id=None, reasons=None, layers=True
    ):
        """Eligible models and the detection class the request is held to, if any.

        ``personal_data`` is None for advice (catalog, model choice, routing),
        which never sees a request. A gateway request check passes the
        detector's verdict (``personal_data.inspection.Verdict``). While data classes and
        detection are on, a held request (personal data found, or not
        checked in time) may use only models approved for the detection
        class, and also for the project's own class: detection never relaxes
        a project restriction. Otherwise nothing changes.

        ``user_id`` is the signed-in developer, when there is one, and goes to any
        installed access layer. ``reasons``, when given, is a dict that gets, for each
        model a layer left out, the layer's reason or an empty string. ``layers``
        False skips the access layers (usage recording).
        """
        if not isinstance(project_id, str) or not 0 < len(project_id) <= 64:
            raise ValueError("Choose a project context")
        gateway = as_gateway(self.gateway)
        status, listing = gateway.served_models()
        if status != 200:
            raise GatewayUnavailable("The gateway model list is unavailable")
        status, registry = gateway.list_model_definitions()
        if status != 200:
            raise GatewayUnavailable("The gateway definitions are unavailable")
        model_ids = {row["id"] for row in registry_rows(listing, "data")}
        resources = registry_rows(registry, "resources")
        return self._decide(
            project_id, personal_data, model_ids, resources, user_id, reasons, layers
        )

    def recordable_model_ids(self, project_id):
        """Models a developer may report usage of for this project (ADR 029).

        While the gateway answers, exactly ``eligible_model_ids`` without the access
        layers: spend a model made is always recorded. While it
        doesn't, Keeplane's own policy alone decides, so a task that ran
        before the gateway went down still has its usage recorded: the model
        must be set up in Keeplane (an approval with a saved gateway
        definition) and allowed for the project's data class, under the same
        lock and primary-database rule. Only the comparison with the
        gateway's current definition is left out, because it can't be made;
        it guards sending a request, and a usage report sends nothing. A
        model only present in the gateway, never set up, or not allowed for
        the project is still refused.
        """
        if not isinstance(project_id, str) or not 0 < len(project_id) <= 64:
            raise ValueError("Choose a project context")
        try:
            return self.eligibility(project_id, layers=False)[0]
        except GatewayUnavailable:
            return self._decide(project_id, None, None, None, layers=False)[0]

    def _decide(
        self,
        project_id,
        personal_data,
        model_ids,
        resources,
        user_id=None,
        reasons=None,
        layers=True,
    ):
        """The policy decision, narrowed by any installed access layer.

        The layers run after the locked decision, never inside its transaction. They
        can only remove models, so a model one leaves out is not eligible ("not
        allowed by an installed policy"); with none installed, or with ``layers``
        False, nothing changes. ``reasons``, when given, gets each removed model with
        the layer's short reason, or an empty string.
        """
        eligible, held_class = self._decide_locked(
            project_id, personal_data, model_ids, resources
        )
        if layers and eligible and access_layers.installed():
            if in_own_transaction():
                # A layer can take seconds; never while a caller holds row locks.
                raise RuntimeError(
                    "Access layers must not run inside a database transaction"
                )
            allowed, given = access_layers.restrict(
                {"project_id": project_id, "user_id": user_id},
                "models",
                sorted(eligible),
            )
            if reasons is not None:
                reasons.update({m: given.get(m, "") for m in eligible - set(allowed)})
            eligible = frozenset(allowed)
        return eligible, held_class

    def _decide_locked(self, project_id, personal_data, model_ids, resources):
        """The locked policy decision; ``model_ids`` None means without the gateway."""
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_is_in_recovery()")
                    if cursor.fetchone() != (False,):
                        raise ModelPolicyUnavailable(
                            "Policy requires the primary database"
                        )
            # Match the existing class/approval writer lock, without creating
            # missing policy or caching an earlier decision across requests.
            settings = Settings.objects.select_for_update().filter(pk=1).first()
            if settings is None:
                # A fresh installation (issue #249): no admin has saved a
                # data-class or model setting yet, so data classes are off
                # (Spec 005 ST18) and no model is approved. Every approval is
                # written under settings_change, which creates this row first,
                # so with no approval there is nothing to allow.
                if not ModelApproval.objects.exists():
                    return frozenset(), None
                # An approval without the row is lost policy, unless a first
                # policy write committed since the read above.
                settings = Settings.objects.select_for_update().filter(pk=1).first()
                if settings is None:
                    raise ModelPolicyUnavailable("Data-class settings are missing")
            class_name = held_class = None
            if settings.classes_enabled:
                class_id = (
                    ProjectClass.objects.filter(pk=project_id)
                    .values_list("data_class_id", flat=True)
                    .first()
                )
                if class_id is not None:
                    class_name = (
                        DataClass.objects.filter(pk=class_id)
                        .values_list("name", flat=True)
                        .first()
                    )
                    if class_name is None:
                        raise ModelPolicyUnavailable("The project class is missing")
                if (
                    personal_data is not None
                    and settings.detection_enabled
                    and getattr(personal_data, "held", True) is not False
                ):
                    held_class = (
                        DataClass.objects.filter(pk=settings.detection_class_id)
                        .values_list("name", flat=True)
                        .first()
                    )
                    if held_class is None:
                        raise ModelPolicyUnavailable("The detection class is missing")
            eligible = set()
            approvals = (
                ModelApproval.objects.all()
                if model_ids is None
                else ModelApproval.objects.filter(pk__in=model_ids)
            )
            for approval in approvals:
                classes = approval.approved_classes
                if (
                    not isinstance(classes, list)
                    or any(not isinstance(name, str) for name in classes)
                    or len(set(classes)) != len(classes)
                    or approval.key_choice not in ProviderKeyChoice.values
                ):
                    raise ModelPolicyUnavailable("Model setup is incomplete")
                if resources is None:
                    # Without the gateway: set up in Keeplane, definition saved.
                    current = approval.gateway_fingerprint
                else:
                    current = fingerprint(approval.pk, resources, self.file_config)
                if current and current == approval.gateway_fingerprint:
                    if (class_name is None or class_name in classes) and (
                        held_class is None or held_class in classes
                    ):
                        eligible.add(approval.pk)
            return frozenset(eligible), held_class
