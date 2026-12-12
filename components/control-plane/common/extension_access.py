"""Sign-in for the URLs of installed server apps (everything under `/api/ext/`).

The server checks the sign-in before an app's view runs, so an app does not
have to. An anonymous request gets 401 and a view is never reached. Two kinds of
credential are accepted, never mixed:

- a bearer token (`Authorization: Bearer ...`), the credential the CLI uses for
  its runtime routes. When the header is present the cookie is not looked at, and
  a bad token is 401. No CSRF token is needed, since a browser does not add this
  header by itself.
- the browser session cookie, as for the admin pages. Unsafe methods (POST, PUT,
  PATCH, DELETE) then also need the CSRF check those pages use.

The view receives, on the request:

- `request.keeplane_user`: `{"id": str, "role": "admin" or "developer"}` of the
  signed-in account;
- `request.keeplane_can_use_project(project_id)`: whether this account may use the
  project (the same check as the CLI's runtime routes), True or False.

Nothing else about the sign-in is passed on.
"""

from django.http import JsonResponse

PREFIX = "/api/ext/"


def is_extension_path(path):
    return path.startswith(PREFIX)


def has_bearer(request):
    return request.META.get("HTTP_AUTHORIZATION", "").lower().startswith("bearer ")


def unauthorized(message="Sign in to Keeplane"):
    response = JsonResponse({"error": message}, status=401)
    response["Cache-Control"] = "no-store"
    response["WWW-Authenticate"] = "Bearer"
    return response


def account_of(request):
    """``{"id", "role"}`` of the signed-in account, or None."""
    from accounts.authentication import RuntimeSessionAuthentication
    from common.api import IDENTITY

    if has_bearer(request):
        try:
            found = RuntimeSessionAuthentication().authenticate(request)
        except Exception:  # not signed in, or runtime sign-in unavailable here
            return None
        user = found[0] if found else None
        if user is None:
            return None
        return {"id": str(user.pk), "role": user.role}
    token = request.COOKIES.get("keeplane_session", "")
    user = IDENTITY.session(token)
    return {"id": user["id"], "role": user["role"]} if user else None


class ExtensionAccessMiddleware:
    """Require sign-in for `/api/ext/` and give the view what it may use."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, callback, callback_args, callback_kwargs):
        if not is_extension_path(request.path):
            return None
        account = account_of(request)
        if account is None:
            return unauthorized()
        from projects.access import organization_project_access

        request.keeplane_user = account

        def can_use_project(project_id):
            try:
                return bool(organization_project_access(account["id"], str(project_id)))
            except Exception:
                return False

        request.keeplane_can_use_project = can_use_project
        return None
