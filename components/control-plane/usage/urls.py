from django.urls import path

from . import cost_views, reading_views, report_views, views

urlpatterns = [
    path("api/runtime/usage", views.usage),
    path("api/usage/reading", reading_views.reading),
    path("api/cost", cost_views.cost),
    path("api/cost/reports", report_views.reports),
]
