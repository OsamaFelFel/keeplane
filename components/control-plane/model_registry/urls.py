from django.urls import path
from . import views

urlpatterns = [
    path("api/connections", views.connections),
    path("api/connections/<str:connection_id>", views.connection),
    path("api/models", views.models),
    path("api/models/<str:model_id>/setup", views.model_setup),
    path("api/levels/<str:level>", views.complexity_level),
    path("api/persona-rules/<str:persona>", views.persona_rule),
    path("api/runners/models", views.runner_models),
    path("api/ask", views.ask),
    path("api/gateway-copies", views.gateway_copies),
    path("api/gateway-link", views.gateway_link),
]
