from django.urls import path

from . import (
    model_choice,
    personal_transport,
    routing,
    runtime_callback,
    runtime_keys,
    runtime_views,
)

urlpatterns = [
    path("internal/runtime/provider-token", personal_transport.provider_token),
    path(
        "internal/runtime/installed-provider-token",
        personal_transport.provider_token,
        {"installed": True},
    ),
    path("internal/runtime/authorize", runtime_callback.authorize),
    path(
        "internal/runtime/authorize/selected",
        runtime_callback.authorize,
        {"selected": True},
    ),
    path(
        "internal/runtime/authorize/runtime-key",
        runtime_callback.authorize_runtime_key,
    ),
    path("internal/runtime/installed/entry", runtime_callback.authorize_installed),
    path(
        "internal/runtime/installed/selected",
        runtime_callback.authorize_installed,
        {"selected": True},
    ),
    path(
        "internal/runtime/installed/operator-validation",
        runtime_callback.authorize_operator_validation,
    ),
    path("api/runtime/projects", runtime_views.register_project_use),
    path("api/runtime/session", runtime_views.session),
    path("api/runtime/provider-keys", runtime_keys.provider_keys),
    path("api/runtime/projects/<str:project_id>/provider-keys", runtime_keys.project_provider_keys),
    path("api/runtime/provider-keys/check", runtime_keys.check_provider_key),
    path("api/runtime/provider-keys/support", runtime_keys.provider_key_support),
    path("api/runtime/projects/<str:project_id>/models", runtime_views.project_models),
    path("api/runtime/model-price", runtime_views.model_price),
    path("api/runtime/usage/reading", runtime_views.usage_reading),
    path(
        "api/runtime/projects/<str:project_id>/prompt-caching",
        runtime_views.project_prompt_caching,
    ),
    path(
        "api/runtime/projects/<str:project_id>/caching-settings",
        runtime_views.project_caching_settings,
    ),
    path(
        "api/runtime/projects/<str:project_id>/model-choice",
        model_choice.project_model_choice,
    ),
    path(
        "api/runtime/projects/<str:project_id>/model-alternatives",
        model_choice.project_model_alternatives,
    ),
    path(
        "api/runtime/projects/<str:project_id>/task-model",
        routing.project_task_model,
    ),
]
