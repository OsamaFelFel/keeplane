from django.urls import path

from . import reading_views, report_views, views

urlpatterns = [
    path("api/runtime/usage", views.usage),
    path("api/usage/reading", reading_views.reading),
    path("api/cost/reports", report_views.reports),
]
