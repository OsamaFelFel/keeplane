"""Registration objects of the test-only server app."""


class Registration:
    def __init__(self, label, urls):
        self.label = label
        self.urls = urls


GOOD = Registration("sample_ext_app", "sample_ext_app.urls")
BAD_LABEL = Registration("Sample-App", "sample_ext_app.urls")
SHORT_LABEL = Registration("a", "sample_ext_app.urls")
RESERVED = Registration("accounts", "sample_ext_app.urls")
MISSING_APP = Registration("no_such_app_here", "sample_ext_app.urls")
MISSING_URLS = Registration("sample_ext_app", "sample_ext_app.no_such_urls")
BAD_URLS = Registration("sample_ext_app", "../x")
NOT_A_REGISTRATION = 5
BAD_MODELS = Registration("sample_bad_models_app", "sample_bad_models_app.urls")
BAD_URLS_APP = Registration("sample_bad_urls_app", "sample_bad_urls_app.urls")
TAKES_SERVER_PACKAGE = Registration("personal_data", "sample_ext_app.urls")
HANG_A = Registration("sample_hang_a", "sample_hang_a.urls")
HANG_B = Registration("sample_hang_b", "sample_hang_b.urls")
HANG_C = Registration("sample_hang_c", "sample_hang_c.urls")
