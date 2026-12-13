"""Data-class settings and model approvals in Django transactions."""

import uuid

from common.storage import settings_change, storage_service
from django.db.models import Count, Max
from model_registry.models import ModelApproval
from personal_data.inspection import detection_available

from .contracts import (
    CLASS_IN_USE,
    DETECTION_DEFAULT,
    NOT_INSTALLED,
    STARTERS,
    DataClassError,
)
from .models import DataClass, ProjectClass, Settings


@storage_service
class DjangoDataClassStore:
    def __init__(self, audit):
        self.audit = audit

    def prompt_caching_allowed(self, project_id, held_class=None):
        """Whether provider prompt caching may be used for this project's request.

        On unless data classes are enabled and the project's class (or the
        class a detected request is handled as) turns it off. A project with
        no class keeps the default, on.
        """
        if not self.enabled():
            return True
        class_id = (
            ProjectClass.objects.filter(pk=project_id)
            .values_list("data_class_id", flat=True)
            .first()
        )
        off = DataClass.objects.filter(prompt_caching=False)
        if class_id is not None and off.filter(pk=class_id).exists():
            return False
        return held_class is None or not off.filter(name=held_class).exists()

    def stored_answers_allowed(self, project_id):
        """Whether CI may store answers for this project (ADR 034 section 6).

        On when data classes are off or the project has no class (as for
        provider caching); otherwise the project's class must allow it.
        """
        if not self.enabled():
            return True
        allowed = (
            ProjectClass.objects.filter(pk=project_id)
            .values_list("data_class__stored_answers_allowed", flat=True)
            .first()
        )
        return True if allowed is None else bool(allowed)

    def web_access_allowed(self, project_id):
        """Whether the project's data class allows web access (ADR 036 section 3).

        On when data classes are off or the project has no class; otherwise the
        project's class must allow it.
        """
        if not self.enabled():
            return True
        allowed = (
            ProjectClass.objects.filter(pk=project_id)
            .values_list("data_class__web_access", flat=True)
            .first()
        )
        return True if allowed is None else bool(allowed)

    def _rows(self):
        return list(
            DataClass.objects.order_by("position", "name").values_list("id", "name")
        )

    def _caching(self):
        return dict(DataClass.objects.values_list("id", "prompt_caching"))

    def _stored(self):
        return dict(DataClass.objects.values_list("id", "stored_answers_allowed"))

    def _web(self):
        return dict(DataClass.objects.values_list("id", "web_access"))

    def _approvals(self):
        return list(
            ModelApproval.objects.order_by("model_id").values_list(
                "model_id", "approved_classes"
            )
        )

    def enabled(self):
        return Settings.objects.filter(pk=1, classes_enabled=True).exists()

    def _require_enabled(self):
        if not self.enabled():
            raise DataClassError(409, "Turn on data classes first")

    def set_enabled(self, enabled, actor=None):
        if type(enabled) is not bool:
            raise DataClassError(400, "Choose whether to use data classes")
        with settings_change() as settings:
            starters = enabled and not DataClass.objects.exists()
            if starters:
                DataClass.objects.bulk_create(
                    [
                        DataClass(id=identifier, name=name, position=position)
                        for position, (identifier, name) in enumerate(STARTERS)
                    ]
                )
            if settings.classes_enabled != enabled:
                settings.classes_enabled = enabled
                settings.save(update_fields=["classes_enabled"])
                if actor:
                    self.audit.record_in_transaction(
                        "settings",
                        *actor,
                        "Turned data classes "
                        + ("on" if enabled else "off")
                        + (
                            "; added starter classes: "
                            + ", ".join(name for _, name in STARTERS)
                            if starters
                            else ""
                        ),
                    )
        return {"enabled": enabled}

    def detection(self):
        """Personal-data detection settings (Spec 005 ST20); off by default."""
        settings = Settings.objects.filter(pk=1).values(
            "detection_enabled", "detection_class_id"
        ).first() or {"detection_enabled": False, "detection_class_id": None}
        class_id = settings["detection_class_id"]
        if class_id is None and DataClass.objects.filter(pk=DETECTION_DEFAULT).exists():
            class_id = DETECTION_DEFAULT
        return {
            "enabled": settings["detection_enabled"],
            "class_id": class_id,
            "available": bool(detection_available()),
        }

    def set_detection(self, body, actor=None):
        if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
            raise DataClassError(400, "Choose whether to detect personal data")
        if set(body) - {"enabled", "class_id"}:
            raise DataClassError(400, "Send only detection settings")
        with settings_change() as settings:
            self._require_enabled()
            class_id = body.get("class_id", settings.detection_class_id)
            if class_id is None:
                class_id = DETECTION_DEFAULT
            if not isinstance(class_id, str):
                raise DataClassError(400, "Choose a class for detected requests")
            row = DataClass.objects.filter(pk=class_id).first()
            if row is None:
                raise DataClassError(400, "Choose a class for detected requests")
            if (
                body["enabled"]
                and not settings.detection_enabled
                and not detection_available()
            ):
                raise DataClassError(409, NOT_INSTALLED)
            previous = settings.detection_class or DataClass.objects.filter(
                pk=DETECTION_DEFAULT
            ).first()
            changes = []
            if body["enabled"] and not settings.detection_enabled:
                changes.append(
                    "Turned personal-data detection on; "
                    f"detected requests handled as {row.name}"
                )
            elif settings.detection_enabled and not body["enabled"]:
                changes.append("Turned personal-data detection off")
            if (previous is None or previous.pk != row.pk) and not (
                body["enabled"] and not settings.detection_enabled
            ):
                changes.append(
                    "Changed the class for detected requests: "
                    f"{previous.name if previous else 'none'} to {row.name}"
                )
            settings.detection_enabled = body["enabled"]
            settings.detection_class = row
            settings.save(update_fields=["detection_enabled", "detection_class"])
            if actor and changes:
                self.audit.record_in_transaction("settings", *actor, "; ".join(changes))
        return {"enabled": body["enabled"], "class_id": row.pk}

    def list(self, effective_model_ids=None):
        approvals = self._approvals()
        counts = dict(
            ProjectClass.objects.values("data_class_id")
            .annotate(count=Count("project_id"))
            .values_list("data_class_id", "count")
        )
        caching = self._caching()
        stored = self._stored()
        web = self._web()
        return [
            {
                "id": identifier,
                "name": name,
                "prompt_caching": caching.get(identifier, True),
                "stored_answers_allowed": stored.get(identifier, False),
                "web_access": web.get(identifier, True),
                "approved_model_ids": [
                    model_id
                    for model_id, classes in approvals
                    if name in classes
                    and (effective_model_ids is None or model_id in effective_model_ids)
                ],
                "project_count": counts.get(identifier, 0),
            }
            for identifier, name in self._rows()
        ]

    def _set_models(self, old_name, new_name, model_ids):
        for model in ModelApproval.objects.all():
            revised = [item for item in model.approved_classes if item != old_name]
            if model.pk in model_ids:
                revised.append(new_name)
            if revised != model.approved_classes:
                model.approved_classes = revised
                model.save(update_fields=["approved_classes"])

    def add(self, body, effective_model_ids=None, actor=None):
        with settings_change():
            self._require_enabled()
            name = self._validate(
                body.get("name"),
                body.get("approved_model_ids"),
                effective_model_ids=effective_model_ids,
            )
            last = DataClass.objects.aggregate(position=Max("position"))["position"]
            identifier = uuid.uuid4().hex
            caching = self._caching_choice(body, True)
            stored = self._stored_choice(body, False)
            web = self._web_choice(body, True)
            DataClass.objects.create(
                id=identifier,
                name=name,
                position=0 if last is None else last + 1,
                prompt_caching=caching,
                stored_answers_allowed=stored,
                web_access=web,
            )
            self._set_models(None, name, body["approved_model_ids"])
            if actor:
                self.audit.record_in_transaction(
                    "settings",
                    *actor,
                    f"Added data class {name}; approved models: {', '.join(body['approved_model_ids']) or 'none'}"
                    + ("" if caching else "; provider prompt caching off")
                    + ("; stored answers for CI allowed" if stored else "")
                    + ("" if web else "; web access off"),
                )
        return {
            "id": identifier,
            "name": name,
            "prompt_caching": caching,
            "stored_answers_allowed": stored,
            "web_access": web,
            "approved_model_ids": body["approved_model_ids"],
            "project_count": 0,
        }

    def edit(self, identifier, body, effective_model_ids=None, actor=None):
        with settings_change():
            self._require_enabled()
            row = DataClass.objects.filter(pk=identifier).first()
            if row is None:
                raise DataClassError(404, "Class not found")
            name = self._validate(
                body.get("name"),
                body.get("approved_model_ids"),
                identifier,
                effective_model_ids,
            )
            previous_models = {
                model_id
                for model_id, classes in self._approvals()
                if row.name in classes
            }
            old_name = row.name
            caching = self._caching_choice(body, row.prompt_caching)
            changed_caching = caching != row.prompt_caching
            stored = self._stored_choice(body, row.stored_answers_allowed)
            changed_stored = stored != row.stored_answers_allowed
            web = self._web_choice(body, row.web_access)
            changed_web = web != row.web_access
            row.name = name
            row.prompt_caching = caching
            row.stored_answers_allowed = stored
            row.web_access = web
            row.save(
                update_fields=[
                    "name",
                    "prompt_caching",
                    "stored_answers_allowed",
                    "web_access",
                ]
            )
            self._set_models(old_name, name, body["approved_model_ids"])
            changes = []
            if name != old_name:
                changes.append(f"renamed to {name}")
            if set(body["approved_model_ids"]) != previous_models:
                changes.append(
                    f"approved models: {', '.join(sorted(previous_models)) or 'none'}"
                    f" to {', '.join(sorted(body['approved_model_ids'])) or 'none'}"
                )
            if changed_caching:
                changes.append(
                    "provider prompt caching " + ("on" if caching else "off")
                )
            if changed_stored:
                changes.append(
                    "stored answers for CI " + ("allowed" if stored else "not allowed")
                )
            if changed_web:
                changes.append("web access " + ("allowed" if web else "not allowed"))
            if actor and changes:
                self.audit.record_in_transaction(
                    "settings",
                    *actor,
                    f"Changed data class {old_name}: " + "; ".join(changes),
                )
            count = ProjectClass.objects.filter(data_class_id=identifier).count()
        return {
            "id": identifier,
            "name": name,
            "prompt_caching": caching,
            "stored_answers_allowed": stored,
            "web_access": web,
            "approved_model_ids": body["approved_model_ids"],
            "project_count": count,
        }

    def remove(self, identifier, actor=None):
        with settings_change():
            self._require_enabled()
            row = DataClass.objects.filter(pk=identifier).first()
            if row is None:
                raise DataClassError(404, "Class not found")
            if ProjectClass.objects.filter(data_class=row).exists():
                raise DataClassError(409, "Projects still use this class")
            # Also while detection is off: its chosen class is kept for later
            # use. Before detection is first set, no class is chosen yet.
            if Settings.objects.filter(pk=1, detection_class=row).exists():
                raise DataClassError(409, CLASS_IN_USE)
            if DataClass.objects.count() == 1:
                raise DataClassError(409, "Keep at least one data class")
            approved_for = [
                model_id
                for model_id, classes in self._approvals()
                if row.name in classes
            ]
            self._set_models(row.name, None, [])
            row.delete()
            if actor:
                self.audit.record_in_transaction(
                    "settings",
                    *actor,
                    f"Removed data class {row.name}; it was approved for models: "
                    + (", ".join(approved_for) or "none"),
                )
        return {"removed": True}

    def _caching_choice(self, body, current):
        """The class's prompt caching setting; absent keeps ``current``."""
        if "prompt_caching" not in body:
            return current
        if type(body["prompt_caching"]) is not bool:
            raise DataClassError(400, "Choose whether to use provider prompt caching")
        return body["prompt_caching"]

    def _stored_choice(self, body, current):
        """The class's stored-answers ceiling; absent keeps ``current``."""
        if "stored_answers_allowed" not in body:
            return current
        if type(body["stored_answers_allowed"]) is not bool:
            raise DataClassError(400, "Choose whether CI may store answers")
        return body["stored_answers_allowed"]

    def _web_choice(self, body, current):
        """The class's web access setting; absent keeps ``current``."""
        if "web_access" not in body:
            return current
        if type(body["web_access"]) is not bool:
            raise DataClassError(400, "Choose whether to allow web access")
        return body["web_access"]

    def _validate(self, name, model_ids, current_id=None, effective_model_ids=None):
        if not isinstance(name, str):
            raise DataClassError(400, "Enter a class name")
        name = name.strip()
        if not 2 <= len(name) <= 80 or any(ord(character) < 32 for character in name):
            raise DataClassError(400, "Class name must be 2–80 printable characters")
        if any(
            other_name.casefold() == name.casefold() and identifier != current_id
            for identifier, other_name in self._rows()
        ):
            raise DataClassError(409, "A class with this name already exists")
        if (
            not isinstance(model_ids, list)
            or any(not isinstance(item, str) for item in model_ids)
            or len(set(model_ids)) != len(model_ids)
        ):
            raise DataClassError(400, "Choose valid approved models")
        known = {model_id for model_id, _ in self._approvals()}
        if not set(model_ids).issubset(known) or (
            effective_model_ids is not None
            and not set(model_ids).issubset(effective_model_ids)
        ):
            raise DataClassError(400, "Choose models already set up in Keeplane")
        return name
