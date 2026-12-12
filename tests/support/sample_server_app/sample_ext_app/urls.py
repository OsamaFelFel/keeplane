from django.http import JsonResponse
from django.urls import path


def ping(request):
    return JsonResponse({"ping": "pong"})


def whoami(request, project_id):
    return JsonResponse(
        {
            "user": request.keeplane_user,
            "may_use_project": request.keeplane_can_use_project(project_id),
        }
    )


def save(request):
    return JsonResponse({"saved": True})


urlpatterns = [
    path("ping", ping),
    path("whoami/<str:project_id>", whoami),
    path("save", save),
]
