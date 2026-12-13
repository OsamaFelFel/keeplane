from django.urls import path

from . import views

urlpatterns = [
    path("api/runtime/web/status", views.web_status),
    path("api/runtime/web/turn", views.web_turn),
    path("api/runtime/web/open", views.web_open),
    path("api/web/destinations", views.destinations),
    path("api/web/destinations/<int:entry_id>", views.destination_detail),
    path("api/web/requests", views.requests_log),
]
