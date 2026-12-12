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
