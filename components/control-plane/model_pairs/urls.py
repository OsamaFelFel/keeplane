from django.urls import path

from . import runtime_views, views

urlpatterns = [
    path("api/pairs", views.pairs),
    path("api/pairs/<str:name>", views.pair_detail),
    path("api/runtime/projects/<str:project_id>/pairs", runtime_views.project_pairs),
    path("api/runtime/projects/<str:project_id>/pair-start", runtime_views.pair_start),
]
